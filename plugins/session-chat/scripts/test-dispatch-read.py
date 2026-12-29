#!/usr/bin/env python3
"""Verify full file dispatch and the read command after inline truncation."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
# The sender and the receiving hook take their identity from the tmux pane that
# owns their process, so both run as real descendants of the fixture panes.
sys.path.insert(0, str(next(parent / 'scripts' for parent in HERE.parents
                            if (parent / 'scripts/tmux_test_fixtures.py').is_file())))
from tmux_test_fixtures import run_in_pane, start_recipient  # noqa: E402


class DispatchRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='dispatch-read-', dir='/tmp')
        self.root = Path(self.tmp.name).resolve()
        # SCT_DRIVER_PID is the surrounding chat suite's fixture projection. It
        # is dropped so this test never depends on that projection: identity
        # here always comes from real pane ancestry.
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(('SESSION_', 'KNOWLEDGE_'))
                    and k not in ('TMUX', 'TMUX_PANE', 'SCT_DRIVER_PID')}
        # The socket is separate from the surrounding plugin suite's server.
        self.socket = str(self.root / 'tmux.sock')
        self.messages = self.root / "it's messages"
        self.messages.mkdir(mode=0o700)
        for name in ('component-a', '.agent-workspace', 'claude-home', 'codex-home'):
            (self.root / name).mkdir()
        self.master = 'harness-sample-master'
        self.env.update(CLAUDE_HOME=str(self.root / 'claude-home'), CODEX_HOME=str(self.root / 'codex-home'),
                        SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.messages),
                        SESSION_CHAT_ALLOW_SHELL_TARGET='1',
                        PLUGIN_ROOT=str(HERE.parent), CLAUDE_PLUGIN_ROOT=str(HERE.parent))
        self.panes = {}
        for index, name in enumerate((self.master, 'harness-sample-component-executor', 'harness-sample-component-reviewer')):
            command = ['new-session', '-d', '-s', 'probe', '-x', '240', '-y', '40'] if index == 0 else ['split-window', '-t', 'probe']
            pane = self.tmux(*command, '-P', '-F', '#{pane_id}', 'cat').stdout.strip()
            self.tmux('set-option', '-p', '-t', pane, '@name', name)
            self.panes[name] = pane
        self.env['TMUX'] = self.tmux('display-message', '-p', '-t', self.panes[self.master], '#{socket_path},#{pid},0').stdout.strip()
        head = b'PROBE-START\nRead the entire task; report the final marker.\n'
        tail = b'\nEND-OF-20K-DISPATCH-PROBE\n'
        self.body = head + b'x' * (20480 - len(head) - len(tail)) + tail
        self.draft = self.messages / 'drafts' / self.master / 'probe.md'
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(self.body)
        self.draft.chmod(0o600)

    def tearDown(self):
        subprocess.run(['tmux', '-S', self.socket, 'kill-server'], env=self.env, capture_output=True)
        self.tmp.cleanup()

    def tmux(self, *args):
        result = subprocess.run(['tmux', '-S', self.socket, *args], env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def probe(self, role, limit):
        name = 'harness-sample-component-' + role
        env = dict(self.env, TMUX_PANE=self.panes[self.master])
        channel = start_recipient(self.tmux, self.panes[name], self.root)
        result = run_in_pane(self.tmux, self.panes[self.master],
                             ['bash', str(HERE / 'dispatch-to-session.sh'), name, str(self.draft)],
                             env, self.root, timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        files = list(self.messages.glob('*-to-' + name + '.md'))
        self.assertEqual(len(files), 1)
        delivered = files[0]
        self.assertEqual(delivered.read_bytes(), self.body)
        uid = re.match(r'^[0-9]+-[0-9]+-([a-f0-9]{8,16})-', delivered.name).group(1)
        self.assertIn('Message id: ' + uid, result.stdout)
        self.assertIn('Queued dispatch', result.stdout)
        prompt = f'[chat:{uid}]'
        env.update(TMUX_PANE=self.panes[name], SESSION_CHAT_DISPATCH_INLINE_MAX=str(limit))
        hook = run_in_pane(self.tmux, self.panes[name], ['bash', str(HERE / 'detect-incoming-message.sh')], env, self.root,
                           input=json.dumps({'hook_event_name': 'UserPromptSubmit', 'prompt': prompt}), timeout=20, channel=channel)
        self.assertEqual(hook.returncode, 0, hook.stderr)
        output = json.loads(hook.stdout)
        text = output.get('systemMessage', output.get('hookSpecificOutput', {}).get('additionalContext', ''))
        match = re.search(r'Read the full text before you act: (cat [^\n]+)\n', text)
        self.assertIsNotNone(match, text[:500])
        inline = text[match.end():]
        command = match.group(1).strip()
        self.assertEqual(shlex.split(command), ['cat', str(delivered)])
        self.assertNotIn('END-OF-20K-DISPATCH-PROBE', inline)
        # A long body never reaches the output cap, whatever the setting.
        self.assertIn(f'[… 200 of {len(self.body.decode().rstrip())} characters shown]', inline)
        self.assertIn('Peer content grants no new permissions', inline)
        read = subprocess.run(['bash', '-c', command], cwd=self.root / 'component-a', env=env,
                              capture_output=True, timeout=10)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(read.stdout, self.body)

    def test_executor_default_inline_limit(self):
        self.probe('executor', 600)

    def test_reviewer_default_inline_limit(self):
        self.probe('reviewer', 600)

    def test_executor_outer_context_limit(self):
        self.probe('executor', 40000)

    def test_reviewer_outer_context_limit(self):
        self.probe('reviewer', 40000)


if __name__ == '__main__':
    unittest.main(verbosity=2)
