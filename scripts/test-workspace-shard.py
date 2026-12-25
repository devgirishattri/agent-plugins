#!/usr/bin/env python3
"""Run one shard of the Workspace Python tests: test-workspace-shard.py INDEX/COUNT [--list].

The files come from run_python_files in test-session-workspace.sh, so a file
added there is sharded too. Every invocation first checks that the shards
together hold each test exactly once.
"""
import importlib.util
from pathlib import Path
import re
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/session-workspace/scripts"


def test_files():
    body = (SCRIPTS / "test-session-workspace.sh").read_text()
    function = re.search(r"^run_python_files\(\) \{\n(.*?)^\}", body, re.M | re.S)
    names = re.findall(r'python3 -B "\$HERE/(test-[\w-]+\.py)"', function[1]) if function else []
    if not names:
        raise SystemExit("ERROR: no Python test files found in run_python_files")
    return names


def test_ids(name):
    spec = importlib.util.spec_from_file_location(name[:-3].replace("-", "_"), SCRIPTS / name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    loader = unittest.TestLoader()
    ids = []
    pending = [loader.loadTestsFromModule(module)]
    while pending:
        item = pending.pop(0)
        if isinstance(item, unittest.TestSuite):
            pending[:0] = list(item)
        else:
            ids.append(f"{type(item).__name__}.{item._testMethodName}")
    if loader.errors or not ids:
        raise SystemExit(f"ERROR: cannot load the tests of {name}: {loader.errors}")
    return ids


def split(tests, count):
    return [tests[index::count] for index in range(count)]


def main():
    match = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", sys.argv[1] if len(sys.argv) > 1 else "")
    if not match or int(match[1]) > int(match[2]) or sys.argv[2:] not in ([], ["--list"]):
        raise SystemExit("usage: test-workspace-shard.py INDEX/COUNT [--list]")
    index, count = int(match[1]), int(match[2])
    sys.path.insert(0, str(SCRIPTS))
    sys.dont_write_bytecode = True
    tests = [(name, test) for name in test_files() for test in test_ids(name)]
    shards = split(tests, count)
    if len(set(tests)) != len(tests) or sorted(sum(shards, [])) != sorted(tests):
        raise SystemExit("ERROR: the shards do not hold every test exactly once")
    shard = shards[index - 1]
    print(f"shard {index}/{count}: {len(shard)} of {len(tests)} tests", flush=True)
    if sys.argv[2:]:
        print(*(f"{name} {test}" for name, test in shard), sep="\n")
        return 0
    failed = []
    for name in dict.fromkeys(name for name, _ in shard):
        chosen = [test for file, test in shard if file == name]
        print(f"== {name}: {len(chosen)} tests", flush=True)
        if subprocess.run([sys.executable, "-B", str(SCRIPTS / name), "-v", *chosen]).returncode:
            failed.append(name)
    if failed:
        print("FAILED:", *failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
