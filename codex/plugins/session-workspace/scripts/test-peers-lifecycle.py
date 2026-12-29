#!/usr/bin/env python3
"""Schema-6 peer orchestrators: engine lifecycle (instances.json, start/stop of
orchestrator copies and workers, show/hide, ownership, stale records).

Everything runs on a private tmux server (tmux_sandbox.py: every tmux call
pinned to one -S socket under /tmp/swtmux-*), with a
stand-in `codex` that only draws an input line, and a temporary XDG_STATE_HOME
and HOME. The engine scripts run as subprocesses. Synthetic data only; no paid calls, real agents or user stores.
"""
import json
import os
from pathlib import Path
import pty
import re
import runpy
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

HERE = Path(os.environ.get('WORKSPACE_TEST_SCRIPTS', Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tmux_sandbox  # noqa: E402  (test infrastructure, always from this directory)
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
REPO_ROOT = Path(__file__).resolve().parents[3]
BASE_ENV = {k: v for k, v in os.environ.items()
            if not k.startswith(('SESSION_', 'KNOWLEDGE_')) and k not in ('TMUX', 'TMUX_PANE', 'XDG_STATE_HOME', 'TMUX_TMPDIR')}

AGENT = r'''#!/usr/bin/env bash
# Stand-in agent: draws an input line and stays up.
printf '\033[2J\033[Hstand-in agent\n\n› '
while :; do sleep 1; done
'''

HELD = '[held]'


def peers_config():
    return json.loads((FIXTURES / 'valid/peers-v6.json').read_text())


class Base(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='wpl-', dir='/tmp')
        self.root = Path(self.tmp.name).resolve()
        for d in ['component-a', 'component-b', '.agent-workspace', '.tmp/scheduler/tasks', '.tmp/messages', 'state', 'bin', 'home']:
            (self.root / d).mkdir(parents=True)
        agent = self.root / 'bin/codex'
        agent.write_text(AGENT)
        agent.chmod(agent.stat().st_mode | stat.S_IXUSR)
        self.state = self.root / 'state'
        # Every tmux call, the engine's included, goes to this sandbox's socket.
        self.sandbox = tmux_sandbox.Sandbox()
        self.addCleanup(self.sandbox.teardown)
        boxed = self.sandbox.env(BASE_ENV)
        self.env = dict(boxed, PATH=str(self.root / 'bin') + os.pathsep + boxed['PATH'],
                        XDG_STATE_HOME=str(self.state), HOME=str(self.root / 'home'),
                        SESSION_WORKSPACE_STOP_GRACE_SECONDS='0', SESSION_WORKSPACE_AGENT_READY_TIMEOUT='20',
                        SESSION_WORKSPACE_AGENT_READY_SETTLE_MS='200', SESSION_WORKSPACE_LOCK_TIMEOUT='60',
                        PYTHONDONTWRITEBYTECODE='1')
        self.cfg = peers_config()
        self.path = self.root / '.agent-workspace/workspace.json'
        self.write()

    def tearDown(self):
        # Kill the server first (sandbox teardown runs as a cleanup after this,
        # and is a no-op once the server is gone), then remove the files.
        self.sandbox.kill_server()
        # A detached idle watcher may still be finishing its stop record.
        for _ in range(40):
            try:
                self.tmp.cleanup()
                return
            except OSError:
                time.sleep(0.25)
        self.tmp.cleanup()

    # -- helpers -------------------------------------------------------------
    def write(self):
        self.path.write_text(json.dumps(self.cfg))

    def script(self, name, *args, caller=None, tmux_pane=None, env=None, config=True, timeout=120, bind=True, cwd=None):
        e = dict(env or self.env)
        if caller:
            e['SESSION_WORKSPACE_PANE_NAME'] = caller
            if bind:
                # a real harness launch sets the identity and the config together
                e['SESSION_WORKSPACE_CONFIG'] = str(self.path)
        if tmux_pane:
            e['TMUX_PANE'] = tmux_pane
        argv = ['bash', str(HERE / (name + '.sh')), *args]
        if config:
            argv += ['--config', str(self.path)]
        return subprocess.run(argv, env=e, capture_output=True, text=True, timeout=timeout, cwd=cwd)

    def out(self, r):
        return r.stdout + r.stderr

    def tmux(self, *args, check=True):
        r = subprocess.run(['tmux', *args], env=self.env, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise AssertionError('tmux %s: %s' % (' '.join(args), r.stderr))
        return r.stdout

    def instances_path(self):
        return self.state / 'session-workspace/sample/instances.json'

    def inst_bytes(self):
        p = self.instances_path()
        return p.read_bytes() if p.exists() else None

    def inst(self):
        p = self.instances_path()
        return json.loads(p.read_text()) if p.exists() else {'orchestrators': [], 'workers': []}

    def plan(self, *args):
        r = self.script('workspace-plan', '--json', *args)
        self.assertEqual(r.returncode, 0, self.out(r))
        return json.loads(r.stdout)

    def sessions(self):
        return sorted(self.tmux('list-sessions', '-F', '#{session_name}', check=False).split())

    def panes(self):
        rows = []
        # Preserve the tab delimiter when the test runner has no UTF-8 locale.
        for line in self.tmux('-u', 'list-panes', '-a', '-F', '#{session_name}\t#{window_index}\t#{pane_id}\t#{@session_workspace_pane}\t#{pane_pid}\t#{window_width}\t#{window_height}\t#{pane_dead}', check=False).splitlines():
            c = line.split('\t')
            rows.append(dict(session=c[0], window=int(c[1]), id=c[2], name=c[3], pid=c[4], cols=int(c[5]), rows=int(c[6]), dead=c[7] == '1'))
        return rows

    def pane(self, name):
        found = [p for p in self.panes() if p['name'] == name]
        return found[0] if found else None

    def start_base(self):
        r = self.script('workspace-start', 'development', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNotNone(self.pane('sample-master'))

    def start_copy(self, n=2):
        r = self.script('workspace-start', 'development-%d' % n, '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        return r

    def worker(self, checkout='web', role='executor', label=None, show=False, owner=None, caller=None, **kw):
        args = ['--checkout', checkout, '--role', role, '--no-attach']
        if label:
            args += ['--label', label]
        if show:
            args.append('--show')
        if owner:
            args += ['--owner', owner]
        return self.script('workspace-start', *args, caller=caller, **kw)

    def snapshot(self):
        """Everything a refused call must leave alone."""
        return (self.inst_bytes(), sorted((p['session'], p['window'], p['id'], p['name']) for p in self.panes()))

    def assert_held(self, r, owner, rc=3):
        self.assertEqual(r.returncode, rc, self.out(r))
        line = [l for l in r.stdout.splitlines() if l.startswith('  [held]')]
        self.assertTrue(line, self.out(r))
        self.assertIn('owner ' + owner, line[0])


class CompactLayout(Base):
    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x', 'orchestrator': 'component-b', 'repos': {'web': 'component-a'}}
        self.write()

    def test_missing_option_value(self):
        verbs = ('plan', 'status', 'start', 'stop', 'restart', 'reconcile', 'doctor', 'browser-config')
        options = [(verb, '--config', str(self.path)) for verb in verbs]
        options += [('browser-config', '--browser', 'web-services'), ('browser-config', '--provider', 'codex'),
                    ('start', '--restart-caller', '')]
        for verb, option, value in options:
            with self.subTest(verb=verb, option=option):
                valid = self.script('workspace', verb, option, value, '--help', config=False, timeout=3)
                self.assertEqual(valid.returncode, 0, self.out(valid))
                missing = self.script('workspace', verb, option, config=False, timeout=3)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn('Usage: workspace-' + verb, missing.stderr)
        missing = self.script('validate-config', '--config', config=False, timeout=3)
        self.assertEqual(missing.returncode, 1)
        self.assertIn('Usage: validate-config', missing.stderr)

    def test_default_project(self):
        self.cfg = {'project': 'x'}
        self.write()
        before = self.path.read_bytes()
        p = self.plan()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(p['peers']['advisory'])
        self.assertFalse(p['harness']['active'])
        self.assertEqual([e['id'] for e in p['environments']], ['main'])
        self.assertEqual(p['sessions'][0]['panes'][0]['cwd'], str(self.root))
        self.cfg.update(orchestrator='.', repos={'main': '.'})
        self.write()
        self.assertEqual(self.plan(), p)
        for invalid in ({'repos': {}}, {'repos': None}, {'mode': 'compact'}, {'schema_version': 6},
                        {'harness': {'enabled': True}}, {'peers': {'advisory': True}}):
            self.path.write_text(json.dumps(dict(project='x', **invalid)))
            self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0, invalid)
        self.assertEqual(self.sessions(), [])


    def test_plan_and_paths(self):
        self.cfg['runtimes'] = {'executor': 'claude'}
        self.cfg['repos'].update({'nested': 'component-a', 'control': '.', 'external': str(self.root.parent)})
        self.write()
        p = self.plan()
        self.assertTrue(p['peers']['advisory'])
        self.assertFalse(p['harness']['active'])
        self.assertEqual(p['peers']['limits'], {})
        self.assertEqual(set(p['sessions'][0]['pinned_session_env']),
                         {'SESSION_CHAT_TARGET_MESSAGES_DIR', 'SESSION_SCHEDULER_HOME', 'SESSION_CONTEXT_HOME'})
        self.assertEqual(p['sessions'][0]['panes'][0]['cwd'], str(self.root / 'component-b'))
        for bad in ({'project': '../escape'}, {'repos': {}}, {'repos': {'web': 'missing'}},
                    {'runtimes': {'reviewer': 'shell'}}, {'harness': {'enabled': True}},
                    {'schema_version': 6}, {'repos': {'a/b': '.'}}):
            self.path.write_text(json.dumps(dict(self.cfg, **bad)))
            self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0, bad)
        legacy = peers_config()
        legacy['peers']['advisory'] = True
        self.path.write_text(json.dumps(legacy))
        self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0)

    def managed(self):
        self.cfg['services'] = {'app': {'repo': 'web', 'command': ['sleep', '600'], 'port': 38080,
                                        'idle_stop_minutes': 30, 'idle_activity': ['output']}}
        self.cfg['browser'] = {'repo': 'web', 'chrome_program': 'fixture-chrome', 'port': 39222,
                               'mcp_package': 'chrome-devtools-mcp@1.2.3', 'idle_stop_minutes': 10}
        self.write()

    def reviewed(self):
        self.cfg['reviewed_git'] = {
            'targets': {'web': {'remote': 'origin', 'work_branch': 'topic', 'release_branch': 'main'}},
            'gates': {'audit_ttl_minutes': 45},
        }
        self.write()

    def test_managed_reviewed_git(self):
        self.managed()
        self.assertNotIn('orchestration', self.plan())
        self.cfg['repos'].update(web=str(self.root.parent), control='.')
        self.reviewed()
        p = self.plan()
        self.assertTrue(p['peers']['advisory'])
        self.assertFalse(p['harness']['active'])
        self.assertEqual(p['environments'][0]['services'], ['web-services'])
        o = p['orchestration']
        self.assertTrue(o['active'] and o['advisory'])
        self.assertEqual(o['profile'], 'reviewed-git-v1')
        self.assertEqual(o['gates'], {'plan_review_ttl_minutes': 60, 'audit_ttl_minutes': 45})
        t, = o['targets']
        self.assertEqual(t['cwd'], str(self.root.parent.resolve()))
        self.assertEqual(t['environment'], 'web')
        self.assertEqual((t['executor'], t['reviewer'], t['orchestrator']), (None, None, None))
        self.assertEqual((t['remote'], t['work_branch'], t['release_branch']), ('origin', 'topic', 'main'))
        self.assertEqual(t['deploy'], {'strategy': 'merge-no-ff-v1', 'align_work_after_release': False})
        # Alias paths are resolved before deciding which checkout owns a target.
        original = self.cfg['repos']
        self.cfg['repos'] = {'web': '.', 'alias': 'component-a/..'}
        self.write()
        ambiguous = self.script('workspace-plan', '--json')
        self.assertNotEqual(ambiguous.returncode, 0)
        self.assertIn('unambiguous checkout', self.out(ambiguous))
        self.cfg['repos'] = original
        good = self.cfg['reviewed_git']
        target = good['targets']['web']
        for bad in [{'targets': {'web': dict(target, **update)}} for update in (
                {'cwd': '.'}, {'work_branch': 'main'}, {'work_branch': '../invalid'},
                {'release_branch': 'bad branch'}, {'remote': '-bad'}, {'align_work_after_release': 1}
        )] + [None, {}, {'targets': {}}, {'targets': {'missing': target}},
              dict(good, gates={'audit_ttl_minutes': 0}), dict(good, gates={'unknown': 60}),
              dict(good, gates={'plan_review_ttl_minutes': True}), dict(good, enabled=False)]:
            self.path.write_text(json.dumps(dict(self.cfg, reviewed_git=bad)))
            self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0, bad)

    def test_managed_plan(self):
        self.managed()
        self.cfg['repos']['web'] = str(self.root.parent)
        self.write()
        p = self.plan()
        self.assertTrue(p['peers']['advisory'])
        self.assertEqual(set(p['peers']['defaults']), {'orchestrator', 'executor', 'reviewer'})
        self.assertEqual([s['id'] for s in p['sessions']], ['development', 'web-services'])
        self.assertEqual(p['environments'][0]['services'], ['web-services'])
        self.assertEqual(p['sessions'][1]['pinned_session_env'], [])
        app, browser = p['sessions'][1]['panes']
        self.assertEqual(app['cwd'], str(self.root.parent.resolve()))
        self.assertEqual(app['idle_activity'], ['output'])
        self.assertEqual(app['command'], ['sleep', '600'])
        self.assertTrue(browser['browser'])
        self.assertEqual(browser['idle_stop_minutes'], 10)
        self.assertIn('--remote-debugging-port=39222', browser['command'])
        self.assertIn('--user-data-dir=' + p['browser']['profile_dir'], browser['command'])
        r = self.script('workspace', 'plan', '--environment', 'web', '--services', '--json')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual([s['id'] for s in json.loads(r.stdout)['sessions']], ['web-services'])
        r = self.script('workspace-browser-config', '--json')
        self.assertEqual(r.returncode, 0, self.out(r))
        client = json.loads(r.stdout)
        self.assertEqual(client['mode'], 'dry-run')
        for value in (client['codex']['block'], client['claude']['entry']['args']):
            self.assertIn('--browser-url=http://127.0.0.1:39222', value)

    def test_managed_multiple_browsers(self):
        self.managed()
        before = self.plan()['browser']
        b = self.cfg.pop('browser')
        self.cfg['browsers'] = [b, dict(b, session_id='second', port=39223, mcp_server_name='other')]
        self.write()
        p = self.plan()
        self.assertEqual(before, p['browser'])
        self.assertEqual(len({b['profile_dir'] for b in p['browsers']}), 2)
        self.assertNotEqual(self.script('workspace-browser-config', '--json').returncode, 0)
        r = self.script('workspace-browser-config', '--json', '--browser', 'second')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(json.loads(r.stdout)['claude']['server'], 'other')
        self.cfg['repos']['api'] = 'component-b'
        self.cfg['browsers'][1]['repo'] = 'api'
        self.write()
        r = self.script('workspace', 'plan', '--environment', 'api', '--services', '--json')
        self.assertEqual(r.returncode, 0, self.out(r))
        for scoped in (json.loads(r.stdout), self.plan('second')):
            self.assertEqual([b['session_id'] for b in scoped['browsers']], ['second'])
            self.assertEqual(scoped['browser']['port'], 39223)
        self.assertIsNone(self.plan('development')['browser'])

    def test_managed_doctor(self):
        self.env['XDG_CACHE_HOME'] = str(self.root / 'cache')
        self.managed()
        self.cfg['repos']['web'] = str(self.root.parent)
        self.cfg['browser']['chrome_program'] = sys.executable
        self.write()
        profile = Path(self.plan()['browser']['profile_dir'])
        self.assertIn(self.root, profile.parents)
        (profile.parent / 'session-other').mkdir(parents=True)
        r = self.script('workspace-doctor', '--json')
        checks = {c['id']: c['status'] for c in json.loads(r.stdout)['checks']}
        self.assertEqual(checks['panes.cwd'], 'OK')
        self.assertEqual(checks['browser.web-services.program'], 'OK')
        self.assertNotIn('browser.web-services.profile_migration', checks)
        (profile.parent.parent / 'Default').mkdir()
        r = self.script('workspace-doctor', '--json')
        self.assertIn('browser.web-services.profile_migration', [c['id'] for c in json.loads(r.stdout)['checks']])
        self.assertFalse(profile.exists())

    def test_managed_standalone(self):
        self.managed()
        self.cfg['browser'].pop('repo')
        self.write()
        p = self.plan()
        self.assertEqual(p['browser']['session_id'], 'browser')
        self.assertEqual(p['environments'][0]['services'], ['web-services'])
        self.assertEqual(p['sessions'][-1]['panes'][0]['cwd'], str(self.root))
        self.assertNotEqual(self.script('workspace-browser-config', '--browser', 'unknown', '--json').returncode, 0)
        self.assertEqual(self.script('workspace-browser-config', '--json').returncode, 0)

    def test_managed_invalid(self):
        self.managed()
        b = self.cfg['browser']
        a = self.cfg['services']['app']
        for bad in [{'services': {'app': dict(a, **change)}} for change in (
                {'repo': 'missing'}, {'command': 'run'}, {'command': []}, {'command': [1]},
                {'port': False}, {'port': 39222}, {'cwd': '..'}, {'idle_stop_minutes': 0}
        )] + [{'browser': dict(b, **change)} for change in (
                {'session_id': 'development'}, {'mcp_package': 'chrome-devtools-mcp@latest'},
                {'idle_activity': ['output']}, {'port': 65536}, {'repo': 'missing'}
        )] + [{'browsers': [b]}, {'services': []}]:
            self.path.write_text(json.dumps(dict(self.cfg, **bad)))
            self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0, bad)
        self.cfg.pop('browser')
        for change in ({}, {'port': 39223}, {'port': 39223, 'mcp_server_name': 'other', 'session_id': '../bad'}):
            self.cfg['browsers'] = [b, dict(b, session_id='other')]
            self.cfg['browsers'][1].update(change)
            self.write()
            self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0, change)

    def test_empty_service_argument(self):
        self.fake('show-args', 'printf "%s\\n" "$@" > args.tmp && mv args.tmp args\nexec sleep 600')
        args = ['--prefix', '', '--mode', 'dev']
        self.cfg['services'] = {'app': {'repo': 'web', 'command': ['show-args', *args]}}
        self.write()
        r = self.script('workspace-start', 'web-services', '--pane', 'service-app')
        self.assertEqual(r.returncode, 0, self.out(r))
        record = self.root / 'component-a/args'
        deadline = time.monotonic() + 5
        while not record.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertEqual(record.read_text().splitlines(), args)

    def test_managed_lifecycle(self):
        self.managed()
        # Only the application is selected. The Chrome stand-in must stay down.
        app = self.cfg['services']['app']
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            probe.listen()
            app['port'] = probe.getsockname()[1]
            app['command'] = [sys.executable, '-m', 'http.server', str(app['port']), '--bind', '127.0.0.1']
            self.write()
            blocked = self.script('workspace', 'start', 'web-services', '--pane', 'x-service-app', '--no-attach')
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn('service port occupied', self.out(blocked))
            self.assertEqual(self.sessions(), [])
        for verb, flags in [('start', ['--no-attach']), ('stop', ['--confirmed'])]:
            r = self.script('workspace', verb, 'web-services', '--pane', 'x-service-app', *flags)
            self.assertEqual(r.returncode, 0, self.out(r))
            if verb == 'start':
                self.assertEqual(self.sessions(), ['x-web-services'])
                self.assertEqual([p['name'] for p in self.panes()], ['x-service-app'])
                self.assertIn('idle stop armed', r.stdout)
                status = self.script('workspace', 'status', 'web-services', '--json')
                self.assertEqual(status.returncode, 0, self.out(status))
                rows = {p['pane']: p for p in json.loads(status.stdout)}
                self.assertEqual(rows['x-service-app']['readiness'], 'listening')
                self.assertFalse(rows['x-browser-web-services']['running'])
        self.assertIsNone(self.pane('x-service-app'))

    LISTENER = """import os, socket, subprocess, sys, time
port, mode = int(sys.argv[1]), sys.argv[2]
if mode.startswith('parent'):
    # The service's own child listens without a terminal, as under a container runtime.
    subprocess.Popen([sys.executable, __file__, sys.argv[1], mode.replace('parent', 'child')], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(600)
parent, end = os.getppid(), time.monotonic() + 120
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(('127.0.0.1', port))
s.listen()
while time.monotonic() < end and (mode != 'child-ends' or os.getppid() == parent):
    time.sleep(0.02)
"""

    def service(self, mode='pane'):
        """A project whose service listens on a free port. Returns the port."""
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            port = free.getsockname()[1]
        self.managed()
        del self.cfg['browser']
        self.program = self.root / 'listener.py'
        self.program.write_text(self.LISTENER)
        self.cfg['services']['app'].update(port=port, command=[sys.executable, str(self.program), str(port), mode])
        del self.cfg['services']['app']['idle_stop_minutes'], self.cfg['services']['app']['idle_activity']
        self.write()
        return port

    def wait_port(self, port, state='listening'):
        deadline = time.monotonic() + 30
        while (subprocess.run([sys.executable, str(HERE / 'service-ports.py'), 'probe', str(port)],
                              capture_output=True, text=True).stdout.strip() == 'listening') != (state == 'listening'):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.1)

    def instances_path(self):
        project = self.cfg['project']  # a versioned file has {'id': ...}
        return self.state / 'session-workspace' / (project if isinstance(project, str) else project['id']) / 'instances.json'

    def everything(self):
        """The records of project x and every pane with its process."""
        records = self.inst_bytes()
        self.assertIsNotNone(records)
        return records, self.tmux('list-panes', '-a', '-F', '#{session_name} #{pane_id} #{pane_pid} #{@session_workspace_pane}')

    def fake(self, tool, text):
        path = self.root / 'bin' / tool
        path.write_text('#!/bin/sh\n' + text.replace('REAL', shutil.which(tool, path=self.env['PATH']) or tool) + '\n')
        path.chmod(0o700)
        return path.unlink

    def restart(self, target='web-services', *args, **kw):
        return self.script('workspace-restart', target, '--no-attach', '--no-save', *args, **kw)

    def restart_refused(self, text, *args, **kw):
        before = self.everything()
        r = self.restart(*args, **kw)
        self.assertEqual((r.returncode, self.everything()), (1, before), self.out(r))
        self.assertIn(text, r.stderr)
        self.assertIn('Nothing was stopped.', r.stderr)

    def up(self, *args):
        r = self.script('workspace-start', 'all', '--no-attach', *args)
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(label='kept')  # a record that a refusal must keep
        self.assertEqual(r.returncode, 0, self.out(r))

    def test_restart_with_a_service_that_is_down(self):
        port = self.service()
        self.up('--no-services')
        name = 'service port %d (x-service-app) is held by ' % port
        # A holder without a terminal, and no live service pane.
        other = subprocess.Popen([sys.executable, str(self.program), str(port), 'plain'], start_new_session=True,
                                 stdin=subprocess.DEVNULL)
        try:
            self.wait_port(port)
            for target in ('web-services', 'all'):
                self.restart_refused(name + 'pid %d (' % other.pid, target)
            # A query that fails is no answer. The start would refuse only after the stop.
            for query in ('*.schema_version*.port*.command*', '*.browsers*.session_id*'):
                repair = self.fake('jq', 'case "$*" in %s) exit 5;; esac\nexec "REAL" "$@"' % query)
                self.restart_refused('could not be checked', 'web-services')
                repair()
            for tool in ('lsof', 'ps'):
                repair = self.fake(tool, 'exit 1')
                self.restart_refused(name, 'web-services')
                repair()
            # Control: a start that leaves the services out does not need the port.
            r = self.restart('web-services', '--no-services')
            self.assertEqual(r.returncode, 0, self.out(r))
        finally:
            other.kill()
            other.wait()
        # Control: with the port free the service starts, and its own listener is no
        # reason to refuse or to warn.
        r = self.restart()
        self.assertEqual(r.returncode, 0, self.out(r))
        self.wait_port(port)
        first = self.pane('x-service-app')['id']
        r = self.restart()
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertNotIn('WARNING: service port', r.stderr)
        self.assertNotEqual(self.pane('x-service-app')['id'], first)
        self.wait_port(port)

    def test_a_failed_lsof_is_no_complete_answer(self):
        port = self.service()
        self.up()
        self.wait_port(port)
        r = self.restart()  # control: a complete answer that names the pane's own program
        self.assertEqual((r.returncode, 'WARNING: service port' in r.stderr), (0, False), self.out(r))
        self.wait_port(port)
        repair = self.fake('lsof', '"REAL" "$@"\nexit 1')
        r = self.restart()
        repair()
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('WARNING: service port %d (x-service-app) is held by pid ' % port, r.stderr)

    def test_restart_with_a_listener_without_a_terminal(self):
        # Its service pane is live. The start decides whether the stop freed the port.
        port = self.service('parent-ends')
        self.up()
        self.wait_port(port)
        r = self.restart()
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('WARNING: service port %d (x-service-app) is held by pid ' % port, r.stderr)
        self.assertIn('The start will refuse if the port is still held after the stop.', r.stderr)
        self.assertIn('[killed] x-web-services', r.stdout)
        self.wait_port(port)
        # One that survives its pane: the same warning, then the start refuses.
        r = self.script('workspace-stop', 'web-services', '--confirmed', '--no-save')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.wait_port(port, 'free')
        self.cfg['services']['app']['command'][-1] = 'parent-stays'
        self.write()
        r = self.script('workspace-start', 'web-services', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.wait_port(port)
        r = self.restart()
        held = re.search(r'WARNING: service port %d \(x-service-app\) is held by pid (\d+) ' % port, r.stderr)
        self.assertTrue(held, self.out(r))
        os.kill(int(held[1]), 9)
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('service port occupied before launch', self.out(r))

    def test_restart_with_a_listener_on_another_terminal(self):
        # The service pane is live but does not listen; another terminal holds the port.
        port = self.service()
        self.cfg['services']['app']['command'] = ['sleep', '600']
        self.write()
        self.up()
        listen = '%s %s %d plain' % (sys.executable, self.program, port)
        self.tmux('new-session', '-d', '-s', 'bystander', listen)
        self.wait_port(port)
        for target in ('web-services', 'all'):
            self.restart_refused('on another terminal, which this restart does not stop', target)
        # tmux does not say which panes end.
        repair = self.fake('tmux', 'case "$*" in *list-panes*pane_tty*) echo "lost server" >&2; exit 1;; esac\nexec "REAL" "$@"')
        self.restart_refused('unknown whether the stop frees the service ports', 'web-services')
        repair()
        # Control: with that terminal gone the restart goes through.
        self.tmux('kill-session', '-t', '=bystander')
        self.wait_port(port, 'free')
        r = self.restart()
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertNotIn('WARNING: service port', r.stderr)

    def test_service_session_named_clients(self):
        port = self.service()
        self.cfg['services']['app'].update(session_id='clients', command=['sleep', '600'])
        self.write()
        with socket.socket() as other:
            other.bind(('127.0.0.1', port))
            other.listen()
            r = self.script('workspace-start', 'clients', '--pane', 'service-app')
            self.assertEqual(r.returncode, 1, self.out(r))
            self.assertIn('service port occupied before launch', r.stderr)
        r = self.script('workspace-start', 'clients', '--pane', 'service-app')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.restart('clients')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNotNone(self.pane('x-service-app'))

    def test_a_session_id_is_no_mode_of_the_port_check(self):
        port = self.service()
        plan = self.plan()
        for session in plan['sessions']:
            if session['id'] == 'web-services':
                session['id'] = 'before-stop'
        def check(*args):
            return subprocess.run([sys.executable, str(HERE / 'service-ports.py'), ':preflight', *args], input=json.dumps(plan),
                                  env=self.env, capture_output=True, text=True)
        self.assertEqual(check('before-stop', 'x-service-app').returncode, 0)  # control: the port is free
        with socket.socket() as other:
            other.bind(('127.0.0.1', port))
            other.listen()
            r = check('before-stop', 'x-service-app')
            self.assertEqual(r.returncode, 1, self.out(r))
            self.assertIn('service port occupied before launch', r.stderr)

    def test_restart_needs_curl_before_the_stop(self):
        self.managed()
        del self.cfg['services']
        self.write()
        self.up('--no-services')
        # Every program of PATH except curl.
        bare = self.root / 'no-curl'
        bare.mkdir()
        for folder in self.env['PATH'].split(os.pathsep):
            for program in sorted(Path(folder).glob('*')) if Path(folder).is_dir() else ():
                if program.name != 'curl' and program.exists() and not (bare / program.name).exists():
                    (bare / program.name).symlink_to(program)
        env = dict(self.env, PATH=str(bare))
        args = ('web-services', '--no-attach', '--no-save')
        self.restart_refused('curl is required to verify browser readiness. Nothing was stopped.', env=env)
        # Control: without the services nothing needs curl.
        r = self.script('workspace-restart', *args, '--no-services', env=env)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[killed] x-web-services', r.stdout)

    def test_managed_service_group(self):
        # Keep a separate checkout's session down. Development copies do not own services.
        self.managed()
        self.reviewed()
        del self.cfg['browser']
        self.cfg['repos']['api'] = 'component-b'
        self.cfg['services'] = {'web': {'command': ['sleep', '600']},
                                'api': {'command': ['sleep', '600']},
                                'second': {'repo': 'web', 'command': ['sleep', '600']}}
        self.write()
        r = self.script('workspace', 'start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), ['x-development-1'])
        flags = ('--environment', 'web', '--services')
        r = self.script('workspace', 'start', *flags)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), ['x-development-1', 'x-web-services'])
        self.start_copy()
        r = self.script('workspace', 'stop', 'development-2', '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual({p['name'] for p in self.panes()},
                         {'x-orchestrator-1', 'x-service-web', 'x-service-second'})
        r = self.script('workspace', 'stop', *flags, '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), ['x-development-1'])

    def test_managed_devtools(self):
        self.managed()
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        chrome = self.root / 'bin' / 'fixture-chrome'
        chrome.write_text("""#!/usr/bin/env python3
import os, sys
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
args = dict(arg.split('=', 1) for arg in sys.argv[1:] if '=' in arg)
port = int(args['--remote-debugging-port'])
root = Path(args['--user-data-dir'])
(root / 'json').mkdir(parents=True, exist_ok=True)
os.chdir(root)
Path('json/version').write_text('{"Browser":"fixture/1","webSocketDebuggerUrl":"ws://127.0.0.1:%d/devtools/browser/test"}' % port)
HTTPServer(('127.0.0.1', port), SimpleHTTPRequestHandler).serve_forever()
""")
        chrome.chmod(0o700)
        self.cfg['browser'].update(port=port, chrome_program=str(chrome))
        self.write()
        flags = ('web-services', '--pane', 'x-browser-web-services')
        r = self.script('workspace', 'start', *flags, '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual([p['name'] for p in self.panes()], ['x-browser-web-services'])
        claim = self.state / 'session-workspace' / 'browser-ports' / str(port)
        self.assertEqual(claim.read_text().strip(), 'x')
        r = self.script('workspace', 'status', '--environment', 'web', '--services', '--json')
        self.assertEqual(r.returncode, 0, self.out(r))
        rows = {item['pane']: item for item in json.loads(r.stdout)['results'][0]}
        self.assertEqual(rows['x-browser-web-services']['endpoint']['browser'], 'fixture/1')
        self.assertTrue(rows['x-browser-web-services']['endpoint']['up'])
        self.assertEqual(rows['x-browser-web-services']['idle']['minutes'], 10)
        self.assertFalse(rows['x-service-app']['running'])
        r = self.script('workspace', 'stop', *flags, '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNone(self.pane('x-browser-web-services'))
        self.assertFalse(claim.exists())

    def test_recall_at_agent_launch(self):
        # These ambient values reach the private tmux server before any agent starts.
        self.env.update(KNOWLEDGE_AUTO_RECALL='off', KNOWLEDGE_RECALL_ON_AGENT_MESSAGES='false',
                        SESSION_CHAT_NOTIFICATIONS='{"decision":false}')
        probe = ('printf "%s\\n" "${0##*/}" "$SESSION_WORKSPACE_ROLE" "$KNOWLEDGE_AUTO_RECALL" '
                 '"$KNOWLEDGE_RECALL_ON_AGENT_MESSAGES" "$SESSION_CHAT_NOTIFICATIONS" '
                 '> "$XDG_STATE_HOME/$SESSION_WORKSPACE_PANE_NAME.recall"\n')
        for provider in ('codex', 'claude'):
            stub = self.root / 'bin' / provider
            stub.write_text(AGENT.replace('printf ', probe + 'printf ').replace('›', '❯' if provider == 'claude' else '›'))
            stub.chmod(0o700)

        for provider, mode, messages in [('codex', 'prompt', 'false'), ('claude', 'session', 'true')]:
            self.cfg.update(lead={'runtime': provider},
                            runtimes={r: provider for r in ('orchestrator', 'executor', 'reviewer')},
                            notifications={'routine': False, 'milestone': provider == 'claude'},
                            knowledge={'auto_recall': mode, 'recall_on_agent_messages': messages == 'true'})
            self.write()
            r = self.script('workspace-start', 'all', '--no-attach')
            self.assertEqual(r.returncode, 0, self.out(r))
            for role in ('executor', 'reviewer'):
                r = self.worker(role=role, label='a', caller='x-orchestrator-1')
                self.assertEqual(r.returncode, 0, self.out(r))
            for name, role in [('x-lead', 'lead'), ('x-orchestrator-1', 'orchestrator'),
                               ('x-web-executor-a', 'executor'), ('x-web-reviewer-a', 'reviewer')]:
                values = (self.state / (name + '.recall')).read_text().splitlines()
                self.assertEqual(values[:4], [provider, role, mode, messages])
                self.assertEqual(json.loads(values[4]), self.cfg['notifications'])
            r = self.script('workspace-stop', 'all', '--confirmed')
            self.assertEqual(r.returncode, 0, self.out(r))

        # A new launch after removing the settings must get the original defaults.
        del self.cfg['knowledge']
        del self.cfg['notifications']
        self.write()
        r = self.script('workspace-start', 'lead', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual((self.state / 'x-lead.recall').read_text().splitlines(), ['claude', 'lead', '1', 'true', '{}'])

    def test_compact_launch_settings(self):
        # Record the arguments the real tmux launch passed to each stand-in.
        for provider in ('codex', 'claude'):
            stub = self.root / 'bin' / provider
            probe = 'printf "%s\\n" "${0##*/}" "$@" > "$XDG_STATE_HOME/$SESSION_WORKSPACE_PANE_NAME.args"\n'
            stub.write_text(AGENT.replace('printf ', probe + 'printf ').replace('›', '❯' if provider == 'claude' else '›'))
            stub.chmod(0o700)

        self.cfg['defaults'] = {'orchestrator': {'model': 'lead-v1', 'effort': 'high'},
                                'executor': {'model': 'build-v1', 'effort': 'medium'},
                                'reviewer': {'model': 'review-v1', 'effort': 'high'}}
        self.write()
        master = 'x-orchestrator-1'

        def run(*args, ok=True):
            r = self.script('workspace', *args, caller=master)
            self.assertEqual(r.returncode == 0, ok, self.out(r))
            return r.stdout if ok else r.stderr

        def check_args(pane, provider, model, effort):
            args = (self.state / (pane + '.args')).read_text().splitlines()
            self.assertEqual(args[0], provider)
            fields = [args[i+1] for i, opt in enumerate(args) if opt == '--model']
            self.assertEqual(fields, [] if model == 'inherit' else [model])
            levels = [args[i+1] for i, opt in enumerate(args) if opt == '--effort']
            settings = [x for x in args if x.startswith('model_reasoning_effort=')]
            self.assertEqual(levels, [effort] if provider == 'claude' and effort != 'inherit' else [])
            self.assertEqual(settings, ['model_reasoning_effort=' + effort]
                             if provider == 'codex' and effort != 'inherit' else [])

        plan = self.plan()
        self.assertEqual(plan['peers']['defaults']['executor'],
                         dict(runtime='codex', model='build-v1', effort='medium'))
        self.assertIn('default reviewer: runtime=codex model=review-v1 effort=high', run('plan'))
        r = self.script('workspace', 'start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        run('start', '--checkout', 'web', '--role', 'executor', '--label', 'a', '--model', 'build-v2')
        check_args(master, 'codex', 'lead-v1', 'high')
        a = 'x-web-executor-a'
        check_args(a, 'codex', 'build-v2', 'medium')
        review = ('start', '--checkout', 'web', '--role', 'reviewer')
        run(*review, '--label', 'b', '--runtime', 'claude', '--effort', 'low')
        b = 'x-web-reviewer-b'
        check_args(b, 'claude', 'inherit', 'low')
        run(*review, '--label', 'c', '--runtime', 'claude', '--model', 'critic[1m]')
        c = 'x-web-reviewer-c'
        check_args(c, 'claude', 'critic[1m]', 'inherit')
        run(*review, '--label', 'd', '--effort', 'inherit')
        d = 'x-web-reviewer-d'
        check_args(d, 'codex', 'review-v1', 'inherit')

        # Hide/show, default changes, a stale record and a stable-label retry
        # all rebuild the plan. A live worker retains both explicit and omitted fields.
        self.cfg['defaults']['reviewer'] = {'model': 'review-v2', 'effort': 'medium'}
        self.cfg['runtimes'] = {'executor': 'claude'}
        self.write()
        run('show', b)
        run('hide', b)
        self.tmux('kill-pane', '-t', self.pane(d)['id'])
        run(*review, '--label', 'e')
        e = 'x-web-reviewer-e'
        check_args(e, 'codex', 'review-v2', 'medium')
        original = self.pane(b)['id']
        run(*review, '--label', 'b')
        run(*review, '--label', 'b', '--runtime', 'claude', '--effort', 'low')
        for flag, value in [('--runtime', 'codex'), ('--effort', 'high'), ('--model', 'critic-v2')]:
            self.assertIn('already has different launch settings', run(*review, '--label', 'b', flag, value, ok=False))
        self.assertEqual(self.pane(b)['id'], original)
        status = json.loads(run('status', '--json'))
        def choices(rows, key):
            return {row[key]: (row['runtime'], row['model'], row['effort']) for row in rows}
        expected = {a: ('codex', 'build-v2', 'medium'), b: ('claude', 'inherit', 'low'),
                    c: ('claude', 'critic[1m]', 'inherit'), e: ('codex', 'review-v2', 'medium')}
        self.assertEqual(choices([p for p in status if p.get('worker')], 'pane'), expected)
        self.assertEqual(choices(self.plan()['workers'], 'name'), expected)
        run('stop', '--worker', b)
        run(*review, '--label', 'b', '--model', 'critic-v2')
        check_args(b, 'codex', 'critic-v2', 'medium')

    def test_selection_validation_and_versioned_isolation(self):
        for bad in (None, {'writer': {}}, {'executor': {'args': []}}, {'reviewer': {'effort': 1}},
                    {'executor': {'model': ''}}, {'reviewer': {'model': '--other'}},
                    {'orchestrator': {'effort': 'high\nother=true'}}):
            self.path.write_text(json.dumps(dict(self.cfg, defaults=bad)))
            self.assertNotEqual(self.script('workspace-plan', '--json').returncode, 0, bad)
        self.write()
        self.assertEqual(self.plan()['peers']['defaults']['executor']['model'], 'inherit')
        worker = ('--checkout', 'web', '--role', 'executor')
        r = self.script('workspace-start', 'development', '--pane', 'x-orchestrator-1', '--model', 'test')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('require a project layout', r.stderr)
        self.assertEqual(self.sessions(), [])
        r = self.script('workspace-start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        for flag, value, message in [('--runtime', 'shell', 'expected --runtime'),
                                     ('--model', 'bad value', 'expected --runtime'),
                                     ('--effort', 'high\nextra=true', 'expected --runtime'),
                                     ('--model', '--other', 'requires a value'),
                                     ('--effort', '', 'requires a value')]:
            r = self.script('workspace-start', *worker, flag, value, '--no-attach')
            self.assertNotEqual(r.returncode, 0, (flag, value))
            self.assertIn(message, r.stderr)
        self.assertEqual(self.plan()['workers'], [])
        self.assertEqual([p['name'] for p in self.panes()], ['x-orchestrator-1'])
        r = self.script('workspace-stop', 'development', '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))

        self.cfg = peers_config()
        self.write()
        self.assertNotIn('advisory', self.plan()['peers'])
        for flag, value in [('--runtime', 'claude'), ('--model', 'other'), ('--effort', 'high')]:
            r = self.script('workspace-start', *worker, '--owner', 'sample-master', flag, value)
            self.assertIn('require a project layout', r.stderr)
            self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(self.inst_bytes())
        self.assertEqual(self.sessions(), [])

    def test_conflicting_label_race(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        r = self.script('workspace-start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        start = ('workspace-start', '--checkout', 'web', '--role', 'executor', '--label', 'race')
        gate = Barrier(2)

        def launch(model):
            gate.wait(timeout=10)
            return self.script(*start, '--model', model, caller='x-orchestrator-1')

        models = ['build-a', 'build-b']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(launch, models))
        self.assertEqual(sorted(r.returncode for r in results), [0, 1], [self.out(r) for r in results])
        winner = next(i for i, r in enumerate(results) if r.returncode == 0)
        self.assertIn('already has different launch settings', results[1 - winner].stderr)
        worker, = self.plan()['workers']
        self.assertEqual(worker['model'], models[winner])
        original = self.pane(worker['name'])['id']
        r = self.script(*start, '--model', models[winner], caller='x-orchestrator-1')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.pane(worker['name'])['id'], original)

    def test_selection_record_validation(self):
        state = self.state / 'session-workspace/x/instances.json'
        state.parent.mkdir(parents=True, exist_ok=True)
        worker = dict(checkout='web', role='reviewer', label='a', owner='x-orchestrator-1', visible=False)
        def write_record(**extra):
            state.write_text(json.dumps({'workers': [dict(worker, **extra)]}))

        write_record()
        self.assertEqual(self.plan()['workers'][0]['runtime'], 'codex')
        choice = dict(runtime='claude', model='review-v1', effort='high')
        write_record(selection=dict(choice, program='other', args=['--other']))
        pane = self.plan()['sessions'][0]['panes'][-1]
        self.assertEqual(pane['runtime'], {'name': 'claude', 'program': 'claude', 'args': []})
        for key, value in [('runtime', 'shell'), ('model', '--other'), ('effort', {})]:
            write_record(selection=dict(choice, **{key: value}))
            r = self.script('workspace-plan', '--json')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('invalid worker selection', r.stderr)
        self.assertEqual(self.sessions(), [])

    def test_autonomous_lifecycle(self):
        from concurrent.futures import ThreadPoolExecutor
        # Exercise both launch adapters without ever invoking a real model.
        self.cfg['runtimes'] = {'executor': 'claude'}
        self.write()
        for provider in ('codex', 'claude'):
            stub = self.root / 'bin' / provider
            probe = ('printf "%s\\n" "${0##*/}" "$PWD" "$SESSION_WORKSPACE_CONFIG" '
                     '"$SESSION_WORKSPACE_HARNESS_MODE" "$SESSION_SCHEDULER_HOME" '
                     '"$SESSION_CHAT_TARGET_MESSAGES_DIR" "$SESSION_CONTEXT_HOME" '
                     '> "$XDG_STATE_HOME/$SESSION_WORKSPACE_PANE_NAME.probe"\n')
            stub.write_text(AGENT.replace('printf ', probe + 'printf ').replace('›', '❯' if provider == 'claude' else '›'))
            stub.chmod(0o700)
        master = 'x-orchestrator-1'
        r = self.script('workspace', 'start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNotNone(self.pane(master))
        self.assertEqual(self.tmux('display-message', '-p', '-t', self.pane(master)['id'],
                                   '#{pane_current_path}').strip(), str(self.root / 'component-b'))
        # Race two starts in the same checkout and repeat for reviewers.
        for role in ('executor', 'reviewer'):
            with ThreadPoolExecutor(max_workers=2) as pool:
                for r in pool.map(lambda _: self.worker(role=role, caller=master), range(2)):
                    self.assertEqual(r.returncode, 0, self.out(r))
                    self.assertRegex(r.stdout, 'worker: x-web-' + role + '-[a-z]{6} ')
        plan = self.plan()
        names = {w['name'] for w in plan['workers']}
        self.assertEqual(len(names), 4)
        for name in names:
            self.assertIsNotNone(self.pane(name))
            runtime = 'claude' if '-executor-' in name else 'codex'
            self.assertEqual((self.state / (name + '.probe')).read_text().splitlines(),
                             [runtime, str(self.root / 'component-a'), str(self.path), '',
                              str(self.root / '.tmp/scheduler'), str(self.root / '.tmp/messages'),
                              str(self.root / '.tmp/contexts')])
        self.assertTrue(all(p['cwd'] == str(self.root / 'component-a')
                            for p in plan['sessions'][0]['panes'] if p['name'] in names))
        status = self.script('workspace-status', '--json')
        self.assertEqual({r['pane'] for r in json.loads(status.stdout) if r.get('worker')}, names)
        name = next(n for n in names if '-executor-' in n)
        for verb in ('workspace-show', 'workspace-hide'):
            r = self.script(verb, name, caller=master)
            self.assertEqual(r.returncode, 0, self.out(r))
        self.assertNotEqual(self.script('workspace-stop', 'development', caller=master).returncode, 0)
        self.assertNotEqual(self.script('workspace-stop', '--worker', master, caller=master).returncode, 0)
        task = self.root / '.tmp/scheduler/tasks/pending.json'
        task.write_text(json.dumps({'id': 'pending', 'status': 'assigned', 'assignee': name, 'assigner': master}))
        r = self.script('workspace', 'stop', '--worker', name, caller=master)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNone(self.pane(name))
        self.assertEqual({w['name'] for w in self.plan()['workers']}, names - {name})
        self.assertIsNotNone(self.pane(master))
        self.assertTrue(task.exists())

    def test_headless_pane_fields(self):
        # A headless launcher may have no UTF-8 locale. tmux then renders
        # field separators as underscores unless the client requests UTF-8.
        e = dict(self.env, LC_ALL='C', LANG='C', LC_CTYPE='C')
        r = self.script('workspace', 'start', '--no-attach', env=e)
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(label='probe', env=e)
        self.assertEqual(r.returncode, 0, self.out(r))
        name = 'x-web-executor-probe'
        self.assertIsNotNone(self.pane(name))
        r = self.script('workspace', 'stop', '--worker', name, env=e)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNone(self.pane(name))
        self.assertIsNotNone(self.pane('x-orchestrator-1'))

    def test_distinct_projects_and_versions(self):
        r = self.script('workspace-start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(label='live')
        self.assertEqual(r.returncode, 0, self.out(r))
        state = self.state / 'session-workspace/x/instances.json'
        before = state.read_bytes()
        other = self.root / 'component-a/alternate.json'
        other.write_text(json.dumps({'project': 'x', 'repos': {'web': '.'}}))
        for path in (other, self.root / 'missing.json'):
            r = self.script('workspace', 'stop', '--worker', 'x-web-executor-live',
                            '--config', str(path), config=False, cwd=self.root)
            self.assertNotEqual(r.returncode, 0, self.out(r))
            self.assertIsNotNone(self.pane('x-web-executor-live'))
            self.assertEqual(state.read_bytes(), before)

        # A versioned peer configuration with the same ID must not clean
        # up a compact project's registry as though those records were stale.
        v6 = peers_config()
        v6['project']['id'] = 'x'
        other = self.root / 'legacy.json'
        other.write_text(json.dumps(v6))
        r = self.script('workspace', 'start', 'development', '--config', str(other), '--no-attach', config=False)
        self.assertNotEqual(r.returncode, 0, self.out(r))
        self.assertEqual(state.read_bytes(), before)

    def test_failed_stop_keeps_worker_and_reports_failure(self):
        r = self.script('workspace-start', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(label='keep')
        self.assertEqual(r.returncode, 0, self.out(r))
        name = 'x-web-executor-keep'
        # Delegate only to the pinned test wrapper. Simulate a lost kill
        # request with an otherwise responsive server.
        pinned = shutil.which('tmux', path=self.env['PATH'])
        fake = self.root / 'bin/tmux'
        fake.write_text('#!/bin/sh\nfor arg do case "$arg" in kill-pane|send-keys) exit 1;; esac; done\n'
                        'exec "' + pinned + '" "$@"\n')
        fake.chmod(0o700)
        r = self.script('workspace-stop', '--worker', name)
        self.assertNotEqual(r.returncode, 0, self.out(r))
        self.assertNotIn('[stopped]', self.out(r))
        self.assertIsNotNone(self.pane(name))
        self.assertEqual([w['name'] for w in self.plan()['workers']], [name])
        fake.unlink()
        r = self.script('workspace-stop', '--worker', name)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNone(self.pane(name))

    def test_label_reuses_owner_when_first_orchestrator_is_down(self):
        self.start_copy()
        r = self.worker(label='fixed', owner='x-orchestrator-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        before = self.snapshot()
        r = self.worker(label='new')
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('session of x-orchestrator-1', r.stderr)
        r = self.worker(label='fixed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[kept] x-development-2 / x-web-executor-fixed', r.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_explicit_label_and_cross_owner(self):
        for target in ('development', 'development-2'):
            r = self.script('workspace-start', target, '--no-attach')
            self.assertEqual(r.returncode, 0, self.out(r))
        for caller in ('x-orchestrator-2', 'x-orchestrator-1'):
            r = self.worker(label='fixed', caller=caller)
            self.assertEqual(r.returncode, 0, self.out(r))
        workers = self.plan()['workers']
        self.assertEqual([(w['name'], w['owner']) for w in workers], [('x-web-executor-fixed', 'x-orchestrator-2')])
        r = self.script('workspace-stop', '--worker', 'x-web-executor-fixed', caller='x-orchestrator-1')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.plan()['workers'], [])


class Terminal:
    """One command on a pseudo-terminal of its own, so stdout is a terminal and
    `tmux attach-session` has a client to connect."""

    def __init__(self, argv, env):
        master, slave = pty.openpty()
        self.proc = subprocess.Popen(argv, env=dict(env, TERM='xterm-256color'), stdin=slave, stdout=slave,
                                     stderr=slave, start_new_session=True)
        os.close(slave)
        self.master = master
        self.chunks = []
        self.reader = threading.Thread(target=self.drain, daemon=True)
        self.reader.start()

    def drain(self):
        try:
            while True:
                chunk = os.read(self.master, 4096)
                if not chunk:
                    return
                self.chunks.append(chunk)
        except OSError:
            pass

    def text(self):
        return b''.join(self.chunks).decode('utf-8', 'replace')

    def finish(self, timeout=60):
        code = self.proc.wait(timeout=timeout)
        self.reader.join(timeout=5)
        return code

    def close(self):
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass
            self.proc.wait(timeout=10)
        self.reader.join(timeout=5)
        try:
            os.close(self.master)
        except OSError:
            pass


class CompactNames(Base):
    """Project layouts: -1 names, automatic numbering, started_by, the upgrade
    guard and the readiness wait."""

    ONE, TWO, THREE = ('x-development-1', 'x-development-2', 'x-development-3')

    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x', 'repos': {'web': 'component-a'}}
        self.write()

    def instances_path(self):
        return self.state / 'session-workspace/x/instances.json'

    # -- helpers -------------------------------------------------------------
    def terminal(self, *args, env=None, script='workspace-start'):
        argv = ['bash', str(HERE / (script + '.sh')), *args, '--config', str(self.path)]
        term = Terminal(argv, env or self.env)
        self.addCleanup(term.close)
        return term

    def clients(self):
        rows = self.tmux('list-sessions', '-F', '#{session_attached} #{session_name}', check=False).splitlines()
        return {name: int(count) for count, name in (row.split(' ', 1) for row in rows)}

    def wait_clients(self, expected, *terms):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.clients() == expected:
                return
            time.sleep(0.1)
        self.fail('clients %r, expected %r\n%s' % (self.clients(), expected, '\n'.join(t.text() for t in terms)))

    def no_attach(self, *args, **kw):
        r = self.script('workspace-start', *args, '--no-attach', **kw)
        self.assertEqual(r.returncode, 0, self.out(r))
        return r

    def names(self):
        return sorted(p['name'] for p in self.panes())

    def copies(self):
        return {s['instance']['index']: s['instance'].get('started_by')
                for s in self.plan()['sessions'] if s.get('instance', {}).get('index', 1) > 1}

    def write_instances(self, orchestrators=(), workers=()):
        self.instances_path().parent.mkdir(parents=True, exist_ok=True)
        self.instances_path().write_text(json.dumps(
            {'version': 1, 'orchestrators': list(orchestrators), 'workers': list(workers)}))

    def inside_tmux(self):
        """The environment of a command typed in a pane. The attach is a dry
        run: there is no client of this process to switch."""
        return dict(self.env, TMUX='%s,1,0' % self.sandbox.socket, SESSION_WORKSPACE_ATTACH_DRY_RUN='1')

    def opened(self, env):
        """The session an interactive `start development` chose."""
        term = self.terminal('development', env=env)
        self.assertEqual(term.finish(), 0, term.text())
        match = re.search(r'would (?:attach|switch the current client) to "([^"]+)"', term.text())
        self.assertIsNotNone(match, term.text())
        return match.group(1)

    def dry_run(self):
        return dict(self.env, SESSION_WORKSPACE_ATTACH_DRY_RUN='1')

    def gated_tmux(self):
        """Put a tmux first on PATH that lets no client attach until the returned
        file exists, and that fails the calls chosen with break_tmux."""
        self.gate, self.broken = self.root / 'attach-gate', self.root / 'broken'
        pinned = shutil.which('tmux', path=self.env['PATH'])
        fake = self.root / 'bin/tmux'
        fake.write_text("""#!/bin/sh
verb=
for arg do
  case "$arg" in attach-session|new-session|set-option|show-options|list-sessions) verb=${verb:-$arg} ;; esac
done
if [ "$verb" = new-session ] && [ -e "%(broken)s.later" ]; then
  "%(pinned)s" "$@" && mv "%(broken)s.later" "%(broken)s"
  exit
fi
if [ -e "%(broken)s" ] && [ "$verb" = "$(sed -n 1p "%(broken)s")" ]; then
  case "$*" in *"$(sed -n 2p "%(broken)s")"*) echo 'lost server' >&2; exit 1 ;; esac
fi
if [ "$verb" = attach-session ]; then
  : > "%(gate)s.$PPID"
  while [ ! -e "%(gate)s" ]; do sleep 0.1; done
fi
exec "%(pinned)s" "$@"
""" % dict(gate=self.gate, broken=self.broken, pinned=pinned))
        fake.chmod(0o700)
        return self.gate

    def break_tmux(self, verb=None, part='', later=False):
        """Fail every VERB call whose arguments contain PART, or only those after
        the next new-session; no VERB repairs it."""
        if verb is None:
            self.broken.unlink()
        else:
            Path('%s%s' % (self.broken, '.later' if later else '')).write_text('%s\n%s\n' % (verb, part))

    def waiting(self, term):
        deadline = time.monotonic() + 120
        while not Path('%s.%d' % (self.gate, term.proc.pid)).exists():
            self.assertLess(time.monotonic(), deadline, term.text())
            time.sleep(0.05)

    def held(self, name):
        return self.tmux('show-options', '-t', '=%s:' % name, '-qv', '@session_workspace_attaching').strip()

    def test_a_claimed_copy_keeps_its_record(self):
        # The record as 0.31.0 writes it. Only a lead block counts launches.
        self.no_attach('development-2', '--no-agents')
        record = self.inst_bytes()
        self.assertEqual(json.loads(record), {'version': 1, 'orchestrators': [{'index': 2, 'started_by': 'user'}], 'workers': []})
        self.assertIn('[started]', self.no_attach('development-2', caller='x-orchestrator-1').stdout)
        self.assertEqual(self.inst_bytes(), record)

    # -- names ---------------------------------------------------------------
    def test_initial_window_uses_configured_index(self):
        self.tmux('new-session', '-d', '-s', 'other', 'sleep 600')
        self.tmux('set-option', '-g', 'base-index', '1')
        self.no_attach('development')
        target = '=' + self.ONE
        windows = ('list-windows', '-t', target, '-F', '#{window_index} #{@session_workspace_pane}')
        self.assertEqual(self.tmux(*windows).splitlines(), ['0 x-orchestrator-1'])
        self.tmux('move-window', '-s', target + ':0', '-t', target + ':5')
        self.no_attach('development')
        self.assertEqual(self.tmux(*windows).splitlines(), ['5 x-orchestrator-1'])

    def test_names_and_alias(self):
        self.no_attach('development')
        self.assertEqual((self.sessions(), self.names()), ([self.ONE], ['x-orchestrator-1']))
        pane = self.pane('x-orchestrator-1')['id']
        self.no_attach('development-1')
        self.assertEqual(self.pane('x-orchestrator-1')['id'], pane)
        self.start_copy()
        self.start_copy(3)
        self.assertEqual(self.sessions(), [self.ONE, self.TWO, self.THREE])
        self.assertEqual(self.names(), ['x-orchestrator-1', 'x-orchestrator-2', 'x-orchestrator-3'])
        self.assertEqual([s['id'] for s in self.plan('development-1')['sessions']], ['development'])
        r = self.script('workspace-reconcile', 'development-1')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[would-keep] x-development-1 / x-orchestrator-1', r.stdout)
        r = self.script('workspace-restart', 'development-1', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertNotEqual(self.pane('x-orchestrator-1')['id'], pane)
        self.assertEqual(self.sessions(), [self.ONE, self.TWO, self.THREE])
        r = self.script('workspace-status', 'development-1', '--json')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual([row['pane'] for row in json.loads(r.stdout)], ['x-orchestrator-1'])
        r = self.script('workspace-stop', 'development-1', '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), [self.TWO, self.THREE])

    def test_versioned_names_unchanged(self):
        self.cfg = peers_config()
        self.write()
        self.no_attach('development')
        self.start_copy()
        self.assertEqual(self.sessions(), ['sample-development', 'sample-development-2'])
        self.assertEqual(self.names(), ['sample-master', 'sample-master-2'])
        for script in ('workspace-start', 'workspace-plan'):
            r = self.script(script, 'development-1')
            self.assertEqual(r.returncode, 1, self.out(r))
            self.assertIn('unknown session target "development-1"', r.stderr)

    # -- automatic numbering -------------------------------------------------
    def test_each_terminal_gets_an_orchestrator(self):
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1}, one)
        two = self.terminal()  # a bare start is `start development`
        self.wait_clients({self.ONE: 1, self.TWO: 1}, one, two)
        three = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 1}, three)
        self.assertEqual(self.copies(), {2: 'user', 3: 'user'})
        # A detached orchestrator is opened again, with its pane.
        pane = self.pane('x-orchestrator-2')['id']
        self.tmux('detach-client', '-s', '=' + self.TWO)
        self.assertEqual(two.finish(), 0, two.text())
        four = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 1}, four)
        self.assertEqual(self.pane('x-orchestrator-2')['id'], pane)
        # A closed number is used again.
        self.tmux('kill-session', '-t', '=' + self.TWO)
        five = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 1}, five)
        self.assertNotEqual(self.pane('x-orchestrator-2')['id'], pane)
        # The first number too.
        self.tmux('kill-session', '-t', '=' + self.ONE)
        six = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 1}, six)

    def test_three_starts_at_once(self):
        terms = [self.terminal('development') for _ in range(3)]
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 1}, *terms)
        self.assertEqual(self.names(), ['x-orchestrator-1', 'x-orchestrator-2', 'x-orchestrator-3'])

    def test_a_start_that_is_still_attaching_holds_its_session(self):
        # Every later start sees sessions without a client.
        gate, waiting, held = self.gated_tmux(), self.waiting, self.held
        one = self.terminal('development')
        waiting(one)
        two = self.terminal('development')
        waiting(two)
        self.assertEqual(self.clients(), {self.ONE: 0, self.TWO: 0})
        self.assertEqual((held(self.ONE), held(self.TWO)), (str(one.proc.pid), str(two.proc.pid)))
        # A start that ends before it attached holds nothing.
        one.close()
        three = self.terminal('development')
        waiting(three)
        self.assertEqual(self.clients(), {self.ONE: 0, self.TWO: 0})
        self.assertEqual(held(self.ONE), str(three.proc.pid))
        gate.touch()
        self.wait_clients({self.ONE: 1, self.TWO: 1}, two, three)
        # The mark goes when the client is connected.
        self.assertEqual((held(self.TWO), held(self.ONE)), ('', ''))

    def test_a_start_leaves_the_mark_of_another_start(self):
        gate = self.gated_tmux()
        one = self.terminal('development')
        self.waiting(one)
        self.tmux('set-option', '-t', '=%s:' % self.ONE, '@session_workspace_attaching', '999999')
        gate.touch()
        self.wait_clients({self.ONE: 1}, one)
        self.assertEqual(self.held(self.ONE), '999999')
        self.tmux('detach-client', '-s', '=' + self.ONE)
        self.assertEqual(one.finish(), 0, one.text())
        self.assertEqual(self.held(self.ONE), '999999')

    def test_no_automatic_attach_without_a_reservation(self):
        self.gated_tmux().touch()
        self.break_tmux('set-option', '@session_workspace_attaching')
        terms = [self.terminal('development') for _ in range(2)]
        for term in terms:
            self.assertEqual(term.finish(), 1, term.text())
            self.assertIn('Did not attach. The session is left running.', term.text())
            self.assertIn('workspace start development-1 --config %s' % self.path, term.text())
        self.assertEqual((self.clients(), self.names()), ({self.ONE: 0}, ['x-orchestrator-1']))
        # By name it attaches, with a warning.
        named = self.terminal('development-1')
        self.wait_clients({self.ONE: 1}, named)
        self.assertIn('WARNING: could not reserve ' + self.ONE, named.text())
        # Control: with a reservation the second terminal gets its own session.
        self.break_tmux()
        two = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1}, two)
        self.assertNotIn('could not reserve', two.text())
        # An attach that fails leaves no mark.
        self.break_tmux('attach-session', '')
        three = self.terminal('development')
        self.assertEqual(three.finish(), 0, three.text())
        self.assertIn('attach-session failed', three.text())
        self.assertEqual(self.held(self.THREE), '')

    def test_an_unreadable_reservation_counts_as_held(self):
        gate = self.gated_tmux()
        one = self.terminal('development')
        self.waiting(one)
        self.break_tmux('show-options', '@session_workspace_attaching')
        two = self.terminal('development')
        self.waiting(two)
        self.assertEqual(self.clients(), {self.ONE: 0, self.TWO: 0})
        # A start by name leaves a mark that it cannot read.
        named = self.terminal('development-1')
        self.waiting(named)
        self.break_tmux()
        self.assertEqual(self.held(self.ONE), str(one.proc.pid))
        # Without the listing nothing is picked.
        self.break_tmux('list-sessions', '#{session_id}')
        lost = self.terminal('development')
        self.assertEqual(lost.finish(), 1, lost.text())
        self.assertIn('tmux did not answer, so it is unknown wh', lost.text())
        self.assertEqual(self.sessions(), [self.ONE, self.TWO])
        # Control: a readable option that is not set is free.
        self.break_tmux()
        for term in (one, two, named):
            term.close()
        for name in (self.ONE, self.TWO):
            self.tmux('set-option', '-u', '-t', '=%s:' % name, '@session_workspace_attaching')
        gate.touch()
        three = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 0}, three)

    def test_a_live_holder_that_ps_cannot_name_counts_as_held(self):
        gate, ps = self.gated_tmux(), self.root / 'bin/ps'
        one = self.terminal('development')
        self.waiting(one)
        later = []
        for status in (1, 0):  # ps fails, ps says nothing
            ps.write_text('#!/bin/sh\nexit %d\n' % status)
            ps.chmod(0o700)
            later.append(self.terminal('development'))
            self.waiting(later[-1])
        self.assertEqual(self.held(self.ONE), str(one.proc.pid))
        self.assertEqual(self.sessions(), [self.ONE, self.TWO, self.THREE])
        # Control: a holder that has ended is free, also without ps.
        one.close()
        again = self.terminal('development')
        self.waiting(again)
        self.assertEqual(self.held(self.ONE), str(again.proc.pid))
        gate.touch()
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 1}, again, *later)

    def test_markers_of_a_pane_do_not_free_a_session(self):
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1}, one)
        self.tmux('set-option', '-p', '-t', '=%s:' % self.ONE, '@session_workspace_layout', '/other/workspace.json')
        two = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1}, two)
        # Control: a session that is another config's is not taken over.
        self.tmux('kill-session', '-t', '=' + self.ONE)
        self.tmux('new-session', '-d', '-s', self.ONE, 'sleep 600')
        three = self.terminal('development')
        self.assertEqual(three.finish(), 1, three.text())
        self.assertIn('not managed by session-workspace', three.text())

    def test_switching_away_frees_the_session(self):
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1}, one)
        self.no_attach('development-2')
        client = self.tmux('list-clients', '-F', '#{client_name}').strip()
        self.tmux('switch-client', '-c', client, '-t', '=' + self.TWO)
        self.wait_clients({self.ONE: 0, self.TWO: 1}, one)
        self.assertIsNone(one.proc.poll())  # the start that attached still runs
        self.assertEqual(self.held(self.ONE), '')
        self.assertEqual(self.opened(self.dry_run()), self.ONE)
        self.assertEqual(self.sessions(), [self.ONE, self.TWO])

    def test_a_switch_inside_tmux_leaves_no_mark(self):
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1}, one)
        inside = dict(self.env, TMUX='%s,1,0' % self.sandbox.socket, TMUX_PANE=self.pane('x-orchestrator-1')['id'])
        two = self.terminal('development', env=inside)
        self.assertEqual(two.finish(), 0, two.text())
        self.assertIn('switched the current client to "%s"' % self.TWO, two.text())
        self.assertEqual(self.clients(), {self.ONE: 0, self.TWO: 1})
        self.assertEqual((self.held(self.ONE), self.held(self.TWO)), ('', ''))

    def test_inside_tmux(self):
        inside = self.inside_tmux()
        self.assertEqual(self.opened(inside), self.ONE)
        # A detached session is not picked from inside tmux ...
        self.assertEqual(self.opened(inside), self.TWO)
        self.assertEqual(self.opened(inside), self.THREE)
        # ... and is from outside.
        self.assertEqual(self.opened(self.dry_run()), self.ONE)
        self.tmux('kill-session', '-t', '=' + self.TWO)
        self.assertEqual(self.opened(inside), self.TWO)
        self.tmux('kill-session', '-t', '=' + self.ONE)
        self.assertEqual(self.opened(inside), self.ONE)

    def test_lead_copy_is_skipped(self):
        outside = self.dry_run()
        self.no_attach('development')
        self.no_attach('development-2', caller='x-lead')
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 0}, one)
        self.assertEqual(self.opened(outside), self.THREE)
        self.assertEqual(self.copies(), {2: 'x-lead', 3: 'user'})
        # By name it starts like any copy.
        two = self.terminal('development-2')
        self.wait_clients({self.ONE: 1, self.TWO: 1, self.THREE: 0}, two)
        # Control: a copy that anyone else started is opened.
        self.tmux('kill-session', '-t', '=' + self.TWO)
        self.tmux('kill-session', '-t', '=' + self.THREE)
        self.no_attach('development-2', caller='x-other')
        self.assertEqual(self.opened(outside), self.TWO)

    def test_no_numbering_without_a_terminal_or_an_attach(self):
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1}, one)
        r = self.script('workspace-start', 'development')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-start', 'development', env=self.dry_run())
        self.assertIn('would attach to "x-development-1"', r.stdout, self.out(r))
        for args in (('development', '--no-attach'), ('development', '--no-agents', '--no-attach'),
                     ('development', '--adopt', '--confirmed', '--no-attach')):
            term = self.terminal(*args)
            self.assertEqual(term.finish(), 0, term.text())
            self.assertEqual(self.sessions(), [self.ONE], (args, term.text()))
        # --no-agents alone still attaches, and a typed -1 names one session.
        extra = [self.terminal('development', '--no-agents'), self.terminal('development-1')]
        self.wait_clients({self.ONE: 3}, *extra)
        # Control: the plain word in a terminal does number.
        two = self.terminal('development')
        self.wait_clients({self.ONE: 3, self.TWO: 1}, two)

    def test_restart_keeps_the_session(self):
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1}, one)
        two = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 1}, two)
        pane = self.pane('x-orchestrator-1')['id']
        again = self.terminal('development', script='workspace-restart')
        # The restart ends the session the first terminal was attached to.
        self.assertEqual(one.finish(), 0, one.text())
        self.wait_clients({self.ONE: 1, self.TWO: 1}, again)
        self.assertNotEqual(self.pane('x-orchestrator-1')['id'], pane)
        self.assertEqual(self.sessions(), [self.ONE, self.TWO])

    def hold(self, script):
        """Calls of this engine script that have HOLD in the environment wait for the gate."""
        gate = self.root / 'start-gate'
        shell = self.root / 'bin/bash'
        shell.write_text('#!/bin/sh\ncase "$1" in *' + script + '.sh)\n  if [ -n "$HOLD" ]; then\n'
                         '    : > "%s.waiting"\n    while [ ! -e "%s" ]; do sleep 0.1; done\n  fi ;;\nesac\n'
                         'exec "%s" "$@"\n' % (gate, gate, shutil.which('bash', path=BASE_ENV['PATH'])))
        shell.chmod(0o700)
        return gate

    def wait_held(self, gate, process=None):
        deadline = time.monotonic() + 60
        while not Path('%s.waiting' % gate).exists():
            if process and process.poll() is not None:
                self.fail(process.communicate()[0])
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)

    def test_restart_keeps_its_target_when_another_terminal_starts(self):
        # Hold the restart between its stop and its start. The other terminal waits
        # for the lock, and then the restarted session is in use.
        gate = self.hold('workspace-start')
        self.no_attach('development')
        restart = self.terminal('development', script='workspace-restart', env=dict(self.env, HOLD='1'))
        self.wait_held(gate)
        self.assertEqual(self.sessions(), [])
        other = self.terminal('development')
        time.sleep(1)
        self.assertEqual(self.sessions(), [])
        gate.touch()
        self.wait_clients({self.ONE: 1, self.TWO: 1}, restart, other)

    # -- started_by ------------------------------------------------------------
    def test_started_by(self):
        self.no_attach('development')
        self.no_attach('development-2')
        self.no_attach('development-3', caller='x-orchestrator-2')
        # A harness pane without the variable is known by its marker.
        self.no_attach('development-4', tmux_pane=self.pane('x-orchestrator-3')['id'])
        self.no_attach('development-5', caller='not a name')
        expected = {2: 'user', 3: 'x-orchestrator-2', 4: 'x-orchestrator-3', 5: 'user'}
        self.assertEqual({r['index']: r['started_by'] for r in self.inst()['orchestrators']}, expected)
        self.assertEqual(self.copies(), expected)
        # A rewrite of the file keeps the field.
        self.tmux('kill-session', '-t', '=x-development-5')
        self.no_attach('development')
        del expected[5]
        self.assertEqual({r['index']: r['started_by'] for r in self.inst()['orchestrators']}, expected)

    def test_started_by_of_a_copy_that_is_created_again(self):
        self.gated_tmux().touch()
        self.no_attach('development-2', caller='x-lead')
        # Control: a start that keeps the session keeps the starter.
        self.no_attach('development-2')
        self.assertEqual(self.copies(), {2: 'x-lead'})
        # The last session ends the server, so the record stays.
        self.tmux('kill-session', '-t', '=' + self.TWO)
        self.no_attach('development-2')
        self.assertEqual(self.copies(), {2: 'user'})
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 0}, one)
        # Without a listing it is unknown who runs what: nothing changes.
        self.break_tmux('list-sessions', '-F')
        r = self.script('workspace-start', 'development-2', '--no-attach', caller='x-lead')
        self.break_tmux()
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('Nothing was changed.', r.stderr)
        self.assertEqual(self.copies(), {2: 'user'})

    def test_started_by_reading(self):
        for value, read in (('x-lead', 'x-lead'), ('a.b_c-9', 'a.b_c-9'), ('x' * 128, 'x' * 128),
                            ('x' * 129, 'user'), ('', 'user'), ('a b', 'user'), ('lead\n', 'user'),
                            (7, 'user'), (None, 'user'), ({'name': 'x'}, 'user')):
            self.write_instances([{'index': 2, 'started_by': value}])
            self.assertEqual(self.copies(), {2: read}, value)
        # A record from an older engine has no field.
        self.write_instances([{'index': 2}])
        self.assertEqual(self.copies(), {2: 'user'})
        self.assertNotIn('started_by', self.plan()['sessions'][0]['instance'])
        # Versioned peers keep their plan shape.
        self.cfg = peers_config()
        self.write()
        sample = self.state / 'session-workspace/sample/instances.json'
        sample.parent.mkdir(parents=True)
        sample.write_text(json.dumps({'orchestrators': [{'index': 2, 'started_by': 'x-lead'}]}))
        self.assertEqual([s['instance'] for s in self.plan()['sessions'] if 'instance' in s],
                         [{'of': 'development', 'index': 1}, {'of': 'development', 'index': 2}])

    def test_a_creation_replaces_a_stale_starter(self):
        # The session is gone but its record is not: the server ended with it.
        self.gated_tmux().touch()
        self.no_attach('development-2')
        self.tmux('kill-session', '-t', '=' + self.TWO)
        self.break_tmux('list-sessions', '-F', later=True)
        self.no_attach('development-2', caller='x-lead')
        self.break_tmux()
        self.assertEqual(self.copies(), {2: 'x-lead'})
        one = self.terminal('development')
        self.wait_clients({self.ONE: 1, self.TWO: 0}, one)
        self.assertEqual(self.opened(self.dry_run()), self.THREE)
        # Control: a copy that the user created is opened.
        self.tmux('kill-session', '-t', '=' + self.TWO)
        self.no_attach('development-2')
        self.assertEqual(self.opened(self.dry_run()), self.TWO)

    # -- whose session is it -----------------------------------------------------
    def option(self, name, value, pane=False):
        self.tmux('set-option', *(['-p'] if pane else []), '-t', '=%s:' % self.TWO, '@session_workspace_' + name, value)

    def test_records_of_a_copy_whose_active_pane_is_foreign(self):
        self.no_attach('development-2', caller='x-lead')
        self.no_attach('--checkout', 'web', '--role', 'executor', '--label', 'w', '--owner', 'x-orchestrator-2')
        records = self.inst()
        self.assertEqual((len(records['orchestrators']), len(records['workers'])), (1, 1))
        self.tmux('new-window', '-t', '=%s:' % self.TWO, 'sleep 600')
        self.option('project', 'other', pane=True)
        self.no_attach('development')
        self.assertEqual(self.inst(), records)
        # Markers that contradict each other keep the records too.
        self.option('project', 'other')
        self.no_attach('development')
        self.assertEqual(self.inst(), records)
        # Control: another project's session does not keep the record.
        self.option('layout', '/other/workspace.json')
        self.no_attach('development')
        self.assertEqual(self.inst(), {'version': 1, 'orchestrators': [], 'workers': []})

    def test_stop_all_finds_a_session_whose_active_pane_is_foreign(self):
        self.no_attach('development-2')
        self.instances_path().unlink()
        self.option('project', 'other', pane=True)
        # Control: another project's session stays, whatever its active pane says.
        self.tmux('new-session', '-d', '-s', 'elsewhere', 'sleep 600')
        self.tmux('set-option', '-p', '-t', '=elsewhere:', '@session_workspace_project', 'x')
        r = self.script('workspace-stop', '--all', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, ['elsewhere']), self.out(r))
        self.assertIn('[killed] ' + self.TWO, r.stdout)

    def test_another_configuration_is_found_by_the_session(self):
        self.tmux('new-session', '-d', '-s', 'elsewhere', 'sleep 600')
        def mark(project, pane):
            for flags, value in (((), project), (('-p',), pane)):
                self.tmux('set-option', *flags, '-t', '=elsewhere:', '@session_workspace_project', value)
        self.tmux('set-option', '-t', '=elsewhere:', '@session_workspace_layout', '/other/workspace.json')
        mark('x', 'other')
        r = self.script('workspace-start', 'development', '--no-attach')
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('live under another workspace configuration', r.stderr)
        self.assertEqual(self.sessions(), ['elsewhere'])
        # Control: a pane of ours in another project's session is no conflict.
        mark('other', 'x')
        self.no_attach('development')

    # -- upgrade guard ---------------------------------------------------------
    def legacy_session(self, marked=True):
        """A session as 0.29 left it: x-development with pane x-orchestrator and
        one worker."""
        self.tmux('new-session', '-d', '-s', 'x-development', '-x', '160', '-y', '48', 'sleep 600')
        self.tmux('split-window', '-d', '-t', '=x-development:', 'sleep 600')
        if not marked:
            return
        for option, value in (('project', 'x'), ('session', 'development'), ('layout', str(self.path))):
            self.tmux('set-option', '-t', '=x-development:', '@session_workspace_' + option, value)
        ids = self.tmux('list-panes', '-t', '=x-development:', '-F', '#{pane_id}').split()
        for pane, name in zip(ids, ('x-orchestrator', 'x-web-executor-old')):
            self.tmux('set-option', '-p', '-t', pane, '@session_workspace_project', 'x')
            self.tmux('set-option', '-p', '-t', pane, '@session_workspace_pane', name)

    OLD_WORKER = {'checkout': 'web', 'role': 'executor', 'label': 'old', 'owner': 'x-orchestrator', 'visible': True}

    def everything(self):
        return (self.snapshot(), self.sessions())

    def test_upgrade_guard(self):
        self.legacy_session()
        # Record 3 is stale: the cleanup of an allowed start would rewrite the file.
        self.write_instances([{'index': 3}], [self.OLD_WORKER])
        before = self.everything()
        worker = ('--checkout', 'web', '--role', 'executor', '--no-attach')
        refused = [('workspace-start', ['development', '--no-attach']),
                   ('workspace-start', ['development-1', '--no-attach']),
                   ('workspace-start', ['all', '--no-attach']),
                   ('workspace-start', ['--no-attach']),
                   ('workspace-start', ['development', '--pane', 'x-orchestrator-1']),
                   ('workspace-start', [*worker]),
                   ('workspace-start', [*worker, '--owner', 'x-orchestrator-1']),
                   ('workspace-start', [*worker, '--owner', 'x-orchestrator']),
                   ('workspace-start', [*worker, '--label', 'old', '--owner', 'x-orchestrator-2']),
                   ('workspace-restart', ['development', '--no-attach']),
                   ('workspace-restart', ['development-1', '--no-attach']),
                   ('workspace-restart', ['all', '--no-attach']),
                   ('workspace-reconcile', ['--apply']),
                   ('workspace-reconcile', ['development', '--apply'])]
        for script, args in refused:
            r = self.script(script, *args)
            self.assertEqual(r.returncode, 1, (script, args, self.out(r)))
            self.assertIn('session x-development from before 0.30.0 is still running', r.stderr, (script, args))
            for step in ('Finish or hand off', 'workspace stop development --confirmed',
                         '3. workspace start development\n', 'queued for x-orchestrator stay under that name'):
                self.assertIn(step, r.stderr)
            self.assertEqual(self.everything(), before, (script, args))
        term = self.terminal('development')  # automatic numbering
        self.assertEqual(term.finish(), 1, term.text())
        self.assertIn('from before 0.30.0', term.text())
        self.assertEqual(self.everything(), before)
        # Control: copies and their workers keep working.
        self.no_attach('development-2')
        r = self.script('workspace-start', *worker, '--label', 'new', '--owner', 'x-orchestrator-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-start', *worker, '--label', 'own', caller='x-orchestrator-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        # The old worker's record is kept, under its old owner.
        self.assertEqual({w['label']: w['owner'] for w in self.inst()['workers']},
                         {'old': 'x-orchestrator', 'new': 'x-orchestrator-2', 'own': 'x-orchestrator-2'})
        self.assertEqual([r['index'] for r in self.inst()['orchestrators']], [2])
        # Once the old session has ended, its record is stale like any other.
        self.tmux('kill-session', '-t', '=x-development')
        self.no_attach('development')
        self.assertEqual({w['label'] for w in self.inst()['workers']}, {'new', 'own'})
        self.assertEqual(self.sessions(), [self.ONE, self.TWO])

    def test_guard_ignores_another_session_of_that_name(self):
        self.legacy_session(marked=False)
        self.no_attach('development')
        self.assertEqual(self.sessions(), ['x-development', self.ONE])

    def test_doctor_warns_about_the_old_session(self):
        notice = 'Session x-development from before 0.30.0 is still running'
        # A session of that name that is not ours is no old session.
        self.legacy_session(marked=False)
        text, report = self.script('workspace-doctor'), self.script('workspace-doctor', '--json')
        self.assertNotIn('before 0.30.0', self.out(text) + self.out(report))
        self.tmux('kill-session', '-t', '=x-development')
        self.legacy_session()
        warned, warned_report = self.script('workspace-doctor'), self.script('workspace-doctor', '--json')
        line, = [l for l in warned.stdout.splitlines() if notice in l]
        self.assertRegex(line, r'^\[WARN \] peers\.old_session ')
        self.assertIn('plan and status do not list its workers', line)
        self.assertIn('workspace stop development --confirmed', line)
        self.assertEqual(warned.returncode, text.returncode)
        self.assertEqual(warned_report.returncode, report.returncode)
        self.assertEqual(json.loads(warned_report.stdout), json.loads(report.stdout))
        self.assertIn('WARNING: ' + notice, warned_report.stderr)

    def test_status_warns_about_the_old_session(self):
        notice = 'WARNING: Session x-development from before 0.30.0 is still running'
        self.legacy_session(marked=False)
        text, report = self.script('workspace-status'), self.script('workspace-status', '--json')
        self.assertNotIn('before 0.30.0', self.out(text) + self.out(report))
        self.tmux('kill-session', '-t', '=x-development')
        self.legacy_session()
        for args, before in (((), text), (('--json',), report)):
            r = self.script('workspace-status', *args)
            self.assertEqual((r.returncode, r.stdout), (0, before.stdout), args)
            self.assertIn(notice, r.stderr)

    def test_a_reused_pid_holds_nothing(self):
        # A closed terminal leaves its mark, and the PID may name another process.
        self.no_attach('development')
        other = subprocess.Popen(['sleep', '600'])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.tmux('set-option', '-t', '=x-development-1:', '@session_workspace_attaching', str(other.pid))
        self.assertEqual(self.opened(self.dry_run()), self.ONE)
        self.assertEqual(self.sessions(), [self.ONE])

    # -- readiness -------------------------------------------------------------
    def silent_agent(self):
        agent = self.root / 'bin/codex'
        agent.write_text('#!/bin/sh\nexec sleep 600\n')
        agent.chmod(0o700)

    def test_start_waits_for_the_agent(self):
        r = self.no_attach('development')
        self.assertIn('  [ready] x-development-1 / x-orchestrator-1 — agent input line on screen', r.stdout)
        r = self.start_copy()
        self.assertIn('  [ready] x-development-2 / x-orchestrator-2 — agent input line on screen', r.stdout)
        # Without a terminal there is no attach, with or without the flag.
        r = self.script('workspace-start', 'development-3')
        self.assertIn('  [ready] x-development-3 / x-orchestrator-3 ', r.stdout)
        # A pane that was already running is not waited for.
        self.silent_agent()
        r = self.no_attach('development')
        self.assertNotIn('ready]', self.out(r))
        self.assertIn('[kept] x-development-1 / x-orchestrator-1', r.stdout)

    def test_start_reports_an_agent_that_is_not_ready(self):
        self.silent_agent()
        env = dict(self.env, SESSION_WORKSPACE_AGENT_READY_TIMEOUT='2')
        for target, number in (('development', '1'), ('development-2', '2')):
            r = self.script('workspace-start', target, '--no-attach', env=env)
            self.assertEqual(r.returncode, 1, self.out(r))
            self.assertIn('  [not ready] x-development-%s / x-orchestrator-%s — ' % (number, number), r.stderr)
            self.assertIn('the pane is left running', r.stderr)
            pane = self.pane('x-orchestrator-' + number)
            self.assertFalse(pane['dead'])
        self.assertEqual([r['index'] for r in self.inst()['orchestrators']], [2])

    def test_attached_start_does_not_wait(self):
        self.silent_agent()
        env = dict(self.env, SESSION_WORKSPACE_AGENT_READY_TIMEOUT='300')
        term = self.terminal('development', env=env)
        self.wait_clients({self.ONE: 1}, term)
        self.assertNotIn('ready]', term.text())
        self.tmux('detach-client', '-s', '=' + self.ONE)
        self.assertEqual(term.finish(), 0, term.text())
        self.assertNotIn('ready]', term.text())


class Lists(Base):
    """models, efforts, workers and lead of a project layout, with real panes. The
    checks and defaults themselves are in test-peers.py."""

    terminal, opened = CompactNames.terminal, CompactNames.opened
    no_attach, instances_path = CompactNames.no_attach, CompactNames.instances_path
    hold, wait_held = CompactNames.hold, CompactNames.wait_held

    def setUp(self):
        super().setUp()
        stub = self.root / 'bin/claude'
        stub.write_text(AGENT.replace('›', '❯'))
        stub.chmod(0o700)
        self.cfg = {'project': 'x', 'repos': {'web': 'component-a'},
                    'models': {'claude': ['opus', 'fable'], 'codex': ['gpt-6.3-astra']},
                    'efforts': {'orchestrator': ['xhigh', 'medium']}}
        self.write()

    def refused(self, text, *args, script='workspace-start', **kw):
        """A refusal changes no record, session or pane."""
        before = self.snapshot()
        r = self.script(script, *args, **kw)
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn(text, r.stderr)
        self.assertEqual(self.snapshot(), before)

    def restart(self, target, **kw):
        r = self.script('workspace-restart', target, '--no-attach', '--no-save', **kw)
        self.assertEqual(r.returncode, 0, self.out(r))
        return r

    def choice(self, n):
        """The plan and the record of orchestrator N, which must agree."""
        session = next(s for s in self.plan()['sessions'] if s.get('instance', {}).get('index') == n)
        pane = session['panes'][0]
        # The plan shows null where the record has the word inherit.
        planned = (pane['runtime']['name'], pane['agent']['model'] or 'inherit', pane['agent']['effort'] or 'inherit')
        stored = [tuple(r['selection'].values()) for r in self.inst()['orchestrators'] if r['index'] == n and 'selection' in r]
        self.assertEqual(stored, [planned] if 'selection' in session['instance'] else [])
        return planned, bool(stored)

    def test_an_orchestrator_keeps_its_choice(self):
        default, fable = ('claude', 'opus', 'xhigh'), ('claude', 'fable', 'xhigh')
        for flags, text in ((('--model', 'other'), 'Allowed: claude: opus, fable; codex: gpt-6.3-astra'),
                            (('--effort', 'high'), 'not in efforts.orchestrator. Allowed: xhigh, medium')):
            self.refused(text, 'development-2' if '--effort' in flags else 'development', *flags, '--no-attach')
        self.no_attach('development', '--model', 'fable')
        self.assertEqual(self.choice(1), (fable, True))
        self.assertEqual([sorted(r) for r in self.inst()['orchestrators']], [['index', 'selection']])
        self.refused('already has different launch settings', 'development', '--model', 'opus', '--no-attach')
        # A terminal opens a free orchestrator only when it has these settings.
        dry = dict(self.env, SESSION_WORKSPACE_ATTACH_DRY_RUN='1')
        for flags, session in ((('--model', 'fable'), 'x-development-1'), (('--runtime', 'codex'), 'x-development-2')):
            term = self.terminal('development', *flags, env=dry)
            self.assertEqual(term.finish(), 0, term.text())
            self.assertIn('would attach to "%s"' % session, term.text())
        self.assertEqual(self.choice(2), (('codex', 'gpt-6.3-astra', 'xhigh'), True))
        # A reviewer avoids the provider that its own orchestrator really uses.
        self.assertEqual(self.worker(role='reviewer', label='a', caller='x-orchestrator-2').returncode, 0)
        self.assertEqual([(w['runtime'], w['model']) for w in self.plan()['workers']], [('claude', 'opus')])
        self.restart('development-2')
        self.assertEqual(self.choice(2), (('codex', 'gpt-6.3-astra', 'xhigh'), True))
        # A choice that left the lists is refused before the stop.
        self.cfg['models']['claude'] = ['opus']
        self.write()
        self.refused('Allowed: claude: opus', 'development', '--no-attach', script='workspace-restart')
        self.cfg['models']['claude'] = ['opus', 'fable']
        self.write()
        self.restart('all')
        self.assertEqual(self.sessions(), ['x-development-1'])
        self.assertEqual(self.choice(1), (fable, True))
        # A plain start after a stop, or after the server ended, uses the defaults.
        self.assertEqual(self.script('workspace-stop', 'development', '--confirmed').returncode, 0)
        self.assertEqual(self.inst()['orchestrators'], [])
        CompactNames.write_instances(self, [{'index': 1, 'selection': dict(runtime='claude', model='fable', effort='xhigh')}])
        self.sandbox.kill_server()
        self.no_attach('development')
        self.assertEqual(self.choice(1), (default, False))

    def test_worker_visibility(self):
        def worker(label, *flags):
            r = self.script('workspace-start', '--checkout', 'web', '--role', 'executor', '--label', label, *flags)
            self.assertEqual(r.returncode, 0, self.out(r))
            return self.pane('x-web-executor-' + label)['window'] == self.pane('x-orchestrator-1')['window']
        self.cfg['workers'] = {'show': False}
        self.write()
        self.no_attach('development')
        self.assertFalse(worker('a'))
        self.cfg['workers'] = {'show': True}
        self.write()
        self.assertEqual((worker('c'), worker('d', '--hide')), (True, False))
        # A running worker stays where it is.
        self.assertTrue(worker('c', '--hide'))
        self.refused('use --show or --hide', '--checkout', 'web', '--role', 'executor', '--show', '--hide')
        # doctor reads the server's global environment.
        self.tmux('set-environment', '-g', 'CLAUDE_CODE_EFFORT_LEVEL', 'low')
        self.assertIn("tmux server's global environment; it overrides", self.script('workspace-doctor').stdout)
        self.cfg = peers_config()
        self.write()
        self.refused('--hide requires a project layout', '--checkout', 'web', '--role', 'executor', '--hide')

    def test_caps(self):
        lead, one = dict(caller='x-lead'), dict(caller='x-orchestrator-1')
        self.cfg['lead'] = {'max_orchestrators': 1, 'max_agents': 3}
        self.write()
        self.no_attach('development')
        self.no_attach('development-2', **lead)
        self.refused('lead.max_orchestrators is 1, and 1 orchestrator(s) that x-lead started', 'development-3', '--no-attach', **lead)
        self.assertEqual(self.worker(label='a', **one).returncode, 0)
        above = 'lead.max_agents is 3, and 3 agent pane(s) of project x are running. This command would add 1.'
        # From any project, and also when only the pane marker names the caller.
        self.refused(above, '--checkout', 'web', '--role', 'executor', caller='other-orchestrator-1', bind=False)
        self.refused(above, 'development-3', '--no-attach', tmux_pane=self.pane('x-orchestrator-1')['id'])
        # Controls: a start that only keeps running panes, a restart, and the user.
        self.assertEqual(self.worker(label='a', **one).returncode, 0)
        self.assertNotIn('max_agents', self.out(self.restart('development-2', **lead)))
        r = self.worker(label='b')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('WARNING: lead.max_agents is 3. With this command 4 agent panes', r.stderr)
        # Above the cap a restart is refused before the stop.
        self.refused('lead.max_agents is 3', 'development-2', '--no-attach', script='workspace-restart', **lead)
        # Without an answer from tmux nobody starts anything.
        pinned = shutil.which('tmux', path=self.env['PATH'])
        fake = self.root / 'bin/tmux'
        fake.write_text('#!/bin/sh\nfor arg do case "$arg" in list-panes) echo "lost server" >&2; exit 1;; esac; done\n'
                        'exec "%s" "$@"\n' % pinned)
        fake.chmod(0o700)
        before = self.inst_bytes(), self.sessions()
        for script, *args in (('workspace-start', '--checkout', 'web', '--role', 'executor'),
                              ('workspace-restart', 'development', '--no-attach')):
            r = self.script(script, *args)
            self.assertEqual(r.returncode, 1, self.out(r))
            self.assertIn('tmux did not answer', r.stderr)
        fake.unlink()
        self.assertEqual((self.inst_bytes(), self.sessions()), before)
        # reconcile --apply creates the missing first orchestrator only below the cap.
        self.tmux('kill-session', '-t', '=x-development-1')
        self.cfg['lead'] = {'max_agents': 1}
        self.write()
        apply = ('development', '--apply')
        r = self.script('workspace-reconcile', *apply, **lead)
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('lead.max_agents is 1, and 1 agent pane(s)', r.stderr)
        self.assertIsNone(self.pane('x-orchestrator-1'))
        r = self.script('workspace-reconcile', *apply)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('WARNING: lead.max_agents is 1', r.stderr)
        self.assertIsNotNone(self.pane('x-orchestrator-1'))
        # Without lead there is no cap.
        del self.cfg['lead']
        self.write()
        r = self.worker(label='c', **one)
        self.assertEqual((r.returncode, 'max_agents' in self.out(r)), (0, False), self.out(r))

    def background(self, script, *args, **env):
        p = subprocess.Popen(['bash', str(HERE / (script + '.sh')), *args, '--config', str(self.path)], text=True,
                             env=dict(self.env, SESSION_WORKSPACE_PANE_NAME='x-orchestrator-1', **env),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_an_interrupted_restart_gives_up_its_place(self):
        one, fable = dict(caller='x-orchestrator-1'), (('claude', 'fable', 'xhigh'), True)
        self.cfg['lead'] = {'max_agents': 1}
        self.write()
        self.tmux('new-session', '-d', '-s', 'elsewhere', 'sleep 600')  # keeps the server
        self.no_attach('development', '--model', 'opus')
        lock, gate = self.instances_path().parent / 'lock', self.root / 'tmux-gate'
        # One chosen tmux call of the restart waits for the gate, before or after it runs.
        fake = self.root / 'bin/tmux'
        fake.write_text("""#!/bin/sh
case "$HOLD:$*" in
  after:*kill-session*) "%(tmux)s" "$@"; rc=$? ;;
  before:*has-session*x-development-1) rc= ;;
  *) exec "%(tmux)s" "$@" ;;
esac
: > "%(gate)s.waiting"
while [ ! -e "%(gate)s" ]; do sleep 0.1; done
[ -z "$rc" ] || exit "$rc"
exec "%(tmux)s" "$@"
""" % dict(tmux=shutil.which('tmux', path=self.env['PATH']), gate=gate))
        fake.chmod(0o700)

        def restart(hold):
            for f in (gate, Path('%s.waiting' % gate)):
                f.unlink(missing_ok=True)
            p = self.background('workspace-restart', 'development', '--no-attach', '--no-save', HOLD=hold)
            self.wait_held(gate, p)
            self.assertEqual((lock / 'pid').read_text().strip(), str(p.pid))
            return p

        def live():
            rows = self.tmux('list-panes', '-a', '-F', '#{@session_workspace_pane} #{@session_workspace_launched}')
            return sorted(r for r in rows.splitlines() if r.strip())
        with self.subTest('killed in the stop'):
            p = restart('after')
            p.kill()
            p.wait(timeout=60)
            self.no_attach('development-1', '--model', 'fable', **one)
            gate.touch()
            p.communicate(timeout=60)  # until everything that the restart started has ended
            self.assertEqual((live(), self.choice(1), lock.exists()), (['x-orchestrator-1 claude'], fable, False))
        with self.subTest('ended in the start'):
            p = restart('before')
            p.terminate()
            gate.touch()
            text = p.communicate(timeout=60)[0]
            self.assertEqual((p.returncode, live(), lock.exists()), (143, [], False), text)
            self.no_attach('development-2', '--model', 'fable', **one)
            self.assertEqual((live(), self.choice(2)), (['x-orchestrator-2 claude'], fable))

    def test_a_restart_holds_the_lock(self):
        one = dict(caller='x-orchestrator-1')
        self.cfg['lead'] = {'max_agents': 1}
        self.write()
        self.no_attach('development', '--model', 'fable')
        lock = self.instances_path().parent / 'lock'

        background = self.background
        # Interrupted before the stop: the session, its record and no lock are left.
        gate, before = self.hold('workspace-plan'), self.snapshot()
        restart = background('workspace-restart', 'development', '--no-attach', '--no-save', HOLD='1')
        self.wait_held(gate, restart)
        restart.terminate()
        gate.touch()
        restart.communicate(timeout=60)
        self.assertEqual((restart.returncode != 0, self.snapshot(), lock.exists()), (True, before, False))
        for name in ('start-gate', 'start-gate.waiting'):
            (self.root / name).unlink()
        # A stop that does not hold the lock of a restart does not start anything.
        self.refused('--then-start is only for workspace restart', 'development', '--confirmed', '--config', str(self.path),
                     '--then-start', 'development-1', script='workspace-stop', config=False)
        # Between the stop and the start nobody else gets the place or the lock.
        gate = self.hold('workspace-start')
        restart = background('workspace-restart', 'development', '--no-attach', '--no-save', HOLD='1')
        self.wait_held(gate, restart)
        hasty = dict(caller='x-orchestrator-1', env=dict(self.env, SESSION_WORKSPACE_LOCK_TIMEOUT='0'))
        r = self.script('workspace-start', 'development-2', '--no-attach', **hasty)
        self.assertEqual((r.returncode, self.sessions()), (1, []), self.out(r))
        self.assertIn('could not acquire workspace lock', r.stderr)
        # One that waits is judged by the final count.
        other = background('workspace-start', 'development-2', '--no-attach')
        gate.touch()
        texts = [p.communicate(timeout=60)[0] for p in (restart, other)]
        self.assertEqual((restart.returncode, other.returncode), (0, 1), texts)
        self.assertIn('lead.max_agents is 1, and 1 agent pane(s)', texts[1])
        self.assertEqual((self.sessions(), self.choice(1)), (['x-development-1'], (('claude', 'fable', 'xhigh'), True)))
        self.assertFalse(lock.exists())

    def test_a_new_launch_needs_a_listed_choice(self):
        def models(*names):
            self.cfg['models']['claude'] = list(names)
            self.write()
        # A pane that was claimed without an agent is a new launch.
        self.no_attach('development', '--model', 'fable', '--no-agents')
        models('opus')
        self.refused('model fable is not listed', 'development', '--no-attach')
        models('opus', 'fable')
        self.no_attach('development')
        r = self.script('workspace-start', '--checkout', 'web', '--role', 'executor', '--label', 'b', '--model', 'fable')
        self.assertEqual(r.returncode, 0, self.out(r))
        # Control: what runs is kept.
        models('opus')
        self.assertIn('[kept]', self.no_attach('development', '--pane', 'web-executor-b').stdout)
        # A recorded worker that no longer runs is a new launch.
        self.sandbox.kill_server()
        r = self.script('workspace-start', 'development', '--pane', 'web-executor-b', '--no-attach')
        self.assertEqual((r.returncode, self.sessions()), (1, []), self.out(r))
        self.assertIn('x-web-executor-b cannot start with its settings: model fable is not listed', r.stderr)
        self.assertIn('Nothing was started.', r.stderr)
        models('opus', 'fable')
        self.no_attach('development', '--pane', 'web-executor-b')

    def test_the_provider_that_runs_counts(self):
        self.no_attach('development')
        self.cfg['models'] = {'codex': ['gpt-6.3-astra'], 'claude': ['opus', 'fable']}
        self.write()
        self.assertEqual(self.worker(role='reviewer', label='a', caller='x-orchestrator-1').returncode, 0)
        self.assertEqual([w['runtime'] for w in self.plan()['workers']], ['codex'])
        self.refused('already has different launch settings', 'development-1', '--model', 'gpt-6.3-astra', '--no-attach')
        # Controls: its own model, and a new orchestrator with the other provider.
        self.no_attach('development-1', '--model', 'opus')
        self.assertEqual(self.choice(1)[1], False)
        self.assertEqual(self.script('workspace-stop', 'development', '--confirmed').returncode, 0)
        self.no_attach('development-1', '--model', 'gpt-6.3-astra', '--no-agents')
        self.assertEqual(self.choice(1), (('codex', 'gpt-6.3-astra', 'xhigh'), True))
        # `inherit` is refused only for a field that has a list.
        self.assertEqual(self.script('workspace-stop', 'development', '--confirmed').returncode, 0)
        del self.cfg['models']
        self.write()
        self.refused('effort inherit is not in efforts.orchestrator', 'development', '--effort', 'inherit', '--no-attach')
        self.no_attach('development', '--model', 'inherit', '--no-agents')
        self.assertEqual(self.choice(1), (('codex', 'inherit', 'xhigh'), True))

    def test_the_cap_counts_a_pane_in_another_session(self):
        self.cfg['lead'] = {'max_agents': 1}
        self.write()
        self.no_attach('development')
        self.tmux('rename-session', '-t', '=x-development-1', 'renamed')
        start = ('development', '--no-attach')
        self.refused('lead.max_agents is 1, and 1 agent pane(s) of project x are running. This command would add 1. Nothing was started.',
                     *start, caller='x-orchestrator-1')
        # Control: in its own session the same pane is kept.
        self.tmux('rename-session', '-t', '=renamed', 'x-development-1')
        self.assertIn('[kept]', self.no_attach('development', caller='x-orchestrator-1').stdout)

    def agents(self, name):
        """[(session, window)] of the live panes with this marker."""
        return [(p['session'], p['window']) for p in self.panes() if p['name'] == name and not p['dead']]

    def test_a_moved_orchestrator_is_not_launched_again(self):
        one, name, session = '=x-development-1:', 'x-orchestrator-1', 'x-development-1'
        self.no_attach('development')
        pane = self.pane(name)
        # Its window gets another number, and window 0 does not exist any more.
        self.tmux('move-window', '-s', one + '0', '-t', one + '5')
        apply = ('workspace-reconcile', 'development', '--apply')
        for script, *args in (('workspace-start', 'development', '--no-attach'), apply):
            r = self.script(script, *args)
            self.assertEqual(r.returncode, 0, self.out(r))
            self.assertIn('[kept] %s / %s' % (session, name), r.stdout)
            self.assertEqual((self.agents(name), len(self.panes())), ([(session, 5)], 1), script)
        self.assertIn('[would-keep]', self.script('workspace-reconcile', 'development').stdout)
        # Its own window is there, and the agent moved to a window of its own.
        self.tmux('new-window', '-d', '-t', one + '0', 'sleep 600')
        self.no_attach('development')
        self.assertEqual((self.agents(name), len(self.panes())), ([(session, 5)], 2))
        row = json.loads(self.script('workspace-status', '--json', 'development').stdout)[0]
        self.assertEqual((row['health'], row['running'], row['pane_id']), ('healthy', True, pane['id']))
        # A worker is still shown next to it.
        self.assertEqual(self.worker(label='a', show=True).returncode, 0)
        self.assertEqual(self.agents('x-web-executor-a'), [(session, 5)])
        # Control: an agent that ended is started again where it was.
        self.tmux('set-option', '-w', '-t', one + '5', 'remain-on-exit', 'on')
        os.kill(int(pane['pid']), signal.SIGKILL)
        for _ in range(100):
            if self.pane(name)['dead']:
                break
            time.sleep(0.1)
        self.assertIn('[started]', self.no_attach('development').stdout)
        self.assertEqual(self.agents(name), [(session, 5)])

    def test_an_orchestrator_in_another_session_is_not_launched_again(self):
        self.no_attach('development')
        self.no_attach('development-2')
        # One session was renamed, and one pane was moved.
        self.tmux('rename-session', '-t', '=x-development-1', 'renamed')
        self.tmux('new-session', '-d', '-s', 'elsewhere', 'sleep 600')
        self.tmux('new-window', '-d', '-t', '=x-development-2:', 'sleep 600')
        self.tmux('move-pane', '-d', '-s', self.pane('x-orchestrator-2')['id'], '-t', '=elsewhere:')
        text = 'x-orchestrator-%d already runs in tmux session %s, not in x-development-%d. Nothing was s'
        for n, place in ((1, 'renamed'), (2, 'elsewhere')):
            target = 'development-%d' % n
            for flags in ((), ('--no-agents',)):
                self.refused(text % (n, place, n), target, '--no-attach', *flags)
        self.refused(text % (1, 'renamed', 1), 'all', '--no-attach')
        self.refused(text % (1, 'renamed', 1), 'development', '--no-attach', script='workspace-restart')
        self.refused(text % (1, 'renamed', 1), 'development', '--apply', script='workspace-reconcile')
        # Controls: back in its session it is kept, and a closed one is started.
        self.tmux('rename-session', '-t', '=renamed', 'x-development-1')
        self.assertIn('[kept]', self.no_attach('development').stdout)
        self.tmux('kill-pane', '-t', self.pane('x-orchestrator-2')['id'])
        self.assertIn('[started]', self.no_attach('development-2').stdout)

    def test_a_restart_without_an_answer_stops_nothing(self):
        # Without a lead block nothing else reads the panes before the stop.
        self.no_attach('development')
        fake = self.root / 'bin/tmux'
        fake.write_text('#!/bin/sh\nfor arg do case "$arg" in list-panes) echo "lost server" >&2; exit 1;; esac; done\n'
                        'exec "%s" "$@"\n' % shutil.which('tmux', path=self.env['PATH']))
        fake.chmod(0o700)
        r = self.script('workspace-restart', 'development', '--no-attach', '--no-save')
        fake.unlink()
        self.assertEqual((r.returncode, self.agents('x-orchestrator-1')), (1, [('x-development-1', 0)]), self.out(r))
        self.assertIn('it is unknown which agents run. Nothing was stopped.', r.stderr)

    def test_reconcile_needs_a_listed_choice(self):
        def models(*names):
            self.cfg['models']['claude'] = list(names)
            self.write()
        apply = dict(script='workspace-reconcile')
        # Two orchestrators and a worker that were claimed without their agents.
        self.no_attach('development', '--model', 'fable', '--no-agents')
        models('opus')
        text = 'model fable is not listed for claude in models. Allowed: claude: opus; codex: gpt-6.3-astra'
        self.refused(text, 'development', '--no-attach')
        for target in ('development', 'all'):
            self.refused(text, target, '--apply', **apply)
        # The user can still look at what a repair would do.
        self.assertEqual(self.script('workspace-reconcile', 'development').returncode, 0)
        models('opus', 'fable')
        r = self.script('workspace-reconcile', 'development', '--apply')
        self.assertEqual((r.returncode, '[started]' in r.stdout), (0, True), self.out(r))
        # Controls: what runs is kept, and the choice of another session does not count.
        self.no_attach('development-2', '--model', 'fable', '--no-agents')
        models('opus')
        r = self.script('workspace-reconcile', 'development', '--apply')
        self.assertEqual((r.returncode, '[kept]' in r.stdout), (0, True), self.out(r))
        self.refused(text, 'all', '--apply', **apply)
        # The same for a worker whose agent was never launched.
        models('opus', 'fable')
        self.assertEqual(self.worker(label='b', caller='x-orchestrator-1').returncode, 0)
        records = self.inst()
        for w in records['workers']:
            w['selection']['model'] = 'fable'
        self.instances_path().write_text(json.dumps(records))
        self.tmux('set-option', '-p', '-u', '-t', self.pane('x-web-executor-b')['id'], '@session_workspace_launched')
        models('opus')
        self.refused('x-web-executor-b cannot start with its settings: model fable is not listed', 'development', '--apply', **apply)
        # Control: with the model back in the list the same worker starts in its pane.
        models('opus', 'fable')
        pane = self.pane('x-web-executor-b')['id']
        r = self.script('workspace-reconcile', 'development', '--apply')
        self.assertEqual((r.returncode, self.pane('x-web-executor-b')['id']), (0, pane), self.out(r))
        self.assertIn('[started] x-development-1 / x-web-executor-b', r.stdout)

    def test_the_lead_count_covers_the_first_orchestrator(self):
        self.cfg['lead'] = {'max_orchestrators': 1}
        self.write()
        cap = 'lead.max_orchestrators is 1, and 1 orchestrator(s) that x-lead started'
        # Only the pane marker names this caller.
        self.tmux('new-session', '-d', '-s', 'elsewhere', 'sleep 600')
        marked = self.tmux('list-panes', '-t', '=elsewhere', '-F', '#{pane_id}').strip()
        self.tmux('set-option', '-p', '-t', marked, '@session_workspace_pane', 'x-lead')
        r = self.script('workspace-reconcile', 'development', '--apply', tmux_pane=marked)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.refused(cap, 'development-2', '--no-attach', tmux_pane=marked)
        # A pane without a launched agent does not count until a start launches it.
        self.assertEqual(self.script('workspace-stop', 'development', '--confirmed').returncode, 0)
        lead = dict(caller='x-lead')
        self.no_attach('development', '--no-agents', **lead)
        self.no_attach('development-2', **lead)
        self.refused(cap, 'development', '--no-attach', **lead)
        # Control: the user is not the lead.
        self.no_attach('development')


class Lead(Base):
    """The lead session of a project layout with a lead block."""

    terminal, opened, dry_run = CompactNames.terminal, CompactNames.opened, CompactNames.dry_run
    no_attach, instances_path = CompactNames.no_attach, CompactNames.instances_path
    clients, wait_clients = CompactNames.clients, CompactNames.wait_clients
    refused, agents, restart = Lists.refused, Lists.agents, Lists.restart
    ONE, TWO, LEAD = 'x-development-1', 'x-development-2', 'x-lead'
    WORKER = ('--checkout', 'web', '--role', 'executor')

    def setUp(self):
        super().setUp()
        self.cfg = {'project': 'x', 'repos': {'web': 'component-a'}, 'lead': {'effort': 'high'}}
        self.write()

    def by_lead(self, *args, **kw):
        r = self.script('workspace-start', *args, caller='x-lead', **kw)
        self.assertEqual(r.returncode, 0, self.out(r))
        return r

    def others(self):
        """What a verb on the lead must leave alone."""
        records, panes = self.snapshot()
        return records, [p for p in panes if p[3] != 'x-lead'], self.tmux(
            'list-panes', '-a', '-f', '#{!=:#{session_name},x-lead}', '-F', '#{pane_id} #{pane_pid} #{@session_workspace_started_by}')

    def broken_tmux(self, pattern):
        """Fail every tmux call whose arguments match this shell pattern. The return
        value repairs tmux."""
        fake = self.root / 'bin/tmux'
        fake.write_text('#!/bin/sh\ncase "$*" in %s) echo "lost server" >&2; exit 1;; esac\nexec "%s" "$@"\n'
                        % (pattern, shutil.which('tmux', path=self.env['PATH'])))
        fake.chmod(0o700)
        return fake.unlink

    def test_stopping_the_lead_ends_no_other_agent(self):
        self.no_attach('all')
        self.assertEqual(self.worker(label='a').returncode, 0)
        worker = self.pane('x-web-executor-a')
        self.tmux('move-window', '-s', '=%s:%d' % (self.ONE, worker['window']), '-t', '=x-lead:5')
        everything = lambda: self.tmux('list-panes', '-a', '-F', '#{pane_id} #{pane_pid} #{@session_workspace_pane} '
                                       '#{@session_workspace_launched} #{@session_workspace_started_by}')
        before = everything()
        text = 'tmux session x-lead also holds x-web-executor-a (%s), which would end with the lead. Nothing was stopped' % worker['id']
        for script, *args in (('workspace-stop', 'lead', '--confirmed'),
                              ('workspace-restart', 'lead', '--no-attach', '--no-save'),
                              ('workspace-restart', 'lead', '--no-attach', '--no-save', '--no-agents')):
            self.refused(text, *args, script=script)
            self.assertEqual(everything(), before)
        repair = self.broken_tmux('*list-panes*')
        r = self.script('workspace-stop', 'lead', '--confirmed')
        repair()
        self.assertEqual((r.returncode, everything()), (1, before), self.out(r))
        self.assertIn('unknown which panes are in tmux session x-lead. Nothing was stopped', r.stderr)
        self.assertEqual(len(self.inst()['workers']), 1)
        # Controls: back in its own session the worker survives, and `all` ends everything.
        self.tmux('move-window', '-s', '=x-lead:5', '-t', '=%s:5' % self.ONE)
        r = self.script('workspace-stop', 'lead', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, [self.ONE]), self.out(r))
        self.assertEqual((self.pane('x-web-executor-a')['pid'], len(self.inst()['workers'])), (worker['pid'], 1))
        self.no_attach()
        self.tmux('move-window', '-s', '=%s:5' % self.ONE, '-t', '=x-lead:5')
        r = self.script('workspace-stop', 'all', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, []), self.out(r))

    def test_stopping_an_orchestrator_ends_no_other_agent(self):
        everything = lambda: self.tmux('list-panes', '-a', '-F', '#{session_name} #{pane_id} #{pane_pid} #{@session_workspace_pane}')
        def move(name, session, window):
            pane = self.pane(name)
            self.tmux('move-window', '-s', '=%s:%d' % (pane['session'], pane['window']), '-t', '=%s:%d' % (session, window))
        self.no_attach('all')
        self.no_attach('development-2')
        for label, owner in (('a', 'x-orchestrator-1'), ('b', 'x-orchestrator-2')):
            r = self.worker(label=label, owner=owner, caller=owner)
            self.assertEqual(r.returncode, 0, self.out(r))
        ids = {n: self.pane(n)['id'] for n in ('x-lead', 'x-web-executor-a', 'x-web-executor-b')}
        self.tmux('new-window', '-d', '-t', '=x-development-2:9', 'sleep 600')  # no workspace name
        # The worker of another orchestrator, then the lead with it.
        move('x-web-executor-a', self.TWO, 5)
        held = 'x-web-executor-a (%s)' % ids['x-web-executor-a']
        verbs = (('workspace-stop', '--confirmed'), ('workspace-restart', '--no-attach', '--no-save'))
        for script, *args in verbs:
            before = everything()
            self.refused('tmux session %s also holds %s, which would end with it. Nothing was stopped' % (self.TWO, held),
                         'development-2', *args, script=script)
            self.assertEqual(everything(), before)
        self.assertEqual(len(self.inst()['workers']), 2)
        self.tmux('new-window', '-d', '-t', '=x-lead:9', 'sleep 600')  # keeps the session
        move('x-lead', self.ONE, 6)
        for target in ('development', 'development-1'):
            for script, *args in verbs:
                before = everything()
                self.refused('tmux session %s also holds x-lead (%s), which' % (self.ONE, ids['x-lead']), target, *args, script=script)
                self.assertEqual(everything(), before)
        # A lookup that fails is no permission.
        before, repair = everything(), self.broken_tmux('*list-panes*')
        r = self.script('workspace-stop', 'development-2', '--confirmed')
        repair()
        self.assertEqual((r.returncode, everything(), len(self.inst()['workers'])), (1, before, 2), self.out(r))
        self.assertIn('unknown which panes are in tmux session x-development-2. Nothing was stopped', r.stderr)
        # Any other start drops the record of a moved worker. In a session of another
        # orchestrator it is refused, and the message names a way to close it.
        self.no_attach('development-2')
        self.assertEqual([w['label'] for w in self.inst()['workers']], ['b'])
        self.refused(held + ' without a worker record', 'development-2', '--confirmed', script='workspace-stop')
        # Back in the session of its orchestrator, which started it, it is its own again.
        move('x-web-executor-a', self.ONE, 5)
        self.tmux('move-window', '-s', '=%s:6' % self.ONE, '-t', '=x-lead:7')
        # The same name in another project is not this project's worker, whatever the records say.
        self.tmux('set-option', '-p', '-t', ids['x-web-executor-b'], '@session_workspace_project', 'x-web')
        before = everything()
        self.refused('x-web-executor-b (%s) of project x-web' % ids['x-web-executor-b'], 'development-2', '--confirmed', script='workspace-stop')
        self.assertEqual(everything(), before)
        self.tmux('set-option', '-p', '-t', ids['x-web-executor-b'], '@session_workspace_project', 'x')
        # Control: with only its own worker and a pane without a name the session ends.
        r = self.script('workspace-stop', 'development-2', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, [self.ONE, 'x-lead']), self.out(r))
        self.assertEqual({n: (self.pane(n) or {}).get('id') for n in ids}, dict(ids, **{'x-web-executor-b': None}))
        r = self.script('workspace-stop', 'development', '--confirmed')
        self.assertEqual((r.returncode, self.sessions(), self.pane('x-web-executor-a')), (0, ['x-lead'], None), self.out(r))
        # Control: `all` ends everything.
        r = self.script('workspace-stop', 'all', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, []), self.out(r))

    def test_a_lost_worker_can_be_closed_as_the_message_says(self):
        self.no_attach('all')
        self.no_attach('development-2')
        self.assertEqual(self.worker(label='a', owner='x-orchestrator-1', caller='x-orchestrator-1').returncode, 0)
        lost = self.pane('x-web-executor-a')
        self.tmux('move-window', '-s', '=%s:%d' % (lost['session'], lost['window']), '-t', '=%s:5' % self.TWO)
        self.no_attach('development-2')
        self.assertEqual(self.inst()['workers'], [])
        r = self.script('workspace-stop', 'development-2', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (1, [self.ONE, self.TWO, 'x-lead']), self.out(r))
        way = re.search(r'close it: tmux (kill-pane -t %\d+)\.', r.stderr)
        self.assertTrue(way, self.out(r))
        self.assertEqual(way[1].split()[-1], lost['id'])
        # The way that does not work, which is why the message names another one.
        self.assertNotEqual(self.script('workspace-stop', '--worker', 'x-web-executor-a', '--confirmed').returncode, 0)
        self.assertIsNotNone(self.pane('x-web-executor-a'))
        self.tmux(*way[1].split())
        r = self.script('workspace-stop', 'development-2', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, [self.ONE, 'x-lead']), self.out(r))

    def test_no_orchestrator_runs_without_its_launcher(self):
        marker = '*set-option*@session_workspace_started_by*'
        text = 'tmux did not record who starts x-orchestrator-%d, so its agent was not started.'
        lead = dict(caller='x-lead')
        launched = lambda n: self.tmux('list-panes', '-a', '-f', '#{==:#{@session_workspace_pane},x-orchestrator-%d}' % n,
                                       '-F', '#{pane_pid} #{@session_workspace_launched} #{@session_workspace_started_by}').strip()
        self.no_attach()
        # A session that this start would make.
        repair = self.broken_tmux(marker)
        self.refused(text % 1, 'development', '--no-attach', **lead)
        r = self.script('workspace-start', 'development-2', '--no-attach', **lead)
        self.assertEqual((r.returncode, text % 2 in r.stderr), (1, True), self.out(r))
        repair()
        self.assertEqual((self.sessions(), self.inst()['orchestrators']), ([self.LEAD], []))
        # A pane that was claimed before stays a shell.
        self.no_attach('development', '--no-agents')
        shell = launched(1)
        repair = self.broken_tmux(marker)
        self.refused(text % 1, 'development-1', '--no-attach', **lead)
        self.refused(text % 1, 'development', '--apply', script='workspace-reconcile', **lead)
        self.assertEqual(launched(1), shell)
        # A window that this start would make in a session that is there.
        self.tmux('new-window', '-d', '-t', '=x-development-1:3', 'sleep 600')
        self.tmux('kill-pane', '-t', self.pane('x-orchestrator-1')['id'])
        self.refused(text % 1, 'development-1', '--no-attach', **lead)
        repair()
        # Control: it is started, and it counts as the lead's.
        self.by_lead('development-1', '--no-attach')
        self.assertTrue(launched(1).endswith(' codex x-lead'), launched(1))
        self.assertEqual(self.opened(self.dry_run()), self.TWO)
        # The user takes over an agent that never ran: the old name must go first.
        self.tmux('set-option', '-p', '-u', '-t', self.pane('x-orchestrator-1')['id'], '@session_workspace_launched')
        before = launched(1)
        repair = self.broken_tmux(marker)
        self.refused(text % 1, 'development-1', '--no-attach')
        self.assertEqual(launched(1), before)
        # After the stop of a restart nothing is left that looks like the user's.
        r = self.script('workspace-restart', 'development-2', '--no-attach', '--no-save', **lead)
        repair()
        self.assertEqual((r.returncode, self.pane('x-orchestrator-2')), (1, None), self.out(r))
        self.assertIn(text % 2, r.stderr)
        self.assertNotIn(self.TWO, self.sessions())
        self.no_attach('development-1')
        self.assertTrue(launched(1).endswith(' codex'), launched(1))

    def test_a_restart_knows_its_caller_before_the_stop(self):
        self.no_attach('all')
        caller, lead = self.pane('x-orchestrator-1')['id'], self.pane('x-lead')
        repair = self.broken_tmux('*show-options*"-t %s "*@session_workspace_pane*' % caller)
        for flags in ((), ('--no-agents',)):
            self.refused('unknown which pane runs this command', 'lead', '--no-attach', '--no-save', *flags,
                         script='workspace-restart', tmux_pane=caller)
            self.assertEqual(self.pane('x-lead')['pid'], lead['pid'])
        repair()
        # Control. The calling pane may also be the one that ends with the stop.
        self.restart('lead', tmux_pane=caller)
        self.assertNotEqual(self.pane('x-lead')['pid'], lead['pid'])
        self.restart('lead', tmux_pane=self.pane('x-lead')['id'])
        self.assertEqual(self.agents('x-lead'), [(self.LEAD, 0)])
        # The word for the start half is not for anyone else.
        self.refused('--restart-caller is only for workspace restart', 'lead', '--no-attach', '--restart-caller', 'x-lead')

    def test_a_kept_orchestrator_keeps_its_launcher(self):
        self.cfg['lead'] = {'max_orchestrators': 1}
        self.write()
        starter = lambda n: {r['index']: r['started_by'] for r in self.inst()['orchestrators']}[n]
        self.no_attach('development-2')
        self.instances_path().unlink()
        self.assertIn('[kept]', self.by_lead('development-2', '--no-attach').stdout)
        self.assertEqual(starter(2), 'user')
        self.by_lead('development-3', '--no-attach')
        self.instances_path().unlink()
        self.assertIn('[kept]', self.no_attach('development-3').stdout)
        self.assertEqual(starter(3), 'x-lead')
        self.refused('lead.max_orchestrators is 1, and 1', 'development', '--no-attach', caller='x-lead')
        # Control: a pane that was only claimed goes to the one that launches it.
        self.assertEqual(self.script('workspace-stop', 'development-3', '--confirmed').returncode, 0)
        self.no_attach('development-3', '--no-agents')
        self.instances_path().unlink()
        self.by_lead('development-3', '--no-attach')
        self.assertEqual(starter(3), 'x-lead')

    def test_the_lead_never_gets_a_running_orchestrator(self):
        self.no_attach('development')
        self.refused('for the lead, "development" is an orchestrator that is not running, so there is nothing to adopt',
                     'development', '--no-attach', '--adopt', '--confirmed', caller='x-lead')
        # Controls: with a number it means that orchestrator, and for the user the word does.
        self.assertIn('[kept] x-development-1 ', self.by_lead('development-1', '--no-attach', '--adopt', '--confirmed').stdout)
        self.assertIn('[kept] x-development-1 ', self.no_attach('development', '--adopt', '--confirmed').stdout)

    def test_a_long_lead_name_is_recognised(self):
        # The name of this lead is longer than a record can hold.
        project = 'y' * 124
        self.cfg['project'] = project
        self.write()
        self.no_attach('development')
        r = self.script('workspace-start', 'development', '--no-attach', caller=project + '-lead')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[started] %s-development-2 / ' % project, r.stdout)

    def test_start_stop_and_restart(self):
        r = self.no_attach()
        self.assertEqual(self.sessions(), [self.LEAD])
        self.assertIn('  [ready] x-lead / x-lead — agent input line on screen', r.stdout)
        self.assertIn('[kept] x-lead / x-lead', self.no_attach().stdout)
        self.assertEqual(self.inst()['orchestrators'], [])
        pane = self.pane('x-lead')
        env = self.tmux('show-options', '-p', '-t', pane['id'], '-v', '@session_workspace_role').strip()
        self.assertEqual(env, 'lead')
        # The user's own word still opens an orchestrator, and never the lead.
        self.no_attach('development')
        self.by_lead('development-2', '--no-attach')
        self.assertEqual(self.worker(label='a', caller='x-orchestrator-1').returncode, 0)
        before = self.others()
        row, = json.loads(self.script('workspace-status', '--json', 'lead').stdout)
        self.assertEqual((row['pane'], row['role'], row['effort'], row['running']), ('x-lead', 'lead', 'high', True))
        self.restart('lead')
        self.assertNotEqual(self.pane('x-lead')['pid'], pane['pid'])
        self.assertEqual(self.others(), before)
        r = self.script('workspace-stop', 'lead', '--confirmed')
        self.assertEqual((r.returncode, self.pane('x-lead')), (0, None), self.out(r))
        self.assertEqual(self.others(), before)
        r = self.script('workspace-reconcile', 'lead', '--apply')
        self.assertEqual((r.returncode, self.agents('x-lead')), (0, [(self.LEAD, 0)]), self.out(r))
        self.assertEqual(self.others(), before)
        for flags in (('--model', 'any'), ('--runtime', 'claude'), ('--effort', 'low')):
            self.refused('the lead takes its settings from the lead block', 'lead', *flags, '--no-attach')
        # The block is gone: a bare start opens an orchestrator again.
        self.assertEqual(self.script('workspace-stop', 'all', '--confirmed').returncode, 0)
        self.assertEqual(self.sessions(), [])
        del self.cfg['lead']
        self.write()
        self.no_attach()
        self.assertIn(self.ONE, self.sessions())
        self.assertIsNone(self.pane('x-lead'))
        self.refused('unknown session target "lead"', 'lead', '--no-attach')

    def test_attach(self):
        dry = dict(self.env, SESSION_WORKSPACE_ATTACH_DRY_RUN='1')
        for args, session in (((), self.LEAD), ((), self.LEAD), (('all',), self.ONE)):
            term = self.terminal(*args, env=dry)
            self.assertEqual(term.finish(), 0, term.text())
            self.assertIn('would attach to "%s"' % session, term.text())
        self.assertEqual(self.sessions(), [self.ONE, self.LEAD])

    def test_all_includes_the_lead(self):
        self.no_attach('all')
        self.assertEqual(self.sessions(), [self.ONE, self.LEAD])
        pids = {p['name']: p['pid'] for p in self.panes()}
        self.restart('all')
        self.assertEqual({p['name'] for p in self.panes() if p['pid'] not in pids.values()}, {'x-orchestrator-1', 'x-lead'})
        self.tmux('kill-session', '-t', '=x-lead')
        r = self.script('workspace-reconcile', 'all', '--apply')
        self.assertEqual((r.returncode, self.sessions()), (0, [self.ONE, self.LEAD]), self.out(r))
        r = self.script('workspace-stop', 'all', '--confirmed')
        self.assertEqual((r.returncode, self.sessions()), (0, []), self.out(r))

    def test_a_moved_lead_is_not_launched_again(self):
        self.no_attach()
        self.tmux('move-window', '-s', '=x-lead:0', '-t', '=x-lead:4')
        self.assertIn('[kept] x-lead / x-lead', self.no_attach().stdout)
        self.assertEqual((self.agents('x-lead'), len(self.panes())), ([(self.LEAD, 4)], 1))
        self.tmux('rename-session', '-t', '=x-lead', 'renamed')
        text = 'x-lead already runs in tmux session renamed, not in x-lead. Nothing was s'
        self.refused(text, '--no-attach')
        self.refused(text, 'lead', '--no-attach', script='workspace-restart')
        self.refused(text, 'lead', '--apply', script='workspace-reconcile')
        # Control
        self.tmux('rename-session', '-t', '=renamed', 'x-lead')
        self.assertIn('[kept]', self.no_attach().stdout)

    def test_the_lead_starts_no_worker(self):
        text = 'the lead does not start workers. Nothing was started. Give the work to an orchestrator'
        self.no_attach('development')
        self.refused(text, *self.WORKER, caller='x-lead')
        self.no_attach()
        marked = self.pane('x-lead')['id']
        for who in (dict(caller='x-lead'), dict(tmux_pane=marked)):
            self.refused(text, *self.WORKER, **who)
            self.refused(text, *self.WORKER, '--owner', 'x-orchestrator-1', **who)
        self.assertEqual(self.worker(label='a', caller='x-orchestrator-1').returncode, 0)
        self.refused(text, 'development', '--pane', 'web-executor-a', '--no-attach', caller='x-lead')
        # A worker pane that never got its agent would start with its session.
        self.tmux('set-option', '-p', '-u', '-t', self.pane('x-web-executor-a')['id'], '@session_workspace_launched')
        self.refused(text, 'development-1', '--no-attach', caller='x-lead')
        self.refused(text, 'development', '--apply', script='workspace-reconcile', caller='x-lead')
        # Who runs the command is unknown: nothing starts, with --owner too.
        fake = self.root / 'bin/tmux'
        fake.write_text('#!/bin/sh\ncase "$*" in *show-options*"-t %s "*@session_workspace_pane*) echo "lost server" >&2; exit 1;; esac\n'
                        'exec "%s" "$@"\n' % (marked, shutil.which('tmux', path=self.env['PATH'])))
        fake.chmod(0o700)
        self.refused('unknown which pane runs this command', *self.WORKER, '--owner', 'x-orchestrator-1', tmux_pane=marked)
        fake.unlink()
        # Controls: the user, an orchestrator, and a pane of that name without the block.
        self.assertEqual(self.script('workspace-start', *self.WORKER).returncode, 0)
        self.assertEqual(self.worker(caller='x-orchestrator-1').returncode, 0)
        del self.cfg['lead']
        self.write()
        self.assertEqual(self.worker(caller='x-lead').returncode, 0)

    def test_the_lead_gets_an_orchestrator_that_is_not_running(self):
        self.no_attach()
        start = lambda **kw: self.by_lead('development', '--no-attach', **kw).stdout
        self.assertIn('  [ready] x-development-1 / x-orchestrator-1 ', start())
        self.assertIn('  [ready] x-development-2 / x-orchestrator-2 ', start())
        # Without a terminal and without the flag, and from inside its own pane.
        self.assertIn('[started] x-development-3 / x-orchestrator-3', self.by_lead('development').stdout)
        inside = dict(self.env, TMUX='%s,1,0' % self.sandbox.socket)
        r = self.script('workspace-start', 'development', '--no-attach', tmux_pane=self.pane('x-lead')['id'], env=inside)
        self.assertIn('[started] x-development-4 / x-orchestrator-4', r.stdout, self.out(r))
        # The lowest number that does not run.
        self.assertEqual(self.script('workspace-stop', 'development-2', '--confirmed').returncode, 0)
        self.assertIn('[started] x-development-2 / x-orchestrator-2', start())
        self.assertEqual(self.script('workspace-stop', 'development', '--confirmed').returncode, 0)
        self.assertIn('[started] x-development-1 / x-orchestrator-1', start())
        # Controls: a name keeps its meaning, and so does the word for anyone else.
        for name in ('development-1', 'development-3'):
            self.assertIn('[kept]', self.by_lead(name, '--no-attach').stdout)
        self.assertIn('[kept] x-development-1 ', self.no_attach('development', caller='x-other').stdout)
        self.assertEqual(len(self.sessions()), 5)

    def test_an_automatic_start_leaves_the_orchestrators_of_the_lead(self):
        outside = self.dry_run()
        self.by_lead('development', '--no-attach')
        self.assertEqual(self.inst()['orchestrators'], [])  # only its pane says who started it
        self.assertEqual(self.opened(outside), self.TWO)
        self.assertEqual(self.opened(outside), self.TWO)
        # Control: the first orchestrator that the user started is opened.
        self.assertEqual(self.script('workspace-stop', 'development', '--confirmed').returncode, 0)
        self.no_attach('development')
        self.assertEqual(self.opened(outside), self.ONE)

    def test_the_cap_counts_the_agents_that_the_lead_launched(self):
        self.cfg['lead'] = {'max_orchestrators': 1}
        self.write()
        copies = lambda: {r['index']: r['started_by'] for r in self.inst()['orchestrators']}
        cap = 'lead.max_orchestrators is 1, and 1 orchestrator(s) that x-lead started'
        # The lead claims a copy, and the user launches its agent.
        self.by_lead('development-2', '--no-agents', '--no-attach')
        self.assertEqual(copies(), {2: 'x-lead'})
        self.no_attach('development-2')
        self.assertEqual(copies(), {2: 'user'})
        # The first one is in use, so an automatic start turns to the second.
        self.no_attach('development')
        term = self.terminal('development-1')
        self.wait_clients({self.ONE: 1, self.TWO: 0}, term)
        self.assertEqual(self.opened(self.dry_run()), self.TWO)
        # So the lead still has its place. The reverse: the user claims, the lead launches.
        self.no_attach('development-3', '--no-agents')
        self.by_lead('development-3', '--no-attach')
        self.assertEqual(copies(), {2: 'user', 3: 'x-lead'})
        self.refused(cap, 'development', '--no-attach', caller='x-lead')
        # Controls: one that the lead only keeps does not change hands, and a place
        # that is free again can be used.
        self.by_lead('development-2', '--no-attach')
        self.assertEqual(copies(), {2: 'user', 3: 'x-lead'})
        self.assertEqual(self.script('workspace-stop', 'development-3', '--confirmed').returncode, 0)
        self.by_lead('development', '--no-attach')

    def test_the_agent_cap_counts_the_lead(self):
        self.cfg['lead'] = {'max_agents': 2}
        self.write()
        self.no_attach()
        self.by_lead('development', '--no-attach')
        above = 'lead.max_agents is 2, and 2 agent pane(s) of project x are running. This command would add 1.'
        self.refused(above, *self.WORKER, caller='x-orchestrator-1')
        self.refused(above, 'development', '--no-attach', caller='x-lead')
        # A restart takes its own place again, and so does a kept lead.
        self.assertNotIn('max_agents', self.out(self.restart('lead', caller='x-orchestrator-1')))
        self.assertNotIn('max_agents', self.out(self.no_attach()))
        # The lead itself needs a place as well.
        self.assertEqual(self.script('workspace-stop', 'lead', '--confirmed').returncode, 0)
        self.assertEqual(self.worker(caller='x-orchestrator-1').returncode, 0)
        self.refused(above, 'lead', '--no-attach', caller='x-orchestrator-1')
        self.refused(above, 'lead', '--apply', script='workspace-reconcile', caller='x-orchestrator-1')
        self.assertIn('WARNING: lead.max_agents is 2', self.no_attach().stderr)


class Copies(Base):
    def test_01_copy_start_user_vs_orchestrator(self):
        self.start_base()
        before = self.snapshot()
        # an orchestrator caller is refused and creates nothing
        r = self.script('workspace-start', 'development-2', '--no-attach', caller='sample-master')
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('orchestrator.peer_lifecycle', r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn('sample-development-2', self.sessions())
        # the user creates the session and the record
        self.start_copy(2)
        self.assertIn('sample-development-2', self.sessions())
        self.assertEqual(self.inst()['orchestrators'], [{'index': 2}])
        self.assertIn('development-2', [s['id'] for s in self.plan()['sessions']])
        self.assertIsNotNone(self.pane('sample-master-2'))
        # a second run is idempotent
        after = self.snapshot()
        r = self.script('workspace-start', 'development-2', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[kept]', r.stdout)
        self.assertEqual(self.snapshot(), after)

    def test_08_user_stops_a_copy(self):
        self.start_base()
        self.start_copy(2)
        r = self.worker(owner='sample-master', caller=None)
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(checkout='vue3', owner='sample-master-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(len(self.inst()['workers']), 2)
        r = self.script('workspace-stop', 'development-2', '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('sample-development', self.sessions())
        self.assertNotIn('sample-development-2', self.sessions())
        self.assertIsNotNone(self.pane('sample-master'))
        self.assertIsNotNone(self.pane('sample-web-executor'))
        self.assertIsNone(self.pane('sample-vue3-executor'))
        data = self.inst()
        self.assertEqual(data['orchestrators'], [])
        self.assertEqual([w['owner'] for w in data['workers']], ['sample-master'])

    def test_12_limits(self):
        self.cfg['peers']['limits'] = {'orchestrators': 2, 'workers_per_orchestrator': 1}
        self.write()
        self.start_base()
        self.start_copy(2)  # control: below the limit (declared + one copy = the limit)
        r = self.script('workspace-start', 'development-3', '--no-attach')
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('[limit]', r.stdout)
        self.assertNotIn('sample-development-3', self.sessions())
        self.assertEqual(self.inst()['orchestrators'], [{'index': 2}])
        # one worker is under the per-orchestrator limit (control), the second is over it
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(checkout='vue3', owner='sample-master')
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('[limit]', r.stdout)
        self.assertEqual(len(self.inst()['workers']), 1)
        # another owner has its own allowance
        r = self.worker(checkout='vue3', owner='sample-master-2')
        self.assertEqual(r.returncode, 0, self.out(r))

    def test_15_reboot_does_not_resurrect_copies(self):
        self.start_base()
        self.start_copy(2)
        r = self.worker(owner='sample-master-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(len(self.inst()['workers']), 1)
        # a reboot: every tmux session is gone, the state file stays
        self.sandbox.kill_server()
        self.assertEqual(self.sessions(), [])
        self.assertEqual(self.inst()['orchestrators'], [{'index': 2}])
        r = self.script('workspace-start', 'all', '--no-attach', '--no-services')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), ['sample-development', 'sample-vue3-services', 'sample-web-services'])
        self.assertEqual(self.inst()['orchestrators'], [])
        self.assertEqual(self.inst()['workers'], [])
        # the same for a bare start (control: the declared session still starts)
        self.assertIsNotNone(self.pane('sample-master'))


class Workers(Base):
    def setUp(self):
        super().setUp()
        self.start_base()
        self.start_copy(2)

    def test_02_hidden_worker(self):
        r = self.worker(caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('worker: sample-web-executor (checkout web, role executor, owner sample-master, hidden)', r.stdout)
        self.assertIn('[ready] sample-development / sample-web-executor', r.stdout)
        p = self.pane('sample-web-executor')
        master = self.pane('sample-master')
        self.assertEqual(p['session'], 'sample-development')
        self.assertNotEqual(p['window'], master['window'])
        self.assertEqual((p['cols'], p['rows']), (160, 48))
        self.assertEqual(self.inst()['workers'], [{'checkout': 'web', 'role': 'executor', 'label': '', 'owner': 'sample-master', 'visible': False}])
        row = [x for x in json.loads(self.script('workspace-status', '--json').stdout) if x['pane'] == 'sample-web-executor'][0]
        self.assertEqual(row['worker'], {'name': 'sample-web-executor', 'role': 'executor', 'checkout': 'web', 'owner': 'sample-master', 'visible': False, 'running': True})
        self.assertTrue(row['running'])
        plan = self.plan('--running')
        w = [x for x in plan['workers'] if x['name'] == 'sample-web-executor'][0]
        self.assertEqual((w['owner'], w['role'], w['checkout'], w['visible'], w['running']), ('sample-master', 'executor', 'web', False, True))
        human = self.script('workspace-status').stdout
        self.assertIn('worker: checkout web, role executor, owner sample-master, hidden', human)

    def test_02b_hidden_size_variable(self):
        e = dict(self.env, SESSION_WORKSPACE_HIDDEN_SIZE='100x30')
        r = self.worker(owner='sample-master', env=e)
        self.assertEqual(r.returncode, 0, self.out(r))
        p = self.pane('sample-web-executor')
        self.assertEqual((p['cols'], p['rows']), (100, 30))
        # bad values are refused before anything is created (controls: the default works above)
        self.script('workspace-stop', '--worker', 'web-executor', '--confirmed', '--force')
        for bad in ['abc', '160', '30x5', '160x48x2', '0x0', '-5x20', '']:
            before = self.snapshot()
            r = self.worker(checkout='vue3', owner='sample-master', env=dict(self.env, SESSION_WORKSPACE_HIDDEN_SIZE=bad or 'x'))
            self.assertEqual(r.returncode, 1, (bad, self.out(r)))
            self.assertEqual(self.snapshot(), before, bad)

    def test_03_shown_worker(self):
        r = self.worker(show=True, owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('shown', r.stdout.splitlines()[1] + r.stdout.splitlines()[2] if len(r.stdout.splitlines()) > 2 else r.stdout)
        p, m = self.pane('sample-web-executor'), self.pane('sample-master')
        self.assertEqual((p['session'], p['window']), (m['session'], m['window']))
        self.assertTrue(self.inst()['workers'][0]['visible'])
        self.assertIn('[ready]', r.stdout)

    def test_04_held_by_another_owner(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        before = self.snapshot()
        r = self.worker(caller='sample-master-2')
        self.assert_held(r, 'sample-master')
        self.assertEqual(self.snapshot(), before)
        # controls: the owner gets [kept]; a different label on a "many" checkout starts
        r = self.worker(caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[kept]', r.stdout)
        r = self.worker(label='auth', caller='sample-master-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNotNone(self.pane('sample-web-executor-auth'))
        # a checkout that runs one executor at a time (vue3): held for the other owner and for the same owner
        r = self.worker(checkout='vue3', caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        before = self.snapshot()
        r = self.worker(checkout='vue3', caller='sample-master-2')  # the same name: held by its owner
        self.assert_held(r, 'sample-master')
        self.assertEqual(self.snapshot(), before)
        for kwargs in [dict(caller='sample-master-2', label='x'), dict(caller='sample-master', label='x')]:
            r = self.worker(checkout='vue3', **kwargs)
            self.assert_held(r, 'sample-master')
            self.assertIn('vue3 runs one executor at a time: sample-vue3-executor', r.stdout)
            self.assertEqual(self.snapshot(), before)
        # control: a reviewer, with a label, starts beside the executor
        r = self.worker(checkout='vue3', role='reviewer', label='x', caller='sample-master-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNotNone(self.pane('sample-vue3-reviewer-x'))

    def test_05_race(self):
        procs = []
        for owner in ('sample-master', 'sample-master-2'):
            e = dict(self.env, SESSION_WORKSPACE_PANE_NAME=owner, SESSION_WORKSPACE_CONFIG=str(self.path))
            procs.append(subprocess.Popen(['bash', str(HERE / 'workspace-start.sh'), '--checkout', 'web', '--role', 'executor', '--no-attach',
                                           '--config', str(self.path)], env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        results = []
        for p in procs:
            output = p.communicate(timeout=120)[0]
            results.append((p.returncode, output))
        self.assertEqual(sorted(rc for rc, _ in results), [0, 3], results)
        loser = [o for rc, o in results if rc == 3][0]
        winner_owner = 'sample-master' if results[0][0] == 0 else 'sample-master-2'
        self.assertIn('owner ' + winner_owner, loser)
        self.assertEqual(len([p for p in self.panes() if p['name'] == 'sample-web-executor']), 1)
        self.assertEqual([w['owner'] for w in self.inst()['workers']], [winner_owner])

    def test_06_stop_show_hide_ownership(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        before = self.snapshot()
        pane = self.pane('sample-web-executor')
        for argv in [('workspace-stop', '--worker', 'web-executor', '--confirmed'),
                     ('workspace-stop', 'development', '--pane', 'web-executor', '--confirmed'),
                     ('workspace-show', 'web-executor'), ('workspace-hide', 'web-executor'),
                     ('workspace-start', 'development', '--pane', 'web-executor', '--no-attach')]:
            r = self.script(*argv, caller='sample-master-2')
            self.assert_held(r, 'sample-master')
            self.assertEqual(self.snapshot(), before, argv)
        self.assertEqual(self.pane('sample-web-executor')['id'], pane['id'])
        # controls: the owner shows, hides and stops; the user does too, with --force
        for argv in [('workspace-show', 'web-executor'), ('workspace-hide', 'sample-web-executor')]:
            r = self.script(*argv, caller='sample-master')
            self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-stop', '--worker', 'sample-web-executor', '--confirmed', caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNone(self.pane('sample-web-executor'))
        self.assertEqual(self.inst()['workers'], [])
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        for argv in [('workspace-show', 'web-executor'), ('workspace-hide', 'web-executor')]:
            r = self.script(*argv)
            self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-stop', '--worker', 'web-executor', '--confirmed', '--force')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIsNone(self.pane('sample-web-executor'))
        # unknown worker
        r = self.script('workspace-stop', '--worker', 'nothing', '--confirmed')
        self.assertEqual(r.returncode, 1, self.out(r))

    def test_07_caller_refusals(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        # (argv, control argv for the user that must succeed)
        cases = [
            (('workspace-stop', '--worker', 'web-executor', '--confirmed', '--force'), 'force'),
            (('workspace-start', '--checkout', 'vue3', '--role', 'reviewer', '--owner', 'sample-master', '--no-attach'), 'owner'),
            (('workspace-stop', 'development-2', '--confirmed'), 'copy'),
            (('workspace-stop', 'development', '--confirmed'), 'declared'),
            (('workspace-restart', 'development-2', '--no-attach'), 'restart'),
            (('workspace-stop', 'all', '--confirmed'), 'all'),
            (('workspace-stop', '--confirmed'), 'bare'),
            (('workspace-stop', 'web-services', '--all', '--confirmed'), 'widen'),
            (('workspace-start', 'development-3', '--no-attach'), 'new copy'),
            (('workspace-start', 'development-2', '--no-attach'), 'registered copy'),
            (('workspace-reconcile', 'development-2', '--apply'), 'reconcile'),
            (('workspace-reconcile', '--apply'), 'reconcile bare'),
            (('workspace-start', '--no-attach'), 'start bare'),
        ]
        for argv, label in cases:
            before = self.snapshot()
            r = self.script(*argv, caller='sample-master')
            self.assertEqual(r.returncode, 1, (label, self.out(r)))
            self.assertIn('orchestrator.peer_lifecycle', r.stderr, label)
            self.assertEqual(self.snapshot(), before, label)
        # worker callers may not run any mutating verb
        for argv in [('workspace-stop', 'web-services', '--confirmed'), ('workspace-start', 'web-services', '--no-attach'),
                     ('workspace-start', '--checkout', 'vue3', '--role', 'reviewer', '--no-attach'),
                     ('workspace-show', 'web-executor'), ('workspace-hide', 'web-executor'),
                     ('workspace-stop', '--worker', 'web-executor', '--confirmed'),
                     ('workspace-restart', 'web-services', '--no-attach'), ('workspace-reconcile', 'web-services', '--apply')]:
            before = self.snapshot()
            r = self.script(*argv, caller='sample-web-executor')
            self.assertEqual(r.returncode, 1, (argv, self.out(r)))
            self.assertIn('worker pane sample-web-executor', r.stderr)
            self.assertEqual(self.snapshot(), before, argv)
        # caller mismatch: the name of another pane with this pane's TMUX_PANE
        master = self.pane('sample-master')
        before = self.snapshot()
        r = self.script('workspace-stop', 'web-services', '--confirmed', caller='sample-master-2', tmux_pane=master['id'])
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn('caller identity does not match this pane', r.stderr)
        self.assertEqual(self.snapshot(), before)
        # controls: the same calls pass for the right caller (a service session, the matching pane) and the user
        r = self.script('workspace-start', 'web-services', '--no-attach', caller='sample-master', tmux_pane=master['id'])
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-stop', 'web-services', '--confirmed', caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-start', 'development-3', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-restart', 'development-3', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-reconcile', 'development-2', '--apply')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-stop', 'development-3', '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))

    def test_09_show_hide_round_trip(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        p0 = self.pane('sample-web-executor')
        master = self.pane('sample-master')

        def visible():
            rows = json.loads(self.script('workspace-status', '--json').stdout)
            return [x for x in rows if x['pane'] == 'sample-web-executor'][0]['worker']['visible']
        self.assertFalse(visible())
        r = self.script('workspace-hide', 'web-executor')
        self.assertIn('[hidden] sample-development / sample-web-executor (already)', r.stdout)
        self.assertEqual(r.returncode, 0)
        r = self.script('workspace-show', 'web-executor')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[shown]', r.stdout)
        p1 = self.pane('sample-web-executor')
        self.assertEqual((p1['id'], p1['pid']), (p0['id'], p0['pid']))
        self.assertEqual(p1['window'], master['window'])
        self.assertTrue(visible())
        self.assertTrue(self.inst()['workers'][0]['visible'])
        r = self.script('workspace-show', 'web-executor')
        self.assertIn('[shown] sample-development / sample-web-executor (already)', r.stdout)
        self.assertEqual(r.returncode, 0)
        r = self.script('workspace-hide', 'web-executor')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('[hidden]', r.stdout)
        p2 = self.pane('sample-web-executor')
        self.assertEqual((p2['id'], p2['pid']), (p0['id'], p0['pid']))
        self.assertNotEqual(p2['window'], master['window'])
        self.assertEqual((p2['cols'], p2['rows']), (160, 48))
        self.assertFalse(visible())
        self.assertFalse(self.inst()['workers'][0]['visible'])
        # a worker that is not running
        self.script('workspace-stop', '--worker', 'web-executor', '--confirmed')
        r = self.script('workspace-show', 'web-executor')
        self.assertEqual(r.returncode, 1, self.out(r))

    def test_10_hidden_and_shown_agree(self):
        results = {}
        for show, checkout in [(False, 'web'), (True, 'vue3')]:
            r = self.worker(checkout=checkout, show=show, owner='sample-master')
            self.assertEqual(r.returncode, 0, self.out(r))
            self.assertIn('[ready]', r.stdout)
            name = 'sample-%s-executor' % checkout
            pane = self.pane(name)
            ready = subprocess.run(['python3', '-B', str(HERE / 'agent-pane.py'), 'ready', '--pane-id', pane['id']], env=self.env, capture_output=True, text=True)
            busy = subprocess.run(['python3', '-B', str(HERE / 'agent-pane.py'), 'busy', '--pane-id', pane['id'], '--pane', name], env=self.env, capture_output=True, text=True)
            results[show] = (ready.returncode, busy.returncode)
            self.assertEqual(results[show], (0, 0))
        self.assertEqual(results[False], results[True])
        # an assigned task keeps both busy; --force is the override
        for checkout in ('web', 'vue3'):
            name = 'sample-%s-executor' % checkout
            (self.root / ('.tmp/scheduler/tasks/t-%s.json' % checkout)).write_text(json.dumps({'id': 't-' + checkout, 'status': 'assigned', 'assignee': name, 'assigner': 'sample-master'}))
            r = self.script('workspace-stop', '--worker', name, '--confirmed')
            self.assertEqual(r.returncode, 1, self.out(r))
            self.assertIn('[busy]', r.stdout)
            self.assertIn('t-' + checkout, r.stdout)
            self.assertIsNotNone(self.pane(name))
        for checkout in ('web', 'vue3'):
            (self.root / ('.tmp/scheduler/tasks/t-%s.json' % checkout)).unlink()
            r = self.script('workspace-stop', '--worker', 'sample-%s-executor' % checkout, '--confirmed')
            self.assertEqual(r.returncode, 0, self.out(r))

    def test_10b_session_chat_delivery(self):
        sender = REPO_ROOT / 'plugins/session-chat/scripts/send-message.sh'
        if not sender.is_file():
            self.skipTest('cross-plugin delivery requires the sibling session-chat source tree')
        repo = REPO_ROOT.parent if REPO_ROOT.name == 'codex' else REPO_ROOT
        run_in_pane = runpy.run_path(str(repo / 'scripts/tmux_test_fixtures.py'))['run_in_pane']
        for show, checkout in [(False, 'web'), (True, 'vue3')]:
            r = self.worker(checkout=checkout, show=show, owner='sample-master')
            self.assertEqual(r.returncode, 0, self.out(r))
        master = self.pane('sample-master')['id']
        transport = self.tmux('display-message', '-p', '-t', master, '#{socket_path},#{pid},0').strip()
        messages = self.root / '.tmp/messages'
        env = dict(self.env, TMUX=transport, SESSION_CHAT_PANE_NAME='sample-master',
                   SESSION_CHAT_ALLOW_SHELL_TARGET='1', SESSION_CHAT_TARGET_MESSAGES_DIR=str(messages))
        deliveries = []
        for checkout in ('web', 'vue3'):
            name = 'sample-%s-executor' % checkout
            message = 'hello-%s' % checkout
            result = run_in_pane(self.tmux, master, ['bash', str(sender), name, message], env, self.root, timeout=60)
            self.assertIn(result.returncode, (0, 4), self.out(result))
            sent = (messages / 'sent-log.tsv').read_text().splitlines()[-1].split('\t')
            self.assertEqual(sent[2:5], ['sample-master', name, 'send'])
            self.assertEqual(sent[6], '[private]')
            uid, delivery = sent[1], sent[5]
            self.assertRegex(uid, r'^[0-9a-f]{16}$')
            # Neither stand-in is a verified interactive composer. Its body
            # stays in one bound row, independent of visibility.
            self.assertEqual(delivery, 'queued', sent)
            self.assertEqual(result.returncode, 0, self.out(result))
            self.assertIn('Message id: ' + uid, result.stdout)
            queue = (messages / 'queue' / (name + '.tsv')).read_text().splitlines()
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0].split('\t')[:3], [uid, 'send', 'sample-master'])
            self.assertEqual(queue[0].split('\t')[-1], message)
            screen = self.tmux('capture-pane', '-p', '-J', '-t', self.pane(name)['id'])
            self.assertNotIn(message, screen)
            self.assertNotIn(uid, screen)
            deliveries.append(delivery)
        self.assertEqual(deliveries[0], deliveries[1], deliveries)

    def test_10c_running_agent_input_readiness(self):
        # Change only the disposable fixture's startup display. Status and
        # startup must leave these choices untouched and omit their contents.
        for checkout, state, screen in (
                ('web', 'setup', r'Hook settings\n❯ Enable fixture-probe'),
                ('vue3', 'trust', r'Trust plugin changes?\n› Allow fixture-probe')):
            (self.root / 'bin/codex').write_text(AGENT.replace(r'stand-in agent\n\n› ', screen))
            result = self.worker(checkout=checkout, owner='sample-master',
                                 env=dict(self.env, SESSION_WORKSPACE_AGENT_READY_TIMEOUT='2'))
            self.assertEqual(result.returncode, 1, self.out(result))
            self.assertIn(state + ' prompt', self.out(result))
            self.assertNotIn('fixture-probe', self.out(result))
        rows = {row['pane']: row for row in json.loads(self.script('workspace-status', '--json').stdout)}
        self.assertEqual(rows['sample-master']['readiness'], 'ready')
        human = self.script('workspace-status').stdout
        self.assertNotIn('fixture-probe', human + json.dumps(rows))
        for name, state in (('sample-web-executor', 'setup'), ('sample-vue3-executor', 'trust')):
            self.assertTrue(rows[name]['running'])
            self.assertEqual(rows[name]['health'], 'healthy')
            self.assertEqual(rows[name]['readiness'], state)
            self.assertIn('readiness=' + state, human)
            self.assertIn('fixture-probe', self.tmux('capture-pane', '-p', '-t', self.pane(name)['id']))

    def test_11_stale_records(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(checkout='vue3', show=True, owner='sample-master-2')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(len(self.inst()['workers']), 2)
        # failed scan: tmux answers every other call, but list-panes/list-sessions fail
        real = shutil.which('tmux', path=self.env['PATH'])
        stub_dir = self.root / 'stub'
        stub_dir.mkdir()
        stub = stub_dir / 'tmux'
        # The verb is the first argument after tmux's global options (the engine passes -N -S SOCKET).
        stub.write_text('#!/bin/sh\nverb=; next=; skip=; found=\nfor a do\n'
                        '  if [ -n "$found" ]; then next=$a; break; fi\n'
                        '  if [ -n "$skip" ]; then skip=; continue; fi\n'
                        '  case "$a" in -S|-L|-f|-c|-T) skip=1 ;; -*) ;; *) verb=$a; found=1 ;; esac\ndone\n'
                        'case "$verb" in list-panes|list-sessions) [ "$next" = "-a" -o "$verb" = list-sessions ] && { echo "no server running" >&2; exit 1; };; esac\n'
                        'exec %s "$@"\n' % real)
        stub.chmod(0o755)
        stubbed = dict(self.env, PATH=str(stub_dir) + os.pathsep + self.env['PATH'])
        self.tmux('kill-pane', '-t', self.pane('sample-web-executor')['id'])
        before = self.inst_bytes()
        # vue3 is already shown, so `show` has nothing to record: the stale web record stays, byte for byte
        r = self.script('workspace-show', 'vue3-executor', env=stubbed)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('(already)', r.stdout)
        self.assertEqual(self.inst_bytes(), before, self.out(r))
        # control: real tmux removes the record of the killed pane at the next mutating verb
        self.assertEqual(len(self.inst()['workers']), 2)
        r = self.script('workspace-show', 'vue3-executor')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual([w['checkout'] for w in self.inst()['workers']], ['vue3'])

    def test_11b_read_only_verbs_never_write(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.tmux('kill-pane', '-t', self.pane('sample-web-executor')['id'])
        before = self.inst_bytes()
        for argv in [('workspace-plan', '--json'), ('workspace-plan', '--json', '--running'), ('workspace-status',), ('workspace-status', '--json'),
                     ('workspace-doctor',), ('workspace-reconcile',)]:
            self.script(*argv)
            self.assertEqual(self.inst_bytes(), before, argv)
        # control: a mutating verb does remove it
        self.script('workspace-reconcile', '--apply')
        self.assertEqual(self.inst()['workers'], [])

    def test_13_leftover_work(self):
        tasks = self.root / '.tmp/scheduler/tasks'
        queue = self.root / '.tmp/messages/queue'
        queue.mkdir(parents=True, exist_ok=True)
        task = tasks / 't-1.json'
        task.write_text(json.dumps({'id': 't-1', 'status': 'assigned', 'assignee': 'sample-web-executor', 'assigner': 'sample-master'}))
        before = self.snapshot()
        r = self.worker(caller='sample-master-2')
        self.assert_held(r, 'sample-master')
        self.assertIn('t-1', r.stdout)
        self.assertEqual(self.snapshot(), before)
        # control: the same assigner starts it
        r = self.worker(caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.script('workspace-stop', '--worker', 'web-executor', '--confirmed', '--force')
        task.unlink()
        # a task in review for the reviewer pane
        task.write_text(json.dumps({'id': 't-2', 'status': 'review', 'assignee': 'x', 'reviewer': 'sample-web-reviewer', 'assigner': 'sample-master'}))
        r = self.worker(role='reviewer', caller='sample-master-2')
        self.assert_held(r, 'sample-master')
        task.unlink()
        # unread queue rows from another sender
        rows = queue / 'sample-web-executor.tsv'
        rows.write_text('abc\tmsg\tsample-master\t1\thello\n')
        r = self.worker(caller='sample-master-2')
        self.assert_held(r, 'sample-master')
        self.assertIn('unread', r.stdout)
        self.assertIsNone(self.pane('sample-web-executor'))
        r = self.worker(caller='sample-master')  # control: rows from the new owner
        self.assertEqual(r.returncode, 0, self.out(r))

    def test_14_fixed_identity(self):
        before = self.snapshot()
        bad = [['--checkout', 'web', '--role', 'executor', '--cwd', 'x'], ['--checkout', 'web', '--role', 'executor', '--runtime', 'x'],
               ['--checkout', 'web', '--role', 'executor', '--grant', 'x'], ['--checkout', 'web', '--role', 'orchestrator'],
               ['--checkout', 'web', '--role', 'service'], ['--checkout', 'unknown', '--role', 'executor'],
               ['--checkout', 'web', '--role', 'executor', '--label', 'Bad Label'], ['--checkout', 'web', '--role', 'executor', '--label', '-x'],
               ['--checkout', 'web', '--role', 'executor', 'development'], ['--checkout', 'web', '--role', 'executor', '--pane', 'x'],
               ['--checkout', 'web', '--role', 'executor', '--no-agents'], ['--checkout', 'web', '--role', 'executor', '--adopt', '--confirmed'],
               ['--checkout', 'web', '--role', 'executor', '--owner', 'sample-web-server'], ['--checkout', 'web']]
        for args in bad:
            r = self.script('workspace-start', *args, '--no-attach', caller=None)
            if '--owner' not in args:
                r = self.script('workspace-start', *args, '--no-attach', '--owner', 'sample-master')
            self.assertEqual(r.returncode, 1, (args, self.out(r)))
            self.assertEqual(self.snapshot(), before, args)
        # a record with extra fields gives the same launch as one without
        extra = {'version': 1, 'orchestrators': [], 'workers': [
            {'checkout': 'web', 'role': 'executor', 'label': '', 'owner': 'sample-master', 'visible': True,
             'cwd': '/etc', 'grants': ['secrets'], 'runtime': 'claude'}]}
        clean = {'version': 1, 'orchestrators': [], 'workers': [
            {'checkout': 'web', 'role': 'executor', 'label': '', 'owner': 'sample-master', 'visible': True}]}
        outputs = []
        for data in (extra, clean):
            p = self.instances_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data))
            res = []
            for sub in ('agent-argv', 'env-exports'):
                r = subprocess.run(['bash', str(HERE / 'adapters.sh'), sub, '--config', str(self.path), '--pane', 'sample-web-executor']
                                   + (['--tmux-pane', '%1'] if sub == 'env-exports' else []), env=self.env, capture_output=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                res.append(r.stdout)
            outputs.append(res)
        self.assertEqual(outputs[0], outputs[1])
        self.assertTrue(outputs[0][0])
        self.assertIn(b'sample-web-executor', outputs[0][1])

    def test_16_reconcile_keeps_hidden_worker(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        before = self.snapshot()
        for args in [(), ('--apply',)]:
            r = self.script('workspace-reconcile', 'development', *args)
            self.assertEqual(r.returncode, 0, self.out(r))
            line = [l for l in r.stdout.splitlines() if 'sample-web-executor' in l]
            self.assertTrue(line and ('[would-keep]' in line[0] or '[kept]' in line[0]), self.out(r))
            self.assertNotIn('on-demand', line[0])
            self.assertEqual(self.snapshot(), before)
        r = self.script('workspace-start', 'development', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        line = [l for l in r.stdout.splitlines() if 'sample-web-executor' in l]
        self.assertTrue(line and '[kept]' in line[0], self.out(r))
        self.assertEqual(self.snapshot(), before)

    def test_17_doctor_reads_only(self):
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-doctor', '--json')
        data = json.loads(r.stdout)
        check = [c for c in data['checks'] if c['id'] == 'peers.state'][0]
        self.assertEqual(check['status'], 'OK', check)
        self.assertIn('1 worker', check['message'])
        # a record the loader drops: reported, never removed
        raw = self.inst()
        raw['workers'].append({'checkout': 'gone', 'role': 'executor', 'label': '', 'owner': 'sample-master', 'visible': False})
        self.instances_path().write_text(json.dumps(raw))
        before = self.inst_bytes()
        r = self.script('workspace-doctor', '--json')
        check = [c for c in json.loads(r.stdout)['checks'] if c['id'] == 'peers.state'][0]
        self.assertEqual(check['status'], 'WARN', check)
        self.assertEqual(self.inst_bytes(), before)
        self.instances_path().write_text('[not an object')
        r = self.script('workspace-doctor', '--json')
        check = [c for c in json.loads(r.stdout)['checks'] if c['id'] == 'peers.state'][0]
        self.assertEqual(check['status'], 'WARN', check)


class EngineFixes(Base):
    """Fixes from the independent review of the engine layer."""

    def status_row(self, name):
        r = self.script('workspace-status', '--json')
        return [x for x in json.loads(r.stdout) if x['pane'] == name][0]

    # 1. a copy closed from outside is recreated by the next start
    def test_20_retry_of_an_externally_closed_copy(self):
        self.start_base()
        self.start_copy(2)
        self.tmux('kill-session', '-t', '=sample-development-2')
        self.assertNotIn('sample-development-2', self.sessions())
        r = self.script('workspace-start', 'development-2', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('sample-development-2', self.sessions())
        self.assertEqual(self.inst()['orchestrators'], [{'index': 2}])
        self.assertIsNotNone(self.pane('sample-master-2'))

    # 2. "shown" follows the pane marker, not the configured window index
    def test_21_renumbered_owner_window(self):
        self.start_base()
        r = self.worker(show=True, owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        before = self.pane('sample-web-executor')
        self.assertTrue(self.status_row('sample-web-executor')['worker']['visible'])  # control: not renumbered
        self.tmux('move-window', '-s', '=sample-development:0', '-t', '=sample-development:8')
        self.assertEqual(self.pane('sample-master')['window'], 8)
        self.assertTrue(self.status_row('sample-web-executor')['worker']['visible'])
        r = self.script('workspace-show', 'web-executor')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertIn('(already)', r.stdout)
        r = self.script('workspace-hide', 'web-executor')
        self.assertEqual(r.returncode, 0, self.out(r))
        p = self.pane('sample-web-executor')
        self.assertNotEqual(p['window'], 8)
        self.assertFalse(self.status_row('sample-web-executor')['worker']['visible'])
        r = self.script('workspace-show', 'web-executor')
        self.assertEqual(r.returncode, 0, self.out(r))
        p = self.pane('sample-web-executor')
        self.assertEqual(p['window'], 8)
        self.assertEqual((p['id'], p['pid']), (before['id'], before['pid']))
        self.assertTrue(self.status_row('sample-web-executor')['worker']['visible'])
        # a shown worker started now joins the orchestrator's window
        r = self.worker(checkout='vue3', show=True, owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.pane('sample-vue3-executor')['window'], 8)

    # 3. a harness identity that does not resolve never gets user authority
    def test_22_unresolved_identity_is_refused(self):
        self.start_base()
        r = self.worker(owner='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        msg = 'harness identity %s is not a pane of this workspace; nothing was stopped or started'
        for ghost in ['ghost', 'bad name!']:
            before = self.snapshot()
            for argv in [('workspace-start', '--checkout', 'vue3', '--role', 'executor', '--owner', 'sample-master', '--no-attach'),
                         ('workspace-stop', '--worker', 'web-executor', '--confirmed'),
                         ('workspace-show', 'web-executor'), ('workspace-hide', 'web-executor'),
                         ('workspace-start', 'development-2', '--no-attach')]:
                r = self.script(*argv, caller=ghost)
                self.assertEqual(r.returncode, 1, (argv, self.out(r)))
                self.assertIn(msg % ghost, r.stderr)
                self.assertEqual(self.snapshot(), before, argv)
        # bound through the project root alone
        e = dict(self.env, SESSION_WORKSPACE_PANE_NAME='ghost', SESSION_WORKSPACE_PROJECT_ROOT=str(self.root))
        r = self.script('workspace-start', 'development-2', '--no-attach', env=e)
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn(msg % 'ghost', r.stderr)
        # a worker whose record the cleanup removed is no pane of the workspace
        self.tmux('kill-pane', '-t', self.pane('sample-web-executor')['id'])
        r = self.script('workspace-start', 'development', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.inst()['workers'], [])
        r = self.script('workspace-start', 'development-2', '--no-attach', caller='sample-web-executor')
        self.assertEqual(r.returncode, 1, self.out(r))
        self.assertIn(msg % 'sample-web-executor', r.stderr)
        self.assertNotIn('sample-development-2', self.sessions())
        # controls: no identity is the user; another project's identity is the user; a bound orchestrator works
        other = self.root / 'other.json'
        other.write_text(json.dumps(self.cfg))
        e = dict(self.env, SESSION_WORKSPACE_PANE_NAME='ghost', SESSION_WORKSPACE_CONFIG=str(other))
        r = self.script('workspace-start', 'development-2', '--no-attach', env=e)
        self.assertEqual(r.returncode, 0, self.out(r))
        e = dict(self.env, SESSION_WORKSPACE_PANE_NAME='ghost', SESSION_WORKSPACE_PROJECT_ROOT='/nonexistent-project')
        r = self.script('workspace-start', 'development-3', '--no-attach', env=e)
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.worker(caller='sample-master')
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-start', 'development', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))

    # 4. one state home for the lock and the registry
    def test_23_relative_state_home(self):
        self.start_base()
        a = self.root / 'cwd-a'
        b = self.root / 'cwd-b'
        a.mkdir()
        b.mkdir()
        env = dict(self.env, XDG_STATE_HOME='rel-state', SESSION_WORKSPACE_LOCK_TIMEOUT='1')
        real = self.root / 'home/.local/state/session-workspace/sample'
        lock = real / 'lock'
        lock.mkdir(parents=True)
        (lock / 'pid').write_text('%d\n' % os.getpid())
        try:
            for cwd in (a, b):
                r = self.script('workspace-start', 'development-2', '--no-attach', env=env, cwd=cwd)
                self.assertEqual(r.returncode, 1, self.out(r))
                self.assertIn('could not acquire workspace lock', r.stderr)
        finally:
            shutil.rmtree(lock)
        # control: with the lock free both directories work and share one file
        r = self.script('workspace-start', 'development-2', '--no-attach', env=env, cwd=a)
        self.assertEqual(r.returncode, 0, self.out(r))
        r = self.script('workspace-start', '--checkout', 'web', '--role', 'executor', '--owner', 'sample-master', '--no-attach', env=env, cwd=b)
        self.assertEqual(r.returncode, 0, self.out(r))
        data = json.loads((real / 'instances.json').read_text())
        self.assertEqual(data['orchestrators'], [{'index': 2}])
        self.assertEqual(len(data['workers']), 1)
        self.assertFalse((a / 'rel-state').exists() or (b / 'rel-state').exists())

    # 5. failed-start cleanup touches only the window this run made
    def test_24_failed_worker_start_keeps_a_user_window(self):
        self.start_base()
        self.tmux('new-window', '-d', '-t', '=sample-development:', '-n', 'sample-web-executor')
        self.cfg['runtimes']['codex']['program'] = '/nonexistent/codex-program'
        self.write()
        r = self.worker(owner='sample-master')
        self.assertNotEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.inst()['workers'], [])
        names = self.tmux('list-windows', '-t', '=sample-development', '-F', '#{window_name}').split()
        self.assertIn('sample-web-executor', names)  # the user's own window survived
        # control: a window this run made is removed (only the user's one is left)
        self.assertEqual(names.count('sample-web-executor'), 1)

    def test_25_failed_copy_start_removes_its_record(self):
        self.start_base()
        self.cfg['runtimes']['codex']['program'] = '/nonexistent/codex-program'
        self.write()
        r = self.script('workspace-start', 'development-2', '--no-attach')
        self.assertNotEqual(r.returncode, 0, self.out(r))
        self.assertNotIn('sample-development-2', self.sessions())
        self.assertEqual(self.inst()['orchestrators'], [])
        # control: a working launch keeps the record
        self.cfg['runtimes']['codex']['program'] = 'codex'
        self.write()
        self.start_copy(2)
        self.assertEqual(self.inst()['orchestrators'], [{'index': 2}])


class IdleStop(Base):
    def test_output_sample_during_resize(self):
        # Force a resize immediately after the client reads the dimensions.
        # A quiet pane must match either the old or the new complete sample.
        self.tmux('new-session', '-d', '-s', 'sample', '-x', '90', '-y', '28', 'cat')
        target = '=sample:0'
        pane = self.tmux('display-message', '-p', '-t', target, '#{pane_id}').strip()
        sample = runpy.run_path(str(HERE / 'idle-watch.py'))['output_fingerprint']
        run = subprocess.run

        def interleave(argv, *args, **kwargs):
            result = run(argv, *args, **kwargs)
            if 'display-message' in argv:
                self.tmux('resize-window', '-t', target, '-x', '120', '-y', '40')
            return result

        with patch.dict(os.environ, self.env, clear=True):
            before = sample(pane)
            with patch.object(subprocess, 'run', interleave):
                during = sample(pane)
            after = sample(pane)
            self.assertNotEqual(before[0], after[0])
            self.assertIn(during, (before, after))
            self.tmux('send-keys', '-t', pane, '-l', 'sample output')
            for _ in range(20):
                changed = sample(pane)
                if changed != after:
                    break
                time.sleep(0.05)
            self.assertEqual(changed[0], after[0])
            self.assertNotEqual(changed[1], after[1])

    def test_26_idle_service_stops_after_its_starter_exits(self):
        activity = self.root / 'producing-output'
        activity.touch()
        service = next(s for s in self.cfg['sessions'] if s['id'] == 'web-services')['panes'][0]
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            service['port'] = probe.getsockname()[1]
        service.update(idle_stop_minutes=1, idle_activity=['output'],
                       command=['sh', '-c', 'while [ -f "$1" ]; do echo active; sleep 0.2; done; exec sleep 600',
                                'fixture', str(activity)])
        self.write()
        self.start_base()
        self.start_copy(2)
        owner = self.pane('sample-master-2')
        inherited = dict(self.env, SESSION_WORKSPACE_IDLE_SAMPLE_SECONDS='0.25',
                         SESSION_WORKSPACE_IDLE_SECONDS_PER_MINUTE='2',
                         SESSION_CHAT_PANE_NAME=owner['name'], KNOWLEDGE_PANE_NAME=owner['name'])
        started = self.script('workspace-start', 'web-services', '--no-attach', caller=owner['name'],
                              tmux_pane=owner['id'], env=inherited)
        self.assertEqual(started.returncode, 0, self.out(started))
        self.assertIn('idle stop armed', started.stdout)
        pane = self.pane(service['name'])
        self.assertIsNotNone(pane)
        stopped = self.script('workspace-stop', 'development-2', '--confirmed')
        self.assertEqual(stopped.returncode, 0, self.out(stopped))
        self.assertIsNone(self.pane(owner['name']))
        refused = self.script('workspace-stop', 'web-services', '--pane', pane['name'], '--confirmed',
                              '--expect-pane-id', pane['id'], caller=owner['name'], tmux_pane=owner['id'])
        self.assertEqual(refused.returncode, 1, self.out(refused))
        self.assertIn('is not a pane of this workspace', refused.stderr)
        self.assertEqual(self.pane(pane['name'])['id'], pane['id'])

        # Stop producing output. The real detached watcher now makes its guarded stop.
        activity.unlink()
        record = self.state / 'session-workspace/sample/panes' / (pane['name'] + '.json')
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            current = json.loads(record.read_text())
            if current.get('stop_error') or (current.get('state') == 'stopped' and not self.pane(pane['name'])):
                break
            time.sleep(0.25)
        last = json.loads(record.read_text())
        self.assertIsNone(self.pane(pane['name']), last)
        self.assertEqual(last['pane_id'], pane['id'])
        self.assertEqual(last['state'], 'stopped')
        self.assertEqual(last['stop_reason'], 'idle: no new pane output for 1 minute')

    def test_27_callback_preserves_worker_restrictions(self):
        self.start_base()
        owner = self.pane('sample-master')
        started = self.worker(owner=owner['name'])
        self.assertEqual(started.returncode, 0, self.out(started))
        worker = self.pane('sample-web-executor')
        inherited = dict(self.env, SESSION_WORKSPACE_CONFIG=str(self.path),
                         SESSION_WORKSPACE_PANE_NAME=owner['name'], TMUX_PANE=owner['id'],
                         SESSION_CHAT_PANE_NAME=owner['name'], KNOWLEDGE_PANE_NAME=owner['name'])
        stop_env = runpy.run_path(str(HERE / 'idle-watch.py'))['stop_env']
        with patch.dict(os.environ, inherited, clear=True):
            callback = stop_env(worker['name'], worker['id'], 'idle')
        self.assertNotIn('SESSION_CHAT_PANE_NAME', callback)
        self.assertNotIn('KNOWLEDGE_PANE_NAME', callback)
        self.assertEqual(callback['TMUX_PANE'], worker['id'])
        self.assertEqual(callback['SESSION_WORKSPACE_PANE_NAME'], worker['name'])
        stop = ('workspace-stop', 'development', '--pane', worker['name'], '--confirmed',
                '--expect-pane-id', worker['id'])
        refused = self.script(*stop, env=callback)
        self.assertEqual(refused.returncode, 1, self.out(refused))
        self.assertIn('worker pane %s may not stop panes' % worker['name'], refused.stderr)
        self.assertEqual(self.pane(worker['name'])['id'], worker['id'])
        allowed = self.script(*stop, caller=owner['name'], tmux_pane=owner['id'])
        self.assertEqual(allowed.returncode, 0, self.out(allowed))
        self.assertIsNone(self.pane(worker['name']))

    def test_28_status_reads_a_single_pane_run_record(self):
        record = self.state / 'session-workspace/sample/panes/sample-web-server.json'
        record.parent.mkdir(parents=True)
        stopped = {'at': '2026-01-15T12:30:00Z', 'reason': 'idle'}
        valid = json.dumps({'stopped_at': stopped['at'], 'stop_reason': stopped['reason']})
        for contents, expected in ((None, None), ('  \n', None), ('{}\n{}', None), (valid, stopped)):
            with self.subTest(contents=contents):
                if contents is not None:
                    record.write_text(contents)
                result = self.script('workspace-status', 'web-services', '--json')
                self.assertEqual(result.returncode, 0, self.out(result))
                self.assertEqual(result.stderr, '')
                row, = json.loads(result.stdout)
                self.assertEqual(row['pane'], 'sample-web-server')
                self.assertEqual(row['last_stop'], expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
