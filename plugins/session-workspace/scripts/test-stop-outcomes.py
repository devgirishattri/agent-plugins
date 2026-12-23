#!/usr/bin/env python3
"""Truthful stop and status outcomes: a stop reports only what tmux confirmed.

Runs on a private tmux server (Base in test-peers-lifecycle.py). Failures a
real tmux cannot produce on demand (a lost listing, a refused kill) come from a
`tmux` wrapper first on PATH: it passes every call, socket arguments included,
to the sandbox wrapper and fails only the chosen ones. WORKSPACE_TEST_SCRIPTS
points at another copy of the engine; WORKSPACE_TEST_BASH picks the Bash that
runs it.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import unittest

_spec = importlib.util.spec_from_file_location(
    'peers_lifecycle', str(Path(__file__).resolve().parent / 'test-peers-lifecycle.py'))
peers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(peers)

FAULTY_TMUX = r'''#!%(python)s
import json, os, subprocess, sys
REAL, ROOT = %(real)r, %(root)r
args = sys.argv[1:]
i = 0
while i < len(args) and args[i].startswith('-'):
    i += 2 if args[i] in ('-S', '-L', '-f', '-c', '-T') else 1
verb = args[i] if i < len(args) else ''
line = ' '.join(args[i:])
def load(name, default):
    try:
        with open(os.path.join(ROOT, name)) as f:
            return json.load(f)
    except OSError:
        return default
fault = load('fault.json', {})
with open(os.path.join(ROOT, 'calls'), 'a') as f:
    f.write(verb + '\n')
if verb in fault.get('refuse', []):
    sys.exit('refused by the test')
for name, part in fault.get('lose', []):
    if verb == name and part in line:
        sys.exit('lost server')
if verb in ('kill-pane', 'kill-session') and 'after_kill' in fault:
    for command in fault.get('before_kill', []):
        subprocess.check_call([REAL] + command)
    status = 1 if fault.get('kill_fails') else subprocess.call([REAL] + args)
    fault['lose'] = fault.get('lose', []) + fault['after_kill']
    with open(os.path.join(ROOT, 'fault.json'), 'w') as f:
        json.dump(fault, f)
    sys.exit(status)
os.execv(REAL, [REAL] + args)
'''

# Every lookup that could tell whether a pane or session is still there.
LOOKUPS = [['list-panes', ''], ['list-sessions', ''], ['has-session', ''], ['display-message', '#{pane_id}']]
IGNORES_INT = [sys.executable, '-c',
               'import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(600)']


class Faults(peers.Base):
    def setUp(self):
        super().setUp()
        shell = os.environ.get('WORKSPACE_TEST_BASH')
        if shell:
            link = self.root / 'bin/bash'
            link.symlink_to(shell)
        self.fault_dir = self.root / 'fault'
        self.fault_dir.mkdir()

    def inject(self, **fault):
        wrapper = self.fault_dir / 'tmux'
        if not wrapper.exists():
            real = shutil.which('tmux', path=self.env['PATH'])
            wrapper.write_text(FAULTY_TMUX % dict(python=sys.executable, real=real, root=str(self.fault_dir)))
            wrapper.chmod(0o700)
            self.healthy_path = self.env['PATH']
            self.env['PATH'] = str(self.fault_dir) + os.pathsep + self.healthy_path
        (self.fault_dir / 'fault.json').write_text(json.dumps(fault))
        (self.fault_dir / 'calls').write_text('')

    def calls(self, verb):
        return (self.fault_dir / 'calls').read_text().split().count(verb)

    def heal(self):
        self.env['PATH'] = self.healthy_path

    def tmux(self, *args, **kwargs):
        # The test's own calls never go through the faults.
        faulty = self.env['PATH']
        self.env['PATH'] = getattr(self, 'healthy_path', faulty)
        try:
            return super().tmux(*args, **kwargs)
        finally:
            self.env['PATH'] = faulty

    def ok(self, result, code=0):
        self.assertEqual(result.returncode, code, self.out(result))
        return result.stdout

    def stop(self, *args):
        return self.script('workspace-stop', *args, '--confirmed')

    def rows(self, *args):
        return {r['pane']: r for r in json.loads(self.ok(self.script('workspace-status', '--json', *args)))}

    def assert_unknown(self, result, done):
        out = self.ok(result, 1)
        self.assertIn('[unknown]', out, self.out(result))
        self.assertNotIn(done, out, self.out(result))
        self.assertIn('unknown: 1', out)
        return out


class Workers(Faults):
    """Schema-6 peers: one orchestrator with hidden workers."""

    NAME = 'sample-web-executor'

    def setUp(self):
        super().setUp()
        self.start_base()
        self.ok(self.worker(owner='sample-master'))
        self.pane_id = self.pane(self.NAME)['id']

    def labels(self):
        return [(w['checkout'], w['label']) for w in self.inst()['workers']]

    def stop_worker(self, name=None):
        return self.stop('--worker', name or self.NAME)

    def assert_kept(self):
        self.assertEqual(self.labels(), [('web', '')])

    def test_hidden_worker_stop_leaves_the_others(self):
        self.ok(self.worker(label='b', owner='sample-master'))
        out = self.ok(self.stop_worker())
        self.assertIn('[stopped] sample-development / ' + self.NAME, out)
        self.assertIsNone(self.pane(self.NAME))
        self.assertIsNotNone(self.pane(self.NAME + '-b'))
        self.assertEqual(self.labels(), [('web', 'b')])

    def test_record_goes_when_the_later_cleanup_scan_fails(self):
        # Every server-wide pane scan fails after the kill, the cleanup's
        # included, so only the stop itself can drop the record. Its label is
        # empty.
        self.ok(self.worker(label='b', owner='sample-master'))
        self.inject(after_kill=[['list-panes', 'list-panes -a']])
        out = self.ok(self.stop_worker())
        self.assertIn('[stopped]', out)
        self.assertIsNone(self.pane(self.NAME))
        self.assertEqual(self.labels(), [('web', 'b')])

    def test_listing_lost_after_the_kill(self):
        self.inject(after_kill=LOOKUPS)
        result = self.stop_worker()
        self.assert_unknown(result, '[stopped]')
        self.assertEqual(self.calls('kill-pane'), 1)
        self.assert_kept()

    def test_failed_kill_and_lost_listing_keep_a_live_worker(self):
        self.inject(refuse=['send-keys'], after_kill=LOOKUPS, kill_fails=True)
        self.assert_unknown(self.stop_worker(), '[stopped]')
        self.assertEqual(self.calls('kill-pane'), 1)
        self.assert_kept()
        self.heal()
        self.assertEqual(self.rows()[self.NAME]['pane_id'], self.pane_id)

    def test_a_pane_that_moved_before_a_failed_kill(self):
        self.tmux('new-session', '-d', '-s', 'elsewhere', 'sleep 600')
        self.inject(refuse=['send-keys'], kill_fails=True, after_kill=[['list-panes', 'list-panes -a']],
                    before_kill=[['move-pane', '-d', '-s', self.pane_id, '-t', 'elsewhere:']])
        out = self.assert_unknown(self.stop_worker(), '[stopped]')
        self.assertIn('did not confirm the pane is gone', out)
        self.assert_kept()
        pane = self.pane(self.NAME)
        self.assertEqual((pane['session'], pane['id']), ('elsewhere', self.pane_id))

    def test_a_session_renamed_before_a_kill(self):
        rename = [['rename-session', '-t', '=sample-development', 'renamed']]
        self.inject(refuse=['send-keys'], kill_fails=True, after_kill=[], before_kill=rename)
        out = self.assert_unknown(self.stop('development'), '[killed]')
        self.assertIn('still listed', out)
        self.assert_kept()
        self.assertEqual(self.pane(self.NAME)['id'], self.pane_id)
        # control: a kill that works ends the same session under its new name
        self.tmux('rename-session', '-t', '=renamed', 'sample-development')
        self.inject(after_kill=[], before_kill=rename)
        self.assertIn('[killed]', self.ok(self.stop('development')))
        self.assertEqual((self.sessions(), self.inst()['workers']), ([], []))

    def test_listing_lost_before_the_kill(self):
        for lose in (LOOKUPS, [['list-panes', ''], ['display-message', '#{pane_id}']]):
            with self.subTest(lose=lose[0][0] + '+%d' % len(lose)):
                self.inject(lose=lose)
                result = self.stop_worker()
                out = self.assert_unknown(result, '[stopped]')
                self.assertNotIn('[absent]', out)
                self.assertEqual((self.calls('kill-pane'), self.calls('send-keys')), (0, 0))
                self.assert_kept()
                self.assertEqual(self.pane(self.NAME)['id'], self.pane_id)

    def test_marker_lookup_failure_is_not_absent_or_unmanaged(self):
        for part in ('-t =sample-development:', '-p -t'):
            with self.subTest(part=part):
                self.inject(lose=[['show-options', part]])
                out = self.assert_unknown(self.stop_worker(), '[stopped]')
                self.assertNotIn('[absent]', out)
                self.assertNotIn('[skip]', out)
                self.assertEqual(self.calls('kill-pane'), 0)
                self.assert_kept()

    def test_refused_kill_with_a_survivor(self):
        self.inject(refuse=['kill-pane', 'send-keys'])
        result = self.stop_worker()
        self.ok(result, 1)
        self.assertIn('is still running. Kept its worker record.', result.stderr)
        self.assertNotIn('[stopped]', result.stdout)
        self.assertEqual(self.calls('kill-pane'), 1)
        self.assert_kept()
        self.assertEqual(self.pane(self.NAME)['id'], self.pane_id)

    def test_replaced_pane_id(self):
        args = ('development', '--pane', self.NAME, '--expect-pane-id')
        self.inject()
        out = self.ok(self.stop(*args, '%9999'))
        self.assertIn('[skip]', out)
        self.assertEqual(self.calls('kill-pane'), 0)
        self.assert_kept()
        # control: the right id stops it
        self.assertIn('[stopped]', self.ok(self.stop(*args, self.pane_id)))
        self.assertIsNone(self.pane(self.NAME))

    def test_busy_worker(self):
        queue = self.root / 'home/.claude/messages/queue' / (self.NAME + '.tsv')
        queue.parent.mkdir(parents=True)
        queue.write_text('1\tsample-master\tunread\n')
        args = ('development', '--pane', self.NAME)
        out = self.ok(self.stop(*args), 1)
        self.assertIn('[busy]', out)
        self.assertNotIn('[unknown]', out)
        self.assertIn('stopped: 0  not running: 0  skipped: 0  busy: 1', out)
        self.assert_kept()
        queue.unlink()
        # A screen that cannot be read may show a running turn.
        for lost in (['capture-pane', ''], ['display-message', '#{pane_id}\t#{pane_dead}']):
            with self.subTest(lost=lost):
                self.inject(lose=[lost])
                out = self.ok(self.stop(*args), 1)
                self.assertIn('[busy]', out)
                self.assertIn('unknown whether a turn is running', out)
                self.assert_kept()
        self.inject()
        self.assertIn('[stopped]', self.ok(self.stop(*args)))

    def test_session_stop_refused(self):
        self.inject(refuse=['kill-session', 'send-keys'])
        out = self.assert_unknown(self.stop('development'), '[killed]')
        self.assertIn('still listed', out)
        self.assertEqual(self.calls('kill-session'), 1)
        self.assert_kept()
        self.assertEqual(self.pane(self.NAME)['id'], self.pane_id)

    def test_session_stop_listing_lost(self):
        self.inject(lose=LOOKUPS)
        self.assert_unknown(self.stop('development'), '[killed]')
        self.assertEqual(self.calls('kill-session'), 0)
        self.assert_kept()
        self.assertEqual(self.pane(self.NAME)['id'], self.pane_id)
        self.inject(after_kill=LOOKUPS)
        self.assert_unknown(self.stop('development'), '[killed]')
        self.assertEqual(self.calls('kill-session'), 1)
        self.assert_kept()

    def test_session_stop_confirmed_drops_the_records(self):
        out = self.ok(self.stop('development'))
        self.assertIn('[killed] sample-development', out)
        self.assertNotIn('unknown', out)
        self.assertEqual(self.inst()['workers'], [])

    def test_status_with_a_failed_listing(self):
        healthy = self.rows('development')
        self.assertEqual(healthy[self.NAME]['health'], 'healthy')
        for lose in ([['list-sessions', ''], ['has-session', '']], [['list-panes', '']]):
            with self.subTest(lose=lose[0][0]):
                self.inject(lose=lose)
                rows = self.rows('development')
                self.assertEqual({r['health'] for r in rows.values()}, {'unknown'})
                self.assertEqual({k: set(r) for k, r in rows.items()}, {k: set(r) for k, r in healthy.items()})
                text = self.ok(self.script('workspace-status', 'development'))
                self.assertIn('health=unknown  running=unknown', text)
                self.assertNotIn('running=no', text)
                self.assertNotIn('health=missing', text)
                if lose[0][0] == 'list-sessions':
                    self.assertIn('(exists=unknown managed=unknown)', text)
        self.heal()
        self.assertEqual(self.rows('development')[self.NAME]['health'], 'healthy')
        self.tmux('kill-server')
        self.assertEqual({r['health'] for r in self.rows('development').values()}, {'missing'})


class ServicePane(Faults):
    """One service pane, alone on the tmux server."""

    PANE = 'x-service-app'
    COMMAND = IGNORES_INT

    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x', 'repos': {'web': 'component-a'},
                    'services': {'app': {'repo': 'web', 'command': self.COMMAND}}}
        self.write()
        self.ok(self.script('workspace-start', 'web-services', '--no-attach'))
        self.assertEqual([p['name'] for p in self.panes()], [self.PANE])


class Services(ServicePane):
    """Non-worker panes, and the pane or session that ends the tmux server."""

    def test_refused_kill_of_a_service_pane(self):
        self.inject(refuse=['kill-pane'])
        out = self.assert_unknown(self.stop('web-services', '--pane', self.PANE), '[stopped]')
        self.assertIn('still listed', out)
        self.assertEqual(self.calls('kill-pane'), 1)
        self.assertIsNotNone(self.pane(self.PANE))

    def test_last_pane_on_the_server(self):
        out = self.ok(self.stop('web-services', '--pane', self.PANE))
        self.assertIn('[stopped]', out)
        self.assertNotIn('[unknown]', out)
        self.assertEqual(self.sessions(), [])
        # no server is a confirmed absence
        self.assertIn('[absent]', self.ok(self.stop('web-services', '--pane', self.PANE)))
        self.assertIn('[absent]', self.ok(self.stop('web-services')))

    def test_last_session_on_the_server(self):
        out = self.ok(self.stop('web-services'))
        self.assertIn('[killed] x-web-services', out)
        self.assertEqual(self.sessions(), [])


class CtrlCEndsTheServer(ServicePane):
    """Ctrl-C ends the service, and with it the last pane and the server, so
    the kill that follows finds no server."""

    COMMAND = ['sleep', '600']

    def setUp(self):
        super().setUp()
        self.env['SESSION_WORKSPACE_STOP_GRACE_SECONDS'] = '3'
        self.inject()

    def test_pane(self):
        out = self.ok(self.stop('web-services', '--pane', self.PANE))
        self.assertIn('[stopped]', out)
        self.assertNotIn('[unknown]', out)
        self.assertEqual((self.calls('send-keys'), self.calls('kill-pane')), (1, 1))
        self.assertEqual(self.sessions(), [])

    def test_session(self):
        out = self.ok(self.stop('web-services'))
        self.assertIn('[killed] x-web-services', out)
        self.assertNotIn('unknown', out)
        self.assertEqual((self.calls('send-keys'), self.calls('kill-session')), (1, 1))
        self.assertEqual(self.sessions(), [])


class OldSessionName(Faults):
    """A compact project that still runs <project>-development."""

    OLD = 'x-development'

    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x'}
        self.write()
        self.current = self.plan()['sessions'][0]['name']

    def old_session(self, origin=None):
        self.tmux('new-session', '-d', '-s', self.OLD, 'sleep 600')
        for option, value in (('project', 'x'), ('session', 'development'), ('layout', origin or str(self.path))):
            self.tmux('set-option', '-t', '=%s:' % self.OLD, '@session_workspace_' + option, value)

    def test_stop_ends_it_once(self):
        for target in ('development', 'all'):
            with self.subTest(target=target):
                if self.current != self.OLD:  # both names live at once
                    self.ok(self.script('workspace-start', 'development', '--no-attach'))
                self.old_session()
                out = self.ok(self.stop(target))
                self.assertNotIn(self.current, self.sessions())
                self.assertEqual(out.count('] ' + self.OLD + '\n'), 1, out)
                self.assertIn('[killed] %s\n' % self.OLD, out)
                self.assertNotIn(self.OLD, self.sessions())

    def test_refused_kill_of_the_old_session(self):
        self.old_session()
        self.inject(refuse=['kill-session', 'send-keys'])
        out = self.assert_unknown(self.stop('development'), '[killed]')
        self.assertIn('[unknown] %s ' % self.OLD, out)
        self.assertIn(self.OLD, self.sessions())

    def test_an_unmarked_session_of_that_name_is_left_alone(self):
        self.tmux('new-session', '-d', '-s', self.OLD, 'sleep 600')
        out = self.ok(self.stop('development'))
        self.assertNotIn('[killed]', out)
        self.assertIn(self.OLD, self.sessions())


class OldSessionLookups(Faults):
    """An old-named session that is live while a lookup of it fails."""

    OLD_WORKER = peers.CompactNames.OLD_WORKER
    LOOKUPS = (['show-options', '=x-development:'], ['list-sessions', '#{session_name}'])
    WORKER = ('--checkout', 'web', '--role', 'executor', '--no-attach')

    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x', 'repos': {'web': 'component-a'}}
        self.write()

    def instances_path(self):
        return self.state / 'session-workspace/x/instances.json'

    def old_session(self):
        peers.CompactNames.legacy_session(self)
        self.tmux('new-session', '-d', '-s', 'bystander', 'sleep 600')
        self.instances_path().parent.mkdir(parents=True, exist_ok=True)
        self.instances_path().write_text(json.dumps({'version': 1, 'orchestrators': [], 'workers': [self.OLD_WORKER]}))

    def refused(self, script, *args):
        before = (self.snapshot(), self.sessions())
        r = self.script(script, *args)
        self.ok(r, 1)
        self.assertIn('from before 0.30.0', r.stderr)
        self.assertIn('Nothing was changed.', r.stderr)
        self.assertEqual((self.snapshot(), self.sessions()), before)
        self.assertEqual(self.calls('kill-session'), 0)
        return r.stderr

    def check_refused(self, script, *args):
        self.old_session()
        for lost in self.LOOKUPS:
            with self.subTest(lost=lost):
                self.inject(lose=[lost])
                self.assertIn('tmux did not answer', self.refused(script, *args))
        # Controls: a readable old session is refused with the steps, whatever
        # its active pane says, and a session of another project or config under
        # that name is no reason to refuse.
        self.inject()
        self.assertIn('workspace stop development --confirmed', self.refused(script, *args))
        self.tmux('set-option', '-p', '-t', '=x-development:', '@session_workspace_project', 'other')
        self.assertIn('workspace stop development --confirmed', self.refused(script, *args))
        self.tmux('set-option', '-t', '=x-development:', '@session_workspace_project', 'other')
        self.assertNotIn('from before 0.30.0', self.script(script, *args).stderr)
        self.tmux('set-option', '-t', '=x-development:', '@session_workspace_project', 'x')
        self.tmux('set-option', '-t', '=x-development:', '@session_workspace_layout', '/other/workspace.json')
        self.assertNotIn('from before 0.30.0', self.script(script, *args).stderr)

    def test_start(self):
        self.check_refused('workspace-start', 'development', '--no-attach')

    def test_worker_start(self):
        self.check_refused('workspace-start', *self.WORKER)

    def test_restart(self):
        self.check_refused('workspace-restart', 'development', '--no-attach')

    def test_reconcile(self):
        self.check_refused('workspace-reconcile', 'development', '--apply')

    def test_stop(self):
        self.old_session()
        before = (self.snapshot(), self.sessions())
        for lost in self.LOOKUPS:
            with self.subTest(lost=lost):
                self.inject(lose=[lost])
                out = self.ok(self.stop('development'), 1)
                self.assertIn('[unknown] x-development ', out)
                self.assertNotIn('[killed]', out)
                self.assertEqual((self.snapshot(), self.sessions()), before)
        # The active pane's own project marker does not hide the session.
        self.tmux('set-option', '-p', '-t', '=x-development:', '@session_workspace_project', 'other')
        self.inject(lose=[self.LOOKUPS[0]])
        out = self.ok(self.stop('development'), 1)
        self.assertIn('[unknown] x-development ', out)
        self.assertNotIn('[skip]', out)
        # control: readable, it is stopped and its record goes
        self.inject()
        self.assertIn('[killed] x-development\n', self.ok(self.stop('development')))
        self.assertEqual((self.sessions(), self.inst()['workers']), (['bystander'], []))

    def test_a_copy_start_or_stop_keeps_the_old_records(self):
        self.old_session()
        for lost in self.LOOKUPS:
            with self.subTest(lost=lost):
                self.inject()
                self.ok(self.script('workspace-start', 'development-2', '--no-attach'))
                self.assertEqual(self.inst()['workers'], [self.OLD_WORKER])
                self.inject(lose=[lost])
                before = (self.snapshot(), self.sessions())
                r = self.script('workspace-start', 'development-3', '--no-attach')
                self.ok(r, 1)
                self.assertIn('Nothing was changed.', r.stderr)
                self.assertEqual((self.snapshot(), self.sessions()), before)
                self.stop('development-2')
                self.assertEqual(self.inst()['workers'], [self.OLD_WORKER])
        # control: once the old session has ended, the record is stale
        self.inject()
        self.tmux('kill-session', '-t', '=x-development')
        self.ok(self.script('workspace-start', 'development-2', '--no-attach'))
        self.assertEqual(self.inst()['workers'], [])

    def test_no_server_is_an_answer(self):
        self.inject(lose=[['list-sessions', '#{session_name}']])
        self.ok(self.script('workspace-start', 'development', '--no-attach'))
        self.assertEqual(self.sessions(), ['x-development-1'])

    def test_doctor_and_status_say_that_it_is_unknown(self):
        self.old_session()
        for lost in self.LOOKUPS:
            with self.subTest(lost=lost):
                self.inject(lose=[lost])
                for script in ('workspace-doctor', 'workspace-status'):
                    self.assertIn('unknown whether session x-development from', self.out(self.script(script)), script)
        # control: a server without it, and no server, say nothing
        self.inject()
        self.tmux('kill-session', '-t', '=x-development')
        self.assertNotIn('before 0.30.0', self.out(self.script('workspace-doctor')))
        self.tmux('kill-server')
        self.assertNotIn('before 0.30.0', self.out(self.script('workspace-doctor')))


class UnansweredLookups(Faults):
    """A failed lookup is not absence, and not a permission. Each test repeats the
    command without the fault as its control."""

    ONE, TWO = 'x-development-1', 'x-development-2'
    WORKER = ('--checkout', 'web', '--role', 'executor', '--no-attach')

    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x', 'repos': {'web': 'component-a'}}
        self.write()

    def instances_path(self):
        return self.state / 'session-workspace/x/instances.json'

    def start(self, *args, **kw):
        return self.script('workspace-start', *args, '--no-attach', **kw)

    def pids(self):
        return sorted((p['name'], p['pid']) for p in self.panes())

    def lost(self, *calls):
        self.inject(lose=[list(c) for c in calls])

    def test_pane_lookups_of_a_live_agent(self):
        self.ok(self.start('development'))
        before = self.pids()
        for call in (('list-panes', '-t =x-development-1'),
                     ('list-panes', '#{pane_id}\t#{@session_workspace_project}'),
                     ('show-options', '@session_workspace_launched'),
                     ('show-options', '@session_workspace_pane')):
            with self.subTest(call=call):
                self.lost(call)
                r = self.start('development')
                self.assertEqual(self.pids(), before, self.out(r))
                self.ok(r, 1)
                self.assertIn('tmux did not', self.out(r))
        self.lost(('show-options', '@session_workspace_launched'))
        self.assertIn('"health": "unknown"', self.ok(self.script('workspace-status', '--json')))
        self.inject()
        self.assertIn('[kept]', self.ok(self.start('development')))
        self.assertIn('"health": "healthy"', self.ok(self.script('workspace-status', '--json')))

    def test_a_pane_with_an_unknown_command_is_not_taken(self):
        self.tmux('new-session', '-d', '-s', self.ONE, 'sleep 600')
        for option, value in (('project', 'x'), ('session', 'development'), ('layout', str(self.path))):
            self.tmux('set-option', '-t', '=%s:' % self.ONE, '@session_workspace_' + option, value)
        before = self.pids()
        for calls in ([('display-message', '#{pane_current_command}')], []):
            self.lost(*calls)
            r = self.start('development')
            self.ok(r, 1)
            self.assertIn('unmanaged pane occupies this slot', r.stdout)
            self.assertEqual(self.pids(), before)

    def test_an_unreadable_session_is_not_adopted(self):
        # A versioned config without peers: no scan runs before the adoption.
        self.cfg = json.loads((peers.FIXTURES / 'valid/project-a.json').read_text())
        self.write()
        (self.root / 'component-c').mkdir()
        name = 'project-a-development'
        self.tmux('new-session', '-d', '-s', name, 'sleep 600')
        self.tmux('set-option', '-t', '=%s:' % name, '@session_workspace_project', 'other')
        adopt = ('development', '--apply', '--adopt', '--confirmed')
        self.lost(('show-options', '-t =%s:' % name))
        r = self.script('workspace-reconcile', *adopt)
        self.ok(r, 1)
        self.assertIn('unknown whether session "%s" belongs to' % name, r.stderr)
        marker = lambda: self.tmux('show-options', '-t', '=%s:' % name, '-qv', '@session_workspace_project').strip()
        self.assertEqual(marker(), 'other')
        self.inject()
        self.script('workspace-reconcile', *adopt)
        self.assertEqual(marker(), self.cfg['project']['id'])

    def test_the_caller_is_unknown(self):
        self.ok(self.start('development'))
        self.ok(self.start('development-2', caller='x-lead'))
        pane = self.pane('x-orchestrator-2')['id']
        before = (self.snapshot(), self.sessions())
        self.lost(('show-options', '-p -t %s ' % pane))
        for args in (self.WORKER[:-1], ('development-3',)):
            r = self.start(*args, tmux_pane=pane)
            self.ok(r, 1)
            self.assertIn('unknown which pane runs this command', r.stderr)
            self.assertEqual((self.snapshot(), self.sessions()), before)
        self.inject()
        self.ok(self.start(*self.WORKER[:-1], tmux_pane=pane))
        self.ok(self.start('development-3', tmux_pane=pane))
        self.assertEqual([w['owner'] for w in self.inst()['workers']], ['x-orchestrator-2'])
        self.assertEqual({o['index']: o['started_by'] for o in self.inst()['orchestrators']},
                         {2: 'x-lead', 3: 'x-orchestrator-2'})

    def test_a_failed_start_keeps_the_record_of_a_live_copy(self):
        self.ok(self.start('development'))
        self.ok(self.start('development-2'))
        records = self.inst()['orchestrators']
        self.instances_path().unlink()
        self.lost(('has-session', ''))
        self.ok(self.start('development-2'), 1)
        self.assertEqual([o['index'] for o in self.inst()['orchestrators']], [o['index'] for o in records])

    def test_a_failed_worker_start_keeps_a_window_it_cannot_read(self):
        self.ok(self.start('development'))
        # Control: the window goes once tmux says that its pane has no marker.
        for calls, kept in (([['list-panes', '-t @']], 1), ([], 0)):
            windows = len(self.panes())
            self.inject(refuse=['respawn-pane'], lose=calls + [['set-option', '@session_workspace_pane']])
            self.ok(self.start(*self.WORKER[:-1], '--label', 'w%d' % kept), 1)
            self.assertEqual(len(self.panes()) - windows, kept)

    def test_reconcile_does_not_leave_out_an_unknown_copy(self):
        self.ok(self.start('development'))
        self.ok(self.start('development-2'))
        self.lost(('has-session', ''), ('list-sessions', '-F'))
        r = self.script('workspace-reconcile')
        self.ok(r, 1)
        self.assertIn('unknown whether session x-development-2 is running', r.stderr)
        self.inject()
        self.assertIn('x-development-2 / x-orchestrator-2', self.ok(self.script('workspace-reconcile')))

    def test_plan_running_is_null_without_an_answer(self):
        self.ok(self.start('development'))
        running = lambda: [p['running'] for s in self.plan('--running')['sessions'] for p in s['panes']]
        self.lost(('list-panes', '-a'))
        self.assertEqual(running(), [None])
        self.assertIn('running: unknown', self.ok(self.script('workspace-plan', '--running')))
        self.inject()
        self.assertEqual(running(), [True])
        self.tmux('kill-server')
        self.assertEqual(running(), [False])


class NumericNames(Faults):
    """Names that are equal as numbers, such as 1 and 01, are different names."""

    def setUp(self):
        super().setUp()
        self.cfg = json.loads((peers.FIXTURES / 'valid/project-a.json').read_text())
        self.services = self.cfg['sessions'][1]
        self.services.update(layout={'kind': 'standard', 'name': 'tiled'}, panes=[
            {'name': 'a', 'role': 'service', 'cwd': '.', 'command': ['sleep', '600']},
            {'name': 'b', 'role': 'service', 'cwd': '.', 'command': ['sleep', '600']}])

    def session_ids(self):
        return dict(l.split() for l in self.tmux('list-sessions', '-F', '#{session_name} #{session_id}').splitlines())

    def check_sessions(self, first, second):
        targets = dict(zip((first, second), ('development', 'services')))
        for session, name in zip(self.cfg['sessions'], targets):
            session['name'] = name
        self.write()
        self.tmux('new-session', '-d', '-s', 'keep', 'sleep 600')
        for order in ((first, second), (second, first)):
            for name, target in targets.items():
                with self.subTest(created=order, stopped=name):
                    for new in order:
                        self.tmux('new-session', '-d', '-s', new, 'sleep 600')
                        self.tmux('set-option', '-t', '=%s:' % new, '@session_workspace_project', 'project-a')
                    left = self.session_ids()
                    r = self.stop(target)
                    after = self.session_ids()
                    for new in set(order) & set(after):
                        self.tmux('kill-session', '-t', after[new])
                    del left[name]
                    self.assertEqual(after, left, self.out(r))
                    self.assertIn('[killed] %s\n' % name, self.ok(r))

    def test_sessions(self):
        self.check_sessions('1', '01')

    def test_sessions_with_ordinary_names(self):
        self.check_sessions('one', 'two')

    def check_panes(self, *names):
        for pane, name in zip(self.services['panes'], names):
            pane['name'] = name
        self.write()
        start = lambda: self.script('workspace-start', 'services', '--no-attach')
        pids = lambda: {p['name']: p['pid'] for p in self.panes()}
        self.ok(start())
        before = pids()
        self.assertEqual(set(before), set(names))
        r = start()
        self.assertEqual(self.ok(r).count('[kept]'), 2, self.out(r))
        self.assertEqual(pids(), before)
        self.ok(self.stop('services', '--pane', names[1]))
        self.assertEqual(pids(), {names[0]: before[names[0]]})
        self.ok(start())
        after = pids()
        self.assertEqual((set(after), after[names[0]]), (set(names), before[names[0]]))

    def test_panes(self):
        self.check_panes('1', '01')

    def test_panes_with_ordinary_names(self):
        self.check_panes('one', 'two')


if __name__ == '__main__':
    unittest.main()
