#!/usr/bin/env python3
"""Synthetic v5 regressions; no paid calls, real agent launches or user stores."""
import copy
import io
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(os.environ.get('WORKSPACE_TEST_SCRIPTS', Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tmux_sandbox  # noqa: E402  (test infrastructure, always from this directory)
ENV = {k: v for k, v in os.environ.items() if not k.startswith(('SESSION_', 'KNOWLEDGE_')) and k not in ('TMUX', 'TMUX_PANE')}
# Every default run is pinned to a private tmux server and a decoy HOME, so no
# test here reads or writes the user's server or its tmux-resurrect saves.
# Allocated by the test run only (setUpModule), never on import: other suites
# import this module for its config() helper alone.
DEFAULT_BOX = None


def setUpModule():
    global DEFAULT_BOX, ENV
    if tmux_sandbox.real_tmux():
        DEFAULT_BOX = tmux_sandbox.Sandbox()
        ENV = DEFAULT_BOX.env(ENV)


def tearDownModule():
    if DEFAULT_BOX:
        DEFAULT_BOX.teardown()


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def config():
    cfg = json.loads((HERE / 'fixtures/valid/orchestration-v4.json').read_text())
    cfg['schema_version'] = 5
    cfg['roles']['service'] = {'runtime': 'shell'}
    cfg['roles']['master']['grants'] = ['messages', 'scheduler', 'contexts']
    cfg['sessions'] = [{'id': 'control', 'name': 'test-control', 'panes': [{'name': 'root', 'role': 'master', 'cwd': '.'}]}]
    cfg['environments'] = []
    cfg['orchestration']['targets'] = []
    cfg['behavior']['default_start_target'] = 'control'
    for name, cwd in [('web', 'component-a'), ('vue3', 'component-b')]:
        cfg['sessions'] += [dict(id='dev-'+name, name='test-dev-'+name, panes=[
            dict(name=name+'-master', role='master', cwd='control-'+name),
            dict(name=name+'-executor', role='executor', cwd=cwd),
            dict(name=name+'-reviewer', role='reviewer', cwd=cwd)]),
            dict(id='service-'+name, name='test-service-'+name, panes=[dict(name=name+'-server', role='service', cwd=cwd, command=['sleep', '600'])])]
        cfg['environments'].append(dict(id=name, cwd=cwd, development=['dev-'+name], services=['service-'+name], orchestrator=name+'-master'))
        cfg['orchestration']['targets'].append(dict(id=name, cwd=cwd, remote='origin', work_branch='main', release_branch='production', deploy={'strategy':'merge-no-ff-v1'}))
    return cfg


class Environments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='wv5-', dir='/tmp')
        self.root = Path(self.tmp.name).resolve()
        for d in ['component-a', 'component-b', 'control-web', 'control-vue3', '.agent-workspace', '.tmp/scheduler/tasks', '.tmp/messages']:
            (self.root/d).mkdir(parents=True)
        self.cfg = config()
        self.path = self.root/'.agent-workspace/workspace.json'
        self.write()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self):
        self.path.write_text(json.dumps(self.cfg))

    def run_script(self, name, *args, env=None):
        return subprocess.run(['bash', str(HERE/(name+'.sh')), *args, '--config', str(self.path)], env=env or ENV, capture_output=True, text=True, timeout=40)

    def plan(self):
        r = self.run_script('workspace-plan', '--json')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)


    def test_plan_and_custom_names(self):
        p = self.plan()
        self.assertEqual(len(p['sessions']), 5)
        self.assertEqual(p['orchestration']['targets'][1]['orchestrator'], 'vue3-master')
        r = self.run_script('workspace', 'plan', '--environment', 'vue3', '--services', '--json')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([s['id'] for s in json.loads(r.stdout)['sessions']], ['service-vue3'])
        self.assertEqual(len(json.loads(r.stdout)['orchestration']['targets']), 2)


    def shared_root(self):
        # Read test data from this test file, even when testing the original engine.
        self.cfg = json.loads((Path(__file__).resolve().parent / 'fixtures/valid/shared-root-orchestrators-v5.json').read_text())
        self.write()

    def test_shared_root_plan_and_runtime(self):
        self.shared_root()
        self.assertEqual(self.run_script('validate-config').returncode, 0)
        for eid, ids, runtime in [('web', ['development', 'services'], 'claude'), ('vue3', ['vue3-development', 'vue3-services'], 'codex')]:
            result = self.run_script('workspace', 'plan', '--environment', eid, '--json')
            self.assertEqual(result.returncode, 0, result.stderr)
            plan = json.loads(result.stdout)
            self.assertEqual([s['id'] for s in plan['sessions']], ids)
            self.assertEqual(plan['sessions'][0]['panes'][0]['runtime']['name'], runtime)
            self.assertEqual(plan['sessions'][0]['panes'][0]['scope']['environment'], eid)
        plan = self.plan()
        self.assertEqual(plan['sessions'][2]['panes'][2]['runtime']['name'], 'claude')
        self.cfg['sessions'][0]['panes'][0].pop('runtime')
        self.write()
        self.assertEqual(self.plan()['sessions'][0]['panes'][0]['runtime']['name'], 'codex')


    def test_shared_root_start_and_selection(self):
        self.shared_root()
        # Start the exact topology on a private tmux server, suppressing external
        # agents/services. Runtime argv and browser commands are covered separately.
        box = tmux_sandbox.Sandbox(agent_stubs=True)
        env = box.env(dict(ENV, XDG_STATE_HOME=str(self.root/'state'), SESSION_WORKSPACE_STOP_GRACE_SECONDS='0'))
        try:
            for eid in ['web', 'vue3']:
                result = self.run_script('workspace', 'start', '--environment', eid, '--no-agents', '--no-services', '--no-attach', env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            def panes():
                return subprocess.check_output(['tmux', 'list-panes', '-t', '=shared-root-development', '-F', '#{pane_id}:#{pane_pid}'], env=env, text=True)
            before = panes()
            result = self.run_script('workspace', 'stop', '--environment', 'vue3', '--confirmed', env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(panes(), before)
        finally:
            box.teardown()

    def test_shared_root_guards_and_argv(self):
        self.shared_root()
        # Use the same guard shape as existing v3 fixtures.
        guards = json.loads((HERE/'fixtures/valid/harness-v3.json').read_text())['harness']['guards']
        self.cfg['harness']['guards'] = guards
        self.write()
        for name, runtime in [('sample-master','claude'), ('sample-vue3-master','codex'), ('sample-vue3-reviewer','claude')]:
            result = self.run_script('adapters', 'agent-argv', '--pane', name)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split("\0")[0], runtime)

    def test_shared_root_health(self):
        self.shared_root()
        self.cfg['harness']['guards']['workspace_health'] = {'warn_root_dirty': True}
        self.write()
        (self.root/'.git').mkdir()
        plan = self.plan()
        health = module('health_v5', os.environ.get('WORKSPACE_TEST_GUARD_HEALTH', 'guard-health.py'))
        def run(argv, **kwargs):
            if argv[0] == 'bash':
                return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(plan))
            return subprocess.CompletedProcess(argv, 0, stdout=' M notes.md\n')
        for name in ['sample-master', 'sample-vue3-master', 'sample-vue3-reviewer']:
            env = dict(ENV, SESSION_WORKSPACE_CONFIG=str(self.path), SESSION_WORKSPACE_PANE_NAME=name,
                       SESSION_WORKSPACE_GUARDS_JSON=json.dumps(plan['harness']['guards']))
            output = io.StringIO()
            with patch.dict(os.environ, env, clear=True), patch.object(health, 'run', side_effect=run), patch.object(sys, 'stdin', io.StringIO()), patch.object(sys, 'stdout', output):
                self.assertEqual(health.main([]), 0)
            self.assertEqual('uncommitted path' in output.getvalue(), name != 'sample-vue3-reviewer')
        # Existing control-directory coordinators remain silent.
        self.cfg['sessions'][0]['panes'][0]['cwd'] = 'control-web'
        self.write(); plan = self.plan()
        env['SESSION_WORKSPACE_PANE_NAME'] = 'sample-master'
        output = io.StringIO()
        with patch.dict(os.environ, env, clear=True), patch.object(health, 'run', side_effect=run), patch.object(sys, 'stdin', io.StringIO()), patch.object(sys, 'stdout', output):
            self.assertEqual(health.main([]), 0)
        self.assertEqual(output.getvalue(), '')

    def test_shared_root_browser_migration(self):
        self.shared_root()
        # A dedicated HOME ensures doctor cannot inspect the user's browser data.
        home = self.root/'home with space'
        home.mkdir()
        env = dict(ENV, HOME=str(home), XDG_STATE_HOME=str(home/'state'), XDG_CONFIG_HOME=str(home/'config'), XDG_CACHE_HOME=str(home/'cache'))
        result = self.run_script('workspace-plan', '--json', env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        profile = Path(json.loads(result.stdout)['browsers'][0]['profile_dir'])
        legacy = profile.parent.parent
        result = self.run_script('workspace-doctor', '--json', env=env)
        self.assertNotIn('profile_migration', result.stdout)
        legacy.mkdir(parents=True)
        result = self.run_script('workspace-doctor', '--json', env=env)
        self.assertIn('browser.services.profile_migration', result.stdout)
        self.assertIn('rsync -a --exclude=/sessions/', result.stdout)
        self.assertFalse(profile.exists())  # doctor never copies or creates it
        profile.mkdir(parents=True)
        result = self.run_script('workspace-doctor', '--json', env=env)
        self.assertNotIn('browser.services.profile_migration', result.stdout)

    def test_shared_root_invalid_controls(self):
        self.shared_root()
        self.plan()
        original = copy.deepcopy(self.cfg)
        for mutate, message in [
            (lambda c: c['sessions'][0]['panes'][0].update(runtime='missing'), 'unknown runtime'),
            (lambda c: c['sessions'][0]['panes'][1].update(runtime='shell'), 'shell runtime'),
            (lambda c: c['sessions'][1]['panes'][2].update(runtime='claude'), 'shell panes'),
            (lambda c: c['sessions'][0]['panes'][0].update(cwd='component-a'), 'overlap repositories'),
            (lambda c: (c['environments'][0].pop('orchestrator'), c['sessions'][0]['panes'].pop(0)), 'workers require'),
            (lambda c: c['environments'][1].update(orchestrator='sample-master'), 'unique pane'),
            (lambda c: c['sessions'][1]['panes'][0].update(command=['sleep','1']), 'cwd escapes'),
        ]:
            self.cfg = copy.deepcopy(original); mutate(self.cfg); self.write()
            result = self.run_script('validate-config')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stdout + result.stderr)

    def test_missing_structure_diagnostics(self):
        base = json.loads((HERE/'fixtures/valid/project-d.json').read_text())
        for version in range(1, 6):
            self.cfg = copy.deepcopy(base)
            self.cfg['schema_version'] = version
            self.write()
            self.plan()  # Valid control for every schema version.
            for missing, message in [('sessions', 'missing required key in top-level: sessions'), ('panes', 'missing required key in sessions.development: panes')]:
                with self.subTest(version=version, missing=missing):
                    self.cfg = copy.deepcopy(base)
                    self.cfg['schema_version'] = version
                    if missing == 'sessions':
                        del self.cfg['sessions']
                    else:
                        del self.cfg['sessions'][0]['panes']
                    self.write()
                    result = self.run_script('workspace-plan', '--json')
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                    self.assertNotIn('structural validation crashed', result.stderr)

    def test_browser_runtime_in_development(self):
        self.shared_root()
        browser = self.cfg['sessions'][1]['panes'].pop()
        self.cfg['sessions'][0]['panes'].append(browser)
        self.cfg['browsers'][0]['session_id'] = 'development'
        self.write(); self.plan()  # Shell browser is valid outside services.
        browser['runtime'] = 'claude'
        self.write()
        result = self.run_script('validate-config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('browser pane must be a nonoptional service shell', result.stderr)

    def test_bad_bindings(self):
        self.plan()  # valid positive control
        original = copy.deepcopy(self.cfg)
        for mutate in [
            lambda c: c['environments'][1].update(id='web'),
            lambda c: c['environments'][1].update(services=['service-web']),
            lambda c: c['environments'][1].update(cwd='../outside'),
            lambda c: c['sessions'][1]['panes'][0].update(cwd='component-a'),
            lambda c: c['sessions'][1]['panes'][1].update(cwd='component-b'),
            lambda c: c['behavior'].update(stop_scope='all'),
            lambda c: c['environments'][0].update(unchecked=True),
        ]:
            self.cfg = copy.deepcopy(original)
            mutate(self.cfg)
            self.write()
            self.assertNotEqual(self.run_script('workspace-plan','--json').returncode, 0, self.cfg)

    def test_symlink_overlap_rejected(self):
        self.plan()
        (self.root/'alias').symlink_to(self.root/'component-a',target_is_directory=True)
        self.cfg['environments'][1]['cwd']='alias'
        self.write()
        self.assertNotEqual(self.run_script('workspace-plan','--json').returncode,0)

    def add_lane(self, name, orchestrator=True):
        cwd = 'component-' + name
        (self.root/cwd).mkdir()
        panes = [dict(name=name+'-executor', role='executor', cwd=cwd), dict(name=name+'-reviewer', role='reviewer', cwd=cwd)]
        lane = dict(id=name, cwd=cwd, development=['dev-'+name], services=[])
        if orchestrator:
            (self.root/('control-'+name)).mkdir()
            panes.insert(0, dict(name=name+'-master', role='master', cwd='control-'+name))
            lane['orchestrator'] = name+'-master'
        self.cfg['sessions'].append(dict(id='dev-'+name, name='test-dev-'+name, panes=panes))
        self.cfg['environments'].append(lane)
        self.cfg['orchestration']['targets'].append(dict(id=name, cwd=cwd, remote='origin', work_branch='main', release_branch='production', deploy={'strategy':'merge-no-ff-v1'}))
        self.write()

    def test_scope_pin_survives_other_lanes(self):
        plan = self.plan()
        pins = {p['name']: (p['scope'], p['scope_identity']) for s in plan['sessions'] for p in s['panes'] if p.get('scope')}
        self.assertEqual(pins['web-master'][1], {'environment': 'web', 'root_orchestrator': 'root', 'own': self.cfg['environments'][0]})
        self.assertEqual(pins['root'][1], {'environment': None, 'root_orchestrator': 'root', 'direct': []})
        def identities():
            return {p['name']: p['scope_identity'] for session in self.plan()['sessions']
                    for p in session['panes'] if p.get('scope')}
        self.add_lane('c')
        grown = identities()
        for name, (_, identity) in pins.items():
            self.assertEqual(grown[name], identity, name)
        self.add_lane('d', orchestrator=False)
        direct = identities()
        self.assertNotEqual(direct['root'], grown['root'])
        self.assertEqual(direct['web-master'], grown['web-master'])
        self.cfg['environments'][0]['services'] = []
        self.write()
        changed = identities()
        for name in ['web-master', 'web-executor']:
            self.assertNotEqual(changed[name], direct[name], name)
        self.assertEqual(changed['vue3-reviewer'], direct['vue3-reviewer'])

    def git(self, *args, cwd=None):
        result = subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
                                cwd=cwd or self.root, env=ENV, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def set_branches(self, *branches):
        for env, target, branch in zip(self.cfg['environments'], self.cfg['orchestration']['targets'], branches):
            env['branch'] = target['work_branch'] = branch
        self.write()

    def make_lanes(self):
        """component-a and component-b as linked worktrees of app/ on lane-a and lane-b."""
        app = self.root/'app'
        app.mkdir()
        (app/'README.md').write_text('main\n')
        self.git('init', '-q', '-b', 'main', cwd=app)
        self.git('add', 'README.md', cwd=app)
        self.git('commit', '-q', '-m', 'init', cwd=app)
        for lane, cwd in [('a', 'component-a'), ('b', 'component-b')]:
            self.git('worktree', 'add', '-q', '-b', 'lane-'+lane, str(self.root/cwd), cwd=app)
        self.set_branches('lane-a', 'lane-b')
        return app

    def test_lane_branch_validation(self):
        app = self.root/'app'
        app.mkdir()
        self.git('init', '-q', '-b', 'main', cwd=app)
        self.git('commit', '-q', '--allow-empty', '-m', 'init', cwd=app)
        for lane, cwd in [('a', 'component-a'), ('b', 'component-b')]:
            self.git('worktree', 'add', '-q', '-b', 'lane-'+lane, str(self.root/cwd), cwd=app)
        def error(*branches, mutate=None):
            for env in self.cfg['environments']:
                env.pop('branch', None)
            self.set_branches(*branches)
            if mutate:
                mutate(self.cfg)
                self.write()
            result = self.run_script('workspace-plan', '--json')
            return result.returncode, result.stderr
        code, err = error()
        self.assertNotEqual(code, 0)
        self.assertIn('environments that share a git repository must each declare branch', err)
        self.assertIn('must each declare branch', error('lane-a')[1])
        self.assertIn('environment branches must be unique', error('lane-a', 'lane-a')[1])
        for bad in ['HEAD', '../x', 'a..b', 'x/.hidden', 'x.lock', 'x/', '-x', 'a b']:
            self.assertIn('safe literal branch name', error(bad, 'lane-b')[1], bad)
        def other_work(cfg):
            cfg['orchestration']['targets'][0]['work_branch'] = 'main'
        self.assertIn('must use it as work_branch', error('lane-a', 'lane-b', mutate=other_work)[1])
        self.assertEqual(error('lane-a', 'lane-b')[0], 0)
        self.assertEqual(self.plan()['sessions'][1]['panes'][1]['scope_identity']['own']['branch'], 'lane-a')

    def test_plain_checkouts_need_no_branch(self):
        for cwd in ['component-a', 'component-b']:
            self.git('init', '-q', '-b', 'main', cwd=self.root/cwd)
        self.plan()

    def test_worker_names_from_labels(self):
        # Unnamed workers are named <project>-<environment>-<role>[-<label>];
        # the label is the coordinator's, the names are the engine's.
        state = self.root/'state'
        env = dict(ENV, XDG_STATE_HOME=str(state))
        for session in self.cfg['sessions']:
            if session['id'] == 'dev-web':
                for pane in session['panes']:
                    if pane['role'] in ('executor', 'reviewer'):
                        del pane['name']
        self.write()
        def label(*args):
            return self.run_script('workspace-label', *args, '--json', env=env)
        def names():
            r = self.run_script('workspace-plan', '--json', env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return [p['name'] for s in json.loads(r.stdout)['sessions'] if s['id'] == 'dev-web' for p in s['panes']]
        self.assertEqual(names(), ['web-master', 'harness-sample-web-executor', 'harness-sample-web-reviewer'])
        r = label('web')
        self.assertEqual(json.loads(r.stdout), {'environment': 'web', 'label': None, 'changed': False,
                                                'workers': ['harness-sample-web-executor', 'harness-sample-web-reviewer']})
        r = label('web', 'auth')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)['workers'], ['harness-sample-web-executor-auth', 'harness-sample-web-reviewer-auth'])
        self.assertEqual(json.loads((state/'session-workspace/harness-sample/labels.json').read_text()), {'web': 'auth'})
        self.assertEqual(names(), ['web-master', 'harness-sample-web-executor-auth', 'harness-sample-web-reviewer-auth'])
        for bad in ['Auth', 'a_b', 'x' * 25, 'a.b']:
            r = label('web', bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn('label is 1-24 characters', r.stderr)
        r = label('vue3', 'x')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('worker names are written in the config', r.stderr)
        # A label whose names collide with a configured pane is refused, and
        # the stored label is kept.
        self.cfg['sessions'][3]['panes'][1]['name'] = 'harness-sample-web-executor-pay'
        self.write()
        r = label('web', 'pay')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('does not accept', r.stderr)
        self.assertEqual(json.loads((state/'session-workspace/harness-sample/labels.json').read_text()), {'web': 'auth'})
        # A running worker keeps its label.
        box = tmux_sandbox.Sandbox()
        tenv = box.env(env)
        try:
            subprocess.run(['tmux', 'new-session', '-d', '-s', 'lbl'], env=tenv, check=True)
            for option, value in [('@session_workspace_project', 'harness-sample'), ('@session_workspace_pane', 'harness-sample-web-reviewer-auth')]:
                subprocess.run(['tmux', 'set-option', '-p', '-t', 'lbl', option, value], env=tenv, check=True)
            # Even a minimal headless client must see the running worker.
            # tmux may rewrite tab-separated fields as underscores in C.
            for client in (dict(tenv, LC_ALL='C', LANG='C'), tenv):
                r = self.run_script('workspace-label', 'web', 'billing', env=client)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('worker harness-sample-web-reviewer-auth is running', r.stderr)
            # Without an answer to list-panes it may be running. The controls are
            # the refusal above and the change below, where no server runs.
            shim = self.root/'shim'
            shim.mkdir()
            real = shutil.which('tmux', path=tenv['PATH'])
            (shim/'tmux').write_text('#!/bin/sh\nfor a; do [ "$a" != list-panes ] || exit 1; done\nexec "%s" "$@"\n' % real)
            (shim/'tmux').chmod(0o755)
            r = self.run_script('workspace-label', 'web', 'billing', env=dict(tenv, PATH=str(shim) + os.pathsep + tenv['PATH']))
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn('tmux did not answer', r.stderr)
            # In a long list too, although grep stops reading at the first match.
            (shim/'tmux').write_text('#!/bin/sh\nfor a; do [ "$a" != list-panes ] || { "%s" "$@" | awk \'{ for (i = 0; i < 40000; i++) print }\'; exit; }; done\nexec "%s" "$@"\n' % (real, real))
            r = self.run_script('workspace-label', 'web', 'billing', env=dict(tenv, PATH=str(shim) + os.pathsep + tenv['PATH']))
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn('worker harness-sample-web-reviewer-auth is running', r.stderr)
            self.assertEqual(json.loads((state/'session-workspace/harness-sample/labels.json').read_text()), {'web': 'auth'})
        finally:
            box.teardown()
        r = label('web', '--clear')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(names(), ['web-master', 'harness-sample-web-executor', 'harness-sample-web-reviewer'])
        label('web', 'auth')

    def add_shared_services(self):
        self.cfg['sessions'].append(dict(id='shared', name='test-shared', panes=[
            dict(name='db', role='service', cwd='.', command=['sleep', '600']),
            dict(name='mail', role='service', cwd='.', command=['sleep', '600'])]))
        self.cfg['environments'][0]['shared_sessions'] = ['shared']
        self.write()

    def test_shared_sessions_validation(self):
        self.add_shared_services()
        plan = self.plan()
        self.assertEqual(plan['environments'][0]['shared_sessions'], ['shared'])
        web = next(p for s in plan['sessions'] for p in s['panes'] if p['name'] == 'web-master')
        self.assertEqual(web['scope_identity']['own']['shared_sessions'], ['shared'])
        original = copy.deepcopy(self.cfg)
        for mutate, message in [
            (lambda c: c['environments'][0].update(shared_sessions=['service-vue3']), 'no environment owns'),
            (lambda c: c['environments'][0].update(shared_sessions=['service-web']), 'no environment owns'),
            (lambda c: c['environments'][0].update(shared_sessions=['missing']), 'no environment owns'),
            (lambda c: c['environments'][0].update(shared_sessions=['control']), 'only service shell panes'),
            (lambda c: c['environments'][0].update(shared_sessions=['shared', 'shared']), 'unique session ids'),
            (lambda c: c['environments'][0].update(shared_sessions='shared'), 'unique session ids'),
            (lambda c: c['sessions'][-1]['panes'][0].update(runtime='claude'), 'only service shell panes'),
        ]:
            self.cfg = copy.deepcopy(original)
            mutate(self.cfg)
            self.write()
            result = self.run_script('workspace-plan', '--json')
            self.assertNotEqual(result.returncode, 0, message)
            self.assertIn(message, result.stderr)
        self.cfg = copy.deepcopy(original)
        self.cfg['environments'][1]['shared_sessions'] = ['shared']
        self.write()
        self.plan()  # several environments may share one session
        self.add_lane('d', orchestrator=False)  # coordinated by the root
        self.cfg['environments'][-1]['shared_sessions'] = ['shared']
        self.write()
        result = self.run_script('workspace-plan', '--json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('shared_sessions requires an environment orchestrator', result.stderr)

    def test_browser_profiles(self):
        self.cfg['browsers']=[]
        for name,port in [('web',19222),('vue3',19223)]:
            s=next(s for s in self.cfg['sessions'] if s['id']=='service-'+name)
            s['panes'].append(dict(name=name+'-browser',role='service',cwd='component-a' if name=='web' else 'component-b'))
            self.cfg['browsers'].append(dict(session_id=s['id'],pane_name=name+'-browser',port=port,chrome_program='/bin/echo',mcp_package='chrome-devtools-mcp@0.20.0',mcp_server_name='browser-'+name))
        self.write();p=self.plan()
        self.assertNotEqual(p['browsers'][0]['profile_dir'],p['browsers'][1]['profile_dir'])
        for b in p['browsers']:
            pane=next(pane for s in p['sessions'] for pane in s['panes'] if pane['name']==b['pane_name'])
            self.assertIn('--user-data-dir='+b['profile_dir'],pane['command'])
        self.cfg['browsers'][1]['chrome_program']='/no-such-browser';self.write()
        checked=self.run_script('workspace-doctor','--json')
        self.assertIn('browser.service-vue3.program',checked.stdout)
        self.assertIn('/no-such-browser',checked.stdout)
        self.cfg['browsers'][1]['port']=19222;self.write()
        self.assertNotEqual(self.run_script('workspace-plan','--json').returncode,0)

    def removed_form_message(self, mutate):
        """Plan and validate must both reject a removed form with the migration message."""
        self.plan()
        validated=self.run_script('validate-config','--json')
        self.assertEqual(validated.returncode,0,validated.stderr+validated.stdout)
        mutate();self.write()
        for name in ['workspace-plan','validate-config']:
            r=self.run_script(name,'--json')
            self.assertNotEqual(r.returncode,0,name+' accepted a removed form')
            self.assertIn('removed in session-workspace 0.12.0',r.stdout+r.stderr,name)
        return self.run_script('workspace-plan','--json')

    def test_removed_integrations_rejected(self):
        r=self.removed_form_message(lambda:self.cfg.update(integrations={'jev':{'enabled':False}}))
        self.assertIn('integrations (Jev) was removed in session-workspace 0.12.0; delete it from the config',r.stdout+r.stderr)
        self.cfg.pop('integrations');self.write();self.plan()

    def test_removed_environment_jev_rejected(self):
        r=self.removed_form_message(lambda:self.cfg['environments'][0].update(jev=True))
        self.assertIn('environments[].jev was removed in session-workspace 0.12.0; delete it from the config',r.stdout+r.stderr)
        del self.cfg['environments'][0]['jev'];self.write();self.plan()

    def test_removed_integrations_pin_rejected(self):
        r=self.removed_form_message(lambda:self.cfg['stores'].setdefault('pin',[]).append('integrations'))
        self.assertIn('"integrations" in stores.pin was removed in session-workspace 0.12.0; delete it from the config',r.stdout+r.stderr)
        self.cfg['stores']['pin'].remove('integrations');self.write();self.plan()

    def test_service_port_owner_control(self):
        probe=module('port_owner_v5',os.environ.get('SERVICE_PORTS_TEST_MODULE','service-ports.py'))
        p=self.plan();s=p['sessions'][2];pane=s['panes'][0]
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            pane['port']=listener.getsockname()[1]
            owned=subprocess.CompletedProcess([],0,stdout=p['project']['id']+'\t'+pane['name']+'\t0\tshell\n')
            with patch.object(probe.subprocess,'run',return_value=owned):
                self.assertEqual(probe.preflight(p,s['id']),0)
            foreign=subprocess.CompletedProcess([],0,stdout='other-project\t'+pane['name']+'\t0\tshell\n')
            with patch.object(probe.subprocess,'run',return_value=foreign):
                self.assertEqual(probe.preflight(p,s['id']),1)

    def test_occupied_service_port(self):
        env=dict(ENV,XDG_STATE_HOME=str(self.root/'state'))
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            self.cfg['sessions'][2]['panes'][0]['port']=listener.getsockname()[1];self.write()
            self.plan()  # structural positive control: a unique configured port
            r=self.run_script('workspace-start','service-web','--no-attach',env=env)
            self.assertNotEqual(r.returncode,0)
            self.assertIn('service port occupied',r.stderr)
        probe=module('ports_v5','service-ports.py')
        self.assertFalse(probe.listening(self.cfg['sessions'][2]['panes'][0]['port']))

    def test_live_session_isolation(self):
        # Private tmux server. Never touch the inherited/default user server.
        box=tmux_sandbox.Sandbox(agent_stubs=True)
        env=box.env(dict(ENV,XDG_STATE_HOME=str(self.root/'state'),SESSION_WORKSPACE_STOP_GRACE_SECONDS='0'))
        try:
            for target in ['control','dev-web','service-web','dev-vue3','service-vue3']:
                r=self.run_script('workspace-start',target,'--no-agents','--no-attach',env=env)
                self.assertEqual(r.returncode,0,r.stderr+r.stdout)
            def panes(session):
                return subprocess.check_output(['tmux','list-panes','-t','='+session,'-F','#{pane_id}:#{pane_pid}'],env=env,text=True)
            before=(panes('test-control'),panes('test-dev-web'),panes('test-service-web'))
            r=self.run_script('workspace','restart','--environment','vue3','--services','--no-agents','--no-attach',env=env)
            self.assertEqual(r.returncode,0,r.stderr+r.stdout)
            self.assertEqual(before,(panes('test-control'),panes('test-dev-web'),panes('test-service-web')))
            r=self.run_script('workspace','stop','--environment','vue3','--confirmed',env=env)
            self.assertEqual(r.returncode,0,r.stderr+r.stdout)
            self.assertEqual(before,(panes('test-control'),panes('test-dev-web'),panes('test-service-web')))
        finally:
            box.teardown()


if __name__=='__main__':unittest.main(verbosity=2)
