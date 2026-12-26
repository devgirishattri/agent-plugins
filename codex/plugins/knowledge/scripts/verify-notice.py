#!/usr/bin/env python3
"""Exit 0 only when the submitted prompt is one whole Session Chat delivery.

Reads the UserPromptSubmit JSON on stdin. Before a live paste, Session Chat
writes <messages>/notices/<id>-<recipient> with the SHA-256 of the recipient
name, a newline and the exact envelope. This prompt is verified when it hashes
to an unused notice for this pane that is at most 10 minutes old. Any other
text, and any doubt or error, exits nonzero so that recall runs as usual.

The store comes only from the inherited SESSION_CHAT_TARGET_MESSAGES_DIR. No
path in the prompt is opened. The only write removes this pane's notices for
the IDs that the prompt contains, so a later copy of the text is not verified.
Queues, ledgers and task files are never touched.
"""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time

MAX_AGE = 600  # seconds


def pane_name():
    """Name the tmux pane that owns this process, as Session Chat does."""
    def rows(*command):
        return subprocess.run(command, capture_output=True, text=True, check=True,
                              timeout=5).stdout.splitlines()
    panes = dict(row.split(" ", 1) for row in rows("tmux", "list-panes", "-a", "-F", "#{pane_pid} #{@name}"))
    parents = dict(row.split() for row in rows("/bin/ps", "-A", "-o", "pid=,ppid="))
    pid = str(os.getpid())
    while pid not in panes:
        pid = parents.pop(pid)  # KeyError: no pane owns this process
    name = panes[pid]
    claimed = os.environ.get("SESSION_CHAT_PANE_NAME") or name
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or claimed != name:
        raise ValueError("unverified pane name")
    return name


def private(info):
    return info.st_uid == os.geteuid() and not info.st_mode & 0o077


def private_dir(path, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    if not private(os.fstat(fd)):
        raise PermissionError(path)
    return fd


def main():
    prompt = json.load(sys.stdin.buffer)["prompt"].strip()
    ids = dict.fromkeys(re.findall(r"\bid:([a-f0-9]{16})\b", prompt))
    if not ids:
        return 1
    notices = private_dir("notices", private_dir(os.environ["SESSION_CHAT_TARGET_MESSAGES_DIR"]))
    name = pane_name()
    digest = hashlib.sha256(f"{name}\n{prompt}".encode()).hexdigest() + "\n"
    verified = False
    for uid in ids:
        leaf = f"{uid}-{name}"
        try:
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=notices)
        except OSError:
            continue
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            data = stream.read(len(digest) + 1)
        os.unlink(leaf, dir_fd=notices)  # One use. A second reader fails here.
        if (stat.S_ISREG(info.st_mode) and private(info) and info.st_nlink == 1
                and 0 <= time.time() - info.st_mtime <= MAX_AGE and data == digest.encode()):
            verified = True
    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main())
