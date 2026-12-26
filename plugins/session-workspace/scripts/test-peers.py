#!/usr/bin/env python3
"""Schema-6 peer orchestrators: config loading, validation and plan. Synthetic
data only; no paid calls, agent launches or user stores (every subprocess gets
its own XDG_STATE_HOME)."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(os.environ.get('WORKSPACE_TEST_SCRIPTS', Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tmux_sandbox  # noqa: E402  (test infrastructure, always from this directory)
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
ENV = {k: v for k, v in os.environ.items()
       if not k.startswith(('SESSION_', 'KNOWLEDGE_')) and k not in ('TMUX', 'TMUX_PANE', 'XDG_STATE_HOME')}
# Every default run is pinned to a private tmux server and a decoy HOME, so no
# test here reads or writes the user's server or its tmux-resurrect saves.
# Allocated by the test run only (setUpModule), never on import.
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


def peers_config():
    return json.loads((FIXTURES / 'valid/peers-v6.json').read_text())


def order(plan):
    return [(s['id'], [p['name'] for p in s['panes']]) for s in plan['sessions']]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='wp6-', dir='/tmp')
        self.root = Path(self.tmp.name).resolve()
        self.state = self.root / 'state'
        for d in ['component-a', 'component-b', '.agent-workspace', '.tmp/scheduler/tasks', '.tmp/messages', 'state']:
            (self.root / d).mkdir(parents=True)
        self.env = dict(ENV, XDG_STATE_HOME=str(self.state))
        self.cfg = peers_config()
        self.path = self.root / '.agent-workspace/workspace.json'
        self.write()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self):
        self.path.write_text(json.dumps(self.cfg))

    def run_script(self, name, *args, env=None, config=True):
        argv = ['bash', str(HERE / (name + '.sh')), *args]
        if config:
            argv += ['--config', str(self.path)]
        return subprocess.run(argv, env=env or self.env, capture_output=True, text=True, timeout=60)

    def plan(self, *args):
        r = self.run_script('workspace-plan', '--json', *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def validate(self):
        r = self.run_script('validate-config')
        return r.returncode, r.stdout + r.stderr

    def assert_valid(self):
        rc, out = self.validate()
        self.assertEqual(rc, 0, out)

    def instances_path(self):
        return self.state / 'session-workspace/sample/instances.json'

    def write_instances(self, data):
        path = self.instances_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))

    def exports(self, pane, env=None):
        r = subprocess.run(['bash', str(HERE / 'adapters.sh'), 'env-exports', '--config', str(self.path), '--pane', pane],
                           env=env or self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout


def worker(checkout, role, owner, label='', visible=False):
    return {'checkout': checkout, 'role': role, 'label': label, 'owner': owner, 'visible': visible}


FLEET = {
    'orchestrators': [{'index': 3}, {'index': 2}, {'index': 2}],
    'workers': [
        worker('web', 'executor', 'sample-master'),
        worker('web', 'reviewer', 'sample-master', visible=True),
        worker('vue3', 'executor', 'sample-master', 'v'),
        worker('web', 'executor', 'sample-master-2', 'b'),
        worker('web', 'reviewer', 'sample-master-2', 'b'),
        worker('vue3', 'reviewer', 'sample-master-3'),
    ],
}


class Peers(Base):
    # -- 2 -------------------------------------------------------------
    def test_fixture_validates_and_plans(self):
        self.assert_valid()
        plan = self.plan()
        self.assertEqual(plan['schema_version'], 6)
        self.assertEqual(plan['peers'], {'session': 'development', 'limits': {},
                                         'scheduler_store': str(self.root / '.tmp/scheduler')})
        self.assertEqual(plan['workers'], [])
        dev = plan['sessions'][0]
        self.assertEqual(dev['instance'], {'of': 'development', 'index': 1})
        self.assertNotIn('instance', plan['sessions'][1])
        pane = dev['panes'][0]
        self.assertEqual(pane['scope_identity'], {'environment': None, 'peer': 'sample-master'})
        self.assertIsInstance(pane['scope'], dict)
        self.assertEqual(pane['scope']['peer'], 'sample-master')
        self.assertEqual([e['id'] for e in pane['scope']['environments']], ['web', 'vue3'])
        self.assertIn('XDG_STATE_HOME', pane['env_names'])
        # A service pane keeps today's formula, without a root orchestrator.
        service = plan['sessions'][1]['panes'][0]
        self.assertEqual(service['scope_identity']['environment'], 'web')
        self.assertIsNone(service['scope_identity']['root_orchestrator'])
        self.cfg['peers']['limits'] = {'orchestrators': 2, 'workers_per_orchestrator': 3}
        self.write()
        self.assertEqual(self.plan()['peers']['limits'], {'orchestrators': 2, 'workers_per_orchestrator': 3})

    # -- 3 -------------------------------------------------------------
    def test_expansion(self):
        self.write_instances(dict(FLEET, version=1))
        self.assert_valid()
        plan = self.plan()
        self.assertEqual(order(plan), [
            ('development', ['sample-master', 'sample-web-executor', 'sample-web-reviewer', 'sample-vue3-executor-v']),
            ('development-2', ['sample-master-2', 'sample-web-executor-b', 'sample-web-reviewer-b']),
            ('development-3', ['sample-master-3', 'sample-vue3-reviewer']),
            ('web-services', ['sample-web-server']),
            ('vue3-services', ['sample-vue3-server'])])
        self.assertEqual([s['name'] for s in plan['sessions']][:3], ['sample-development', 'sample-development-2', 'sample-development-3'])
        self.assertEqual([s.get('instance') for s in plan['sessions']][:4], [
            {'of': 'development', 'index': 1}, {'of': 'development', 'index': 2}, {'of': 'development', 'index': 3}, None])
        panes = {p['name']: p for s in plan['sessions'] for p in s['panes']}
        w = panes['sample-web-reviewer']
        self.assertEqual((w['role'], w['launch'], w['cwd']), ('reviewer', 'on_demand', str(self.root / 'component-a')))
        self.assertEqual(w['worker'], worker('web', 'reviewer', 'sample-master', visible=True))
        self.assertEqual(panes['sample-vue3-executor-v']['cwd'], str(self.root / 'component-b'))
        self.assertEqual(panes['sample-master-2']['launch'], 'always')
        self.assertNotIn('worker', panes['sample-master'])
        self.assertEqual(panes['sample-master-3']['scope_identity'], {'environment': None, 'peer': 'sample-master-3'})
        self.assertEqual(panes['sample-web-executor-b']['scope_identity'], {
            'environment': 'web', 'owner': 'sample-master-2', 'own': plan['environments'][0]})
        self.assertEqual(plan['environments'][0]['development'], [])
        self.assertEqual([(x['name'], x['role'], x['checkout'], x['owner'], x['visible'], x['running'], x['session']) for x in plan['workers']], [
            ('sample-web-executor', 'executor', 'web', 'sample-master', False, None, 'development'),
            ('sample-web-reviewer', 'reviewer', 'web', 'sample-master', True, None, 'development'),
            ('sample-vue3-executor-v', 'executor', 'vue3', 'sample-master', False, None, 'development'),
            ('sample-web-executor-b', 'executor', 'web', 'sample-master-2', False, None, 'development-2'),
            ('sample-web-reviewer-b', 'reviewer', 'web', 'sample-master-2', False, None, 'development-2'),
            ('sample-vue3-reviewer', 'reviewer', 'vue3', 'sample-master-3', False, None, 'development-3')])
        # --running finds a worker in any window of its owner's tmux session: a
        # hidden worker lives in a window of its own.
        if shutil.which('tmux'):
            box = tmux_sandbox.Sandbox()
            env = box.env(self.env)
            try:
                running = json.loads(self.run_script('workspace-plan', '--json', '--running', env=env).stdout)
                self.assertEqual({x['running'] for x in running['workers']}, {False})
                subprocess.run(['tmux', 'new-session', '-d', '-s', 'sample-development-2', '-x', '120', '-y', '40'], env=env, check=True)
                subprocess.run(['tmux', 'new-window', '-d', '-t', 'sample-development-2:'], env=env, check=True)
                target = subprocess.run(['tmux', 'list-panes', '-s', '-t', 'sample-development-2', '-F', '#{window_index}.#{pane_index}'],
                                        env=env, capture_output=True, text=True, check=True).stdout.split()[-1]
                for option, value in [('@session_workspace_project', 'sample'), ('@session_workspace_pane', 'sample-web-executor-b'),
                                      ('@session_workspace_launched', '1')]:
                    subprocess.run(['tmux', 'set-option', '-p', '-t', 'sample-development-2:' + target, option, value], env=env, check=True)
                running = json.loads(self.run_script('workspace-plan', '--json', '--running', env=env).stdout)
                self.assertEqual({x['name']: x['running'] for x in running['workers']}, {
                    'sample-web-executor': False, 'sample-web-reviewer': False, 'sample-vue3-executor-v': False,
                    'sample-web-executor-b': True, 'sample-web-reviewer-b': False, 'sample-vue3-reviewer': False})
                one = json.loads(self.run_script('workspace-plan', 'development-2', '--json', '--running', env=env).stdout)
                self.assertEqual([x['name'] for x in one['workers']], ['sample-web-executor-b', 'sample-web-reviewer-b'])
            finally:
                box.teardown()
        text = self.run_script('workspace-plan').stdout
        self.assertIn('peers: session=development', text)
        self.assertIn('worker: checkout=web owner=sample-master shown', text)
        self.assertIn('worker: checkout=web owner=sample-master-2 hidden', text)

    def test_four_declarations_refused_before_now_validate(self):
        # One orchestrator with workers on several checkouts; two orchestrators
        # with workers on one checkout; two executor/reviewer pairs on one
        # checkout; and a second orchestrator session.
        self.write_instances({'orchestrators': [{'index': 2}], 'workers': [
            worker('web', 'executor', 'sample-master'), worker('web', 'reviewer', 'sample-master'),
            worker('vue3', 'executor', 'sample-master'), worker('vue3', 'reviewer', 'sample-master'),
            worker('web', 'executor', 'sample-master-2', 'two'), worker('web', 'reviewer', 'sample-master-2', 'two')]})
        self.assert_valid()
        plan = self.plan()
        self.assertEqual(len(plan['workers']), 6)
        # Two pairs on one checkout under one orchestrator.
        self.write_instances({'orchestrators': [], 'workers': [
            worker('web', 'executor', 'sample-master'), worker('web', 'reviewer', 'sample-master'),
            worker('web', 'executor', 'sample-master', 'two'), worker('web', 'reviewer', 'sample-master', 'two')]})
        self.assert_valid()

    # -- 4 -------------------------------------------------------------
    def snapshot(self):
        plan = self.plan()
        out = {}
        for s in plan['sessions']:
            for p in s['panes']:
                out[p['name']] = (json.dumps(p['scope_identity'], sort_keys=True), p['role'], p['cwd'],
                                  self.exports(p['name']))
        return out

    def test_no_drift_when_the_fleet_changes(self):
        self.write_instances(FLEET)
        before = self.snapshot()
        self.assertIn('sample-web-executor-b', before)
        grown = copy.deepcopy(FLEET)
        grown['orchestrators'].append({'index': 4})
        grown['workers'] += [worker('web', 'executor', 'sample-master-4'), worker('vue3', 'executor', 'sample-master', 'z')]
        self.write_instances(grown)
        after = self.snapshot()
        self.assertIn('sample-master-4', after)
        for name, values in before.items():
            self.assertEqual(after[name], values, name)
        shrunk = {'orchestrators': [{'index': 2}], 'workers': [w for w in FLEET['workers'] if w['owner'] != 'sample-master-3'][:3]
                  + [w for w in FLEET['workers'] if w['owner'] == 'sample-master-2'][:1]}
        self.write_instances(shrunk)
        after = self.snapshot()
        self.assertNotIn('sample-master-3', after)
        self.assertNotIn('sample-vue3-reviewer', after)
        for name, values in after.items():
            self.assertEqual(before[name], values, name)
        self.assertGreater(len(after), 6)
        # Control: a change to the checkout's own entry does change its
        # workers' pinned scope, and nobody else's.
        self.write_instances(FLEET)
        self.cfg['environments'][0]['executors'] = 'one'
        self.write()
        changed = self.snapshot()
        for name in ('sample-web-executor', 'sample-web-reviewer', 'sample-web-executor-b'):
            self.assertNotEqual(changed[name][0], before[name][0], name)
        for name in ('sample-master', 'sample-master-2', 'sample-vue3-executor-v', 'sample-vue3-reviewer'):
            self.assertEqual(changed[name][0], before[name][0], name)

    # -- 5 -------------------------------------------------------------
    def test_dropped_records(self):
        base = {'orchestrators': [{'index': 2}], 'workers': [worker('web', 'executor', 'sample-master-2')]}
        self.write_instances(base)
        reference = self.plan()
        self.assertEqual(len(reference['workers']), 1)
        good = worker('web', 'reviewer', 'sample-master-2')
        self.write_instances(dict(base, workers=base['workers'] + [good]))
        control = self.plan()
        self.assertNotEqual(control, reference)  # the control: a valid record does change the plan
        self.assertEqual(len(control['workers']), 2)
        bad_workers = {
            'bad label': worker('web', 'reviewer', 'sample-master-2', 'Bad Label'),
            'long label': worker('web', 'reviewer', 'sample-master-2', 'x' * 25),
            'unknown checkout': worker('nope', 'reviewer', 'sample-master-2'),
            'orchestrator role': worker('web', 'orchestrator', 'sample-master-2'),
            'unknown owner': worker('web', 'reviewer', 'ghost'),
            'a worker is not an owner': worker('web', 'reviewer', 'sample-web-executor'),
            'duplicate triple': worker('web', 'executor', 'sample-master-2'),
            'duplicate triple, other owner': worker('web', 'executor', 'sample-master'),
            'visible not boolean': dict(worker('web', 'reviewer', 'sample-master-2'), visible='yes'),
            'label not string': dict(worker('web', 'reviewer', 'sample-master-2'), label=3),
            'owner not string': dict(worker('web', 'reviewer', 'sample-master-2'), owner=['sample-master-2']),
            'missing label': {k: v for k, v in worker('web', 'reviewer', 'sample-master-2').items() if k != 'label'},
            'not an object': 'sample-web-reviewer',
        }
        for label, record in bad_workers.items():
            self.write_instances(dict(base, workers=base['workers'] + [record]))
            self.assert_valid()
            self.assertEqual(self.plan(), reference, label)
        for label, record in {'index as string': {'index': '3'}, 'index 1': {'index': 1}, 'index 1000': {'index': 1000},
                              'fractional index': {'index': 2.5}, 'no index': {}, 'not an object': 4}.items():
            self.write_instances(dict(base, orchestrators=base['orchestrators'] + [record]))
            self.assertEqual(self.plan(), reference, label)
        # Extra keys are dropped from an otherwise valid record, never passed on.
        self.write_instances(dict(base, workers=base['workers'] + [dict(good, evil='$(touch /tmp/x)', extra={'a': 1})],
                                  orchestrators=base['orchestrators'] + [{'index': 3, 'evil': 'x'}]))
        plan = self.plan()
        self.assertEqual([w['name'] for w in plan['workers']], ['sample-web-executor', 'sample-web-reviewer'])
        self.assertNotIn('evil', json.dumps(plan))
        self.assertEqual(len(plan['sessions']), 5)
        # A candidate passed to the loader (the engine checks one before it
        # writes it) is filtered by the same shape rules as the stored file.
        loader = 'source "$1/config.sh"; load_workspace_config_raw "$2" "" "$3"'
        for label in ('UPPER', 'x' * 25):
            candidate = json.dumps(dict(base, workers=base['workers'] + [worker('web', 'reviewer', 'sample-master-2', label)]))
            r = subprocess.run(['bash', '-c', loader, 'loader', str(HERE), str(self.path), candidate], env=self.env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([p['name'] for s in json.loads(r.stdout)['sessions'] for p in s['panes'] if 'worker' in p], ['sample-web-executor'], label)
        candidate = json.dumps(dict(base, workers=base['workers'] + [worker('web', 'reviewer', 'sample-master-2', 'ok')]))
        r = subprocess.run(['bash', '-c', loader, 'loader', str(HERE), str(self.path), candidate], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual([p['name'] for s in json.loads(r.stdout)['sessions'] for p in s['panes'] if 'worker' in p],
                         ['sample-web-executor', 'sample-web-reviewer-ok'])
        # A file that is not an object, or is a symlink, is ignored whole.
        self.instances_path().unlink()
        empty = self.plan()
        self.assertEqual(empty['workers'], [])
        self.write_instances('[{"index": 2}]')
        self.assertEqual(self.plan(), empty)
        self.write_instances('{not json')
        self.assertEqual(self.plan(), empty)
        real = self.state / 'valid-instances.json'
        real.write_text(json.dumps(base))
        self.instances_path().unlink()
        self.instances_path().symlink_to(real)
        self.assertEqual(self.plan(), empty)
        # Control: the same content in place of the symlink is used.
        self.instances_path().unlink()
        shutil.copy(real, self.instances_path())
        self.assertEqual(self.plan(), reference)

    # -- 6 -------------------------------------------------------------
    def test_engine_fields_in_the_raw_config_fail_to_load(self):
        message = 'sessions[].instance and panes[].worker are engine state; remove them from the config'
        self.assert_valid()
        raw = copy.deepcopy(self.cfg)
        raw['sessions'][0]['panes'].append({'name': 'sample-web-executor', 'role': 'executor', 'cwd': 'component-a',
                                            'launch': 'on_demand', 'worker': worker('web', 'executor', 'sample-master')})
        self.cfg = raw
        self.write()
        for script in ('validate-config', 'workspace-plan'):
            r = self.run_script(script)
            self.assertNotEqual(r.returncode, 0, script)
            self.assertIn(message, r.stdout + r.stderr, script)
        self.cfg = peers_config()
        self.cfg['sessions'][0]['instance'] = {'of': 'development', 'index': 1}
        self.write()
        r = self.run_script('validate-config')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(message, r.stdout + r.stderr)
        # The same holds for a schema-6 config without peers.
        del self.cfg['peers']
        self.write()
        self.assertIn(message, self.run_script('validate-config').stderr)
        self.cfg = peers_config()
        self.write()
        self.assert_valid()

    # -- 7 -------------------------------------------------------------
    def refused(self, mutate, expect, instances=None):
        cfg = peers_config()
        mutate(cfg)
        self.cfg = cfg
        self.write()
        if instances is not None:
            self.write_instances(instances)
        rc, out = self.validate()
        self.assertNotEqual(rc, 0, expect)
        self.assertIn(expect, out)
        # The control: the valid fixture passes with the same fleet.
        self.cfg = peers_config()
        self.write()
        self.assert_valid()

    def test_invalid_shapes_are_refused(self):
        def session(cfg, sid='development'):
            return next(s for s in cfg['sessions'] if s['id'] == sid)

        def set_(path, value):
            def go(cfg):
                node = cfg
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
            return go

        def extra_session(pane, sid='extra'):
            def go(cfg):
                cfg['sessions'].append({'id': sid, 'name': 'sample-' + sid, 'panes': [pane]})
            return go

        cases = [
            ('peers is not an object', set_(['peers'], 'development'), 'expected an object at peers'),
            ('unknown peers key', set_(['peers', 'extra'], 1), 'unknown key in peers: extra'),
            ('missing peers.session', lambda c: c['peers'].pop('session'), 'missing required key in peers: session'),
            ('unknown session', set_(['peers', 'session'], 'nowhere'), 'peers.session must name a declared session'),
            ('limits zero', set_(['peers', 'limits'], {'orchestrators': 0}), 'peers.limits.orchestrators must be an integer >= 1'),
            ('limits string', set_(['peers', 'limits'], {'workers_per_orchestrator': '2'}), 'peers.limits.workers_per_orchestrator must be an integer >= 1'),
            ('limits unknown key', set_(['peers', 'limits'], {'orchestrator': 2}), 'unknown key in peers.limits: orchestrator'),
            ('harness off', set_(['harness'], {'enabled': False}), 'peers requires harness.enabled=true'),
            ('no environments', lambda c: c.pop('environments'), 'peers requires a non-empty environments array'),
            ('empty environments', set_(['environments'], []), 'peers requires a non-empty environments array'),
            ('second declared pane', lambda c: session(c)['panes'].append({'name': 'sample-master-b', 'role': 'master', 'cwd': '.'}),
             'must declare exactly one pane'),
            ('declared pane is not the orchestrator', set_(['sessions', 0, 'panes', 0, 'role'], 'service'),
             'must declare exactly one pane, with the orchestrator role'),
            ('orchestrator below the root', set_(['sessions', 0, 'panes', 0, 'cwd'], 'component-a'), 'must run at the workspace root'),
            ('optional orchestrator', set_(['sessions', 0, 'panes', 0, 'optional'], True), 'must not be optional'),
            ('orchestrator with launch', set_(['sessions', 0, 'panes', 0, 'launch'], 'always'), 'must not be optional and must not set launch'),
            ('split_tree layout', set_(['sessions', 0, 'layout'], {'kind': 'split_tree', 'nodes': [{'id': 'a'}], 'pane_order': ['sample-master']}),
             'must use the standard layout'),
            ('retain_layout', set_(['sessions', 0, 'retain_layout'], True), 'must not set retain_layout'),
            ('hand-declared second orchestrator', extra_session({'name': 'sample-master-two', 'role': 'master', 'cwd': '.'}),
             'must be the pane of the peers session development'),
            ('hand-declared executor', extra_session({'name': 'sample-web-executor', 'role': 'executor', 'cwd': 'component-a'}),
             'is not an engine-started worker of a configured environment'),
            ('hand-declared reviewer', extra_session({'name': 'sample-web-reviewer', 'role': 'reviewer', 'cwd': 'component-a'}),
             'is not an engine-started worker of a configured environment'),
            ('reserved session id', extra_session({'name': 'sample-extra', 'role': 'service', 'cwd': '.'}, 'development-2'),
             'reserved for peer orchestrator sessions'),
            ('environment orchestrator', set_(['environments', 0, 'orchestrator'], 'sample-master'), 'environments[].orchestrator is not allowed with peers'),
            ('shared_sessions', set_(['environments', 0, 'shared_sessions'], []), 'environments[].shared_sessions is not allowed with peers'),
            ('development not empty', set_(['environments', 0, 'development'], ['development']), 'environments[].development must be empty or absent'),
            ('executors value', set_(['environments', 0, 'executors'], 'two'), 'environments[].executors must be "one" or "many"'),
            ('unsafe branch', set_(['environments', 0, 'branch'], 'bad branch'), 'environment branch must be a safe literal branch name'),
            ('env group sets XDG_STATE_HOME', set_(['env', 'groups', 'dev', 'values'], {'XDG_STATE_HOME': '/tmp/x'}),
             'must not set XDG_STATE_HOME'),
        ]
        for label, mutate, expect in cases:
            with self.subTest(label):
                self.refused(mutate, expect)

        def target(cwd, work='main'):
            return {'id': 't', 'cwd': cwd, 'remote': 'origin', 'work_branch': work, 'release_branch': 'production', 'deploy': {'strategy': 'merge-no-ff-v1'}}

        def orchestration(*targets):
            return {'enabled': True, 'profile': 'reviewed-git-v1', 'targets': list(targets)}

        with self.subTest('orchestration target outside the environments'):
            self.refused(set_(['orchestration'], orchestration(target('component-c'))), 'orchestration targets must exactly bind an environment cwd')
        with self.subTest('branch rule still applies'):
            def lane(cfg):
                cfg['environments'][0]['branch'] = 'lane-a'
                cfg['orchestration'] = orchestration(target('component-a', 'main'))
            self.refused(lane, 'must use it as work_branch')
        # A fleet that no longer fits lowered limits still validates.
        with self.subTest('limits are not enforced on a running fleet'):
            self.cfg = peers_config()
            self.cfg['peers']['limits'] = {'orchestrators': 1, 'workers_per_orchestrator': 1}
            self.write()
            self.write_instances(FLEET)
            self.assert_valid()

    # -- 8 -------------------------------------------------------------
    def test_orchestration_targets(self):
        self.cfg['orchestration'] = {'enabled': True, 'profile': 'reviewed-git-v1', 'targets': [
            {'id': 'web', 'cwd': 'component-a', 'remote': 'origin', 'work_branch': 'main', 'release_branch': 'production', 'deploy': {'strategy': 'merge-no-ff-v1'}},
            {'id': 'vue3', 'cwd': 'component-b', 'remote': 'origin', 'work_branch': 'main', 'release_branch': 'production', 'deploy': {'strategy': 'merge-no-ff-v1'}}]}
        self.write()
        self.assert_valid()
        expected = [('web', 'web', str(self.root / 'component-a')), ('vue3', 'vue3', str(self.root / 'component-b'))]
        for instances in (None, FLEET):
            if instances:
                self.write_instances(instances)
            targets = self.plan()['orchestration']['targets']
            self.assertEqual([(t['id'], t['environment'], t['cwd']) for t in targets], expected)
            for t in targets:
                self.assertIsNone(t['executor'])
                self.assertIsNone(t['reviewer'])
                self.assertIsNone(t['orchestrator'])
                self.assertEqual(t['work_branch'], 'main')
        self.assertTrue(self.plan()['orchestration']['active'])

    # -- 9 -------------------------------------------------------------
    def labelled_config(self):
        envtests = module('envtests_for_peers', 'test-environments.py')
        cfg = envtests.config()
        for session in cfg['sessions']:
            if session['id'] == 'dev-web':
                for pane in session['panes']:
                    if pane['role'] in ('executor', 'reviewer'):
                        del pane['name']
        return cfg

    def test_label_is_refused_with_peers(self):
        r = self.run_script('workspace-label', 'web', 'auth')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('give the label when you start a worker, with --label', r.stderr)
        self.assertFalse((self.state / 'session-workspace/sample/labels.json').exists())
        # Controls: the same verb works on v5 and on v6 without peers.
        for version in (5, 6):
            self.cfg = self.labelled_config()
            self.cfg['schema_version'] = version
            for d in ['control-web', 'control-vue3']:
                (self.root / d).mkdir(exist_ok=True)
            self.write()
            r = self.run_script('workspace-label', 'web', 'auth', '--json')
            self.assertEqual(r.returncode, 0, (version, r.stderr))
            self.assertEqual(json.loads(r.stdout)['workers'],
                             ['harness-sample-web-executor-auth', 'harness-sample-web-reviewer-auth'])
            (self.state / 'session-workspace/harness-sample/labels.json').unlink()

    # -- 10 ------------------------------------------------------------
    def test_state_home_is_pinned_under_peers(self):
        self.assertIn('export XDG_STATE_HOME=%s; ' % self.state, self.exports('sample-master'))
        self.write_instances(FLEET)
        self.assertIn('export XDG_STATE_HOME=%s; ' % self.state, self.exports('sample-web-executor-b'))
        # With no XDG_STATE_HOME in the launcher, the default under HOME.
        home = self.root / 'home'
        env = dict(ENV, HOME=str(home))
        self.assertIn('export XDG_STATE_HOME=%s; ' % (home / '.local/state'), self.exports('sample-master', env=env))
        # A relative value is ignored, so panes in different cwds agree.
        env = dict(ENV, HOME=str(home), XDG_STATE_HOME='relative/state')
        self.assertIn('export XDG_STATE_HOME=%s; ' % (home / '.local/state'), self.exports('sample-master', env=env))
        # No alias can override it.
        self.cfg['env']['pane_name_aliases'] = ['XDG_STATE_HOME']
        self.write()
        out = self.exports('sample-master')
        self.assertEqual(out.count('export XDG_STATE_HOME='), 1)
        self.assertIn('export XDG_STATE_HOME=%s; ' % self.state, out)
        # A config value is refused (see test_invalid_shapes_are_refused); without
        # peers nothing is exported (see Differential).


class Differential(Base):
    """A schema-6 config without peers behaves as the same config at 5."""

    def setUp(self):
        super().setUp()
        for d in ['control-web', 'control-vue3']:
            (self.root / d).mkdir(exist_ok=True)

    def configs(self):
        envtests = module('envtests_for_peers', 'test-environments.py')
        shared = json.loads((FIXTURES / 'valid/shared-root-orchestrators-v5.json').read_text())
        synthetic = envtests.config()
        # Turn every guard pack on, so the guard scripts have something to say.
        synthetic['schema_version'] = 5
        synthetic['harness']['guards'] = json.loads((FIXTURES / 'valid/harness-v3.json').read_text())['harness']['guards']
        # A legacy reviewer read grant must not affect the new identity.
        (self.root / 'docs').mkdir(exist_ok=True)
        for s in synthetic['sessions']:
            for p in s['panes']:
                if p['name'] == 'web-reviewer':
                    p['read_paths'] = ['docs']
        # A dirty git root, so the root-health guard has something to report.
        subprocess.run(['git', 'init', '-q', str(self.root)], env=self.env, check=True)
        (self.root / 'untracked.txt').write_text('x\n')
        return [('shared-root', shared), ('synthetic', synthetic)]

    def identity(self, plan, pane):
        env = dict(self.env, SESSION_WORKSPACE_CONFIG=str(self.path), SESSION_WORKSPACE_HARNESS_MODE='',
                   SESSION_WORKSPACE_PANE_NAME=pane['name'], SESSION_CHAT_PANE_NAME=pane['name'], KNOWLEDGE_PANE_NAME=pane['name'],
                   SESSION_WORKSPACE_ROLE=pane['role'], SESSION_WORKSPACE_PROJECT_ROOT=str(self.root),
                   SESSION_WORKSPACE_PANE_CWD=pane['cwd'],
                   SESSION_WORKSPACE_SCOPE_JSON=json.dumps(pane['scope_identity'], sort_keys=True, separators=(',', ':')))
        if plan['harness'].get('guards'):
            env['SESSION_WORKSPACE_GUARDS_JSON'] = json.dumps(plan['harness']['guards'], sort_keys=True, separators=(',', ':'))
        return env

    def capture(self):
        out = {}
        rc, text = self.validate()
        out['validate'] = (rc, text.replace('schema_version 5', 'schema_version N').replace('schema_version 6', 'schema_version N'))
        plan = self.plan()
        plan.pop('schema_version')
        out['plan'] = plan
        roles = plan['harness']['roles']
        panes = [p for s in plan['sessions'] for p in s['panes']]
        picked = {}
        for role in ('orchestrator', 'executor', 'reviewer'):
            picked[role] = next(p for p in panes if p['role'] == roles[role])
        for pane in panes:
            out['exports ' + pane['name']] = self.exports(pane['name'])
        for role, pane in picked.items():
            env = self.identity(plan, pane)
            for event in ('session', 'prompt'):
                r = subprocess.run(['bash', str(HERE / 'guard-lifecycle.sh'), '--event', event], env=env, capture_output=True, text=True, timeout=60)
                out['lifecycle %s %s' % (role, event)] = (r.returncode, r.stdout, r.stderr)
            r = subprocess.run(['bash', str(HERE / 'guard-health.sh')], input='{}', env=env, capture_output=True, text=True, timeout=60)
            out['health ' + role] = (r.returncode, r.stdout, r.stderr)
        return out

    def test_schema_6_without_peers_is_schema_5(self):
        for label, cfg in self.configs():
            captures = []
            for version in (5, 6):
                self.cfg = copy.deepcopy(cfg)
                self.cfg['schema_version'] = version
                self.write()
                captures.append(self.capture())
            five, six = captures
            self.assertEqual(five['validate'][0], 0, (label, five['validate']))
            if label == 'synthetic':
                self.assertTrue(all(v[1] for k, v in five.items() if k.startswith('lifecycle ')), label)
                self.assertIn('uncommitted', five['health orchestrator'][1])
                self.assertIn("SESSION_WORKSPACE_READ_PATHS_JSON='';", five['exports web-reviewer'])
            self.assertEqual(sorted(five), sorted(six), label)
            for key in five:
                self.assertEqual(five[key], six[key], '%s: %s' % (label, key))
            self.assertFalse(any('XDG_STATE_HOME' in v for k, v in six.items() if k.startswith('exports ')), label)


class StoreBindings(Base):
    """Plans, pane exports and session pins must agree without opening any store."""

    names = {'messages': 'SESSION_CHAT_TARGET_MESSAGES_DIR',
             'scheduler': 'SESSION_SCHEDULER_HOME', 'contexts': 'SESSION_CONTEXT_HOME'}

    def check_bindings(self, base, overrides=None, pinned=True):
        self.write()
        plan = self.plan()
        session = plan['sessions'][0]
        pane = session['panes'][0]
        expected = {name: str(self.root / (overrides or {}).get(store, Path(base) / store))
                    for store, name in self.names.items()}
        grants = {g['store']: g['path'] for g in pane['grants']}
        self.assertEqual({name: grants[s] for s, name in self.names.items()}, expected)
        self.assertEqual(plan['peers']['scheduler_store'], grants['scheduler'])

        # Parse the two wire formats without evaluating the shell output.
        words = shlex.split(self.exports(pane['name']))
        exports = dict(w.removesuffix(';').split('=', 1) for w in words if '=' in w)
        result = self.run_script('adapters', 'session-env', '--pane', pane['name'])
        self.assertEqual(result.returncode, 0, result.stderr)
        fields = result.stdout.split('\0')
        self.assertEqual(fields.pop(), '')
        self.assertEqual(len(fields) % 2, 0)
        pins = dict(zip(fields[::2], fields[1::2]))
        if not pinned:
            expected = {}
        self.assertEqual(set(session['pinned_session_env']), set(expected))
        self.assertEqual(pins, expected)
        self.assertEqual({k: exports[k] for k in self.names.values() if k in exports}, expected)

    def test_store_paths(self):
        for base in ('.state dir', str(self.root / '.state dir'), '${PROJECT_ROOT}/.state dir'):
            with self.subTest(base=base):
                self.cfg['stores']['base'] = base
                self.check_bindings('.state dir')
        overrides = {'messages': 'other/chat', 'contexts': str(self.root / 'other/context')}
        self.cfg['stores']['overrides'] = overrides
        self.check_bindings('.state dir', overrides)
        self.cfg['env']['groups']['dev']['pin_to_session'] = False
        self.check_bindings('.state dir', overrides, pinned=False)

    def test_compact_absolute_base(self):
        self.cfg = {'project': 'sample', 'stores': {'base': str(self.root / '.state')}}
        self.check_bindings('.state')

    def test_store_boundaries(self):
        self.cfg['stores']['base'] = str(self.root / 'inside')
        self.write()
        self.assert_valid()
        (self.root / 'link').symlink_to(self.root.parent, target_is_directory=True)
        for path in (self.root.parent / 'outside', self.root / 'link' / 'outside'):
            with self.subTest(path=path):
                self.cfg['stores']['base'] = str(path)
                self.write()
                rc, out = self.validate()
                self.assertEqual(rc, 1, out)
                self.assertIn('stores.base', out)

        self.cfg['stores']['base'] = str(self.root / 'inside')
        self.cfg['stores']['pin'].remove('contexts')
        self.write()
        rc, out = self.validate()
        self.assertEqual(rc, 1, out)
        self.assertIn('which is not in stores.pin', out)

    def test_empty_paths_are_not_absolute_paths(self):
        for stores, field in [({'base': ''}, 'stores.base'),
                              ({'base': '\n'}, 'stores.base'),
                              ({'overrides': {'messages': ''}}, 'stores.overrides.messages'),
                              ({'overrides': {'messages': 'chat\n'}}, 'stores.overrides.messages')]:
            with self.subTest(field=field):
                self.cfg = peers_config()
                self.cfg['stores'].update(stores)
                self.write()
                rc, out = self.validate()
                self.assertEqual(rc, 1, out)
                self.assertIn(field, out)

    def test_symlink_at_derived_store(self):
        base = self.root / 'inside'
        base.mkdir()
        (base / 'scheduler').symlink_to(self.root.parent, target_is_directory=True)
        self.cfg['stores']['base'] = str(base)
        self.write()
        rc, out = self.validate()
        self.assertEqual(rc, 1, out)
        self.assertIn('scheduler', out)
        # An override replaces this child entirely.
        self.cfg['stores']['overrides'] = {'scheduler': '.tmp/scheduler'}
        self.write()
        self.assert_valid()


class Knowledge(Base):
    def test_compact_recall(self):
        self.env.update(KNOWLEDGE_AUTO_RECALL='off', KNOWLEDGE_RECALL_ON_AGENT_MESSAGES='false')
        for settings, mode, messages in [
                (None, '1', True), ({}, '1', True),
                ({'recall_on_agent_messages': False}, '1', False),
                ({'auto_recall': 'session'}, 'session', True),
                ({'auto_recall': 'off'}, 'off', True),
                ({'auto_recall': 'prompt', 'recall_on_agent_messages': False}, 'prompt', False),
                ({'auto_recall': 'both', 'recall_on_agent_messages': True}, 'both', True)]:
            with self.subTest(settings=settings):
                self.cfg = {'project': 'x'}
                if settings is not None:
                    self.cfg['knowledge'] = settings
                self.write()
                plan = self.plan()
                resolved = 'both' if mode == '1' else mode
                self.assertEqual(plan['peers']['knowledge'],
                                 {'auto_recall': resolved, 'recall_on_agent_messages': messages})
                exports = self.exports('x-orchestrator-1')
                self.assertIn('export KNOWLEDGE_AUTO_RECALL=%s;' % mode, exports)
                self.assertIn('export KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=%s;' % str(messages).lower(), exports)
                self.assertNotIn('KNOWLEDGE_MEMORY_HOME', exports)
                self.assertEqual(set(plan['sessions'][0]['pinned_session_env']),
                                 {'SESSION_CHAT_TARGET_MESSAGES_DIR', 'SESSION_SCHEDULER_HOME', 'SESSION_CONTEXT_HOME'})

    def test_recall_scope(self):
        self.cfg = {'project': 'x', 'knowledge': {'auto_recall': 'off', 'recall_on_agent_messages': False},
                    'services': {'main': {'command': ['sleep', '10']}}}
        self.write()
        agent, service = [s['panes'][0] for s in self.plan()['sessions']]
        self.assertEqual({g['store'] for g in agent['grants']}, {'messages', 'scheduler', 'contexts', 'memory'})
        self.assertEqual(agent['secret_keys'], [])
        for name in ('KNOWLEDGE_AUTO_RECALL', 'KNOWLEDGE_RECALL_ON_AGENT_MESSAGES'):
            self.assertIn(name, agent['env_names'])
            self.assertNotIn(name, service['env_names'])
        exports = self.exports(service['name'])
        self.assertIn('export KNOWLEDGE_AUTO_RECALL=1;', exports)
        self.assertNotIn('KNOWLEDGE_RECALL_ON_AGENT_MESSAGES', exports)

    def test_recall_reports(self):
        for cfg, expected in [({'project': 'x'}, 'auto_recall=both recall_on_agent_messages=true'),
                              ({'project': 'x', 'knowledge': {'auto_recall': 'prompt', 'recall_on_agent_messages': False}},
                               'auto_recall=prompt recall_on_agent_messages=false')]:
            self.cfg = cfg
            self.write()
            for script in ('workspace-plan', 'workspace-doctor'):
                self.assertIn(expected, self.run_script(script).stdout)
            report = json.loads(self.run_script('workspace-doctor', '--json').stdout)
            check, = [c for c in report['checks'] if c['id'] == 'peers.knowledge']
            self.assertEqual(check['status'], 'INFO')
            self.assertIn(expected, check['message'])

    def test_invalid_recall(self):
        self.cfg = {'project': 'x', 'knowledge': {'auto_recall': 'off', 'recall_on_agent_messages': False}}
        self.write()
        self.assert_valid()
        for value in [None, [], False, 'off', {'memory': 'other'}, {'auto_recall': '1'},
                      {'auto_recall': True}, {'auto_recall': None}, {'auto_recall': ['both']},
                      {'recall_on_agent_messages': 'false'}, {'recall_on_agent_messages': 0},
                      {'recall_on_agent_messages': None}]:
            with self.subTest(value=value):
                self.cfg['knowledge'] = value
                self.write()
                rc, output = self.validate()
                self.assertNotEqual(rc, 0)
                self.assertIn('knowledge', output)

    def test_versioned_recall_uses_env_group(self):
        values = self.cfg['env']['groups']['dev']['values']
        values.update(KNOWLEDGE_AUTO_RECALL='user-prompt', KNOWLEDGE_RECALL_ON_AGENT_MESSAGES='false')
        self.write()
        plan = self.plan()
        self.assertNotIn('knowledge', plan['peers'])
        self.assertNotIn('user-prompt', json.dumps(plan))
        exports = self.exports('sample-master')
        for name, value in values.items():
            self.assertIn('export %s=%s;' % (name, value), exports)
        for target in (self.cfg, self.cfg['peers']):
            target['knowledge'] = {'auto_recall': 'off'}
            self.write()
            rc, output = self.validate()
            self.assertNotEqual(rc, 0)
            self.assertIn('knowledge', output)
            del target['knowledge']


class Notifications(Base):
    def test_optional_updates(self):
        self.env['SESSION_CHAT_NOTIFICATIONS'] = '{"decision":false}'
        names = ('routine', 'acknowledgement', 'milestone', 'decision', 'blocker', 'handover', 'completion')
        for prefs in (None, {}, {'routine': False, 'acknowledgement': False}, dict.fromkeys(names, False)):
            with self.subTest(prefs=prefs):
                self.cfg = {'project': 'x', 'services': {'main': {'command': ['sleep', '10']}}}
                if prefs is not None:
                    self.cfg['notifications'] = prefs
                self.write()
                plan = self.plan()
                self.assertEqual(plan['peers']['notifications'], {**dict.fromkeys(names, True), **(prefs or {})})
                agent, service = [s['panes'][0] for s in plan['sessions']]
                self.assertIn('SESSION_CHAT_NOTIFICATIONS', agent['env_names'])
                self.assertNotIn('SESSION_CHAT_NOTIFICATIONS', service['env_names'])
                self.assertNotIn('SESSION_CHAT_NOTIFICATIONS', self.exports(service['name']))
                self.assertNotIn('SESSION_CHAT_NOTIFICATIONS', plan['sessions'][0]['pinned_session_env'])
                self.assertIn('export SESSION_CHAT_NOTIFICATIONS=', self.exports(agent['name']))
                self.assertEqual(agent['secret_keys'], [])
                self.assertEqual({g['store'] for g in agent['grants']}, {'messages', 'scheduler', 'contexts', 'memory'})
        for script in ('workspace-plan', 'workspace-doctor'):
            self.assertIn('routine=false', self.run_script(script).stdout)

    def test_only_optional_events(self):
        self.assertNotIn('notifications', self.plan()['peers'])
        self.assertNotIn('SESSION_CHAT_NOTIFICATIONS', self.exports('sample-master'))
        self.cfg['peers']['notifications'] = {'routine': False}
        self.write()
        self.assertNotEqual(self.validate()[0], 0)
        self.cfg = {'project': 'x', 'notifications': {'decision': True}}
        self.write()
        self.assert_valid()
        for value in ([], None, True, 'off', {'safety': False}, {'approval': False}, {'review': False},
                      {'receipt': False}, {'failure': False}, {'blocker': None}, {'routine': 0}, {'routine': 'false'}):
            with self.subTest(value=value):
                self.cfg['notifications'] = value
                self.write()
                code, output = self.validate()
                self.assertNotEqual(code, 0)
                self.assertIn('notifications', output)


class Lists(Base):
    """models, efforts, workers and lead of a project layout: checks, defaults and
    the choice of one start. No tmux and no agent."""

    EXAMPLE = {'project': 'x',
               'models': {'claude': ['opus', 'fable'], 'codex': ['gpt-6.3-astra']},
               'efforts': {'orchestrator': ['xhigh', 'medium'], 'reviewer': ['xhigh', 'high'],
                           'executor': ['medium', 'high']},
               'workers': {'show': False},
               'lead': {'runtime': 'claude', 'model': 'opus', 'effort': 'xhigh',
                        'max_orchestrators': 2, 'max_agents': 6}}

    def test_the_lead_guide_asks_for_proof_before_a_stop(self):
        # Status reports running false next to health unknown, so false proves nothing.
        guide = ' '.join((HERE.parent / 'skills/workspace-orchestrator/references/lead.md').read_text().split())
        finish = guide[guide.index('## Finish'):]
        for text in ('The command exits 0', 'has `health: "unknown"`', '`health: "missing"` or `health: "dead"`',
                     'do not stop anything', '`running: false` is not proof'):
            self.assertIn(text, finish)
        self.assertLess(finish.index('do not stop anything'), finish.index('workspace stop development-N'))

    def expand(self, **changes):
        layout = {k: v for k, v in dict(self.EXAMPLE, **changes).items() if v is not ...}
        return module('workspace_layout', 'workspace-layout.py').expand(layout, self.root)

    def run_script(self, name, *args, **env):
        path = self.root / 'workspace.json'
        return subprocess.run(['bash', str(HERE / name), '--config', str(path), *args], capture_output=True, text=True,
                              env=dict(ENV, **dict(env, XDG_STATE_HOME=str(self.state))))

    def test_configuration_errors(self):
        for changes, message in [
            ({'models': []}, 'models must be an object'),
            ({'models': {}}, 'models must list at least one model'),
            ({'models': {'other': 'a'}}, 'models has an unknown key "other"'),
            ({'models': {'claude': []}}, 'models.claude must be a string or a nonempty list'),
            ({'models': {'claude': ['opus', 'opus']}}, 'models.claude lists "opus" more than once'),
            ({'models': {'claude': 'opus', 'codex': ['opus']}}, 'models lists "opus" for both'),
            ({'models': {'claude': 'inherit'}}, 'models.claude has an invalid entry "inherit"'),
            ({'models': {'claude': ['--other']}}, 'models.claude has an invalid entry'),
            ({'models': {'claude': [7]}}, 'models.claude has an invalid entry 7'),
            ({'efforts': {'writer': 'high'}}, 'efforts has an unknown key "writer"'),
            ({'efforts': {'executor': []}}, 'efforts.executor must be a string or a nonempty list'),
            ({'efforts': {'executor': ['high', 'high']}}, 'efforts.executor lists "high" more than once'),
            ({'efforts': {'reviewer': 'ultra'}}, 'efforts.reviewer has an invalid entry "ultra"'),
            ({'efforts': {'reviewer': ['inherit']}}, 'efforts.reviewer has an invalid entry'),
            ({'workers': {'show': 'yes'}}, 'workers.show must be true or false'),
            ({'workers': {'hide': True}}, 'workers has an unknown key "hide"'),
            ({'lead': None}, 'lead must be an object'),
            ({'lead': {'max': 1}}, 'lead has an unknown key "max"'),
            ({'lead': {'runtime': 'shell'}}, 'lead.runtime must be claude or codex'),
            ({'lead': {'model': 'inherit'}}, 'lead.model must be a model name'),
            ({'lead': {'model': 'other'}}, 'lead.model "other" is not in models'),
            ({'lead': {'runtime': 'codex', 'model': 'opus'}}, 'lead.runtime is codex, but models lists lead.model'),
            ({'lead': {'runtime': 'codex'}, 'models': {'claude': 'opus'}}, 'lead.runtime codex is not in models'),
            ({'lead': {'effort': 'ultra'}}, 'lead.effort must be one of'),
            ({'lead': {'max_agents': 0}}, 'lead.max_agents must be a whole number'),
            ({'lead': {'max_agents': True}}, 'lead.max_agents must be a whole number'),
            ({'lead': {'max_orchestrators': 1.5}}, 'lead.max_orchestrators must be a whole number'),
            ({'runtimes': {'executor': 'claude'}}, 'models and efforts replace runtimes'),
            ({'models': ..., 'runtimes': {}, 'defaults': {}}, 'models and efforts replace runtimes'),
            ({'defaults': {'executor': {'model': 'other'}}}, 'defaults.executor.model "other" is not in models'),
            ({'defaults': {'reviewer': {'model': 'inherit'}}}, 'defaults.reviewer.model "inherit" is not in models'),
            ({'defaults': {'executor': {'effort': 'xhigh'}}}, 'defaults.executor.effort "xhigh" is not in efforts.executor'),
            ({'models': ..., 'defaults': {'reviewer': {'effort': 'low'}}}, 'defaults.reviewer.effort "low" is not in efforts.reviewer'),
            ({'defaults': {'executor': {'runtime': 'codex'}}}, 'defaults.executor accepts only model and effort'),
        ]:
            with self.subTest(changes=str(changes)), self.assertRaises(ValueError) as caught:
                self.expand(**changes)
            self.assertIn(message, str(caught.exception))
        # Controls: a string is a list of one, every field is optional, and workers and
        # lead work next to the older fields.
        peers = self.expand(models={'codex': 'gpt-6.3-astra'}, efforts={'executor': 'low'}, lead={})['peers']
        self.assertEqual((peers['models'], peers['efforts'], peers['lead']),
                         ({'codex': ['gpt-6.3-astra']}, {'executor': ['low']}, {}))
        self.assertEqual(self.expand(lead={'model': 'gpt-6.3-astra'})['peers']['lead'],
                         {'model': 'gpt-6.3-astra', 'runtime': 'codex'})
        cfg = self.expand(models=..., efforts=..., runtimes={'executor': 'claude'}, defaults={'executor': {'effort': 'high'}})
        self.assertEqual(cfg['roles']['executor']['runtime'], 'claude')
        self.assertEqual(self.expand(models=..., efforts=..., workers=..., lead=...)['peers'],
                         {'session': 'development', 'advisory': True})

    def test_choices(self):
        both, claude, efforts = {}, {'models': {'claude': ['opus', 'fable']}}, {'models': ...}
        older = dict(models=..., efforts=..., defaults={'executor': {'model': 'build', 'effort': 'high'}})
        codex_first = {'models': {'codex': 'gpt-6.3-astra', 'claude': ['opus', 'fable']}}
        chosen = lambda **roles: {'defaults': roles}
        cases = [
            # layout, role, provider of the owner, flags, choice or part of the error
            (both, 'orchestrator', 'claude', {}, ('claude', 'opus', 'xhigh')),
            (both, 'executor', 'codex', {}, ('claude', 'opus', 'medium')),
            (both, 'reviewer', 'claude', {}, ('codex', 'gpt-6.3-astra', 'xhigh')),
            (both, 'reviewer', 'codex', {}, ('claude', 'opus', 'xhigh')),
            (codex_first, 'executor', 'codex', {}, ('codex', 'gpt-6.3-astra', 'medium')),
            (codex_first, 'reviewer', 'codex', {}, ('claude', 'opus', 'xhigh')),
            (claude, 'reviewer', 'claude', {}, ('claude', 'opus', 'xhigh')),
            (both, 'executor', 'claude', {'model': 'gpt-6.3-astra'}, ('codex', 'gpt-6.3-astra', 'medium')),
            (both, 'reviewer', 'claude', {'model': 'fable', 'effort': 'high'}, ('claude', 'fable', 'high')),
            (both, 'executor', 'claude', {'runtime': 'codex'}, ('codex', 'gpt-6.3-astra', 'medium')),
            (both, 'executor', 'claude', {'model': 'other'}, 'Allowed: claude: opus, fable; codex: gpt-6.3-astra'),
            (both, 'executor', 'claude', {'model': 'inherit'}, 'model inherit is not listed'),
            (both, 'executor', 'claude', {'runtime': 'codex', 'model': 'opus'}, 'model opus is not listed for codex'),
            (both, 'executor', 'claude', {'effort': 'xhigh'}, 'not in efforts.executor. Allowed: medium, high'),
            (both, 'executor', 'claude', {'effort': 'inherit'}, 'not in efforts.executor'),
            (claude, 'executor', 'claude', {'runtime': 'codex'}, 'runtime codex is not in models. Allowed: claude'),
            (efforts, 'reviewer', 'codex', {'model': 'any'}, ('codex', 'any', 'xhigh')),
            (efforts, 'executor', 'codex', {'runtime': 'claude'}, ('claude', 'inherit', 'medium')),
            ({'efforts': {}}, 'executor', 'claude', {'effort': 'ultra'}, ('claude', 'opus', 'ultra')),
            (older, 'executor', 'codex', {'model': 'any'}, ('codex', 'any', 'high')),
            (older, 'executor', 'codex', {'runtime': 'claude'}, ('claude', 'inherit', 'inherit')),
            (older, 'reviewer', 'codex', {}, ('codex', 'inherit', 'inherit')),
            # defaults next to the lists: a model selects the provider, and what is
            # missing comes from the lists.
            (chosen(executor={'model': 'gpt-6.3-astra'}), 'executor', 'claude', {}, ('codex', 'gpt-6.3-astra', 'medium')),
            (chosen(executor={'model': 'fable', 'effort': 'high'}), 'executor', 'claude', {}, ('claude', 'fable', 'high')),
            (chosen(executor={'effort': 'high'}), 'executor', 'claude', {}, ('claude', 'opus', 'high')),
            (chosen(executor={'effort': 'high'}), 'executor', 'claude', {'runtime': 'codex'}, ('codex', 'gpt-6.3-astra', 'high')),
            (chosen(orchestrator={'model': 'gpt-6.3-astra'}), 'orchestrator', 'claude', {}, ('codex', 'gpt-6.3-astra', 'xhigh')),
            (chosen(orchestrator={'model': 'gpt-6.3-astra'}), 'executor', 'codex', {}, ('claude', 'opus', 'medium')),
            # Only a model of the reviewer's own stops it from avoiding its owner's provider.
            (chosen(reviewer={'model': 'fable'}), 'reviewer', 'claude', {}, ('claude', 'fable', 'xhigh')),
            (chosen(reviewer={'effort': 'high'}), 'reviewer', 'claude', {}, ('codex', 'gpt-6.3-astra', 'high')),
            (chosen(reviewer={'effort': 'high'}), 'reviewer', 'codex', {}, ('claude', 'opus', 'high')),
            # Without a list for the role, a level that one provider has does not move to the other.
            (dict(chosen(executor={'effort': 'ultra'}), efforts=...), 'executor', 'claude', {}, ('claude', 'opus', 'ultra')),
            (dict(chosen(executor={'effort': 'ultra'}), efforts=...), 'executor', 'claude', {'runtime': 'codex'},
             ('codex', 'gpt-6.3-astra', 'inherit')),
            (dict(chosen(executor={'model': 'any'}), models=...), 'executor', 'codex', {}, ('codex', 'any', 'medium')),
        ]
        rows = [dict(cfg=self.expand(**layout), role=role, owner=owner, flags=dict(dict(runtime='', model='', effort=''), **flags))
                for layout, role, owner, flags, _ in cases]
        r = subprocess.run(['jq', '-c', '-L', str(HERE), 'include "runtime"; .[] | . as $c | role_choice(.cfg; .role; .owner) '
                            '| start_choice($c.cfg; $c.role; .; $c.flags; false; "")'],
                           input=json.dumps(rows), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), len(cases))
        for case, line in zip(cases, lines):
            with self.subTest(case=str(case)):
                result, expected = json.loads(line), case[-1]
                if isinstance(expected, str):
                    self.assertIn(expected, result.get('error', ''))
                else:
                    self.assertEqual(result, {'choice': dict(zip(('runtime', 'model', 'effort'), expected))})

    def test_plan_and_doctor(self):
        path = self.root / 'workspace.json'
        path.write_text(json.dumps(self.EXAMPLE))
        r = self.run_script('workspace-plan.sh', '--json')
        self.assertEqual(r.returncode, 0, r.stderr)
        peers = json.loads(r.stdout)['peers']
        self.assertEqual({k: peers[k] for k in ('models', 'efforts', 'workers', 'lead')},
                         {k: self.EXAMPLE[k] for k in ('models', 'efforts', 'workers', 'lead')})
        self.assertEqual({r: tuple(c.values()) for r, c in peers['defaults'].items()},
                         {'orchestrator': ('claude', 'opus', 'xhigh'), 'executor': ('claude', 'opus', 'medium'),
                          'reviewer': ('codex', 'gpt-6.3-astra', 'xhigh'), 'lead': ('claude', 'opus', 'xhigh')})
        text = self.run_script('workspace-plan.sh').stdout
        self.assertIn('== session: lead (x-lead) ==', text)
        self.assertNotIn('does not start a lead', text)

        def doctor(**env):
            report = json.loads(self.run_script('workspace-doctor.sh', '--json', CODEX_HOME=str(self.root), **env).stdout)
            return {c['id']: (c['status'], c['message'] + ' '.join(c['details'])) for c in report['checks']}
        cache = self.root / 'models_cache.json'
        levels = [{'effort': e} for e in ('medium', 'high', 'xhigh')]
        for content in (None, '', ' \n', 'not json', '{"models": []}', '{"models": [{"slug": "gpt-6.3-astra"}]}'):
            if content is not None:
                cache.write_text(content)
            checks = doctor()
            self.assertEqual(checks['models.codex'][0], 'INFO', content)
            self.assertIn('skipped', checks['models.codex'][1])
        self.assertEqual(checks['peers.lead'], ('INFO', 'session x-lead: runtime=claude model=opus effort=xhigh max_orchestrators=2 max_agents=6'))
        self.assertIn('skipped', checks['models.claude'][1])
        self.assertNotIn('effort.environment', checks)
        cache.write_text(json.dumps({'models': [{'slug': 'gpt-6.3-astra', 'supported_reasoning_levels': levels}]}))
        self.assertEqual(doctor()['models.codex'][0], 'OK')
        cache.write_text(json.dumps({'models': [{'slug': 'gpt-6.3-astra', 'supported_reasoning_levels': levels[1:]}]}))
        status, text = doctor()['models.codex']
        self.assertEqual((status, 'does not list effort medium' in text), ('WARN', True), text)
        cache.write_text(json.dumps({'models': [{'slug': 'other', 'supported_reasoning_levels': levels}]}))
        checks = doctor(CLAUDE_CODE_EFFORT_LEVEL='low')
        self.assertIn('WARN model gpt-6.3-astra is not listed', checks['models.codex'][1])
        self.assertEqual(checks['effort.environment'][0], 'WARN')
        # Without an answer from tmux its global environment is unknown, not clean.
        self.assertNotIn('effort.tmux', checks)
        (self.root / 'bin').mkdir()
        (self.root / 'bin/tmux').write_text('#!/bin/sh\necho "lost server" >&2\nexit 1\n')
        (self.root / 'bin/tmux').chmod(0o700)
        checks = doctor(PATH=str(self.root / 'bin') + os.pathsep + ENV['PATH'])
        self.assertIn('skipped: tmux did not answer', checks['effort.tmux'][1])
        # Control: a layout without the new fields has none of these checks.
        path.write_text(json.dumps({'project': 'x'}))
        self.assertFalse({'peers.lead', 'models.codex', 'models.claude', 'effort.environment'}
                         & set(doctor(CLAUDE_CODE_EFFORT_LEVEL='low')))

    def test_lead_settings(self):
        astra = 'gpt-6.3-astra'
        for lead, changes, expected in [
            ({}, {}, ('claude', 'opus', 'xhigh')),
            ({'model': astra}, {}, ('codex', astra, 'xhigh')),
            ({'runtime': 'codex'}, {}, ('codex', astra, 'xhigh')),
            ({'model': 'fable', 'effort': 'low'}, {}, ('claude', 'fable', 'low')),
            # What is missing comes from the orchestrator's own defaults ...
            ({}, {'defaults': {'orchestrator': {'model': 'fable', 'effort': 'medium'}}}, ('claude', 'fable', 'medium')),
            # ... but not its model when the lead uses the other provider.
            ({'runtime': 'claude'}, {'defaults': {'orchestrator': {'model': astra, 'effort': 'medium'}}}, ('claude', 'opus', 'medium')),
            ({}, {'models': ..., 'efforts': ...}, ('codex', 'inherit', 'inherit')),
            ({'model': 'any'}, {'models': ..., 'efforts': ..., 'runtimes': {'orchestrator': 'claude'}}, ('claude', 'any', 'inherit')),
            ({'runtime': 'claude'}, {'models': ..., 'efforts': ..., 'defaults': {'orchestrator': {'model': 'build', 'effort': 'ultra'}}},
             ('claude', 'inherit', 'inherit')),
            ({}, {'models': ..., 'efforts': ..., 'defaults': {'orchestrator': {'model': 'build', 'effort': 'ultra'}}}, ('codex', 'build', 'ultra')),
        ]:
            with self.subTest(lead=lead, changes=str(changes)):
                cfg = self.expand(lead=lead, **changes)
                role = cfg['roles']['lead']
                self.assertEqual((role['runtime'], role['agent'].get('model', 'inherit'), role['agent'].get('effort', 'inherit')), expected)
                self.assertIn(role['runtime'], cfg['runtimes'])

    def test_lead_session(self):
        path = self.root / 'workspace.json'

        def plan(**changes):
            path.write_text(json.dumps(dict({k: v for k, v in self.EXAMPLE.items() if k != 'lead'}, **changes)))
            r = self.run_script('workspace-plan.sh', '--json')
            return json.loads(r.stdout) if r.returncode == 0 else r.stderr
        without, block = plan(), {'lead': {'model': 'fable'}}
        first, lead = plan(**block)['sessions']
        self.assertEqual([first], without['sessions'])
        self.assertEqual((lead['id'], lead['name'], [p['name'] for p in lead['panes']]), ('lead', 'x-lead', ['x-lead']))
        mine, other = lead['panes'][0], first['panes'][0]
        self.assertEqual((mine['role'], mine['agent']['model'], mine['scope']['peer']), ('lead', 'fable', 'x-lead'))
        for field in ('cwd', 'grants', 'memory', 'env_names'):
            self.assertEqual(mine[field], other[field], field)
        self.assertEqual(lead['pinned_session_env'], first['pinned_session_env'])
        # Control: without the block nothing mentions a lead.
        self.assertEqual((set(without['peers']['defaults']), self.expand(lead=...)['behavior']['default_start_target']),
                         ({'orchestrator', 'executor', 'reviewer'}, 'development'))
        self.assertEqual(self.expand()['behavior']['default_start_target'], 'lead')
        # The lead's names are reserved with the block only.
        service = {'repo': 'main', 'command': ['true']}
        browser = {'port': 39222, 'chrome_program': 'fixture', 'mcp_package': 'chrome-devtools-mcp@1.2.3'}
        for resource, text in (({'services': {'web': dict(service, session_id='lead')}}, 'session_id "lead" is reserved for the lead'),
                               ({'browser': dict(browser, session_id='lead')}, 'session_id "lead" is reserved for the lead'),
                               ({'services': {'web': dict(service, pane_name='x-lead')}}, 'pane_name "x-lead" is reserved for the lead')):
            self.assertIn(text, plan(**resource, **block))
            self.assertEqual(len(plan(**resource)['sessions']), 2)
        self.assertEqual(len(plan(services={'lead': dict(service)}, **block)['sessions']), 3)

    def test_defaults_next_to_the_lists(self):
        def defaults(**changes):
            (self.root / 'workspace.json').write_text(json.dumps(dict(self.EXAMPLE, **changes)))
            r = self.run_script('workspace-plan.sh', '--json')
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            pane = plan['sessions'][0]['panes'][0]
            self.assertEqual((pane['runtime']['name'], pane['agent']['model'], pane['agent']['effort']),
                             tuple(plan['peers']['defaults']['orchestrator'].values()))
            return {r: tuple(c.values()) for r, c in plan['peers']['defaults'].items()}
        # The reviewer avoids the provider that the orchestrator really gets.
        plan = defaults(defaults={'orchestrator': {'model': 'gpt-6.3-astra', 'effort': 'medium'}})
        self.assertEqual({r: plan[r] for r in ('orchestrator', 'executor', 'reviewer')},
                         {'orchestrator': ('codex', 'gpt-6.3-astra', 'medium'), 'executor': ('claude', 'opus', 'medium'),
                          'reviewer': ('claude', 'opus', 'xhigh')})
        self.assertEqual(defaults(defaults={'reviewer': {'model': 'opus'}})['reviewer'], ('claude', 'opus', 'xhigh'))
        # Control: an empty defaults changes nothing.
        self.assertEqual(defaults(defaults={}), defaults())

    def test_orchestrator_records(self):
        (self.root / 'workspace.json').write_text(json.dumps(dict(self.EXAMPLE, services={
            'web': {'repo': 'main', 'command': ['true'], 'session_id': 'development-x'}})))
        state = self.state / 'session-workspace/x/instances.json'
        state.parent.mkdir(parents=True)
        good = dict(runtime='claude', model='fable', effort='medium')

        def session(*records):
            state.write_text(json.dumps({'orchestrators': records}))
            r = self.run_script('workspace-plan.sh', '--json')
            return json.loads(r.stdout)['sessions'][0] if r.returncode == 0 else r.stderr
        chosen = session({'index': 1, 'selection': dict(good, program='x')})
        self.assertEqual(chosen['instance']['selection'], good)
        self.assertEqual((chosen['panes'][0]['runtime']['name'], chosen['panes'][0]['agent']['model']), ('claude', 'fable'))
        checks = json.loads(self.run_script('workspace-doctor.sh', '--json').stdout)['checks']
        self.assertEqual([c['status'] for c in checks if c['id'] == 'peers.state'], ['OK'])
        # Only an orchestrator's own session takes its record along.
        r = subprocess.run(['bash', '-c', '''source "$1/instances.sh"; CONFIG_PATH="$2"; PROJECT_ID=x
            CONFIG_JSON="$(load_workspace_config_raw "$2")"
            for id in development-x development; do sw_orchestrator_index "$id"; echo "$id"
              sw_inst_drop_session "$id" | jq '.orchestrators | length'; done''', 'x', str(HERE), str(self.root / 'workspace.json')],
                           capture_output=True, text=True, env=dict(ENV, XDG_STATE_HOME=str(self.state)))
        self.assertEqual(r.stdout.split(), ['development-x', '1', '1', 'development', '0'], r.stderr)
        # Index 1 is a record only with a choice.
        self.assertNotIn('selection', session({'index': 1}, {'index': 0, 'selection': good})['instance'])
        for index, bad in ((1, None), (1, dict(good, runtime='shell')), (2, dict(good, model='--other'))):
            self.assertIn('invalid orchestrator selection', session({'index': index, 'selection': bad}))

    def test_versioned_files_refuse_the_fields(self):
        path = self.root / 'workspace.json'
        for d in ('component-a', 'component-b'):
            (self.root / d).mkdir(exist_ok=True)
        for field in ('models', 'efforts', 'workers', 'lead'):
            for place in ((), ('peers',)):
                cfg = peers_config()
                (cfg['peers'] if place else cfg)[field] = self.EXAMPLE[field]
                path.write_text(json.dumps(cfg))
                r = self.run_script('workspace-plan.sh', '--json')
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('unknown key in %s: %s' % ('peers' if place else 'top-level', field), r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
