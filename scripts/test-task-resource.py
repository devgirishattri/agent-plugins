#!/usr/bin/env python3
"""Exercise the optional reservation protocol in persistent panes of a private server."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'plugins/session-workspace/scripts'))
from tmux_sandbox import Sandbox  # noqa: E402

SCRIPTS = [ROOT / prefix / 'session-scheduler/scripts' for prefix in ('plugins', 'codex/plugins')]
CLEAN = ['--cleanup-confirmed', hashlib.sha256(b'fixture cleared').hexdigest()]
FENCED = ['--owner-fenced', hashlib.sha256(b'fixture worker stopped').hexdigest()]
RECONCILED = ['--reconciled', hashlib.sha256(b'prior job and identities checked').hexdigest()]


class Reservations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='res-', dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / 'ledger'
        (self.home / 'tasks').mkdir(parents=True)
        self.box = Sandbox()
        self.addCleanup(self.box.teardown)
        self.env = self.box.env({'PATH': os.environ['PATH'], 'LC_ALL': 'C', 'TERM': 'xterm',
                                 'SESSION_SCHEDULER_HOME': str(self.home)})
        self.panes = {}
        for name in ('manager', 'alpha', 'beta', 'gamma'):
            self.start(name)
            if name != 'manager':
                self.write_task(name)

    def tmux(self, *args):
        return self.box.tmux(*args, env=self.env, check=True, timeout=10).stdout.strip()

    def start(self, name):
        # Keep the pane PID stable between commands. A respawn is a different owner.
        pane = self.tmux('new-session', '-d', '-s', name, '-P', '-F', '#{pane_id}',
                         'bash', '-c', 'while read -r job; do bash "$job"; done')
        self.tmux('set-option', '-p', '-t', pane, '@name', name)
        self.panes[name] = pane

    def task_path(self, name):
        return self.home / 'tasks' / (name + '.json')

    def write_task(self, name, **changes):
        path = self.task_path(name)
        stamp = '2000-01-01T00:00:00Z'
        task = dict(id=name, assigner='manager', assignee=name, status='assigned',
                    reviewer='gamma', created_at=stamp, updated_at=stamp, depends_on=[],
                    history=[dict(event=event, ts=stamp, actor='manager', note='fixture')
                             for event in ('created', 'assigned')])
        task.update(changes)
        path.write_text(json.dumps(task))

    def call(self, actor, *args, tree=0, error=False, **env):
        job = self.root / uuid.uuid4().hex
        command = ['env', *[k + '=' + v for k, v in env.items()], 'bash',
                   str(SCRIPTS[tree] / 'task-resource.sh'), *args]
        job.write_text(shlex.join(command) + f' >{job}.out 2>{job}.err\n'
                       f'echo $? >{job}.tmp\nmv {job}.tmp {job}.rc\n')
        self.tmux('send-keys', '-t', self.panes[actor], str(job), 'Enter')
        deadline = time.monotonic() + 30
        while not job.with_suffix('.rc').exists():
            if time.monotonic() >= deadline:
                self.fail('private pane did not return')
            time.sleep(.02)
        out, err = (job.with_suffix(s).read_text() for s in ('.out', '.err'))
        self.assertEqual(int(job.with_suffix('.rc').read_text()), 2 if error else 0, (args, out, err))
        result = json.loads(out)
        if error:
            self.assertIn(result['state'], ('denied', 'unknown'))
        return result

    def test_fifo_and_cleanup(self):
        for tree in range(2):
            name = 'suite' + str(tree)
            def op(actor, verb, *args, **kw):
                return self.call(actor, verb, name, actor, *args, tree=tree, **kw)

            first = op('alpha', 'acquire')
            self.assertEqual(first['state'], 'granted')
            token = ['--generation', first['generation']]
            self.assertEqual(op('alpha', 'renew', *token)['state'], 'held')
            second = op('beta', 'acquire')
            self.assertEqual(second['state'], 'queued')
            self.assertEqual(op('beta', 'acquire')['generation'], second['generation'])
            third = op('gamma', 'acquire')
            self.assertEqual(third['state'], 'queued')
            self.assertEqual(op('alpha', 'cancel', *token)['state'], 'cancelling')
            for evidence in ([], ['--cleanup-confirmed', 'failed'], ['--cleanup-confirmed', '']):
                op('alpha', 'release', *token, *evidence, error=True)
            self.assertEqual(self.call('manager', 'status', name)['state'], 'cancelling')
            op('beta', 'release', *token, *CLEAN, error=True)
            self.call('beta', 'release', name, 'alpha', *token, *CLEAN, error=True)
            self.assertEqual(op('alpha', 'release', *token, *CLEAN)['state'], 'released')
            ready = self.call('manager', 'status', name, tree=1-tree)
            self.assertEqual(ready['state'], 'ready')
            self.assertEqual(ready['last_release']['cleanup'], CLEAN[1])
            self.assertEqual([x['task'] for x in ready['queue']], ['beta', 'gamma'])
            fresh = op('alpha', 'acquire')
            self.assertEqual(fresh['state'], 'queued')
            op('alpha', 'cancel', '--generation', fresh['generation'])
            later = ['--generation', third['generation']]
            self.assertEqual(op('gamma', 'acquire', *later)['state'], 'queued')
            self.assertEqual(op('beta', 'cancel', '--generation', second['generation'])['state'], 'cancelled')
            promoted = op('gamma', 'acquire', *later)
            self.assertEqual(promoted['state'], 'granted')
            self.assertNotEqual(promoted['generation'], later[1])
            op('gamma', 'cancel', *later, error=True)
            op('alpha', 'release', *token, *CLEAN, error=True)
            op('gamma', 'release', '--generation', promoted['generation'], *CLEAN)
            new = op('alpha', 'acquire')
            self.assertNotEqual(new['generation'], token[1])
            op('alpha', 'renew', *token, error=True)
            op('alpha', 'release', *token, *CLEAN, error=True)
            self.assertEqual(op('alpha', 'renew', '--generation', new['generation'])['state'], 'held')

    def test_contention(self):
        def request(item):
            i, actor = item
            return self.call(actor, 'acquire', 'build', actor, tree=i % 2)
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(request, enumerate(('alpha', 'beta', 'gamma'))))
        self.assertCountEqual([r['state'] for r in results], ['granted', 'queued', 'queued'])
        status = self.call('manager', 'status', 'build')
        self.assertEqual({e['generation'] for e in [status['owner'], *status['queue']]},
                         {r['generation'] for r in results})
        self.assertEqual(len(status['queue']), 2)
        self.assertEqual(self.call('alpha', 'acquire', 'other', 'alpha')['state'], 'granted')

    def test_failure_and_recovery(self):
        current = self.call('alpha', 'acquire', 'browser', 'alpha')
        queued = self.call('beta', 'acquire', 'browser', 'beta', tree=1)
        token = ['--generation', current['generation']]
        recover = ['recover', 'browser', 'alpha', *token]
        # Age a valid grant. A stale timestamp neither fences work nor advances the queue.
        path = self.home / 'resources/browser/state.json'
        state = json.loads(path.read_bytes())
        del state['checksum']
        state['owner']['updated'] = 1
        canonical = json.dumps(state, sort_keys=True, separators=(',', ':')).encode()
        path.write_text(json.dumps(dict(state, checksum=hashlib.sha256(canonical).hexdigest())))
        self.assertEqual(self.call('manager', 'status', 'browser')['state'], 'held')
        self.call('manager', *recover, *FENCED, *CLEAN, error=True)  # still live
        self.call('manager', *recover, *FENCED, *CLEAN, *RECONCILED, error=True)
        self.tmux('kill-session', '-t', 'alpha')
        self.start('alpha')
        self.call('alpha', 'release', 'browser', 'alpha', *token, *CLEAN, error=True)
        self.assertEqual(self.call('manager', 'status', 'browser')['state'], 'quarantined')
        self.call('gamma', *recover, *FENCED, *CLEAN, error=True)
        self.call('manager', *recover, *CLEAN, error=True)
        self.call('manager', *recover, *FENCED, error=True)
        self.call('manager', *recover[:-1], queued['generation'], *FENCED, *CLEAN, error=True)
        retry = ['acquire', 'browser', 'beta', '--generation', queued['generation']]
        self.assertEqual(self.call('beta', *retry)['state'], 'queued')
        self.assertEqual(self.call('manager', *recover, *FENCED, *CLEAN, tree=1)['state'], 'recovered')
        self.assertEqual(self.call('beta', *retry)['state'], 'granted')
        self.call('manager', *recover, *FENCED, *CLEAN, error=True)

    def test_live_stale_owner(self):
        for tree, status in enumerate(('assigned', 'done')):
            self.write_task('alpha')
            name = 'suite' + str(tree)
            claim = self.call('alpha', 'acquire', name, 'alpha', tree=tree)
            token = ['--generation', claim['generation']]
            history = json.loads(self.task_path('alpha').read_text())['history']
            if status == 'assigned':
                history.append(dict(event='blocked', actor='alpha', ts='2000-01-02T00:00:00Z'))
                history.append(dict(event='assigned', actor='manager', ts='2000-01-03T00:00:00Z'))
                self.write_task('alpha', status=status, assignee='beta', history=history)
                self.call('beta', 'release', name, 'alpha', *token, *CLEAN, error=True)
            else:
                history.append(dict(event='review', actor='alpha', ts='2000-01-02T00:00:00Z'))
                history.append(dict(event='done', actor='gamma', ts='2000-01-03T00:00:00Z'))
                self.write_task('alpha', status=status, history=history)
                for provider in range(2):
                    self.cleanup(provider, '--status', 'done', '--apply')
                    self.assertTrue(self.task_path('alpha').exists())
            self.assertEqual(self.call('manager', 'status', name)['state'], 'quarantined')
            self.call('alpha', 'release', name, 'alpha', *token, *CLEAN, error=True)
            recover = ['recover', name, 'alpha', *token, *FENCED, *CLEAN]
            self.call('manager', *recover, error=True)
            self.assertEqual(self.call('manager', *recover, *RECONCILED, tree=1-tree)['state'], 'recovered')

    def test_server_restart(self):
        claim = self.call('alpha', 'acquire', 'db', 'alpha')
        token = ['--generation', claim['generation']]
        recover = ['recover', 'db', 'alpha', *token, *FENCED, *CLEAN]
        original = self.box, self.env, self.panes
        self.box = Sandbox()
        self.addCleanup(self.box.teardown)
        self.env, self.panes = self.box.env(self.env), {}
        self.start('manager')
        self.call('manager', *recover, *RECONCILED, error=True)  # unrelated socket
        self.box, self.env, self.panes = original
        self.box.kill_server()
        self.start('manager')
        self.start('alpha')
        self.call('alpha', 'renew', 'db', 'alpha', *token, error=True)
        self.assertEqual(self.call('manager', 'status', 'db')['state'], 'quarantined')
        self.call('manager', *recover, error=True)
        self.assertEqual(self.call('manager', *recover, *RECONCILED, tree=1)['state'], 'recovered')

    def test_assignment_and_generation(self):
        self.call('beta', 'acquire', 'fixture', 'alpha', error=True)
        self.call('beta', 'acquire', 'fixture', 'alpha', error=True, SESSION_CHAT_PANE_NAME='alpha')
        self.call('alpha', 'acquire', '../fixture', 'alpha', error=True)
        self.call('alpha', 'acquire', 'fixture', '../alpha', error=True)
        before = self.task_path('alpha').read_bytes()
        first = self.call('alpha', 'acquire', 'fixture', 'alpha', tree=1)
        token = ['--generation', first['generation']]
        self.assertEqual(self.task_path('alpha').read_bytes(), before)
        self.tmux('set-option', '-p', '-t', self.panes['gamma'], '@name', 'alpha')
        self.call('alpha', 'renew', 'fixture', 'alpha', *token, error=True)
        self.assertEqual(self.call('manager', 'status', 'fixture')['state'], 'quarantined')
        self.tmux('set-option', '-p', '-t', self.panes['gamma'], '@name', 'gamma')
        self.assertEqual(self.call('alpha', 'renew', 'fixture', 'alpha', *token)['state'], 'held')
        self.call('alpha', 'acquire', 'other', 'alpha')
        self.call('alpha', 'release', 'other', 'alpha', *token, *CLEAN, error=True)
        waiter = self.call('beta', 'acquire', 'fixture', 'beta')
        waiting = ['--generation', waiter['generation']]
        # Same name, same timestamp, another assignment.
        for name in ('alpha', 'beta'):
            history = json.loads(self.task_path(name).read_text())['history']
            self.write_task(name, history=history + [history[-1]])
        self.call('alpha', 'renew', 'fixture', 'alpha', *token, error=True)
        self.call('alpha', 'release', 'fixture', 'alpha', *token, *CLEAN, error=True)
        self.call('beta', 'acquire', 'fixture', 'beta', *waiting, error=True)
        self.call('beta', 'cancel', 'fixture', 'beta', *waiting, error=True)
        self.assertEqual(self.call('manager', 'cancel', 'fixture', 'beta', *waiting)['state'], 'cancelled')
        self.assertEqual(self.call('manager', 'status', 'fixture')['state'], 'quarantined')

    def test_review_and_contract(self):
        data = json.loads(self.task_path('alpha').read_text())
        history = data['history']
        history.append(dict(event='review', actor='alpha', ts='2026-01-01T00:00:00Z'))
        self.write_task('alpha', status='review', history=history)
        self.call('alpha', 'acquire', 'suite', 'alpha', error=True)
        grant = self.call('gamma', 'acquire', 'suite', 'alpha', tree=1)
        self.assertEqual(grant['state'], 'granted')
        self.call('gamma', 'release', 'suite', 'alpha', '--generation', grant['generation'], *CLEAN)
        contract = dict(owner='manager', reviewer='gamma', version=1, generation=1, phase='uncertain', delivery='unknown')
        history = history[:1] + [dict(event='dispatching', actor='manager', ts='2026-01-01T00:00:00Z')]
        self.write_task('alpha', contract=contract, history=history)
        self.call('alpha', 'acquire', 'suite', 'alpha', error=True)
        contract.update(phase='idle', delivery='delivered')
        self.write_task('alpha', contract=contract, history=history)
        current = self.call('alpha', 'acquire', 'suite', 'alpha')
        token = ['--generation', current['generation']]
        self.assertEqual(self.call('alpha', 'renew', 'suite', 'alpha', *token, tree=1)['state'], 'held')
        contract['generation'] += 1
        self.write_task('alpha', contract=contract, history=history)
        self.call('alpha', 'release', 'suite', 'alpha', *token, *CLEAN, error=True)

    def test_unknown_store_and_lock(self):
        self.call('alpha', 'acquire', 'db', 'alpha', error=True, SESSION_SCHEDULER_HOME='')
        resources = self.home / 'resources'
        self.assertFalse(resources.exists())
        resources.symlink_to(self.root)
        self.call('alpha', 'acquire', 'db', 'alpha', error=True)
        self.assertFalse((self.root / 'db').exists())
        resources.unlink()
        resources.mkdir(mode=0o700)
        lock = resources / 'db.lock'
        lock.mkdir(mode=0o700)
        (lock / 'pid').write_text(str(os.getpid()))
        (lock / 'pid').chmod(0o600)
        self.call('alpha', 'acquire', 'db', 'alpha', tree=1, error=True, SESSION_SCHEDULER_LOCK_TIMEOUT_SECS='0')
        self.assertEqual(self.call('alpha', 'acquire', 'other', 'alpha', tree=1)['state'], 'granted')
        self.assertFalse((resources / 'db').exists())
        (lock / 'pid').unlink()
        (lock / 'pid').symlink_to(self.task_path('alpha'))
        self.call('alpha', 'acquire', 'db', 'alpha', error=True)
        (lock / 'pid').unlink()
        lock.rmdir()
        self.assertEqual(self.call('alpha', 'acquire', 'db', 'alpha')['state'], 'granted')

    def cleanup(self, tree, *args, ok=True):
        duration = '1d' if tree else '1'
        r = subprocess.run(['bash', str(SCRIPTS[tree] / 'tasks-clean.sh'), '--older-than', duration, *args],
                           env=self.env, capture_output=True, text=True, timeout=35)
        self.assertEqual(r.returncode == 0, ok, (r.stdout, r.stderr))
        return r.stdout

    def test_cleanup(self):
        for tree in range(2):
            with self.subTest(tree=tree):
                for name in ('alpha', 'beta', 'gamma'):
                    self.write_task(name)
                old = self.cleanup(tree).split('Preview SHA256\t')[1].splitlines()[0]
                name = 'db' + str(tree)
                first = self.call('alpha', 'acquire', name, 'alpha', tree=1-tree)
                other = self.call('beta', 'acquire', name, 'beta', tree=tree)
                self.cleanup(tree, '--apply', '--preview-sha256', old, ok=False)
                self.assertTrue(self.task_path('gamma').exists())
                preview = self.cleanup(tree)
                for task in ('alpha', 'beta'):
                    self.assertIn('kept ' + task, preview)
                current = preview.split('Preview SHA256\t')[1].splitlines()[0]
                self.cleanup(tree, '--apply', '--preview-sha256', current)
                self.assertFalse(self.task_path('gamma').exists())
                self.call('beta', 'cancel', name, 'beta', '--generation', other['generation'])
                self.call('alpha', 'release', name, 'alpha', '--generation', first['generation'], *CLEAN)
                self.cleanup(tree, '--apply')
                for task in ('alpha', 'beta'):
                    self.assertFalse(self.task_path(task).exists())

    def test_reserved_dependencies(self):
        # Separate chains distinguish a holder's prerequisites from a waiter's.
        chains = {'alpha': ['parent1', 'base1'], 'beta': ['parent2', 'base2']}
        protected = set(chains) | {key for chain in chains.values() for key in chain}
        for tree in range(2):
            for bare in (False, True):
                with self.subTest(tree=tree, bare=bare):
                    for actor, (parent, base) in chains.items():
                        self.write_task(actor, depends_on=[parent])
                        for key, deps in ((parent, [base]), (base, [])):
                            self.write_task(key, depends_on=deps)
                            path = self.task_path(key)
                            task = json.loads(path.read_bytes())
                            task['status'] = 'done'
                            task['history'].append(dict(event='done', actor=key, ts=task['updated_at']))
                            path.write_text(json.dumps(task))
                    self.write_task('gamma')
                    owner = self.call('alpha', 'acquire', 'db', 'alpha', tree=tree)
                    waiter = self.call('beta', 'acquire', 'db', 'beta', tree=1-tree)
                    self.assertEqual((owner['state'], waiter['state']), ('granted', 'queued'))
                    preview = self.cleanup(tree)
                    digest = preview.split('Preview SHA256\t')[1].splitlines()[0]
                    flags = [] if bare else ['--preview-sha256', digest]
                    self.cleanup(tree, '--apply', *flags)
                    survivors = {p.stem for p in (self.home / 'tasks').glob('*.json')}
                    self.call('beta', 'cancel', 'db', 'beta', '--generation', waiter['generation'])
                    self.call('alpha', 'release', 'db', 'alpha', '--generation', owner['generation'], *CLEAN)
                    self.cleanup(tree, '--apply')
                    self.assertFalse(list((self.home / 'tasks').glob('*.json')))
                    self.assertNotIn('gamma', survivors)
                    self.assertEqual(survivors, protected)
                    for key in protected:
                        self.assertIn('kept ' + key + ' ', preview)

    def test_dependency_added_at_lock(self):
        # Change the surviving parent after selection, at the first lock
        # attempt. Only gamma was selected. No selected file changes.
        shim = self.root / 'mkdir'
        shim.write_text("""#!/bin/sh
for path do
    if [ "$path" = "$SESSION_SCHEDULER_HOME/locks/gamma.lock" ] && [ -f "$SESSION_SCHEDULER_HOME/pending" ]; then
        mv "$SESSION_SCHEDULER_HOME/pending" "$SESSION_SCHEDULER_HOME/tasks/beta.json" || exit 1
    fi
done
exec /bin/mkdir "$@"
""")
        shim.chmod(0o700)
        self.env['PATH'] = str(self.root) + os.pathsep + self.env['PATH']
        self.write_task('alpha', depends_on=['beta'])
        grant = self.call('alpha', 'acquire', 'build', 'alpha')
        for tree in range(2):
            for bare in (False, True):
                with self.subTest(tree=tree, bare=bare):
                    self.write_task('beta')
                    self.write_task('gamma')
                    preview = self.cleanup(tree)
                    digest = preview.split('Preview SHA256\t')[1].splitlines()[0]
                    parent = json.loads(self.task_path('beta').read_bytes())
                    pending = self.home / 'pending'
                    pending.write_text(json.dumps(dict(parent, depends_on=['gamma'])))
                    pending.chmod(0o600)
                    flags = [] if bare else ['--preview-sha256', digest]
                    self.cleanup(tree, '--apply', *flags, ok=bare)
                    self.assertFalse(pending.exists())
                    self.assertTrue(self.task_path('gamma').exists())
        self.call('alpha', 'release', 'build', 'alpha', '--generation', grant['generation'], *CLEAN)
        self.cleanup(0, '--apply')
        self.assertFalse(self.task_path('gamma').exists())

    def test_damage_and_timeout(self):
        claim = self.call('alpha', 'acquire', 'db', 'alpha')
        path = self.home / 'resources/db/state.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        before = path.read_bytes()
        bad = json.loads(before)
        bad['owner'] = None
        for data in (b'{', b'{}', json.dumps(bad).encode(), before + before):
            path.write_bytes(data)
            self.call('beta', 'acquire', 'db', 'beta', tree=1, error=True)
            self.assertEqual(self.call('manager', 'status', 'db', error=True)['state'], 'unknown')
            for tree in range(2):
                self.cleanup(tree, '--apply', ok=False)
                self.assertTrue(self.task_path('alpha').exists())
            self.assertEqual(path.read_bytes(), data)
        path.unlink()
        self.call('beta', 'acquire', 'db', 'beta', error=True)
        path.symlink_to(self.task_path('beta'))
        self.call('beta', 'acquire', 'db', 'beta', error=True)
        path.unlink()
        path.write_bytes(before)
        path.chmod(0o600)
        lock = self.home / 'locks/alpha.lock'
        lock.mkdir(mode=0o700)
        (lock / 'pid').write_text(str(os.getpid()))
        (lock / 'pid').chmod(0o600)
        self.call('alpha', 'renew', 'db', 'alpha', '--generation', claim['generation'],
                  error=True, SESSION_SCHEDULER_LOCK_TIMEOUT_SECS='0')
        self.assertEqual(path.read_bytes(), before)
        (lock / 'pid').unlink()
        lock.rmdir()
        self.assertEqual(self.call('alpha', 'renew', 'db', 'alpha', '--generation', claim['generation'])['state'], 'held')


if __name__ == '__main__':
    unittest.main()
