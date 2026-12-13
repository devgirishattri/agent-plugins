#!/usr/bin/env python3
"""Schema-6 peer orchestrators: engine lifecycle (instances.json, start/stop of
orchestrator copies and workers, show/hide, ownership, stale records).

Everything runs on a private tmux server (tmux_sandbox.py: every tmux call
pinned to one -S socket under /tmp/swtmux-*), with a
stand-in `codex` that only draws an input line, and a temporary XDG_STATE_HOME
and HOME. The engine scripts are driven as subprocesses, so no test depends on
the policy hook. Synthetic data only; no paid calls, real agents or user stores.
"""
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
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
printf '\033[2J\033[Hstand-in agent\n\n› \n'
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

    def test_default_reviewer(self):
        self.cfg = {'project': 'x'}
        self.write()
        env = dict(self.env, SESSION_WORKSPACE_CONFIG=str(self.path), SESSION_WORKSPACE_ROLE='reviewer',
                   SESSION_WORKSPACE_PANE_NAME='x-main-reviewer-abcdef', SESSION_WORKSPACE_HARNESS_MODE='')
        def read(**overrides):
            r = subprocess.run(['python3', str(HERE / 'harness-policy.py'), '--decision-json'],
                               env=dict(env, **overrides), input=json.dumps({'tool_name': 'Read',
                               'tool_input': {'file_path': str(self.root.parent / 'elsewhere.txt')}}),
                               text=True, capture_output=True, check=True)
            return json.loads(r.stdout)['decision']
        self.assertNotEqual(read(), 'deny')
        self.assertEqual(read(SESSION_WORKSPACE_HARNESS_MODE='enforce'), 'deny')
        self.path.write_text(json.dumps({'project': 'x', 'repos': None}))
        self.assertEqual(read(), 'deny')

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
        self.assertEqual(self.sessions(), ['x-development'])
        flags = ('--environment', 'web', '--services')
        r = self.script('workspace', 'start', *flags)
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), ['x-development', 'x-web-services'])
        self.start_copy()
        r = self.script('workspace', 'stop', 'development-2', '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual({p['name'] for p in self.panes()},
                         {'x-orchestrator', 'x-service-web', 'x-service-second'})
        r = self.script('workspace', 'stop', *flags, '--confirmed')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.sessions(), ['x-development'])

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
        master = 'x-orchestrator'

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
        r = self.script('workspace-start', '--model', 'test', '--no-attach')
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
        self.assertEqual([p['name'] for p in self.panes()], ['x-orchestrator'])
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
            return self.script(*start, '--model', model, caller='x-orchestrator')

        models = ['build-a', 'build-b']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(launch, models))
        self.assertEqual(sorted(r.returncode for r in results), [0, 1], [self.out(r) for r in results])
        winner = next(i for i, r in enumerate(results) if r.returncode == 0)
        self.assertIn('already has different launch settings', results[1 - winner].stderr)
        worker, = self.plan()['workers']
        self.assertEqual(worker['model'], models[winner])
        original = self.pane(worker['name'])['id']
        r = self.script(*start, '--model', models[winner], caller='x-orchestrator')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.pane(worker['name'])['id'], original)

    def test_selection_record_validation(self):
        state = self.state / 'session-workspace/x/instances.json'
        state.parent.mkdir(parents=True, exist_ok=True)
        worker = dict(checkout='web', role='reviewer', label='a', owner='x-orchestrator', visible=False)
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

    def test_reviewer_guidance_is_advisory(self):
        self.managed()
        self.reviewed()
        self.cfg['defaults'] = {'reviewer': {'model': 'review-v1', 'effort': 'high'}}
        self.write()
        env = dict(self.env, SESSION_WORKSPACE_CONFIG=str(self.path), SESSION_WORKSPACE_ROLE='reviewer',
                   SESSION_WORKSPACE_PANE_NAME='x-web-reviewer-abcdef', SESSION_WORKSPACE_HARNESS_MODE='')
        # Inspect decisions only. Neither the read nor the edit is executed.
        for tool in ('Read', 'Edit'):
            payload = dict(tool_name=tool, tool_input={'file_path': str(self.root.parent / 'elsewhere.txt')})
            def decide(e):
                r = subprocess.run(['python3', str(HERE / 'harness-policy.py'), '--decision-json'],
                                   env=e, input=json.dumps(payload), text=True, capture_output=True, check=True)
                return json.loads(r.stdout)['decision']
            self.assertNotEqual(decide(env), 'deny')
            self.assertEqual(decide(dict(env, SESSION_WORKSPACE_HARNESS_MODE='enforce')), 'deny')

    def test_compact_hook_skips_strict_runtime(self):
        self.managed()
        self.reviewed()
        self.cfg['defaults'] = {'orchestrator': {'model': 'lead-v1'}}
        self.write()
        # A failing stand-in detects an unexpected policy invocation.
        standin = self.root / 'bin/python3'
        standin.write_text('#!/bin/sh\nexit 42\n')
        standin.chmod(0o700)
        env = dict(self.env, SESSION_WORKSPACE_CONFIG=str(self.path), SESSION_WORKSPACE_ROLE='reviewer',
                   SESSION_WORKSPACE_PANE_NAME='x-web-reviewer-abcdef', SESSION_WORKSPACE_HARNESS_MODE='')

        def hook(**overrides):
            return subprocess.run(['bash', str(HERE / 'harness-hook.sh')], input='{}',
                                  text=True, capture_output=True, env=dict(env, **overrides)).returncode

        self.assertEqual(hook(), 0)
        self.path.write_text(json.dumps({'project': 'x'}))
        self.assertEqual(hook(), 0)
        self.assertEqual(hook(SESSION_WORKSPACE_HARNESS_MODE='enforce'), 42)
        for invalid in ({'project': 'x', 'repos': None}, {'project': ''}, {'project': 'x', 'mode': 'compact'}):
            self.path.write_text(json.dumps(invalid))
            self.assertEqual(hook(), 42)
        self.write()
        self.path.write_text(json.dumps(dict(self.cfg, schema_version=6, harness={'enabled': True})))
        self.assertEqual(hook(), 42)
        self.path.write_text('{')
        self.assertEqual(hook(), 42)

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
        master = 'x-orchestrator'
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
        self.assertIsNotNone(self.pane('x-orchestrator'))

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

    def test_explicit_label_and_cross_owner(self):
        for target in ('development', 'development-2'):
            r = self.script('workspace-start', target, '--no-attach')
            self.assertEqual(r.returncode, 0, self.out(r))
        for caller in ('x-orchestrator-2', 'x-orchestrator'):
            r = self.worker(label='fixed', caller=caller)
            self.assertEqual(r.returncode, 0, self.out(r))
        workers = self.plan()['workers']
        self.assertEqual([(w['name'], w['owner']) for w in workers], [('x-web-executor-fixed', 'x-orchestrator-2')])
        r = self.script('workspace-stop', '--worker', 'x-web-executor-fixed', caller='x-orchestrator')
        self.assertEqual(r.returncode, 0, self.out(r))
        self.assertEqual(self.plan()['workers'], [])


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
            self.assertEqual(sent[6], message)
            uid, delivery = sent[1], sent[5]
            self.assertRegex(uid, r'^[0-9a-f]{16}$')
            if delivery == 'live':
                self.assertEqual(result.returncode, 0, self.out(result))
                screen = self.tmux('capture-pane', '-p', '-J', '-t', self.pane(name)['id'])
                self.assertIn('id:%s' % uid, screen)
                self.assertIn(message, screen)
            else:
                self.assertIn(delivery, ('queued', 'unsubmitted'), sent)
                self.assertEqual(result.returncode, 4 if delivery == 'unsubmitted' else 0, self.out(result))
                queue = (messages / 'queue' / (name + '.tsv')).read_text().splitlines()
                self.assertTrue(any(row.split('\t')[:3] == [uid, 'send', 'sample-master']
                                    and row.split('\t')[-1] == message for row in queue), queue)
            deliveries.append(delivery)
        self.assertEqual(deliveries[0], deliveries[1], deliveries)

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
        msg = 'harness identity %s is not a pane of this workspace; nothing was changed'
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
