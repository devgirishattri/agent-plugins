# Follow literal commands in validate.yml and the shell launchers it calls.
# This checks wiring. Each suite still has to verify its own execution.
require "set"
require "yaml"

ROOT = File.expand_path("..", __dir__)
TEST = %r{(?:^|/)(?:test[-_][^/]+|[^/]+[._-]test)\.(?:py|rb|sh|js)\z}
INTERPRETERS = {"bash" => ".sh", "python3" => ".py", "ruby" => ".rb"}.freeze
# CI calls the interpreters directly or through ci-smoke.py. In the shell
# suites, HERE and SCRIPT_DIR refer to the caller's directory.
LAUNCH = %r{
  \A(?:if\s+(?:!\s+)?)?
  (?:python3\s+(?:-B\s+)?scripts/ci-smoke\.py\s+)?
  (?:/bin/)?(bash|python3|ruby)\s+(?:-B\s+)?
  "?([\w$./-]+)"?(?:[;\s]+|\z)(.*)\z
}x

def launches(body, directory = ".")
  body.each_line.each_with_object([]) do |raw, calls|
    match = LAUNCH.match(raw.strip)
    next unless match
    interpreter, path, args = match.captures
    next unless path.end_with?(INTERPRETERS.fetch(interpreter))
    path = path.sub(%r{\A\$ROOT/}, "").sub(%r{\A\$(?:HERE|SCRIPT_DIR)/}, "#{directory}/")
    path = path.delete_prefix("./")
    next unless path == "scripts/validate-release.sh" || TEST.match?(path)
    calls << [path, args]
  end
end

def uncovered(files, jobs, read = File.method(:read))
  pending = []
  jobs.each_value do |job|
    next if job.key?("if") || job["continue-on-error"]
    job.fetch("steps").each do |step|
      next if step.key?("if") || step["continue-on-error"]
      pending.concat(launches(step["run"])) if step["run"]
    end
  end
  seen = Set.new
  until pending.empty?
    path, args = pending.shift
    next unless files.include?(path) || path == "scripts/validate-release.sh"
    next unless seen.add?([path, args])
    next unless path.end_with?(".sh")
    body = read.call(path)
    directory = File.dirname(path)
    pending.concat(launches(body, directory))

    # A privacy-only call must not cover any module. Follow the runner's
    # module_script_for table, restricted to the requested suite, if any.
    if File.basename(path) == "test-knowledge.sh"
      selected = args[/\A--suite ([\w-]+)(?:\s|\z)/, 1]
      modules = body[/^MODULE_NAMES="([^"]+)"/, 1].to_s.split
      modules &= [selected] unless args.empty?
      body.scan(/^\s*([\w-]+)\)\s+echo "(test-[\w-]+\.sh)"\s*;;/) do |name, file|
        pending << ["#{directory}/#{file}", ""] if modules.include?(name)
      end
    end
    # The session manager installs its mock on PATH. Walkthrough passes
    # its test file to Node through a variable.
    if body.match?(%r{^ln -s "\$SCRIPT_DIR/test-codex-mock\.sh" "\$MOCK_BIN/codex"$})
      seen << ["#{directory}/test-codex-mock.sh", ""]
    end
    if body.match?(%r{^TOUR_TESTS="\$HERE/tour/tests/overlay\.test\.js"$}) &&
       body.match?(/^\s*TOUR_OUT=\$\(node --test .*"\$TOUR_TESTS"/)
      seen << ["#{directory}/tour/tests/overlay.test.js", ""]
    end
  end
  files - seen.map(&:first)
end

Dir.chdir(ROOT)
workflow = YAML.safe_load(File.read(".github/workflows/validate.yml"), aliases: false)
files = Dir.glob("{plugins,codex/plugins,scripts}/**/*").select { |p| TEST.match?(p) && File.file?(p) }

# A listed test passes. An unlisted twin must fail even if a comment or an
# output line spells out its exact path. No synthetic file is run.
listed = "plugins/example/scripts/test-example.sh"
unlisted = "codex/#{listed}"
steps = [{"run" => "bash #{listed}\n# bash #{unlisted}\necho bash #{unlisted}"},
         {"if" => false, "run" => "bash #{unlisted}"}]
control = {"ci" => {"steps" => steps}}
unless uncovered([listed, unlisted], control, ->(_) { "" }) == [unlisted]
  abort "CI test inventory failed its listed/unlisted controls"
end

# Removing just the kernel selection must leave that test uncovered, even
# though the workflow still calls the same runner for the other modules.
runner = "plugins/knowledge/scripts/test-knowledge.sh"
kernel = "plugins/knowledge/scripts/test-memory-kernel.sh"
selection = {"ci" => {"steps" => [{"run" => "bash #{runner} --suite privacy"}]}}
unless uncovered([runner, kernel], selection) == [kernel]
  abort "CI test inventory credited an unselected Knowledge module"
end
selection["ci"]["steps"] << {"run" => "python3 -B scripts/ci-smoke.py bash #{runner} --suite memory-kernel"}
unless uncovered([runner, kernel], selection).empty?
  abort "CI test inventory missed the selected Knowledge module"
end

missing = uncovered(files, workflow.fetch("jobs"))
abort "No CI test command reaches:\n  #{missing.sort.join("\n  ")}" unless missing.empty?
puts "OK: CI reaches #{files.size} test files"
