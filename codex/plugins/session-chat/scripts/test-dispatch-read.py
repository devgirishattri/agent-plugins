#!/usr/bin/env python3
"""Real file dispatch -> incoming hint -> strict-v1 decision -> complete read.

Synthetic tmux cat sinks only: no models, consumer workspaces or user stores.
Run from either provider's source tree; the sibling workspace plugin supplies
the validated plan and policy. This is intentionally a cross-plugin contract.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent.parent / 'session-workspace' / 'scripts'
sys.path.insert(0, str(WORKSPACE))
from tmux_sandbox import Sandbox  # noqa: E402


sys.path.insert(0, str(next(parent / 'scripts' for parent in HERE.parents if (parent / 'scripts/tmux_test_fixtures.py').is_file())))
from tmux_test_fixtures import run_in_pane  # noqa: E402


class QueuedHook(unittest.TestCase):
    def test_registered_events_with_and_without_json_decoders(self):
        hooks = json.loads((HERE.parent / 'hooks/hooks.json').read_text())['hooks']
        with tempfile.TemporaryDirectory(prefix='chat-decoder-', dir='/tmp') as tmp:
            root = Path(tmp)
            (root / 'scripts').mkdir()
            (root / 'scripts/lib.sh').write_text(
                "get_my_name() { echo sample-owner; }\n"
                "ensure_messages_dir() { :; }\n"
                "inbox_candidates() { printf 'abcdef01\\tsend\\tsample-peer\\tqueued notice\\n'; }\n"
                "claim_inbox_ids() { echo claimed >> \"$SESSION_CHAT_TARGET_MESSAGES_DIR/receipt\"; }\n"
                "log_reply_ids() { :; }\narchive_message() { :; }\n"
            )
            for decoder in ('jq', 'python3', 'perl', 'none'):
                if decoder != 'none' and not shutil.which(decoder):
                    continue
                commands = root / decoder
                commands.mkdir()
                for tool in ('cat', 'tr', 'wc', 'sed', 'head', 'iconv', decoder):
                    if tool != 'none' and shutil.which(tool):
                        (commands / tool).symlink_to(shutil.which(tool))
                env = dict(PATH=str(commands), PLUGIN_ROOT=tmp, TMUX='sample',
                           SESSION_CHAT_TARGET_MESSAGES_DIR=tmp, LC_ALL='C')
                for event, active in (('UserPromptSubmit', False), ('Stop', False), ('Stop', True)):
                    with self.subTest(decoder=decoder, event=event, active=active):
                        receipt = root / 'receipt'
                        if receipt.exists():
                            receipt.unlink()
                        command = shlex.split(hooks[event][0]['hooks'][0]['command'])
                        self.assertEqual(command[:2], ['bash', '$PLUGIN_ROOT/scripts/detect-incoming-message.sh'])
                        result = subprocess.run(['/bin/bash', str(HERE / 'detect-incoming-message.sh'), *command[2:]],
                                                input=json.dumps(dict(hook_event_name=event, stop_hook_active=active), indent=2),
                                                env=env, text=True, capture_output=True, timeout=5)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        if event == 'Stop' and (active or decoder == 'none'):
                            self.assertEqual(result.stdout, '')
                            self.assertFalse(receipt.exists())
                        else:
                            notice = json.loads(result.stdout)
                            if event == 'Stop':
                                self.assertEqual(notice['decision'], 'block')
                            else:
                                self.assertEqual(notice['hookSpecificOutput']['hookEventName'], event)
                            self.assertEqual(receipt.read_text(), 'claimed\n')


class DispatchRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='dispatch-read-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.sandbox = Sandbox()
        self.addCleanup(self.sandbox.teardown)
        self.env = self.sandbox.env({k: v for k, v in os.environ.items()
                                     if not k.startswith(('SESSION_', 'KNOWLEDGE_'))})
        self.env.update(TMPDIR=str(self.sandbox.tmpdir), XDG_STATE_HOME=str(self.root / 'state'))
        self.messages = self.root / "it's messages"
        self.messages.mkdir(mode=0o700)
        for name in ('component-a', '.agent-workspace', 'claude-home', 'codex-home'):
            (self.root / name).mkdir()
        cfg = json.loads((WORKSPACE / 'fixtures/valid/harness-v2.json').read_text())
        cfg['stores']['overrides'] = {'messages': str(self.messages)}
        self.config = self.root / '.agent-workspace/workspace.json'
        self.config.write_text(json.dumps(cfg))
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

    def tmux(self, *args):
        result = self.sandbox.tmux(*args, env=self.env, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def probe(self, role, limit):
        name = 'harness-sample-component-' + role
        env = dict(self.env, TMUX_PANE=self.panes[self.master])
        result = run_in_pane(self.tmux, self.panes[self.master],
                             ['bash', str(HERE / 'dispatch-to-session.sh'), name, str(self.draft)], env, self.root, timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.draft.exists(), result.stdout + result.stderr)
        self.assertIn('Removed delivered draft:', result.stdout)
        files = list(self.messages.glob('*-to-' + name + '.md'))
        self.assertEqual(len(files), 1)
        delivered = files[0]
        self.assertEqual(delivered.read_bytes(), self.body)
        uid = re.match(r'^[0-9]+-[0-9]+-([a-f0-9]{8,16})-', delivered.name).group(1)
        prompt = '[from:%s pane:%s msg:%s id:%s] dispatch (20 KB) — read msg file id:%s' % (
            self.master, self.panes[self.master], delivered, uid, uid)
        env.update(TMUX_PANE=self.panes[name], SESSION_CHAT_DISPATCH_INLINE_MAX=str(limit))
        hook = run_in_pane(self.tmux, self.panes[name], ['bash', str(HERE / 'detect-incoming-message.sh')], env, self.root,
                           input=json.dumps({'hook_event_name': 'UserPromptSubmit', 'prompt': prompt}), timeout=20)
        self.assertEqual(hook.returncode, 0, hook.stderr)
        output = json.loads(hook.stdout)
        text = output.get('systemMessage', output.get('hookSpecificOutput', {}).get('additionalContext', ''))
        header, separator, inline = text.partition('Task content follows:')
        self.assertTrue(separator, text[:500])
        match = re.search(r'Full task read command: (cat [^\n]+)', header)
        self.assertIsNotNone(match, header)
        command = match.group(1).strip()
        self.assertEqual(shlex.split(command), ['cat', str(delivered)])
        self.assertNotIn('END-OF-20K-DISPATCH-PROBE', inline)
        self.assertIn('truncated', inline)
        if limit == 6000:
            self.assertIn('run the cat command above', inline)
        # A real validated plan, not a hand-constructed Context, authorizes the
        # exact command emitted by the incoming hook for this receiving role.
        env.update(SESSION_WORKSPACE_CONFIG=str(self.config), SESSION_WORKSPACE_PROJECT_ROOT=str(self.root),
                   SESSION_WORKSPACE_PANE_NAME=name, SESSION_WORKSPACE_ROLE=role,
                   SESSION_WORKSPACE_PANE_CWD=str(self.root / 'component-a'), SESSION_WORKSPACE_HARNESS_MODE='enforce')
        payload = {'tool_name': 'Bash', 'tool_input': {'command': command}}
        decision = subprocess.run(['python3', '-B', str(WORKSPACE / 'harness-policy.py'), '--decision-json'],
                                  env=env, input=json.dumps(payload), capture_output=True, text=True, timeout=30)
        self.assertEqual(decision.returncode, 0, decision.stderr)
        parsed = json.loads(decision.stdout)
        self.assertEqual((parsed['decision'], parsed['rule']), ('allow', 'coordination.message_read'), parsed)
        read = subprocess.run(['bash', '-c', command], cwd=self.root / 'component-a', env=env,
                              capture_output=True, timeout=10)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(read.stdout, self.body)
        # Negative control: the identical file is not readable as the other
        # receiving role. Its filename identity cannot be borrowed.
        other = 'reviewer' if role == 'executor' else 'executor'
        env.update(SESSION_WORKSPACE_PANE_NAME='harness-sample-component-' + other, SESSION_WORKSPACE_ROLE=other)
        denied = subprocess.run(['python3', '-B', str(WORKSPACE / 'harness-policy.py'), '--decision-json'],
                                env=env, input=json.dumps(payload), capture_output=True, text=True, timeout=30)
        parsed = json.loads(denied.stdout)
        self.assertEqual((parsed['decision'], parsed['rule']), ('deny', 'coordination.message_read'), parsed)

    def test_review_uses_verified_scheduler_copy(self):
        """A real cross-pane dispatch. A private copy is sufficient without peer reads."""
        executor = 'harness-sample-component-executor'
        reviewer = 'harness-sample-component-reviewer'
        home = self.root / 'ledger'
        for folder in ('prompts', 'tasks'):
            (home / folder).mkdir(parents=True, mode=0o700)
        self.env['SESSION_SCHEDULER_HOME'] = str(home)
        packet = home / 'prompts/sample-review.md'
        payload = f"Review requested — task sample: example\nSubmitted by: {executor}\nNote (e.g. commit SHA): target\n\n" + "x"*20000 + "\nEND-OF-REVIEW\n"
        packet.write_text(payload)
        packet.chmod(0o600)
        def call(pane, args, stdin=""):
            env = dict(self.env, TMUX_PANE=self.panes[pane])
            return run_in_pane(self.tmux, self.panes[pane], ['bash', *args], env, self.root, input=stdin, timeout=35)
        dispatch = call(executor, [str(HERE / 'dispatch-to-session.sh'), reviewer, str(packet)])
        self.assertEqual(dispatch.returncode, 0, dispatch.stderr)
        uid = re.search(r'^Message id: ([0-9a-f]{8,16})$', dispatch.stdout, re.M)[1]
        path = next(self.messages.glob(f'*-{uid}-{executor}-to-{reviewer}.md'))
        task = dict(id="sample", status="review", assigner=self.master, assignee=executor, reviewer=reviewer,
                    history=[dict(event='review', actor=executor, note='target')],
                    meta=dict(review_request_msg_id=uid, review_prompt_file=str(packet), review_dispatch_status='delivered'))
        (home / 'tasks/sample.json').write_text(json.dumps(task))
        prompt = f"[from:{executor} pane:{self.panes[executor]} msg:{path} id:{uid}] dispatch (20 KB) id:{uid}"
        hook = call(reviewer, [str(HERE / 'detect-incoming-message.sh')],
                    json.dumps(dict(hook_event_name="UserPromptSubmit", prompt=prompt)))
        result = json.loads(hook.stdout)
        text = result.get("systemMessage", result.get("hookSpecificOutput", {}).get("additionalContext", ""))
        expected = hashlib.sha256(payload.encode()).hexdigest()
        self.assertIn(f"task-status sample --review-delivery {path.name} {expected}", text[:1400])
        self.assertNotIn("Full task read command:", text)
        self.assertNotIn('xxxx', text)
        status = [str(HERE.parents[1]/'session-scheduler/scripts/task-status.sh'), 'sample', '--review-delivery', path.name, expected]
        view = call(reviewer, status)
        self.assertEqual(view.returncode, 0, view.stderr)
        self.assertEqual(view.stdout, f"Review request\t{uid}\n" + payload)
        self.assertNotEqual(call(executor, status).returncode, 0)
        forwarded = call(self.master, [str(HERE / 'dispatch-to-session.sh'), '--reply-to', uid, reviewer, str(packet)])
        self.assertEqual(forwarded.returncode, 0, forwarded.stderr)
        relay_id = re.search(r'^Message id: ([0-9a-f]{8,16})$', forwarded.stdout, re.M)[1]
        self.assertNotEqual(relay_id, uid)
        relay = next(self.messages.glob(f'*-{relay_id}-{self.master}-to-{reviewer}.md'))
        incoming = f"[from:{self.master} pane:{self.panes[self.master]} msg:{relay} id:{relay_id}] dispatch"
        again = call(reviewer, [str(HERE/'detect-incoming-message.sh')],
                     json.dumps(dict(hook_event_name="UserPromptSubmit", prompt=incoming)))
        self.assertEqual(relay.read_text(), f"[re:{uid}] " + payload)
        wire_sha = hashlib.sha256(relay.read_bytes()).hexdigest()
        self.assertIn(f"--review-delivery {relay.name} {wire_sha}", again.stdout)
        self.assertNotIn("xxxx", again.stdout)
        recovered = call(reviewer, status[:3] + [relay.name, wire_sha])
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(recovered.stdout, view.stdout)
        task["meta"]["review_request_msg_id"] = relay_id
        (home / 'tasks/sample.json').write_text(json.dumps(task))
        self.assertNotEqual(call(reviewer, status[:3] + [relay.name, wire_sha]).returncode, 0)
        task["meta"]["review_request_msg_id"] = uid
        (home / 'tasks/sample.json').write_text(json.dumps(task))
        relay.write_text("changed")
        self.assertNotEqual(call(reviewer, status[:3] + [relay.name, wire_sha]).returncode, 0)
        packet.write_text(payload + "changed")
        self.assertNotEqual(call(reviewer, status).returncode, 0)

    def test_executor_default_inline_limit(self):
        self.probe('executor', 6000)

    def test_reviewer_default_inline_limit(self):
        self.probe('reviewer', 6000)

    def test_executor_outer_context_limit(self):
        self.probe('executor', 40000)

    def test_reviewer_outer_context_limit(self):
        self.probe('reviewer', 40000)


if __name__ == '__main__':
    unittest.main(verbosity=2)
