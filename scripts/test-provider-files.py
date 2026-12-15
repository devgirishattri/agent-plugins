#!/usr/bin/env python3
"""Compare shipped files at the same relative path in the two plugin trees."""

import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
POLICY = "scripts/provider-file-differences.txt"

# These subtrees ship together. Check membership too, so deleting one copy
# cannot evade comparison. Elsewhere the release checks handle provider
# layouts, renamed commands and the required public capabilities.
MIRRORS = (
    "knowledge/scripts/",
    "session-scheduler/diagnostics/",
    "session-scheduler/scripts/review/",
    "session-walkthrough/examples/",
    "session-walkthrough/scripts/",
    "session-walkthrough/skills/session-walkthrough/references/",
    "session-workspace/scripts/",
    "session-workspace/templates/",
)


def inventory(root, prefix):
    # Include new files before staging. Ignore local products such as .pyc
    # files. Read the worktree below, never the index's copy of the bytes.
    if not (root / ".git").exists():  # Also support extracted release archives.
        tree = root / prefix
        return {p.relative_to(tree).as_posix() for p in tree.rglob("*")
                if (p.is_symlink() or p.is_file()) and "__pycache__" not in p.parts}
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", prefix],
        cwd=root,
    )
    return {os.fsdecode(name)[len(prefix):] for name in names.split(b"\0") if name}


def check(root):
    different = set()
    errors = []
    for line in (root / POLICY).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        if line in different:
            errors.append(f"{line}: remove duplicate entry from {POLICY}")
        different.add(line)

    claude = inventory(root, "plugins/")
    codex = inventory(root, "codex/plugins/")
    common = claude & codex
    for path in sorted(different - common):
        errors.append(f"{path}: missing pair, restore the files or remove the stale entry from {POLICY}")
    for path in sorted(claude ^ codex):
        if path.startswith(MIRRORS):
            errors.append(f"{path}: missing mirror, restore the other provider's copy")

    for path in sorted(common):
        left, right = root / "plugins" / path, root / "codex/plugins" / path
        if any(p.is_symlink() or not p.is_file() for p in (left, right)):
            errors.append(f"{path}: restore a regular file in each provider tree")
        elif left.read_bytes() == right.read_bytes():
            if path in different:
                errors.append(f"{path}: copies match, remove the stale entry from {POLICY}")
        elif path not in different:
            errors.append(f"{path}: copies differ, sync both or document an intentional difference in {POLICY}")

    if not common:
        errors.append("No provider file pairs found. Check both plugin roots.")
    if errors:
        raise SystemExit("\n".join(errors))
    return (f"OK: {len(common)} provider file pairs, {len(common - different)} identical, "
            f"{len(different)} recorded differences")


def controls():
    """Exercise discovery and comparison on a new pair of binary files."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        policy = root / POLICY
        policy.parent.mkdir()
        policy.write_text("")
        path = "example/extra/new file.bin"
        left, right = root / "plugins" / path, root / "codex/plugins" / path

        def rejects(reason):
            try:
                check(root)
            except SystemExit as error:
                if f"{path}: {reason}" in str(error):
                    return
                raise
            raise SystemExit(f"Provider file control failed to detect {reason}")

        for file in (left, right):
            file.parent.mkdir(parents=True)
            file.write_bytes(b"\x00\xfe")
        check(root)
        right.write_bytes(b"\x00\xff")
        rejects("copies differ")
        policy.write_text(path + "\n")
        check(root)
        policy.write_text((path + "\n") * 2)
        rejects("remove duplicate")
        policy.write_text(path + "\n")
        right.write_bytes(left.read_bytes())
        rejects("copies match")
        right.unlink()
        rejects("missing pair")
        policy.write_text("")
        right.write_bytes(left.read_bytes())
        check(root)
        path = "session-walkthrough/examples/new.html"
        extra = root / "plugins" / path
        extra.parent.mkdir(parents=True)
        extra.write_text("example")
        rejects("missing mirror")
        twin = root / "codex/plugins" / path
        twin.parent.mkdir(parents=True)
        twin.write_bytes(extra.read_bytes())
        check(root)


if __name__ == "__main__":
    controls()
    print(check(ROOT))
