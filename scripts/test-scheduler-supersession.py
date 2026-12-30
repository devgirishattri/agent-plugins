#!/usr/bin/env python3
"""Cross-provider owner recovery checks in private ledgers with a fake clock,
synthetic pane ancestry and a recording transport. To reproduce the baseline
set SCHEDULER_RECOVERY_TEST_ROOT to a source archive.
"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(os.environ.get("SCHEDULER_RECOVERY_TEST_ROOT", Path(__file__).resolve().parents[1]))
OLD, NEW, ACK = "1111111111111111", "2222222222222222", "aaaaaaaaaaaaaaaa"
SUBJECT = 'b' * 40
TMUX = r'''#!/usr/bin/env bash
case "$1|${!#}" in
  'list-panes|#{pane_pid} #{pane_id}') printf '%s %%1\n' "$TEST_PID" ;;
  'display-message|#{pane_pid} #{@name}') printf '%s %s\n' "$TEST_PID" "$TEST_ACTOR" ;;
  'list-panes|#{pane_id} #{pane_dead} #{@name}')
    case "$REVIEWER" in
      unknown) exit 1 ;;
      malformed) echo invalid ;;
      live) printf '%%2 0 first\n' ;;
    esac
    printf '%%1 0 %s\n' "$TEST_ACTOR" ;;
  *) exit 1 ;;
esac
'''
DISPATCH = r'''case "${SESSION_CHAT_TASK_NOTICE:-}" in  # Chat accepts a mark only with the same file.
  *" $2") printf '%s %s\n' "$1" "${SESSION_CHAT_TASK_NOTICE%% *}" >> "$HOME/notices" ;;
esac
[ -z "${SAVE_PACKET:-}" ] || cp "$2" "$HOME/$SAVE_PACKET" || exit 1
[ "$1 ${PAUSE_OWNER:-}" != 'owner 1' ] || bash "$HOME/wait-for-owner" owner || exit 1
[ -z "${CRASH:-}" ] || kill -KILL 0
[ -z "${READ_ONLY:-}" ] || chmod 500 "$HOME/$READ_ONLY"
if [ "$1" = first ]; then
  printf '%s\n' "${PAUSE_DISPATCH:-normal}" >> "$HOME/wakes"
  if [ -n "${PAUSE_DISPATCH:-}" ]; then
    bash "$HOME/wait-for-owner" transport || exit 1
    [ "$PAUSE_DISPATCH" = success ] || exit 1
    echo 'Dispatched to first'
    echo 'Message id: cccccccccccccccc'
    exit 0
  fi
fi
''' + f'''case "$1" in
first) echo 'Uncertain dispatch'; echo "Message id: ${{FORCED_REQUEST:-{OLD}}}"; exit 4 ;;
worker) bash "$HOME/wait-for-owner" assignment || exit 1; echo 'Queued dispatch to worker' ;;
second) echo 'Submitted dispatch wake to second.'; echo "Message id: {NEW}" ;;
owner) touch "$HOME/owner-told"; echo 'Dispatched to owner'; echo "Message id: {ACK}" ;;
*) exit 1 ;;
esac
'''


class Recovery:
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix='sched-', dir='/tmp')
        self.addCleanup(box.cleanup)
        self.root = Path(box.name).resolve()
        chat = self.root / 'fake-chat'
        for path in ('tasks', 'prompts', 'locks', 'fake-chat/scripts', 'fake-chat/.codex-plugin'):
            (self.root / path).mkdir(mode=0o700, parents=True)
        (chat / '.codex-plugin/plugin.json').write_text('{"version":"0.23.0"}')
        (chat / 'scripts/dispatch-to-session.sh').write_text(DISPATCH)
        (self.root / 'wait-for-owner').write_text('''touch "$HOME/$1.ready"
for ((i=0; i<1000; i++)); do
  [ -f "$HOME/resume" ] && exit 0
  sleep 0.02
done
exit 1
''')
        for name, code in [('tmux', TMUX), ('date', """#!/usr/bin/env bash
[ -z "${REAL_CLOCK:-}" ] || exec /bin/date "$@"
case "$1" in
  +%s) echo 1700000000 ;;
  +%Y-%m-%dT*) echo 2023-11-14T22:13:20+0000 ;;
  *) exec /bin/date "$@" ;;
esac
""")]:
            path = self.root / name
            path.write_text(code)
            path.chmod(0o700)
        self.env = dict(PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                        HOME=str(self.root), TMPDIR=str(self.root), TMUX_TMPDIR=str(self.root),
                        TEST_PID=str(os.getpid()), SESSION_CHAT_ROOT_OVERRIDE=str(chat),
                        SESSION_SCHEDULER_HOME=str(self.root), TMUX='synthetic', TMUX_PANE='%1')
        self.old = self.root / 'tasks/original.json'
        self.new = self.root / 'tasks/alternate.json'

    def run_task(self, actor, helper, *args, reviewer='gone', scripts=None, **env):
        return subprocess.run(['bash', str((scripts or self.scripts) / f'task-{helper}.sh'), *args],
                              env=dict(self.env, TEST_ACTOR=actor, REVIEWER=reviewer, **env),
                              timeout=45, capture_output=True, text=True,
                              start_new_session='CRASH' in env or 'RENAME_FAULT' in env)

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def await_pause(self, job, name):
        deadline = time.monotonic() + 15
        while not (self.root / f'{name}.ready').is_file():
            if job.done():
                self.fail(f'{name} exited before barrier: {job.result()}')
            self.assertLess(time.monotonic(), deadline, f'timeout waiting for {name}')
            time.sleep(0.02)

    def prepare(self, git=False, alternate_note='change 42, tests passed', stage='execute'):
        self.dispatch = {}
        for path, reviewer, request in ((self.old, 'first', OLD), (self.new, 'second', NEW)):
            meta = dict(workflow_id='flow', scheduler_home=str(self.root))
            if git:
                meta['approval_mode'] = 'git'
            record = dict(id=path.stem, stage=stage, status='assigned', name='Verify sample',
                          assigner='owner', assignee='worker', reviewer=reviewer, meta=meta,
                          history=[dict(event='assigned', actor='owner', note='Verify sample')])
            path.write_text(json.dumps(record))
            path.chmod(0o600)
            note = 'change 42, tests passed' if request == OLD else alternate_note
            self.dispatch[request] = self.run_task('worker', 'review', path.stem,
                                                   f'REVIEW {SUBJECT} tests passed' if git else note)
            self.ok(self.dispatch[request])
            record = json.loads(path.read_text())
            self.assertEqual(record['status'], 'review')
            # The reviewer has the request, so the owner hears nothing yet.
            self.assertNotIn('last_ack', record['meta'])
            self.assertFalse((self.root / 'owner-told').exists())
            self.assertEqual(record['meta']['review_request_msg_id'], request)
        self.ok(self.run_task('second', 'done', 'alternate',
                              f'APPROVE {SUBJECT} {NEW} inspected' if git else 'independently inspected'))
        # Each notice carries its task and state for Chat.
        self.assertEqual((self.root / 'notices').read_text().splitlines(),
                         ['first original:review:1', 'second alternate:review:1', 'owner alternate:done:1'])

    def test_own_task_needs_no_message(self):
        (self.root / 'resume').touch()
        sent = self.root / 'assignment.ready'
        for path, actor in ((self.old, 'worker'), (self.new, 'owner')):
            path.write_text(json.dumps(dict(id=path.stem, name='Sample', status='created', stage='execute',
                                            assigner=actor, meta={}, history=[])))
            path.chmod(0o600)
            shown = self.ok(self.run_task(actor, 'assign', 'worker', path.stem, 'do the work'))
            self.assertEqual('own task' in shown, actor == 'worker', shown)
            self.assertEqual(sent.exists(), actor == 'owner')
            if actor == 'owner':
                self.assertEqual((self.root / 'notices').read_text(), 'worker alternate:assigned\n')
            record = json.loads(path.read_text())
            self.assertEqual((record['status'], record['assignee']), ('assigned', 'worker'))
            self.assertIn('do the work', Path(record['prompt_file']).read_text())

    def test_failed_review_request_reaches_the_owner_while_it_matters(self):
        lock = self.root / 'locks/original.lock'
        # The reviewer never got the request. A verdict can still come first, and
        # a busy ledger can refuse the record of the failure.
        for case, told in (('verdict', 'blocked'), ('busy ledger', 'review')):
            with self.subTest(case=case):
                for name in ('transport.ready', 'resume', 'notices'):
                    (self.root / name).unlink(missing_ok=True)
                self.old.write_text(json.dumps(dict(
                    id='original', stage='execute', status='assigned', name='Sample', assigner='owner',
                    assignee='worker', reviewer='first', meta={}, history=[dict(event='assigned', actor='owner', note='go')])))
                self.old.chmod(0o600)
                with concurrent.futures.ThreadPoolExecutor(1) as pool:
                    job = pool.submit(self.run_task, 'worker', 'review', 'original', 'ready',
                                      PAUSE_DISPATCH='failure', REAL_CLOCK='1', SESSION_SCHEDULER_LOCK_TIMEOUT_SECS='1')
                    try:
                        self.await_pause(job, 'transport')
                        if case == 'verdict':
                            self.ok(self.run_task('first', 'block', 'original', 'needs work'))
                        else:
                            lock.mkdir(mode=0o700)
                            (lock / 'pid').write_text(str(os.getpid()))
                    finally:
                        (self.root / 'resume').touch()
                    job.result()
                shutil.rmtree(lock, ignore_errors=True)
                notices = (self.root / 'notices').read_text().splitlines()
                self.assertEqual([line for line in notices if line.startswith('owner ')], [f'owner original:{told}:1'])
                record = json.loads(self.old.read_text())
                self.assertEqual(record['status'], told)
                if case == 'verdict':
                    self.assertEqual(record['meta']['last_ack']['event'], 'blocked')

    def test_late_review_notice_keeps_the_newer_record(self):
        self.old.write_text(json.dumps(dict(
            id='original', stage='execute', status='assigned', name='Sample', assigner='owner', assignee='worker',
            reviewer='nobody', meta={}, history=[dict(event='assigned', actor='owner', note='go')])))
        self.old.chmod(0o600)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.run_task, 'worker', 'review', 'original', 'ready', PAUSE_OWNER='1')
            try:
                self.await_pause(job, 'owner')
                self.ok(self.run_task('nobody', 'block', 'original', 'needs work'))
            finally:
                (self.root / 'resume').touch()
            self.ok(job.result())
        record = json.loads(self.old.read_text())
        self.assertEqual((record['status'], record['meta']['last_ack']['event']), ('blocked', 'blocked'))

    def recover(self, actor='owner', old=OLD, new=NEW, **env):
        return self.run_task(actor, 'block', 'original', '--supersede-review', old,
                             'alternate', new, 'first retired', **env)

    def test_abandoned_review(self):
        self.prepare()
        original = json.loads(self.old.read_text())
        replacement = self.new.read_bytes()
        self.assertEqual(original['meta']['review_dispatch_status'], 'queued')
        self.assertNotEqual(self.run_task('owner', 'block', 'original', '--force', 'retired').returncode, 0)
        self.assertEqual(json.loads(self.old.read_text()), original)
        self.ok(self.recover())
        record = json.loads(self.old.read_text())
        self.assertEqual(record['status'], 'blocked')
        self.assertEqual(record['history'][:-1], original['history'])
        self.assertEqual(record['history'][-1]['actor'], 'owner')
        self.assertEqual(record['meta']['review_request_msg_id'], OLD)
        link = record['meta']['review_supersession']
        self.assertEqual((link['replacement_task'], link['replacement_request']), ('alternate', NEW))
        self.assertFalse(link['approval_granted'])
        self.assertEqual(self.new.read_bytes(), replacement)
        status = self.ok(self.run_task('owner', 'status', 'original'))
        for field in ('alternate', OLD, NEW, 'first retired', 'approval_granted', 'false'):
            self.assertIn(field, status)
        for result in (self.recover(), self.run_task('first', 'done', 'original', '--force', 'late'),
                       self.run_task('second', 'done', 'original', 'wrong task'),
                       self.run_task('owner', 'assign', 'worker', 'original', '--force', '--prompt', 'redo')):
            self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.old.read_text()), record)

    def test_evidence_roles_and_live_original(self):
        self.prepare(git=True)
        original = self.old.read_bytes()
        replacement = self.new.read_bytes()
        for args in (dict(actor='worker'), dict(old=ACK), dict(new=ACK), dict(reviewer='live'),
                     dict(reviewer='unknown'), dict(reviewer='malformed'), dict(SESSION_SCHEDULER_FORCE='1')):
            with self.subTest(args=args):
                self.assertNotEqual(self.recover(**args).returncode, 0)
                self.assertEqual(self.old.read_bytes(), original)
        for key, value in (('assigner', 'other'), ('reviewer', 'worker'), ('status', 'review'),
                           ('contract', {}), ('workflow', 'different'), ('subject', 'c' * 40),
                           ('verdict', f'APPROVE {SUBJECT} {OLD} stale')):
            record = json.loads(replacement)
            if key == 'subject':
                record['history'][-2]['note'] = f'REVIEW {value} tests passed'
            elif key == 'verdict':
                record['history'][-1]['note'] = value
            elif key == 'workflow':
                record['meta']['workflow_id'] = value
            else:
                record[key] = value
            self.new.write_text(json.dumps(record))
            with self.subTest(key=key):
                self.assertNotEqual(self.recover().returncode, 0)
                self.assertEqual(self.old.read_bytes(), original)
        self.new.write_bytes(replacement)
        self.ok(self.recover())
        self.assertEqual(json.loads(self.old.read_text())['meta']['review_supersession']['subject'], SUBJECT)

    def test_wrong_ordinary_evidence_and_uncertain_wake(self):
        self.prepare(alternate_note='different change, tests passed')
        self.assertIn("Check delivery and pane 'first'", self.dispatch[OLD].stderr)
        self.assertNotIn('Press Enter in pane', self.dispatch[OLD].stderr)
        self.assertEqual(json.loads(self.new.read_text())['meta']['review_dispatch_status'], 'queued')
        before = self.old.read_bytes()
        result = self.recover()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('different executor evidence', result.stderr)
        self.assertEqual(self.old.read_bytes(), before)

    def test_packet_tampering_and_legacy_wire_copy(self):
        self.prepare()
        before = self.old.read_bytes()
        for task in (self.new, self.old):
            path = self.root / 'prompts' / f'{task.stem}-review.md'
            original = path.read_bytes()
            wire = original.rstrip(b'\n') + b'\n'
            self.assertEqual(json.loads(task.read_text())['meta']['review_packet_sha256'],
                             hashlib.sha256(wire).hexdigest())
            path.write_bytes(original + b'unrelated body change\n')
            with self.subTest(changed=task.stem):
                self.assertNotEqual(self.recover().returncode, 0)
                self.assertEqual(self.old.read_bytes(), before)
            path.write_bytes(original)
        legacy = json.loads(before)
        del legacy['meta']['review_packet_sha256']
        self.old.write_text(json.dumps(legacy))
        before = self.old.read_bytes()
        self.assertNotEqual(self.recover().returncode, 0)
        mailbox = self.root / 'mailbox'
        mailbox.mkdir(mode=0o700)
        self.env['SESSION_CHAT_TARGET_MESSAGES_DIR'] = str(mailbox)
        wrong = mailbox / f'1700000000-1-{OLD}-worker-to-other.md'
        wrong.write_bytes(wire)
        wrong.chmod(0o600)
        self.assertNotEqual(self.recover().returncode, 0)
        exact = mailbox / f'1700000000-1-{OLD}-worker-to-first.md'
        ambiguous = mailbox / f'1700000000-1-{OLD}-other-{OLD}-worker-to-first.md'
        wrong.rename(ambiguous)
        self.assertNotEqual(self.recover().returncode, 0)
        ambiguous.rename(exact)
        exact.write_bytes(wire + b'extra text')
        self.assertNotEqual(self.recover().returncode, 0)
        self.assertEqual(self.old.read_bytes(), before)
        exact.write_bytes(wire)
        self.ok(self.recover())

    def test_concurrent_original_verdict(self):
        self.prepare()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            owner = pool.submit(self.recover)
            reviewer = pool.submit(self.run_task, 'first', 'done', 'original', 'actual verdict')
        self.assertEqual(sum(r.result().returncode == 0 for r in (owner, reviewer)), 1)
        result = json.loads(self.old.read_text())
        self.assertEqual(len(result['history']), 3)
        if result['status'] == 'done':
            self.assertEqual(result['history'][-1]['actor'], 'first')
            self.assertNotIn('review_supersession', result['meta'])
        else:
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['history'][-1]['actor'], 'owner')

    def test_late_success_stamp(self):
        self.check_late_stamp('success')

    def test_inflight_assignment_cannot_reopen(self):
        self.prepare()
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.run_task, 'owner', 'assign', 'worker', 'original',
                              '--force', '--prompt', 'replacement assignment')
            try:
                self.await_pause(job, 'assignment')
                self.ok(self.recover())
                before = self.old.read_bytes()
            finally:
                (self.root / 'resume').touch()
            result = job.result()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('route changed during delivery', result.stderr)
        self.assertEqual(self.old.read_bytes(), before)
        self.assertFalse((self.root / 'prompts/original.md').exists())
        self.assertEqual(list((self.root / 'locks').glob('*.prompt.*')), [])

    def test_submission_during_a_reassignment_stays(self):
        self.old.write_text(json.dumps(dict(
            id='original', status='assigned', name='Sample', assigner='owner', assignee='second', reviewer='first',
            meta={}, history=[dict(event='assigned', actor='owner', note='go')])))
        self.old.chmod(0o600)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.run_task, 'owner', 'assign', 'worker', 'original', 'newer text')
            try:
                self.await_pause(job, 'assignment')
                self.ok(self.run_task('second', 'review', 'original', 'ready'))
                before = self.old.read_bytes()
            finally:
                (self.root / 'resume').touch()
            self.assertIn('task changed to review', job.result().stderr)
        self.assertEqual(self.old.read_bytes(), before)
        self.assertFalse((self.root / 'prompts/original.md').exists())

    def test_reviewer_changed_during_a_reassignment(self):
        for reviewer in ('first', None):
            for name in ('assignment.ready', 'resume'):
                (self.root / name).unlink(missing_ok=True)
            self.old.write_text(json.dumps(dict(
                id='original', stage='execute', status='assigned', name='Sample', assigner='owner', assignee='worker',
                reviewer=reviewer, meta={}, history=[dict(event='assigned', actor='owner', note='go')])))
            self.old.chmod(0o600)
            with self.subTest(reviewer=reviewer), concurrent.futures.ThreadPoolExecutor(1) as pool:
                job = pool.submit(self.run_task, 'owner', 'assign', 'worker', 'original', '--force', '--prompt', 'slow')
                try:
                    self.await_pause(job, 'assignment')
                    self.ok(self.run_task('owner', 'assign', 'second', 'original', '--reviewer', 'worker',
                                          '--force', '--prompt', 'fast'))
                    before = self.old.read_bytes()
                finally:
                    (self.root / 'resume').touch()
                self.assertIn('route changed during delivery', job.result().stderr)
                self.assertEqual(self.old.read_bytes(), before)
                self.assertIn('fast', (self.root / 'prompts/original.md').read_text())

    def test_overlapping_assignments_name_their_messages(self):
        self.prepare()
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.run_task, 'owner', 'assign', 'worker', 'original', '--force', '--prompt', 'slow')
            try:
                self.await_pause(job, 'assignment')
                shown = self.ok(self.run_task('owner', 'assign', 'second', 'original', '--force', '--prompt', 'fast'))
            finally:
                (self.root / 'resume').touch()
            self.ok(job.result())
        self.assertIn(f'Message id: {NEW}', shown)
        record = json.loads(self.old.read_text())
        self.assertEqual((record['status'], record['assignee']), ('assigned', 'worker'))
        # The helper gives no ID for the message to worker, so none is recorded.
        self.assertEqual([entry.get('message', '') for entry in record['history'][-2:]], [NEW, ''])
        self.assertNotIn('message', record['history'][-1])
        # The first assignment finished last. The saved prompt is the recorded one.
        saved = Path(record['prompt_file']).read_text()
        self.assertIn('slow', saved)
        self.assertNotIn('fast', saved)
        self.assertEqual(list((self.root / 'locks').glob('*.prompt.*')), [])

    def test_broken_assignment_keeps_the_recorded_prompt(self):
        self.prepare()
        (self.root / 'resume').touch()
        saved = self.root / 'prompts/original.md'
        saved.write_text('recorded')
        before = self.old.read_bytes()
        assign = 'assign', 'worker', 'original', '--force', '--prompt', 'new'
        # After the transport, the store refuses the ledger record or the prompt.
        for folder in ('tasks', 'prompts'):
            failed = self.run_task('owner', *assign, READ_ONLY=folder)
            (self.root / folder).chmod(0o700)
            self.assertNotEqual(failed.returncode, 0, folder)
            self.assertEqual([self.old.read_bytes(), saved.read_text()], [before, 'recorded'], folder)
        crashed = self.run_task('owner', *assign, CRASH='1')
        self.assertEqual(crashed.returncode, -signal.SIGKILL)
        self.assertEqual(saved.read_text(), 'recorded')
        draft, = (self.root / 'locks').glob('original.prompt.*')
        self.assertIn('new', draft.read_text())
        # Other commands accept the draft. Cleanup removes it with its task, but
        # not the lock of a task whose name also matches.
        record = json.loads(self.old.read_text())
        other = self.root / 'tasks/original.prompt.a.json'
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        other.write_text(json.dumps(dict(record, id='original.prompt.a', updated_at=now)))
        other.chmod(0o600)
        holder = self.root / 'locks/original.prompt.a.lock/pid'
        holder.parent.mkdir(mode=0o700)
        holder.write_text(str(os.getpid()))
        self.old.write_text(json.dumps(dict(record, updated_at='2020-01-01T00:00:00Z')))
        self.ok(self.run_task('owner', 'status', 'original'))
        self.ok(subprocess.run(['bash', str(self.scripts / 'tasks-clean.sh'), '--older-than', '30', '--apply'],
                               env=self.env, timeout=45, capture_output=True, text=True))
        self.assertEqual([path.exists() for path in (self.old, saved, draft, holder)], [False] * 3 + [True])

    def initial_assignment(self):
        self.peer = Codex.scripts if self.scripts == Claude.scripts else Claude.scripts
        self.old.write_text(json.dumps(dict(
            id='original', status='created', stage='execute', name='Sample', assigner='owner',
            reviewer='first', meta=dict(workflow_id='previous'), history=[])))
        self.old.chmod(0o600)
        (self.root / 'resume').touch()
        self.ok(self.run_task('owner', 'assign', 'worker', 'original', 'previous instructions'))
        self.prompt = self.root / 'prompts/original.md'
        self.previous = self.prompt.read_bytes()

    def assignment_fault(self, fault):
        # The other provider must be able to review the recorded assignment,
        # or refuse before submission. Capture the packet handed to Chat.
        self.initial_assignment()
        # Simulate an existing assignment from a release without prompt binding.
        legacy = json.loads(self.old.read_text())
        legacy['meta'].pop('assignment_prompt_sha256', None)
        self.old.write_text(json.dumps(legacy, indent=2) + '\n')
        for name in ('reviewed', 'renames', 'published', 'sent'):
            (self.root / name).unlink(missing_ok=True)
        self.before = self.old.read_bytes()
        self.sent = self.root / 'sent'
        self.env['REAL_MV'] = shutil.which('mv')
        shim = self.root / 'mv'
        shim.write_text(r'''#!/usr/bin/env bash
case "${!#}" in
  "$HOME/tasks/original.json") target=ledger ;;
  "$HOME/prompts/original.md") target=prompt ;;
  *) exec "$REAL_MV" "$@" ;;
esac
echo "$target" >> "$HOME/renames"
case "${RENAME_FAULT:-}:$target" in
  crash:ledger)
    "$REAL_MV" "$@" || exit 1
    kill -KILL 0 ;;
  after-$target:$target) "$REAL_MV" "$@" || exit 1; exit 1 ;;
  before-$target:$target|rollback:prompt) exit 1 ;;
  rollback:ledger) [ ! -e "$HOME/published" ] || exit 1; touch "$HOME/published" ;;
esac
exec "$REAL_MV" "$@"
''')
        shim.chmod(0o700)
        result = self.run_task('owner', 'assign', 'first', 'original', '--reviewer', 'second',
                               '--workflow', 'next', '--context', 'auto', 'replacement instructions',
                               RENAME_FAULT=fault, SAVE_PACKET='sent')
        self.assertIn(b'replacement instructions', self.sent.read_bytes())
        self.assertEqual(result.returncode, -signal.SIGKILL if fault == 'crash' else 1, result)
        return result

    def review_recorded(self, ok):
        before = self.old.read_bytes()
        task = json.loads(before)
        notices = (self.root / 'notices').read_bytes()
        result = self.run_task(task['assignee'], 'review', 'original', 'ready',
                               scripts=self.peer, SAVE_PACKET='reviewed')
        packet = self.root / 'reviewed'
        if ok:
            self.ok(result)
            expected = self.sent.read_bytes() if task['assignee'] == 'first' else self.previous
            self.assertTrue(packet.read_bytes().endswith(expected), 'sent the wrong assignment for review')
            self.assertIn(task['reviewer'] + ' original:review:', (self.root / 'notices').read_text())
        else:
            self.assertNotEqual(result.returncode, 0, 'review accepted the previous assignment prompt')
            self.assertIn('assignment prompt', result.stderr)
            self.assertIn('task-status', result.stderr)
            self.assertFalse(packet.exists())
            self.assertEqual((self.root / 'notices').read_bytes(), notices)
            self.assertEqual(self.old.read_bytes(), before)

    def test_interrupted_assignment_publication(self):
        for fault in ('crash', 'after-ledger', 'rollback'):
            with self.subTest(fault=fault):
                self.assignment_fault(fault)
                expected = ['ledger', 'prompt', 'ledger'] if fault == 'rollback' else ['ledger']
                self.assertEqual((self.root / 'renames').read_text().splitlines(), expected)
                self.assertEqual(self.prompt.read_bytes(), self.previous)
                self.review_recorded(False)
                task, old = json.loads(self.old.read_text()), json.loads(self.before)
                self.assertEqual((task['status'], task['assignee'], task['reviewer']), ('assigned', 'first', 'second'))
                self.assertEqual(task['history'][:-1], old['history'])
                self.assertEqual(task['history'][-1]['message'], OLD)
                self.assertEqual(task['started_at'], old['started_at'])
                self.assertEqual(task['meta']['workflow_id'], 'next')
                self.assertIn(str(task['meta']['handoff_file']).encode(), self.sent.read_bytes())
                self.assertEqual(task['meta']['assignment_prompt_sha256'], hashlib.sha256(self.sent.read_bytes()).hexdigest())
                # Simulate owner reconciliation with the exact accepted packet.
                self.prompt.write_bytes(self.sent.read_bytes())
                self.review_recorded(True)
                self.assertFalse((self.root / 'locks/original.lock').exists())

    def test_assignment_rename_failure(self):
        for fault in ('after-prompt', 'before-prompt', 'before-ledger'):
            with self.subTest(fault=fault):
                result = self.assignment_fault(fault)
                if fault != 'after-prompt':
                    self.assertEqual(self.old.read_bytes(), self.before)
                self.review_recorded(True)
                if fault == 'after-prompt':
                    self.assertEqual(self.prompt.read_bytes(), self.sent.read_bytes())
                    self.assertNotIn('not committed', result.stderr)
                else:
                    self.assertEqual(self.prompt.read_bytes(), self.previous)
                    self.assertEqual(json.loads(self.old.read_text())['history'][:-1], json.loads(self.before)['history'])
                self.assertIn('task-status', result.stderr)

    def test_bound_prompt_required_on_retry(self):
        self.initial_assignment()
        self.ok(self.run_task('worker', 'review', 'original', 'first note', PAUSE_DISPATCH='failure'))
        task = json.loads(self.old.read_text())
        self.assertEqual(task['status'], 'review')
        self.assertTrue(task['meta']['review_dispatch_error'])
        self.prompt.unlink()
        self.review_recorded(False)
        self.prompt.write_bytes(self.previous + b'wrong instructions\n')
        self.review_recorded(False)
        self.prompt.write_bytes(self.previous)
        self.review_recorded(True)
        self.assertIn('first note', (self.root / 'reviewed').read_text())
        self.assertEqual(json.loads(self.old.read_text())['history'], task['history'])

    def test_bound_prompt_path_and_digest(self):
        self.initial_assignment()
        before = self.old.read_bytes()
        for field in ('path', 'digest'):
            with self.subTest(field=field):
                task = json.loads(before)
                if field == 'path':
                    task['prompt_file'] = str(self.root / 'prompts/../sample.md')
                else:
                    task['meta']['assignment_prompt_sha256'] = None
                self.old.write_text(json.dumps(task))
                self.review_recorded(False)
        self.old.write_bytes(before)
        self.review_recorded(True)

    def test_forced_plan_review_binds_fresh_request(self):
        self.prepare(stage='plan')
        self.ok(self.run_task('first', 'block', 'original', 'revise plan'))
        previous = json.loads(self.old.read_text())
        current = 'dddddddddddddddd'
        result = self.run_task('worker', 'review', 'original', '--force', 'revised plan',
                               FORCED_REQUEST=current)
        record = json.loads(self.old.read_text())
        self.assertEqual(record['history'][:-1], previous['history'])
        self.assertEqual(record['meta']['review_request_msg_id'], current, result.stderr)
        self.ok(result)
        self.assertEqual(record['meta']['review_dispatch_attempts'], 1)
        packet = (self.root / 'prompts/original-review.md').read_bytes()
        self.assertEqual(record['meta']['review_packet_sha256'],
                         hashlib.sha256(packet.rstrip(b'\n') + b'\n').hexdigest())
        self.assertNotEqual(record['meta']['review_packet_sha256'],
                            previous['meta']['review_packet_sha256'])

    def test_late_failure_stamp(self):
        self.check_late_stamp('failure')

    def test_stale_round_and_retry_after_known_failure(self):
        self.check_late_stamp('failure', new_round=True)

    def check_late_stamp(self, outcome, new_round=False):
        self.prepare()
        # Start just before the first stamp. A retry reaches transport but
        # pauses before reporting success/failure to the worker.
        stamped = self.old.read_bytes()
        record = json.loads(stamped)
        for key in list(record['meta']):
            if key.startswith('review_'):
                del record['meta'][key]
        self.old.write_text(json.dumps(record))
        wakes = self.root / 'wakes'
        wakes.write_text('')
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.run_task, 'worker', 'review', 'original', 'retry',
                              PAUSE_DISPATCH=outcome)
            try:
                self.await_pause(job, 'transport')
                attempts = [self.run_task('worker', 'review', 'original', 'overlapping retry',
                                          scripts=peer.scripts) for peer in (Claude, Codex)]
                # Also simulate a stamp by an older writer that does not
                # participate in the shared review dispatch lock.
                if new_round:
                    # Reproduce a later, still unstamped review while reusing
                    # the actor, timestamp and evidence from the prior cycle.
                    record['history'].extend([dict(event='blocked', actor='first', note='revise'),
                                              *record['history']])
                    self.old.write_text(json.dumps(record))
                else:
                    if not json.loads(self.old.read_text())['meta'].get('review_dispatched_at'):
                        self.old.write_bytes(stamped)
                    self.ok(self.recover())
                expected = self.old.read_bytes()
            finally:
                (self.root / 'resume').touch()
            late = job.result()
        if not new_round:
            self.assertEqual(json.loads(self.old.read_text())['meta']['review_request_msg_id'], OLD)
        self.assertEqual(self.old.read_bytes(), expected)
        self.assertEqual(wakes.read_text().splitlines(), [outcome])
        self.assertIn('Check task-status original and Chat delivery. Recipient receipt is unconfirmed. Do not resend.',
                      late.stderr)
        for stale in ('re-run /task-review', 'notify the reviewer manually', 'task remains in review',
                      'was delivered to', 'routed to reviewer', 'Reviewer: approve', 'Dispatched to first'):
            self.assertNotIn(stale, late.stderr + late.stdout)
        self.assertEqual(late.returncode, 0 if self.scripts == Claude.scripts else 1)
        diagnostics = [json.loads(line[5:]) for line in late.stderr.splitlines() if line.startswith('DIAG ')]
        reasons = (['sched.review.record_failed'] if outcome == 'success' else
                   ['sched.review.dispatch_failed', 'sched.bookkeeping.reviewer_metadata_failed'])
        self.assertEqual([item['reason'] for item in diagnostics], reasons)
        self.assertTrue(all(item['notification']['persisted'] == 'unknown' for item in diagnostics))
        if outcome == 'success':
            self.assertEqual(diagnostics[0]['request'], 'cccccccccccccccc')
        for attempt in attempts:
            self.assertNotEqual(attempt.returncode, 0)
            self.assertIn('Do not resend', attempt.stderr)
        self.assertFalse((self.root / 'locks/review/original.lock').exists())
        if new_round:
            self.ok(self.run_task('worker', 'review', 'original', 'retry'))
            self.assertEqual(json.loads(self.old.read_text())['meta']['review_request_msg_id'], OLD)
            self.assertEqual(wakes.read_text().splitlines(), ['failure', 'normal'])
            self.ok(self.recover())

    def pause_before_lock(self):
        shim = self.root / 'mkdir'
        self.env['REAL_MKDIR'] = shutil.which('mkdir')
        shim.write_text('''#!/usr/bin/env bash
if [ -n "${PAUSE_BEFORE_LOCK:-}" ] && [ "${!#}" = "$HOME/locks/original.lock" ]; then
  bash "$HOME/wait-for-owner" "$PAUSE_BEFORE_LOCK" || exit 1
fi
exec "$REAL_MKDIR" "$@"
''')
        shim.chmod(0o700)

    def test_reassignment_during_review_preflight(self):
        self.initial_assignment()
        self.ok(self.run_task('owner', 'assign', 'second', 'original', 'first round'))
        (self.root / 'resume').unlink()
        self.pause_before_lock()
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.run_task, 'second', 'review', 'original', 'first round complete',
                              scripts=self.peer, PAUSE_BEFORE_LOCK='review')
            try:
                self.await_pause(job, 'review')
                self.ok(self.run_task('owner', 'assign', 'second', 'original', 'new round'))
                current = self.old.read_bytes()
            finally:
                (self.root / 'resume').touch()
            self.assertNotEqual(job.result().returncode, 0)
        self.assertEqual(self.old.read_bytes(), current)
        self.assertFalse((self.root / 'prompts/original-review.md').exists())
        self.ok(self.run_task('second', 'review', 'original', 'new round complete', scripts=self.peer))
        self.assertIn('new round', (self.root / 'prompts/original-review.md').read_text())

    def test_late_forced_verdict_and_attach(self):
        self.prepare()
        # Pause after actor/argv/status preflight but before taking the task
        # lock. An owner decision must survive both competing verdicts.
        self.pause_before_lock()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = {op: pool.submit(self.run_task, 'first', op, 'original', '--force', 'late',
                                    PAUSE_BEFORE_LOCK=op) for op in ('done', 'block')}
            try:
                for op, job in jobs.items():
                    self.await_pause(job, op)
                self.ok(self.recover())
                superseded = self.old.read_bytes()
            finally:
                (self.root / 'resume').touch()
            for job in jobs.values():
                self.assertNotEqual(job.result().returncode, 0)
        self.assertEqual(self.old.read_bytes(), superseded)
        # Use a synthetic repository with one fixture check. No user Git
        # settings, repository or commit are needed to exercise attach.
        git = self.root / 'git'
        git.write_text('''#!/usr/bin/env bash
case "$3" in
  show) cat "$2/check.sh" ;;
  rev-parse) if [ "$4" = --show-toplevel ]; then echo "$2"; else echo sample; fi ;;
  ls-files) printf 'check.sh\\0' ;;
  *) exit 1 ;;
esac
''')
        git.chmod(0o700)
        repo = self.root / 'sample'
        repo.mkdir(mode=0o700)
        (repo / 'check.sh').write_text('exit 0\n')
        spec = self.root / 'contract.json'
        spec.write_text(json.dumps(dict(schema_version=1, repository=str(repo), ttl_seconds=600,
                                        max_attempts=2, checks=[dict(id='unit', script='check.sh',
                                                                     args=[], timeout_seconds=5)])))
        def attach(task):
            return self.run_task('owner', 'contract', 'attach', task, '--spec', str(spec))
        self.assertNotEqual(attach('original').returncode, 0)
        self.assertEqual(self.old.read_bytes(), superseded)
        fresh = self.root / 'tasks/fresh.json'
        fresh.write_text(json.dumps(dict(id='fresh', status='created', assigner='owner', reviewer='first',
                                         history=[])))
        fresh.chmod(0o600)
        self.ok(attach('fresh'))
        self.assertIn('contract', json.loads(fresh.read_text()))


class Claude(Recovery, unittest.TestCase):
    scripts = ROOT / 'plugins/session-scheduler/scripts'


class Codex(Recovery, unittest.TestCase):
    scripts = ROOT / 'codex/plugins/session-scheduler/scripts'


if __name__ == '__main__':
    unittest.main()
