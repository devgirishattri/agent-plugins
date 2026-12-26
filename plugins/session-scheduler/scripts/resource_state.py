"""Private resource records shared by task-resource and cleanup selection."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
ID = re.compile(r'[A-Za-z0-9_-]+')
ACTOR = re.compile(r'[A-Za-z0-9_.-]+')
TOKEN = re.compile(r'[0-9a-f]{32}')
DIGEST = re.compile(r'[0-9a-f]{64}')


def check(condition, message='invalid resource record'):
    if not condition:
        raise ValueError(message)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def unique_object(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), 'duplicate key in ledger')
    return result


def private(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    check(kind and info.st_uid == os.getuid() and not info.st_mode & 0o077, 'unsafe ledger entry')


def read(path):
    private(path)
    value = json.loads(path.read_bytes(), object_pairs_hook=unique_object)
    check(isinstance(value, dict), 'expected a ledger object')
    return value


def validate(claim):
    check(set(claim) == {'task', 'actor', 'pane', 'assigner', 'assignment', 'generation', 'updated',
                         'position', 'history', 'cancelling'})
    check(matches(ID, claim['task']) and matches(ACTOR, claim['actor']) and matches(ACTOR, claim['assigner'])
          and re.fullmatch(r'[0-9]+\.[0-9]+:%[0-9]+:[0-9]+:[0-9a-f]{64}', claim['pane'])
          and matches(TOKEN, claim['generation'])
          and matches(DIGEST, claim['assignment']) and matches(DIGEST, claim['history'])
          and type(claim['position']) is int and claim['position'] > 0
          and type(claim['updated']) is int and claim['updated'] > 0 and type(claim['cancelling']) is bool)


def load_state(home, name, folder):
    try:
        private(folder, directory=True)
    except FileNotFoundError:
        return dict(version=1, home=str(home), resource=name, owner=None, queue=[], last_release=None)
    # A directory without its state file is an incomplete transaction, never a free resource.
    state = read(folder / 'state.json')
    check(state.pop('checksum') == digest(state), 'damaged resource record')
    check(set(state) == {'version', 'home', 'resource', 'owner', 'queue', 'last_release'}
          and type(state['version']) is int and state['version'] == 1
          and state['home'] == str(home) and state['resource'] == name
          and isinstance(state['queue'], list))
    claims = list(state['queue'])
    if state['owner'] is not None:
        claims.append(state['owner'])
    for claim in claims:
        validate(claim)
    check(all(not c['cancelling'] for c in state['queue']))
    for key in ('generation', 'task'):
        check(len({c[key] for c in claims}) == len(claims))
    last = state['last_release']
    if last is not None:
        check(set(last) == {'task', 'generation', 'actor', 'owner', 'cleanup', 'fenced', 'reconciled', 'at'}
              and matches(ID, last['task']) and matches(TOKEN, last['generation'])
              and matches(ACTOR, last['actor']) and matches(ACTOR, last['owner'])
              and matches(DIGEST, last['cleanup']) and type(last['at']) is int
              and (last['fenced'] is None or matches(DIGEST, last['fenced']))
              and (last['reconciled'] is None or matches(DIGEST, last['reconciled'])))
    else:
        check(state['owner'] is not None)
    return state


def retained_tasks(home):
    """Rebuild the protected set for each preview and under-lock selection."""
    root = home / 'resources'
    try:
        private(root, directory=True)
    except FileNotFoundError:
        return set()
    retained = set()
    for folder in root.iterdir():
        if folder.name.endswith('.lock') or folder.name.startswith('.release.'):
            continue  # transient Scheduler lock directories
        check(NAME.fullmatch(folder.name))
        state = load_state(home, folder.name, folder)
        check(state['owner'] or state['last_release'], 'missing resource record')
        if state['owner']:
            retained.add(state['owner']['task'])
        retained.update(c['task'] for c in state['queue'])

    # Walk from both owners and waiters before applying any cleanup filters.
    # A prerequisite can itself refer to older tasks. Visit each only once.
    pending = list(retained)
    while pending:
        key = pending.pop()
        task = read(home / 'tasks' / (key + '.json'))
        deps = task.get('depends_on', [])
        check(task['id'] == key and isinstance(deps, list), 'invalid reserved task')
        for dep in deps:
            # Codex also permits dotted task identifiers. Never follow a path.
            check(isinstance(dep, str) and dep not in ('.', '..') and re.fullmatch(r'[A-Za-z0-9_.-]+', dep),
                  'invalid reservation dependency')
            if dep not in retained:
                retained.add(dep)
                pending.append(dep)
    return retained


if __name__ == '__main__':
    try:
        for task in sorted(retained_tasks(Path(os.environ['SESSION_SCHEDULER_HOME']).resolve(strict=True))):
            print(task)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        sys.exit('ERROR: cannot verify resource reservations. Inspect the ledger before cleanup.')
