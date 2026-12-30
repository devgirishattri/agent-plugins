#!/usr/bin/env python3
"""Apply optional Codex flags or a Claude session name in the pane, then exec."""
import contextlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import time


DISABLE_BUNDLE = ["-c", "plugins.unified-computer-use@openai-bundled.enabled=false"]
GET_CUA = ["mcp", "get", "cua_repl", "--json"]


def probe(program, *args):
    """Keep probe output private, including errors and any MCP environment."""
    keys = ["HOME", "PATH", "XDG_CONFIG_HOME"]
    if os.path.basename(program) == "codex":
        keys.append("CODEX_HOME")
    env = {k: os.environ[k] for k in keys if k in os.environ}
    deadline = time.monotonic() + 0.4
    with subprocess.Popen([program, *args], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as proc:
        try:
            out, err = bytearray(), bytearray()
            with selectors.DefaultSelector() as streams:
                streams.register(proc.stdout, selectors.EVENT_READ, out)
                streams.register(proc.stderr, selectors.EVENT_READ, err)
                while streams.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    for key, _ in streams.select(remaining):
                        chunk = os.read(key.fd, 8192)
                        if not chunk:
                            streams.unregister(key.fd)
                        key.data.extend(chunk)
                        if len(out) + len(err) > 128 * 1024:
                            raise ValueError("oversized probe output")
            return proc.wait(timeout=deadline - time.monotonic()), bytes(out), bytes(err)
        finally:
            # A launcher may leave a child holding a pipe. Tear down only
            # the probe's own process group before reaping its leader.
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)


def missing_runtime(server):
    """Recognize the bundled launcher without evaluating shell or MCP data."""
    if (not isinstance(server, dict) or server.get("name") != "cua_repl"
            or server.get("enabled") is not True or server.get("disabled_reason") is not None):
        return False
    transport = server.get("transport")
    if not isinstance(transport, dict) or transport.get("type") != "stdio":
        return False
    inherited = transport.get("env_vars", [])
    if not isinstance(inherited, list) or "NODE_REPL_NODE_PATH" in inherited:
        return False
    command, args = transport.get("command"), transport.get("args")
    if command == "/bin/sh":
        wrapper = 'export BROWSER_USE_ACCESS_EXECUTOR_ID="${BROWSER_USE_ACCESS_EXECUTOR_ID-}"; exec "$@"'
        if not isinstance(args, list) or len(args) != 4 or args[:3] != ["-c", wrapper, "cua-repl"]:
            return False
        command = args[3]
    elif args != []:
        return False

    env = transport.get("env")
    if not isinstance(command, str) or "$" in command or not isinstance(env, dict):
        return False
    repl = Path(command)
    if not repl.is_absolute() or repl.parts[-3:] != ("cua_node", "bin", "node_repl"):
        return False
    node = repl.with_name("node")
    if env.get("NODE_REPL_NODE_PATH") != str(node):
        return False
    try:
        repl.stat()
        node.stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    return False


def broken_bundle(program):
    status, out, _ = probe(program, *GET_CUA)
    if status or not missing_runtime(json.loads(out)):
        return False
    # The effective server has no source field. Require it to disappear
    # with only this plugin disabled. A custom server or a generic CLI
    # error cannot establish ownership.
    status, out, err = probe(program, *DISABLE_BUNDLE, *GET_CUA)
    return (status == 1 and not out.strip() and
            err.splitlines()[-1:] == [b"Error: No MCP server named 'cua_repl' found."])


def launch_choices(args):
    """Return whether the caller selected a connection or a server configuration."""
    connection = server = False
    tokens = iter(args)
    for arg in tokens:
        if arg == "--":
            break
        option, attached, value = arg.partition("=")
        if option in ("--remote", "--remote-auth-token-env", "--cloud", "--daemon"):
            return True, True
        if option == "--no-daemon":
            connection = True
        if arg.startswith(("-p", "-C")) or option in ("--profile", "--cd", "--worktree"):
            server = True
        if option in ("--enable", "--disable"):
            server = True
            if (value if attached else next(tokens, "")) == "daemon_auto_start":
                connection = True
            continue
        if arg in ("-c", "--config"):
            setting = next(tokens, "")
        elif arg.startswith("-c"):
            setting = arg[2:].lstrip("=")
        elif arg.startswith("--config="):
            setting = arg[len("--config="):]
        else:
            continue
        key = setting.partition("=")[0].strip().replace('"', "").replace("'", "")
        if key.partition(".")[0].strip() in ("plugins", "mcp_servers", "features", "profile", "profiles"):
            server = True
        if key in ("features.daemon_auto_start", "features"):
            connection = True
    return connection, server


def value_option(help_text, command, option):
    """Require a value-taking option in the top-level Options list.

    Ignore subcommand usage, examples and mentions in descriptions. Unknown
    help formats keep the original argv.
    """
    # Claude wraps long descriptions at six spaces, where Codex prints
    # options with no short alias. A description can quote a whole option.
    max_indent = 2 if command == b"claude" else 6
    in_options = False
    for line in help_text.splitlines():
        if line.startswith(b"Usage:") and not re.match(rb"Usage:\s+" + command + rb"(?:\s+\[|$)", line):
            return False
        if line.rstrip() == b"Options:":
            in_options = True
        elif in_options and line.strip():
            row = line.lstrip()
            if len(line) - len(row) > max_indent:
                continue
            if line == row or not row.startswith(b"-"):
                break
            if re.match(rb"(?:-\w,[ \t]+)?" + option +
                        rb"(?:[ \t]+|=)(?:<[\w-]+>|LEVEL|EFFORT|NAME)(?:[ \t]|$)", row):
                return True
    return False


def launch_argv(argv, effort_index=0, claude_name=None):
    program = argv[0]
    flags = []
    if claude_name is None:
        connection, server = launch_choices(argv[1:])
        if connection and server and not effort_index:
            return argv
    try:
        status, help_text, _ = probe(program, "--help")
        if status:
            return argv
        if claude_name is not None:
            if value_option(help_text, b"claude", b"--name"):
                if claude_name.startswith("-"):
                    return [program, "--name=" + claude_name, *argv[1:]]
                return [program, "--name", claude_name, *argv[1:]]
            return argv

        # Only the adapter knows which pair it generated. Never search the
        # caller's arguments for a matching value or treat one as an option.
        if (0 < effort_index < len(argv) - 1 and argv[effort_index] == "-c"
                and argv[effort_index + 1].startswith("model_reasoning_effort=")
                and value_option(help_text, b"codex", b"--effort")):
            level = argv[effort_index + 1].partition("=")[2]
            if level and not level.startswith("-"):
                argv[effort_index:effort_index + 2] = ["--effort", level]

        if not re.search(rb"(?m)^[ \t]*--no-daemon(?:[ \t\r]|$)", help_text):
            return argv
        if not connection:
            flags.append("--no-daemon")

        # Never copy user args into a probe. A profile, working directory
        # or explicit plugin/server choice may change the effective server.
        if not server and broken_bundle(program):
            flags.extend(DISABLE_BUNDLE)
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        # No reliable evidence for the pending adjustment. The real launch
        # retains its normal diagnostics, terminal and complete environment.
        pass
    return [program, *flags, *argv[1:]]


if __name__ == "__main__":
    # Metadata precedes the program. Everything after it is literal argv.
    if sys.argv[1] == "--claude-name":
        argv = launch_argv(sys.argv[3:], claude_name=sys.argv[2])
    elif sys.argv[1] == "--effort-index":
        argv = launch_argv(sys.argv[3:], effort_index=int(sys.argv[2]))
    else:
        argv = launch_argv(sys.argv[1:])
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        os.execvp(argv[0], argv)
    except OSError as exc:
        provider = "Claude" if sys.argv[1] == "--claude-name" else "Codex"
        print(f"Cannot launch {provider}: {exc.strerror}", file=sys.stderr)
        sys.exit(127 if isinstance(exc, FileNotFoundError) else 126)
