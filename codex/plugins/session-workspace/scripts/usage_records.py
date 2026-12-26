"""Read one explicitly supplied native transcript. Keep only measurements and opaque IDs."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat


MAX_FILE = 64 * 1024 * 1024
MAX_LINE = 4 * 1024 * 1024
MAX_ITEMS = 100_000


def open_source(path, *, directory=False):
    """Open a binary stream, or return a directory descriptor for the caller to close."""
    # Walk with directory descriptors so swapping a parent for a link cannot redirect us.
    parts = Path(path).absolute().parts
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open(parts[0], flags | os.O_DIRECTORY)
    try:
        for component in parts[1:-1]:
            child = os.open(component, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        flags |= os.O_DIRECTORY if directory else os.O_NONBLOCK
        fd = os.open(parts[-1], flags, dir_fd=parent)
    finally:
        os.close(parent)
    return fd if directory else os.fdopen(fd, "rb")


def unique_fields(pairs):
    """Reject JSON records with ambiguous duplicate keys."""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _rows(path):
    with open_source(path) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size > MAX_FILE):
            raise ValueError
        size = 0
        for number, line in enumerate(iter(lambda: stream.readline(MAX_LINE + 1), b""), 1):
            size += len(line)
            if len(line) > MAX_LINE or size > MAX_FILE or number > MAX_ITEMS:
                raise ValueError
            if line.strip():
                row = json.loads(line.decode("utf-8"), object_pairs_hook=unique_fields)
                if not isinstance(row, dict):
                    raise ValueError
                yield row
        # A concurrent append or rotation could mix incomplete snapshots.
        after = os.fstat(stream.fileno())
        if size != info.st_size or after.st_mtime_ns != info.st_mtime_ns:
            raise ValueError


def _id(value):
    if isinstance(value, str) and 0 < len(value) <= 512 and value.strip():
        return sha256(value.encode()).hexdigest()
    return None


def _count(value):
    return type(value) is int and 0 <= value < 2**63


class _Session:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError
        self.session_id = None
        self.cwd = None
        self.records = {}
        self.partial = False
        self.inherited = False
        self.aliases = {}
        self.starts = {}
        self.context_count = 0

    def identity(self, session):
        identity = _id(session)
        if not identity or (self.session_id and self.session_id != identity):
            raise ValueError
        self.session_id = identity

    def directory(self, cwd):
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            raise ValueError
        if self.cwd == cwd:
            return
        directory = Path(cwd).resolve(strict=True)
        if not directory.is_dir() or not directory.is_relative_to(self.root):
            raise ValueError
        self.cwd = cwd

    def put(self, key, fields, *, snapshot=False):
        old = self.records.get(key)
        if old:
            # Streaming assistant rows and cumulative Codex snapshots can repeat.
            # Never add snapshots or combine counters from different snapshots.
            if snapshot:
                if any(fields.get(k, -1) < v for k, v in old.items()):
                    self.partial = True
                    return
            elif old != fields:
                self.partial = True
                return
        self.records[key] = fields
        if len(self.records) > MAX_ITEMS:
            raise ValueError

    def call(self, ident, name, agents):
        key = _id(ident)
        if not key or not isinstance(name, str) or not name:
            self.partial = True
            return
        field = "agent_calls" if name in agents else "tool_calls"
        self.put("call:" + key, {field: 1})

    def context(self, ident, texts):
        blocks = []
        for text in texts:
            if not isinstance(text, str) or not text:
                continue
            self.context_count += 1
            if self.context_count > MAX_ITEMS:
                raise ValueError
            data = text.encode()
            blocks.append([sha256(data).hexdigest(), len(data)])
        if blocks:
            # Codex often omits the response item ID. Identical content can legitimately
            # occur more than once in one session, so preserve the transcript position.
            key = _id(ident) or self.session_id + "-" + str(self.context_count)
            self.put("context:" + key, {"contexts": blocks})

    def usage(self, key, values, claude=False):
        if not isinstance(values, dict):
            self.partial = True
            return
        fields = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
                  "cached_input_tokens": "cache_read_input_tokens" if claude else "cached_input_tokens",
                  "cache_write_tokens": "cache_creation_input_tokens" if claude else "cache_write_input_tokens"}
        new = {k: values[v] for k, v in fields.items() if _count(values.get(v))}
        required = 4 if claude or "cache_write_input_tokens" in values else 3
        if len(new) < required:
            self.partial = True
        if claude:
            # Claude's input counter excludes cache hits and writes. Without both
            # components its total is unknown, even if uncached input is available.
            if "cached_input_tokens" in new and "cache_write_tokens" in new and "input_tokens" in new:
                new["input_tokens"] += new["cached_input_tokens"] + new["cache_write_tokens"]
            else:
                new.pop("input_tokens", None)
        elif "input_tokens" in new:
            # A synthetic full-context marker can carry a positive total and zeroed
            # input/output in place of actual provider usage.
            if values.get("total_tokens") and new["input_tokens"] == new.get("output_tokens") == 0:
                self.partial = True
                return
            for name in ("cached_input_tokens", "cache_write_tokens"):
                if new.get(name, 0) > new["input_tokens"]:
                    self.partial = True
                    del new[name]
        if new:
            self.put(key, new, snapshot=True)

    def turn(self, item):
        key = _id(item.get("turn_id"))
        if not key:
            return
        start = item.get("started_at")
        if item["type"] in ("task_started", "turn_started"):
            if _count(start):
                self.starts[key] = start
            return
        if start is None:
            start = self.starts.get(key)
        if _count(start):
            end, duration = item.get("completed_at"), item.get("duration_ms")
            if _count(duration):
                end = start + duration / 1000
            elif not _count(end):
                return
            if start <= end < 2**63:
                self.put("turn:" + key, {"elapsed": [start, end]})

    def codex(self, row):
        kind, item = row.get("type"), row.get("payload")
        if "sessionId" in row or not isinstance(item, dict):
            raise ValueError
        if kind == "session_meta":
            self.identity(item.get("id"))
            self.directory(item.get("cwd"))
            source = item.get("source")
            if (item.get("forked_from_id") or item.get("parent_thread_id")
                    or item.get("history_base") is not None
                    or item.get("subagent_history_start_ordinal") is not None
                    or item.get("forked_from_ordinal_exclusive") is not None
                    or item.get("session_id", item["id"]) != item["id"]
                    or item.get("thread_source") == "subagent"
                    or isinstance(source, dict) and "subagent" in source):
                self.inherited = True
            return
        if not self.session_id:
            raise ValueError
        if kind == "turn_context":
            self.directory(item.get("cwd"))
        subtype = item.get("type")
        if kind == "event_msg" and subtype == "token_count":
            info = item.get("info")
            if info is not None:  # Rate-limit-only events may have null info.
                self.usage("session:" + self.session_id,
                           info.get("total_token_usage") if isinstance(info, dict) else None)
        elif kind == "event_msg" and subtype in ("task_started", "turn_started", "task_complete", "turn_complete"):
            self.turn(item)
        elif kind == "response_item":
            if subtype in ("function_call", "custom_tool_call"):
                self.call(item.get("call_id"), item.get("name"), ("spawn_agent",))
            elif subtype == "message" and item.get("role") == "developer":
                self.context(item.get("id"), (part.get("text") for part in item.get("content", [])
                                              if isinstance(part, dict) and part.get("type") == "input_text"))

    def claude(self, row):
        kind = row.get("type")
        if kind in ("session_meta", "turn_context", "response_item", "event_msg"):
            raise ValueError
        # Auxiliary records such as queue operations can omit cwd.
        if kind in ("user", "assistant", "attachment") or "cwd" in row:
            self.identity(row.get("sessionId"))
            self.directory(row.get("cwd"))
        elif "sessionId" in row:
            self.identity(row["sessionId"])
        if "session_id" in row:
            self.identity(row["session_id"])
        if row.get("isSidechain") or row.get("agentId") or row.get("parent_tool_use_id"):
            self.partial = True
            return
        if kind == "attachment":
            attachment = row.get("attachment")
            if isinstance(attachment, dict) and attachment.get("type") == "hook_additional_context":
                content = attachment.get("content")
                if isinstance(content, list):
                    self.context(row.get("uuid"), content)
        elif kind == "assistant":
            message = row.get("message")
            if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
                raise ValueError
            for part in message.get("content", []):
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    self.call(part.get("id"), part.get("name"), ("Agent", "Task"))
            # Aggregate result rows may include child totals. Use leaf requests only.
            request, mid = _id(row.get("requestId")), _id(message.get("id"))
            if not (request or mid):
                self.partial = True
                return
            request = "request:" + request if request else None
            mid = "message:" + mid if mid else None
            if request and mid:
                if self.aliases.setdefault(mid, request) != request:
                    raise ValueError
                first = self.records.pop(mid, None)
                if first:
                    self.records.setdefault(request, first)
            key = request or self.aliases.get(mid, mid)
            self.usage(key, message.get("usage"), claude=True)


def read_session(provider, path, root):
    """Return one provider session. Reject unsafe files and ambiguous workspace attribution."""
    try:
        session = _Session(root)
        read = {"codex": session.codex, "claude": session.claude}[provider]
        for row in _rows(path):
            read(row)
        if not session.session_id or not session.cwd:
            raise ValueError
        # Fork histories can contain both parent and child snapshots and calls.
        records = [] if session.inherited else [
            {"id": key, **fields} for key, fields in session.records.items()]
        return {"session_id": session.session_id, "records": records, "aliases": session.aliases,
                "partial": session.partial or not records}
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, OverflowError):
        raise ValueError("Unsafe, unreadable or unbound provider transcript") from None
