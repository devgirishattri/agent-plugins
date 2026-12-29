#!/usr/bin/env python3
"""Disposable cross-provider delivery tests. Set CHAT_RECEIPT_TEST_ROOT to
a source archive to replay the first two regressions against an older tree.
Neither the pane fixture nor the fake clock contacts real sessions.
"""
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(os.environ.get("CHAT_RECEIPT_TEST_ROOT", Path(__file__).resolve().parents[1]))
PROVIDERS = (ROOT / 'plugins/session-chat', ROOT / 'codex/plugins/session-chat')
NAMES = ('unused', 'owner', 'reviewer', 'replacement', 'assigner')
OLD, NEW, OTHER, TASK = ('1' * 16, '2' * 16, '3' * 16, '4' * 16)
TMUX = r'''#!/usr/bin/env bash
names=(unused owner reviewer replacement assigner)
case "$1|${!#}" in
  'list-panes|#{pane_pid} #{pane_id}') printf '%s %s\n' "$TEST_PID" "$TMUX_PANE" ;;
  'list-panes|#{pane_id}'$'\t''#{@name}')
    for i in 1 2 3 4; do [ "$i" = "${RETIRED:-}" ] || printf '%%%s\t%s\n' "$i" "${names[i]}"; done ;;
  'list-panes|#{pid} #{pane_id}')
    [ -z "${DISCONNECTED:-}" ] || exit 1
    for i in 1 2 3 4; do [ "$i" = "${RETIRED:-}" ] || printf '77 %%%s\n' "$i"; done ;;
  'display-message|#{pane_current_command}') echo codex ;;
  'display-message|'*'#{cursor_x}'*)
    i=${4#%}
    width=40 y=0
    [ -z "${BUSY:-}" ] || y=$((y+1))
    [ -z "${DIALOG:-}" ] || y=$((y+1))
    if [ -n "${RESIZE:-}" ]; then
      n=0
      [ ! -f "$HOME/frames" ] || read -r n < "$HOME/frames"
      [ "$n" -lt 2 ] || width=39
      echo $((n+1)) > "$HOME/frames"
    fi
    suffix=''
    [[ "${!#}" != *'#{pane_synchronized}'* ]] || suffix=' 0 :::'
    printf '77 %s %s %s %s codex %s 6 2 %s %s 0 1 0 1%s\n' \
      "$EPOCH" "$4" "$TEST_PID" "${names[i]}" "$width" "$y" "${COPY_MODE:-1}" "$suffix" ;;
  'capture-pane|'*)
    [ -z "${BUSY:-}" ] || echo 'Working (esc to interrupt)'
    [ -z "${DIALOG:-}" ] || echo "$DIALOG"
    printf '› %s\n' "${DRAFT:-}" ;;
  'display-message|#{@name} #{@session_chat_turn}')
    printf '%s %s\n' "${names[${4#%}]}" "$(cat "$HOME/turn$4" 2>/dev/null)" ;;
  'set-option|'*) [ "$2 $3" = '-p -t' ] && printf '%s' "$6" > "$HOME/${5#@session_chat_}$4" ;;
  'send-keys|'*) echo unexpected >> "$HOME/keys"; exit 1 ;;
  'display-message|#{pane_pid} #{@name}') printf '%s %s\n' "$TEST_PID" "$SESSION_CHAT_PANE_NAME" ;;
  'display-message|#{pid} #{session_created} #{pane_id} #{pane_pid} #{@name}')
    i=${4#%}
    [ "$i" != "${RETIRED:-}" ] || exit 1
    printf '77 %s %s %s %s\n' "$EPOCH" "$4" "$TEST_PID" "${names[i]}" ;;
  *) exit 1 ;;
esac
'''
CLOCK = '''#!/usr/bin/env bash
if [ "$1" != +%s ]; then exec /bin/date "$@"; fi
if [ -f "$HOME/clock" ]; then cat "$HOME/clock"; else echo "$FAKE_NOW"; fi
'''


class Receipt:
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='receipt-', dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.mail = self.root / 'mail'
        for name, code in (('tmux', TMUX), ('date', CLOCK)):
            tool = self.root / name
            tool.write_text(code)
            tool.chmod(0o700)
        self.env = dict(PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                        HOME=temp.name, TMUX_TMPDIR=temp.name, TMPDIR=temp.name,
                        TMUX='isolated', TEST_PID=str(os.getpid()), EPOCH='100',
                        FAKE_NOW='10000', SESSION_CHAT_TARGET_MESSAGES_DIR=str(self.mail))
        self.queue = self.mail / 'queue/reviewer.tsv'

    def call(self, pane, *args, stdin='', epoch='100', check=True, provider=None, stdout=subprocess.PIPE):
        provider = provider or self.provider
        env = dict(self.env, TMUX_PANE=f'%{pane}', SESSION_CHAT_PANE_NAME=NAMES[pane], EPOCH=epoch,
                   CLAUDE_PLUGIN_ROOT=str(provider), PLUGIN_ROOT=str(provider))
        result = subprocess.run(['bash', *args], env=env, input=stdin, text=True,
                                stdout=stdout, stderr=subprocess.PIPE, timeout=45)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout

    def send(self, uid, body, to=2, sender=1, kind='send', check=True):
        # Use the actual sending provider's queue API, including its ancestry
        # projection and provider-specific lock. The old API lacks a binding.
        code = r'''
source "$PLUGIN_ROOT/scripts/lib.sh"
if declare -F delivery_enqueue >/dev/null; then
  target=$(delivery_identity "$1" "$2") || exit 1
  delivery_enqueue "$2" "$3" "$4" "$SESSION_CHAT_PANE_NAME" "$5" "$MESSAGES_DIR" "$target" "$TMUX_PANE"
else
  enqueue_message "$2" "$3" "$4" "$SESSION_CHAT_PANE_NAME" "$5" && mark_message_ready "$2" "$3"
fi'''
        self.call(sender, '-c', code, 'enqueue', f'%{to}', NAMES[to], uid, kind, str(body),
                  provider=self.peer, check=check)

    def hook(self, pane=2, wake=None, event=None, **kwargs):
        event = event or dict(hook_event_name='Stop')
        if wake:
            event = dict(hook_event_name='UserPromptSubmit', prompt=wake)
        return self.call(pane, self.provider / 'scripts/detect-incoming-message.sh', event['hook_event_name'],
                         stdin=json.dumps(event), **kwargs)

    def status(self, uid, *args, actor=1, **kwargs):
        return self.call(actor, self.peer / 'scripts/delivery-status.sh', uid, *args,
                         provider=self.peer, **kwargs)

    def test_send_length_guard(self):
        self.env['SESSION_CHAT_SEND_MAX_LEN'] = '20000'
        command = self.peer / 'scripts/send-message.sh'
        self.call(1, command, 'reviewer', 'x' * 9001, provider=self.peer, check=False)
        self.assertFalse(self.queue.exists())
        self.assertFalse((self.root / 'keys').exists())
        body = 'x' * 8990 + '-full-tail'
        self.call(1, command, 'reviewer', body, provider=self.peer)
        self.assertIn(body, self.hook())

    def test_preexisting_oversized_row_has_no_partial_receipt(self):
        self.send(OLD, 'previous-limit')
        self.queue.write_text(self.queue.read_text().replace('previous-limit', 'start-secret' + 'x'*12000 + '-tail'))
        self.send(NEW, 'ordinary')
        output = self.hook()
        self.assertNotIn('start-secret', output[:200])
        self.assertIn('ordinary', output)
        self.assertIn('state=oversized', self.status(OLD))
        self.assertIn(OLD, self.queue.read_text())
        self.assertIn('state=received', self.status(NEW))

    def test_duplicate_row_cannot_block_healthy_work(self):
        self.send(OLD, 'ambiguous')
        row = self.queue.read_text()
        self.queue.write_text(row + row)
        self.send(NEW, 'ordinary')
        output = self.hook()
        self.assertIn('ordinary', output)
        self.assertNotIn('ambiguous', output)
        self.assertIn('state=unsafe-row', self.status(OLD))
        self.assertEqual(self.queue.read_text(), row + row)
        self.assertEqual('', self.hook())

    def test_hold_and_expiry_during_selection(self):
        # Pause the copied fixture once, before reservation. Only the real
        # owner CLI and the fake clock can change the selected batch.
        self.send(OLD, 'paused')
        self.env['SESSION_CHAT_TTL_MS'] = '1000'
        self.send(NEW, 'expired')
        del self.env['SESSION_CHAT_TTL_MS']
        self.send(OTHER, 'still-ready')
        self.provider = shutil.copytree(self.provider, self.root / 'test-chat')
        module = self.provider / 'scripts/delivery.sh'
        boundary = 'delivery_transition() {'
        module.write_text(module.read_text().replace(boundary, boundary + '''
  if [ "$5" = emitting ] && [ ! -f "$HOME/selected" ]; then
    : > "$HOME/selected"
    while [ ! -f "$HOME/resume" ]; do sleep .02; done
  fi'''))
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            hook = pool.submit(self.hook)
            try:
                deadline = time.monotonic() + 15
                while not (self.root / 'selected').exists():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                self.status(OLD, '--hold')
                (self.root / 'clock').write_text('10001')
            finally:
                (self.root / 'resume').touch()
            output = hook.result()
        self.assertIn('still-ready', output)
        self.assertNotIn('paused', output)
        self.assertNotIn('expired', output)
        self.assertIn('state=held', self.status(OLD))
        self.assertIn('state=expired', self.status(NEW))
        self.assertIn('state=received', self.status(OTHER))
        self.assertEqual('', self.hook())

    def test_retired_sender_wake_recovery(self):
        self.send(OLD, 'not-replayed')
        self.call(1, '-c', '''source "$PLUGIN_ROOT/scripts/lib.sh"
delivery_record reviewer "$1" "$MESSAGES_DIR" uncertain preparing''', 'stage', OLD)
        self.env['COPY_MODE'] = '0'
        self.status(OLD, '--confirm-clear', actor=2, check=False)
        self.env.update(RETIRED='1', DISCONNECTED='1')
        self.status(OLD, '--confirm-clear', actor=2, check=False)
        del self.env['DISCONNECTED']
        self.status(OLD, '--hold', actor=2, check=False)
        self.assertIn('not-replayed', self.hook())
        self.status(OLD, '--confirm-clear', actor=4, check=False)
        self.status(OLD, '--confirm-clear', actor=2, epoch='200', check=False)
        self.env['DRAFT'] = 'human draft'
        self.status(OLD, '--confirm-clear', actor=2, check=False)
        del self.env['DRAFT']
        self.env['COPY_MODE'] = '1'
        self.status(OLD, '--confirm-clear', actor=2, check=False)
        self.env['COPY_MODE'] = '0'
        self.assertIn(f'wake_hold={OLD}', self.status(OLD, actor=2))
        hold, = (self.mail / 'deliveries').glob('.wake-reviewer-*')
        reservation = hold.read_bytes()
        hold.write_text(f'{OLD} {os.getpid()}\n')
        self.status(OLD, '--confirm-clear', actor=2, check=False)
        hold.write_bytes(reservation)
        result = self.status(OLD, '--confirm-clear', actor=2)
        self.assertIn('wake_hold=none', result)
        self.assertIn('state=received', result)
        self.assertIn('clear\trecipient', self.status(OLD, '--history', actor=2))
        self.assertEqual('', self.hook())
        self.assertFalse((self.root / 'keys').exists())

    def test_busy_recipient_may_clear_only_proven_empty_wake(self):
        self.send(OLD, 'pending')
        self.call(1, '-c', '''source "$PLUGIN_ROOT/scripts/lib.sh"
delivery_record reviewer "$1" "$MESSAGES_DIR" uncertain preparing''', 'stage', OLD)
        self.env.update(RETIRED='1', COPY_MODE='0', BUSY='1')
        for key, value in (('DRAFT', 'human draft'), ('DIALOG', 'Trust this project?'),
                           ('DIALOG', 'Hooks settings'), ('RESIZE', '1')):
            self.env[key] = value
            self.status(OLD, '--confirm-clear', actor=2, check=False)
            del self.env[key]
        self.assertIn(f'wake_hold={OLD}', self.status(OLD, actor=2))
        result = self.status(OLD, '--confirm-clear', actor=2)
        self.assertIn('wake_hold=none', result)
        self.assertIn('state=pending', result)
        # Being able to reconcile a hold during a turn never licenses a wake.
        output = self.call(4, self.peer / 'scripts/send-message.sh', 'reviewer', 'next', provider=self.peer)
        self.assertIn('blocked: BUSY', output)
        self.assertFalse((self.root / 'keys').exists())
        self.assertIn('pending', self.hook())

    def test_dispatch_mailbox_trailing_slash(self):
        draft = self.root / 'task.txt'
        draft.write_text('bound-work')
        for i, (sender, recipient) in enumerate((('', ''), ('/', ''), ('', '/'))):
            with self.subTest(sender=sender, recipient=recipient):
                mailbox = str(self.root / f'mail-{i}')
                self.env['SESSION_CHAT_TARGET_MESSAGES_DIR'] = mailbox + sender
                out = self.call(1, self.peer / 'scripts/dispatch-to-session.sh', 'reviewer', draft,
                                provider=self.peer)
                uid = out.split('Message id: ')[1].splitlines()[0]
                self.env['SESSION_CHAT_TARGET_MESSAGES_DIR'] = mailbox + recipient
                self.assertIn('queue=eligible', self.status(uid))
                self.assertIn('bound-work', self.hook())
                self.assertIn('state=received', self.status(uid))

    def test_dispatch_old_double_slash_keeps_direct_child_rule(self):
        nested = self.mail / 'nested'
        nested.mkdir(parents=True)
        for uid, directory in ((OLD, self.mail), (NEW, nested)):
            path = directory / f'123-456-{uid}-owner-to-reviewer.md'
            path.write_text(f'body-{uid}')
            path.chmod(0o600)
            self.send(uid, f'{directory}//{path.name}', kind='dispatch')
        output = self.hook()
        self.assertIn(f'body-{OLD}', output)
        self.assertNotIn(f'body-{NEW}', output)
        self.assertIn('state=unsafe-dispatch', self.status(NEW))

    def test_cleanup_protects_unresolved_dispatches(self):
        self.env['FAKE_NOW'] = '900000'
        script = ('messages-clean.sh' if self.provider == PROVIDERS[0] else 'clean-messages.sh')
        cli = self.provider / 'scripts' / script
        self.mail.mkdir(mode=0o700)
        completed, pending, held, uncertain, legacy = (str(i) * 16 for i in range(1, 6))
        paths = {}
        for uid in (completed, pending, held, uncertain, legacy):
            path = self.mail / f'123-456-{uid}-owner-to-reviewer.md'
            path.write_text('dispatch-secret')
            path.chmod(0o600)
            paths[uid] = path
            if uid != legacy:
                self.send(uid, path, kind='dispatch')
            if uid == completed:
                self.assertIn('dispatch-secret', self.hook())
        self.status(held, '--hold')
        self.call(2, '-c', '''source "$PLUGIN_ROOT/scripts/lib.sh"
delivery_transition reviewer %2 "$(delivery_identity %2 reviewer)" "$1" emitting''', 'reserve', uncertain)
        before = self.call(1, cli)
        with self.queue.open('a') as stream:
            stream.write(f'{legacy}\tdispatch\towner\t0\tp0:x0\t{paths[legacy]}\n')
        preview = self.call(1, cli)
        def digest(text):
            return next(line.split('\t')[1] for line in text.splitlines() if line.startswith('Preview SHA256'))
        self.assertIn(paths[completed].name, preview)
        self.assertNotEqual(digest(before), digest(preview))
        self.call(1, cli, '--apply', '--preview-sha256', digest(before), check=False)
        self.assertTrue(paths[completed].exists())
        self.call(1, cli, '--apply', '--preview-sha256', digest(preview))
        self.assertFalse(paths[completed].exists())
        for uid in (pending, held, uncertain, legacy):
            self.assertNotIn(paths[uid].name, preview)
            self.assertTrue(paths[uid].exists())
        self.assertIn('dispatch-secret', self.hook())
        self.assertIn('state=received', self.status(pending))
        self.assertIn('state=held', self.status(held))
        self.assertIn('state=emitting', self.status(uncertain))

    def test_delayed_drain_control_and_retired_instance(self):
        self.send(NEW, 'normal')
        self.assertIn('normal', self.hook())
        self.send(OLD, 'deferred')
        self.env['FAKE_NOW'] = '25000'
        self.assertEqual('', self.hook(epoch='200'))
        self.assertIn('deferred', self.queue.read_text())
        self.assertIn('age_s=15000', self.status(OLD))
        self.assertIn('deferred', self.hook())
        self.assertNotIn('deferred', self.status(OLD, '--history'))

    def test_parallel_and_late_hooks(self):
        self.send(OLD, 'only-once')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            outputs = list(pool.map(lambda _: self.hook(), range(4)))
        self.assertEqual(sum('only-once' in text for text in outputs), 1)
        self.assertIn('state=received', self.status(OLD))
        self.env['FAKE_NOW'] = '30000'
        # Replay a stale backup after recent-ID expiry and a forged live ID.
        self.queue.write_text(f'{OLD}\tsend\towner\t0\tp0:x0\tonly-once\n')
        self.assertEqual('', self.hook(wake=f'[chat:{OLD}]'))
        self.assertEqual('', self.hook(wake=f'[from:owner pane:%1 id:{OLD}] only-once'))
        self.send(OLD, 'duplicate', check=False)

    def test_lost_emit_and_verified_owner_resolution(self):
        self.send(OLD, 'interrupted')
        # A process stopping just before, or after, output leaves the same
        # reservation. No receipt can be inferred from an absent archive.
        script = '''source "$PLUGIN_ROOT/scripts/lib.sh"
delivery_transition reviewer %2 "$(delivery_identity %2 reviewer)" "$1" emitting'''
        self.call(2, '-c', script, 'reserve', OLD)
        self.assertEqual('', self.hook())
        self.assertIn('state=emitting', self.status(OLD))
        self.status(OLD, '--confirm-not-received', actor=4, check=False)
        self.status(OLD, '--confirm-not-received', epoch='200', check=False)
        self.status(OLD, '--confirm-not-received')
        self.assertIn('interrupted', self.hook())
        self.send(NEW, 'lost-confirmation')
        self.call(2, '-c', script, 'reserve', NEW)
        self.assertIn('state=confirmed', self.status(NEW, '--confirm-received'))
        self.assertEqual('', self.hook())
        self.assertEqual('', self.queue.read_text())

    def test_oversized_budget_never_claims_unseen_rows(self):
        self.env['SESSION_CHAT_SURFACE_MAX'] = '18000'
        self.mail.mkdir(mode=0o700)
        for uid, marker in ((OLD, 'first-item'), (NEW, 'second-item')):
            path = self.mail / f'123-456-{uid}-owner-to-reviewer.md'
            path.write_text(marker + 'x' * 5850)
            path.chmod(0o600)
            self.send(uid, path, kind='dispatch')
        self.send(OTHER, 'last-item')
        first = self.hook()
        self.assertIn('first-item', first)
        self.assertNotIn('last-item', first)
        self.assertIn('state=received', self.status(OLD))
        for uid in (NEW, OTHER):
            self.assertIn('state=pending', self.status(uid))
        rest = self.hook()
        self.assertIn('second-item', rest)
        self.assertIn('last-item', rest)
        self.assertNotIn('first-item', rest)
        self.assertEqual('', self.hook())

    def test_output_encoding_failure_holds_claim(self):
        python = self.root / 'python3'
        python.write_text('''#!/usr/bin/env bash
case "$FAULT:$2" in
  error:*json.dumps*) exit 1 ;;
  empty:*json.dumps*) exit 0 ;;
  truncate:*MAXCH*|truncate:*'limit = int(sys.argv[1])'*)
    printf incomplete
    exit 1 ;;
esac
exec "$REAL_PYTHON" "$@"
''')
        python.chmod(0o700)
        self.env['REAL_PYTHON'] = sys.executable
        for uid, fault in ((OLD, 'error'), (NEW, 'empty'), (OTHER, 'truncate')):
            if fault == 'truncate':
                path = self.mail / f'123-456-{uid}-owner-to-reviewer.md'
                path.write_text('must-be-surfaced' + 'x'*10100)
                path.chmod(0o600)
                self.env['SESSION_CHAT_DISPATCH_INLINE_MAX'] = '11000'
                self.send(uid, path, kind='dispatch')
            else:
                self.send(uid, 'must-be-surfaced')
            self.env['FAULT'] = fault
            wake = f'[chat:{uid}]' if fault == 'empty' else None
            self.assertEqual('', self.hook(wake=wake, check=False))
            del self.env['FAULT']
            self.assertIn('state=emitting', self.status(uid))
            self.assertIn(uid, self.queue.read_text())
            self.assertEqual('', self.hook())
            self.status(uid, '--confirm-not-received')
            self.assertIn('must-be-surfaced', self.hook(wake=wake))
            self.assertIn('state=received', self.status(uid))

    def test_supersession_both_orders_and_late_reply(self):
        for n, order in enumerate(((2, 3), (3, 2))):
            old, new, late = (f'{n * 3 + i:016x}' for i in (1, 2, 3))
            self.send(old, 'abandoned')
            self.status(old, '--hold', actor=4, check=False)
            self.status(old, '--hold')
            self.assertEqual('', self.hook())
            self.send(new, 'replacement', to=3)
            self.status(old, '--supersede', old, check=False)
            self.assertIn(f'detail={new}', self.status(old, '--supersede', new))
            for pane in order:
                body = self.hook(pane, wake=f'[chat:{old if pane == 2 else new}]')
                if pane == 2:
                    self.assertEqual('', body)
                else:
                    self.assertIn('replacement', body)
            self.send(late, f'[re:{old}] stale', to=1, sender=2)
            self.assertIn('stale', self.hook(1))
            self.assertIn('reply=late-reply:', self.status(old))
            self.assertIn('reply=none', self.status(new))
            self.status(new, '--hold', check=False)

    def test_receipt_and_reply_are_independent_of_archive(self):
        self.send(OLD, 'private-request')
        self.assertIn('state=pending', self.status(OLD))
        self.send(OTHER, f'[re:{OLD}] ack', sender=4, to=1)
        self.assertIn('ack', self.hook(1))
        self.assertIn('state=pending', self.status(OLD))
        self.assertIn('reply=none', self.status(OLD))
        archive = self.mail / 'archive'
        for day in archive.glob('*.tsv'):
            day.rename(self.root / day.name)
            day.mkdir()
        self.assertIn('private-request', self.hook(wake=f'[chat:{OLD}]'))
        self.assertFalse(any(day.is_file() for day in archive.iterdir()))
        self.assertIn('state=received', self.status(OLD))
        self.send(NEW, f'[re:{OLD}] answer', sender=2, to=1)
        self.assertIn('answer', self.hook(1))
        self.assertIn(f'reply=reply:{NEW}', self.status(OLD))
        self.assertIn(OLD, (self.mail / 'replies-log.tsv').read_text())
        self.assertEqual('', self.hook(wake=f'[chat:{OLD}]'))

    def test_legacy_binding_missing_dispatch_and_wake_hold(self):
        self.send(OLD, self.mail / 'missing.md', kind='dispatch')
        self.assertEqual('', self.hook())
        self.assertIn('state=missing-dispatch', self.status(OLD))
        with self.queue.open('a') as rows:
            rows.write(f'{NEW}\tsend\towner\t0\tp0:x0\tlegacy\n')
        self.assertEqual('', self.hook())
        self.assertIn('unbound-or-unsafe', self.status('--list', 'reviewer'))
        self.status(NEW, '--adopt-legacy', 'reviewer', actor=4, check=False)
        self.status(NEW, '--adopt-legacy', 'reviewer')
        self.assertIn('legacy', self.hook())
        self.send(OTHER, 'third')
        self.call(1, '-c', '''source "$PLUGIN_ROOT/scripts/lib.sh"
delivery_record reviewer "$1" "$MESSAGES_DIR" uncertain preparing''', 'stage', OTHER)
        self.assertIn('third', self.hook())
        self.assertIn(f'wake_hold={OTHER}', self.status(OTHER))
        self.status(NEW, '--confirm-clear', check=False)
        self.status(OTHER, '--confirm-clear', actor=4, check=False)
        self.assertIn('wake_hold=none', self.status(OTHER, '--confirm-clear'))
        self.assertIn(OLD, self.queue.read_text())

    def test_legacy_retired_no_rebind(self):
        # These are different IDs even though awk can coerce both to the
        # same number. Retiring one must not delete the deferred request.
        retired, deferred = '0000000012345678', '12345678'
        self.queue.parent.mkdir(parents=True)
        self.queue.write_text(f'{retired}\tsend\towner\t0\tp0:x0\tretired-secret\n'
                              f'{deferred}\tsend\towner\t12000000\tp0:x0\tdeferred-secret\n')
        self.env['RETIRED'] = '2'
        self.status(retired, '--adopt-legacy', 'reviewer', check=False)
        self.status(retired, '--hold-legacy', 'reviewer', actor=4, check=False)
        self.status(retired, '--hold-legacy', 'assigner', check=False)
        self.assertFalse((self.mail / 'deliveries' / retired).exists())
        held = self.status(retired, '--hold-legacy', 'reviewer')
        self.assertIn('state=held', held)
        self.assertIn('reviewer@unbound', held)
        self.assertNotIn('release', held)
        del self.env['RETIRED']
        self.status(retired, '--release', check=False)
        self.status(retired, '--adopt-legacy', 'reviewer', check=False)
        self.assertEqual('', self.hook(epoch='222', wake=f'[chat:{retired}]'))
        self.send(NEW, 'new-task', to=3)
        self.status(retired, '--supersede', NEW, actor=4, check=False)
        self.status(retired, '--supersede', NEW, epoch='222', check=False)
        self.assertIn('state=superseded', self.status(retired, '--supersede', NEW))
        history = self.status(retired, '--history')
        self.assertIn(f'superseded\t{NEW}', history)
        self.assertNotIn('secret', history)
        self.assertNotIn(retired, self.queue.read_text())
        self.assertIn(deferred, self.queue.read_text())
        self.assertIn('new-task', self.hook(3))
        self.assertEqual('', self.hook(epoch='222'))
        self.assertIn('queue=deferred', self.status(deferred, '--adopt-legacy', 'reviewer'))
        self.assertEqual('', self.hook())
        self.env['FAKE_NOW'] = '12000'
        self.assertIn('deferred-secret', self.hook())

    def test_ttl_and_reconciliation_survive_other_claims(self):
        self.env['SESSION_CHAT_TTL_MS'] = '1000'
        self.send(OLD, 'held-secret')
        self.status(OLD, '--hold')
        self.send(NEW, 'uncertain-secret')
        script = '''source "$PLUGIN_ROOT/scripts/lib.sh"
delivery_transition reviewer %2 "$(delivery_identity %2 reviewer)" "$1" emitting'''
        self.call(2, '-c', script, 'reserve', NEW)
        self.send(OTHER, 'expired-secret')
        del self.env['SESSION_CHAT_TTL_MS']
        self.env['FAKE_NOW'] = '10001'
        self.send('4' * 16, 'normal')
        observed = self.hook()
        self.assertIn('normal', observed)
        self.assertNotIn('secret', observed)
        for uid, state in ((OLD, 'held'), (NEW, 'emitting'), (OTHER, 'expired')):
            self.assertIn(uid, self.queue.read_text())
            result = self.status(uid)
            self.assertIn('state=' + state, result)
            self.assertIn('queue=expired', result)
            self.assertNotIn('wait-for-recipient-hook', result)
        self.status(OLD, '--release', check=False)
        self.status(OLD, '--supersede', OTHER, check=False)
        self.call(2, '-c', script, 'reserve', OTHER, check=False)
        self.assertIn('state=confirmed', self.status(NEW, '--confirm-received'))
        self.assertEqual('', self.hook())

    def test_replacement_must_be_eligible(self):
        self.send(OLD, 'held')
        self.status(OLD, '--hold')
        self.send(NEW, 'gone')
        self.queue.write_text(self.queue.read_text().splitlines()[0] + '\n')
        self.assertIn('state=missing-row', self.status(NEW))
        self.status(OLD, '--supersede', NEW, check=False)
        path = self.mail / f'123-456-{OTHER}-owner-to-reviewer.md'
        self.send(OTHER, path, kind='dispatch')
        self.assertIn('state=missing-dispatch', self.status(OTHER))
        self.status(OLD, '--supersede', OTHER, check=False)
        path.write_text('new-task')
        path.chmod(0o644)
        self.assertIn('state=unsafe-dispatch', self.status(OTHER))
        self.status(OLD, '--supersede', OTHER, check=False)
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        path.chmod(0o600)
        self.env['RETIRED'] = '2'
        self.status(OLD, '--supersede', OTHER, check=False)
        del self.env['RETIRED']
        self.assertIn('state=held', self.status(OLD))
        self.assertIn('state=superseded', self.status(OLD, '--supersede', OTHER))
        self.assertIn('new-task', self.hook())


class Claude(Receipt, unittest.TestCase):
    provider, peer = PROVIDERS

    def test_monitor_announces_what_the_hooks_left(self):
        # The monitor polls every two seconds. Make its clock and sleep quick.
        (self.root / 'sleep').write_text('#!/bin/sh\nexec /bin/sleep 0.05\n')
        (self.root / 'sleep').chmod(0o700)
        clock, out = self.root / 'clock', self.root / 'out'
        clock.write_text('10000')
        def record(uid, phase, why):
            self.call(1, '-c', 'source "$PLUGIN_ROOT/scripts/lib.sh"; delivery_record "$@"', 'record',
                      'reviewer', uid, str(self.mail), phase, why)
        def lines(wanted):
            end = time.monotonic() + (8 if len(out.read_text().splitlines()) < wanted else 1)
            while time.monotonic() < end and len(out.read_text().splitlines()) <= wanted:
                time.sleep(0.1)
                if len(out.read_text().splitlines()) == wanted and end - time.monotonic() > 1:
                    end = time.monotonic() + 1  # nothing else may follow
            return out.read_text().splitlines()
        env = dict(self.env, TMUX_PANE='%2', SESSION_CHAT_PANE_NAME='reviewer', CLAUDE_PLUGIN_ROOT=str(self.provider))
        self.send(OLD, 'first')
        self.send(OTHER, 'not-mine', to=3)
        with out.open('w') as stream:
            monitor = subprocess.Popen(['bash', self.provider / 'monitors/watch-inbox.sh'], env=env, stdout=stream)
        self.addCleanup(monitor.wait, 5)
        self.addCleanup(monitor.kill)
        clock.write_text('10005')
        self.assertEqual(lines(0), [], 'a typed wake can still arrive')
        record(OLD, 'blocked', 'DRAFT')
        first = f'[chat:{OLD}] Session Chat request waiting.'
        self.assertEqual(lines(1), [first])
        notice = f'<task-notification>\n<event>{first}</event>\n</task-notification>'
        shown = self.hook(wake=notice)
        self.assertIn('first', shown)
        self.assertIn('address them', shown)
        self.assertNotIn('address them', self.hook(wake='plain prompt') or '')
        # The turn is open now, so the Stop hook has the first chance.
        self.send(NEW, 'second')
        record(NEW, 'blocked', 'BUSY')
        clock.write_text('10010')
        self.assertEqual(lines(1), [first], 'left to the Stop hook')
        # Claude ends a turn that Stop continued too often and drops the text.
        again = dict(hook_event_name='Stop', stop_hook_active=True)
        self.assertEqual(self.hook(event=again), '')
        self.assertEqual(lines(2), [first, f'[chat:{NEW}] Session Chat request waiting.'])
        self.assertIn('second', self.hook(wake=notice))
        # The hook checks a dispatch file. The monitor only has to announce it.
        self.hook()
        task = self.mail / f'10010-1-{TASK}-owner-to-reviewer.md'
        task.write_text('third')
        task.chmod(0o600)
        self.send(TASK, task, kind='dispatch')
        record(TASK, 'blocked', 'DRAFT')
        clock.write_text('10015')
        self.assertEqual(lines(3)[2:], [f'[chat:{TASK}] Session Chat request waiting.'])
        self.assertIn('third', self.hook(wake=notice))
        self.assertIsNone(monitor.poll())


class Codex(Receipt, unittest.TestCase):
    peer, provider = PROVIDERS

    def test_every_stop_reads_the_inbox_and_records_the_session(self):
        session = '01234567-89ab-7def-8123-456789abcdef'
        self.send(OLD, 'first')
        self.assertIn('first', self.hook(event=dict(hook_event_name='Stop', stop_hook_active=False)))
        self.send(NEW, 'second')
        again = dict(session_id=session, hook_event_name='Stop', stop_hook_active=True)
        self.assertIn('second', self.hook(event=again))
        self.assertEqual(self.hook(event=again), '')
        self.assertEqual((self.root / 'thread%2').read_text().split(), [f'77:100:%2:{os.getpid()}:{os.getpid()}', session])


if __name__ == '__main__':
    unittest.main()
