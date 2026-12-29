"""Check reviewed Git transitions and show current review packets and approval evidence."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import time
from datetime import datetime


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_private(path):
    require(path.is_absolute() and path.resolve(strict=True) == path, "noncanonical evidence path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1
                and not st.st_mode & 0o077, "expected a private single-link file")
        content = stream.read(16 * 1024 * 1024 + 1)
        require(len(content) == st.st_size and len(content) <= 16 * 1024 * 1024, "oversize or changed evidence")
        after = os.fstat(fd)
        require(st.st_ctime_ns == after.st_ctime_ns and st.st_mtime_ns == after.st_mtime_ns and
                os.path.samestat(after, path.lstat()), "changed evidence")
        return content


def digest(content):
    return hashlib.sha256(content).hexdigest()


def review_packet(root, task, review, expected, generation):
    """Reproduce the transport's trailing-newline normalization on ledger bytes."""
    tid = task["id"]
    if generation is None:
        stored_note = review["note"].rstrip("\n")
        path = root / "prompts" / (tid + "-review.md")
        require(task["meta"]["review_prompt_file"] == str(path), "wrong prompt location")
        packet = read_private(path).rstrip(b"\n") + b"\n"
        require(digest(packet) == expected, "review packet digest changed")
        text = packet.decode("utf-8")
        # Only match authoritative fields at the start of the packet. A
        # quoted assignment in the body can contain an older review template.
        if text.startswith(f"Review task ID: {tid}\n"):
            header = (rf"Review task ID: {re.escape(tid)}\nTask name: [^\n]*\n"
                      rf"Reviewer: {re.escape(task['reviewer'])}\n"
                      r"(?:Shared context home \(provenance\): [^\n]*\n\n)?"
                      rf"Review request: {re.escape(stored_note)}\n")
        else:
            header = (rf"Review requested — task {re.escape(tid)}: [^\n]*\n"
                      rf"Submitted by: {re.escape(task['assignee'])}\n"
                      rf"Note \(e\.g\. commit SHA\): {re.escape(stored_note)}\n")
        require(re.match(header, text), "stale or unexpected review header")
    else:
        # Contract dispatch artifacts have random names. Reconstruct only the
        # reviewed wire format from the current reservation instead of scanning them.
        text = (f"Independently review task {tid}, generation {generation}. {review['note']}\n"
                f"Read {root / 'tasks' / (tid + '.json')}; inspect source and verification evidence. "
                f"Only approve using task-done {tid} --generation {generation} <review-note> after checking "
                "the actual source. Otherwise task-block with the same generation. No authority is conveyed by this packet.\n")
        require(digest(text.encode()) == expected, "stale contract packet or unsupported format")
    require("\0" not in text, "invalid packet")
    return text


def closing_note(root, task, entry, request, generation):
    note = entry["note"]
    events = task["meta"].get("verdict_events", {})
    matches = [(key, event) for key, event in events.items()
               if event.get("request_msg_id") == request and event.get("transition") == "done"]
    if not matches:
        require("(verdict " not in note, "unlinked verdict")
        return note
    require(len(matches) == 1, "ambiguous verdict")
    key, event = matches[0]
    require(re.fullmatch("[a-f0-9]{16}", key) and event["event_id"] == key and
            event["actor"] == task["reviewer"] and event["generation"] == generation, "wrong verdict identity")
    path = root / "prompts" / f"{task['id']}-verdict-{key}.md"
    require(event["artifact"] == str(path), "wrong verdict path")
    raw = read_private(path)
    require(digest(raw) == event["artifact_sha256"] and
            note.endswith(f"(verdict {path} sha256:{digest(raw)})"), "changed or unlinked verdict")
    return raw.decode("utf-8")


def verify_delivery(task, name, expected, current):
    """Confirm the carrier separately from the authoritative review request."""
    route = re.fullmatch(r"[0-9]+-[0-9]+-([a-f0-9]{8,16})-([a-zA-Z0-9_-]+)\.md", name)
    require(route, "invalid delivery name")
    uid, pair = route.groups()
    require(pair.find("-to-") == pair.rfind("-to-") != -1, "ambiguous delivery")
    sender, receiver = pair.split("-to-")
    require(receiver == task["reviewer"], "wrong delivery recipient")
    if sender == task["assignee"]:
        # No access to the executor's message file. A stale dispatch cannot
        # become a redelivery just because its contents have the same hash.
        require(uid == current, "stale or missing request")
        return expected
    require(sender == task["assigner"], "wrong redelivery owner")
    mailbox = Path(os.environ["SESSION_CHAT_TARGET_MESSAGES_DIR"])
    require(mailbox.is_absolute() and mailbox != Path("/"), "missing mailbox")
    wire = read_private(mailbox / name)
    require(digest(wire) == expected, "changed owner copy")
    # The owner's dispatch has a new ID. Bind it to the original request
    # even when the scheduler reissues the exact same packet later.
    prefix = f"[re:{current}] ".encode("ascii")
    require(wire.startswith(prefix), "missing or stale owner correlation")
    return digest(wire[len(prefix):])


def review_subject(note):
    fields = note.split()
    require(len(fields) >= 3 and fields[0] == "REVIEW" and
            re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", fields[1]) and
            "(forced)" not in note, "expected REVIEW <full subject digest> <checks>")
    return fields[1]


def validate_approval(note, subject, request):
    require(note.split()[:3] == ["APPROVE", subject, request] and len(note.split()) >= 4 and
            "(forced)" not in note, "missing exact approval or subject")


def transition(filename, status, raw_event):
    """Validate new Git review evidence inside the ordinary transition lock."""
    note = sys.stdin.buffer.read().decode("utf-8")
    if status == "review":
        review_subject(note)
        return
    root = Path(os.environ["SESSION_SCHEDULER_HOME"])
    path = Path(filename)
    task = json.loads(read_private(path))
    require(status == "done" and path == root / "tasks" / (task["id"] + ".json"), "wrong review task")
    request = task["meta"].get("review_request_msg_id")
    require(request and re.fullmatch("[a-f0-9]{8,16}", request) and
            task["meta"].get("review_dispatch_status") in ("delivered", "queued"),
            "stale or missing request")
    event = json.loads(raw_event)
    if event is not None:
        key = event["event_id"]
        require(re.fullmatch("[a-f0-9]{16}", key), "invalid verdict key")
        path = root / "prompts" / f"{task['id']}-verdict-{key}.md"
        require(event["artifact"] == str(path), "wrong verdict path")
        raw = read_private(path)
        require(digest(raw) == event["sha"], "changed or unlinked verdict")
        note = raw.decode("utf-8")
    validate_approval(note, review_subject(task["history"][-1]["note"]), request)


def evidence(actor, tid, mode, request, value, *rest):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", tid), "invalid task")
    root = Path(os.environ["SESSION_SCHEDULER_HOME"])
    path = root / "tasks" / (tid + ".json")
    original = read_private(path)
    task = json.loads(original)
    meta = task["meta"]
    current = meta["review_request_msg_id"]
    delivery = mode == "--review-delivery"
    require(task["id"] == tid and re.fullmatch(r"[0-9a-f]{8,16}", current) and
            (delivery or current == request), "stale or missing request")
    require(meta.get("scheduler_home", str(root)) == str(root), "wrong scheduler store")
    roles = [task["assigner"], task["assignee"], task["reviewer"]]
    require(all(isinstance(role, str) and role and role != "?" for role in roles) and
            len(set(roles)) == 3, "distinct assigned actors required")
    history = task["history"]
    generation = None
    contract = task.get("contract")
    if "contract" in task:
        generation = contract["generation"]
        require(type(generation) is int and generation > 0 and contract["version"] == 1 and
                contract["owner"] == task["assigner"] and contract["reviewer"] == task["reviewer"] and
                contract["phase"] == "idle" and contract["review_delivery"] == "delivered",
                "inactive or stale contract")
    else:
        require(meta["review_dispatch_status"] in ("delivered", "queued"), "review delivery unknown")
    packet = delivery or mode == "--review-packet"
    require((packet and actor == task["reviewer"] and task["status"] == "review" and not rest) or
            (mode == "--approval" and actor == task["assigner"] and task["status"] == "done" and len(rest) == 1),
            "wrong role, task state or operation")
    entries = history if packet else history[:-1]
    if generation is not None:
        require(entries[-1]["event"] == "contract-operation-finished" and
                entries[-1]["note"] == "idle", "incomplete contract dispatch")
        entries = entries[:-1]
    review = entries[-1]
    require(review["actor"] == task["assignee"] and
            review["event"] == ("review" if generation is None else "review-dispatching"),
            "current review by assigned executor required")
    if packet:
        require(re.fullmatch(r"[0-9a-f]{64}", value), "invalid packet digest")
        expected = verify_delivery(task, request, value, current) if delivery else value
        output = review_packet(root, task, review, expected, generation)
        if delivery:
            output = f"Review request\t{current}\n" + output
    else:
        require(re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", value), "full subject digest required")
        require(re.fullmatch("[1-9][0-9]{0,3}", rest[0]) and int(rest[0]) <= 1440, "invalid audit TTL")
        entry = history[-1]
        require(entry["actor"] == task["reviewer"] and entry["event"] == ("done" if generation is None else "admitted"),
                "independent reviewer closure required")
        if generation is not None:
            # Use the same read-only admission check as task-contract inspect.
            # This validates the receipt and check logs without executing any
            # task code. The caller still needs a fresh source check at commit.
            library = Path(__file__).resolve().parents[1] / "task-contract.py"
            admission = runpy.run_path(str(library))["Store"](tid).inspect()
            require(admission["state"] == "admitted" and admission["generation"] == generation
                    and admission["reviewer"] == task["reviewer"], "mismatched admission")
        note = closing_note(root, task, entry, request, generation)
        require(review_subject(review["note"]) == value, "missing exact approval or subject")
        validate_approval(note, value, request)
        stamp = datetime.fromisoformat(entry["ts"].replace("Z", "+00:00"))
        require(stamp.tzinfo and 0 <= time.time() - stamp.timestamp() <= int(rest[0]) * 60, "expired or future approval")
        output = json.dumps(dict(task=tid, request=request, reviewer=task["reviewer"], generation=generation,
                                 subject=value, requires_fresh_inspect=generation is not None, reviewed_at=entry["ts"],
                                 verdict_sha256=digest(note.encode()), reviewer_evidence=note.split(None, 3)[3],
                                 release_authorized=False)) + "\n"
    require(read_private(path) == original, "ledger changed during inspection")
    return output


def dispatch_digest(task, request):
    meta = task["meta"]
    if "review_packet_sha256" in meta:
        value = meta["review_packet_sha256"]
        require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value),
                "missing dispatch digest")
        return value
    # Older ledgers have no digest. Only corroborate the packet with a
    # retained, exact-route copy in the launch-inherited private mailbox.
    missing = "legacy request requires the original private dispatch copy in the shared mailbox"
    mailbox = Path(os.environ.get("SESSION_CHAT_TARGET_MESSAGES_DIR", ""))
    require(mailbox.is_absolute() and mailbox != Path("/") and mailbox.resolve() == mailbox, missing)
    st = mailbox.stat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077, missing)
    route = f"{task['assignee']}-to-{task['reviewer']}"
    require(route.count("-to-") == 1, missing)
    matches = [path for path in mailbox.glob(f"*-{request}-*.md")
               if re.fullmatch(r"[0-9]+-[0-9]+-" + request + r"-.+\.md", path.name)]
    require(len(matches) == 1 and matches[0].name.split("-", 3)[3] == route + ".md", missing)
    return digest(read_private(matches[0]))


def supersede(actor, tid, request, other_id, other_request, stamp):
    """Prepare an owner decision while task-block holds both ledger locks."""
    reason = sys.stdin.read()
    require(reason.strip() and not reason.startswith("--") and tid != other_id and
            request != other_request, "distinct requests and a reason required")
    root = Path(os.environ["SESSION_SCHEDULER_HOME"])

    def load(task_id, expected, status):
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", task_id), "invalid task")
        task = json.loads(read_private(root / "tasks" / (task_id + ".json")))
        meta = task["meta"]
        require("contract" not in task and "review_supersession" not in meta and
                task["id"] == task_id and task["stage"] == "execute" and task["status"] == status and
                task["assigner"] == actor and meta["scheduler_home"] == str(root) and
                re.fullmatch("[a-f0-9]{8,16}", expected) and meta["review_request_msg_id"] == expected and
                meta["review_dispatch_status"] in ("queued", "delivered") and meta["review_dispatched_at"],
                "stale or missing request")
        roles = [task[key] for key in ("assigner", "assignee", "reviewer")]
        require(all(re.fullmatch(r"[A-Za-z0-9_.-]+", role) for role in roles) and len(set(roles)) == 3,
                "distinct roles required")
        entry = task["history"][-1 if status == "review" else -2]
        require(entry["event"] == "review" and entry["actor"] == task["assignee"] and
                entry["note"].strip() and "(forced)" not in entry["note"], "missing executor submission")
        packet_sha = dispatch_digest(task, expected)
        review_packet(root, task, entry, packet_sha, None)
        return task, entry["note"], packet_sha

    old, note, packet = load(tid, request, "review")
    new, other_note, other_packet = load(other_id, other_request, "done")
    workflow = old["meta"]["workflow_id"]
    require(isinstance(workflow, str) and workflow.strip() and workflow == new["meta"]["workflow_id"] and
            old["reviewer"] != new["reviewer"] and new["reviewer"] != old["assignee"] and
            old["meta"].get("approval_mode") == new["meta"].get("approval_mode"), "unrelated replacement")
    entry = new["history"][-1]
    require(entry["event"] == "done" and entry["actor"] == new["reviewer"], "missing independent verdict")
    verdict = closing_note(root, new, entry, other_request, None)
    require(verdict.strip() and "(forced)" not in verdict, "missing verdict")
    if old["meta"].get("approval_mode") == "git":
        subject = review_subject(note)
        require(review_subject(other_note) == subject, "wrong replacement subject")
        validate_approval(verdict, subject, other_request)
    else:
        require(note == other_note, "different executor evidence")
        subject = digest(note.encode())

    # Unknown inventory is never evidence of retirement. Require exactly one
    # live owner on the same server. Refuse a retained or reused reviewer name.
    panes = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{pane_id} #{pane_dead} #{@name}"],
                           capture_output=True, check=True, timeout=5, text=True)
    records = [re.fullmatch(r"%[0-9]+ ([01]) (.*)", row) for row in panes.stdout.splitlines()]
    require(not panes.stderr and all(records) and
            [row[1] for row in records if row[2] == actor] == ["0"] and
            all(row[2] != old["reviewer"] for row in records), "original reviewer present or unknown")
    old["meta"]["review_supersession"] = dict(
        at=stamp, actor=actor, request=request, reviewer=old["reviewer"], packet_sha256=packet,
        replacement_task=other_id, replacement_request=other_request, replacement_reviewer=new["reviewer"],
        replacement_packet_sha256=other_packet, replacement_verdict_sha256=digest(verdict.encode()),
        subject=subject, approval_granted=False)
    old["status"] = "blocked"
    old["updated_at"] = stamp
    old["history"].append(dict(ts=stamp, event="blocked", actor=actor, note=reason,
                               superseded_request=request, replacement_task=other_id,
                               replacement_request=other_request))
    return json.dumps(old)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--packet-digest"] and len(sys.argv) == 3:
            # Chat strips trailing newlines and writes a single final newline.
            print(digest(read_private(Path(sys.argv[2]).absolute()).rstrip(b"\n") + b"\n"))
        elif sys.argv[1:2] == ["--supersede-review"] and len(sys.argv) == 8:
            sys.stdout.write(supersede(*sys.argv[2:]))
        elif sys.argv[1:2] == ["--transition"] and len(sys.argv) == 5:
            transition(*sys.argv[2:])
        else:
            sys.stdout.write(evidence(*sys.argv[1:]))
    except (ValueError, AttributeError, RuntimeError, OSError, subprocess.SubprocessError, KeyError, IndexError, TypeError) as exc:
        detail = "Review evidence unavailable or stale."
        # Only surface our own fixed messages. Parser and filesystem diagnostics
        # can contain paths or data from the task.
        if type(exc) is ValueError and str(exc) in {
            "legacy request requires the original private dispatch copy in the shared mailbox",
            "missing dispatch digest",
            "original reviewer present or unknown", "different executor evidence", "unrelated replacement",
            "stale contract packet or unsupported format", "unexpected packet header",
            "expected REVIEW <full subject digest> <checks>",
            "review packet digest changed", "expired or future approval", "changed or unlinked verdict",
            "stale or missing request", "mismatched admission", "missing exact approval or subject"
        }:
            detail = str(exc) + "."
        sys.exit(detail + " Check task status. Request fresh evidence if needed. Do not approve or replay.")
