"""Optional project-local FIFO reservations. Only the ledger changes.

The verified caller attests to external cleanup. No operation inspects or
controls the work itself. The local account, tmux and Scheduler are trusted.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from resource_state import ACTOR, DIGEST, ID, NAME, TOKEN, check, digest, load_state, matches, private, read


class Denied(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Denied(message)


# One short Scheduler transaction. The resource lock lives outside the task
# lock namespace. No task operation takes a resource lock in the other order.
# Keep the Bash holder alive until the atomic publication is complete.
LOCK = r'''
source "$1" || exit 1
require_jq && resolve_pane_actor >/dev/null && ensure_dirs || exit 1
if declare -F acquire_task_lock >/dev/null; then
  take() { acquire_task_lock "$1"; }
  drop() { release_task_lock "$1"; }
else
  take() { task_lock "$1"; }
  drop() { task_unlock "$1"; }
fi
root="$SCHEDULER_DIR/resources"
[ ! -L "$root" ] && mkdir -p "$root" && [ -d "$root" ] && [ -O "$root" ] || exit 1
resource() { local LOCKS_DIR="$root"; "$@"; }
resource take "$2" || exit 1
trap 'resource drop "$2" || exit 1' EXIT
if [ -n "$3" ]; then
  take "$3" || exit 1
  trap 'failure=0; drop "$3" || failure=1; resource drop "$2" || failure=1; [ "$failure" = 0 ] || exit 1' EXIT
fi
resolve_pane_actor --with-id || exit 1
IFS= read -r release || exit 1
'''


@contextmanager
def locked(home, name, task):
    check(home.is_absolute() and home.resolve() == home, 'inherit an absolute canonical SESSION_SCHEDULER_HOME')
    check(home.is_dir() and (home / 'tasks').is_dir(), 'missing scheduler ledger')
    root = home / 'resources'
    for directory, key in ((root, name), (home / 'locks', task)):
        if key:
            try:
                if directory == root:
                    private(root, directory=True)
                lock = directory / (key + '.lock')
                private(lock, directory=True)
                private(lock / 'pid')
            except FileNotFoundError:
                pass  # the holder can release between checks
    with subprocess.Popen(['bash', '-c', LOCK, 'resource-lock', str(HERE / 'lib.sh'), name, task or ''],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            identity = process.stdout.readline().strip().split('\t')
            check(len(identity) == 2, 'actor, store or lock unavailable')
            private(root, directory=True)
            yield identity, process
        finally:
            process.communicate('release\n')
            check(process.returncode == 0, 'lock or identity check failed, inspect status before retrying')


def panes(identity):
    fmt = '#{socket_path}\t#{pid}.#{start_time} #{pane_id} #{pane_pid} #{pane_dead} #{@name}'
    output = subprocess.run(['tmux', 'list-panes', '-a', '-F', fmt], text=True, capture_output=True,
                            check=True, timeout=5).stdout
    live = {}
    for line in output.splitlines():
        socket, row = line.split('\t', 1)
        server, pane, pid, dead, name = row.split(' ', 4)
        check(socket.startswith('/'), 'unverified tmux socket')
        check(re.fullmatch(r'[0-9]+\.[0-9]+', server) and re.fullmatch(r'%[0-9]+', pane) and pid.isdigit() and dead in ('0', '1')
              and pane not in live, 'ambiguous tmux identity')
        if dead == '0':
            live[pane] = (name, ':'.join((server, pane, pid, digest(socket))))
    actor, pane = identity
    check([p for p in live if live[p][0] == actor] == [pane], 'missing or duplicate actor')
    return live[pane], live


def task_record(home, task):
    data = read(home / 'tasks' / (task + '.json'))
    check(data['id'] == task and matches(ACTOR, data['assigner']) and matches(ACTOR, data['assignee'])
          and isinstance(data['history'], list) and data['history']
          and all(isinstance(e, dict) and isinstance(e['event'], str) and isinstance(e['ts'], str)
                  and e['ts'] for e in data['history'])
          and data['history'][0]['event'] == 'created', 'invalid task or assignment history')
    meta = data.get('meta', {})
    check(all(row.get('scheduler_home', str(home)) == str(home) for row in (meta, data)), 'wrong scheduler home')
    check(data['status'] in ('assigned', 'review', 'blocked', 'done'), 'unknown task stage')
    if 'contract' in data:
        c = data['contract']
        check(type(c['version']) is int and c['version'] == 1
              and type(c['generation']) is int and c['generation'] > 0
              and c['generation'] == sum(e['event'] == 'dispatching' for e in data['history'])
              and c['owner'] == data['assigner'] and c['reviewer'] == data['reviewer']
              and matches(ACTOR, c['reviewer']), 'invalid contract binding')
    else:
        check(data['history'][-1]['event'] == data['status'], 'inconsistent task history')
    return data


def assignment(data):
    """Bind to the event position as well as its content. Two assignments can
    have the same timestamp, actor and text. Ignore later notification writes."""
    status = data['status']
    require(status in ('assigned', 'review'), 'task has no active assignment')
    reviewer = status == 'review'
    actor = data['reviewer'] if reviewer else data['assignee']
    check(matches(ACTOR, actor), 'missing task actor')
    generation = None
    if 'contract' in data:
        c = data['contract']
        generation = c['generation']
        require(c['phase'] == 'idle' and c['delivery'] == 'delivered'
                and (not reviewer or c['review_delivery'] == 'delivered'), 'contract delivery or operation unresolved')
        event = 'review-dispatching' if reviewer else 'dispatching'
    else:
        event = status
        check(any(e['event'] == 'assigned' for e in data['history'])
              and (not reviewer or data['history'][-1]['actor'] == data['assignee']), 'inconsistent assignment history')
    history = data['history']
    pos = max(i for i, e in enumerate(history) if e['event'] == event) + 1
    return actor, digest([data['id'], data['assigner'], data['assignee'], actor, status, generation, history[:pos]]), pos


def publish(folder, state, lock):
    folder.mkdir(mode=0o700, exist_ok=True)
    private(folder, directory=True)
    tmp = folder / (uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('x', encoding='utf-8') as handle:
            json.dump(dict(state, checksum=digest(state)), handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        check(lock.poll() is None, 'lost scheduler lock')
        os.replace(tmp, folder / 'state.json')
    finally:
        tmp.unlink(missing_ok=True)


def has_current_assignment(claim, data, identity):
    actor, binding, _ = assignment(data)
    return (actor, claim['pane']) == identity and claim['actor'] == actor and claim['assignment'] == binding


def status(state, home, live):
    owner, queue = state['owner'], state['queue']
    head = owner or (queue[0] if queue else None)
    result = 'free'
    if head:
        result = 'ready' if not owner else 'cancelling' if owner['cancelling'] else 'held'
        data = task_record(home, head['task'])
        try:
            if (sum(actor == head['actor'] for actor, _ in live.values()) != 1 or
                    not has_current_assignment(head, data, live.get(head['pane'].split(':')[1]))):
                result = 'quarantined'
        except Denied:
            result = 'quarantined'
    return dict(state=result, resource=state['resource'], owner=owner, queue=queue, last_release=state['last_release'])


def change(args, state, data, identity, live):
    actor, pane = identity
    queue, owner = state['queue'], state['owner']
    action, task = args.operation, args.task
    claim = next((c for c in queue if c['task'] == task), None)
    if owner and owner['task'] == task:
        claim = owner
    if args.generation:
        require(claim and args.generation == claim['generation'], 'stale or mismatched claim generation')
    now = int(time.time())
    if claim is None:
        require(action == 'acquire', 'claim not found')
        expected, binding, pos = assignment(data)
        require(actor == expected, 'only the current task actor may request a resource')
        claim = dict(task=task, actor=actor, pane=pane, assigner=data['assigner'], assignment=binding,
                     generation=uuid.uuid4().hex, updated=now, position=pos,
                     history=digest(data['history'][:pos]), cancelling=False)
        if not owner and not queue:
            state['owner'] = claim
            return 'granted', claim
        queue.append(claim)
        return 'queued', claim

    if action == 'recover' or (action == 'cancel' and claim is not owner and actor == claim['assigner']):
        # An earlier assignment must remain visible in the same task's history.
        if 'contract' in data:
            require(data['contract']['phase'] == 'idle', 'reconcile the task contract first')
        if data['status'] in ('assigned', 'review'):
            assignment(data)
        require(actor == claim['assigner'] == data['assigner'] and
                pane.split(':')[3] == claim['pane'].split(':')[3] and
                digest(data['history'][:claim['position']]) == claim['history'],
                'requires the original task assigner and matching task history')
    else:
        require(has_current_assignment(claim, data, identity), 'stale assignment or wrong pane')
    if claim is not owner:
        if action == 'cancel':
            queue.remove(claim)
            return 'cancelled', claim
        require(action == 'acquire', 'only the active holder may do that')
        if not owner and claim is queue[0] and args.generation:
            state['owner'] = queue.pop(0)
            # A delayed cancellation or release for a ticket cannot touch the grant.
            claim['generation'] = uuid.uuid4().hex
            claim['updated'] = now
            return 'granted', claim
        return 'queued', claim

    if action in ('cancel', 'renew', 'acquire'):
        if action == 'cancel':
            claim['cancelling'] = True
        elif action == 'renew':
            require(not claim['cancelling'], 'cancelled work requires cleanup')
            claim['updated'] = now
        return ('cancelling' if claim['cancelling'] else 'held'), claim

    if action == 'recover':
        # Reassignment alone cannot fence a job. Neither can the disappearance
        # of the entire tmux server. Require a separate reconciliation record.
        restarted = pane.split(':')[0] != claim['pane'].split(':')[0]
        still_live = any(current == claim['pane'] for _, current in live.values())
        if still_live:
            ended = data['status'] in ('blocked', 'done')
            require((ended and len(data['history']) > claim['position']) or
                    (not ended and assignment(data)[2] > claim['position']), 'original owner is still active')
        if restarted or still_live:
            require(args.reconciled, 'inspect the prior job, task and tmux identity, then supply --reconciled SHA256')
        refs = [r for r in (args.owner_fenced, args.cleanup_confirmed, args.reconciled) if r]
        require(len(set(refs)) == len(refs), 'provide separate evidence for each observation')
    state['last_release'] = dict(task=task, generation=claim['generation'], owner=claim['actor'], actor=actor,
                                 cleanup=args.cleanup_confirmed, fenced=args.owner_fenced,
                                 reconciled=args.reconciled, at=now)
    state['owner'] = None
    return ('recovered' if action == 'recover' else 'released'), claim


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Denied('invalid arguments, see task-resource --help')


def parse():
    parser = Parser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest='operation', required=True)
    for verb in ('status', 'acquire', 'renew', 'cancel', 'release', 'recover'):
        p = sub.add_parser(verb, allow_abbrev=False)
        p.add_argument('name')
        if verb != 'status':
            p.add_argument('task')
            p.add_argument('--generation', required=verb != 'acquire')
        if verb in ('release', 'recover'):
            p.add_argument('--cleanup-confirmed', required=True, metavar='SHA256')
        if verb == 'recover':
            p.add_argument('--owner-fenced', required=True, metavar='SHA256')
            p.add_argument('--reconciled', metavar='SHA256')
    parser.set_defaults(task=None, generation=None, owner_fenced=None, cleanup_confirmed=None, reconciled=None)
    args = parser.parse_args()
    for flag in ('--generation', '--cleanup-confirmed', '--owner-fenced', '--reconciled'):
        require(sum(arg.split('=')[0] == flag for arg in sys.argv[1:]) <= 1, 'repeated option')
    require(matches(NAME, args.name), 'invalid resource name')
    if args.task is not None:
        require(matches(ID, args.task), 'invalid task ID')
    if args.generation is not None:
        require(matches(TOKEN, args.generation), 'invalid resource generation')
    for ref in (args.owner_fenced, args.cleanup_confirmed, args.reconciled):
        if ref is not None:
            require(matches(DIGEST, ref) and len(set(ref)) > 1, 'expected an evidence SHA-256')
    return args


def main():
    os.umask(0o077)
    args = parse()
    home = Path(os.environ.get('SESSION_SCHEDULER_HOME', ''))
    folder = home / 'resources' / args.name
    with locked(home, args.name, args.task) as (verified, lock):
        identity, live = panes(verified)
        state = load_state(home, args.name, folder)
        if args.operation == 'status':
            return status(state, home, live)
        data = task_record(home, args.task)
        before = digest(state)
        result, claim = change(args, state, data, identity, live)
        if digest(state) != before:
            publish(folder, state, lock)
        return dict(state=result, resource=args.name, task=args.task, generation=claim['generation'])


if __name__ == '__main__':
    try:
        print(json.dumps(main(), sort_keys=True))
    except Denied as exc:
        print(json.dumps(dict(state='denied', error=str(exc))))
        sys.exit(2)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError, subprocess.SubprocessError):
        print(json.dumps(dict(state='unknown', error='inspect the ledger, identity and locks before retrying')))
        sys.exit(2)
