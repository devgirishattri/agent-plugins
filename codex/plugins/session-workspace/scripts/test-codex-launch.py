#!/usr/bin/env python3
"""What a managed Codex pane really executes (codex-launch.py).

A stand-in `codex` answers `--help` and `mcp get cua_repl --json` like the real
CLI. It keeps its records next to itself, because the launcher gives its
questions a reduced environment. Launcher runs codex-launch.py alone, Adapter
runs `agent-argv --exec`, and Panes starts real panes on a private tmux server
(Base in test-peers-lifecycle.py). WORKSPACE_TEST_SCRIPTS points at another
copy of the engine. Synthetic data only, no real agent.
"""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import unittest

_spec = importlib.util.spec_from_file_location(
    'peers_lifecycle', str(Path(__file__).resolve().parent / 'test-peers-lifecycle.py'))
peers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(peers)

NO_DAEMON = ['--no-daemon']
BUNDLE = 'plugins.unified-computer-use@openai-bundled.enabled='
NO_CUA = ['-c', BUNDLE + 'false']

OLD_HELP = '''Codex CLI

Usage: codex [OPTIONS] [PROMPT]

Options:
      --no-alt-screen
          Disable alternate screen mode

  -h, --help
          Print help
'''
HELP = OLD_HELP.replace('  -h, --help', '''      --no-daemon
          Run without the shared background server, even if it is already running

  -h, --help''')
# The option as `codex exec --help` prints it. Codex 0.180.0 lists it there and in
# `codex review --help`, but not in the help of the interactive CLI.
EFFORT_HELP = HELP.replace('  -h, --help', '''      --effort <LEVEL>
          Reasoning effort for the conversation (for example, high)

  -h, --help''')
# Help that only talks about the option, also at the start of a wrapped line.
EFFORT_PROSE = HELP.replace('  -h, --help', '''      --remote <ADDR>
          Connect to an existing app server. Use --model and --effort to update
          --effort defaults. `codex exec --effort <LEVEL>` sets them for one run

  -h, --help''')
ABSENT = "echo \"Error: No MCP server named 'cua_repl' found.\" >&2; exit 1"
WRAPPER = 'export BROWSER_USE_ACCESS_EXECUTOR_ID="${BROWSER_USE_ACCESS_EXECUTOR_ID-}"; exec "$@"'

# Only shell builtins before an answer, so that a busy machine still answers in time.
CODEX = r'''#!/bin/sh
dir=${0%/*}
{ [ $# -eq 0 ] || printf '%s\037' "$@"; printf '\036'; } >>"$dir/calls"
question() { [ -z "${SAMPLE_TOKEN+set}" ] || : >"$dir/leaked"; }
case " $* " in
  *' --help '*) question; @HELP@ ;;
  *' mcp get '*)
    question
    case " $* " in *' -c @BUNDLE@false '*) @WITHOUT_BUNDLE@ ;; *) @SERVER@ ;; esac ;;
esac
pwd -P >"$dir/cwd"; tty >"$dir/tty"; env >"$dir/env"; echo $$ >"$dir/pid"
[ -e "$dir/stay" ] || exit 23
printf '\033[2J\033[Hstand-in agent\n\n› '
while :; do sleep 1; done
'''


def answer(text):
    return "printf '%s' " + shlex.quote(text) + '; exit 0'


def only_subcommands(text):
    """TEXT for `codex exec --help` and `codex review --help`, and HELP for `codex --help`."""
    return 'case " $* " in *" exec "*|*" review "*) %s ;; *) %s ;; esac' % (answer(text), answer(HELP))


def with_option(args, effort):
    """ARGS with the last effort setting, which is the one of Workspace, as `--effort`."""
    at = len(args) - 1 - args[::-1].index('model_reasoning_effort=' + effort)
    return args[:at - 1] + ['--effort', effort] + args[at + 1:]


class Codex:
    """The stand-in CLI in one directory, and what it recorded."""

    def __init__(self, folder):
        self.dir = Path(folder)

    def install(self, help=answer(HELP), server=ABSENT, without_bundle=ABSENT, name='codex'):
        for old in ('calls', 'cwd', 'tty', 'env', 'pid', 'leaked'):
            (self.dir / old).unlink(missing_ok=True)
        text = CODEX.replace('@BUNDLE@', BUNDLE)
        for key, value in (('@HELP@', help), ('@WITHOUT_BUNDLE@', without_bundle), ('@SERVER@', server)):
            text = text.replace(key, value)
        (self.dir / name).write_text(text)
        (self.dir / name).chmod(0o755)

    def calls(self):
        try:
            rows = (self.dir / 'calls').read_text().split('\036')[:-1]
        except FileNotFoundError:
            return []
        return [row.split('\037')[:-1] for row in rows]

    def read(self, name):
        return (self.dir / name).read_text().strip()


def cua(repl, shell=True, **fields):
    """`codex mcp get cua_repl --json` for the bundled server at REPL."""
    command = dict(command='/bin/sh', args=['-c', WRAPPER, 'cua-repl', str(repl)]) if shell else \
        dict(command=str(repl), args=[])
    transport = dict(command, type='stdio', env={'NODE_REPL_NODE_PATH': str(Path(repl).with_name('node'))})
    return dict({'name': 'cua_repl', 'enabled': True, 'transport': transport}, **fields)


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in Path(folder).rglob('*')}


class Base(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='wcl-', dir='/tmp')
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        for folder in ('bin', 'home/.codex', 'cua_node/bin'):
            (self.tmp / folder).mkdir(parents=True)
        (self.tmp / 'home/.codex/config.toml').write_text('model = "sample"\n')
        self.repl = self.tmp / 'cua_node/bin/node_repl'
        self.missing = answer(json.dumps(cua(self.repl)))
        self.codex = Codex(self.tmp / 'bin')
        self.codex.install()
        self.env = dict(peers.BASE_ENV, HOME=str(self.tmp / 'home'), CODEX_HOME=str(self.tmp / 'home/.codex'),
                        PATH=str(self.tmp / 'bin') + os.pathsep + peers.BASE_ENV['PATH'], SAMPLE_TOKEN='sample-value')

    def run_command(self, *command):
        return subprocess.run(command, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def launch(self, *command):
        """The arguments that the program received in its real launch."""
        before = tree(self.tmp / 'home')
        r = self.run_command(*command)
        # The status and the silence of the program itself: nothing was added.
        self.assertEqual((r.returncode, r.stdout, r.stderr), (23, '', ''))
        self.assertEqual(tree(self.tmp / 'home'), before)
        self.assertFalse((self.codex.dir / 'leaked').exists(), 'a question received an unrelated variable')
        self.assertIn('SAMPLE_TOKEN=sample-value', self.codex.read('env').splitlines())
        return self.codex.calls()[-1]


class Launcher(Base):
    """The decision, for every answer of the CLI and every explicit choice."""

    ENGINE = ['-c', 'model_reasoning_effort=high', '-c', 'tui.disable_paste_burst=true',
              '--add-dir', '/tmp/example-plugins/.agents/memory']

    def check(self, added, args=(), **codex):
        self.codex.install(**codex)
        args = [*args, *self.ENGINE]
        self.assertEqual(self.launch('python3', '-IB', str(peers.HERE / 'codex-launch.py'), 'codex', *args), added + args)

    def test_older_or_silent_cli_starts_unchanged(self):
        for name, help in [('older', answer(OLD_HELP)), ('failed', 'echo no >&2; exit 2'),
                           ('failed with text', answer(HELP).replace('exit 0', 'exit 2'))]:
            with self.subTest(name):
                self.check([], help=help, server=self.missing)

    def test_hanging_question_is_ended(self):
        started = time.monotonic()
        self.check([], help='sleep 60 & echo $! >"$dir/child"; wait', server=self.missing)
        self.assertLess(time.monotonic() - started, 30)
        child = self.codex.read('child')
        for _ in range(100):  # the kill is sent, and init collects the process
            state = self.run_command('ps', '-o', 'stat=', '-p', child).stdout.strip()
            if state[:1] in ('', 'Z'):
                break
            time.sleep(0.05)
        self.assertIn(state[:1], ('', 'Z'))

    def test_explicit_connection_choice_stands(self):
        for args in (NO_DAEMON, ['--remote', 'unix:///tmp/sample.sock'], ['--remote=ws://127.0.0.1:9'],
                     ['--enable', 'daemon_auto_start'], ['-c', 'features.daemon_auto_start=true']):
            with self.subTest(args):
                self.check([], args)
        with self.subTest('the missing runtime is a separate question'):
            self.check(NO_CUA, NO_DAEMON, server=self.missing)
            self.check([], ['--remote', 'unix:///tmp/sample.sock'], server=self.missing)

    def test_missing_computer_use_runtime_is_left_out(self):
        for shell, present in ((True, None), (False, None), (True, 'node'), (True, 'node_repl')):
            with self.subTest(shell=shell, present=present):
                for name in ('node', 'node_repl'):
                    self.repl.with_name(name).unlink(missing_ok=True)
                if present:
                    self.repl.with_name(present).touch()
                self.check(NO_DAEMON + NO_CUA, server=answer(json.dumps(cua(self.repl, shell))))

    def test_working_or_unproven_computer_use_stays(self):
        custom = dict(cua(self.repl), transport={'type': 'stdio', 'command': '/missing/tool', 'args': [], 'env': {}})
        remote = dict(cua(self.repl), transport={'type': 'streamable_http', 'url': 'http://127.0.0.1:9'})
        cases = {
            'not installed': {},
            'disabled': dict(server=answer(json.dumps(cua(self.repl, enabled=False)))),
            'custom command': dict(server=answer(json.dumps(custom))),
            'remote server': dict(server=answer(json.dumps(remote))),
            # Still configured without the bundle, so the bundle does not own it.
            'custom server with the bundled command': dict(server=self.missing, without_bundle=self.missing),
            'ownership question fails': dict(server=self.missing, without_bundle='echo "Error: bad config" >&2; exit 1'),
            'ownership question hangs': dict(server=self.missing, without_bundle='exec sleep 60'),
            'unreadable answer': dict(server=answer('not json')),
            'unexpected answer': dict(server=answer('[]')),
            'server question fails': dict(server=self.missing.replace('exit 0', 'exit 1')),
            'server question hangs': dict(server='exec sleep 60'),
        }
        for name, codex in cases.items():
            with self.subTest(name):
                self.check(NO_DAEMON, **codex)
        with self.subTest('working'):
            for name in ('node', 'node_repl'):
                self.repl.with_name(name).touch()
            self.check(NO_DAEMON, server=self.missing)

    def test_explicit_settings_keep_computer_use(self):
        for args in (['-c', BUNDLE + 'true'], ['-c', BUNDLE + 'false'], ['--config=' + BUNDLE + 'true'],
                     ['-c', 'plugins."unified-computer-use@openai-bundled".enabled=true'],
                     ['-c', 'mcp_servers.cua_repl.enabled=true'], ['-C', 'elsewhere'], ['--cd=elsewhere'],
                     ['-p', 'sample'], ['--profile', 'sample']):
            with self.subTest(args):
                self.check(NO_DAEMON, args, server=self.missing)


class Adapter(Base):
    """The command that a pane runs, built from a workspace file."""

    def setUp(self):
        super().setUp()
        self.project('project')

    def project(self, name, args=(), agent=None, program='codex'):
        """A project whose executor runs Codex and whose orchestrator runs Claude."""
        cfg = json.loads((peers.FIXTURES / 'valid/project-d.json').read_text())
        cfg['runtimes']['codex'] = {'program': program, 'args': list(args)}
        cfg['sessions'][0]['panes'][1]['agent'] = agent or {}
        self.config = self.tmp / name / '.agent-workspace/workspace.json'
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps(cfg))

    def adapter(self, *args):
        return ['bash', str(peers.HERE / 'adapters.sh'), 'agent-argv', *args, '--config', str(self.config)]

    def check(self, added, pane='project-d-executor', option=None):
        """Return the configured arguments. Reading them must not run Codex.
        OPTION is the effort that Codex must receive as `--effort`."""
        r = self.run_command(*self.adapter('--pane', pane))
        self.assertEqual((r.returncode, r.stderr, self.codex.calls()), (0, '', []))
        configured = r.stdout.split('\0')[1:-1]
        expected = with_option(configured, option) if option else configured
        self.assertEqual(self.launch(*self.adapter('--exec', '--pane', pane)), added + expected)
        return configured

    def test_supported_option_is_added(self):
        text = 'a; b $(touch x) `id` \'q\' "d" $HOME'
        self.project('project', args=['--search'], agent={'model': text, 'effort': 'high'}, program=str(self.tmp / 'bin/codex'))
        self.assertEqual(self.check(NO_DAEMON)[:7], ['--search', '--model', text, '-c', 'model_reasoning_effort=high',
                                                     '-c', 'tui.disable_paste_burst=true'])

    def test_older_cli_starts_unchanged(self):
        self.codex.install(help=answer(OLD_HELP), server=self.missing)
        self.check([])

    def test_missing_computer_use_runtime_is_left_out(self):
        # The path of a memory store is an argument too, and is not a plugin choice.
        self.project('example-plugins')
        self.codex.install(server=self.missing)
        self.assertIn('/example-plugins/.agents/memory', self.check(NO_DAEMON + NO_CUA)[-1])

    def test_other_programs_are_not_questioned(self):
        self.codex.install(name='claude')
        self.check([], 'project-d-master')
        self.assertEqual(len(self.codex.calls()), 1)
        self.codex.install(name='codex-wrapper')
        self.project('project', program='codex-wrapper')
        self.check([])
        self.assertEqual(len(self.codex.calls()), 1)

    def test_effort_becomes_the_option_of_the_interactive_cli(self):
        self.project('project', agent={'model': 'sample-model', 'effort': 'high', 'profile': 'sample'})
        self.codex.install(help=answer(EFFORT_HELP))
        self.assertEqual(self.check(NO_DAEMON, option='high')[:6],
                         ['--model', 'sample-model', '-p', 'sample', '-c', 'model_reasoning_effort=high'])

    def command(self, pane='project-d-executor'):
        """The command that lifecycle.sh gives the pane. Building it must not run Codex."""
        self.codex.install()
        r = self.run_command(*self.adapter('--for-launch', '--pane', pane))
        self.assertEqual((r.returncode, r.stderr, self.codex.calls()), (0, '', []))
        return r.stdout.split('\0')[:-1]

    def real(self, command, help, **codex):
        """The arguments that Codex receives from COMMAND if it answers with HELP."""
        self.codex.install(help=help, **codex)
        return self.launch(*command)

    def test_effort_option_does_not_depend_on_the_other_options(self):
        self.project('project', agent={'effort': 'high'})
        command = self.command()
        plain = self.real(command, answer(OLD_HELP))
        with self.subTest('no --no-daemon'):
            help = answer(EFFORT_HELP.replace('--no-daemon', '--no-sample'))
            self.assertEqual(self.real(command, help, server=self.missing), with_option(plain, 'high'))
        with self.subTest('missing computer-use runtime'):
            self.assertEqual(self.real(command, answer(EFFORT_HELP), server=self.missing),
                             NO_DAEMON + NO_CUA + with_option(plain, 'high'))
        for args in (NO_DAEMON, ['--remote', 'unix:///tmp/sample.sock']):
            with self.subTest(args):
                self.project('project', args=args, agent={'effort': 'high'})
                self.assertEqual(self.real(self.command(), answer(EFFORT_HELP)), args + with_option(plain, 'high'))

    def test_effort_stays_a_setting_without_clear_support(self):
        self.project('project', agent={'effort': 'high'})
        command = self.command()
        plain = self.real(command, answer(OLD_HELP))
        self.assertEqual(plain[:2], ['-c', 'model_reasoning_effort=high'])
        for name, added, help in [
                ('not listed', NO_DAEMON, answer(HELP)),
                ('only exec and review', NO_DAEMON, only_subcommands(EFFORT_HELP)),
                ('only mentioned', NO_DAEMON, answer(EFFORT_PROSE)),
                ('help of a subcommand', NO_DAEMON, answer(EFFORT_HELP.replace('codex [OPTIONS]', 'codex exec [OPTIONS]'))),
                ('another option', NO_DAEMON, answer(EFFORT_HELP.replace('--effort <', '--effort-sample <'))),
                ('failed', [], answer(EFFORT_HELP).replace('exit 0', 'exit 2')),
                ('on stderr', [], answer(EFFORT_HELP).replace('; exit 0', ' >&2; exit 0')),
                ('hanging', [], 'exec sleep 60'),
                ('hanging after the text', [], answer(EFFORT_HELP).replace('exit 0', 'exec sleep 60'))]:
            with self.subTest(name):
                self.assertEqual(self.real(command, help), added + plain)
        with self.subTest('control'):
            self.assertEqual(self.real(command, answer(EFFORT_HELP)), NO_DAEMON + with_option(plain, 'high'))

    def test_configured_effort_settings_stay_as_written(self):
        """Codex applies the last `-c`, so the effort of the role wins in both forms."""
        for args in (['-c', 'model_reasoning_effort=low'], ['-c', 'model_reasoning_effort=high'],
                     ['-cmodel_reasoning_effort=high', '--config=model_reasoning_effort=high'],
                     ['-c', 'developer_instructions=model_reasoning_effort=high and --effort low']):
            with self.subTest(args):
                self.project('project', args=args, agent={'effort': 'high'})
                command = self.command()
                plain = self.real(command, answer(OLD_HELP))
                self.assertEqual(plain[:len(args) + 2], args + ['-c', 'model_reasoning_effort=high'])
                self.assertEqual(self.real(command, answer(HELP)), NO_DAEMON + plain)
                option = self.real(command, answer(EFFORT_HELP))
                self.assertEqual(option, NO_DAEMON + with_option(plain, 'high'))
                self.assertEqual(option[1:len(args) + 3], args + ['--effort', 'high'])

    def test_configured_effort_alone_is_not_rewritten(self):
        args = ['-c', 'model_reasoning_effort=high']
        for agent in ({}, {'effort': 'inherit'}):
            with self.subTest(agent=agent):
                self.project('project', args=args, agent=agent)
                real = self.real(self.command(), answer(EFFORT_HELP))
                self.assertEqual(real[:3], NO_DAEMON + args)
                self.assertNotIn('--effort', real)

    def test_configured_effort_option_stands_alone(self):
        """An explicit `--effort` replaces the effort of the role in both forms, whatever help says."""
        for args in (['--effort', 'low'], ['--effort=low'], ['--effort', 'high'], []):
            self.project('project', args=args, agent={'effort': 'high'})
            command = self.command()
            for help, added, generated in ((OLD_HELP, [], ['-c', 'model_reasoning_effort=high']),
                                           (EFFORT_HELP, NO_DAEMON, ['--effort', 'high'])):
                with self.subTest(args or 'control', supported=help is EFFORT_HELP):
                    real = self.real(command, answer(help))
                    expected = args or generated
                    self.assertEqual(real[:len(added + expected)], added + expected)
                    self.assertEqual([x for x in real if x.startswith(('--effort', 'model_reasoning_effort'))],
                                     [x for x in expected if x.startswith(('--effort', 'model_reasoning_effort'))])

    def test_arguments_after_the_end_of_options_stay_last(self):
        tail = ['--', '-c', 'model_reasoning_effort=high', '--effort', '']
        self.project('project', args=['--search', *tail], agent={'effort': 'high'})
        real = self.real(self.command(), answer(EFFORT_HELP))
        self.assertEqual(real[-len(tail):], tail)
        self.assertEqual(real[:4], [*NO_DAEMON, '--search', '--effort', 'high'])

    def test_plan_runs_no_program(self):
        r = self.run_command('bash', str(peers.HERE / 'workspace-plan.sh'), '--json', '--config', str(self.config))
        self.assertEqual((r.returncode, self.codex.calls()), (0, []), r.stderr)
        self.launch(*self.adapter('--exec', '--pane', 'project-d-executor'))
        self.assertTrue(self.codex.calls())  # the control: the stand-in records its calls


class Panes(peers.Base):
    """The same start through `workspace start`, in a real pane."""

    def setUp(self):
        super().setUp()
        self.codex = Codex(self.root / 'bin')
        self.codex.install(server=answer(json.dumps(cua(self.root / 'cua_node/bin/node_repl'))))
        (self.codex.dir / 'stay').touch()

    def check_pane(self, name, option=None):
        pane = self.pane(name)
        self.assertIsNotNone(pane)
        deadline = time.monotonic() + 20
        while not (self.codex.dir / 'pid').exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        r = self.script('adapters', 'agent-argv', '--pane', name)
        self.assertEqual(r.returncode, 0, self.out(r))
        configured = r.stdout.split('\0')[1:-1]
        self.assertEqual(self.codex.calls()[-1],
                         NO_DAEMON + NO_CUA + (with_option(configured, option) if option else configured))
        # Codex is the process of the pane and has its terminal and settings.
        self.assertEqual(self.codex.read('pid'), pane['pid'])
        self.assertEqual(self.codex.read('tty'),
                         self.tmux('display-message', '-p', '-t', pane['id'], '#{pane_tty}').strip())
        env = dict(line.split('=', 1) for line in self.codex.read('env').splitlines() if '=' in line)
        self.assertEqual((env['TMUX_PANE'], env['SESSION_CHAT_PANE_NAME']), (pane['id'], name))
        self.assertEqual(env['SESSION_SCHEDULER_HOME'], str(self.root / '.tmp/scheduler'))
        return configured

    def test_orchestrator(self):
        self.start_base()
        self.check_pane('sample-master')
        self.assertEqual(self.codex.read('cwd'), str(self.root))

    def test_explicit_effort_with_a_shared_browser(self):
        # browser-mcp.py starts the launcher here, so the two must combine.
        self.cfg = {'project': 'sample', 'defaults': {'orchestrator': {'model': 'sample-model', 'effort': 'high'}},
                    'browser': {'repo': 'main', 'chrome_program': 'fixture-chrome', 'port': 39222, 'mcp_port': 39223,
                                'mcp_package': 'chrome-devtools-mcp@1.2.3', 'idle_stop_minutes': 10}}
        self.write()
        r = self.script('workspace-start', '--no-services', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        configured = self.check_pane('sample-orchestrator-1')
        self.assertEqual(configured[:4], ['--model', 'sample-model', '-c', 'model_reasoning_effort=high'])

    def test_effort_option(self):
        self.codex.install(help=answer(EFFORT_HELP), server=answer(json.dumps(cua(self.root / 'cua_node/bin/node_repl'))))
        self.cfg['roles']['master']['agent'] = {'effort': 'high'}
        self.write()
        self.start_base()
        self.check_pane('sample-master', option='high')


if __name__ == '__main__':
    unittest.main()
