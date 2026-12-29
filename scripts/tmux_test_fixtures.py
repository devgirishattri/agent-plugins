"""Run commands as descendants of named panes on a test's private tmux server."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time


def start_recipient(tmux, pane, directory):
    """Keep a fixture pane's pid stable from enqueue through every hook."""
    channel = Path(directory) / ("jobs-" + pane)
    os.mkfifo(channel, 0o600)
    script = ('exec 3<>"$1" || exit 1\n'
              'touch "$1.ready"\n'
              'while IFS= read -r job <&3; do /bin/bash "$job" 3>&-; done')
    tmux("respawn-pane", "-k", "-t", pane, "/bin/bash", "-c", script, "_", str(channel))
    deadline = time.monotonic() + 5
    while not channel.with_suffix(".ready").exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("Private recipient did not start")
        time.sleep(0.03)
    return channel


def run_in_pane(tmux, pane, args, env, directory, *, input="", timeout=30, channel=None):
    """Run one job on a persistent recipient or replace the fixture's cat."""
    # Limit the temporary script to the identity, transport and OS settings the fixture needs.
    settings = {k: v for k, v in env.items()
                if k in {"HOME", "PATH", "TMPDIR", "TMUX", "TMUX_PANE", "CODEX_HOME",
                         "CLAUDE_HOME", "CLAUDE_CONFIG_DIR", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT",
                         "LANG", "LC_ALL"} or k.startswith(("SESSION_CHAT_", "SESSION_SCHEDULER_"))}
    with tempfile.TemporaryDirectory(prefix="pane-command-", dir=directory) as temp:
        job = Path(temp)
        (job / "in").write_text(input)
        argv = ["env", "-i", *(k + "=" + v for k, v in settings.items()), *args]
        script = job / "run.sh"
        script.write_text(
            'job=' + shlex.quote(str(job)) + '\ncd ' + shlex.quote(os.getcwd()) + ' || exit 1\n'
            + shlex.join(argv) + ' <"$job/in" >"$job/out" 2>"$job/err"\n'
            + 'echo "$?" >"$job/status.tmp"\nmv "$job/status.tmp" "$job/status"\n'
            + ('exec /bin/cat\n' if channel is None else '')
        )
        if channel is None:
            tmux("respawn-pane", "-k", "-t", pane, "/bin/bash", str(script))
        else:
            with os.fdopen(os.open(channel, os.O_WRONLY | os.O_NONBLOCK), "w") as stream:
                print(script, file=stream)
        deadline = time.monotonic() + timeout
        while not (job / "status").is_file():
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(args, timeout)
            time.sleep(0.03)
        return subprocess.CompletedProcess(args, int((job / "status").read_text()),
                                           (job / "out").read_text(), (job / "err").read_text())
