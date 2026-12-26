#!/usr/bin/env python3
"""Measure observed hook output in private tmux panes. No model calls or token estimates."""
import json
from pathlib import Path
import runpy
import shlex
import time

cases = runpy.run_path(str(Path(__file__).with_name("test-knowledge-routing.py")))


def assignment(case):
    """A real Scheduler assignment dispatched to the test recipient."""
    case.typed.unlink(missing_ok=True)
    case.tmux("respawn-pane", "-k", "-t", case.pane["iris"],
              "exec cat >" + shlex.quote(str(case.typed)))
    ledger = case.root / "tasks"
    ledger.mkdir(mode=0o700)
    out = case.in_pane("orchid-reviewer", "bash",
                       str(case.tree / "session-scheduler/scripts/task-new.sh"),
                       "Check watermark", "--assign", "iris", "--prompt", cases["BODY"],
                       SESSION_SCHEDULER_HOME=str(ledger),
                       SESSION_CHAT_ROOT_OVERRIDE=str(case.tree / "session-chat"))
    case.assertIn("Assigned task", out)
    end = time.monotonic() + 10
    while not case.typed.exists() or not case.typed.read_text().endswith("\n"):
        case.assertLess(time.monotonic(), end, out)
        time.sleep(.03)
    return case.typed.read_text()[:-1]


def conversation(provider, mode, recall_messages):
    case = cases[provider]()
    try:
        case.setUp()
        case.start_panes()
        settings = {"KNOWLEDGE_AUTO_RECALL": mode,
                    "KNOWLEDGE_RECALL_ON_AGENT_MESSAGES": recall_messages}
        question = "Where is the turquoise watermark?"
        outputs = [case.shell("inject-recall.sh", "--session-start", **settings).stdout]
        # Deliver one turn at a time, including a final update whose four
        # long words compete with the developer's question for search terms.
        def prompts():
            yield question
            yield case.deliver()
            yield case.deliver()
            yield assignment(case)
            yield case.deliver(body="Documentation prerequisites successfully validated.") + "\n" + question

        for prompt in prompts():
            outputs.append(case.hook(prompt, **settings))
        enabled = mode in ("both", "prompt")
        expected = [mode in ("both", "session"), enabled,
                    enabled and recall_messages == "true", enabled and recall_messages == "true",
                    False, enabled]
        case.assertEqual([bool(s) for s in outputs], expected)
        if enabled:
            case.assertIn("[turquoise]", outputs[1])
            # Legacy mixed prompts can match the fixture's five sender
            # records first. With filtering the question must win.
            if recall_messages == "false":
                case.assertIn("[turquoise]", outputs[5])
        case.assertIn("turquoise", case.shell("memory-search.sh", "--recall", "watermark", **settings).stdout)
        return dict(provider=provider, mode=mode, recall_on_agent_messages=recall_messages == "true",
                    invocations=len(outputs), injections=sum(bool(s) for s in outputs),
                    injected_bytes=sum(len(s.encode()) for s in outputs),
                    event_bytes=[len(s.encode()) for s in outputs], provider_tokens=None)
    finally:
        case.doCleanups()


if __name__ == "__main__":
    for name in ("Claude", "Codex"):
        for mode, messages in (("both", "true"), ("both", "false"), ("prompt", "false"),
                               ("session", "false"), ("off", "false")):
            print(json.dumps(conversation(name, mode, messages)), flush=True)
