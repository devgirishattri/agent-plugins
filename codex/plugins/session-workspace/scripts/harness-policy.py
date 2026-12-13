#!/usr/bin/env python3
"""Provider-neutral strict-v1 PreToolUse policy for session-workspace.

The policy is deliberately configuration-poor. workspace.json selects whether
the reviewed strict-v1 profile is active, its audit/enforce mode, semantic role
names, and gate freshness values. It cannot add scripts, regexes, commands, or
permission exceptions -- the safety floor below is immutable.

The reviewer shell floor is a fixed table of exact read forms (EXACT_FORMS,
EXACT_GIT): a reviewer command that is not a trusted helper runs only when
every segment is a listed form. workspace.json can neither add to the table
nor loosen it.

Inputs (all engine-owned, emitted per pane by adapters.sh / lifecycle.sh):
  SESSION_WORKSPACE_CONFIG        absolute workspace.json path (absent => no-op,
                                  except for a pane whose SESSION_WORKSPACE_ROLE,
                                  SESSION_WORKSPACE_PANE_NAME or tmux @name says
                                  reviewer: that pane is refused, identity.reviewer)
  SESSION_WORKSPACE_PROJECT_ROOT  canonical project root
  SESSION_WORKSPACE_PANE_NAME     this pane's configured name
  SESSION_WORKSPACE_ROLE          this pane's configured role name
  SESSION_WORKSPACE_PANE_CWD      this pane's resolved cwd
  SESSION_WORKSPACE_HARNESS_MODE  audit|enforce when active, empty when inactive
  SESSION_WORKSPACE_GUARDS_JSON   canonical schema-v3+ guard pack JSON, when configured
  SESSION_WORKSPACE_READ_PATHS_JSON canonical reviewer shell-read grants, when configured

Hook mode reads one JSON event (Claude- or Codex-shaped) from stdin:
  allow / inactive  -> silent, exit 0
  audit             -> one stderr line, exit 0 (never blocks), or one inert
                       Codex ``systemMessage`` JSON object on stdout when
                       ``--codex-hook-output`` is selected by hooks.json
  enforce deny      -> one concise stderr line, exit 2 (blocks the tool call),
                       then one ``DIAG {json}`` line (diag/1); audit emits none
``--decision-json`` (test/parity mode) always exits 0 and prints exactly one
JSON object with a fixed, sorted key set so the two provider trees can
byte-compare decisions:
  {"active","decision","diagnostic","mode","pane","profile","reason","role","rule","tool"}
``diagnostic`` is the diag/1 object for a deny and null for every other decision.
``decision`` is one of allow | deny | audit. Integrity failures (invalid or
drifted config, unknown/mismatched identity) are ``deny`` in BOTH modes --
audit only softens policy denials.
``--floor-json`` and ``--probe-json`` (read-only, for harness-status) print the
strict-v1 role floor table and decide this pane's own floor probe cases; they
read no stdin and run nothing.
``--decision-json --as-role reviewer|executor --as-cwd DIR`` (test mode) decides
one stdin payload as that role in checkout DIR, with no grants and no
workspace identity, and prints the same decision object. It reads no
SESSION_WORKSPACE_* variable, and harness-hook.sh never passes it.

Runs on the stock macOS python3 (3.9): stdlib only, no 3.10+ syntax.
"""

from __future__ import annotations

import json
import fnmatch
import glob
import itertools
import os
import re
import shlex
import stat
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
MARKETPLACE = "girishattri-plugins"
PROFILE = "strict-v1"

CONTROL_TOKENS = {";", ";;", "&&", "||", "|", "|&", "&", "(", ")", ">", ">>", ">|", "<", "<<", "<<<", "<>", "<&", ">&"}
CONTROL_CHARS = set(";&|()<>")

# Tool classification is by NAME, never by payload shape: a Read/Grep/Glob
# payload also carries file_path/path and must stay an unknown-allowed tool.
EDIT_TOOL_NAMES = {
    "edit",
    "write",
    "multiedit",
    "notebookedit",
    "apply_patch",
    "write_file",
    "edit_file",
    "create_file",
    "delete_file",
    "move_file",
    "str_replace_editor",
    "str_replace_based_edit_tool",
}
SHELL_TOOL_NAMES = {
    "bash",
    "shell",
    "local_shell",
    "shell_command",
    "exec_command",
    "run_command",
    "execute_command",
    "container.exec",
    "run_terminal_cmd",
    # Claude Code's Monitor tool runs its `command` in the same shell as Bash
    # and streams the output. A hook whose matcher names Monitor receives the
    # call under this name; a `ws` (WebSocket) watch carries no command and
    # stays an unclassified tool (see evaluate_payload).
    "monitor",
}
# Shell tools whose language the floor cannot parse. They are refused for
# every role in an active harness rather than read as bash.
UNPARSED_SHELL_TOOL_NAMES = {
    "powershell",
}
# Tools that only make other tool calls (Claude Code's REPL code mode, a
# Workflow script, a subagent's SubagentHandback report). Each Bash or edit
# call they make reaches this hook on its own, so the outer call is allowed by
# name (tool.delegating) for every role.
DELEGATING_TOOL_NAMES = {
    "repl",
    "workflow",
    "subagenthandback",
}
# Audit-only rules (0.15.1): a worker pane's EnterWorktree, Codex spawn_agent
# and Codex MCP calls are reported in audit AND enforce mode and never blocked,
# until the audit record shows they can be denied without breaking real work.
WORKER_ROLES = frozenset({"executor", "reviewer"})
ADVISORY_RULES = frozenset({"worker.enter_worktree", "worker.spawn_agent", "worker.mcp"})
PATH_FIELDS = {
    "absolute_path",
    "file_path",
    "new_path",
    "notebook_path",
    "old_path",
    "path",
    "relative_path",
    "target_file",
}
# Reviewer read-only command allowlist. Deliberately excludes sed/awk/perl
# (write/exec-capable scripts), tee/env/xargs, and every mutating tool.
#
# Write/execute audit of every entry (0.12.7, GNU coreutils 9.4, diffutils
# 3.10, file 5.45, jq 1.7 on Linux; FreeBSD-derived tools on macOS). An entry
# with a write, exec or hidden-operand form names the rule that refuses it
# (check_read_command, file_list_read, or a check in validate_reviewer_read).
# check_read_command forms also count as mutations in segment_mutates.
#   basename dirname pwd true false echo  no file or exec operands.
#   cat head wc ls df stat realpath nl cut tr  read operands only; nothing
#       writes on GNU or BSD. GNU `wc --files0-from` -> reviewer.file_list.
#   printf  no file writes; the shell builtin's `-v VAR` only sets a variable.
#   tail    `-f`/`-F`/`--follow` never terminate -> reviewer.tail.
#   du      reads only; `--files0-from` -> reviewer.file_list, `-L` ->
#           reviewer.symlink_follow.
#   diff    GNU diffutils has no `--output` (git's is in GIT_DANGEROUS);
#           `-l`/`--paginate` pipes through the fixed `pr`, no user program.
#           `-r` -> reviewer.symlink_follow.
#   grep rg find  `--pre`, `--hostname-bin`, `-z`, `-L`, `-exec`, `-delete`,
#           `-fprint*` etc. -> reviewer.search / symlink_follow / find. Until
#           0.12.7 find actions and rg --pre still counted as reads for the
#           orchestrator's child-write floor; they now count as mutations.
#   sort    `-o`, `-T`, `--compress-program` -> reviewer.sort.
#   uniq    POSIX `uniq [input [output]]` truncates and writes the second
#           operand on GNU and BSD -> reviewer.uniq. BSD getopt stops at the
#           first operand, so `uniq in -c` writes a file named -c there.
#   file    `-C`/`--compile` writes NAME.mgc -> reviewer.file; `-f`/
#           `--files-from` loads more operands -> reviewer.file_list.
#   date    `-s`/`--set` and a non-+ operand ([MMDDhhmm[[CC]YY][.ss]] on GNU,
#           [[[mm]dd]HH]MM[[cc]yy][.ss] on BSD) set the clock -> reviewer.date.
#   shasum cksum  `-c`/`--check` reads the files a checksum list names ->
#           reviewer.file_list. BSD cksum has no check mode.
#   jq      no write or exec builtin. `-f`, `--rawfile`, `--slurpfile` and
#           `-L` are path operands. Residual read: `import`/`include` inside
#           the program text resolve under jq's search path (~/.jq and -L),
#           limited to .jq/.json names.
#   which   reads PATH only.
READ_COMMANDS = {
    "basename",
    "cat",
    "cksum",
    "cut",
    "date",
    "df",
    "diff",
    "dirname",
    "du",
    "echo",
    "false",
    "file",
    "find",
    "grep",
    "head",
    "jq",
    "ls",
    "nl",
    "printf",
    "pwd",
    "realpath",
    "rg",
    "shasum",
    "sort",
    "stat",
    "tail",
    "tr",
    "true",
    "uniq",
    "wc",
    "which",
}
READ_GIT = {
    "blame",
    "branch",
    "diff",
    "diff-files",
    "diff-index",
    "diff-tree",
    "for-each-ref",
    "grep",
    "log",
    "ls-files",
    "ls-tree",
    "merge-base",
    "name-rev",
    "range-diff",
    "reflog",
    "remote",
    "rev-list",
    "rev-parse",
    "shortlog",
    "show",
    "show-branch",
    "show-ref",
    "status",
    "tag",
    "verify-commit",
    "verify-tag",
    "whatchanged",
}
READ_GIT_GLOBAL_FLAGS = {
    "--bare",
    "--glob-pathspecs",
    "--icase-pathspecs",
    "--literal-pathspecs",
    "--no-advice",
    "--no-lazy-fetch",
    "--no-optional-locks",
    "--no-pager",
    "--no-replace-objects",
    "--noglob-pathspecs",
    "--paginate",
    "-P",
    "-p",
}
READ_GIT_VALUE_OPTIONS = {"--git-dir", "--namespace", "--work-tree", "-C"}
GIT_DANGEROUS = {"--output", "--ext-diff", "--textconv", "--exec-path", "--config-env", "-O", "--open-files-in-pager"}
# Mutating git subcommands that also take branch/remote positionals; a read
# subcommand is anything in READ_GIT when invoked without a write flag.
GIT_BRANCH_WRITE_FLAGS = {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "--copy", "--set-upstream-to", "-u", "--unset-upstream", "--edit-description"}
GIT_TAG_WRITE_FLAGS = {"-a", "-s", "-d", "-f", "-m", "-F", "--annotate", "--sign", "--delete", "--force", "--message", "--file"}
GIT_REMOTE_WRITE_SUBS = {"add", "rename", "remove", "rm", "set-head", "set-branches", "set-url", "prune", "update"}
# `git reflog` reads only as bare `git reflog [log options]` or through these
# subcommands. Git dispatches on the word right after `reflog`: expire,
# delete and drop (2.50) destroy entries, and any other word there is either
# such a subcommand from a newer Git or a ref that `git reflog show REF` names
# explicitly, so both are refused.
GIT_REFLOG_READ_SUBS = {"show", "list", "exists"}
GIT_REFLOG_WRITE_SUBS = {"expire", "delete", "drop"}

# tmux verbs a child pane must never drive directly: they are the exact
# transport bypasses the session-chat courier exists to prevent.
CHILD_TMUX_DENIED = {
    "send-keys",
    "send-key",
    "paste-buffer",
    "load-buffer",
    "set-buffer",
    "run-shell",
    "respawn-pane",
    "respawn-window",
    "kill-pane",
    "kill-window",
    "kill-session",
    "kill-server",
    "set-environment",
    "pipe-pane",
}
# Coordination still requires a trusted helper. Only chat can address
# arbitrary named panes. Saved contexts and task assignment retain scope.
OUTBOUND_HELPER_BASENAMES = {
    "send-message.sh",
    "dispatch-to-session.sh",
    "broadcast-message.sh",  # Block copied helpers from pre-removal installs.
    "share-context.sh",  # Prevent direct use of a retired transport from older installs.
    "task-assign.sh",
    "task-new.sh",
}

LABEL_RE = re.compile(r"\A[A-Za-z0-9_.-]+\Z")
REPLY_RE = re.compile(r"\A[a-f0-9]{8,16}\Z")
TASK_ID_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z")
POSITIVE_RE = re.compile(r"\A[1-9][0-9]*\Z")
SAFE_VERSION_RE = re.compile(r"\A[0-9][A-Za-z0-9._+-]*\Z")
ISO_UTC_RE = re.compile(r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
PATCH_MOVE_RE = re.compile(r"^\*\*\* Move to: (.+)$", re.M)
DRAFT_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.(?:md|txt)\Z")
CHAT_PANE_RE = re.compile(r"[A-Za-z0-9_-]+")
MESSAGE_NAME_RE = re.compile(r"\A[0-9]+-[0-9]+-[a-f0-9]{8,16}-(.+)\.md\Z")


@dataclass(frozen=True)
class Context:
    mode: str
    semantic_role: str
    pane_name: str
    pane_cwd: Path
    project_root: Path
    config_path: Path
    orchestrator_pane: str
    executor_panes: frozenset
    reviewer_panes: frozenset
    child_roots: tuple
    grant_roots: tuple
    message_roots: tuple
    claude_home: Path
    codex_home: Path
    guards: dict
    memory_grants: tuple = ()
    context_grants: tuple = ()
    environment: str = ""
    route_peers: frozenset = frozenset()
    scoped: bool = False
    session_ids: frozenset = frozenset()
    scheduler_root: Optional[Path] = None
    read_paths: tuple = ()
    plan_panes: frozenset = frozenset()
    plan_message_roots: tuple = ()
    project_id: str = ""
    # (session id, pane name, role name, launch) for every planned pane: the
    # table `--pane NAME` resolves against (resolve_service_panes) and the one
    # orchestrator_self_stop finds this pane's own session in.
    session_panes: tuple = ()
    # behavior.stop_scope "all": every full stop/restart widens to all of this
    # project's sessions, this pane's own included.
    stop_scope_all: bool = False
    # An environment orchestrator's environments[].shared_sessions: unbound
    # service sessions it may start panes of, never stop (routing.shared_stop).
    shared_session_ids: frozenset = frozenset()
    # environments[].branch: this executor's own lane branch (git.lane_ref
    # allowlist) and every declared lane branch (the orchestrator denylist).
    lane_branch: str = ""
    lane_branches: frozenset = frozenset()
    # The `--meta environment=` tag this pane's scheduler tasks carry. A worker
    # whose environment has no local orchestrator is run by the unbound root,
    # which must tag with "root"; "" falls back to environment-or-root.
    task_tag: str = ""
    # Peer orchestrators (schema 6 with `peers`): `owner` is the orchestrator
    # that owns this worker; the tables below come from the validated plan.
    peers: bool = False
    owner: str = ""
    peers_session: str = ""
    orchestrator_session_ids: frozenset = frozenset()
    audit_ttl_minutes: int = 0
    cleanup_mail_root: Optional[Path] = None
    worker_owners: tuple = ()  # (worker pane name, owner pane name) for every worker in the plan
    environment_ids: frozenset = frozenset()
    state_dir: Optional[Path] = None
    # The pinned scheduler store's tasks/ directory, independent of grants.
    # Protecting it never grants access to a scheduler helper.
    task_ledger: Optional[Path] = None

    @property
    def confined_orchestrator(self):
        return self.semantic_role == "orchestrator" and bool(self.environment) and self.pane_cwd != self.project_root


@dataclass(frozen=True)
class Decision:
    active: bool
    mode: str
    role: str
    pane: str
    decision: str
    rule: str
    reason: str
    tool: str

    def normalized(self) -> dict:
        return {
            "active": self.active,
            "decision": self.decision,
            "mode": self.mode,
            "pane": self.pane,
            "profile": PROFILE if self.active else "",
            "reason": self.reason,
            "role": self.role,
            "rule": self.rule,
            "tool": self.tool,
        }


class PolicyFailure(RuntimeError):
    def __init__(self, rule: str, reason: str) -> None:
        super().__init__(reason)
        self.rule = rule
        self.reason = reason


def allow(ctx: Optional[Context], tool: str, rule: str = "allow", reason: str = "allowed by strict-v1") -> Decision:
    if ctx is None:
        return Decision(False, "", "", "", "allow", "inactive", "harness is not active", tool)
    return Decision(True, ctx.mode, ctx.semantic_role, ctx.pane_name, "allow", rule, reason, tool)


def deny(ctx: Optional[Context], tool: str, rule: str, reason: str, mode: str = "enforce", integrity: bool = False) -> Decision:
    """A policy denial becomes ``audit`` in audit mode; an integrity denial never does."""
    effective_mode = ctx.mode if ctx is not None else mode
    decision = "deny"
    if not integrity and effective_mode == "audit":
        decision = "audit"
    return Decision(
        True,
        effective_mode,
        ctx.semantic_role if ctx is not None else "",
        ctx.pane_name if ctx is not None else os.environ.get("SESSION_WORKSPACE_PANE_NAME", "").strip(),
        decision,
        rule,
        reason,
        tool,
    )


def canonical(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


def within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def folded_spelling(value: str) -> str:
    return unicodedata.normalize("NFC", value.casefold())


def peer_same_path(left: Path, right: Path) -> bool:
    """Compare case or Unicode aliases on the filesystem holding the roots.
    For a future path, compare the nearest existing parents. A spelling that
    already resolves to a distinct entry stays distinct on a case-sensitive volume."""
    if left == right:
        return True
    if folded_spelling(str(left)) != folded_spelling(str(right)):
        return False
    try:
        while left != right:
            try:
                return left.samefile(right)
            except (FileNotFoundError, NotADirectoryError):
                if left.exists() != right.exists():
                    return False
                left, right = left.parent, right.parent
    except OSError:
        pass  # indistinguishable spellings must stay protected
    return True


def peer_within(path: Path, root: Path) -> bool:
    depth = len(root.parts)
    return len(path.parts) >= depth and peer_same_path(Path(*path.parts[:depth]), root)


def orchestrator_in_child(ctx: Context, path: Path) -> bool:
    contains = peer_within if ctx.peers else within
    return any(contains(path, root) for root in ctx.child_roots)


def linked_worktree_shared_roots(root: Path) -> List[Path]:
    """For a linked git worktree at ROOT: its common dir and, when that is a
    `.git` directory, the main checkout above it. [] for anything else (a
    plain checkout, a submodule, an unreadable or malformed `.git` file)."""
    marker = root / ".git"
    try:
        if marker.is_symlink() or not marker.is_file():
            return []
        with marker.open("r", encoding="utf-8") as handle:
            first = handle.readline(4096).strip()
        if not first.startswith("gitdir:"):
            return []
        gitdir = Path(first[len("gitdir:"):].strip())
        if not str(gitdir):
            return []
        gitdir = gitdir if gitdir.is_absolute() else root / gitdir
        commondir_file = gitdir / "commondir"
        if not commondir_file.is_file():
            return []  # a submodule's gitdir has no commondir
        with commondir_file.open("r", encoding="utf-8") as handle:
            common_text = handle.readline(4096).strip()
    except (OSError, UnicodeError):
        return []
    if not common_text:
        return []
    common = Path(common_text)
    common = canonical(common if common.is_absolute() else gitdir / common)
    roots = [common]
    if common.name == ".git" and common.parent != common:
        roots.append(common.parent)
    return roots


def walk(value: Any) -> Iterable[Tuple[Optional[str], Any]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key), child
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield None, child
            yield from walk(child)


def tool_input_of(payload: dict) -> dict:
    for key in ("tool_input", "input", "arguments", "params"):
        value = payload.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, str) and value.strip():
            # Some Codex shapes carry tool_input as one JSON-encoded string, or
            # as the bare apply_patch text. Decode; never guess a path from it.
            try:
                decoded = json.loads(value)
            except ValueError:
                decoded = None
            if isinstance(decoded, dict):
                return decoded
            return {"input": value}
    return {}


def edit_targets(tool_input: dict) -> set:
    values = set()
    for key, child in walk(tool_input):
        if key in PATH_FIELDS and isinstance(child, str) and child.strip():
            values.add(child.strip())
    # apply_patch (Codex) carries every target inside one patch string.
    for _, child in walk(tool_input):
        if isinstance(child, str) and "*** " in child:
            for match in PATCH_FILE_RE.finditer(child):
                values.add(match.group(1).strip())
            for match in PATCH_MOVE_RE.finditer(child):
                values.add(match.group(1).strip())
    return values


def read_raw_config(path: Path) -> Optional[dict]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def raw_harness_state(config: Optional[dict]) -> Tuple[bool, str]:
    if not config or config.get("schema_version") not in {2, 3, 4, 5, 6}:
        return False, ""
    harness = config.get("harness")
    if not isinstance(harness, dict) or harness.get("enabled") is not True:
        return False, ""
    mode = harness.get("mode")
    return True, mode if isinstance(mode, str) else "enforce"


def provider_homes() -> Tuple[Path, Path]:
    home = Path(os.environ.get("HOME", str(Path.home())))
    # CLAUDE_CONFIG_DIR is Claude Code's own override for ~/.claude (plugins
    # live under it); CLAUDE_HOME is the session-chat convention. Honour both.
    claude_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip() or os.environ.get("CLAUDE_HOME", "").strip() or str(home / ".claude")
    claude_home = canonical(Path(claude_dir))
    codex_home = canonical(Path(os.environ.get("CODEX_HOME", str(home / ".codex"))))
    return claude_home, codex_home


def coordination_store_root(pane: dict, owned_panes: List[dict], semantic: str, store: str) -> Optional[Path]:
    """Use the pane's own grant, or its workers' one shared store for the coordinator."""
    def grant_of(entry: dict) -> List[Path]:
        return [canonical(Path(g["path"])) for g in entry.get("grants", []) or []
                if isinstance(g, dict) and g.get("store") == store and isinstance(g.get("path"), str) and g["path"]]
    own = set(grant_of(pane))
    if own:
        return next(iter(own)) if len(own) == 1 else None
    if semantic != "orchestrator":
        return None
    shared = {path for entry in owned_panes for path in grant_of(entry)}
    return next(iter(shared)) if len(shared) == 1 else None


# A pane claims the reviewer role when its engine role, its engine pane name or
# its tmux pane name (@name) has "reviewer" as a word. Without a readable
# config such a pane is refused instead of running unguarded: the reviewer
# floor is its only read-only guard.
REVIEWER_CLAIM_RE = re.compile(r"(?:\A|[^a-z0-9])reviewer(?:\Z|[^a-z0-9])")


def engine_state_dir() -> Path:
    """The engine's state directory, resolved like config.sh sw_state_home: an
    absolute XDG_STATE_HOME, else $HOME/.local/state."""
    base = os.environ.get("XDG_STATE_HOME", "")
    if not base.startswith("/"):
        base = str(Path(os.environ.get("HOME", str(Path.home()))) / ".local" / "state")
    return canonical(Path(base) / "session-workspace")


def tmux_pane_name() -> str:
    """This process's tmux pane @name, or "" outside tmux or on any error."""
    pane = os.environ.get("TMUX_PANE", "").strip()
    if not pane or not os.environ.get("TMUX", "").strip():
        return ""
    try:
        run = subprocess.run(["tmux", "display-message", "-p", "-t", pane, "#{@name}"],
                             check=False, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return ""
    return run.stdout.strip() if run.returncode == 0 else ""


def claims_reviewer() -> bool:
    names = [os.environ.get("SESSION_WORKSPACE_ROLE", ""), os.environ.get("SESSION_WORKSPACE_PANE_NAME", "")]
    if not any(REVIEWER_CLAIM_RE.search(name.strip().lower()) for name in names):
        names = [tmux_pane_name()]
    return any(REVIEWER_CLAIM_RE.search(name.strip().lower()) for name in names)


def reviewer_claim_denial(reason: str) -> Optional[Decision]:
    if not claims_reviewer():
        return None
    return deny(None, "", "identity.reviewer", "this pane claims the reviewer role but %s; refusing every tool call" % reason,
                "enforce", integrity=True)


def load_context() -> Tuple[Optional[Context], Optional[Decision]]:
    config_text = os.environ.get("SESSION_WORKSPACE_CONFIG", "").strip()
    env_mode = os.environ.get("SESSION_WORKSPACE_HARNESS_MODE", "").strip()
    tool = ""
    if not config_text:
        # Not a workspace pane: a true no-op, unless the pane claims the
        # reviewer role (a nested agent with a stripped environment, say).
        return None, reviewer_claim_denial("SESSION_WORKSPACE_CONFIG is not set")

    config_path = canonical(Path(config_text))
    raw_config = read_raw_config(config_path)
    raw_active, raw_mode = raw_harness_state(raw_config)
    if not raw_active and not env_mode:
        # A stale or user-exported config pointer on an inactive/unreadable
        # config must never brick a shell: true no-op. A readable config with
        # a known schema that leaves the harness off stays a no-op for a
        # claimed reviewer too; an unreadable one does not.
        if (raw_config and isinstance(raw_config.get("project"), str)
                and isinstance(raw_config.get("repos"), dict) and raw_config["repos"]
                and raw_config.keys() <= {"project", "orchestrator", "repos", "runtimes", "defaults"}):
            # Compact projects have no role restrictions. A pane launched
            # with an active harness still takes the identity checks below.
            return None, None
        if raw_config is not None and raw_config.get("schema_version") in {1, 2, 3, 4, 5, 6}:
            return None, None
        return None, reviewer_claim_denial("its workspace config is missing, unreadable or not a known schema")
    failure_mode = env_mode if env_mode in {"audit", "enforce"} else raw_mode
    if failure_mode not in {"audit", "enforce"}:
        failure_mode = "enforce"
    if raw_config is None:
        return None, deny(None, tool, "identity.config", "active harness config is missing, unreadable, or invalid JSON", failure_mode, integrity=True)

    try:
        run = subprocess.run(
            ["bash", str(HERE / "workspace-plan.sh"), "--config", str(config_path), "--json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, deny(None, tool, "identity.config", "could not validate active harness config: %s" % exc, failure_mode, integrity=True)
    if run.returncode != 0:
        detail = (run.stderr or run.stdout).strip().splitlines()
        suffix = detail[0] if detail else "workspace-plan validation failed"
        return None, deny(None, tool, "identity.config", "active harness config failed closed: %s" % suffix, failure_mode, integrity=True)
    try:
        plan = json.loads(run.stdout)
    except ValueError:
        return None, deny(None, tool, "identity.config", "workspace-plan returned invalid JSON", failure_mode, integrity=True)

    harness = plan.get("harness") if isinstance(plan, dict) else None
    if not isinstance(harness, dict) or harness.get("active") is not True:
        if env_mode:
            return None, deny(None, tool, "identity.mode", "launcher says harness is active but validated config is inactive", failure_mode, integrity=True)
        return None, None
    mode = harness.get("mode")
    if mode not in {"audit", "enforce"}:
        return None, deny(None, tool, "identity.mode", "validated harness mode is invalid", failure_mode, integrity=True)
    if env_mode != mode:
        return None, deny(None, tool, "identity.mode", "launcher harness mode does not match validated config", mode, integrity=True)

    plan_guards = harness.get("guards")
    env_guards = os.environ.get("SESSION_WORKSPACE_GUARDS_JSON", "").strip()
    if plan_guards is None:
        if env_guards:
            return None, deny(None, tool, "identity.config", "launcher guard identity is present but validated config has no guards", mode, integrity=True)
        guards = {}
    elif not isinstance(plan_guards, dict):
        return None, deny(None, tool, "identity.config", "validated harness guards are invalid", mode, integrity=True)
    else:
        canonical_guards = json.dumps(plan_guards, sort_keys=True, separators=(",", ":"))
        if env_guards != canonical_guards:
            return None, deny(None, tool, "identity.config", "launcher guard identity does not match validated config; restart the pane", mode, integrity=True)
        guards = plan_guards

    required_env = {
        "SESSION_WORKSPACE_PROJECT_ROOT": os.environ.get("SESSION_WORKSPACE_PROJECT_ROOT", "").strip(),
        "SESSION_WORKSPACE_PANE_NAME": os.environ.get("SESSION_WORKSPACE_PANE_NAME", "").strip(),
        "SESSION_WORKSPACE_ROLE": os.environ.get("SESSION_WORKSPACE_ROLE", "").strip(),
        "SESSION_WORKSPACE_PANE_CWD": os.environ.get("SESSION_WORKSPACE_PANE_CWD", "").strip(),
    }
    missing = sorted(key for key, value in required_env.items() if not value)
    if missing:
        return None, deny(None, tool, "identity.missing", "active harness is missing engine identity: " + ", ".join(missing), mode, integrity=True)

    project = plan.get("project", {})
    project_root = canonical(Path(str(project.get("root", ""))))
    if canonical(Path(required_env["SESSION_WORKSPACE_PROJECT_ROOT"])) != project_root:
        return None, deny(None, tool, "identity.root", "launcher project root does not match validated config", mode, integrity=True)
    if not Path(config_text).expanduser().is_absolute() or Path(config_text).expanduser() != config_path:
        return None, deny(None, tool, "identity.config", "launcher config path is not canonical", mode, integrity=True)

    panes: List[dict] = []
    for session in plan.get("sessions", []):
        if isinstance(session, dict):
            panes.extend(p for p in session.get("panes", []) if isinstance(p, dict))
    pane_name = required_env["SESSION_WORKSPACE_PANE_NAME"]
    matches = [pane for pane in panes if pane.get("name") == pane_name]
    if len(matches) != 1:
        return None, deny(None, tool, "identity.pane", "launcher pane identity is unknown or ambiguous", mode, integrity=True)
    pane = matches[0]
    role_name = required_env["SESSION_WORKSPACE_ROLE"]
    pane_cwd = canonical(Path(required_env["SESSION_WORKSPACE_PANE_CWD"]))
    if pane.get("role") != role_name:
        return None, deny(None, tool, "identity.role", "launcher role does not match the configured pane", mode, integrity=True)
    if not pane.get("cwd") or canonical(Path(str(pane.get("cwd")))) != pane_cwd:
        return None, deny(None, tool, "identity.cwd", "launcher pane cwd does not match the configured pane", mode, integrity=True)
    for alias in ("SESSION_CHAT_PANE_NAME", "KNOWLEDGE_PANE_NAME"):
        value = os.environ.get(alias, "").strip()
        if value and value != pane_name:
            return None, deny(None, tool, "identity.alias", "%s disagrees with engine pane identity" % alias, mode, integrity=True)

    roles = harness.get("roles", {})
    semantic = ""
    for candidate in ("orchestrator", "executor", "reviewer"):
        if roles.get(candidate) == role_name:
            semantic = candidate
            break
    if not semantic:
        return None, deny(None, tool, "identity.role", "configured pane is not a harness role", mode, integrity=True)

    read_paths = pane.get("read_paths", [])
    if any(entry.get("kind") not in {"file", "directory"} for entry in read_paths):
        return None, deny(None, tool, "identity.read_paths", "pane read path is unavailable; inspect workspace-plan and restore the path or update config and restart", mode, integrity=True)
    read_identity = json.dumps(read_paths, sort_keys=True, separators=(",", ":")) if read_paths else ""
    if os.environ.get("SESSION_WORKSPACE_READ_PATHS_JSON", "") != read_identity:
        return None, deny(None, tool, "identity.read_paths", "launcher read paths do not match validated configuration; restart affected sessions", mode, integrity=True)

    scope = pane.get("scope")
    scope_env = os.environ.get("SESSION_WORKSPACE_SCOPE_JSON", "")
    # A launch pins the pane's own scope identity (compute-plan.jq
    # scope_identity), so another environment can be added or changed while
    # this pane runs. A pane launched by 0.13.1 or earlier pinned the whole
    # scope and keeps working until the environments change.
    pinned_forms = set()
    if scope is not None:
        pinned_forms.add(json.dumps(scope, sort_keys=True, separators=(",", ":")))
        if pane.get("scope_identity") is not None:
            pinned_forms.add(json.dumps(pane["scope_identity"], sort_keys=True, separators=(",", ":")))
    if (scope is None and scope_env) or (scope is not None and scope_env not in pinned_forms):
        return None, deny(None, tool, "identity.scope", "launcher scope does not match validated configuration; restart affected sessions", mode, integrity=True)
    environment = ""
    route_peers = frozenset()
    scoped = scope is not None
    own = None
    owned_panes = panes
    task_tag = ""
    peers_plan = plan.get("peers") if isinstance(plan.get("peers"), dict) else None
    peer_fields: dict = {}
    orchestrators = [p for p in panes if p.get("role") == roles.get("orchestrator")]
    if peers_plan is not None:
        # Peer orchestrators: sessions, workers and owners come from the
        # validated plan (the engine's instances.json is already expanded
        # into it), never from the launcher environment.
        if not scoped:
            return None, deny(None, tool, "identity.scope", "peers pane carries no scope", mode, integrity=True)
        orchestrator_role = roles.get("orchestrator")
        orchestrator_names = {str(p.get("name")) for p in panes if p.get("role") == orchestrator_role}
        worker_record = pane.get("worker") if isinstance(pane.get("worker"), dict) else None
        scheduler_grants = {canonical(Path(g["path"])) for entry in panes for g in entry.get("grants", []) or []
                            if isinstance(g, dict) and g.get("store") == "scheduler" and isinstance(g.get("path"), str) and g["path"]}
        if worker_record is not None:
            owner = str(worker_record.get("owner", ""))
            if semantic not in WORKER_ROLES or owner not in orchestrator_names:
                return None, deny(None, tool, "identity.topology", "peers worker has no orchestrator owner in the validated plan", mode, integrity=True)
            owner_pane = owner
            environment = str(worker_record.get("checkout", ""))
            own = next((e for e in scope.get("environments", []) if isinstance(e, dict) and e.get("id") == environment), None)
            if own is None:
                return None, deny(None, tool, "identity.scope", "peers worker names an unknown checkout", mode, integrity=True)
        elif semantic == "orchestrator":
            owner_pane = pane_name
        else:
            return None, deny(None, tool, "identity.topology", "peers executor/reviewer pane is not a registered worker", mode, integrity=True)
        owned_panes = [p for p in panes if isinstance(p.get("worker"), dict) and str(p["worker"].get("owner")) == owner_pane]
        orchestrators = [p for p in panes if p.get("name") == owner_pane]
        if semantic == "orchestrator":
            route_peers = frozenset(orchestrator_names - {pane_name})
        peer_fields = {
            "peers": True,
            "owner": owner_pane if worker_record is not None else "",
            "peers_session": str(peers_plan.get("session", "")),
            "orchestrator_session_ids": frozenset(str(s["id"]) for s in plan["sessions"] if isinstance(s, dict)
                                                  and (s.get("instance") or str(s.get("id")) == str(peers_plan.get("session", "")))),
            "worker_owners": tuple((str(p["name"]), str(p["worker"].get("owner"))) for p in panes if isinstance(p.get("worker"), dict)),
            "environment_ids": frozenset(str(e["id"]) for e in scope.get("environments", []) if isinstance(e, dict) and "id" in e),
            "scheduler_fallback": next(iter(scheduler_grants)) if len(scheduler_grants) == 1 else None,
        }
    elif scoped:
        root_name = scope.get("root_orchestrator")
        environments = scope.get("environments", [])
        current_session = next(s["id"] for s in plan["sessions"] if any(p["name"] == pane_name for p in s["panes"]))
        own = next((e for e in environments if current_session in e["development"] + e["services"]), None)
        if own:
            environment = own["id"]
            if scope.get("environment") != environment:
                return None, deny(None, tool, "identity.scope", "launcher environment does not match ownership", mode, integrity=True)
            own_ids = own["development"] + own["services"]
            owned_panes = [p for s in plan["sessions"] if s["id"] in own_ids for p in s["panes"]]
            coordinator = own.get("orchestrator", root_name)
            # An environment with no local orchestrator is run by the root,
            # whose tasks carry environment=root (scoped_task).
            task_tag = environment if own.get("orchestrator") else "root"
            orchestrators = [p for p in panes if p["name"] == coordinator]
            if semantic == "orchestrator":
                route_peers = (frozenset(p["name"] for p in panes if p.get("role") == roles.get("orchestrator") and p["name"] != pane_name)
                               if pane_cwd == project_root else frozenset([root_name]) if root_name else frozenset())
        else:
            if pane_name != root_name:
                return None, deny(None, tool, "identity.scope", "unbound harness pane", mode, integrity=True)
            # Root addresses local coordinators, and workers only in environments
            # deliberately configured without a local coordinator.
            direct_ids = [sid for e in environments if not e.get("orchestrator") for sid in e["development"] + e["services"]]
            owned_panes = [p for s in plan["sessions"] if s["id"] in direct_ids for p in s["panes"]]
            route_peers = frozenset(e["orchestrator"] for e in environments if e.get("orchestrator"))
            orchestrators = [p for p in panes if p["name"] == root_name]
    if len(orchestrators) != 1:
        return None, deny(None, tool, "identity.topology", "validated topology has no unique scope orchestrator", mode, integrity=True)
    scheduler_store = (peers_plan if peers_plan is not None else plan).get("scheduler_store")
    if semantic == "orchestrator" and isinstance(scheduler_store, str) and scheduler_store.startswith("/"):
        peer_fields["task_ledger"] = canonical(Path(scheduler_store)) / "tasks"
    executor_panes = frozenset(str(p["name"]) for p in owned_panes if p.get("role") == roles.get("executor"))
    reviewer_panes = frozenset(str(p["name"]) for p in owned_panes if p.get("role") == roles.get("reviewer"))
    worker_roots = {canonical(Path(str(p["cwd"]))) for p in panes if p.get("cwd") and p.get("role") in {roles.get("executor"), roles.get("reviewer")}}
    if peers_plan is not None:
        # Every checkout is child content whether or not a worker runs on it.
        worker_roots = {canonical(project_root / str(e["cwd"]) if not Path(str(e["cwd"])).is_absolute() else Path(str(e["cwd"])))
                        for e in scope.get("environments", []) if isinstance(e, dict) and e.get("cwd")}
    # Lanes on linked worktrees share one git common dir (refs, hooks, config)
    # and, for a non-bare repository, the main checkout that holds it. Both are
    # child content: an orchestrator that may not write a lane's worktree must
    # not rewrite the hooks or refs every lane runs, either. A main checkout
    # that holds the project root or this pane's own cwd stays writable here
    # (its common dir does not).
    shared_roots = set()
    for worker_root in worker_roots:
        for shared in linked_worktree_shared_roots(worker_root):
            if shared.name == ".git" or not (within(project_root, shared) or within(pane_cwd, shared)):
                shared_roots.add(shared)
    child_roots = tuple(sorted(worker_roots | shared_roots, key=str))
    # The coordination stores the engine actually grants THIS pane (its
    # --add-dir grants plus its memory shard) are readable/addressable roots
    # for helper operands even though they live outside a child's cwd.
    grant_paths = set()
    message_paths = set()
    for grant in pane.get("grants", []) or []:
        if isinstance(grant, dict) and isinstance(grant.get("path"), str) and grant["path"]:
            grant_path = canonical(Path(grant["path"]))
            grant_paths.add(grant_path)
            if grant.get("store") == "messages":
                message_paths.add(grant_path)
    # (the memory shard is a grant like any other: it is present in
    # pane.grants only when roles.<r>.grants lists "memory")
    claude_home, codex_home = provider_homes()
    context = Context(
        mode=mode,
        semantic_role=semantic,
        pane_name=pane_name,
        pane_cwd=pane_cwd,
        project_root=project_root,
        config_path=config_path,
        orchestrator_pane=str(orchestrators[0]["name"]),
        executor_panes=executor_panes,
        reviewer_panes=reviewer_panes,
        child_roots=child_roots,
        memory_grants=tuple(canonical(Path(g["path"])) for g in pane.get("grants", []) or []
                            if g.get("store") == "memory" and g.get("path")),
        context_grants=tuple(canonical(Path(g["path"])) for g in pane.get("grants", []) or []
                             if g.get("store") == "contexts" and g.get("path")),
        grant_roots=tuple(sorted(grant_paths, key=str)),
        message_roots=tuple(sorted(message_paths, key=str)),
        plan_panes=frozenset(p["name"] for p in panes),
        project_id=str(project.get("id", "")),
        session_panes=tuple((str(s.get("id", "")), str(p.get("name", "")), str(p.get("role", "")), str(p.get("launch", "always")))
                            for s in plan.get("sessions", []) if isinstance(s, dict)
                            for p in s.get("panes", []) if isinstance(p, dict)),
        stop_scope_all=configured_stop_scope(config_path) == "all",
        plan_message_roots=tuple(sorted({canonical(Path(g["path"])) for p in panes
                                        for g in p.get("grants", []) if g.get("store") == "messages"}, key=str)),
        claude_home=claude_home,
        codex_home=codex_home,
        guards=guards,
        audit_ttl_minutes=(plan["harness"].get("gates") or {}).get("audit_ttl_minutes") or 0,
        environment=environment,
        route_peers=route_peers,
        scoped=scoped,
        read_paths=tuple((Path(entry["path"]), entry["kind"]) for entry in read_paths) if semantic in {"reviewer", "executor"} else (),
        session_ids=frozenset(own["development"] + own["services"]) if scoped and own and peers_plan is None else frozenset(),
        shared_session_ids=frozenset(own.get("shared_sessions", [])) if scoped and own and semantic == "orchestrator" else frozenset(),
        task_tag=task_tag,
        state_dir=engine_state_dir() if peers_plan is not None else None,
        lane_branch=str(own["branch"]) if scoped and own and semantic == "executor" and isinstance(own.get("branch"), str) else "",
        lane_branches=frozenset(str(e["branch"]) for e in (scope.get("environments", []) if scoped else [])
                                if isinstance(e, dict) and isinstance(e.get("branch"), str)) if semantic == "orchestrator" else frozenset(),
        # An orchestrator with no workers yet still resolves the one scheduler
        # grant any pane of the plan carries.
        cleanup_mail_root=coordination_store_root(pane, owned_panes, semantic, "messages"),
        scheduler_root=coordination_store_root(pane, owned_panes, semantic, "scheduler") or (
            peer_fields.get("scheduler_fallback") if semantic == "orchestrator" else None),
        **{k: v for k, v in peer_fields.items() if k != "scheduler_fallback"},
    )
    return context, None


# ---------------------------------------------------------------------------
# Shell parsing
# ---------------------------------------------------------------------------

# shlex removes quotes. For the peer write floors only, retain literal shell
# metacharacters through argv_fields (which can slice attached option values).
# NUL is rejected in the input, so these internal escapes cannot be forged.
PEER_KEYWORD = "\x00keyword:"
PEER_SHELL_PART = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?<![^ \t\n])[0-9]+(?=[<>])|"""
    r"(?<![^ \t\n;&|()<>])(?P<keyword>if|then|elif|else|do|while|until|for|!|time(?=[ \t]+\{)|[{}])"
    r"(?![^ \t\n;&|()<>])", re.S)
PEER_LITERAL = {ord(c): "\x00%02x" % ord(c) for c in "*?{}[]~$`;&|()<>\\"}
PEER_ESCAPE = re.compile(r"\x00([0-9a-f]{2})")
PEER_SUBSTITUTION = re.compile(r"\$\x00sub:([0-9a-f]+):")
PEER_QUOTED = "\x00q"
PEER_SCALAR = re.compile(r"[A-Za-z_0-9]|\{[A-Za-z_][A-Za-z_0-9]*\}|\x00sub:")
PEER_VARIABLE = re.compile(r"\$(?:\{|\x007b)?([A-Za-z_][A-Za-z_0-9]*)")


def peer_substitution_text(match: re.Match) -> str:
    return bytes.fromhex(match[1]).decode("utf-8", "surrogatepass")


def mask_peer_substitutions(command: str) -> str:
    """Keep a substitution in its outer argv word and retain its shell source.
    shlex splits unquoted $(...) and strips the inner quoting in "$(...)".
    """
    if "$(" not in command and "`" not in command:
        return command
    spans = []

    def scan(index: int, closer: str = "", depth: int = 0) -> int:
        if depth > 24:
            raise PolicyFailure("bash.parse", "command substitutions are nested too deeply")
        quote = ""
        groups = 0
        while index < len(command):
            char = command[index]
            if closer == "`" and char == "`":
                if quote:
                    raise PolicyFailure("bash.parse", "ambiguous quoting in backtick substitution")
                return index
            if char == "\\" and quote != "'":
                if closer == "`" and command[index + 1:index + 2] in ("$", "`", "\\"):
                    raise PolicyFailure("bash.parse", "ambiguous escape in backtick substitution")
                index += 2
                continue
            if char == quote:
                quote = ""
            elif not quote and char in "'\"":
                quote = char
            elif quote != "'":
                dollar = command.startswith("$(", index) and not command.startswith("$((", index)
                if dollar or char == "`":
                    end = scan(index + (2 if dollar else 1), ")" if dollar else "`", depth + 1)
                    if not closer:
                        spans.append((index, end + 1))
                    index = end
                elif closer and not quote:
                    if char == "(":
                        groups += 1
                    elif char == ")" and closer == ")":
                        if not groups:
                            return index
                        groups -= 1
                    # These shell forms can contain a closing delimiter as data.
                    elif (command.startswith("<<", index) or
                          ((index == 0 or command[index - 1] in " \t\n;|&(") and
                           (char == "#" or re.match(r"case\b", command[index:index + 5])))):
                        raise PolicyFailure("bash.parse", "could not delimit command substitution safely")
            index += 1
        if closer:
            raise PolicyFailure("bash.parse", "unterminated command substitution")
        return index

    scan(0)
    parts = []
    last = 0
    for start, end in spans:
        parts.extend((command[last:start], "$\x00sub:" + command[start:end].encode("utf-8", "surrogatepass").hex() + ":"))
        last = end
    return "".join(parts) + command[last:]


def peer_shell_part(match: re.Match) -> str:
    part = match.group()
    if part[0] == "'":
        return part.translate(PEER_LITERAL)
    if part[0] == '"':
        def double_quoted(m: re.Match) -> str:
            word = m.group()
            if word == "$":
                # A quoted scalar or command output stays one word. Other
                # expansions (including "$@") may supply additional options.
                return PEER_QUOTED + word if PEER_SCALAR.match(m.string, m.end()) else word
            if word[0] == "\\":
                char = word[1]
                if char in '$`"\\':
                    return "\x00%02x" % ord(char)
            return word.translate(PEER_LITERAL)
        return '"' + re.sub(r"\\.|[$*?{}\[\]~;&|()<>]", double_quoted, part[1:-1], flags=re.S) + '"'
    if part[0] == "\\":
        return PEER_LITERAL.get(ord(part[1]), part)
    if part.isdigit():
        return " "  # an IO number immediately before a redirection
    return PEER_KEYWORD + part


def peer_literal(word: str) -> str:
    word = PEER_SUBSTITUTION.sub(peer_substitution_text, word.replace(PEER_QUOTED, ""))
    return PEER_ESCAPE.sub(lambda m: chr(int(m[1], 16)), word.replace(PEER_KEYWORD, ""))


def peer_filename(word: str) -> Path:
    # Only an unquoted leading tilde expands.
    path = Path(peer_literal(word))
    return path.expanduser() if word.startswith("~") else path


def parse_shell(command: str, *, peer_paths: bool = False) -> List[str]:
    if "\x00" in command or "\r" in command:
        raise PolicyFailure("bash.parse", "shell command contains a forbidden control byte")
    braces = "{" in command or "}" in command
    if peer_paths:
        command = PEER_SHELL_PART.sub(peer_shell_part, mask_peer_substitutions(command))
    elif braces:
        # Remember which reserved words were unquoted before shlex drops quotes.
        command = PEER_SHELL_PART.sub(lambda m: PEER_KEYWORD + m[0] if m.lastgroup else m[0], command)
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError as exc:
        raise PolicyFailure("bash.parse", "could not parse shell command safely: %s" % exc) from exc
    if braces:
        command_start = True
        for index, token in enumerate(tokens):
            if token.startswith(PEER_KEYWORD):
                word = token[len(PEER_KEYWORD):]
                # A brace in command position delimits a group. Within an
                # argument list, a standalone brace is ordinary data.
                if word in {"{", "}"} and command_start:
                    tokens[index] = ";"
                else:
                    if not peer_paths or word in {"{", "}", "time"}:
                        tokens[index] = word
                    command_start = command_start and word not in {"for", "{", "}"}
            else:
                command_start = is_control(token) and "<" not in token and ">" not in token
    return tokens


def has_unquoted_expansion(command: str) -> bool:
    """True when the raw command carries any shell expansion or control that
    would run before a helper sees its argv: metacharacters outside quotes,
    or $ / backtick anywhere except inside single quotes. Decided on the RAW
    text, before normalization, so normalization can only narrow trust."""
    in_single = False
    in_double = False
    index = 0
    length = len(command)
    while index < length:
        char = command[index]
        if in_single:
            if char == "'":
                in_single = False
        elif in_double:
            if char == "\\" and index + 1 < length:
                index += 2
                continue
            if char == '"':
                in_double = False
            elif char in "$`":
                return True
        else:
            if char == "\\" and index + 1 < length:
                index += 2
                continue
            if char == "'":
                in_single = True
            elif char == '"':
                in_double = True
            elif char in "$`" or char in CONTROL_CHARS or char == "\n":
                return True
        index += 1
    return in_single or in_double


def heredoc_delimiters(line: str) -> List[Tuple[str, bool]]:
    """The (delimiter, strip_tabs) of each `<<WORD` / `<<-WORD` on LINE, in
    order. The delimiter is the unquoted word, as the shell compares it."""
    out: List[Tuple[str, bool]] = []
    tokens = parse_shell(line)
    for index, token in enumerate(tokens[:-1]):
        if token != "<<":
            continue
        word = tokens[index + 1]
        strip = word.startswith("-")
        if strip:
            word = word[1:] or (tokens[index + 2] if index + 2 < len(tokens) else "")
        out.append((word, strip))
    return out


def command_lines(command: str, heredocs: Optional[List[str]] = None) -> str:
    """COMMAND as the shell runs it line by line: an unquoted newline ends a
    command (it becomes `;`), a backslash-newline joins lines, an unquoted
    `#` comment is dropped and a heredoc body is dropped (it is the stdin of
    the command that opened it, never a command). parse_shell folds a
    newline into whitespace, so `ls<newline>python3 -c ...` would otherwise
    read as one `ls` command. Used to narrow the floor only."""
    out: List[str] = []
    line: List[str] = []
    in_single = in_double = False
    index = 0
    length = len(command)
    while index < length:
        char = command[index]
        if in_single:
            line.append(char)
            in_single = char != "'"
            index += 1
            continue
        if char == "\\" and index + 1 < length:
            if command[index + 1] != "\n":
                line.append(command[index : index + 2])
            index += 2
            continue
        if in_double:
            line.append(char)
            in_double = char != '"'
            index += 1
            continue
        if char == "#" and (not line or (len(line[-1]) == 1 and (line[-1].isspace() or line[-1] in CONTROL_CHARS))):
            while index < length and command[index] != "\n":
                index += 1
            continue
        if char == "\n":
            text = "".join(line)
            out.append(text + ";")
            line = []
            index += 1
            for delimiter, strip in heredoc_delimiters(text):
                start = index
                stop = length
                while index < length:
                    end = command.find("\n", index)
                    end = length if end < 0 else end
                    line_start = index
                    body = command[index:end]
                    index = min(end + 1, length)
                    if (body.lstrip("\t") if strip else body) == delimiter:
                        stop = line_start
                        break
                if heredocs is not None:
                    heredocs.append(command[start:stop])
            continue
        line.append(char)
        in_single = char == "'"
        in_double = char == '"'
        index += 1
    out.append("".join(line))
    return "".join(out)


def is_control(token: str) -> bool:
    return token in CONTROL_TOKENS or (bool(token) and set(token) <= CONTROL_CHARS)


REDIRECT_OPS = {">", ">>", ">|", "<", "<>", "&>", "&>>", ">&", "<&"}
WRITE_REDIRECT_OPS = {">", ">>", ">|", "<>", "&>", "&>>", ">&"}
# Sentinel appended to a segment that writes through a redirection. Carries
# a NUL so it can never be mistaken for a path operand or a command.
REDIR_WRITE_MARK = "\x00redirect-write"
REDIR_PATH_PREFIX = "\x00redirect-path:"
STDIN_TEXT_PREFIX = "\x00stdin:"


def segments(tokens: List[str], *, peer_paths: bool = False) -> List[List[str]]:
    """Split on control operators. A redirection's target is NOT a new
    command: it is a filename by definition, so it is folded into the current
    segment as an explicit path (`./name` when bare, so bare/space/symlink
    forms all canonicalize) and the segment is marked as writing when the
    redirection writes. Heredoc/herestring bodies are data and are skipped;
    fd duplications (`2>&1`, `>&-`) name no file."""
    out: List[List[str]] = []
    current: List[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in REDIRECT_OPS:
            target = tokens[index + 1] if index + 1 < len(tokens) else None
            index += 1
            if target is not None and not is_control(target):
                index += 1
                if not (token in {">&", "<&"} and (target.isdigit() or target == "-")):
                    if not (target in {".", "..", "~"} or target.startswith(("/", "./", "../", "~/"))):
                        target = "./" + target
                    # Keep shell-opened files out of command argv: a data
                    # option such as grep -e must never consume this target.
                    current.append(REDIR_PATH_PREFIX + target)
                    if token in WRITE_REDIRECT_OPS and not (peer_paths and target == "/dev/null"):
                        current.append(REDIR_WRITE_MARK)
            continue
        if token in {"<<", "<<<", "<<-"}:
            index += 2
            continue
        if is_control(token):
            if current:
                out.append(current)
            current = []
        else:
            current.append(token)
        index += 1
    if current:
        out.append(current)
    return out


PRIVILEGE_WRAPPERS = {"sudo", "doas", "su", "runuser", "pkexec"}
LAUNCH_WRAPPERS = {"env", "command", "builtin", "exec", "nohup", "time"}
ASSIGNMENT_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*=.*\Z")


class Wrapped(object):
    """Result of parse_wrappers: the REAL argv after every reviewed wrapper
    hop; the env --chdir targets as ONE LIST PER env HOP, in hop order
    (nested env hops COMPOSE: `env -C a env -C b CMD` runs CMD in <cwd>/a/b;
    within one env a repeated -C/--chdir behaves like env itself -- the LAST
    value wins, resolved against that env's starting cwd -- while every
    given value is still validated); and every assignment value that may be
    a path operand."""

    def __init__(self, argv: List[str], chdirs: List[List[str]], values: List[str]) -> None:
        self.argv = argv
        self.chdirs = chdirs
        self.values = values


def parse_wrappers(segment: List[str]) -> Wrapped:
    """THE wrapper grammar, shared by every classifier. Reviewed literal forms
    only:
      NAME=value ...                      (any count, any hop)
      env [-i|--ignore-environment] [-u NAME|--unset NAME|--unset=NAME]
          [-C DIR|-CDIR|--chdir DIR|--chdir=DIR] [NAME=value ...] [--]
      command CMD ...   (command -v/-V is a query, not a wrapper)
      builtin CMD ...
      exec CMD ...      nohup CMD ...      time CMD ...   (NO options)
    Anything else in wrapper position fails closed: a privilege wrapper
    (sudo/doas/su/runuser/pkexec) at any hop is shell.privilege; an
    unsupported, dynamic, or missing wrapper option (exec -a/-l/-c,
    nohup --, time -o/-p, /usr/bin/time -o, env -S/--split-string, ...)
    is shell.wrapper. A privileged or re-parsed argv is never modelled."""
    index = 0
    chdirs: List[List[str]] = []
    values: List[str] = [t[len(REDIR_PATH_PREFIX):] for t in segment if t.startswith(REDIR_PATH_PREFIX)]
    segment = [t for t in segment if not t.startswith((REDIR_PATH_PREFIX, STDIN_TEXT_PREFIX))]
    while index < len(segment):
        token = segment[index]
        if token == REDIR_WRITE_MARK:
            index += 1
            continue
        if ASSIGNMENT_RE.fullmatch(token):
            values.append(token.split("=", 1)[1])
            index += 1
            continue
        name = Path(token).name
        if name in PRIVILEGE_WRAPPERS:
            raise PolicyFailure("shell.privilege", "privilege wrappers are outside strict-v1 for every role: %s" % name)
        if name == "env":
            index += 1
            hop: List[str] = []
            while index < len(segment):
                option = segment[index]
                if ASSIGNMENT_RE.fullmatch(option):
                    values.append(option.split("=", 1)[1])
                    index += 1
                    continue
                if not option.startswith("-"):
                    break
                if option in {"-i", "--ignore-environment"}:
                    index += 1
                    continue
                if option in {"-u", "--unset"}:
                    if index + 1 >= len(segment) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", segment[index + 1]):
                        raise PolicyFailure("shell.wrapper", "env %s requires a literal variable name" % option)
                    index += 2
                    continue
                if option.startswith("--unset="):
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", option.split("=", 1)[1]):
                        raise PolicyFailure("shell.wrapper", "env --unset= requires a literal variable name")
                    index += 1
                    continue
                if option in {"-C", "--chdir"}:
                    if index + 1 >= len(segment) or segment[index + 1].startswith("-") or not segment[index + 1]:
                        raise PolicyFailure("shell.wrapper", "env %s requires a literal directory" % option)
                    hop.append(segment[index + 1])
                    index += 2
                    continue
                if option.startswith("--chdir="):
                    hop.append(option.split("=", 1)[1])
                    index += 1
                    continue
                if re.fullmatch(r"-C.+", option):
                    hop.append(option[2:])
                    index += 1
                    continue
                if option == "--":
                    index += 1
                    break
                raise PolicyFailure("shell.wrapper", "unsupported env option is outside strict-v1: %s" % option)
            if hop:
                chdirs.append(hop)
            continue
        if name == "command":
            index += 1
            if index < len(segment) and segment[index].startswith("-"):
                if segment[index] in {"-v", "-V"}:
                    # `command -v X` is a lookup query, not a launch wrapper.
                    return Wrapped(segment[index - 1 :], chdirs, values)
                raise PolicyFailure("shell.wrapper", "unsupported command option is outside strict-v1: %s" % segment[index])
            continue
        if name == "builtin":
            index += 1
            if index < len(segment) and segment[index].startswith("-"):
                raise PolicyFailure("shell.wrapper", "builtin options are outside strict-v1: %s" % segment[index])
            continue
        if name in {"exec", "nohup", "time"}:
            index += 1
            if index < len(segment) and segment[index].startswith("-"):
                raise PolicyFailure("shell.wrapper", "%s options are outside strict-v1: %s" % (name, segment[index]))
            continue
        break
    argv = [t for t in segment[index:] if t != REDIR_WRITE_MARK] if index < len(segment) else []
    return Wrapped(argv, chdirs, values)


def unwrap_prefixes(tokens: List[str]) -> List[str]:
    """The real argv after every reviewed wrapper hop (see parse_wrappers)."""
    return parse_wrappers(tokens).argv


def command_basename(tokens: List[str]) -> str:
    argv = unwrap_prefixes(tokens)
    return Path(argv[0]).name if argv else ""


def git_subcommand(tokens: List[str], flags: Optional[set] = None) -> Tuple[str, int]:
    """Return (subcommand, index) for a git argv, honoring global options.
    Raises for a non-allowlisted global option (they can redirect execution:
    -c, --exec-path, --config-env ...). When FLAGS is a set, every parsed
    value-less global flag is added to it (option VALUES never are)."""
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in READ_GIT_GLOBAL_FLAGS:
            if flags is not None:
                flags.add(token)
            index += 1
            continue
        if token in READ_GIT_VALUE_OPTIONS:
            if index + 1 >= len(tokens):
                raise PolicyFailure("reviewer.git", "%s requires a literal value" % token)
            index += 2
            continue
        if token.startswith("-C") and len(token) > 2:
            # attached form `-C<dir>`: the directory is a path operand that
            # containment and child-write checks resolve separately
            index += 1
            continue
        if any(token.startswith(option + "=") for option in READ_GIT_VALUE_OPTIONS if option.startswith("--")):
            index += 1
            continue
        if token.startswith("-"):
            raise PolicyFailure("reviewer.git", "Git global option is not read-only allowlisted: %s" % token)
        break
    if index >= len(tokens):
        raise PolicyFailure("reviewer.git", "git requires a subcommand")
    return tokens[index], index


def git_is_read_only(tokens: List[str]) -> bool:
    tokens = unwrap_prefixes(tokens)
    try:
        sub, index = git_subcommand(tokens)
    except PolicyFailure:
        return False
    if sub not in READ_GIT:
        return False
    rest = tokens[index + 1 :]
    if any(t in GIT_DANGEROUS or any(t.startswith(flag + "=") for flag in GIT_DANGEROUS) for t in rest):
        return False
    positionals = [t for t in rest if not t.startswith("-")]
    if sub == "branch":
        # `git branch <name>` CREATES a branch: a positional is read-only only
        # under an explicit listing mode.
        if any(t in GIT_BRANCH_WRITE_FLAGS for t in rest):
            return False
        if positionals and not any(t in {"-l", "--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"} for t in rest):
            return False
    if sub == "tag":
        if any(t in GIT_TAG_WRITE_FLAGS for t in rest):
            return False
        if positionals and not any(t in {"-l", "--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"} for t in rest):
            return False
    if sub == "remote":
        if any(t in GIT_REMOTE_WRITE_SUBS for t in rest):
            return False
        if positionals and positionals[0] not in {"show", "get-url"}:
            return False
    if sub == "reflog":
        if any(t in GIT_REFLOG_WRITE_SUBS for t in rest):
            return False
        if rest and not rest[0].startswith("-") and rest[0] not in GIT_REFLOG_READ_SUBS:
            return False
    return True


GLOB_CHARS = "*?{}["


def path_operand_value(token: str) -> str:
    if (token.startswith("--") and "=" in token) or ASSIGNMENT_RE.fullmatch(token):
        return token.split("=", 1)[1]
    if re.fullmatch(r"-C.+", token):
        return token[2:]
    return token


def candidate_path(token: str, base: Path, child_rel_names: Tuple[str, ...] = (), resolve: bool = True,
                   literal: bool = False, globs_quoted: bool = False) -> Optional[Path]:
    """Resolve one argv token as a path operand, or None when it is data.
    Path forms: absolute, ./ ../ ~/ prefixed, bare . / .. / ~, anything with a
    slash, `--opt=PATH`, an attached cwd option (`-C..`, `-C/tmp`), an
    assignment value (`OUT=/tmp/x`), and a BARE relative name that names an
    existing entry under BASE (the symlink-escape shape, `cat escape-link`,
    with or without whitespace). Free text that names nothing stays data.

    GLOBS_QUOTED (default False) is the H1 permission: the caller proved on
    the RAW command text (has_unquoted_glob) that every `*?{}[` in the argv
    was quoted or backslash-escaped, or (executor floor) is a bare `{}`
    argument word, so the shell passes it through literally.
    Only then are those characters ordinary path text; the path is resolved,
    contained and symlink-checked exactly like any other literal. `$` or a
    backtick in a token read as a path operand is dynamic in every mode (the
    raw scanners refuse real expansions before this point). A glob-bearing
    path with a `..`
    component is refused even so: a tool that globs by itself could match a
    symlinked directory and make the lexical collapse of `..` wrong."""
    value = token if literal else path_operand_value(token)
    if not value or value == "-" or (not literal and value.startswith("-")) or any(char in value for char in "\n\r\x00"):
        return None
    if value == "/dev/null":
        return Path(value)
    prefixed = value in {".", "..", "~"} or value.startswith(("/", "./", "../", "~/"))
    has_whitespace = any(char.isspace() for char in value)
    looks_path = prefixed or (not has_whitespace and ("/" in value or value in child_rel_names))
    has_glob = any(char in value for char in GLOB_CHARS)
    dynamic = "$" in value or "`" in value or (has_glob and not globs_quoted)
    if not looks_path:
        # Unquoted expansions/globs are refused by the raw-command scanners
        # before this point; a quoted one ('a*b') is a literal pattern, data.
        if dynamic:
            return None
        try:
            if not os.path.lexists(str(base / value)):
                return None
        except (OSError, ValueError):
            return None
    if dynamic:
        raise PolicyFailure("path.dynamic", "dynamic or globbed path operands are outside strict-v1")
    if has_glob and ".." in value.split("/"):
        raise PolicyFailure("path.dynamic", "a quoted glob path operand cannot contain .. components")
    path = Path(value).expanduser()
    path = path if path.is_absolute() else base / path
    return canonical(path) if resolve else path


GIT_PATHSPEC_CONFLICT_FLAGS = {"--glob-pathspecs", "--icase-pathspecs", "--noglob-pathspecs"}
# The ONLY Git subcommands whose pathspec positions the H1 grant classifies.
# Each entry: (revisions may precede `--`, short options whose value may be a
# separate argv token, long options whose value may be a separate argv token).
# Any other subcommand or alias gets no grant. The tables list only options
# that really take a value: an option missing here has its separate value
# treated as a pathspec, which is the stricter direction.
GIT_PATHSPEC_SUBCOMMANDS = {
    "add": (False, "", frozenset()),
    "rm": (False, "", frozenset()),
    "status": (False, "", frozenset()),
    "ls-files": (False, "xX", frozenset({"--exclude", "--exclude-from"})),
    "commit": (False, "mFCct", frozenset({"--message", "--file", "--author", "--date", "--reuse-message", "--reedit-message", "--template", "--fixup", "--squash"})),
    "diff": (True, "", frozenset()),
    "restore": (True, "s", frozenset({"--source"})),
    "checkout": (True, "bB", frozenset()),
    "log": (True, "n", frozenset({"--max-count", "--skip", "--since", "--until", "--after", "--before", "--author", "--committer", "--grep"})),
    "show": (True, "n", frozenset({"--max-count", "--skip", "--since", "--until", "--after", "--before", "--author", "--committer", "--grep"})),
}
# Other global options whose arity is known (they never take a separate value).
GIT_NOARG_GLOBALS = {"--exec-path", "--version", "--help", "--html-path", "--man-path", "--info-path"}
GIT_REV_SYNTAX_RE = re.compile(r"(@|\^)\{[^{}]*\}")


def has_glob_char(value: str) -> bool:
    return any(char in value for char in GLOB_CHARS)


def git_globals(argv: List[str]) -> Tuple[Optional[int], bool, bool, List[str], bool]:
    """Small never-raising scan of Git's global options, used ONLY for the H1
    grant (it is deliberately not git_subcommand's wider allowlist). Returns
    (subcommand index or None when an option of unknown arity hides it,
    saw --literal-pathspecs, saw a conflicting --glob/--icase/--noglob-
    pathspecs, every -C value, saw any other global option)."""
    literal = conflict = other = False
    cdirs: List[str] = []
    index = 1
    while index < len(argv):
        token = argv[index]
        if token == "--literal-pathspecs":
            literal = True
        elif token in GIT_PATHSPEC_CONFLICT_FLAGS:
            conflict = True
        elif token == "-C" or token in {"-c", "--git-dir", "--work-tree", "--namespace"}:
            if index + 1 >= len(argv):
                return None, literal, conflict, cdirs, True
            if token == "-C":
                cdirs.append(argv[index + 1])
            else:
                other = True
            index += 1
        elif token.startswith("-C") and len(token) > 2:
            cdirs.append(token[2:])
        elif token.startswith("-"):
            other = True
            if not (token in READ_GIT_GLOBAL_FLAGS or token in GIT_NOARG_GLOBALS or "=" in token):
                return None, literal, conflict, cdirs, True
        else:
            return index, literal, conflict, cdirs, other
        index += 1
    return None, literal, conflict, cdirs, other


def git_pathspec_operands(sub: str, rest: List[str]) -> List[str]:
    """The argv tokens of a SUPPORTED subcommand that sit in pathspec position:
    every operand after `--`, plus the non-option positionals before it. For
    a revision-taking subcommand (diff, log, show, checkout, restore) the
    positionals before an explicit `--` are revisions, not pathspecs, and so
    is a positional whose only glob characters are revision syntax such as
    `HEAD@{1}` or `HEAD^{tree}`. Option names and the values of options that
    take a value are never pathspecs (`-m 'fix [id]'`, `--format=[%h]`)."""
    revs_first, short_values, long_values = GIT_PATHSPEC_SUBCOMMANDS[sub]
    before: List[str] = []
    after: List[str] = []
    dashdash = False
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if dashdash:
            after.append(token)
        elif token == "--":
            dashdash = True
        elif token.startswith("--"):
            if "=" not in token and token in long_values:
                index += 1
        elif token.startswith("-") and token != "-":
            for offset in range(1, len(token)):
                if token[offset] in short_values:
                    if offset == len(token) - 1:
                        index += 1
                    break
        else:
            before.append(token)
    if revs_first:
        before = [] if dashdash else [t for t in before if not (has_glob_char(t) and not has_glob_char(GIT_REV_SYNTAX_RE.sub("", t)))]
    return before + after


def quoted_globs_literal(argv: List[str], globs_quoted: bool) -> bool:
    """Whether quoted `*?{}[` in ARGV's operands may be read as literal path
    text (see candidate_path). GLOBS_QUOTED is the caller's proof from the raw
    scan. Shell quoting does not stop Git from globbing a pathspec itself, so
    for git the proof is not enough. The git grant applies ONLY when ALL hold:
      - the subcommand is in GIT_PATHSPEC_SUBCOMMANDS;
      - `--literal-pathspecs` is a global option before the subcommand;
      - the only other global option is `-C .` (every -C value exactly `.`);
        any -c, --git-dir, --work-tree, --namespace, --no-pager, ... or other
        -C value ends the grant, because they change which tree or base the
        operands resolve against and the policy cannot follow that;
      - no --glob/--icase/--noglob-pathspecs anywhere.
    Inside the grant these are refused: a pathspec operand that starts with
    `:` (pathspec magic, with or without glob characters) and, when a
    glob-bearing token is present, --pathspec-from-file / --pathspec-file-nul.
    Outside the grant the old rule stands and is made explicit: a pathspec-
    position operand (git_pathspec_operands; for an unsupported subcommand,
    every operand after `--`) or a -C value that contains a glob character
    raises path.dynamic. Without that, a bare operand such as `a[1]` would fall
    through candidate_path as data. Inert values (commit messages, --format
    text, revisions) are never refused only for containing brackets.
    Non-git commands are unaffected."""
    if not globs_quoted:
        return False
    if not argv or Path(argv[0]).name != "git":
        return True
    sub_index, literal, conflict, cdirs, other = git_globals(argv)
    sub = argv[sub_index] if sub_index is not None else None
    rest = argv[sub_index + 1 :] if sub_index is not None else argv[1:]
    supported = sub in GIT_PATHSPEC_SUBCOMMANDS
    if supported:
        specs = git_pathspec_operands(sub, rest)
    else:
        specs = rest[rest.index("--") + 1 :] if "--" in rest else []
    if any(has_glob_char(value) for value in cdirs):
        raise PolicyFailure("path.dynamic", "a Git -C directory with glob characters cannot be checked for symlinks")
    grant = (supported and literal and not conflict and not other
             and all(value == "." for value in cdirs)
             and not any(token in GIT_PATHSPEC_CONFLICT_FLAGS for token in rest))
    if grant:
        if any(token.startswith(":") for token in specs):
            raise PolicyFailure("path.dynamic", "Git pathspec magic is outside strict-v1 even with --literal-pathspecs")
        if any(has_glob_char(token) for token in rest) and any(
                token in {"--pathspec-from-file", "--pathspec-file-nul"} or token.startswith("--pathspec-from-file=") for token in rest):
            raise PolicyFailure("path.dynamic", "Git --pathspec-from-file cannot be checked for glob or magic entries")
        return True
    if any(has_glob_char(token) for token in specs):
        raise PolicyFailure("path.dynamic", "a Git pathspec with glob characters needs --literal-pathspecs on a supported subcommand with no other global option except -C .")
    return False


# Only these reviewed options may suppress path inference for their values.
# Everything else retains conservative path checks, including every possible
# attached short-option suffix for commands whose grammar we do not know.
SHORT_DATA_OPTIONS = {"grep": "emABCDd", "rg": "eEgtdTjmrMABC", "sort": "ktS"}
SHORT_PATH_OPTIONS = {"grep": "f", "rg": "f", "sort": "oT"}
SHORT_FLAGS = {
    "grep": "EFGPHVabchilLnqrsRvwxyzUuI0123456789",
    "rg": "FPUiSsLvuawxoclnNHIpqz0hV",
    "sort": "bcdfghiMmnrRsuVz",
}
LONG_DATA_OPTIONS = {
    "grep": {"--regexp", "--max-count", "--after-context", "--before-context", "--context", "--devices", "--directories"},
    "rg": {"--regexp", "--encoding", "--glob", "--iglob", "--type", "--type-not", "--threads", "--max-count", "--replace", "--max-columns", "--after-context", "--before-context", "--context", "--max-depth"},
    "sort": {"--key", "--field-separator", "--buffer-size"},
}
LONG_PATH_OPTIONS = {
    "grep": {"--file"}, "rg": {"--file"},
    "sort": {"--output", "--temporary-directory", "--compress-program", "--random-source", "--files0-from"},
}


def argv_fields(argv: List[str], positional_only: bool = False, *, peer_paths: bool = False) -> Iterable[Tuple[str, str]]:
    """Yield (kind, value): option names, literal paths, or conservative
    candidates. Peer checks also receive consumed data values so they can
    account for unquoted expansion before the command processes its options.
    This is shared by read checks, executor fallback and child detection.
    It is deliberately not a complete grammar for arbitrary executables."""
    if not argv:
        return
    command = Path(argv[0]).name
    # Recursive traversal inference must not mistake an option's numeric/data
    # value for a starting path. These exemptions affect positional inference
    # only; the ordinary containment parser still checks all its old operands.
    positional_short_data = {"du": "dBtX", "ls": "DITw"}.get(command, "") if positional_only else ""
    positional_long_data = ({"du": {"--max-depth", "--block-size", "--threshold", "--exclude", "--exclude-from"},
                             "ls": {"--ignore", "--tabsize", "--width", "--block-size", "--format", "--sort", "--time", "--time-style", "--quoting-style"}}
                            .get(command, set())) if positional_only else set()
    if peer_paths and command in {"head", "tail"}:
        positional_short_data += "nc"
        positional_long_data = positional_long_data | {"--lines", "--bytes"}
    index = 1
    positional = False
    while index < len(argv):
        token = argv[index]
        index += 1
        if positional:
            yield "literal", token
            continue
        if token == "--":
            positional = True
            continue
        if token.startswith("--"):
            option, equals, value = token.partition("=")
            yield "option", option
            data = option in LONG_DATA_OPTIONS.get(command, set()) or option in positional_long_data
            path = option in LONG_PATH_OPTIONS.get(command, set())
            if data or path:
                if not equals:
                    if index >= len(argv):
                        raise PolicyFailure("path.option", "%s requires a literal value" % option)
                    value = argv[index]
                    index += 1
                if path and not positional_only:
                    yield "literal", value
                elif data and peer_paths:
                    yield "data", value
            elif equals and not positional_only:
                yield "literal", value
            continue
        if token.startswith("-") and token != "-":
            offset = 1
            while offset < len(token):
                char = token[offset]
                data = char in SHORT_DATA_OPTIONS.get(command, "") or char in positional_short_data
                path = char in SHORT_PATH_OPTIONS.get(command, "")
                if data or path:
                    yield "option", "-" + char
                    value = token[offset + 1:]
                    if not value:
                        if index >= len(argv):
                            raise PolicyFailure("path.option", "-%s requires a literal value" % char)
                        value = argv[index]
                        index += 1
                    if path and not positional_only:
                        yield "literal", value
                    elif data and peer_paths:
                        yield "data", value
                    break
                if char not in SHORT_FLAGS.get(command, "") and not (positional_only and command in {"du", "ls"} and char.isascii() and char.isalpha()):
                    # Unknown option/command: any cluster boundary may start
                    # a path value (cp -tDIR, tar -cfFILE, etc.). Do not grant
                    # data exemptions after an unrecognized prefix.
                    yield "option" if positional_only else "candidate", token
                    for start in range(2, len(token)) if not positional_only else ():
                        if not token[start - 1].isascii() or not token[start - 1].isalnum():
                            break
                        yield "literal", token[start:]
                    break
                yield "option", "-" + char
                offset += 1
            continue
        yield "candidate", token


def argv_paths(argv: List[str], base: Path, child_rel: Tuple[str, ...] = (),
               globs_quoted: bool = False) -> Iterable[Tuple[str, Path, Path]]:
    for kind, value in argv_fields(argv):
        if kind == "option":
            continue
        raw = candidate_path(value, base, child_rel, resolve=False, literal=kind == "literal", globs_quoted=globs_quoted)
        if raw is not None:
            yield value, canonical(raw), raw


def sort_writes(argv: List[str]) -> bool:
    # GNU-style long option abbreviations can also write. Conservatively
    # classify even ambiguous prefixes as writes; data values are not options.
    long_options = {"--output", "--temporary-directory", "--compress-program"}
    return any(kind == "option" and (value in {"-o", "-T"} or
               (len(value) > 2 and any(option.startswith(value) for option in long_options)))
               for kind, value in argv_fields(argv))


def getopt_fields(argv: List[str], short_values: str = "", long_values: Tuple[str, ...] = (),
                  permute: bool = True) -> Iterable[Tuple[str, str]]:
    """Yield ("short", char), ("long", name) or ("operand", token) for a
    getopt-style argv. A short option in SHORT_VALUES takes the rest of its
    cluster or the next token; a long option that is a prefix of one in
    LONG_VALUES takes the next token unless written with `=` (ambiguous
    prefixes included: the real tool rejects those). `--` ends options.
    PERMUTE False is BSD getopt: the first operand ends option parsing."""
    index = 1
    positional = False
    while index < len(argv):
        token = argv[index]
        index += 1
        if positional or token == "-" or not token.startswith("-"):
            yield "operand", token
            positional = positional or not permute
            continue
        if token == "--":
            positional = True
            continue
        if token.startswith("--"):
            name, equals, _ = token.partition("=")
            yield "long", name
            if not equals and any(option.startswith(name) for option in long_values):
                index += 1
            continue
        for offset in range(1, len(token)):
            yield "short", token[offset]
            if token[offset] in short_values:
                if offset + 1 == len(token):
                    index += 1
                break


def long_prefix(name: str, option: str) -> bool:
    """NAME is a GNU-style abbreviation (or the full spelling) of OPTION."""
    return len(name) > 2 and option.startswith(name)


def uniq_writes(argv: List[str]) -> bool:
    """`uniq [input [output]]` opens and truncates its second operand. Counted
    as BSD getopt does (options end at the first operand), which also covers
    GNU's permuted forms: any second non-option operand is a write."""
    fields = getopt_fields(argv, "fsw", ("--skip-fields", "--skip-chars", "--check-chars"), permute=False)
    return sum(1 for kind, _ in fields if kind == "operand") >= 2


def file_compiles(argv: List[str]) -> bool:
    """`file -C [-m magic]` writes a compiled NAME.mgc into the cwd."""
    return any((kind == "short" and value == "C") or (kind == "long" and long_prefix(value, "--compile"))
               for kind, value in getopt_fields(argv, "efFmP", ("--exclude", "--exclude-quiet", "--files-from",
                                                                "--separator", "--magic-file", "--parameter")))


def date_sets(argv: List[str]) -> bool:
    """`date -s STRING`, `--set` and any operand that is not a +FORMAT set the
    system clock (GNU MMDDhhmm[[CC]YY][.ss]; BSD [[[mm]dd]HH]MM[[cc]yy][.ss],
    set before BSD date validates the rest of its argv). `-I` takes only an
    attached value, so `-Iseconds` is not `-s`."""
    for kind, value in getopt_fields(argv, "dfrtvzI", ("--date", "--file", "--reference")):
        if (kind == "short" and value == "s") or (kind == "long" and long_prefix(value, "--set")):
            return True
        if kind == "operand" and not value.startswith("+"):
            return True
    return False


FIND_ACTIONS = {"-delete", "-exec", "-execdir", "-fls", "-fprint", "-fprint0", "-fprintf", "-ok", "-okdir"}


def check_read_command(argv: List[str]) -> None:
    """Raise when an allowlisted read command would write, set state or run
    another program through an operand or option (see the READ_COMMANDS
    audit). validate_reviewer_read refuses these for reviewers and
    segment_mutates counts them as mutations, so the orchestrator's
    child-write floor sees `uniq a child/b` and `find child -delete` too."""
    executable = Path(argv[0]).name if argv else ""
    if executable == "find" and any(token in FIND_ACTIONS for token in argv[1:]):
        raise PolicyFailure("reviewer.find", "reviewer find mutation/execution actions are forbidden")
    if executable in {"rg", "grep"} and any(token.split("=", 1)[0] in {"--pre", "--hostname-bin"} for token in argv[1:]):
        raise PolicyFailure("reviewer.search", "reviewer search preprocessors and hostname programs are forbidden")
    if executable == "sort" and sort_writes(argv):
        raise PolicyFailure("reviewer.sort", "reviewer sort output/program options are forbidden")
    if executable == "uniq" and uniq_writes(argv):
        raise PolicyFailure("reviewer.uniq", "reviewer uniq takes at most one input operand: a second operand is an output file it overwrites")
    if executable == "file" and file_compiles(argv):
        raise PolicyFailure("reviewer.file", "reviewer file -C/--compile writes a compiled magic file")
    if executable == "date" and date_sets(argv):
        raise PolicyFailure("reviewer.date", "reviewer date may only print: -s/--set and a non-+FORMAT operand set the clock")


def executable_path(token: str, base: Path) -> Optional[Path]:
    """The executable of a segment is a PATH operand only when written as one
    (contains a slash or a ./ ../ ~/ prefix); a bare name is a PATH lookup,
    never resolved against the cwd."""
    if not token or token.startswith("-"):
        return None
    if "/" not in token and not token.startswith("~"):
        return None
    return candidate_path(token, base)


def coordination_roots() -> List[Path]:
    roots = []
    for name in ("SESSION_CHAT_TARGET_MESSAGES_DIR", "SESSION_SCHEDULER_HOME", "SESSION_CONTEXT_HOME"):
        value = os.environ.get(name, "").strip()
        if value and Path(value).expanduser().is_absolute():
            roots.append(canonical(Path(value)))
    return roots


def cache_roots(ctx: Context) -> Tuple[Path, Path]:
    return (
        ctx.claude_home / "plugins" / "cache" / MARKETPLACE,
        ctx.codex_home / "plugins" / "cache" / MARKETPLACE,
    )


def allowed_read_roots(ctx: Context) -> Tuple[Path, ...]:
    """Fixed roots a pane may READ through shell/helper operands: its own cwd
    (the orchestrator's is the workspace root; a child's is exactly its
    checkout, never a sibling reached via ../), the coordination stores the
    plan actually GRANTS this pane, and both providers' message inboxes.
    Selected plugin caches are handled by readable() below, per version.
    Inherited SESSION_* environment roots are deliberately NOT trusted."""
    roots = [ctx.pane_cwd]
    roots.extend(ctx.grant_roots)
    roots.append(ctx.claude_home / "messages")
    roots.append(ctx.codex_home / "messages")
    return tuple(roots)


def selected_plugin_readable(ctx: Context, path: Path) -> bool:
    """Read selected installed content without granting stores or execution.
    PATH is canonicalized by the operand parser before reaching this check."""
    for provider, root in (("claude", cache_roots(ctx)[0]), ("codex", cache_roots(ctx)[1])):
        try:
            parts = path.relative_to(root).parts
        except ValueError:
            continue
        if len(parts) < 2:
            return False
        plugin, version = parts[0], parts[1]
        selected = selected_claude_version(ctx, plugin) if provider == "claude" else selected_codex_version(ctx, plugin)
        return bool(selected) and selected == version
    return False


def readable(ctx: Context, path: Path) -> bool:
    """True for allowed read roots or the selected installed plugin version."""
    return any(within(path, root) for root in allowed_read_roots(ctx)) or selected_plugin_readable(ctx, path)


def tmp_readable(ctx: Context, path: Path) -> bool:
    return readable(ctx, path) or any(within(path, root) for root in tmp_roots())


def reviewer_readable(ctx: Context, path: Path) -> bool:
    """Extra grants apply to scoped shell reads, never helper stores."""
    if any(within(path, root) for root in guarded_message_roots(ctx)):
        return own_message_readable(ctx, path, path)
    base_readable = (within(path, ctx.pane_cwd) or selected_plugin_readable(ctx, path)) if ctx.semantic_role == "executor" else readable(ctx, path)
    return base_readable or (ctx.semantic_role in {"reviewer", "executor"} and any(
        (kind == "file" and path == root) or (kind == "directory" and within(path, root))
        for root, kind in ctx.read_paths))


def guarded_message_roots(ctx: Context) -> tuple:
    # Legacy provider inboxes do not grant access without a plan messages grant.
    return ctx.message_roots + ctx.plan_message_roots + (ctx.claude_home / "messages", ctx.codex_home / "messages")


def own_message_readable(ctx: Context, raw: Path, path: Path) -> bool:
    """Read only private, unaliased payloads tied to validated plan identity.

    Like the existing edit guard, this is not atomic against same-uid swaps.
    Check lexical components before canonical containment loses that evidence.
    """
    if ".." in raw.parts:
        return False
    try:
        if any(part.is_symlink() for part in (raw,) + tuple(raw.parents)):
            return False
        info = raw.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            return False
        if any(raw.parent == root / "drafts" / ctx.pane_name for root in ctx.message_roots):
            return own_message_draft(ctx, raw, path)
        if info.st_mode & 0o077 or not any(raw.parent == root == path.parent for root in ctx.message_roots):
            return False
    except OSError:
        return False
    match = MESSAGE_NAME_RE.fullmatch(path.name)
    if match is None:
        return False
    tail = match.group(1)
    # A contact need not be part of this workspace. For ambiguous legacy
    # labels, retain the unique plan-pair check. Never match a mere suffix.
    if tail.find("-to-") == tail.rfind("-to-"):
        sender, _, recipient = tail.partition("-to-")
        return (ctx.pane_name in (sender, recipient) and
                all(CHAT_PANE_RE.fullmatch(name) for name in (sender, recipient)))
    pairs = [(tail[:m.start()], tail[m.start() + 4:]) for m in re.finditer(r"(?=-to-)", tail)]
    pairs = [(sender, recipient) for sender, recipient in pairs
             if sender in ctx.plan_panes and recipient in ctx.plan_panes]
    return len(pairs) == 1 and ctx.pane_name in pairs[0]


def file_list_read(tokens: List[str]) -> bool:
    """NUL-delimited operand lists hide paths from the literal read grammar.

    GNU tools accept unambiguous long-option prefixes (wc can accept --f),
    so reject every nonempty prefix, not just the full option spelling.
    """
    executable = Path(tokens[0]).name if tokens else ""
    if executable == "find":
        return any(token == "-files0-from" for token in tokens[1:])
    if executable == "file":
        # `file -f NAMEFILE` / `--files-from` reads its operands from a file.
        return any((kind == "short" and value == "f") or (kind == "long" and long_prefix(value, "--files-from"))
                   for kind, value in getopt_fields(tokens, "efFmP", ("--exclude", "--exclude-quiet", "--files-from",
                                                                      "--separator", "--magic-file", "--parameter")))
    if executable in {"shasum", "cksum"}:
        # `-c`/`--check` hashes every file the checksum list names.
        return any((kind == "short" and value == "c") or (kind == "long" and long_prefix(value, "--check"))
                   for kind, value in getopt_fields(tokens, "alo", ("--algorithm", "--length")))
    if executable not in {"sort", "du", "wc"}:
        return False
    return any(kind == "option" and value.startswith("--") and len(value) > 2
               and "--files0-from".startswith(value) for kind, value in argv_fields(tokens))


def message_read_guard(ctx: Context, tokens: List[str], base: Path, globs_quoted: bool = False) -> bool:
    """Deny message aliases and recursive store traversal before broad grants.

    Returns whether an explicit payload operand uses the scoped exception;
    command grammar still has to pass separately before that can allow a read.
    """
    argv = unwrap_prefixes(tokens)
    if not argv:
        return False
    roots = guarded_message_roots(ctx)
    literal_globs = quoted_globs_literal(argv, globs_quoted)
    operands = list(argv_paths(argv, base, globs_quoted=literal_globs))
    touched = False
    for _, path, raw in operands:
        lexical = Path(os.path.abspath(raw))
        if any(within(path, root) or within(lexical, root) for root in roots):
            if argv[0] == "git" or not own_message_readable(ctx, raw, path):
                raise PolicyFailure("coordination.message_read", "message reads require a private delivered file addressed to or sent by this validated pane, or its own draft; transport state, aliases, and peer files are forbidden")
            touched = True
    executable = Path(argv[0]).name
    fields = list(argv_fields(argv, positional_only=True))
    options = [value for kind, value in fields if kind == "option"]
    if touched and file_list_read(argv):
        raise PolicyFailure("coordination.message_read", "message files may be read as content, not as lists of additional file operands")
    recursive = executable in {"rg", "find", "du"} or (
        executable in {"grep", "ls"} and any(
            value in {"--recursive", "--dereference-recursive", "--directories", "-d"} or
            (value.startswith("-") and not value.startswith("--") and
             any(flag in value[1:] for flag in ("rR" if executable == "grep" else "R")))
            for value in options))
    if recursive:
        positional = [value for kind, value in fields if kind != "option"]
        if executable in {"rg", "grep"} and not any(
                option in {"-e", "-f", "--regexp", "--file", "--files"} for option in options):
            positional = positional[1:]  # First positional is the search pattern.
        scan_paths = [candidate_path(value, base, literal=True, globs_quoted=literal_globs) for value in positional] or [base]
        if executable == "find" and (len(argv) == 1 or argv[1].startswith("-")):
            scan_paths.append(base)  # find expressions may omit the starting path.
        if any(path is not None and path.is_dir() and any(within(root, path) for root in roots) for path in scan_paths):
            raise PolicyFailure("coordination.message_traversal", "recursive reads may enter a message store; name explicit subdirectories outside the store (glob exclusions do not grant access)")
    return touched


def skill_content_readable(ctx: Context, raw: Path) -> bool:
    """Read installed system/user skill content, never provider state or code.

    This is only an extra operand grant in the literal non-Git read grammar.
    It is deliberately absent from helper, workdir, and edit authorization.
    Validate lexical components before resolution so cross-skill symlinks cannot
    borrow the destination skill's authority. No same-uid race guarantee.
    """
    if ctx.semantic_role not in {"reviewer", "executor"} or ".." in raw.parts:
        return False
    for home, system in ((ctx.codex_home, True), (ctx.claude_home, False)):
        skills = home / "skills"
        try:
            parts = raw.relative_to(skills).parts
        except ValueError:
            continue
        base = skills
        if system and parts and parts[0] == ".system":
            base = skills / ".system"
            marker = base / ".codex-system-skills.marker"
            try:
                if marker.is_symlink() or not marker.is_file() or marker.stat().st_nlink != 1:
                    return False
            except OSError:
                return False
            parts = parts[1:]
        if not parts or any(p.startswith(".") for p in parts):
            return False
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", parts[0]):
            return False
        skill = base / parts[0]
        entry = skill / "SKILL.md"
        try:
            # Reject links in all components below the already-resolved home.
            for target in (raw, entry):
                cursor = target
                while cursor != home:
                    if cursor.is_symlink():
                        return False
                    cursor = cursor.parent
            if not skill.is_dir() or not entry.is_file() or entry.stat().st_nlink != 1:
                return False
            if not within(canonical(raw), skill):
                return False
            if raw.is_file():
                return raw.stat().st_nlink == 1
            if raw.is_dir():
                # Recursive tools must not expose linked leaves. Their follow,
                # preprocessor, mutation and execution options are gated above.
                def walk_error(error: OSError) -> None:
                    raise error

                for parent, dirs, files in os.walk(raw, followlinks=False, onerror=walk_error):
                    for name in dirs + files:
                        child = Path(parent) / name
                        if name.startswith(".") or child.is_symlink() or not (child.is_dir() or child.is_file()):
                            return False
                        if child.is_file() and child.stat().st_nlink != 1:
                            return False
                return True
        except (OSError, ValueError):
            return False
        return False
    return False


def resolve_chdir_hops(chdirs: List[List[str]], cwd: Path, allowed: Optional[Callable[[Path], bool]] = None,
                       rule: str = "", *, peer_paths: bool = False) -> Path:
    """Apply env --chdir hops IN ORDER. Each env hop starts from the cwd the
    previous hop produced; within a hop every given value is resolved
    (through symlinks) against that starting cwd and validated against
    ALLOWED when given, and -- exactly like env -- the LAST value is the one
    the command runs in. A dynamic or empty value fails closed."""
    for hop in chdirs:
        start = cwd
        effective = start
        for value in hop:
            if not value or "$" in value or "`" in value or any(char in value for char in "*?{}["):
                raise PolicyFailure("path.dynamic", "dynamic or empty env --chdir target is outside strict-v1")
            raw = peer_filename(value) if peer_paths else Path(value).expanduser()
            resolved = canonical(raw if raw.is_absolute() else start / raw)
            if allowed is not None and not allowed(resolved):
                raise PolicyFailure(rule, "env --chdir target escapes the allowed scope: %s" % value)
            effective = resolved
        cwd = effective
    return cwd


def segment_exec_cwd(segment: List[str], cwd: Path) -> Path:
    """The directory the segment's REAL command runs in: CWD composed with
    every reviewed env -C/--chdir hop in order."""
    return resolve_chdir_hops(parse_wrappers(segment).chdirs, cwd)


def ensure_paths_within(tokens: List[str], base: Path, allowed: Callable[[Path], bool], rule: str,
                        extra_read: Optional[Callable[[Path], bool]] = None, globs_quoted: bool = False) -> None:
    """Every path-like operand of ONE segment must satisfy ALLOWED. The
    wrapper prefix (assignments, env and its option VALUES such as
    `-C ..`) resolves against BASE; the real command's execution cwd (BASE,
    or an env --chdir target, itself checked) is where its executable --
    when written as a path -- and its operands resolve, including
    redirection targets segments() folded in as explicit ./ paths. A bare
    command name is a PATH lookup and is not an operand.

    GLOBS_QUOTED applies to the real command's operands only (never to the
    wrapper values, the executable, or env --chdir targets) and is honored
    only as quoted_globs_literal allows (git needs --literal-pathspecs)."""
    wrapped = parse_wrappers(tokens)
    argv = wrapped.argv
    for value in wrapped.values:
        path = candidate_path(value, base)
        if path is None or path == Path("/dev/null"):
            continue
        if not allowed(path):
            raise PolicyFailure(rule, "wrapper option escapes the allowed scope: %s" % value)
    exec_cwd = resolve_chdir_hops(wrapped.chdirs, base, allowed, rule)
    path = executable_path(argv[0], exec_cwd) if argv else None
    if path is not None and not allowed(path):
        raise PolicyFailure(rule, "executable path escapes the allowed scope: %s" % argv[0])
    for token, path, raw in argv_paths(argv, exec_cwd, globs_quoted=quoted_globs_literal(argv, globs_quoted)):
        if path == Path("/dev/null"):
            continue
        if not allowed(path):
            if extra_read is not None and raw is not None and extra_read(raw):
                continue
            raise PolicyFailure(rule, "path operand escapes the allowed scope: %s" % token)


# First words of a simple command after which a bare `{}` is not an argument.
# zsh reads a `{}` that can start a command as an empty `{ }` group: after one
# of these words (`then {} else python3 -c ...`, `if true {}`, `while x {}`,
# `repeat 3 {}`, `function f {}`, `nocorrect {}`) the words after the group
# run as a command the policy would read as operands of `{}`.
BARE_PAIR_BLOCKERS = frozenset({
    "!", "-", "[[", "{", "}", "always", "case", "coproc", "do", "done", "elif", "else", "end", "esac",
    "fi", "for", "foreach", "function", "if", "in", "nocorrect", "repeat", "select", "then", "time",
    "until", "while",
})
BARE_PAIR_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")


def has_unquoted_glob(command: str, bare_pair: bool = False) -> bool:
    """True when a glob/brace character sits outside quotes: the shell would
    expand it into operands the policy cannot see (`cat escape-*`).

    BARE_PAIR (the executor floor) exempts one word that no shell expands: an
    unquoted `{}`, find's -exec placeholder, as an argument of an ordinary
    command. bash, dash and zsh (also with braceccl or ignorebraces) pass it
    through unchanged, so the program gets the argv that '{}' gives it. The
    exemption needs all three:
      - the whole word is `{}`: unquoted whitespace before it and unquoted
        whitespace, `;`, `&`, `|` or the end after it (`x{}`, `{}.bak`,
        `{}{}`, `src/{}`, `>{}`, `{}>f` and `{}(` stay refused);
      - an earlier word of the same simple command is its command word: the
        first word that is not an assignment, with no redirection before
        it. A `{}` in command position is an empty group in zsh;
      - that command word, without quotes, backslashes and line
        continuations, is not in BARE_PAIR_BLOCKERS.
    Every other character is decided exactly as without BARE_PAIR."""
    in_single = False
    in_double = False
    word = ""  # raw text of the current word, quotes and escapes included
    after_blank = True  # the previous character was unquoted whitespace, or none
    command_word: Optional[str] = None
    irregular = False  # a redirection or a sole `}` came before the command word

    def close_word() -> None:
        nonlocal word, command_word, irregular
        if word == "}":
            irregular = True  # zsh: a sole } is syntax anywhere on the line
        elif word and command_word is None and not BARE_PAIR_ASSIGNMENT_RE.match(word):
            command_word = re.sub(r"['\"\\]", "", word.replace("\\\n", ""))
        word = ""

    index = 0
    length = len(command)
    while index < length:
        char = command[index]
        if in_single:
            word += char
            if char == "'":
                in_single = False
        elif char == "\\" and index + 1 < length:
            word += command[index:index + 2]
            after_blank = False
            index += 2
            continue
        elif in_double:
            word += char
            if char == '"':
                in_double = False
        else:
            if char == "'":
                in_single = True
            elif char == '"':
                in_double = True
            elif char in "*?[{":
                if not (bare_pair and char == "{" and not word and after_blank
                        and command[index + 1:index + 2] == "}"
                        and (index + 2 == length or command[index + 2] in " \t\n;&|")
                        and command_word is not None and not irregular
                        and command_word not in BARE_PAIR_BLOCKERS):
                    return True
                word = "{}"
                after_blank = False
                index += 2
                continue
            elif char in " \t\n":
                close_word()
                after_blank = True
                if char == "\n":
                    command_word, irregular = None, False
                index += 1
                continue
            elif char in "<>" or (char == "&" and command[index + 1:index + 2] == ">"):
                if word.isdigit():
                    word = ""  # a file descriptor number, not a word
                close_word()
                if command_word is None:
                    irregular = True
                while index + 1 < length and command[index + 1] in "<>&|":
                    index += 1
                after_blank = False
                index += 1
                continue
            elif char in ";&|()":
                close_word()
                command_word, irregular = None, False
                after_blank = False
                index += 1
                continue
            word += char
            after_blank = False
        index += 1
    return False


def has_expansion(command: str) -> bool:
    """True when the raw command carries a shell expansion ($ or backtick)
    anywhere except inside single quotes -- an operand that only exists after
    expansion cannot be resolved, so it fails closed."""
    in_single = False
    in_double = False
    index = 0
    while index < len(command):
        char = command[index]
        if in_single:
            if char == "'":
                in_single = False
        elif char == "\\" and not in_single and index + 1 < len(command):
            index += 2
            continue
        elif in_double:
            if char == '"':
                in_double = False
            elif char in "$`":
                return True
        else:
            if char == "'":
                in_single = True
            elif char == '"':
                in_double = True
            elif char in "$`":
                return True
        index += 1
    return False


CD_COMMANDS = {"cd", "chdir", "pushd"}


def walk_segments(tokens: List[str], base: Path, *, peer_paths: bool = False) -> Iterable[Tuple[List[str], Path, Path]]:
    """Yield (segment, cwd_before, cwd_after) across a composed command,
    tracking cd/chdir/pushd/popd so later operands resolve against the
    directory the shell would actually be in. A dynamic target (`cd -`,
    `pushd` with no operand, expansions) is refused outright."""
    cwd = base
    stack: List[Path] = []
    for segment in segments(tokens, peer_paths=peer_paths):
        argv = unwrap_prefixes(segment)
        executable = Path(argv[0]).name if argv else ""
        after = cwd
        if executable in CD_COMMANDS:
            if any(t == "-" for t in argv[1:]):
                raise PolicyFailure("path.dynamic", "cd - / pushd - is not a literal target")
            operands = []
            positional = False
            for token in argv[1:]:
                if token == "--" and not positional:
                    positional = True
                elif token != REDIR_WRITE_MARK and (positional or not token.startswith("-")):
                    operands.append(token)
            if not operands:
                if executable == "pushd":
                    raise PolicyFailure("path.dynamic", "pushd without a literal directory rotates the stack")
                after = canonical(Path.home())
            else:
                target = operands[0]
                if "$" in target or "`" in target or any(char in target for char in "*?{}"):
                    raise PolicyFailure("path.dynamic", "dynamic or globbed cd target is outside strict-v1")
                raw = peer_filename(target) if peer_paths else Path(target).expanduser()
                after = canonical(raw if raw.is_absolute() else cwd / raw)
            if executable == "pushd":
                stack.append(cwd)
        elif executable == "popd":
            if not stack:
                # The shell's directory stack before this command is unknown
                # to the policy: the resulting cwd cannot be resolved.
                raise PolicyFailure("path.dynamic", "popd without a tracked pushd resolves to an unknown directory")
            after = stack.pop()
        yield segment, cwd, after
        cwd = after


# ---------------------------------------------------------------------------
# Installed-plugin provenance (exact selected version, both providers)
# ---------------------------------------------------------------------------


def selected_claude_version(ctx: Context, plugin: str) -> str:
    """The version Claude Code actually loads for <plugin>@MARKETPLACE, from
    installed_plugins.json: a user-scope entry, or a project-scope entry whose
    projectPath is this workspace. Anything else is unselected."""
    registry = read_raw_config(ctx.claude_home / "plugins" / "installed_plugins.json")
    if not registry:
        return ""
    plugins = registry.get("plugins")
    if not isinstance(plugins, dict):
        return ""
    entries = plugins.get("%s@%s" % (plugin, MARKETPLACE))
    if not isinstance(entries, list):
        return ""
    expected_root = ctx.claude_home / "plugins" / "cache" / MARKETPLACE / plugin
    chosen = ""
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        scope = entry.get("scope")
        project_path = entry.get("projectPath")
        if scope != "user":
            if not isinstance(project_path, str) or canonical(Path(project_path)) != ctx.project_root:
                continue
        version = entry.get("version")
        install_path = entry.get("installPath")
        if not isinstance(version, str) or not SAFE_VERSION_RE.fullmatch(version) or ".." in version:
            continue
        if not isinstance(install_path, str) or canonical(Path(install_path)) != canonical(expected_root / version):
            continue
        if scope != "user":
            return version
        chosen = chosen or version
    return chosen


def _toml_plugin_enabled(text: str, key: str) -> bool:
    """Minimal fallback for python < 3.11 (no tomllib): find the
    [plugins."<key>"] table and read a literal `enabled = true` inside it."""
    header = '[plugins."%s"]' % key
    in_table = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_table = stripped == header
            continue
        if in_table and re.fullmatch(r"enabled\s*=\s*true", stripped):
            return True
    return False


def selected_codex_version(ctx: Context, plugin: str) -> str:
    key = "%s@%s" % (plugin, MARKETPLACE)
    try:
        text = (ctx.codex_home / "config.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    enabled = False
    try:
        import tomllib  # type: ignore

        try:
            config = tomllib.loads(text)
            plugins = config.get("plugins", {})
            entry = plugins.get(key, {}) if isinstance(plugins, dict) else {}
            enabled = isinstance(entry, dict) and entry.get("enabled") is True
        except tomllib.TOMLDecodeError:
            return ""
    except ImportError:
        enabled = _toml_plugin_enabled(text, key)
    if not enabled:
        return ""
    manifest_path = ctx.codex_home / ".tmp" / "marketplaces" / MARKETPLACE / "codex" / "plugins" / plugin / ".codex-plugin" / "plugin.json"
    manifest = read_raw_config(manifest_path)
    version = manifest.get("version") if manifest and manifest.get("name") == plugin else ""
    return version if isinstance(version, str) and SAFE_VERSION_RE.fullmatch(version) and ".." not in version else ""


def trusted_script(ctx: Context, raw_token: str) -> Tuple[str, str, str]:
    """Validate one raw script-path token against exact selected provenance.
    Returns (provider, plugin, script basename) or raises PolicyFailure."""
    if "$" in raw_token or "`" in raw_token or "~" in raw_token:
        raise PolicyFailure("helper.path", "installed helper path must be literal")
    raw = Path(raw_token)
    if not raw.is_absolute() or ".." in raw.parts or "." in raw.parts or "//" in raw_token or os.path.normpath(raw_token) != raw_token:
        raise PolicyFailure("helper.path", "installed helper path must be literal, absolute, normalized, and traversal-free")
    provider = ""
    trusted_root = None
    for name, root in (("claude", cache_roots(ctx)[0]), ("codex", cache_roots(ctx)[1])):
        try:
            canonical(raw).relative_to(root)
        except ValueError:
            continue
        provider = name
        trusted_root = root
        break
    if trusted_root is None:
        raise PolicyFailure("helper.provenance", "helper is outside the trusted selected plugin caches")
    # No symlink may sit anywhere below the trusted cache root: the raw path
    # is compared component by component against the canonical one.
    try:
        rel_parts = canonical(raw).relative_to(trusted_root).parts
    except ValueError as exc:
        raise PolicyFailure("helper.provenance", "helper is outside the trusted selected plugin caches") from exc
    if len(rel_parts) != 4 or rel_parts[2] != "scripts":
        raise PolicyFailure("helper.provenance", "helper must be immediately under <plugin>/<version>/scripts")
    plugin, version, _, script_name = rel_parts
    if not raw_token.endswith("/%s/%s/scripts/%s" % (plugin, version, script_name)):
        raise PolicyFailure("helper.path", "helper path does not name its canonical plugin/version/scripts location")
    probe = trusted_root
    for part in rel_parts:
        probe = probe / part
        if probe.is_symlink():
            raise PolicyFailure("helper.path", "installed helper path contains a symlink: %s" % probe)
    script = probe
    if not script.is_file() or script.suffix != ".sh" or "/" in script_name or script_name.startswith("."):
        raise PolicyFailure("helper.path", "installed helper must be a regular .sh file")
    if not SAFE_VERSION_RE.fullmatch(version):
        raise PolicyFailure("helper.provenance", "installed helper version directory is malformed")
    selected = selected_claude_version(ctx, plugin) if provider == "claude" else selected_codex_version(ctx, plugin)
    if not selected:
        raise PolicyFailure("helper.selection", "plugin %s is not a selected installed plugin for this provider" % plugin)
    if selected != version:
        raise PolicyFailure("helper.selection", "helper version %s is not the selected installed version (%s)" % (version, selected))
    return provider, plugin, script_name


# ---------------------------------------------------------------------------
# Helper grammar table (basename -> allowed child roles + literal argv grammar)
# ---------------------------------------------------------------------------


def no_args(ctx: Context, script: str, args: List[str]) -> None:
    if args:
        raise PolicyFailure("helper.argv", "%s accepts no arguments" % script)


def pr_status(ctx: Context, script: str, args: List[str]) -> None:
    values = {}
    remaining = list(args)
    while remaining:
        flag = remaining.pop(0)
        if flag not in {"--repo", "--pr", "--snapshot", "--expected-head"} or flag in values or not remaining:
            raise PolicyFailure("helper.argv", "pr-status requires unique known value-taking options")
        values[flag] = remaining.pop(0)
    if "--expected-head" in values and not re.fullmatch(r"[a-f0-9]{40}", values["--expected-head"]):
        raise PolicyFailure("helper.argv", "expected-head requires a full SHA")
    if "--snapshot" in values:
        if "--repo" in values or "--pr" in values:
            raise PolicyFailure("helper.argv", "snapshot cannot be combined with repo/pr")
        literal_file(ctx, values["--snapshot"], "PR snapshot")
    elif (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", values.get("--repo", ""))
          or not POSITIVE_RE.fullmatch(values.get("--pr", ""))):
        raise PolicyFailure("helper.argv", "pr-status requires --repo OWNER/NAME --pr NUMBER")


def tmp_roots() -> Tuple[Path, ...]:
    return tuple(canonical(Path(p)) for p in (os.environ.get("TMPDIR", ""), "/tmp") if p)


def literal_file(ctx: Context, value: str, what: str, must_exist: bool = True) -> Path:
    """A literal path operand for a helper: resolves inside an allowed read
    root or the temp dir (staged prompt/snapshot/candidate files live there)."""
    path = candidate_path(value, ctx.pane_cwd)
    if path is None:
        raise PolicyFailure("helper.argv", "%s must be a literal path" % what)
    if must_exist and not path.is_file():
        raise PolicyFailure("helper.argv", "%s must name an existing regular file" % what)
    if not tmp_readable(ctx, path):
        raise PolicyFailure("helper.argv", "%s must live in this pane's cwd, a granted coordination store, or the temp dir" % what)
    return path


def parse_chat_options(args: List[str]) -> List[str]:
    remaining = list(args)
    seen = set()
    while remaining and remaining[0].startswith("--"):
        flag = remaining.pop(0)
        if flag in seen or flag not in {"--priority", "--ttl", "--reply-to", "--task"} or not remaining:
            raise PolicyFailure("helper.argv", "session-chat options are duplicated, unknown, or missing a value")
        seen.add(flag)
        value = remaining.pop(0)
        if flag == "--priority" and value not in {"high", "normal"}:
            raise PolicyFailure("helper.argv", "--priority must be high or normal")
        if flag == "--ttl" and (not POSITIVE_RE.fullmatch(value) or int(value) > 1440):
            raise PolicyFailure("helper.argv", "--ttl must be an integer in 1..1440")
        if flag == "--reply-to" and not REPLY_RE.fullmatch(value):
            raise PolicyFailure("helper.argv", "--reply-to must be a literal correlation id")
        if flag == "--task" and not TASK_ID_RE.fullmatch(value):
            raise PolicyFailure("helper.argv", "--task must be a literal task id")
    return remaining


def require_route_target(ctx: Context, target: str) -> None:
    """Saved context sharing follows workspace ownership."""
    if not LABEL_RE.fullmatch(target):
        raise PolicyFailure("helper.argv", "recipient must be a literal pane name")
    if ctx.peers:
        # A saved context can go to owned workers or peer orchestrators.
        # Workers share saved contexts only with their owner.
        if ctx.semantic_role == "orchestrator":
            if target in ctx.executor_panes | ctx.reviewer_panes | ctx.route_peers:
                return
            if target in dict(ctx.worker_owners):
                raise PolicyFailure("routing.owner", "%s belongs to another orchestrator; address that orchestrator instead" % target)
            raise PolicyFailure("routing.master", "orchestrator may route only to its own workers and the other orchestrators")
        if target != ctx.orchestrator_pane:
            raise PolicyFailure("routing.owner", "a worker may share a saved context only with its owner %s" % ctx.orchestrator_pane)
        return
    if ctx.semantic_role == "orchestrator":
        if target not in ctx.executor_panes | ctx.reviewer_panes | ctx.route_peers:
            raise PolicyFailure("routing.master", "orchestrator may route only to configured executor/reviewer panes")
    elif target != ctx.orchestrator_pane:
        raise PolicyFailure("routing.master", "workers may share saved contexts only with the orchestrator pane")


def require_chat_target(target: str) -> None:
    # The transport resolves an exact, unique name to a live agent pane.
    if not CHAT_PANE_RE.fullmatch(target):
        raise PolicyFailure("helper.argv", "recipient must be a literal pane name")


def chat_send(ctx: Context, script: str, args: List[str]) -> Optional[frozenset]:
    """Returns the argv indices of the message body words: everything after
    the target. parse_chat_options consumed the recognized options, so
    `positional` is the tail of ARGS and positional[0] is the target."""
    positional = parse_chat_options(args)
    if len(positional) < 2:
        raise PolicyFailure("helper.argv", "%s requires a literal target and a message" % script)
    require_chat_target(positional[0])
    target_index = len(args) - len(positional)
    return frozenset(range(target_index + 1, len(args)))


def chat_dispatch(ctx: Context, script: str, args: List[str]) -> None:
    positional = parse_chat_options(args)
    if len(positional) != 2:
        raise PolicyFailure("helper.argv", "%s requires a literal target and one prompt-file operand" % script)
    require_chat_target(positional[0])
    literal_file(ctx, positional[1], "dispatch prompt file")


def list_panes(ctx: Context, script: str, args: List[str]) -> None:
    if args not in ([], ["all"], ["--all"]):
        raise PolicyFailure("helper.argv", "list-panes.sh accepts only all or --all")


def pane_health(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) > 2 or any(arg != "--all" and not LABEL_RE.fullmatch(arg) for arg in args):
        raise PolicyFailure("helper.argv", "pane-health.sh accepts one literal pane and optional --all")


def check_replies(ctx: Context, script: str, args: List[str]) -> None:
    remaining = list(args)
    seen = set()
    while remaining:
        flag = remaining.pop(0)
        if flag in seen or flag not in {"--pending", "--since", "--task"}:
            raise PolicyFailure("helper.argv", "check-replies.sh accepts [--pending] [--since MINUTES] [--task ID]")
        seen.add(flag)
        if flag == "--pending":
            continue
        if not remaining:
            raise PolicyFailure("helper.argv", "check-replies.sh accepts [--pending] [--since MINUTES] [--task ID]")
        value = remaining.pop(0)
        if flag == "--since" and not POSITIVE_RE.fullmatch(value):
            raise PolicyFailure("helper.argv", "--since must be a positive integer")
        if flag == "--task" and not TASK_ID_RE.fullmatch(value):
            raise PolicyFailure("helper.argv", "--task must be a literal task id")


def inherited_store(variable: str, granted: Optional[Path]) -> Path:
    """A launch environment may select an already granted store, never grant one."""
    raw = os.environ.get(variable, "")
    path = Path(raw)
    try:
        if (granted and path.is_absolute() and path != Path("/") and ".." not in path.parts
                and not path.is_symlink() and canonical(path) == granted):
            return granted
    except (OSError, RuntimeError, ValueError):
        pass
    raise PolicyFailure("task.scope", variable + " must match the configured grant. Relaunch the pane.")


def mailbox(ctx: Context) -> Path:
    grant = ctx.message_roots[0] if len(ctx.message_roots) == 1 else None
    if not ctx.message_roots and ctx.semantic_role == "orchestrator":
        grant = ctx.cleanup_mail_root
    return inherited_store("SESSION_CHAT_TARGET_MESSAGES_DIR", grant)


def selection_args(script: str, args: List[str], labels: tuple, cleanup: bool) -> None:
    """Validate the documented filters. Strict deletes bind the exact preview."""
    # The other installable basename accepts days only on cleanup and
    # cannot enforce a fingerprint. Keep that route preview-only.
    if script == "messages-clean.sh" and any(flag in args for flag in ("--apply", "--preview-sha256")):
        raise PolicyFailure("helper.argv", "messages-clean.sh is preview-only here. Use the Codex cleanup skill for a new preview.")
    filters = {}
    remaining = list(args)
    while remaining:
        flag = remaining.pop(0)
        if script == "list-messages.sh":
            flag = {"--from": "--sender", "--to": "--recipient"}.get(flag, flag)
        if flag in filters:
            raise PolicyFailure("helper.argv", "duplicate filter: " + flag)
        if cleanup and flag == "--apply":
            filters[flag] = True
            continue
        value = remaining.pop(0) if remaining else ""
        if flag in labels and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", value):
            pass
        elif flag == "--older-than" and script == "messages-list.sh":
            raise PolicyFailure("helper.argv", "messages-list.sh accepts only --from and --to")
        elif flag == "--older-than" and script == "messages-clean.sh":
            if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
                raise PolicyFailure("helper.argv", "messages-clean.sh previews whole days only. Keep units on the Codex cleanup helper.")
        elif flag == "--older-than" and re.fullmatch(r"[1-9][0-9]{0,8}[smhd]?", value):
            pass
        elif cleanup and flag == "--preview-sha256" and re.fullmatch(r"[a-f0-9]{64}", value):
            pass
        else:
            age = {"messages-list.sh": "", "messages-clean.sh": "--older-than DAYS and "}.get(script, "--older-than 7d and ")
            raise PolicyFailure("helper.argv", "%s accepts %s%s filters" % (script, age, ", ".join(labels)))
        filters[flag] = value
    if ("--apply" in filters) != ("--preview-sha256" in filters):
        raise PolicyFailure("helper.argv", "preview first, then confirm and supply --apply --preview-sha256 HASH")
    if "--apply" in filters and filters.get("--older-than", "7d")[-1] not in "smhd":
        raise PolicyFailure("helper.argv", "cleanup needs explicit units (s, m, h or d). Preview again.")


def messages_list(ctx: Context, script: str, args: List[str]) -> None:
    labels = ("--sender", "--recipient") if script == "list-messages.sh" else ("--from", "--to")
    selection_args(script, args, labels, False)


def messages_clean(ctx: Context, script: str, args: List[str]) -> None:
    if script == "clean-messages.sh":
        mailbox(ctx)
    labels = ("--sender", "--recipient") if script == "clean-messages.sh" else ("--from", "--to")
    selection_args(script, args, labels, True)


def message_search(ctx: Context, script: str, args: List[str]) -> None:
    if not args or args[0].startswith("-"):
        raise PolicyFailure("helper.argv", "message-search.sh requires a literal pattern first")
    remaining = list(args[1:])
    while remaining:
        flag = remaining.pop(0)
        if flag == "--days" and remaining and POSITIVE_RE.fullmatch(remaining[0]):
            remaining.pop(0)
        elif flag == "--peer" and remaining and LABEL_RE.fullmatch(remaining[0]):
            remaining.pop(0)
        else:
            raise PolicyFailure("helper.argv", "message-search.sh accepts <pattern> [--days N] [--peer NAME]")


def review_delivery(ctx: Context, data: dict, name: str, request: str) -> None:
    delivery = re.fullmatch(r"[0-9]+-[0-9]+-([a-f0-9]{8,16})-([a-zA-Z0-9_-]+)\.md", name)
    if delivery:
        uid, pair = delivery.groups()
        # Overlapping delimiters (a-to-to-b) are ambiguous too.
        if pair.find("-to-") == pair.rfind("-to-"):
            if pair == f"{data['assignee']}-to-{ctx.pane_name}" and uid == request:
                return  # The scheduler verifies its copy. No peer mailbox access.
            if pair == f"{data['assigner']}-to-{ctx.pane_name}":
                path = mailbox(ctx) / name
                if own_message_readable(ctx, path, path):
                    return
    raise PolicyFailure("task.scope", "expected the current dispatch or a private copy from the assigned owner")


def task_status(ctx: Context, script: str, args: List[str]) -> None:
    if not args:
        return
    if len(args) == 1 and (args[0] in {"--all", "--active", "--pending", "--mine", "--by-stage", "--by-workflow", "--board", "--doctor", "--help", "-h"} or LABEL_RE.fullmatch(args[0])):
        return
    if len(args) == 2 and args[0] == "--workflow" and LABEL_RE.fullmatch(args[1]):
        return
    if len(args) in {4, 5} and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args[0]):
        delivery = args[1] == "--review-delivery"
        packet = ((delivery or args[1] == "--review-packet") and len(args) == 4 and
                  re.fullmatch(r"[a-f0-9]{64}", args[3]))
        approval = (args[1] == "--approval" and len(args) == 5 and
                    re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", args[3]) and
                    re.fullmatch(r"[1-9][0-9]{0,3}", args[4]) and int(args[4]) <= 1440)
        if ((packet and ctx.semantic_role == "reviewer") or
                (approval and ctx.semantic_role == "orchestrator")):
            inherited_store("SESSION_SCHEDULER_HOME", ctx.scheduler_root)
            data = contract_actor(ctx, "inspect", args[0])
            current = data.get("meta", {}).get("review_request_msg_id")
            if (data.get("id") != args[0] or data.get("status") != ("review" if packet else "done") or
                    not isinstance(current, str) or not re.fullmatch(r"[a-f0-9]{8,16}", current) or
                    (not delivery and current != args[2]) or
                    (packet and data.get("reviewer") != ctx.pane_name) or
                    (approval and data.get("assigner") != ctx.pane_name) or
                    not data.get("assignee") or data.get("assignee") == data.get("reviewer")):
                raise PolicyFailure("task.scope", "review evidence requires the current task, request, owner and reviewer")
            if delivery:
                review_delivery(ctx, data, args[2], current)
            if approval and (type(ctx.audit_ttl_minutes) is not int or not 1 <= int(args[4]) <= ctx.audit_ttl_minutes):
                raise PolicyFailure("task.scope", "requested approval lifetime exceeds the configured audit bound")
            return
    raise PolicyFailure("helper.argv", "task-status.sh arguments are outside its reviewed grammar")


def own_draft_note_file(ctx: Context, script: str, value: str, option: str = "--note-file") -> None:
    """--note-file must name this pane's own existing private draft inside the
    validated messages grant (same draft rules as native draft edits and
    dispatch). Delivered messages, peer drafts, symlinks, hardlinks and anything
    outside the drafts namespace are refused. Not an atomic sandbox."""
    refusal = PolicyFailure("helper.argv", "%s %s must be this pane's own existing draft inside the messages grant" % (script, option))
    if not value or any(char in value for char in "\n\r\x00") or value.startswith("-"):
        raise refusal
    raw = Path(value).expanduser()
    raw = raw if raw.is_absolute() else ctx.pane_cwd / raw
    if ".." in raw.parts:
        raise refusal
    if not any(raw.parent == root / "drafts" / ctx.pane_name for root in ctx.message_roots):
        raise refusal
    if not own_message_readable(ctx, raw, canonical(raw)):
        raise refusal


def task_transition(note_required: bool, note_file: bool = False) -> Callable[[Context, str, List[str]], Optional[frozenset]]:
    def check(ctx: Context, script: str, args: List[str]) -> Optional[frozenset]:
        """Returns the argv index of the inline note/reason operand (inert
        free text) for the two inline forms; the --note-file forms and the
        bare id form have none."""
        if "--force" in args:
            raise PolicyFailure("helper.argv", "%s: forced transitions are not routine strict-v1 operations" % script)
        if "--note-file" in args:
            # Closed forms only: <id> --note-file <draft> and, for a contracted
            # task, <id> --generation <N> --note-file <draft>. No inline note.
            if note_file and len(args) == 3 and LABEL_RE.fullmatch(args[0]) and args[1] == "--note-file":
                own_draft_note_file(ctx, script, args[2])
                return
            if note_file and len(args) == 5 and LABEL_RE.fullmatch(args[0]) and args[1] == "--generation" \
                    and POSITIVE_RE.fullmatch(args[2]) and args[3] == "--note-file":
                if not isinstance(contract_actor(ctx, script, args[0]).get("contract"), dict):
                    raise PolicyFailure("task.contract", "the --generation form applies only to a contracted task")
                own_draft_note_file(ctx, script, args[4])
                return
            raise PolicyFailure("helper.argv", "%s accepts --note-file only as <id> [--generation N] --note-file <own draft>" % script)
        if len(args)==4 and LABEL_RE.fullmatch(args[0]) and args[1]=='--generation' and POSITIVE_RE.fullmatch(args[2]) and args[3] and not args[3].startswith('--'):
            if not isinstance(contract_actor(ctx,script,args[0]).get('contract'),dict):
                raise PolicyFailure('task.contract','the --generation form applies only to a contracted task')
            return frozenset({3})
        if len(args) not in {1, 2} or not LABEL_RE.fullmatch(args[0]):
            raise PolicyFailure("helper.argv", "%s requires a literal task id and at most one note operand" % script)
        if note_required and len(args) != 2:
            raise PolicyFailure("helper.argv", "%s requires a literal reason/note" % script)
        return frozenset({1}) if len(args) == 2 else None

    return check


def task_object(data: object) -> dict:
    """A scheduler task file must be one JSON object whose meta, if present, is an object.

    Anything else is refused as data, never dereferenced: an unexpected shape must
    deny, not crash the hook (a crashed hook does not block the tool call).
    """
    if not isinstance(data, dict):
        raise ValueError("task file is not a JSON object")
    if "meta" in data and not isinstance(data["meta"], dict):
        raise ValueError("task meta is not a JSON object")
    return data


def contract_actor(ctx: Context, script: str, task_id: str) -> dict:
    if ctx.scheduler_root is None:
        raise PolicyFailure('task.contract','contract operation requires the configured scheduler store')
    path=ctx.scheduler_root/'tasks'/(task_id+'.json')
    try:
        if path.is_symlink() or not within(canonical(path),ctx.scheduler_root) or path.stat().st_nlink!=1:
            raise ValueError('unsafe task')
        data=task_object(json.loads(path.read_text()))
        operation=script.replace('task-','').replace('.sh','')
        expected=data.get('assigner') if operation in {'attach','assign','reconcile'} else data.get('reviewer') if operation=='done' or (operation=='block' and data.get('status')=='review') else data.get('assignee')
        if operation!='inspect' and expected!=ctx.pane_name: raise ValueError('actor mismatch')
        if data.get('assigner')!=ctx.orchestrator_pane or data.get('reviewer') not in ctx.reviewer_panes:
            raise ValueError('foreign route')
        if data.get('assignee') and data['assignee'] not in ctx.executor_panes: raise ValueError('foreign executor')
        if ctx.scoped and not ctx.peers and data.get('meta',{}).get('environment')!=(getattr(ctx,'task_tag','') or ctx.environment or 'root'): raise ValueError('foreign scope')
        return data
    except (OSError,ValueError,TypeError,AttributeError):
        raise PolicyFailure('task.contract','contract task identity or route mismatch')


def task_contract(ctx: Context, script: str, args: List[str]) -> None:
    if len(args)<2 or not LABEL_RE.fullmatch(args[1]):
        raise PolicyFailure('helper.argv','task-contract requires a public operation and literal task id')
    operation,task_id=args[:2];rest=args[2:]
    roles={'attach':'orchestrator','verify':'executor','reconcile':'orchestrator','inspect':ctx.semantic_role}
    if operation not in roles or roles[operation]!=ctx.semantic_role:
        raise PolicyFailure('task.contract','contract operation is outside this role')
    contract_actor(ctx,operation,task_id)
    if operation=='attach' and len(rest)==2 and rest[0]=='--spec':
        literal_file(ctx,rest[1],'contract spec');return
    if operation=='inspect' and rest in ([],['--committed'],['--fresh']): return
    if operation=='verify' and len(rest)==4 and rest[0]=='--generation' and POSITIVE_RE.fullmatch(rest[1]) and rest[2]=='--spec-digest' and re.fullmatch(r'[0-9a-f]{64}',rest[3]): return
    if operation=='reconcile' and len(rest)==4 and rest[0]=='--generation' and POSITIVE_RE.fullmatch(rest[1]) and rest[2]=='--note' and rest[3] and not rest[3].startswith('--'): return
    raise PolicyFailure('helper.argv','contract arguments are outside the reviewed grammar')


DEPENDS_RE = re.compile(r"\A[A-Za-z0-9_.-]+(,[A-Za-z0-9_.-]+)*\Z")
META_RE = re.compile(r"\A[A-Za-z0-9_.-]+=[^\r\n]*\Z")


def assignment_prompt(ctx: Context, script: str, option: str, value: str) -> None:
    if not value.strip():
        raise PolicyFailure("helper.argv", "empty assignment prompt")
    if option == "--prompt-file":
        root = mailbox(ctx)
        # An orchestrator can use the one shared store granted to its workers.
        own_draft_note_file(replace(ctx, message_roots=(root,)), script, value, option)


def task_new(ctx: Context, script: str, args: List[str]) -> None:
    if not args or args[0].startswith("-"):
        raise PolicyFailure("helper.argv", "task-new.sh requires a literal task name first")
    reviewer = None
    remaining = list(args[1:])
    while remaining:
        flag = remaining.pop(0)
        if not remaining:
            raise PolicyFailure("helper.argv", "task-new.sh option %s requires a value" % flag)
        value = remaining.pop(0)
        if flag == "--assign":
            if (len(remaining) < 2 or len(remaining) % 2 or remaining[-2] not in {"--prompt", "--prompt-file"}
                    or any(k not in {"--eta", "--context"} for k in remaining[:-2:2])):
                raise PolicyFailure("helper.argv", "--assign PANE [--eta MIN] [--context NAME] needs one final prompt")
            # Check the same role, owned target, context and draft rules as a later assignment.
            task_assign(ctx, script, [value, "new", *remaining])
            if reviewer and reviewer == value:
                raise PolicyFailure("task.scope", "assignment needs a distinct reviewer")
            return
        if flag == "--meta" and META_RE.fullmatch(value):
            continue
        if flag in {"--stage", "--workflow"} and LABEL_RE.fullmatch(value):
            continue
        if flag == "--reviewer" and value in ctx.reviewer_panes:
            reviewer = value
            continue
        if flag == "--depends-on" and DEPENDS_RE.fullmatch(value):
            continue
        raise PolicyFailure("helper.argv", "task-new.sh accepts <name> [--meta k=v ...] [--stage NAME] [--workflow ID] [--reviewer REVIEWER-PANE] [--depends-on ids]")


def task_assign(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) < 3:
        raise PolicyFailure("helper.argv", "task-assign.sh requires <pane> <id> [options] <prompt-text>")
    pane, task_id = args[0], args[1]
    if pane not in ctx.executor_panes | ctx.reviewer_panes:
        if ctx.peers and pane in dict(ctx.worker_owners):
            raise PolicyFailure("routing.owner", "task-assign.sh may target only this orchestrator's own workers; %s belongs to another" % pane)
        raise PolicyFailure("routing.master", "task-assign.sh may target only configured executor/reviewer panes")
    if not LABEL_RE.fullmatch(task_id):
        raise PolicyFailure("helper.argv", "task-assign.sh requires a literal task id")
    remaining = list(args[2:])
    while remaining and remaining[0].startswith("--"):
        flag = remaining.pop(0)
        if flag == "--force":
            raise PolicyFailure("helper.argv", "task-assign.sh --force is not a routine strict-v1 operation")
        if not remaining:
            raise PolicyFailure("helper.argv", "task-assign.sh option %s requires a value" % flag)
        value = remaining.pop(0)
        if flag in {"--prompt", "--prompt-file"}:
            if remaining:
                raise PolicyFailure("helper.argv", "the prompt must be the final assignment operand")
            assignment_prompt(ctx, script, flag, value)
            return
        if flag == "--eta" and POSITIVE_RE.fullmatch(value):
            continue
        if flag in {"--stage", "--context", "--workflow", "--workflow-id"} and LABEL_RE.fullmatch(value):
            continue
        if flag == "--reviewer" and value in ctx.reviewer_panes:
            if ctx.peers and value == pane:
                raise PolicyFailure("task.scope", "task-assign.sh --reviewer must differ from the assignee")
            continue
        if flag == "--reviewer" and ctx.peers and value in dict(ctx.worker_owners) and value not in ctx.executor_panes | ctx.reviewer_panes:
            raise PolicyFailure("routing.owner", "task-assign.sh --reviewer must be one of this orchestrator's own reviewers; %s belongs to another" % value)
        raise PolicyFailure("helper.argv", "task-assign.sh accepts [--eta N] [--stage NAME] [--context NAME] [--reviewer REVIEWER-PANE] [--workflow ID] before the prompt")
    if not remaining:
        raise PolicyFailure("helper.argv", "task-assign.sh requires literal prompt text after the options")


def tasks_clean(ctx: Context, script: str, args: List[str]) -> None:
    inherited_store("SESSION_SCHEDULER_HOME", ctx.scheduler_root)
    selection_args(script, args, ("--status",), True)


def one_label(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) != 1 or not LABEL_RE.fullmatch(args[0]):
        raise PolicyFailure("helper.argv", "%s requires exactly one literal name" % script)


def diff_context(ctx: Context, script: str, args: List[str]) -> None:
    if not args or len(args) > 2 or not LABEL_RE.fullmatch(args[0]):
        raise PolicyFailure("helper.argv", "diff-context.sh accepts <name> [--versions | <timestamp>]")
    if len(args) == 2 and args[1] != "--versions" and not LABEL_RE.fullmatch(args[1]):
        raise PolicyFailure("helper.argv", "diff-context.sh accepts <name> [--versions | <timestamp>]")


def save_context(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) < 2 or not LABEL_RE.fullmatch(args[0]):
        raise PolicyFailure("helper.argv", "save-context.sh requires <name> <snapshot-file> [--handoff] [--expires <UTC-ISO>] [--handoff-data <json-file>]")
    literal_file(ctx, args[1], "save-context.sh snapshot")
    remaining = list(args[2:])
    handoff = False
    handoff_data = False
    while remaining:
        flag = remaining.pop(0)
        if flag == "--handoff":
            handoff = True
            continue
        if flag == "--handoff-data":
            if not remaining or not remaining[0] or remaining[0].startswith("--"):
                raise PolicyFailure("helper.argv", "--handoff-data requires a non-empty file path")
            literal_file(ctx, remaining.pop(0), "save-context.sh handoff data")
            handoff_data = True
            continue
        if flag == "--expires" and remaining and ISO_UTC_RE.fullmatch(remaining[0]):
            remaining.pop(0)
            continue
        raise PolicyFailure("helper.argv", "save-context.sh accepts only --handoff, --expires <UTC-ISO>, and --handoff-data <json-file>")
    if handoff_data and not handoff:
        raise PolicyFailure("helper.argv", "--handoff-data requires --handoff")


def remove_context(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) != 2 or not LABEL_RE.fullmatch(args[0]) or args[1] not in {"--dry-run", "--confirmed"}:
        raise PolicyFailure("helper.argv", "remove-context.sh requires <name> --dry-run or --confirmed")


def take_knowledge_store(ctx: Context, args: List[str]) -> List[str]:
    """Strip one optional leading `--store PATH`; the store must be a literal
    path inside an allowed read root (the project's own memory store)."""
    remaining = list(args)
    if remaining[:1] == ["--store"]:
        if len(remaining) < 2:
            raise PolicyFailure("helper.argv", "knowledge --store requires one literal path")
        store = candidate_path(remaining[1], ctx.pane_cwd)
        if store is None or not readable(ctx, store):
            raise PolicyFailure("helper.argv", "knowledge --store must be a literal path inside this pane's cwd or a granted store")
        remaining = remaining[2:]
    if "--store" in remaining:
        raise PolicyFailure("helper.argv", "knowledge --store may appear once, before the command/query")
    return remaining


def store_only(ctx: Context, script: str, args: List[str]) -> None:
    if take_knowledge_store(ctx, args):
        raise PolicyFailure("helper.argv", "%s accepts only an optional --store PATH" % script)


def memory_lint(ctx: Context, script: str, args: List[str]) -> None:
    remaining = take_knowledge_store(ctx, args)
    if not remaining:
        return
    if remaining == ["--fix"] and ctx.semantic_role == "orchestrator":
        return
    raise PolicyFailure("helper.argv", "memory-lint.sh accepts [--store PATH]; --fix is an orchestrator-only write")


def knowledge_init(ctx: Context, script: str, args: List[str]) -> None:
    remaining = take_knowledge_store(ctx, args)
    if remaining not in ([], ["--apply"]):
        raise PolicyFailure("helper.argv", "init.sh accepts [--store PATH] [--apply]")


def docs_write(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) != 2 or args[0] != "--repo":
        raise PolicyFailure("helper.argv", "docs-write.sh requires --repo PATH")
    repo = candidate_path(args[1], ctx.pane_cwd)
    if repo is None or not within(repo, ctx.pane_cwd):
        raise PolicyFailure("helper.argv", "docs-write.sh --repo must be a literal path inside this pane's cwd")


FRESHNESS_DAYS_RE = re.compile(r"\A[1-9][0-9]{0,3}\Z")
FRESHNESS_DAYS_MAX = 3650


def docs_directory(ctx: Context, script: str, value: str) -> None:
    """The documented [docs-directory] operand of the knowledge validators.
    They run `find <dir> -name '*.md'` and print what they match, so the
    operand is a read scope. It must be literal (no expansion, glob, `~`, or
    `..` component), must not start with `-` (find would read it as an
    expression such as -delete), and must resolve, symlinks included, to an
    existing directory inside this pane's own cwd: the workspace root for the
    orchestrator, the pane's checkout for executors and reviewers. A relative
    operand resolves against that cwd, like every other helper operand."""
    raw = Path(value)
    if (not value or value.startswith(("-", "~")) or ".." in raw.parts
            or any(char in value for char in GLOB_CHARS + "]$`")):
        raise PolicyFailure("helper.argv", "%s docs directory must be a literal path without options, globs, ~, or .. components" % script)
    path = canonical(raw if raw.is_absolute() else ctx.pane_cwd / raw)
    if not path.is_dir():
        raise PolicyFailure("helper.argv", "%s docs directory must name an existing directory" % script)
    if not within(path, ctx.pane_cwd):
        raise PolicyFailure("helper.argv", "%s docs directory must resolve inside this pane's cwd" % script)


def docs_validator(ctx: Context, script: str, args: List[str]) -> None:
    """validate-links.sh / check-todos.sh [docs-directory];
    check-freshness.sh [docs-directory] [days-threshold]."""
    takes_days = script == "check-freshness.sh"
    usage = "%s accepts [docs-directory]%s" % (script, " [days-threshold]" if takes_days else "")
    if len(args) > (2 if takes_days else 1):
        raise PolicyFailure("helper.argv", usage)
    if args:
        docs_directory(ctx, script, args[0])
    if len(args) == 2 and (not FRESHNESS_DAYS_RE.fullmatch(args[1]) or int(args[1]) > FRESHNESS_DAYS_MAX):
        raise PolicyFailure("helper.argv", "%s days-threshold must be an integer in 1..%d" % (script, FRESHNESS_DAYS_MAX))


def knowledge_checkout(ctx: Context) -> None:
    """These two readers resolve the Git toplevel. Never widen a subdirectory grant."""
    if worktree_git_dir(ctx.pane_cwd) is None:
        raise PolicyFailure("helper.workdir", "knowledge reader requires the pane's Git checkout root")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", "rev-parse", "--show-toplevel"],
                                cwd=ctx.pane_cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        if result.returncode == 0 and result.stdout == os.fsencode(ctx.pane_cwd) + b"\n":
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise PolicyFailure("helper.workdir", "cannot verify the pane's Git checkout root")


def knowledge_store(ctx: Context, kind: str, explicit: Optional[str] = None) -> None:
    """An inherited value may select a matching grant, never create one."""
    memory = kind == "memory"
    variable = "KNOWLEDGE_MEMORY_HOME" if memory else "SESSION_CONTEXT_HOME"
    grants = ctx.memory_grants if memory else ctx.context_grants
    local = ctx.pane_cwd / ".agents/memory" if memory else ctx.pane_cwd / ".tmp/contexts"
    value = explicit if explicit is not None else os.environ.get(variable)
    # With no selector, memory discovery is limited to the local root and
    # its direct children. A configured external shard needs a selector.
    if not value and memory and explicit is None:
        value = str(local)
    path = Path(value or "")
    if explicit is not None and not path.is_absolute():
        path = ctx.pane_cwd / path
    if not value or not path.is_absolute() or ".." in path.parts or path == Path("/"):
        raise PolicyFailure("helper.argv", variable + " requires an authorized store")
    try:
        if path == path.resolve(strict=False):
            if grants and path in grants:
                return
            if not grants and (path == local or (memory and path.parent == local)
                               or (not memory and path == ctx.pane_cwd / "tmp/contexts")):
                return
    except (OSError, RuntimeError, ValueError):
        pass
    raise PolicyFailure("helper.argv", variable + " must select this pane's store")


def find_knowledge(ctx: Context, script: str, args: List[str]) -> None:
    options = {}
    rest = list(args)
    while rest and rest[0].startswith("-"):
        flag = rest.pop(0)
        if flag == "--":
            break
        if flag in options or flag not in {"--source", "--store", "--limit", "--json"}:
            raise PolicyFailure("helper.argv", "unknown or duplicate find option")
        if flag == "--json":
            options[flag] = True
        elif not rest or not rest[0] or rest[0].startswith("-"):
            raise PolicyFailure("helper.argv", "find option requires a literal value")
        else:
            options[flag] = rest.pop(0)
    source = options.get("--source", "all")
    if (source not in {"all", "docs", "memory", "context"}
            or not re.fullmatch(r"(?:[1-9]|[1-4][0-9]|50)", options.get("--limit", "10"))
            or ("--store" in options and source not in {"memory", "all"})
            or len(rest) != 1 or not rest[0].strip() or len(rest[0].encode("utf-8")) > 4096):
        raise PolicyFailure("helper.argv", "find requires a supported source, limit 1..50 and one quoted query")
    if source in {"memory", "all"}:
        knowledge_store(ctx, "memory", options.get("--store"))
    # All-sources reports a missing context store as unavailable. It must
    # never search an inherited but unauthorized location.
    if source == "context" or (source == "all" and os.environ.get("SESSION_CONTEXT_HOME")):
        knowledge_store(ctx, "contexts")
    knowledge_checkout(ctx)


def knowledge_doctor(ctx: Context, script: str, args: List[str]) -> None:
    if args[:1] != ["--verify"]:
        store_only(ctx, script, args)
        return
    args = args[1:]
    # The helper checks the caller-supplied ID against the handoff before
    # inspecting evidence. The policy binds the physical checkout separately.
    remaining = args[:-1] if args and args[-1] == "--json" else args
    label = r"[a-z0-9]+(?:_[a-z0-9]+)*"
    if (len(remaining) not in (3, 5) or not re.fullmatch(label, remaining[0])
            or remaining[1] != "--repository-id" or not re.fullmatch(label, remaining[2])
            or (len(remaining) == 5 and (remaining[3] != "--repo"
                or remaining[4] not in {".", str(ctx.pane_cwd)}))):
        raise PolicyFailure("helper.argv", "doctor.sh --verify requires NAME --repository-id ID [--repo CHECKOUT] [--json]")
    knowledge_store(ctx, "contexts")
    knowledge_checkout(ctx)


def memory_search(ctx: Context, script: str, args: List[str]) -> None:
    remaining = take_knowledge_store(ctx, args)
    seen = set()
    while remaining and remaining[0].startswith("--"):
        flag = remaining.pop(0)
        if flag == "--":
            break
        if flag in seen or flag not in {"--limit", "--json", "--recall", "--explain"}:
            raise PolicyFailure("helper.argv", "memory-search.sh accepts [--store PATH] [--limit N] [--json|--recall] [--explain] <query...>")
        seen.add(flag)
        if flag == "--limit":
            if not remaining or not re.fullmatch(r"[0-9]+", remaining[0]):
                raise PolicyFailure("helper.argv", "memory-search.sh --limit requires a non-negative integer")
            remaining.pop(0)
    if {"--json", "--recall"} <= seen:
        raise PolicyFailure("helper.argv", "memory-search.sh --json and --recall are mutually exclusive")
    if not remaining or any(not value or value.startswith("--") for value in remaining):
        raise PolicyFailure("helper.argv", "memory-search.sh requires a non-option literal query")


def memory_backlinks(ctx: Context, script: str, args: List[str]) -> None:
    remaining = take_knowledge_store(ctx, args)
    if not remaining:
        raise PolicyFailure("helper.argv", "memory-backlinks.sh requires a reviewed graph command")
    command, rest = remaining[0], remaining[1:]
    if command in {"report", "orphans", "components"} and not rest:
        return
    if command in {"neighbors", "reverse"} and len(rest) == 1 and LABEL_RE.fullmatch(rest[0]):
        return
    if command == "expand" and rest and all(LABEL_RE.fullmatch(value) for value in rest):
        return
    if command == "graph" and (not rest or (len(rest) == 2 and rest[0] == "--format" and rest[1] in {"json", "dot", "mermaid"})):
        return
    raise PolicyFailure("helper.argv", "memory-backlinks.sh arguments are outside its reviewed read-only grammar")


def memory_remember(ctx: Context, script: str, args: List[str]) -> None:
    remaining = take_knowledge_store(ctx, args)
    if remaining[:1] == ["--list"]:
        if remaining[1:] not in ([], ["--expired-only"], ["--dismissed"], ["--expired-only", "--dismissed"], ["--dismissed", "--expired-only"]):
            raise PolicyFailure("helper.argv", "memory-remember.sh --list accepts only --expired-only and --dismissed")
        return
    if len(remaining) == 2 and remaining[0] == "--staged":
        literal_file(ctx, remaining[1], "memory-remember.sh --staged file")
        return
    raise PolicyFailure("helper.argv", "memory-remember.sh accepts [--store PATH] --staged FILE | [--store PATH] --list [--expired-only]")


def memory_auto_capture(ctx: Context, script: str, args: List[str]) -> None:
    remaining = take_knowledge_store(ctx, args)
    if not remaining or len(remaining) % 2:
        raise PolicyFailure("helper.argv", "memory-auto-capture.sh requires --staged FILE pairs")
    for index in range(0, len(remaining), 2):
        if remaining[index] != "--staged":
            raise PolicyFailure("helper.argv", "memory-auto-capture.sh accepts only --staged FILE pairs")
        literal_file(ctx, remaining[index + 1], "memory-auto-capture.sh --staged file")


SHA_RE = re.compile(r"\A[a-f0-9]{64}\Z")
MEMORY_WRITE_SUBCOMMANDS = {"capture", "apply", "index", "retire", "purge", "bootstrap", "unlock", "dismiss", "restore"}
MEMORY_WRITE_PATH_FLAGS = {"--staged", "--staged-target", "--staged-index", "--confirm", "--manifest"}
MEMORY_WRITE_SHA_FLAGS = {"--expect-target", "--expect-index", "--expect-candidate", "--idempotency-key"}
MEMORY_WRITE_LABEL_FLAGS = {"--target", "--candidate", "--slug", "--ids"}


def memory_write(ctx: Context, script: str, args: List[str]) -> None:
    """memory-write.sh is the single CAS write path of the knowledge store;
    only the orchestrator drives it, and only with literal flag/value pairs."""
    if not args or args[0] not in MEMORY_WRITE_SUBCOMMANDS:
        raise PolicyFailure("helper.argv", "memory-write.sh requires a reviewed subcommand")
    remaining = list(args[1:])
    while remaining:
        flag = remaining.pop(0)
        if flag == "--expired":
            continue
        if not flag.startswith("--") or not remaining:
            raise PolicyFailure("helper.argv", "memory-write.sh accepts only literal --flag value pairs")
        value = remaining.pop(0)
        if flag == "--store":
            store = candidate_path(value, ctx.pane_cwd)
            if store is None or not readable(ctx, store):
                raise PolicyFailure("helper.argv", "memory-write.sh --store must be inside this pane's cwd or a granted store")
        elif flag in MEMORY_WRITE_PATH_FLAGS:
            literal_file(ctx, value, "memory-write.sh %s" % flag, must_exist=False)
        elif flag in MEMORY_WRITE_SHA_FLAGS:
            if not (SHA_RE.fullmatch(value) or (flag == "--expect-target" and value == "absent")):
                raise PolicyFailure("helper.argv", "memory-write.sh %s requires a sha256 (or absent)" % flag)
        elif flag in MEMORY_WRITE_LABEL_FLAGS:
            if not DEPENDS_RE.fullmatch(value):
                raise PolicyFailure("helper.argv", "memory-write.sh %s requires a literal name/id list" % flag)
        else:
            raise PolicyFailure("helper.argv", "memory-write.sh option is outside its reviewed grammar: %s" % flag)


WORKSPACE_VERB_SCRIPT = {
    "plan": "workspace-plan.sh",
    "status": "workspace-status.sh",
    "doctor": "workspace-doctor.sh",
    "harness-status": "harness-status.sh",
    "harness-doctor": "harness-doctor.sh",
    "start": "workspace-start.sh",
    "stop": "workspace-stop.sh",
    "restart": "workspace-restart.sh",
    "reconcile": "workspace-reconcile.sh",
    "install": "workspace-install.sh",
    "browser-config": "workspace-browser-config.sh",
    "label": "workspace-label.sh",
    "show": "workspace-show.sh",
    "hide": "workspace-hide.sh",
}


def configured_stop_scope(config_path: Path) -> str:
    """behavior.stop_scope of the config workspace-plan just validated."""
    try:
        config = json.loads(config_path.read_text())
        return str(config.get("behavior", {}).get("stop_scope", "selected"))
    except (OSError, ValueError, AttributeError):
        return "all"  # unknown: assume the widest stop


def resolve_service_panes(ctx: Context, script: str, session: str, values: List[str]) -> None:
    """`--pane NAME` admits a service pane (role "service") of the named
    session, or an executor/reviewer marked launch "on_demand" that this
    orchestrator coordinates, named exactly or by the part after
    "<project.id>-" -- the same resolution as lib.sh's sw_select_panes, so the
    argv admitted here is the argv the engine accepts. Repeating a pane is
    outside the reviewed shape."""
    rows = [row for row in ctx.session_panes if row[0] == session]
    if not rows:
        raise PolicyFailure("helper.argv", "%s --pane requires a configured session id" % script)
    resolved: List[str] = []
    for value in values:
        match = [row for row in rows if row[1] == value] or [row for row in rows if row[1] == "%s-%s" % (ctx.project_id, value)]
        if len(match) != 1:
            raise PolicyFailure("helper.argv", "%s --pane %s is not a pane of session %s" % (script, value, session))
        on_demand = len(match[0]) > 3 and match[0][3] == "on_demand"
        if match[0][2] != "service" and not on_demand:
            raise PolicyFailure("helper.argv", "%s --pane selects service panes only, or an executor/reviewer marked launch on_demand; %s has role %s"
                                % (script, match[0][1], match[0][2]))
        if on_demand and match[0][1] not in ctx.executor_panes | ctx.reviewer_panes:
            if ctx.peers:
                raise PolicyFailure("routing.owner", "%s --pane %s names a worker another orchestrator owns" % (script, match[0][1]))
            raise PolicyFailure("routing.scope", "%s --pane %s names an on-demand worker this orchestrator does not coordinate" % (script, match[0][1]))
        if match[0][1] in resolved:
            raise PolicyFailure("helper.argv", "%s --pane names each pane once (%s)" % (script, match[0][1]))
        resolved.append(match[0][1])


def workspace_args(ctx: Context, script: str, args: List[str], bare_flags: Tuple[str, ...], allow_target: bool = True, value_flags: Tuple[str, ...] = (),
                   pane_flags: Optional[Tuple[str, ...]] = None, pane_requires: Tuple[str, ...] = ()) -> None:
    """pane_flags, when given, admits `--pane NAME` (repeatable). A --pane
    form is its own reviewed shape: exactly one session id positional, every
    other flag drawn from pane_flags, and every flag in pane_requires present."""
    remaining = list(args)
    positional = 0
    target = ""
    panes: List[str] = []
    seen: List[str] = []
    while remaining:
        arg = remaining.pop(0)
        if pane_flags is not None and arg == "--pane":
            if not remaining or remaining[0].startswith("-") or not LABEL_RE.fullmatch(remaining[0]):
                raise PolicyFailure("helper.argv", "%s --pane requires a literal pane name" % script)
            panes.append(remaining.pop(0))
            continue
        if arg in bare_flags:
            seen.append(arg)
            continue
        if arg == "--config":
            if not remaining:
                raise PolicyFailure("helper.argv", "%s --config requires a path" % script)
            path = candidate_path(remaining.pop(0), ctx.pane_cwd)
            if path is None or path != ctx.config_path:
                raise PolicyFailure("helper.argv", "%s --config must name this workspace's config" % script)
            continue
        if arg in value_flags:
            if not remaining or remaining[0].startswith("-"):
                raise PolicyFailure("helper.argv", "%s %s requires a value" % (script, arg))
            value = remaining.pop(0)
            if arg == "--provider" and value not in {"codex", "claude", "all"}:
                raise PolicyFailure("helper.argv", "%s --provider must be codex|claude|all" % script)
            if arg == "--target" and candidate_path(value, ctx.pane_cwd) is None:
                raise PolicyFailure("helper.argv", "%s --target must be a literal path" % script)
            seen.append(arg)
            continue
        if allow_target and not arg.startswith("-") and LABEL_RE.fullmatch(arg) and positional == 0:
            positional += 1
            target = arg
            continue
        raise PolicyFailure("helper.argv", "%s argument is outside its reviewed grammar: %s" % (script, arg))
    if panes:
        if not target or target == "all":
            raise PolicyFailure("helper.argv", "%s --pane requires one explicit session id" % script)
        outside = sorted(set(seen) - set(pane_flags or ()))
        if outside:
            raise PolicyFailure("helper.argv", "%s --pane cannot be combined with %s" % (script, ", ".join(outside)))
        missing = [flag for flag in pane_requires if flag not in seen]
        if missing:
            raise PolicyFailure("helper.argv", "%s --pane requires %s" % (script, ", ".join(missing)))
        resolve_service_panes(ctx, script, target, panes)


def own_session_id(ctx: Context) -> str:
    return next((row[0] for row in ctx.session_panes if row[1] == ctx.pane_name), "")


def orchestrator_self_stop(ctx: Context, script: str, args: List[str]) -> None:
    """An orchestrator never stops or restarts the session holding its own
    pane: that kills it mid-turn. Judged on every route into the engine (the
    reviewed helper, the `workspace` dispatcher on PATH, a lifecycle script
    run by name). A `--pane` stop selects only service panes and on-demand
    workers, never an orchestrator, so it is not a self-stop."""
    if ctx.semantic_role != "orchestrator" or script not in {"workspace-stop.sh", "workspace-restart.sh"} or "--pane" in args:
        return
    if ctx.peers and any(a == "--worker" or a.startswith("--worker=") for a in args):
        return  # a worker stop names a worker, never a session
    own = own_session_id(ctx)
    if not own:
        return
    target = "all"
    remaining = list(args)
    while remaining:
        arg = remaining.pop(0)
        if arg in {"--config", "--expect-pane-id"}:
            remaining[:1] = []
            continue
        if not arg.startswith("-"):
            target = arg
            break
    verb = "stop" if script == "workspace-stop.sh" else "restart"
    if target in {"all", own} or "--all" in args:
        raise PolicyFailure("orchestrator.self_stop", "%s %s would end this orchestrator's own session %s; run it from a terminal outside the harness"
                            % (verb, target, own))
    if ctx.stop_scope_all:
        raise PolicyFailure("orchestrator.self_stop", "%s %s widens to every session under behavior.stop_scope \"all\", this orchestrator's %s included; run it from a terminal outside the harness"
                            % (verb, target, own))


def orchestrator_self_stop_environment(ctx: Context, args: List[str]) -> None:
    """`workspace stop|restart --environment E` covers E's development
    sessions unless it is narrowed to --services; an environment coordinator
    sits in a development session of its own environment."""
    if ctx.semantic_role != "orchestrator" or not args or args[0] not in {"stop", "restart"}:
        return
    if "--services" in args and "--development" not in args:
        return
    own = own_session_id(ctx)
    if own and own in ctx.session_ids:
        raise PolicyFailure("orchestrator.self_stop", "%s --environment %s would end this orchestrator's own session %s; add --services, or run it from a terminal outside the harness"
                            % (args[0], ctx.environment, own))


ENVIRONMENT_LIFECYCLE_SCRIPTS = {"workspace-start.sh", "workspace-stop.sh", "workspace-restart.sh", "workspace-reconcile.sh"}


def environment_lifecycle_scope(ctx: Context, script: str, args: List[str]) -> None:
    """An environment coordinator starts, stops, restarts and reconciles only
    the sessions its environment owns, named explicitly, and never installs
    or reconfigures the workspace. The root coordinator (no environment) and
    unscoped configs are not narrowed here."""
    if not ctx.environment:
        return
    if script in ENVIRONMENT_LIFECYCLE_SCRIPTS and args and args[0] in ctx.shared_session_ids and "--all" not in args:
        # A shared services session serves several environments: any of them
        # may bring a service pane up, none may take it down under the others.
        if script != "workspace-start.sh":
            verb = script[len("workspace-"):-len(".sh")]
            raise PolicyFailure("routing.shared_stop", "%s %s: a shared services session is stopped by the root coordinator, the user or its idle watcher; this environment may only start its panes (start %s --pane NAME)"
                                % (verb, args[0], args[0]))
        if "--pane" not in args:
            raise PolicyFailure("routing.scope", "start shared services one pane at a time: start %s --pane NAME" % args[0])
        return
    if script in ENVIRONMENT_LIFECYCLE_SCRIPTS and (not args or args[0] not in ctx.session_ids or "--all" in args):
        raise PolicyFailure("routing.scope", "local lifecycle requires an explicitly owned session")
    if script in {"workspace-install.sh", "workspace-browser-config.sh"}:
        raise PolicyFailure("routing.scope", "workspace installation/browser config belongs to root coordinator")
    if script == "workspace-label.sh":
        named = [a for a in args if not a.startswith("-")]
        values = {args[i + 1] for i, a in enumerate(args[:-1]) if a == "--config"}
        environment = next((a for a in named if a not in values), "")
        if environment != ctx.environment:
            raise PolicyFailure("routing.scope", "an environment coordinator labels only its own environment's workers (label %s)" % ctx.environment)


def environment_selector_scope(ctx: Context, args: List[str]) -> None:
    """Every `--environment E` an environment coordinator passes names its own."""
    if not ctx.environment:
        return
    for index, arg in enumerate(args):
        if arg == "--environment" and (index + 1 >= len(args) or args[index + 1] != ctx.environment):
            raise PolicyFailure("routing.scope", "environment selector escapes this coordinator scope")


def peers_forbidden_flags(ctx: Context, args: List[str]) -> None:
    if ctx.peers and ctx.semantic_role == "orchestrator" and any(a in {"--force", "--owner"} or a.startswith(("--force=", "--owner=")) for a in args):
        raise PolicyFailure("orchestrator.peer_lifecycle", "--force and --owner are for the user, outside the harness")


def orchestrator_lifecycle_routes(ctx: Context, tokens: List[str]) -> None:
    """Apply the self-stop rule, and an environment coordinator's session
    scope, to lifecycle routes in an orchestrator's free shell (`workspace`
    on PATH, workspace.sh, a lifecycle script run by name). The reviewed
    helper path is judged in validate_helper."""
    for segment in segments(tokens):
        argv = parse_wrappers(segment).argv
        for token in executable_tokens(segment):
            name = Path(token).name
            index = argv.index(token)
            rest = argv[index + 1:]
            if name in WORKSPACE_VERB_DISPATCHERS and rest:
                if "--environment" in rest:
                    orchestrator_self_stop_environment(ctx, rest)
                    environment_selector_scope(ctx, rest)
                    peers_forbidden_flags(ctx, rest)
                else:
                    if rest[0] in {"stop", "restart"}:
                        orchestrator_self_stop(ctx, "workspace-%s.sh" % rest[0], rest[1:])
                    if rest[0] in WORKSPACE_VERB_SCRIPT:
                        peers_lifecycle(ctx, WORKSPACE_VERB_SCRIPT[rest[0]], rest[1:])
                        environment_lifecycle_scope(ctx, WORKSPACE_VERB_SCRIPT[rest[0]], rest[1:])
            elif name in WORKSPACE_LIFECYCLE_SCRIPTS:
                if name in {"workspace-stop.sh", "workspace-restart.sh"}:
                    orchestrator_self_stop(ctx, name, rest)
                peers_lifecycle(ctx, name, rest)
                environment_lifecycle_scope(ctx, name, rest)


# --- Peer orchestrators (schema 6 with `peers`) ---------------------------------
# One function judges every route into the engine (the reviewed helper, the
# `workspace` dispatcher, workspace.sh, a lifecycle script by name): the
# caller normalizes to (script, args) and the same checks run.
PEERS_LIFECYCLE_SCRIPTS = frozenset({"workspace-start.sh", "workspace-stop.sh", "workspace-restart.sh",
                                     "workspace-reconcile.sh", "workspace-show.sh", "workspace-hide.sh"})
PEERS_VALUE_FLAGS = frozenset({"--config", "--expect-pane-id", "--pane", "--worker", "--checkout", "--role", "--label",
                               "--owner", "--target", "--provider", "--browser", "--environment"})
PEERS_ROLE_VALUES = frozenset({"executor", "reviewer"})


def lifecycle_words(args: List[str]) -> Tuple[List[str], List[Tuple[str, str]]]:
    """(positionals, [(flag, value)]) of a lifecycle argv, without a grammar:
    `--flag=value` and `--flag value` both yield the value for the flags that
    take one."""
    positional: List[str] = []
    flags: List[Tuple[str, str]] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg.startswith("--") and "=" in arg:
            name, value = arg.split("=", 1)
            flags.append((name, value))
        elif arg in PEERS_VALUE_FLAGS:
            flags.append((arg, args[index + 1] if index + 1 < len(args) else ""))
            index += 1
        elif arg.startswith("-"):
            flags.append((arg, ""))
        else:
            positional.append(arg)
        index += 1
    return positional, flags


def peers_worker_name(ctx: Context, name: str) -> Optional[str]:
    """NAME as the engine resolves a worker: the full pane name or the part
    after "<project.id>-"."""
    owners = dict(ctx.worker_owners)
    for candidate in (name, "%s-%s" % (ctx.project_id, name)):
        if candidate in owners:
            return candidate
    return None


def peers_is_orchestrator_session(ctx: Context, session: str) -> bool:
    """The plan session named by peers.session, any plan session with an
    instance record, and any `<peers.session>-<digits>` id (in the plan or
    not)."""
    return session in ctx.orchestrator_session_ids or re.fullmatch(re.escape(ctx.peers_session) + r"-[0-9]+", session) is not None


def peers_own_worker(ctx: Context, script: str, name: str) -> None:
    resolved = peers_worker_name(ctx, name)
    if resolved is None:
        raise PolicyFailure("helper.argv", "%s names no worker: %s" % (script, name))
    if resolved not in ctx.executor_panes | ctx.reviewer_panes:
        raise PolicyFailure("routing.owner", "%s: %s is a worker another orchestrator owns" % (script, resolved))


def peers_lifecycle(ctx: Context, script: str, args: List[str]) -> None:
    """Orchestrator lifecycle in a peers config. Refuses start/stop/restart/
    reconcile --apply of an orchestrator session (stop and restart of its own
    session stay orchestrator.self_stop, judged first), a bare start, --force
    and --owner, and any show/hide/stop/start of a worker another orchestrator
    owns."""
    if not ctx.peers or ctx.semantic_role != "orchestrator" or script not in PEERS_LIFECYCLE_SCRIPTS:
        return
    positional, flags = lifecycle_words(args)
    names = [name for name, _ in flags]
    verb = script[len("workspace-"):-len(".sh")]
    for flag in ("--force", "--owner"):
        if flag in names:
            raise PolicyFailure("orchestrator.peer_lifecycle", "%s is for the user, outside the harness; an orchestrator never passes it" % flag)
    if verb in {"show", "hide"}:
        if positional:
            peers_own_worker(ctx, script, positional[0])
        return
    orchestrator_panes = ctx.route_peers | {ctx.pane_name}
    for flag, value in flags:
        if flag == "--worker":
            peers_own_worker(ctx, script, value)
        elif flag == "--pane":
            row = next((r for r in ctx.session_panes if positional and r[0] == positional[0]
                        and (r[1] == value or r[1] == "%s-%s" % (ctx.project_id, value))), None)
            if row is not None and row[1] in orchestrator_panes:
                raise PolicyFailure("orchestrator.peer_lifecycle", "%s --pane %s would act on an orchestrator pane" % (verb, value))
            if row is not None and peers_worker_name(ctx, row[1]) is not None:
                peers_own_worker(ctx, script, row[1])
    if "--worker" in names or "--pane" in names:
        return  # worker-scoped forms never name an orchestrator session
    target = positional[0] if positional else "all"
    if "--all" in names:
        target = "all"
    if verb == "start":
        if "--checkout" in names and not positional:
            return
        if target == "all":
            raise PolicyFailure("orchestrator.peer_lifecycle", "a bare start or start all would start orchestrator sessions; name a worker with --checkout")
    elif verb == "reconcile" and "--apply" not in names:
        return
    if target == "all" and verb != "start":
        raise PolicyFailure("orchestrator.peer_lifecycle", "%s of every session includes the orchestrator sessions" % verb)
    if peers_is_orchestrator_session(ctx, target):
        raise PolicyFailure("orchestrator.peer_lifecycle", "%s of orchestrator session %s belongs to the user" % (verb, target))


def peers_option_values(script: str, args: List[str], values: Tuple[str, ...], bare: Tuple[str, ...]) -> dict:
    """Closed option list: each option at most once, values never dash-led."""
    found: dict = {}
    remaining = list(args)
    while remaining:
        arg = remaining.pop(0)
        if arg in found or (arg not in values and arg not in bare):
            raise PolicyFailure("helper.argv", "%s argument is outside its reviewed grammar: %s" % (script, arg))
        if arg in bare:
            found[arg] = ""
            continue
        if not remaining or remaining[0].startswith("-"):
            raise PolicyFailure("helper.argv", "%s %s requires a value" % (script, arg))
        found[arg] = remaining.pop(0)
    return found


def peers_config_flag(ctx: Context, script: str, found: dict) -> None:
    if "--config" in found:
        path = candidate_path(found["--config"], ctx.pane_cwd)
        if path is None or path != ctx.config_path:
            raise PolicyFailure("helper.argv", "%s --config must name this workspace's config" % script)


def peers_start_checkout(ctx: Context, script: str, args: List[str]) -> None:
    """start --checkout ID --role executor|reviewer [--label L] [--show]
    [--config PATH] [--no-attach]; no positional target, nothing else."""
    found = peers_option_values(script, args, ("--checkout", "--role", "--label", "--config"), ("--show", "--no-attach"))
    if "--checkout" not in found or "--role" not in found:
        raise PolicyFailure("helper.argv", "%s --checkout requires --role" % script)
    if found["--checkout"] not in ctx.environment_ids:
        raise PolicyFailure("helper.argv", "%s --checkout must name a declared environment id" % script)
    if found["--role"] not in PEERS_ROLE_VALUES:
        raise PolicyFailure("helper.argv", "%s --role must be executor or reviewer" % script)
    if "--label" in found and not WORKER_LABEL_RE.fullmatch(found["--label"]):
        raise PolicyFailure("helper.argv", "%s --label is 1-24 characters of a-z, 0-9 and -" % script)
    peers_config_flag(ctx, script, found)


def peers_stop_worker(ctx: Context, script: str, args: List[str]) -> None:
    """stop --worker NAME --confirmed [--config PATH]."""
    found = peers_option_values(script, args, ("--worker", "--config"), ("--confirmed",))
    if "--worker" not in found or "--confirmed" not in found or not LABEL_RE.fullmatch(found["--worker"]):
        raise PolicyFailure("helper.argv", "%s --worker requires a literal name and --confirmed" % script)
    peers_config_flag(ctx, script, found)


def workspace_show_hide(ctx: Context, script: str, args: List[str]) -> None:
    """show NAME [--config PATH] / hide NAME [--config PATH]: peers only."""
    if not ctx.peers:
        raise PolicyFailure("helper.argv", "%s applies only to a peers configuration" % script)
    remaining = list(args)
    names: List[str] = []
    found: dict = {}
    while remaining:
        arg = remaining.pop(0)
        if arg == "--config" and "--config" not in found and remaining and not remaining[0].startswith("-"):
            found["--config"] = remaining.pop(0)
        elif not arg.startswith("-") and LABEL_RE.fullmatch(arg) and not names:
            names.append(arg)
        else:
            raise PolicyFailure("helper.argv", "%s argument is outside its reviewed grammar: %s" % (script, arg))
    if not names:
        raise PolicyFailure("helper.argv", "%s requires a literal worker name" % script)
    peers_config_flag(ctx, script, found)


# Variables that carry or redirect a pane's engine identity, or change which
# programs and startup code the engine runs (and so what it reads as the
# caller's identity: a tmux of the caller's choosing on PATH, a BASH_ENV
# script, a preloaded library). Setting or unsetting one in a command that
# runs a workspace route would let a pane act as another owner
# (identity.override).
IDENTITY_NAME_RE = re.compile(
    r"\A(?:SESSION_WORKSPACE_[A-Za-z0-9_]*|SESSION_CHAT_PANE_NAME|KNOWLEDGE_PANE_NAME|TMUX|TMUX_PANE|TMUX_TMPDIR"
    r"|XDG_STATE_HOME|HOME|PATH|BASH_ENV|ENV|SHELLOPTS|BASHOPTS|CDPATH|IFS|GLOBIGNORE|BASH_FUNC_[A-Za-z0-9_%]*"
    r"|LD_[A-Za-z0-9_]*|DYLD_[A-Za-z0-9_]*|PYTHON[A-Za-z0-9_]*|PERL5LIB|PERL5OPT|PERLLIB|RUBYOPT|RUBYLIB|NODE_OPTIONS|NODE_PATH|JQ_LIBRARY_PATH)\Z")
ENV_BUILTINS = frozenset({"export", "declare", "typeset", "readonly", "local", "unset"})


def segment_identity_override(segment: List[str]) -> Optional[str]:
    """The identity variable one segment sets or unsets, or "": prefix
    assignments, env NAME=v / -u / --unset / -i, and export/declare/typeset/
    readonly/local/unset. Walks the same wrapper order as parse_wrappers."""
    index = 0
    while index < len(segment):
        token = segment[index]
        if token == REDIR_WRITE_MARK or token.startswith(REDIR_PATH_PREFIX):
            index += 1
            continue
        if ASSIGNMENT_RE.fullmatch(token):
            if IDENTITY_NAME_RE.fullmatch(token.split("=", 1)[0]):
                return token.split("=", 1)[0]
            index += 1
            continue
        name = Path(token).name
        if name == "env":
            index += 1
            while index < len(segment):
                option = segment[index]
                if ASSIGNMENT_RE.fullmatch(option):
                    if IDENTITY_NAME_RE.fullmatch(option.split("=", 1)[0]):
                        return option.split("=", 1)[0]
                    index += 1
                elif option in {"-i", "--ignore-environment"}:
                    return "env " + option
                elif option in {"-u", "--unset"}:
                    if index + 1 < len(segment) and IDENTITY_NAME_RE.fullmatch(segment[index + 1]):
                        return segment[index + 1]
                    index += 2
                elif option.startswith("--unset="):
                    if IDENTITY_NAME_RE.fullmatch(option.split("=", 1)[1]):
                        return option.split("=", 1)[1]
                    index += 1
                elif option in {"-C", "--chdir"}:
                    index += 2
                elif option.startswith("-"):
                    index += 1
                    if option == "--":
                        break
                else:
                    break
            continue
        if name in {"command", "builtin", "exec", "nohup", "time"}:
            index += 1
            continue
        if name in ENV_BUILTINS:
            # An exported function (export -f, declare -fx, ...) replaces a
            # command the engine runs by name, such as env or jq.
            if name != "unset" and any(re.fullmatch(r"[-+][A-Za-z]*f[A-Za-z]*", word) for word in segment[index + 1:]):
                return name + " -f"
            for word in segment[index + 1:]:
                if word.startswith("-") or word == REDIR_WRITE_MARK or word.startswith(REDIR_PATH_PREFIX):
                    continue
                if IDENTITY_NAME_RE.fullmatch(word.split("=", 1)[0]):
                    return word.split("=", 1)[0]
        if name == "set":
            # set -a / set -o allexport exports every function defined after it.
            words = segment[index + 1:]
            if any(re.fullmatch(r"-[A-Za-z]*a[A-Za-z]*", word) for word in words) or \
                    any(word == "-o" and following == "allexport" for word, following in zip(words, words[1:])):
                return "set -a"
        return ""
    return ""


def runs_workspace_route(segment: List[str]) -> bool:
    return any(Path(token).name in WORKSPACE_VERB_DISPATCHERS | WORKSPACE_LIFECYCLE_SCRIPTS for token in executable_tokens(segment))


def peers_identity_override(tokens: List[str]) -> None:
    """A command that runs a workspace route is refused when ANY segment of it
    sets or unsets an identity variable. A command with the assignment and no
    workspace route is not affected."""
    parts = segments(tokens)
    if not any(runs_workspace_route(part) for part in parts):
        return
    for part in parts:
        name = segment_identity_override(part)
        if name:
            raise PolicyFailure("identity.override", "a workspace command may not set or unset %s; the engine identity comes from the launch" % name)


TMUX_READ_COMMANDS = frozenset({"list-panes", "lsp", "list-windows", "lsw", "list-sessions", "ls", "list-clients", "lsc",
                                "display-message", "display", "capture-pane", "capturep", "show-options", "show",
                                "show-window-options", "showw", "show-environment", "showenv", "has-session", "has"})
TMUX_VALUE_OPTIONS = "LSfcT"
TMUX_FLAG_OPTIONS = frozenset("2uvNlCD")
TMUX_CHAIN_RE = re.compile(r"\\;|['\"];['\"]|\$['\"(]|`")
TMUX_FORMAT_MODIFIER_RE = re.compile(r"#\{[^}]*:")
# Programs that run another program named in their arguments: a `tmux` word
# anywhere in such a segment is tmux outside the read-only grammar.
TMUX_INDIRECT_RUNNERS = frozenset({"eval", "xargs", "find", "parallel", "watch", "script", "expect", "su", "sudo", "doas",
                                   "ssh", "at", "batch", "awk", "gawk", "mawk", "nawk", "sed", "gsed", "busybox", "make",
                                   "gmake", "vi", "vim", "nvim", "ex", "emacs", "tclsh", "wish", "timeout", "gtimeout",
                                   "nice", "setsid", "stdbuf", "flock", "ionice", "chroot", "caffeinate", "unbuffer",
                                   "nohup", "time", "exec", "command", "builtin", "env", "chronic", "strace", "dtruss"})
# Shells and interpreters run a tmux word only as inline code (sh -c, bash -lc,
# python3 -c, perl -e, node --eval, php -r, osascript -e, ...). Their other
# arguments are a script file and its data, such as a message that mentions
# tmux. A script file, or code that assembles the name at run time, is not
# visible to any command classifier; see the peers limits in the reference.
TMUX_SHELL_RE = re.compile(r"\A(?:sh|bash|zsh|dash|ksh|mksh|fish|csh|tcsh)\Z")
TMUX_INTERPRETER_RE = re.compile(r"\A(?:python|perl|ruby|node|nodejs|php|lua|luajit|osascript|Rscript|pwsh|deno|bun)[0-9.]*\Z")
TMUX_INLINE_CODE_OPTIONS = frozenset({"-c", "-e", "-E", "-r", "-p", "--eval", "--print", "--command", "-Command"})
# Options of a shell or interpreter that take the next word as their value.
TMUX_VALUE_OPTIONS_BY_KIND = {
    "shell": frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}),
    "interpreter": frozenset({"-W", "-X", "-I", "-M", "--require", "-R", "--import", "--loader", "--env-file"}),
}
TMUX_WORD_RE = re.compile(r"(?<![A-Za-z0-9_.-])tmux(?![A-Za-z0-9_.-])")


def tmux_indirect(argv: List[str]):
    """True when ARGV runs a tmux word through another program, "stdin" when
    ARGV is a shell or interpreter that reads its code from standard input
    (no script file and no inline code), False otherwise."""
    if not argv:
        return False
    name = Path(argv[0]).name
    words = argv[1:]
    if name in TMUX_INDIRECT_RUNNERS:
        return any(TMUX_WORD_RE.search(word) for word in words)
    if name == "git":
        # git -c alias.x='!tmux ...', core.pager, core.editor, ... run a shell.
        values = [words[i + 1] for i, word in enumerate(words[:-1]) if word == "-c"]
        values += [word[2:] for word in words if word.startswith("-c") and len(word) > 2]
        return any(TMUX_WORD_RE.search(value) for value in values)
    shell = TMUX_SHELL_RE.fullmatch(name) is not None
    if shell or TMUX_INTERPRETER_RE.fullmatch(name):
        # Fail closed first: an inline-code option anywhere, followed by a
        # tmux word, is tmux, however the options before it parse.
        for index, word in enumerate(words):
            if word in TMUX_INLINE_CODE_OPTIONS or (shell and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", word) is not None):
                if any(TMUX_WORD_RE.search(rest) for rest in words[index + 1:]):
                    return True
        valued = TMUX_VALUE_OPTIONS_BY_KIND["shell" if shell else "interpreter"]
        index = 0
        while index < len(words):
            word = words[index]
            inline = word in TMUX_INLINE_CODE_OPTIONS or (shell and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", word) is not None)
            if inline:
                return any(TMUX_WORD_RE.search(rest) for rest in words[index + 1:])
            if word in valued:
                index += 2
                continue
            if word == "-" or word == "-s" or word == "--":
                return "stdin"
            if word == "-m" and not shell:
                return False  # python -m MODULE: a module file, like a script
            if not word.startswith(("-", "+")):
                return False  # a script file and its arguments
            index += 1
        return "stdin"
    return False


def tmux_read_only(argv: List[str]) -> bool:
    """True when this tmux argv is exactly one read command (or a bare -V).
    tmux's own leading options are skipped: -L/-S/-f/-c/-T take a value,
    -2 -u -v -N -l -C -D do not."""
    # tmux ends a command at any argument ending in an unescaped `;`, and a
    # format `#(cmd)` runs cmd through the server; shell spellings (`$'..'`,
    # `$(..)`, backticks, backslashes) can build either. Read verbs need none.
    if any(char in word for word in argv[1:] for char in (";", "$", "\\", "`")) or any("#(" in word for word in argv[1:]):
        return False
    # A format modifier (#{E:..}, #{T:..}, #{S:..}, #{s/../..:..}, ...) can
    # expand text a format did not spell out, such as an option holding #(..).
    # Read verbs need plain #{name} and #{?cond,a,b} only.
    if any(TMUX_FORMAT_MODIFIER_RE.search(word) for word in argv[1:]):
        return False
    index = 1
    while index < len(argv) and argv[index].startswith("-") and len(argv[index]) > 1:
        option = argv[index]
        if option == "-V":
            return index == len(argv) - 1
        if option[1] in TMUX_VALUE_OPTIONS:
            index += 1 if len(option) > 2 else 2
        elif all(char in TMUX_FLAG_OPTIONS for char in option[1:]):
            index += 1
        else:
            return False
    return index < len(argv) and argv[index] in TMUX_READ_COMMANDS


def peers_tmux(ctx: Context, command: str, tokens: List[str]) -> None:
    """Raw tmux in a peers orchestrator: read verbs only, never a `\\;` chain
    (the shell hands tmux a second command that no segment shows)."""
    for part in segments(tokens):
        argv = unwrap_prefixes(part)
        found = tmux_indirect(argv)
        # A shell or interpreter that reads its code from a pipe, a here-string
        # or a here-document runs whatever text the command carries.
        if found is True or (found == "stdin" and TMUX_WORD_RE.search(command)):
            raise PolicyFailure("orchestrator.tmux", "tmux run through %s is outside the read-only tmux grammar" % Path(argv[0]).name)
    tmux_segments = [part for part in segments(tokens) if command_basename(part) == "tmux"]
    if not tmux_segments:
        return
    if TMUX_CHAIN_RE.search(command):
        raise PolicyFailure("orchestrator.tmux", "a tmux command chain (\\;) is outside the read-only tmux grammar")
    for part in tmux_segments:
        if not tmux_read_only(unwrap_prefixes(part)):
            raise PolicyFailure("orchestrator.tmux", "an orchestrator runs only read-only tmux verbs (list-*, display-message, capture-pane, show-*, has-session)")


PEER_FILE_COMMANDS = {
    "chgrp", "chmod", "chown", "cp", "dd", "install", "ln", "mkdir", "mv", "rm", "rmdir",
    "rsync", "tee", "touch", "truncate", "unlink",
}
PEER_BRACE_LIST = re.compile(r"([^{}]*)\{([^{}]*,[^{}]*)\}([^{}]*)")


def peer_dynamic_invocation(argv: List[str]) -> bool:
    """An expanded program or action flag cannot establish a read-only command."""
    if not argv or not any("$" in word for word in argv):
        return False
    if "$" in argv[0]:
        return True
    program = Path(argv[0]).name
    if program == "sort":
        fields = argv_fields(argv, peer_paths=True)
    elif program == "find":
        # Common predicates consume their next argument as data even if it
        # begins with a dash. An unquoted expansion can add a separate action.
        fields = []
        data = False
        for word in argv[1:]:
            fields.append(("data" if data else "candidate", word))
            data = not data and word in {"-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-type"}
    else:
        return False
    for kind, word in fields:
        if kind == "literal" or "$" not in word:
            continue
        if "$" in word.replace(PEER_QUOTED + "$", ""):
            return True
        if kind != "data" and word.startswith(("-", PEER_QUOTED + "$")):
            return True
    return False


def peer_glob_paths(word: str, base: Path, roots: tuple, *, exact: bool = False) -> Iterable[Tuple[Path, bool]]:
    """Resolve filename patterns without running a shell. Include missing
    protected paths and existing symlink matches. The bool marks a match that
    requires implicit dotfile matching, a shell option the hook cannot attest."""
    parts = Path(word).parts
    first = next(i for i, part in enumerate(parts) if glob.has_magic(part))
    parents = {(canonical(base / peer_filename(str(Path(*parts[:first])))), False)}
    if ".." in parts[first:] or "**" in word or "[[:" in word or (first == 0 and word.startswith("~")):
        raise ValueError("unbounded pattern")
    scanned = 0
    for index, part in enumerate(parts[first:], first):
        if not glob.has_magic(part):
            parents = {(canonical(parent / peer_literal(part)), hidden) for parent, hidden in parents}
            continue
        pattern = PEER_ESCAPE.sub(lambda m: glob.escape(chr(int(m[1], 16))), part)
        folded_pattern = folded_spelling(pattern)
        matches = set()
        for parent, hidden in parents:
            if not exact and any(peer_within(parent, root) for root in roots):
                yield parent, hidden
                continue
            depth = len(parent.parts)
            names = {root.parts[depth] for root in roots if len(root.parts) > depth and peer_within(root, parent)}
            try:
                with os.scandir(parent) as entries:
                    for entry in entries:
                        scanned += 1
                        if scanned > 4096:
                            raise ValueError("pattern scan limit")
                        # All protected names are represented above, including
                        # future files. Only an alias can add another final name.
                        if index < len(parts) - 1 or entry.is_symlink():
                            names.add(entry.name)
            except (FileNotFoundError, NotADirectoryError):
                pass
            for name in names:
                if fnmatch.fnmatchcase(name, pattern) or fnmatch.fnmatchcase(folded_spelling(name), folded_pattern):
                    implicit_dot = name.startswith(".") and not pattern.startswith(".")
                    matches.add((canonical(parent / name), hidden or implicit_dot))
        parents = matches
    yield from parents


def find_starts(argv: List[str]) -> List[str]:
    starts = []
    for word in argv[1:]:
        if word in {"-H", "-L", "-P", "-E", "-X", "-s", "-f", "--"}:
            continue
        if word.startswith("-") or peer_literal(word) in {"(", "!"}:
            break
        starts.append(word)
    return starts or ["."]


def find_input_paths(argv: List[str], action_index: int) -> List[str]:
    # A regular-file-only conjunct cannot supply a protected directory to
    # this action. Later tests do not constrain an action that already ran.
    predicates = [peer_literal(word) for word in argv[1:action_index]]
    if not any(word in {"!", "-not", "-o", "-or", ",", "("} for word in predicates):
        index = 0
        while index < len(predicates):
            word = predicates[index]
            if word in {"-type", "-name", "-iname", "-path", "-ipath", "-maxdepth", "-mindepth"}:
                if word == "-type" and predicates[index + 1:index + 2] == ["f"]:
                    return []
                index += 2
            elif not word.startswith("-") or word in {"-H", "-L", "-P", "-E", "-X", "-s", "-f", "--", "-a", "-and"}:
                index += 1
            else:
                break  # an unreviewed predicate may consume later words as data
    return find_starts(argv)


def destructive_operands(argv: List[str]) -> List[str]:
    """Directory entries the command removes or renames, before shell expansion."""
    name = Path(argv[0]).name
    if name == "find":
        return find_starts(argv) if "-delete" in argv else []
    if name not in {"rm", "mv", "rmdir"}:
        return []
    paths = []
    options = True
    directory = replace = parents = False
    index = 1
    while index < len(argv):
        word = argv[index]
        index += 1
        if options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            if name == "rmdir":
                parents |= word == "--parents" or (not word.startswith("--") and "p" in word)
            if name == "mv":
                if word.startswith("--"):
                    option, equals, _ = word.partition("=")
                    if long_prefix(option, "--target-directory") or long_prefix(option, "--suffix"):
                        directory |= long_prefix(option, "--target-directory")
                        index += not equals
                    replace |= long_prefix(option, "--no-target-directory")
                else:
                    for offset, flag in enumerate(word[1:], 2):
                        if flag in "tS":
                            directory |= flag == "t"
                            index += offset == len(word)
                            break
                        replace |= flag == "T"
        else:
            paths.append(word)
    if parents:
        paths += [str(parent) for word in paths for parent in Path(word).parents if parent != Path(".")]
    # An ordinary mv into an existing directory writes a child of it. -T
    # can replace the directory itself. With -t every positional is a source.
    return paths[:-1] if name == "mv" and not directory and not replace else paths


def pipeline_path_inputs(argv: List[str]) -> List[str]:
    """Visible path arguments that the producer can pass on as text."""
    if not argv:
        return []
    program = Path(argv[0]).name
    if program == "find":
        output = next((i for i, word in enumerate(argv) if word in FIND_ACTIONS or
                       word in {"-print", "-print0", "-printf", "-ls"}), len(argv))
        return find_input_paths(argv, output)
    if program == "printf" and len(argv) > 1:
        literals = re.split(r"(?:\\|\x005c)(?:n|0+)|\n", argv[1])
        return argv[2:] + [word for word in literals if word and "%" not in word]
    if program in {"echo", "ls"}:
        return [word for word in argv[1:] if not word.startswith("-")]
    return []


def feeder_template(argv: List[str], upstream: List[str]) -> tuple:
    """The xargs or GNU parallel command, replacement token and visible inputs."""
    parallel = Path(argv[0]).name == "parallel"
    marker = "{}" if parallel else ""
    index = 1
    short_values = "adEIJLnPRSs" if not parallel else "aIdjlnNPS"
    long_values = {"--arg-file", "--delimiter", "--max-args", "--max-lines", "--max-procs",
                   "--max-chars", "--process-slot-var", "--jobs", "--argfile", "--colsep",
                   "--workdir", "--block", "--joblog", "--halt", "--sshlogin"}
    while index < len(argv):
        option = peer_literal(argv[index])
        index += 1
        if option == "--":
            break
        if option == "-" or not option.startswith("-"):
            index -= 1
            break
        if option.startswith("--"):
            flag, equals, value = option.partition("=")
            if flag == "--replace":
                marker = value if equals else "{}"
            elif flag in long_values and not equals:
                index += 1
        else:
            for offset, flag in enumerate(option[1:], 2):
                if flag == "i" and not parallel:
                    marker = option[offset:] or "{}"
                    break
                if flag not in short_values:
                    continue
                value = option[offset:]
                if not value and index < len(argv):
                    value = peer_literal(argv[index])
                    index += 1
                if flag in {"I", "J"}:
                    marker = value
                break
    action = argv[index:]
    inputs = list(upstream)
    if parallel:
        split = next((i for i, word in enumerate(action) if word in {":::", ":::+", "::::", "::::+"}), len(action))
        if split < len(action):
            inputs = []
            literal_group = False
            for word in action[split:]:
                if word in {":::", ":::+", "::::", "::::+"}:
                    literal_group = word in {":::", ":::+"}
                elif literal_group:
                    inputs.append(word)
            action = action[:split]
        if action and any(char.isspace() for char in action[0]):
            action = parse_shell(peer_literal(action[0]), peer_paths=True) + action[1:]
    return action, marker, inputs


def removal_actions(argv: List[str], upstream: List[str]) -> Iterable[List[str]]:
    """Literal removal templates, including find/feeder substitution positions."""
    name = Path(argv[0]).name
    if name == "find":
        index = 1
        while index < len(argv):
            if argv[index] not in FIND_EXEC_ACTIONS:
                index += 1
                continue
            end = next((i for i in range(index + 1, len(argv)) if peer_literal(argv[i]) in {";", "+"}), len(argv))
            yield from expand_removal_action(argv[index + 1:end], "{}", find_input_paths(argv, index), append=False)
            index = end + 1
    elif name in {"xargs", "parallel"}:
        action, marker, inputs = feeder_template(argv, upstream)
        yield from expand_removal_action(action, marker, inputs, append=not marker or name == "parallel")


def expand_removal_action(action: List[str], marker: str, inputs: List[str], *, append: bool) -> Iterable[List[str]]:
    if not action:
        return
    # Quotes protecting {} in the outer shell have been removed by the time
    # find/xargs/parallel substitute it. Preserve all other quoting.
    if marker:
        escaped = marker.translate(PEER_LITERAL)
        action = [word.replace(escaped, marker) for word in action]
    if marker and any(marker in word for word in action):
        for value in inputs or [marker]:
            yield [word.replace(marker, value) for word in action]
    else:
        yield action + inputs if append else action


def check_project_removal(ctx: Context, argv: List[str], cwd: Path, upstream: Optional[List[str]] = None) -> None:
    while argv and Path(argv[0]).name in INLINE_LAUNCHERS:
        wrapped = parse_wrappers(launcher_command(Path(argv[0]).name, argv))
        cwd = resolve_chdir_hops(wrapped.chdirs, cwd, peer_paths=True)
        argv = wrapped.argv
    if not argv:
        return
    for action in removal_actions(argv, upstream or []):
        wrapped = parse_wrappers(action)
        if wrapped.argv:
            action_cwd = resolve_chdir_hops(wrapped.chdirs, cwd, peer_paths=True)
            for nested in inline_launches(wrapped.argv):
                if Path(nested[0]).name in {"rm", "mv", "rmdir"}:
                    check_project_removal(ctx, nested, action_cwd)
    operands = destructive_operands(argv)
    if not operands:
        return
    protected = (ctx.project_root, canonical(Path.home()))
    for operand in operands:
        alternatives = [operand]
        if "{" in operand and "}" in operand and ("," in operand or ".." in operand):
            match = PEER_BRACE_LIST.fullmatch(operand)
            if not match or match[2].count(",") > 64:
                raise PolicyFailure("shell.project_root", "could not resolve the destructive brace pattern safely")
            alternatives = [match[1] + item + match[3] for item in match[2].split(",")]
        for word in alternatives:
            check_removal_path(word, cwd, protected)


def check_removal_path(word: str, cwd: Path, protected: tuple) -> None:
    if "$" in word:
        literal = peer_literal(word)
        for variable, value in (("HOME", protected[1]), ("PWD", cwd), ("SESSION_WORKSPACE_PROJECT_ROOT", protected[0])):
            match = re.match(r"^\$(?:%s|\{%s\})(?=/|$)" % (variable, variable), literal)
            if match:
                word = str(value) + literal[match.end():]
                break
        else:
            return
    try:
        if glob.has_magic(word):
            paths = [p for p, _ in peer_glob_paths(word, cwd, protected, exact=True)]
        else:
            paths = [canonical(cwd / peer_filename(word))]
    except (OSError, RuntimeError, ValueError):
        raise PolicyFailure("shell.project_root", "could not resolve the destructive path safely")
    if any(peer_within(protected[0], path) or peer_same_path(protected[1], path) for path in paths):
        raise PolicyFailure("shell.project_root", "command could remove or move the project, its ancestor, or the home directory")


def shell_body(argv: List[str]) -> Optional[str]:
    """Literal command text a shell or eval would reparse. No shell is run."""
    name = Path(argv[0]).name
    if name == "eval":
        return " ".join(argv[1:])
    if not TMUX_SHELL_RE.fullmatch(name):
        return None
    index = 1
    while index < len(argv):
        option = argv[index]
        index += 1
        if option in {"-", "--"} or not option.startswith(("-", "+")):
            break
        if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", option) or (name == "fish" and option in {"-C", "--command", "--init-command"}):
            return argv[index] if index < len(argv) else None
        if option in {"-o", "+o", "-O", "+O"} or option in SHELL_VALUE_LONG.get(name, ()):
            index += 1
    return None


def ledger_in_text(text: str, ledger: Path, cwd: Path) -> bool:
    """Look for literal paths in argv or embedded program text, without evaluating either."""
    if "/" not in text and text not in {".", "..", ledger.name}:
        return False
    # Quoted paths may contain spaces. Bare path words stop at program
    # punctuation such as Python's open(...), and at shell operators.
    candidates = [text]
    candidates.extend(match[1] or match[2] or match[3] for match in
                      re.finditer(r"""'([^'\n]+)'|"([^"\n]+)"|([A-Za-z0-9_.~$/{\}+-]+)""", text))
    for value in candidates:
        if "/" not in value and value not in {".", "..", ledger.name}:
            continue
        if value.partition("/")[0] in {"$SESSION_SCHEDULER_HOME", "$" + "{SESSION_SCHEDULER_HOME}"}:
            value = str(ledger.parent / value.partition("/")[2])
        try:
            path = canonical(cwd / Path(value))
        except (OSError, ValueError, RuntimeError):
            continue
        if peer_within(path, canonical(ledger)) or peer_within(path, ledger):
            return True
    return False


def shell_target_tokens(source: str) -> List[str]:
    heredocs: List[str] = []
    lines = command_lines(source, heredocs) if "\n" in source else source
    tokens = iter(parse_shell(lines, peer_paths=True))
    bodies = iter(heredocs)
    result = []
    for word in tokens:
        if word in {"<<", "<<<"}:
            delimiter = next(tokens, "")
            if word == "<<" and delimiter == "-":
                next(tokens, "")
            body = next(bodies, "") if word == "<<" else peer_literal(delimiter)
            result.append(STDIN_TEXT_PREFIX + body)
        else:
            result.append(word)
    return result


def shell_task_ledger(ctx: Context) -> Optional[Path]:
    if ctx.task_ledger is not None:
        return ctx.task_ledger
    if not ctx.peers and ctx.semantic_role == "orchestrator" and ctx.scheduler_root:
        return ctx.scheduler_root / "tasks"
    return None


def cache_reference(word: str, variables: set) -> bool:
    return ("/plugins/cache/" in word or word.endswith("/plugins/cache") or
            any(match[1] in variables for match in PEER_VARIABLE.finditer(word)))


def remember_cache_variables(segment: List[str], variables: set) -> None:
    # Shell loop variables remain assigned after `done`. A later conditional
    # reassignment may not run, so keep a possible cache binding for this call.
    while segment and segment[0].startswith(PEER_KEYWORD) and segment[0] != PEER_KEYWORD + "for":
        segment = segment[1:]
    if segment[:1] == [PEER_KEYWORD + "for"] and segment[2:3] == ["in"]:
        if any(cache_reference(word, variables) for word in segment[3:]):
            variables.add(segment[1])
        return
    declarations = {"export", "readonly", "local", "declare", "typeset", "env"}
    words = segment[1:] if segment and segment[0] in declarations else segment
    for word in words:
        if not ASSIGNMENT_RE.fullmatch(word):
            break
        name, _, value = word.partition("=")
        if cache_reference(value, variables):
            variables.add(name)


def indirect_cache_script(argv: List[str], cwd: Path, variables: set, inline: bool) -> bool:
    # An executable with a slash, or an interpreter's script operand, can
    # be relative to a prior cd or env -C. A plain command name uses PATH.
    program = Path(argv[0]).name
    words = [argv[0]]
    if not inline and (program in {"source", "."} or TMUX_SHELL_RE.fullmatch(program) or interpreter_family(program)):
        script = next((word for word in argv[1:] if not word.startswith("-")), None)
        if script:
            words.append(script)
    for index, word in enumerate(words):
        if cache_reference(word, variables):
            return True
        literal = peer_literal(word)
        if (index or "/" in literal) and "/plugins/cache/" in str(cwd) and not Path(literal).is_absolute():
            if "/plugins/cache/" in str(canonical(cwd / literal)):
                return True
    return False


def literal_pipe_output(argv: List[str], stdin: str) -> str:
    """Visible shell text from common producers. Never run the producer or open a file."""
    if not argv:
        return ""
    program = Path(argv[0]).name
    words = [peer_literal(word) for word in argv[1:]]
    if program == "cat" and words in ([], ["-"]):
        return stdin
    if program == "echo":
        while words and words[0] in {"-n", "-e", "-E"}:
            words.pop(0)
        return " ".join(words)
    if program == "printf" and words:
        if words[0] in {"%s", "%s\\n", "%s\n"}:
            return ("" if words[0] == "%s" else "\n").join(words[1:])
        if len(words) == 1 and "%" not in words[0]:
            return words[0].replace("\\n", "\n")
    return ""


def check_shell_targets(ctx: Context, source: str, base: Path, depth: int = 0,
                        cache_variables: Optional[set] = None) -> None:
    """Check nested launches, destructive operands and ledger names in visible shell source."""
    if depth > 16:
        raise PolicyFailure("bash.parse", "shell commands are nested too deeply")
    tokens = shell_target_tokens(source)
    ledger = shell_task_ledger(ctx)
    variables = set(cache_variables or ())
    # Examine each feeder with its own upstream pipeline. Cwd and the
    # directory stack persist across pipeline and command-list boundaries.
    walk = iter(walk_segments(tokens, base, peer_paths=True))
    for boundary, words in itertools.groupby(tokens, key=lambda word: word in {";", ";;", "&&", "||", "&"}):
        if boundary:
            continue
        group = list(words)
        upstream_ledger = upstream_helper = False
        upstream_paths: List[str] = []
        upstream_source = ""
        for _ in segments(group, peer_paths=True):
            segment, cwd, _ = next(walk)
            remember_cache_variables(segment, variables)
            for word in segment:
                for match in PEER_SUBSTITUTION.finditer(word):
                    sub = peer_substitution_text(match)
                    check_shell_targets(ctx, sub[2:-1] if sub.startswith("$(") else sub[1:-1], cwd, depth + 1, variables)
            while segment and segment[0].startswith(PEER_KEYWORD):
                segment = segment[1:]
            wrapped = parse_wrappers(segment)
            exec_cwd = resolve_chdir_hops(wrapped.chdirs, cwd, peer_paths=True)
            inputs = [word[len(STDIN_TEXT_PREFIX):] if word.startswith(STDIN_TEXT_PREFIX)
                      else peer_literal(word.removeprefix(REDIR_PATH_PREFIX)) for word in segment]
            names_helper = any("/plugins/cache/" in text and ("/scripts/" in text or text.rstrip("/").endswith("/scripts"))
                               for text in inputs)
            find_action = bool(wrapped.argv and Path(wrapped.argv[0]).name == "find" and
                               any(word in FIND_EXEC_ACTIONS for word in wrapped.argv))
            stdin_bodies = [word[len(STDIN_TEXT_PREFIX):] for word in segment if word.startswith(STDIN_TEXT_PREFIX)]
            stdin_paths = [line for body in stdin_bodies for line in body.splitlines() if line]
            stdin_source = stdin_bodies[-1] if stdin_bodies else upstream_source
            check_project_removal(ctx, wrapped.argv, exec_cwd, stdin_paths or upstream_paths)
            for argv in inline_launches(wrapped.argv):
                literal = [peer_literal(word) for word in argv]
                program = Path(literal[0]).name
                inline = executor_inline_code(literal)
                nested = shell_body(literal)
                # Direct helpers already went through the literal invocation
                # grammar. Catch a helper inside code or supplied through
                # stdin to a launcher. Ordinary file reads remain data.
                runner = (program in TMUX_INDIRECT_RUNNERS and program != "find" or
                          program == "tmux" and not tmux_read_only(literal))
                reads_code = program in {"source", "."} or bool(TMUX_SHELL_RE.fullmatch(program)) or bool(interpreter_family(program))
                source_input = "<(" in group and reads_code and (program in {"source", "."} or len(argv) == 1)
                if (indirect_cache_script(argv, exec_cwd, variables, inline) or
                        names_helper and (runner or inline or nested is not None or find_action and (reads_code or program == "{}")) or
                        source_input and any(cache_reference(peer_literal(word), variables) for word in group) or
                        upstream_helper and (inline or program in {"xargs", "parallel"})):
                    raise PolicyFailure("helper.launch", "invoke the installed helper directly as one literal Bash segment")
                if nested is None and program in INLINE_SHELLS and shell_inline_code(program, literal):
                    nested = stdin_source
                if nested:
                    check_shell_targets(ctx, nested, exec_cwd, depth + 1, variables)
                if ledger is None or ctx.semantic_role != "orchestrator":
                    continue
                feeder = program in {"xargs", "parallel"}
                if not (feeder or inline or "|" in group or "|&" in group):
                    continue
                names_ledger = peer_within(exec_cwd, canonical(ledger)) or any(
                    ledger_in_text(text, ledger, exec_cwd) for text in inputs)
                if (inline or feeder) and (names_ledger or upstream_ledger):
                    raise PolicyFailure("orchestrator.state_write", "inline code or an operand feeder names the scheduler task ledger")
                upstream_ledger |= names_ledger
            upstream_helper |= names_helper
            if "|" in group or "|&" in group:
                upstream_paths.extend(pipeline_path_inputs(wrapped.argv))
                upstream_source = literal_pipe_output(wrapped.argv, stdin_source)

    # The outer command's child/state walker sees shell arguments as data.
    # Apply the same operand checks to an actual nested shell program, in
    # that shell's own cwd. A here-document supplied to a reader stays data.
    if depth and ctx.semantic_role == "orchestrator":
        nested_words = parse_shell(command_lines(source) if "\n" in source else source, peer_paths=True)
        if ctx.peers or ctx.task_ledger is not None:
            check_peer_writes(ctx, nested_words, base, state=True)
        if ctx.peers or not ctx.confined_orchestrator:
            check_peer_writes(ctx, nested_words, base, state=False)


def copy_outputs(argv: List[str], cwd: Path) -> Optional[List[str]]:
    """Write operands for ordinary cp. Unreviewed options keep the full operand check."""
    if not argv or Path(argv[0]).name != "cp":
        return None
    sources = []
    options = True
    directory = None
    index = 1
    while index < len(argv):
        word = argv[index]
        index += 1
        if options and word == "--":
            options = False
        elif options and word in {"-t", "--target-directory"} and index < len(argv):
            directory = argv[index]
            index += 1
        elif options and word.startswith("--target-directory="):
            directory = word.partition("=")[2]
        elif options and word.startswith("-t") and len(word) > 2:
            directory = word[2:]
        elif options and word.startswith("-"):
            if not re.fullmatch(r"-[finpv]+", word):
                return None
        else:
            sources.append(word)
    if directory is None and len(sources) < 2:
        return None
    target = sources.pop() if directory is None else directory
    if not target or not sources:
        return None
    # An unquoted expansion can inject options. Retain the conservative
    # grammar when a source could change which operand names the destination.
    if any("$" in word.replace(PEER_QUOTED + "$", "") or
           (options and glob.has_magic(word) and "/" not in word) for word in sources):
        return None
    outputs = [target]
    if not any(ch in target for ch in "$*?[{") and (cwd / peer_filename(target)).is_dir():
        # cp src dir writes dir/basename(src), which can itself be a symlink.
        outputs.extend(str(Path(target) / Path(src).name) for src in sources)
    return outputs


def check_peer_writes(ctx: Context, tokens: List[str], base: Path, *, state: bool,
                      loop_paths: Iterable[str] = ()) -> None:
    if state:
        # When tasks/ is a symlink, protect its target and the store directory
        # that holds the link. Removing the latter would disconnect the ledger.
        roots = tuple({ctx.state_dir, ctx.task_ledger, peers_task_ledger(ctx)} - {None})
    else:
        roots = ctx.child_roots
    if not roots:
        return
    scope = "the engine state directory or the scheduler task ledger" if state else "a child repository"
    floors = (ctx.project_root, canonical(Path.home()))
    ancestors = {p for root in roots for p in root.parents if state and not any(peer_within(floor, p) for floor in floors)}
    protected_vars = set(loop_paths)

    def refusal(reason: str) -> PolicyFailure:
        return PolicyFailure("orchestrator.state_write" if state else "orchestrator.child_write", reason)

    def check(word: str, cwd: Path, file_operand: bool = True) -> None:
        if not word:
            return
        parameter = "$" in word or "`" in word
        if parameter and any(match[1] in protected_vars for match in PEER_VARIABLE.finditer(word)):
            raise refusal("mutating command references %s through loop variable %r" % (scope, peer_literal(word)))
        if parameter and state and not ctx.peers:
            # Expand only roots known to the policy, including the scheduler
            # pin rather than a caller-supplied SESSION_SCHEDULER_HOME.
            first, slash, tail = word.removeprefix("./").partition("/")
            for name, path in (("SESSION_SCHEDULER_HOME", ctx.task_ledger.parent),
                               ("SESSION_WORKSPACE_PROJECT_ROOT", ctx.project_root), ("PWD", cwd), ("HOME", Path.home())):
                if "$" in first and peer_literal(first) in {"$" + name, "${" + name + "}"}:
                    cwd, word = path, "." + slash + tail
                    parameter = "$" in word or "`" in word
                    break
            # Opaque variables outside the ledger keep their existing shell
            # and child classification. A relative destination inside it may
            # still address a record in the current directory.
            if parameter and not any(peer_within(cwd, root) for root in roots) and not ledger_in_text(
                    peer_literal(word), ctx.task_ledger, cwd):
                return
        if parameter and "/" not in word and (not file_operand or (not state and not ctx.peers)):
            return  # a scalar such as a duration, PID or helper message
        braced = "{" in word and "}" in word and ("," in word or ".." in word)
        dynamic = parameter or braced or glob.has_magic(word)
        child_match = False
        try:
            if parameter:
                # Parameter and command substitution can introduce additional
                # operands or parent components, even after a literal prefix.
                raise ValueError("unbounded expansion")
            if braced:
                match = PEER_BRACE_LIST.fullmatch(word)
                if not match or glob.has_magic(word) or match[2].count(",") > 64:
                    raise ValueError("unbounded brace expansion")
                paths = ((canonical(cwd / peer_filename(match[1] + item + match[3])), False)
                         for item in match[2].split(","))
            elif glob.has_magic(word):
                paths = peer_glob_paths(word, cwd, roots + ctx.child_roots if state else roots)
            else:
                raw = cwd / peer_filename(word)
                paths = ((canonical(raw), False),)
                if state and raw.is_symlink():
                    # rm/mv change the directory entry even when its target is elsewhere.
                    paths += ((canonical(raw.parent) / raw.name, False),)
            hidden_hit = visible_child = False
            for path, hidden in paths:
                if any(peer_within(path, root) for root in roots) or any(peer_same_path(path, parent) for parent in ancestors):
                    if not hidden or not state:
                        break
                    hidden_hit = True
                elif state and not hidden and any(peer_within(path, child) for child in ctx.child_roots):
                    visible_child = True
            else:
                if not hidden_hit:
                    return
                child_match = visible_child
        except (OSError, RuntimeError, ValueError):
            dynamic = True
        if child_match:
            raise PolicyFailure("orchestrator.child_write", "mutating pattern %r reaches a child repository" % peer_literal(word))
        if dynamic:
            raise refusal("could not resolve %r safely. Refused because it may reach %s" % (peer_literal(word), scope))
        raise refusal("mutating command references %s through %r" % (scope, peer_literal(word)))

    for segment, cwd, _ in walk_segments(tokens, base, peer_paths=True):
        # The shell evaluates substitutions before starting the outer command,
        # including before an env -C wrapper changes its working directory.
        for word in segment:
            for match in PEER_SUBSTITUTION.finditer(word):
                source = peer_substitution_text(match)
                inner = source[2:-1] if source.startswith("$(") else source[1:-1]
                if "\n" in inner:
                    inner = command_lines(inner)
                check_peer_writes(ctx, parse_shell(inner, peer_paths=True), cwd, state=state, loop_paths=protected_vars)
        # A condition can read the ledger. Classify its actual command, but
        # never treat a conditional chdir as an unconditional cwd transition.
        body = segment
        while body and body[0].startswith(PEER_KEYWORD) and body[0] != PEER_KEYWORD + "for":
            body = body[1:]
        if body is not segment and command_basename(body) not in CD_COMMANDS | {"popd"}:
            segment = body
        wrapped = parse_wrappers(segment)
        argv = wrapped.argv
        literal_argv = [peer_literal(word) for word in argv]
        # The shell reads a for-list and executes its body in later segments.
        # Substitutions above and redirects below still have their own effects.
        for_list = (argv[:1] == [PEER_KEYWORD + "for"] and len(argv) >= 2 and
                    re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", argv[1]) and (len(argv) == 2 or argv[2] == "in"))
        if for_list:
            # The loop leaves its last value in the shell after done. Keep
            # this binding across later segments, which may run conditionally.
            try:
                for item in argv[3:]:
                    check(item, cwd, file_operand=False)
            except PolicyFailure:
                protected_vars.add(argv[1])
        test_only = argv[:1] == ["test"] or (argv[:1] == ["["] and argv[-1:] == ["]"])
        writes_argv = not (test_only or for_list) and (peer_dynamic_invocation(argv) or segment_mutates(literal_argv))
        if not writes_argv and REDIR_WRITE_MARK not in segment:
            continue
        exec_cwd = resolve_chdir_hops(wrapped.chdirs, cwd, peer_paths=True)
        destinations = copy_outputs(argv, exec_cwd) if writes_argv else None
        # A non-peer ledger may be the cwd for a read or a copy out. The
        # explicit destinations below decide both of those cases.
        if (not state or ctx.peers or (writes_argv and destinations is None)) and any(
                peer_within(exec_cwd, root) for root in roots):
            raise refusal("mutating command runs inside %s at %s" % (scope, exec_cwd))
        # The shell opens redirection targets before an env -C hop. Only
        # write redirects carry the mark immediately after their path.
        for path, mark in zip(segment, segment[1:]):
            if mark == REDIR_WRITE_MARK and path.startswith(REDIR_PATH_PREFIX):
                check(path[len(REDIR_PATH_PREFIX):], cwd)
        if not writes_argv:
            continue
        for value in parse_wrappers([word for word in segment if not word.startswith(REDIR_PATH_PREFIX)]).values:
            check(value, cwd, file_operand=False)
        if argv and ("/" in peer_literal(argv[0]) or "$" in argv[0]):
            check(argv[0], exec_cwd, file_operand="/" in peer_literal(argv[0]))
        if destinations is not None:
            for dest in destinations:
                check(dest, exec_cwd)
            continue
        if argv and Path(argv[0]).name == "git":
            for directory in git_globals(argv)[3]:
                check(directory, exec_cwd)
                exec_cwd = canonical(exec_cwd / peer_filename(directory)) if directory else exec_cwd
        files = bool(argv) and Path(argv[0]).name in PEER_FILE_COMMANDS
        for kind, value in argv_fields(argv, peer_paths=True):
            if kind == "literal":
                check(value, exec_cwd)
            elif kind == "candidate":
                operand = path_operand_value(value)
                if not operand.startswith("-"):
                    check(operand, exec_cwd, file_operand=files)


def peers_task_ledger(ctx: Context) -> Optional[Path]:
    """The scheduler's task files: a task's assigner is its owner, so under
    peers only the scheduler helpers write them, never an orchestrator. The
    directory comes from the store the validated plan pins (ctx.task_ledger),
    never from a grant, a running worker or an inherited store path."""
    ledger = getattr(ctx, "task_ledger", None)
    return canonical(ledger) if ledger is not None else None


def workspace_read(ctx: Context, script: str, args: List[str]) -> None:
    if script == "workspace-plan.sh":
        workspace_args(ctx, script, args, ("--json", "--running"))
    elif script == "workspace-status.sh":
        workspace_args(ctx, script, args, ("--json",), pane_flags=("--json",))
    else:
        workspace_args(ctx, script, args, ("--json",))


def harness_status_args(ctx: Context, script: str, args: List[str]) -> None:
    workspace_args(ctx, script, args, ("--json", "--probe"))


# Single-service lifecycle (`--pane`) is an orchestrator form: start admits
# only --no-attach and --config beside it; stop requires --confirmed and admits
# nothing else. The HELPERS table already keeps both scripts orchestrator-only.
def workspace_start(ctx: Context, script: str, args: List[str]) -> None:
    if ctx.peers and "--checkout" in args:
        peers_start_checkout(ctx, script, args)
        return
    workspace_args(ctx, script, args, ("--no-agents", "--no-services", "--no-attach", "--adopt", "--confirmed"),
                   pane_flags=("--no-attach",))


def workspace_stop(ctx: Context, script: str, args: List[str]) -> None:
    if ctx.peers and "--worker" in args:
        peers_stop_worker(ctx, script, args)
        return
    workspace_args(ctx, script, args, ("--no-save", "--confirmed", "--all"),
                   pane_flags=("--confirmed",), pane_requires=("--confirmed",))


def workspace_restart(ctx: Context, script: str, args: List[str]) -> None:
    workspace_args(ctx, script, args, ("--no-save", "--no-agents", "--no-services", "--no-attach"))


def workspace_reconcile(ctx: Context, script: str, args: List[str]) -> None:
    workspace_args(ctx, script, args, ("--apply", "--adopt", "--confirmed"))


def workspace_install(ctx: Context, script: str, args: List[str]) -> None:
    workspace_args(ctx, script, args, ("--dry-run",), allow_target=False, value_flags=("--target",))


WORKER_LABEL_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{0,23}\Z")
ENVIRONMENT_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9-]*\Z")


def workspace_label(ctx: Context, script: str, args: List[str]) -> None:
    """label ENVIRONMENT [LABEL | --clear] [--json] [--config PATH]: an
    orchestrator names its environment's workers; the engine builds the
    names. An environment coordinator labels only its own environment."""
    remaining = list(args)
    positionals: List[str] = []
    seen: List[str] = []
    while remaining:
        arg = remaining.pop(0)
        if arg in {"--clear", "--json"} and arg not in seen:
            seen.append(arg)
            continue
        if arg == "--config":
            if not remaining:
                raise PolicyFailure("helper.argv", "%s --config requires a path" % script)
            path = candidate_path(remaining.pop(0), ctx.pane_cwd)
            if path is None or path != ctx.config_path:
                raise PolicyFailure("helper.argv", "%s --config must name this workspace's config" % script)
            continue
        if not arg.startswith("-") and len(positionals) < 2:
            positionals.append(arg)
            continue
        raise PolicyFailure("helper.argv", "%s argument is outside its reviewed grammar: %s" % (script, arg))
    if not positionals or not ENVIRONMENT_ID_RE.fullmatch(positionals[0]):
        raise PolicyFailure("helper.argv", "%s requires a literal environment id" % script)
    if len(positionals) == 2 and ("--clear" in seen or not WORKER_LABEL_RE.fullmatch(positionals[1])):
        raise PolicyFailure("helper.argv", "%s LABEL is 1-24 characters of a-z, 0-9 and -, and excludes --clear" % script)
    environment_lifecycle_scope(ctx, script, [positionals[0]])


def workspace_browser_config(ctx: Context, script: str, args: List[str]) -> None:
    workspace_args(ctx, script, args, ("--apply", "--json"), allow_target=False, value_flags=("--provider", "--browser"))


def environment_command(ctx: Context, script: str, args: List[str]) -> None:
    if not args or args[0] not in {"plan", "status", "start", "stop", "restart", "reconcile"}:
        raise PolicyFailure("helper.argv", "environment helper requires a lifecycle verb")
    if args[0] not in {"plan", "status"} and ctx.semantic_role != "orchestrator":
        raise PolicyFailure("coordination.write", "only coordinators manage environments")
    rest = args[1:]
    if rest.count("--environment") != 1:
        raise PolicyFailure("helper.argv", "exactly one --environment is required")
    i = rest.index("--environment")
    if i + 1 >= len(rest) or not LABEL_RE.fullmatch(rest[i+1]):
        raise PolicyFailure("helper.argv", "environment requires a literal id")
    if ctx.environment and rest[i+1] != ctx.environment:
        raise PolicyFailure("routing.scope", "environment selector escapes this coordinator scope")
    orchestrator_self_stop_environment(ctx, args)
    workspace_args(ctx, script, rest, ("--services", "--development", "--json", "--confirmed", "--no-save", "--no-agents", "--no-services", "--no-attach", "--apply"), allow_target=False, value_flags=("--environment",))


def workspace_dispatcher(ctx: Context, script: str, args: List[str]) -> None:
    if "--environment" in args:
        environment_command(ctx, script, args)
        return
    if args == ["--contract"]:
        return
    if not args or args[0] not in WORKSPACE_VERB_SCRIPT:
        raise PolicyFailure("helper.argv", "workspace.sh requires a reviewed verb")
    target = WORKSPACE_VERB_SCRIPT[args[0]]
    validate_helper(ctx, "session-workspace", target, args[1:])


UUID_RE = re.compile(r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z")


def sessions_filter(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) > 1 or (args and args[0] != "all" and candidate_path(args[0], ctx.pane_cwd) is None and not LABEL_RE.fullmatch(args[0])):
        raise PolicyFailure("helper.argv", "%s accepts at most one literal project path, name, or all" % script)


def codex_session_list(ctx: Context, script: str, args: List[str]) -> None:
    states = {"--archived", "--archived-only"}
    # Keep the optional project operand first, as required by the CLI parser.
    positional = args[:1] if args and not args[0].startswith("-") else []
    flags = args[len(positional):]
    if (len(flags) != len(set(flags)) or set(flags) - (states | {"--json"})
            or states.issubset(flags) or (positional and not positional[0].strip())):
        raise PolicyFailure("helper.argv", "use an optional project, one archive scope and optional --json")
    sessions_filter(ctx, script, positional)


def session_selection(ctx: Context, script: str, args: List[str]) -> None:
    # The preview passes one literal target to the internal lookup. No bulk options.
    if len(args) > 1 or (args and args[0] in ("--all", "--confirmed", "--plan")):
        raise PolicyFailure("helper.argv", "prepare-delete.sh accepts one optional session name or ID")


def codex_session_bulk(ctx: Context, script: str, args: List[str]) -> None:
    if args != ["--plan"]:
        session_bulk(ctx, script, args)


def session_bulk(ctx: Context, script: str, args: List[str]) -> None:
    if args != ["--confirmed"]:
        raise PolicyFailure("helper.argv", "bulk deletion requires --confirmed for the current project")


def session_delete(ctx: Context, script: str, args: List[str]) -> None:
    if len(args) != 2 or not UUID_RE.fullmatch(args[0]) or args[1] != "--confirmed":
        raise PolicyFailure("helper.argv", "delete-session.sh requires <session-uuid> --confirmed")


# Helper table: basename -> (allowed roles, exact argv grammar). Roles:
# o=orchestrator e=executor r=reviewer. EVERY entry carries a reviewed
# grammar -- there is no grammar-less pass for any role. A helper absent from
# this table (internal helpers, unknown basenames)
# is denied for every role. Both providers' basenames are listed where the
# Claude and Codex trees name the same helper differently.
HELPERS = {
    "session-chat": {
        "send-message.sh": ("oer", chat_send),
        "dispatch-to-session.sh": ("oer", chat_dispatch),
        "get-my-name.sh": ("oer", no_args),
        "list-panes.sh": ("oer", list_panes),
        "pane-health.sh": ("oer", pane_health),
        "check-replies.sh": ("oer", check_replies),
        "messages-list.sh": ("oer", messages_list),
        "list-messages.sh": ("oer", messages_list),
        "message-search.sh": ("oer", message_search),
        "messages-clean.sh": ("o", messages_clean),
        "clean-messages.sh": ("o", messages_clean),
    },
    "session-scheduler": {
        "task-status.sh": ("oer", task_status),
        "task-board.sh": ("oer", no_args),
        "scheduler-doctor.sh": ("oer", no_args),
        "task-new.sh": ("o", task_new),
        "task-assign.sh": ("o", task_assign),
        "task-contract.sh": ("oer", task_contract),
        "tasks-clean.sh": ("o", tasks_clean),
        "task-review.sh": ("e", task_transition(note_required=True)),
        "task-done.sh": ("er", task_transition(note_required=False, note_file=True)),
        "task-block.sh": ("er", task_transition(note_required=True, note_file=True)),
    },
    "knowledge": {
        "list-contexts.sh": ("oer", no_args),
        "load-context.sh": ("oer", one_label),
        "diff-context.sh": ("oer", diff_context),
        "save-context.sh": ("oer", save_context),
        "memory-search.sh": ("oer", memory_search),
        "find-knowledge.sh": ("oer", find_knowledge),
        "memory-backlinks.sh": ("oer", memory_backlinks),
        "doctor.sh": ("oer", knowledge_doctor),
        "memory-lint.sh": ("oer", memory_lint),
        "check-freshness.sh": ("oer", docs_validator),
        "validate-links.sh": ("oer", docs_validator),
        "check-todos.sh": ("oer", docs_validator),
        "memory-remember.sh": ("oe", memory_remember),
        "memory-auto-capture.sh": ("oe", memory_auto_capture),
        "memory-write.sh": ("o", memory_write),
        "memory-index.sh": ("o", store_only),
        "init.sh": ("o", knowledge_init),
        "remove-context.sh": ("o", remove_context),
        "docs-write.sh": ("o", docs_write),
    },
    "session-workspace": {
        "pr-status.sh": ("o", pr_status),
        "workspace-plan.sh": ("oer", workspace_read),
        "workspace-status.sh": ("oer", workspace_read),
        "workspace-doctor.sh": ("oer", workspace_read),
        "harness-status.sh": ("oer", harness_status_args),
        "harness-doctor.sh": ("oer", workspace_read),
        "validate-config.sh": ("oer", workspace_read),
        "workspace.sh": ("oer", workspace_dispatcher),
        "workspace-environment.sh": ("oer", environment_command),
        "workspace-start.sh": ("o", workspace_start),
        "workspace-stop.sh": ("o", workspace_stop),
        "workspace-restart.sh": ("o", workspace_restart),
        "workspace-reconcile.sh": ("o", workspace_reconcile),
        "workspace-install.sh": ("o", workspace_install),
        "workspace-browser-config.sh": ("o", workspace_browser_config),
        "workspace-label.sh": ("o", workspace_label),
        "workspace-show.sh": ("o", workspace_show_hide),
        "workspace-hide.sh": ("o", workspace_show_hide),
    },
    "session-manager": {
        "list-sessions.sh": ("o", sessions_filter),
        "prepare-delete.sh": ("o", session_selection),
        "delete-session.sh": ("o", session_delete),
        "delete-all-sessions.sh": ("o", session_bulk),
    },
}
ROLE_LETTER = {"orchestrator": "o", "executor": "e", "reviewer": "r"}
INTERPRETER_NAMES = {"bash", "sh", "zsh", "dash", "ksh", "python3", "python", "perl", "source", "."}
WRAPPER_NAMES = {"env", "command", "builtin", "exec", "nohup", "time"}


def is_helper_attempt(tokens: List[str]) -> bool:
    """True when any segment EXECUTES something under a plugin cache (directly,
    through an interpreter, or behind a reviewed wrapper prefix). A cache path
    in an operand position (e.g. `cat <cache>/README.md`) is a read, not an
    attempt."""
    for segment in segments(tokens):
        argv = parse_wrappers(segment).argv
        if not argv:
            continue
        if "/plugins/cache/" in argv[0]:
            return True
        if Path(argv[0]).name in INTERPRETER_NAMES and len(argv) > 1 and "/plugins/cache/" in argv[1]:
            return True
    return False


def helper_invocation(ctx: Context, tokens: List[str], raw: str) -> Optional[Tuple[str, str, List[str], str]]:
    """If the command is (or pretends to be) an installed-helper invocation,
    validate it as ONE literal `bash <selected script> args...` segment and
    return (plugin, script, args, provider). Returns None when no cache script is
    executed at all. Raises PolicyFailure on any malformed attempt."""
    if not is_helper_attempt(tokens):
        lines = parse_shell(command_lines(raw)) if "\n" in raw else tokens
        if lines is not tokens and is_helper_attempt(lines):
            raise PolicyFailure("helper.segment", "installed helpers require one literal, uncomposed Bash segment")
        return None
    if any(is_control(token) for token in tokens) or has_unquoted_expansion(raw):
        raise PolicyFailure("helper.segment", "installed helpers require one literal, uncomposed Bash segment")
    if len(tokens) < 2 or tokens[0] != "bash" or "/plugins/cache/" not in tokens[1]:
        raise PolicyFailure("helper.launch", "installed helpers require literal `bash` followed by one canonical script path")
    provider, plugin, script_name = trusted_script(ctx, tokens[1])
    _note_parsed_helper(plugin, script_name)
    args = tokens[2:]
    if any("\n" in arg or "\r" in arg or "\x00" in arg for arg in args):
        raise PolicyFailure("helper.argv", "helper arguments must be single-line literal argv")
    # The "/plugins/cache/" substring check runs in validate_helper, after the
    # helper's grammar has classified which argv indices are inert free text.
    return plugin, script_name, args, provider


def peers_task_file(ctx: Context, task_id: str) -> dict:
    """The task file of a peers scheduler operation, under the usual file
    safety checks (inside the scheduler root, no symlink, single link)."""
    if not LABEL_RE.fullmatch(task_id) or ctx.scheduler_root is None:
        raise PolicyFailure("task.scope", "a peers task operation requires a valid id and the configured scheduler grant")
    task = ctx.scheduler_root / "tasks" / (task_id + ".json")
    try:
        if not within(canonical(task), ctx.scheduler_root) or task.is_symlink() or task.stat().st_nlink != 1:
            raise ValueError("unsafe task")
        return task_object(json.loads(task.read_text()))
    except (OSError, ValueError, TypeError, AttributeError):
        raise PolicyFailure("task.scope", "task file is missing or unsafe")


def peers_task_scope(ctx: Context, script: str, args: List[str]) -> None:
    """Scheduler scope by owner. No environment tag is required; the task's
    assigner is the owner. task-assign needs the caller to be that assigner; a
    worker's transition needs its owner as assigner and its own name as the
    task's assignee or reviewer, with a reviewer that is not the assignee."""
    if script == "task-assign.sh" and ctx.semantic_role == "orchestrator":
        data = peers_task_file(ctx, args[1] if len(args) > 1 else "")
        if data.get("assigner") != ctx.pane_name:
            raise PolicyFailure("task.scope", "task belongs to another orchestrator (assigner %s)" % data.get("assigner"))
    elif script in {"task-review.sh", "task-done.sh", "task-block.sh"} and ctx.semantic_role in WORKER_ROLES:
        data = peers_task_file(ctx, args[0] if args else "")
        if data.get("assigner") != ctx.owner:
            raise PolicyFailure("task.scope", "task belongs to another orchestrator, not this worker's owner %s" % ctx.owner)
        if ctx.pane_name not in (data.get("assignee"), data.get("reviewer")):
            raise PolicyFailure("task.scope", "task does not name this pane as assignee or reviewer")
        if data.get("reviewer") and data.get("reviewer") == data.get("assignee"):
            raise PolicyFailure("task.scope", "task names one pane as both assignee and reviewer")


def scoped_task(ctx: Context, script: str, args: List[str]) -> None:
    if getattr(ctx, "peers", False):
        peers_task_scope(ctx, script, args)
        return
    expected = getattr(ctx, "task_tag", "") or ctx.environment or "root"
    if script == "task-new.sh":
        fields = [args[i+1] for i, a in enumerate(args[:-1]) if a == "--meta" and args[i+1].startswith("environment=")]
        if fields != ["environment=" + expected]:
            raise PolicyFailure("task.scope", "scoped task creation requires exactly one --meta environment=" + expected)
        return
    indices = {"task-assign.sh": 1, "task-done.sh": 0, "task-block.sh": 0, "task-review.sh": 0}
    if script not in indices:
        return
    index = indices[script]
    if len(args) <= index or not LABEL_RE.fullmatch(args[index]) or ctx.scheduler_root is None:
        raise PolicyFailure("task.scope", "scoped task requires a valid id and configured scheduler grant")
    task = ctx.scheduler_root / "tasks" / (args[index] + ".json")
    try:
        if not within(canonical(task), ctx.scheduler_root) or task.is_symlink() or task.stat().st_nlink != 1:
            raise ValueError("unsafe task")
        data = task_object(json.loads(task.read_text()))
        if data.get("meta", {}).get("environment") != expected:
            raise ValueError("foreign task")
        allowed_assignees = ctx.executor_panes | ctx.reviewer_panes
        if data.get("assignee") and data["assignee"] not in allowed_assignees:
            raise ValueError("foreign assignee")
        if data.get("reviewer") and data["reviewer"] not in ctx.reviewer_panes:
            raise ValueError("foreign reviewer")
        if data.get("assigner") and data["assigner"] != ctx.orchestrator_pane:
            raise ValueError("foreign assigner")
    except (OSError, ValueError, TypeError, AttributeError):
        raise PolicyFailure("task.scope", "task does not belong to this environment")


def validate_helper(ctx: Context, plugin: str, script: str, args: List[str], provider: str = "") -> None:
    table = HELPERS.get(plugin)
    if not table or script not in table:
        raise PolicyFailure("helper.allowlist", "helper has no reviewed strict-v1 grammar: %s/%s" % (plugin, script))
    roles, grammar = table[script]
    if ROLE_LETTER[ctx.semantic_role] not in roles:
        raise PolicyFailure("coordination.write", "%s is not a %s operation in strict-v1" % (script, ctx.semantic_role))
    if ctx.scoped and plugin == "session-scheduler":
        scoped_task(ctx, script, args)

    if plugin == "session-workspace":
        orchestrator_self_stop(ctx, script, args)
        peers_lifecycle(ctx, script, args)
        environment_lifecycle_scope(ctx, script, args)
    if ctx.environment and (plugin, script) in {("session-scheduler", "tasks-clean.sh"), ("session-chat", "messages-clean.sh"), ("session-chat", "clean-messages.sh"), ("session-manager", "delete-all-sessions.sh"), ("session-manager", "delete-session.sh")}:
        raise PolicyFailure("routing.scope", "shared-store cleanup belongs to root coordinator")
    if plugin == "session-manager":
        if script == "prepare-delete.sh" and provider != "codex":
            raise PolicyFailure("helper.allowlist", "only Codex supplies the deletion preview")
        if provider == "codex" and script == "list-sessions.sh":
            grammar = codex_session_list
        if provider == "codex" and script == "delete-all-sessions.sh":
            grammar = codex_session_bulk
    inert = grammar(ctx, script, args)
    # H4: no argument may name another installed script, except argv indices
    # the helper's own VALIDATED grammar returned as inert free text (a task
    # note, a chat message body). Nothing else is exempt: not flags or their
    # values, not prompt-file or --note-file operands, not path operands, and
    # not helpers whose grammar returns no free-text indices. The newline/CR/
    # NUL refusal in helper_invocation has already covered every argument.
    exempt = inert if isinstance(inert, (set, frozenset)) else frozenset()
    for index, arg in enumerate(args):
        if index not in exempt and "/plugins/cache/" in arg:
            raise PolicyFailure("helper.argv", "helper arguments must not name another installed script")


# ---------------------------------------------------------------------------
# Role rules
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Reviewer exact read forms (0.12.11)
# ---------------------------------------------------------------------------
# A reviewer's shell, outside trusted helpers, runs only the exact forms
# listed below. Per-tool option parsing kept producing bypasses (zsh glob
# operators, BSD `cat x --`, optional attached values, git falling back to
# --no-index, sed/jq/python scripts that read other files), so the reviewer
# floor no longer models what a tool might accept. It accepts only:
#
#   words     a plain word (letters, digits and `_ . / : , + = @ % -`, not
#             starting with `=`), or exactly one single-quoted run with nothing
#             attached. No double quotes, backslashes, `$`, backticks, globs,
#             `^`/`~`/`#`/`!` outside quotes, redirection, grouping or control
#             characters (newlines and tabs included).
#   operators `|`, `||`, `&&` and `;` between non-empty segments. Every
#             segment is judged on its own against the same cwd.
#   prefix    assignments only to LC_*, LANG, LANGUAGE, TZ, NO_COLOR,
#             FORCE_COLOR, TERM, COLUMNS and LINES, with a value of plain
#             characters and no `/`.
#   program   a bare, unquoted name from EXACT_FORMS (git: EXACT_GIT).
#   options   whole words exactly as listed: no clusters unless the cluster
#             itself is listed, no attached values, no abbreviations. A
#             value-taking option takes the next word, which never starts with
#             `-`. Options come before operands; `--` may follow them (git:
#             after the revisions); a bare `-` and any later dash word are
#             refused.
#   operands  every path operand resolves (symlinks included) inside the pane
#             checkout or a granted read root; diff operands are regular files;
#             git revision words are checked as paths too.
#
# Anything not listed is refused. The table is part of the immutable floor:
# workspace.json cannot add to it.

EXACT_PLAIN_RE = re.compile(r"\A[A-Za-z0-9_./:,+=@%-]+\Z")
EXACT_OPERATOR_CHARS = frozenset(";&|()<>")
# A git sort key (git tag --sort=-creatordate): the one value kind that may start with -.
EXACT_SORTKEY_RE = re.compile(r"\A-?[a-z][a-z:()-]*\Z")
EXACT_ASSIGNMENT_RE = re.compile(r"\A(?:LC_[A-Z]+|LANG|LANGUAGE|TZ|NO_COLOR|FORCE_COLOR|TERM|COLUMNS|LINES)=[A-Za-z0-9_.,:@+%-]*\Z")
EXACT_NUM_RE = re.compile(r"\A\+?[0-9]{1,9}\Z")
EXACT_SED_SCRIPT_RE = re.compile(r"\A(?:[1-9][0-9]{0,8}(?:,(?:[1-9][0-9]{0,8}|\$))?|\$)p\Z")
GIT_REMOTE_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]*\Z")
GIT_CONFIG_KEY_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9-]*(?:\.[^\s=]+)?\.[A-Za-z][A-Za-z0-9-]*\Z")


def _flags(text: str) -> frozenset:
    return frozenset(text.split())


# program: (flags, value options {option: kind}, operand kind, (min, max) operands)
# Value kinds: "num" (digits, optional +), "text" (data), "enum:a,b".
# Operand kinds: "paths" (checked paths), "text" (data), "none",
# "pattern_paths" (grep/rg: the first operand is the pattern unless -e is
# given), "diff" (two regular files), "date" (+FORMAT only), "find", "sed".
# Only options whose value is required on BOTH GNU and BSD are value options.
# `--context[=num]` takes an optional attached value on both, so it is a flag
# and the next word is the pattern; short -C takes the next word on both
# (getopt "C:" in FreeBSD and macOS grep). grep -f/--file and rg -f/--file
# (patterns from a file) and jq (modules from a search path) are not listed.
EXACT_FORMS = {
    "basename": (_flags(""), {}, "text", (1, 2)),
    "cat": (_flags("-n -b -s -v -e -t"), {}, "paths", (0, None)),
    "cut": (_flags("-s"), {"-d": "text", "-f": "text", "-c": "text", "-b": "text"}, "paths", (0, None)),
    "date": (_flags("-u"), {}, "date", (0, 1)),
    "df": (_flags("-h -k"), {}, "paths", (0, None)),
    "diff": (_flags("-u -q -w -b -B -i -N --brief"), {"-U": "num"}, "diff", (2, 2)),
    "dirname": (_flags(""), {}, "text", (1, None)),
    "du": (_flags("-s -h -sh -a -k -c"), {"-d": "num"}, "paths", (0, None)),
    "echo": (_flags("-n"), {}, "text", (0, None)),
    "false": (_flags(""), {}, "none", (0, 0)),
    "file": (_flags("-b --mime-type"), {}, "paths", (1, None)),
    "find": (_flags(""), {}, "find", (1, None)),
    "grep": (_flags("-n -i -v -c -l -L -h -H -w -x -F -E -s -q -o -r -I -rn -rl -ri -rni -rin -in -ni -nr -il -li"
                    " --recursive --context --line-number --ignore-case --files-with-matches --count --word-regexp"
                    " --fixed-strings --extended-regexp --with-filename --no-filename --only-matching --invert-match"
                    " --no-messages"),
             {"-e": "text", "-A": "num", "-B": "num", "-C": "num", "-m": "num", "--include": "text",
              "--exclude": "text", "--exclude-dir": "text"},
             "pattern_paths", (0, None)),
    "head": (_flags(""), {"-n": "num", "-c": "num"}, "paths", (0, None)),
    "ls": (_flags("-1 -a -A -d -F -h -l -p -r -R -S -t -i -la -al -lah -alh -lh -lt -ltr -lha -lA -Al -lR"), {}, "paths", (0, None)),
    "nl": (_flags("-ba"), {"-b": "enum:a,t,n"}, "paths", (0, None)),
    "printf": (_flags(""), {}, "text", (1, None)),
    "pwd": (_flags("-P"), {}, "none", (0, 0)),
    "realpath": (_flags(""), {}, "paths", (1, None)),
    "rg": (_flags("--no-config -n -i -l -c -w -F -S -s -v -o -x -u --hidden --files --no-heading --heading --line-number"
                  " --ignore-case --files-with-matches --count --fixed-strings --word-regexp --smart-case --case-sensitive"
                  " --invert-match --only-matching"),
           {"-e": "text", "-g": "text", "-t": "text", "-T": "text", "-A": "num", "-B": "num", "-C": "num", "-m": "num",
            "--glob": "text", "--type": "text", "--type-not": "text", "--max-depth": "num", "--max-count": "num"},
           "pattern_paths", (0, None)),
    "sed": (_flags("-n"), {}, "sed", (1, None)),
    "shasum": (_flags(""), {"-a": "enum:1,224,256,384,512"}, "paths", (1, None)),
    "sha256sum": (_flags(""), {}, "paths", (1, None)),
    "cksum": (_flags(""), {}, "paths", (1, None)),
    "sort": (_flags("-n -r -u -f -b -h -V -rn -nr"), {"-k": "text", "-t": "text"}, "paths", (0, None)),
    "stat": (_flags(""), {}, "paths", (1, None)),
    "tail": (_flags(""), {"-n": "num", "-c": "num"}, "paths", (0, None)),
    "tr": (_flags("-d -s -c"), {}, "text", (1, 2)),
    "true": (_flags(""), {}, "none", (0, 0)),
    "uniq": (_flags("-c -d -u -i"), {"-f": "num", "-s": "num"}, "paths", (0, 1)),
    "wc": (_flags("-l -w -c -m"), {}, "paths", (0, None)),
    "which": (_flags("-a"), {}, "text", (1, None)),
}

# find: PATH... then these primaries only. No -L/-H/-P/-E/-f/-s/-x (BSD -f
# hides a path operand), no -samefile/-newer*/-Bnewer (they read another
# file), no action that writes or executes.
EXACT_FIND_FLAGS = _flags("-print -print0 -empty -o -a -not -prune")
EXACT_FIND_VALUES = {"-name": "text", "-iname": "text", "-path": "text", "-ipath": "text",
                     "-type": "enum:f,d,l", "-maxdepth": "num", "-mindepth": "num", "-size": "text",
                     "-mtime": "text", "-mmin": "text"}

# git [--no-pager|-P] [--literal-pathspecs] SUBCOMMAND ... (no -C: a repository
# found elsewhere brings its own config, and core.fsmonitor or a pager there
# runs a command).
# Operand kinds: "paths" (pathspecs only), "revs_paths" (revisions, then
# `--` and pathspecs), "revs" (revisions only), "patterns" (data, ref name
# patterns), "list_patterns" (patterns only with -l/--list), "grep",
# "blame", "config", "reflog", "remote".
_GIT_LOG_FLAGS = ("--oneline --stat --shortstat --numstat --name-only --name-status -p --patch --no-patch -s"
                  " --graph --decorate --no-decorate --all --reverse --first-parent --no-merges --merges"
                  " --follow --no-color --abbrev-commit --summary --no-renames --date-order --topo-order")
_GIT_LOG_VALUES = {"-n": "num", "--max-count": "num", "--skip": "num", "--since": "text", "--until": "text",
                   "--after": "text", "--before": "text", "--author": "text", "--committer": "text",
                   "--grep": "text", "-S": "text", "-G": "text"}
_GIT_DIFF_FLAGS = ("--stat --shortstat --numstat --name-only --name-status --summary --cached --staged --no-color"
                   " -w -b --ignore-all-space --ignore-space-change --check -R --no-renames --patience --histogram"
                   " --minimal -p --patch --raw --no-index")
EXACT_GIT = {
    "status": (_flags("--short -s --porcelain --porcelain=v1 --branch -b -sb --long --ignored --untracked-files=no"
                      " --untracked-files=all --no-renames"), {}, "paths"),
    "log": (_flags(_GIT_LOG_FLAGS), dict(_GIT_LOG_VALUES), "revs_paths"),
    "show": (_flags(_GIT_LOG_FLAGS), {}, "revs_paths"),
    "diff": (_flags(_GIT_DIFF_FLAGS), {}, "revs_paths"),
    "blame": (_flags("-w -M -C -s -e -l -c --porcelain --line-porcelain --show-name --show-number"), {"-L": "text"}, "blame"),
    "ls-files": (_flags("--cached -c --modified -m --others -o --deleted -d --stage -s --exclude-standard --full-name"
                        " -z --directory --ignored -i -t -v --unmerged -u"), {}, "paths"),
    "ls-tree": (_flags("-r -t -d -l -z --name-only --name-status --full-tree --long"), {}, "revs_paths"),
    "rev-parse": (_flags("--short --abbrev-ref --show-toplevel --git-dir --is-inside-work-tree --verify --quiet -q"
                         " --symbolic-full-name --show-prefix --show-cdup --absolute-git-dir --is-shallow-repository"),
                  {}, "revs_paths"),
    "rev-list": (_flags("--count --all --left-right --first-parent --no-merges --merges --reverse"),
                 {"-n": "num", "--max-count": "num"}, "revs_paths"),
    "merge-base": (_flags("--is-ancestor --all --octopus"), {}, "revs"),
    "name-rev": (_flags("--name-only --tags --always"), {}, "revs"),
    "shortlog": (_flags("-s -n -e -sn -ns -sne --summary --numbered --email"), {}, "revs_paths"),
    "show-ref": (_flags("--heads --tags -s --hash --abbrev"), {}, "patterns"),
    "for-each-ref": (_flags(""), {"--count": "num", "--sort": "text"}, "patterns"),
    "branch": (_flags("-a -r -v -vv --list -l --all --remotes --show-current --no-color --verbose"), {}, "list_patterns"),
    "tag": (_flags("-l --list -n"), {"--format": "text"}, "list_patterns"),
    "grep": (_flags("-n -i -l -c -w -v -E -F -I -h -H --cached --heading --break --line-number --ignore-case"
                    " --files-with-matches --count --word-regexp --fixed-strings"),
             {"-e": "text", "-A": "num", "-B": "num", "-C": "num"}, "grep"),
    "config": (_flags(""), {}, "config"),
    "reflog": (_flags("--oneline"), {"-n": "num"}, "reflog"),
    "remote": (_flags(""), {}, "remote"),
}
# Options spelled with an attached value, as a listed prefix: OPTION=VALUE.
EXACT_GIT_EQ = {
    "log": {"--format=": "text", "--pretty=": "text", "--max-count=": "num", "--since=": "text", "--until=": "text",
            "--author=": "text", "--grep=": "text"},
    "show": {"--format=": "text", "--pretty=": "text"},
    "tag": {"--format=": "text", "--sort=": "sortkey"},
    "reflog": {"--date=": "text"},
}
# git config without --file reads the user's global config, where credentials
# live; only these two exact repository reads are allowed without it.
EXACT_GIT_CONFIG_BARE = (("--get", "core.hooksPath"), ("--get-all", "remote.origin.fetch"))
EXACT_GIT_CONFIG_ACTIONS = {"--list": 0, "-l": 0, "--get": 1, "--get-all": 1, "--get-regexp": 1}
EXACT_GIT_CONFIG_FLAGS = _flags("--show-origin --show-scope --null -z --name-only")
# git remote reads: exactly these word lists after `remote`, NAME a plain
# remote name. Only bare `git remote`, which lists remote names: -v, get-url
# and show -n print the remote URL, which can hold a credential.
EXACT_GIT_REMOTE_FORMS = ((),)

# Tools whose script argument can write or execute. Only the exact sed form
# `sed -n 'N[,M]p' FILE...` is listed; everything else keeps its old rule.
SCRIPT_TOOLS = {"awk", "gawk", "mawk", "nawk", "perl", "sed"}


def exact_segments(command: str) -> List[List[Tuple[str, bool]]]:
    """COMMAND as segments of (word, quoted) under the strict word form, or a
    reviewer.shell refusal. Decided on the raw text before any shell sees it."""
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in command):
        raise PolicyFailure("reviewer.shell", "reviewer commands cannot contain control characters, newlines or tabs")
    out: List[List[Tuple[str, bool]]] = [[]]
    index = 0
    length = len(command)
    while index < length:
        char = command[index]
        if char == " ":
            index += 1
            continue
        if char in "|&;":
            operator = command[index:index + 2] if command[index:index + 2] in {"||", "&&"} else char
            if operator == "&":
                raise PolicyFailure("reviewer.shell", "reviewer commands cannot run in the background (&)")
            if not out[-1]:
                raise PolicyFailure("reviewer.shell", "reviewer operators need a command on both sides")
            out.append([])
            index += len(operator)
            continue
        if char == "'":
            # One single-quoted run, or runs joined only by the POSIX \' idiom
            # ('it'\''s') that session-chat prints for a path holding an
            # apostrophe: literal in bash and zsh alike.
            parts: List[str] = []
            while True:
                end = command.find("'", index + 1)
                if end < 0:
                    raise PolicyFailure("reviewer.shell", "reviewer command has an unterminated single quote")
                parts.append(command[index + 1:end])
                if command[end + 1:end + 4] == "\\''":
                    index = end + 3
                    continue
                break
            if end + 1 < length and command[end + 1] not in " |&;":
                raise PolicyFailure("reviewer.shell", "a single-quoted reviewer word cannot have text attached after it")
            text = "'".join(parts)
            if not text or set(text) <= EXACT_OPERATOR_CHARS:
                raise PolicyFailure("reviewer.shell", "a single-quoted reviewer word cannot be empty or made only of ; & | ( ) < >")
            out[-1].append((text, True))
            index = end + 1
            continue
        end = index
        while end < length and command[end] not in " |&;'":
            end += 1
        word = command[index:end]
        if end < length and command[end] == "'":
            raise PolicyFailure("reviewer.shell", "a reviewer word cannot mix plain text and quotes: write it as one single-quoted word")
        if not EXACT_PLAIN_RE.fullmatch(word) or word.startswith("=") or "==" in word:
            raise PolicyFailure("reviewer.shell", "reviewer words outside single quotes may hold only letters, digits and _ . / : , + = @ %% -: %s" % word)
        out[-1].append((word, False))
        index = end
    if not out[-1]:
        raise PolicyFailure("reviewer.shell", "reviewer operators need a command on both sides")
    return out


def raise_legacy_rule(argv: List[str], reason: str) -> None:
    """Raise the pre-0.12.11 rule for a form the exact grammar refuses, so a
    known write, follow, exec or file-list form keeps its specific
    diagnostic; return when none applies (the caller raises reviewer.form)."""
    executable = argv[0] if argv else ""
    if executable in SCRIPT_TOOLS:
        raise PolicyFailure("reviewer.sed", reason)
    try:
        listed = file_list_read(argv)
    except PolicyFailure:
        listed = False
    if listed:
        raise PolicyFailure("reviewer.file_list", reason)
    try:
        check_read_command(argv)
    except PolicyFailure as exc:
        if exc.rule.startswith("reviewer."):
            raise
    short_follow = {"rg": "L", "grep": "RS", "du": "LH", "ls": "LH", "diff": "rR", "file": "L", "stat": "L"}.get(executable, "")
    long_follow = {"rg": {"--follow"}, "grep": {"--dereference-recursive", "--dereference-files"}, "find": {"-follow", "-L", "-H"},
                   "du": {"--dereference"}, "ls": {"--dereference"}, "diff": {"--recursive"},
                   "file": {"--dereference"}, "stat": {"--dereference"}}.get(executable, set())
    for token in argv[1:]:
        if token == "--":
            break
        if token.split("=", 1)[0] in long_follow or (
                short_follow and token.startswith("-") and not token.startswith("--") and any(c in token[1:] for c in short_follow)):
            raise PolicyFailure("reviewer.symlink_follow", reason)
    if executable == "tail" and any(token in {"-f", "-F", "--follow"} or token.startswith("--follow=") for token in argv[1:]):
        raise PolicyFailure("reviewer.tail", reason)
    if executable in {"rg", "grep"} and any(token.split("=", 1)[0] in {"--pre", "--pre-glob", "--hostname-bin", "--search-zip"}
                                            or (executable == "rg" and token.startswith("-") and not token.startswith("--") and "z" in token)
                                            for token in argv[1:]):
        raise PolicyFailure("reviewer.search", reason)


def exact_value_ok(kind: str, value: str) -> bool:
    if kind == "num":
        return bool(EXACT_NUM_RE.fullmatch(value))
    if kind.startswith("enum:"):
        return value in kind[5:].split(",")
    if kind == "sortkey":
        return bool(EXACT_SORTKEY_RE.fullmatch(value))
    return True


def exact_options(argv: List[str], start: int, flags: frozenset, values: dict, rule: str,
                  what: str, eq: Optional[dict] = None) -> Tuple[int, set, dict, bool]:
    """Read listed whole-word options from ARGV[START:]. Returns (index of
    the first operand, flags seen, {option: [values]}, saw `--`). EQ lists
    the options spelled with an attached value (`--format=VALUE`) by prefix."""
    eq = eq or {}
    seen_flags: set = set()
    seen_values: dict = {}
    index = start
    while index < len(argv):
        word = argv[index]
        if word == "--":
            return index + 1, seen_flags, seen_values, True
        if not word.startswith("-"):
            break
        if word == "-":
            raise PolicyFailure(rule, "%s: a bare - (stdin or a file named -) is outside the reviewer's exact forms" % what)
        if word in flags:
            seen_flags.add(word)
            index += 1
            continue
        if word in values:
            if index + 1 >= len(argv):
                raise PolicyFailure(rule, "%s %s needs a value as the next word" % (what, word))
            value = argv[index + 1]
            if value.startswith("-"):
                raise PolicyFailure(rule, "%s %s: an option value cannot start with -" % (what, word))
            if not exact_value_ok(values[word], value):
                raise PolicyFailure(rule, "%s %s value is not one of its listed forms: %s" % (what, word, value))
            seen_values.setdefault(word, []).append(value)
            index += 2
            continue
        prefix = next((p for p in eq if word.startswith(p)), None)
        if prefix is not None:
            value = word[len(prefix):]
            if not value or (value.startswith("-") and eq[prefix] != "sortkey") or not exact_value_ok(eq[prefix], value):
                raise PolicyFailure(rule, "%s %s value is not one of its listed forms: %s" % (what, prefix, value))
            seen_values.setdefault(prefix, []).append(value)
            index += 1
            continue
        raise PolicyFailure(rule, "%s option is not one of its listed exact forms (whole words, no clusters, attached values or abbreviations): %s" % (what, word))
    return index, seen_flags, seen_values, False


def exact_operands(argv: List[str], start: int, rule: str, what: str, dashdash: bool = False) -> List[str]:
    """The operands after the options. A later dash word is an option after an
    operand (GNU permutes it, BSD reads it as a file) and is refused; only
    right after -- (DASHDASH) may an operand start with -. A bare - and a
    second -- are refused everywhere."""
    operands = argv[start:]
    for word in operands:
        if word == "--":
            raise PolicyFailure(rule, "%s: -- is allowed only right after the options" % what)
        if word == "-":
            raise PolicyFailure(rule, "%s: a bare - (stdin or a file named -) is outside the reviewer's exact forms" % what)
        if word.startswith("-") and not dashdash:
            raise PolicyFailure(rule, "%s: options come before operands, and an operand cannot start with -: %s" % (what, word))
    return operands


class ExactReads(object):
    """What one reviewer command reads: whether it touched this pane's own
    message files, and the start paths of its recursive reads."""

    def __init__(self) -> None:
        self.touched = False
        self.recursive_starts: List[Path] = []


def exact_path(ctx: Context, word: str, base: Path, reads: Optional[ExactReads] = None, git: bool = False) -> Path:
    """One path operand: resolved through symlinks, it must be readable by this
    pane (its checkout, a granted root, its own message files, the selected
    plugin version) or, outside git, an installed skill's content. A path in a
    message store must be this pane's own delivered message or draft, and git
    never reads one."""
    if not word:
        raise PolicyFailure("reviewer.form", "an empty path operand is outside the reviewer's exact forms")
    if word == "/dev/null":
        return Path(word)
    # Kept from the pre-0.12.11 floor: $ and ` stay dynamic in a path even
    # inside single quotes, and so does a glob-bearing path with a .. part.
    if "$" in word or "`" in word or (any(char in word for char in "*?[]{}") and ".." in word.split("/")):
        raise PolicyFailure("path.dynamic", "reviewer path operands cannot hold $ or `, or glob characters beside a .. component: %s" % word)
    raw = Path(word) if word.startswith("/") else base / word
    resolved = canonical(raw)
    lexical = Path(os.path.abspath(str(raw)))
    if any(within(resolved, root) or within(lexical, root) for root in guarded_message_roots(ctx)):
        if git or not own_message_readable(ctx, raw, resolved):
            raise PolicyFailure("coordination.message_read", "message reads require a private delivered file addressed to or sent by this validated pane, or its own draft; transport state, aliases, and peer files are forbidden")
        if reads is not None:
            reads.touched = True
        return resolved
    if reviewer_readable(ctx, resolved) or (not git and skill_content_readable(ctx, raw)):
        return resolved
    raise PolicyFailure("reviewer.path", "path operand resolves outside the reviewer's readable roots: %s" % word)


# Git expands pathspec globs by itself, so shell quoting does not make them
# literal: a glob-bearing pathspec is read only under a global
# --literal-pathspecs (and no other global option) on the subcommands listed here.
GIT_PATHSPEC_GLOB_CHARS = "*?[]{}\\"
GIT_LITERAL_PATHSPEC_SUBS = {"diff", "ls-files", "status", "log", "show"}
# A word git cannot resolve as a revision and that holds one of these is read
# as a glob pathspec (looks_like_pathspec), so outside `REV -- PATH` it is one.
GIT_REV_GLOB_CHARS = "*?[\\"


def exact_git_path(ctx: Context, word: str, base: Path, literal: bool = False) -> None:
    """A pathspec: no pathspec magic, no glob unless git reads it literally,
    then the same containment as any other path operand."""
    if word.startswith(":"):
        raise PolicyFailure("path.dynamic", "git pathspec magic is outside the reviewer's exact forms: %s" % word)
    if not literal and any(char in word for char in GIT_PATHSPEC_GLOB_CHARS):
        raise PolicyFailure("path.dynamic", "git globs pathspecs itself; a glob-bearing pathspec needs a global --literal-pathspecs and no other global option: %s" % word)
    exact_path(ctx, word, base, git=True)


def git_rev_word_ok(word: str) -> bool:
    """A revision word git can resolve only inside the repository: no part of
    REV[..REV][:PATH] starts with . or /, holds //, or has a dot-led
    component, and no index (:PATH) or message-search (:/TEXT) form."""
    if not word or word.startswith(":"):
        return False
    for chunk in word.split(":", 1):
        for part in re.split(r"\.\.\.?", chunk):
            if part.startswith((".", "/")) or "//" in part or any(component.startswith(".") for component in part.split("/")):
                return False
    return True


def exact_git_rev(ctx: Context, word: str, base: Path, separated: bool = False) -> None:
    """Git reads a word that is not a revision as a working-tree path (and
    `git diff A B` with a path outside the repository as --no-index), so a
    revision word is checked as a path first, then for revision syntax.
    Only a word before an explicit -- (SEPARATED) is never a pathspec."""
    if word.startswith("-"):
        raise PolicyFailure("reviewer.git", "git options come before revisions and operands: %s" % word)
    if not separated and any(char in word for char in GIT_REV_GLOB_CHARS):
        raise PolicyFailure("path.dynamic", "a glob-bearing word git cannot resolve is read as a pathspec; put revisions before --: %s" % word)
    exact_path(ctx, word, base, git=True)
    if not git_rev_word_ok(word):
        raise PolicyFailure("reviewer.git", "git revision word is outside the reviewer's exact forms: %s" % word)


def exact_git_config(ctx: Context, words: List[str], base: Path) -> None:
    """git config reads: `--file PATH` / `-f PATH` naming a checked regular
    file plus one of --list, -l, --get KEY, --get-all KEY, --get-regexp RE;
    without --file only the two EXACT_GIT_CONFIG_BARE forms."""
    if tuple(words) in EXACT_GIT_CONFIG_BARE:
        return
    index = 0
    config_file: Optional[str] = None
    action: Optional[str] = None
    while index < len(words):
        word = words[index]
        if word in {"--file", "-f"} and config_file is None:
            if index + 1 >= len(words) or words[index + 1].startswith("-"):
                raise PolicyFailure("reviewer.git", "git config %s needs a file as the next word" % word)
            config_file = words[index + 1]
            index += 2
            continue
        if word in EXACT_GIT_CONFIG_ACTIONS and action is None:
            action = word
            arity = EXACT_GIT_CONFIG_ACTIONS[word]
            if arity and (index + 1 >= len(words) or not words[index + 1] or words[index + 1].startswith("-")):
                raise PolicyFailure("reviewer.git", "git config %s needs a key as the next word" % word)
            index += 1 + arity
            continue
        if word in EXACT_GIT_CONFIG_FLAGS:
            index += 1
            continue
        raise PolicyFailure("reviewer.git", "git config reads need --file PATH and one of --list, --get KEY, --get-all KEY or --get-regexp PATTERN, except exactly `git config --get core.hooksPath` and `git config --get-all remote.origin.fetch`: %s" % word)
    if config_file is None or action is None:
        raise PolicyFailure("reviewer.git", "git config without --file prints the global config, where credentials live; name the file with --file PATH and a read action")
    if not exact_path(ctx, config_file, base, git=True).is_file():
        raise PolicyFailure("reviewer.git", "git config --file must name an existing regular file")


def exact_git(ctx: Context, argv: List[str], base: Path) -> None:
    """git [--no-pager|-P] [--literal-pathspecs] SUBCOMMAND as listed in
    EXACT_GIT. No -C: git would read another repository's config there."""
    index = 1
    literal = False
    grant_scope = True
    while index < len(argv) and argv[index].startswith("-"):
        word = argv[index]
        if word in {"--no-pager", "-P"}:
            grant_scope = False
            index += 1
            continue
        if word == "--literal-pathspecs" and not literal:
            literal = True
            index += 1
            continue
        raise PolicyFailure("reviewer.git", "git global option is outside the reviewer's exact forms: %s" % word)
    if index >= len(argv):
        raise PolicyFailure("reviewer.git", "reviewer git needs a listed subcommand")
    sub = argv[index]
    if sub not in EXACT_GIT:
        raise PolicyFailure("reviewer.git", "git subcommand is outside the reviewer's exact forms: %s" % sub)
    flags, values, kind = EXACT_GIT[sub]
    what = "git " + sub
    literal = literal and grant_scope and sub in GIT_LITERAL_PATHSPEC_SUBS
    start = index + 1
    if kind == "config":
        exact_git_config(ctx, argv[start:], base)
        return
    if kind == "remote":
        words = argv[start:]
        if not any(len(form) == len(words) and all(want == got or (want == "NAME" and GIT_REMOTE_NAME_RE.fullmatch(got))
                                                    for want, got in zip(form, words)) for form in EXACT_GIT_REMOTE_FORMS):
            raise PolicyFailure("reviewer.git", "git remote reads only as bare `git remote`: -v, get-url and show print the remote URL, which can hold a credential")
        return
    shown = kind == "reflog" and start < len(argv) and argv[start] == "show"
    position, seen_flags, seen_values, dashdash = exact_options(argv, start + (1 if shown else 0), flags, values, "reviewer.git",
                                                                what, EXACT_GIT_EQ.get(sub))
    rest = argv[position:]
    if kind in {"paths", "patterns", "list_patterns", "reflog"}:
        operands = exact_operands(argv, position, "reviewer.git", what, dashdash)
        if kind == "paths":
            for word in operands:
                exact_git_path(ctx, word, base, literal)
            return
        listing = kind == "list_patterns" and bool(seen_flags & {"-l", "--list"})
        if dashdash and not (sub == "tag" and listing):
            raise PolicyFailure("reviewer.git", "%s takes no pathspecs" % what)
        if kind == "list_patterns" and operands and not listing:
            raise PolicyFailure("reviewer.git", "%s NAME creates it; list with -l/--list PATTERN" % what)
        if any(word.startswith("-") for word in operands):
            raise PolicyFailure("reviewer.git", "%s: a pattern cannot start with -" % what)
        if kind == "reflog":
            # A word right after `reflog` is a subcommand (expire, delete,
            # drop, ...): a revision is read only after an explicit `show`.
            if operands and (not shown or len(operands) > 1):
                raise PolicyFailure("reviewer.git", "git reflog reads only as `git reflog [-n N]` or `git reflog show [-n N] [REV]`")
            for word in operands:
                exact_git_rev(ctx, word, base)
        return
    if kind == "grep" and "-e" not in seen_values:
        if dashdash or not rest:
            raise PolicyFailure("reviewer.git", "git grep needs a pattern (or -e PATTERN) before any --")
        rest = rest[1:]
    if dashdash:
        revisions: List[str] = []
        paths = list(rest)
    elif "--" in rest:
        revisions, paths = rest[:rest.index("--")], rest[rest.index("--") + 1:]
    elif kind == "blame":
        raise PolicyFailure("reviewer.git", "git blame reads only as `git blame [REV] -- PATH`")
    else:
        revisions, paths = list(rest), []
    exact_operands(paths, 0, "reviewer.git", what, True)
    if kind == "blame" and (len(revisions) > 1 or len(paths) != 1):
        raise PolicyFailure("reviewer.git", "git blame reads only as `git blame [REV] -- PATH`")
    if kind == "revs" and paths:
        raise PolicyFailure("reviewer.git", "%s takes no pathspecs" % what)
    if "--no-index" in seen_flags:
        # Two files compared outside the index: no revisions, no pathspecs,
        # and (like diff) regular files only, so no directory walk follows a
        # leaf symlink out of the checkout.
        operands = revisions + paths
        if len(operands) != 2:
            raise PolicyFailure("reviewer.git", "git diff --no-index compares exactly two files")
        for word in operands:
            path = exact_path(ctx, word, base, git=True)
            if word != "/dev/null" and not path.is_file():
                raise PolicyFailure("reviewer.symlink_follow", "git diff --no-index compares regular files only; directory comparison follows leaf symlinks")
        return
    separated = dashdash or "--" in rest
    for word in revisions:
        exact_git_rev(ctx, word, base, separated)
    for word in paths:
        exact_git_path(ctx, word, base, literal)


def exact_find(ctx: Context, argv: List[str], base: Path, reads: ExactReads) -> None:
    """find PATH... [primary ...] with EXACT_FIND_FLAGS / EXACT_FIND_VALUES."""
    index = 1
    starts: List[str] = []
    while index < len(argv) and not argv[index].startswith("-") and argv[index] not in {"!", "(", ")"}:
        starts.append(argv[index])
        index += 1
    if not starts:
        reason = "reviewer find needs its starting paths first; -L/-H/-P/-E/-f and other find options are outside its exact forms"
        raise_legacy_rule(argv, reason)
        raise PolicyFailure("reviewer.form", reason)
    while index < len(argv):
        word = argv[index]
        if word in EXACT_FIND_FLAGS:
            index += 1
            continue
        if word in EXACT_FIND_VALUES:
            if index + 1 >= len(argv) or argv[index + 1].startswith("-") or not exact_value_ok(EXACT_FIND_VALUES[word], argv[index + 1]):
                raise PolicyFailure("reviewer.form", "find %s value is not one of its listed forms" % word)
            index += 2
            continue
        reason = "find primary is outside the reviewer's exact forms: %s" % word
        raise_legacy_rule(argv, reason)
        raise PolicyFailure("reviewer.form", reason)
    for word in starts:
        reads.recursive_starts.append(exact_path(ctx, word, base, reads))


EXACT_RECURSIVE_FLAGS = {"grep": {"-r", "-rn", "-rl", "-ri", "-rni", "-rin", "-nr", "--recursive"}, "ls": {"-R", "-lR"}}


def exact_form(ctx: Context, argv: List[str], base: Path, reads: ExactReads) -> None:
    """Judge one segment's argv (program first) against its exact form and
    check every operand it names."""
    program = argv[0]
    if program == "git":
        exact_git(ctx, argv, base)
        return
    if program in SCRIPT_TOOLS and program not in EXACT_FORMS:
        raise PolicyFailure("reviewer.sed", "reviewer %s is not read-only: script-taking tools can write or execute" % program)
    if program not in EXACT_FORMS:
        raise PolicyFailure("reviewer.command", "reviewer program is not a listed read form: %s" % program)
    flags, values, kind, (minimum, maximum) = EXACT_FORMS[program]
    if kind == "find":
        exact_find(ctx, argv, base, reads)
        return
    if kind == "sed":
        if len(argv) < 4 or argv[1] != "-n" or not EXACT_SED_SCRIPT_RE.fullmatch(argv[2]):
            raise PolicyFailure("reviewer.sed", "reviewer sed runs only as sed -n 'N[,M]p' FILE...; other scripts can read, write or execute")
        for word in exact_operands(argv, 3, "reviewer.sed", program):
            exact_path(ctx, word, base, reads)
        return
    if program == "rg" and (len(argv) < 2 or argv[1] != "--no-config"):
        raise PolicyFailure("reviewer.search", "restricted ripgrep reads require rg --no-config as the command prefix")
    try:
        position, seen_flags, seen_values, dashdash = exact_options(argv, 1, flags, values, "reviewer.form", program)
        operands = exact_operands(argv, position, "reviewer.form", program, dashdash)
    except PolicyFailure as exc:
        if exc.rule == "reviewer.form":
            raise_legacy_rule(argv, exc.reason)
        raise
    for option, words in seen_values.items():
        if values[option] == "path":
            for word in words:
                exact_path(ctx, word, base, reads)
    if kind == "pattern_paths" and "-e" not in seen_values and "--files" not in seen_flags:
        if not operands:
            raise PolicyFailure("reviewer.form", "%s needs a pattern" % program)
        operands = operands[1:]
    if len(operands) < minimum or (maximum is not None and len(operands) > maximum):
        if program == "uniq":
            raise PolicyFailure("reviewer.uniq", "reviewer uniq takes at most one input operand: a second operand is an output file it overwrites")
        raise PolicyFailure("reviewer.form", "%s takes %d to %s operands in its exact forms" % (program, minimum, "any" if maximum is None else maximum))
    if kind == "date":
        if any(not word.startswith("+") for word in operands):
            raise PolicyFailure("reviewer.date", "reviewer date may only print: a non-+FORMAT operand sets the clock")
        return
    if kind in {"text", "none"}:
        return
    paths = [exact_path(ctx, word, base, reads) for word in operands]
    if kind == "diff":
        for path in paths:
            if str(path) == "/dev/null":
                continue
            try:
                regular = stat.S_ISREG(os.stat(str(path)).st_mode)
            except OSError:
                regular = False
            if not regular:
                raise PolicyFailure("reviewer.symlink_follow", "reviewer diff compares regular files only; directory comparison follows leaf symlinks")
    if program in {"rg", "du"} or seen_flags & EXACT_RECURSIVE_FLAGS.get(program, set()):
        reads.recursive_starts.extend(paths or [base])


def validate_reviewer_exact(ctx: Context, command: str, base: Path) -> Optional[str]:
    """The reviewer shell floor: every segment is an exact listed read form.
    Returns coordination.message_read when it reads this pane's own message
    files (a decision reason only)."""
    reads = ExactReads()
    segments = exact_segments(command)
    for words in segments:
        index = 0
        while index < len(words) and not words[index][1] and ASSIGNMENT_RE.fullmatch(words[index][0]):
            if not EXACT_ASSIGNMENT_RE.fullmatch(words[index][0]):
                raise PolicyFailure("reviewer.shell", "reviewer assignments are limited to LC_*, LANG, LANGUAGE, TZ, NO_COLOR, FORCE_COLOR, TERM, COLUMNS and LINES with a plain value and no /: %s" % words[index][0].split("=", 1)[0])
            index += 1
        if index >= len(words):
            raise PolicyFailure("reviewer.shell", "a reviewer segment needs a program after its assignments")
        program, quoted = words[index]
        if quoted:
            raise PolicyFailure("reviewer.command", "the reviewer program word must be a bare listed name, never quoted")
        if Path(program).name in WRAPPER_NAMES or Path(program).name in PRIVILEGE_WRAPPERS:
            raise PolicyFailure("reviewer.shell", "reviewer launch wrappers are forbidden: %s" % program)
        if "/" in program:
            raise PolicyFailure("reviewer.command", "reviewer commands must be bare PATH names, never a path to an executable: %s" % program)
        exact_form(ctx, [word for word, _ in words[index:]], base, reads)
    roots = guarded_message_roots(ctx)
    if any(path.is_dir() and any(within(root, path) for root in roots) for path in reads.recursive_starts):
        raise PolicyFailure("coordination.message_traversal", "recursive reads may enter a message store; name explicit subdirectories outside the store (glob exclusions do not grant access)")
    if reads.touched and len(segments) > 1:
        raise PolicyFailure("coordination.message_read", "message files are read by one command on its own, never inside a list or pipeline")
    return "coordination.message_read" if reads.touched else None


def validate_reviewer_read(tokens: List[str], command: str, ctx: Context, base: Optional[Path] = None) -> Optional[str]:
    base = ctx.pane_cwd if base is None else base
    if has_unquoted_expansion(command) or any(is_control(token) for token in tokens):
        raise PolicyFailure("reviewer.shell", "reviewer commands must be one literal read-only segment without expansion, pipes, or redirection")
    if has_unquoted_glob(command, bare_pair=True):
        raise PolicyFailure("path.dynamic", "unquoted glob/brace expansion produces operands the policy cannot resolve; quote the pattern or name the files")
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[0]) or Path(tokens[0]).name in WRAPPER_NAMES or Path(tokens[0]).name in PRIVILEGE_WRAPPERS:
        raise PolicyFailure("reviewer.shell", "reviewer launch wrappers and environment assignments are forbidden")
    if "/" in tokens[0] or tokens[0].startswith("~"):
        raise PolicyFailure("reviewer.command", "reviewer commands must be bare PATH names, never a path to an executable: %s" % tokens[0])
    # H1 call site 1/2 (read path): has_unquoted_glob(command, bare_pair=True)
    # above was False for this exact one-segment raw command, so every `*?{}[`
    # in its argv is quoted or escaped, or is a bare `{}` argument word that
    # no shell expands, and reaches the tool literally. Only the read-path
    # checks below receive that permission. validate_bash calls this path for
    # executors only (reviewers use validate_reviewer_exact), so a bare `{}`
    # gets the decision its '{}' spelling gets here as on the floor.
    quoted_globs = True
    executable = command_basename(tokens)
    message_read = message_read_guard(ctx, tokens, base, globs_quoted=quoted_globs)
    if file_list_read(tokens):
        raise PolicyFailure("reviewer.file_list", "restricted reads cannot load additional file operands from a NUL-separated list; name each file literally")
    if executable == "git":
        sub, index = git_subcommand(tokens)
        if sub not in READ_GIT:
            raise PolicyFailure("reviewer.git", "reviewer Git requires an exact read-only subcommand")
        if not git_is_read_only(tokens):
            raise PolicyFailure("reviewer.git", "reviewer Git write/output/external-execution options are forbidden")
        ensure_paths_within(tokens, base, lambda p: reviewer_readable(ctx, p), "reviewer.path", globs_quoted=quoted_globs)
        return
    if executable in {"sed", "awk", "perl"}:
        # Script-taking tools can write (sed w/W, s///w, -i) or exec (awk
        # system(), perl); they are excluded from the reviewer set entirely
        # rather than pattern-scanned, which is fail-open.
        raise PolicyFailure("reviewer.sed", "reviewer %s is not read-only: script-taking tools can write or execute" % executable)
    if executable not in READ_COMMANDS:
        raise PolicyFailure("reviewer.command", "reviewer executable is not read-only allowlisted: %s" % (executable or "?"))
    option_tokens = tokens[1:]
    if executable in {"grep", "rg"}:
        # Inspect flags, never letters in a consumed pattern/file value.
        # Unknown short forms retain the previous conservative inspection.
        option_tokens = [value for kind, value in argv_fields(tokens)
                         if kind == "option" or (kind == "candidate" and value.startswith("-"))]
    if executable == "rg":
        # The tool's environment/config may differ from the hook's. Require
        # an unambiguous argv option rather than inspecting that mutable input
        # or mistaking an -e pattern/operand named --no-config for the flag.
        if len(tokens) < 2 or tokens[1] != "--no-config":
            raise PolicyFailure("reviewer.search", "restricted ripgrep reads require rg --no-config as the command prefix")
        for token in option_tokens:
            if token == "--":
                break
            if (token.split("=", 1)[0] in {"--hostname-bin", "--search-zip"} or
                    (token.startswith("-") and not token.startswith("--") and "z" in token[1:])):
                raise PolicyFailure("reviewer.search", "restricted ripgrep reads cannot invoke hostname programs or decompressors")
    # Canonicalizing operands cannot inspect symlinks reached during recursive
    # traversal. Refuse follow flags, including bundled short-option forms.
    short_follow = {"rg": "L", "grep": "RS", "find": "L", "du": "L", "ls": "L", "diff": "rR"}.get(executable, "")
    long_follow = {"rg": {"--follow"}, "grep": {"--dereference-recursive", "--dereference-files"},
                   "find": {"-follow"}, "du": {"--dereference"},
                   "ls": {"--dereference"}, "diff": {"--recursive"}}.get(executable, set())
    for token in option_tokens:
        if token == "--":
            break
        if short_follow and (token.split("=", 1)[0] in long_follow or
                             (token.startswith("-") and not token.startswith("--") and any(c in token[1:] for c in short_follow))):
            raise PolicyFailure("reviewer.symlink_follow", "reviewer recursive symlink traversal is forbidden")
    if executable == "diff":
        for _, path, _ in argv_paths(tokens, base, globs_quoted=quoted_globs_literal(tokens, quoted_globs)):
            if path.is_dir():
                raise PolicyFailure("reviewer.symlink_follow", "reviewer diff requires file operands; directory comparison follows leaf symlinks")
    if executable == "find" and any(token in FIND_ACTIONS for token in tokens):
        raise PolicyFailure("reviewer.find", "reviewer find mutation/execution actions are forbidden")
    if executable == "tail" and any(token in {"-f", "-F", "--follow"} or token.startswith("--follow=") for token in tokens):
        raise PolicyFailure("reviewer.tail", "reviewer tail must not follow (never-terminating)")
    if executable in {"rg", "grep"} and any(token in {"--pre", "--pre-glob"} or token.startswith(("--pre=", "--pre-glob=")) for token in option_tokens):
        raise PolicyFailure("reviewer.search", "reviewer search preprocessors are forbidden")
    check_read_command(unwrap_prefixes(tokens))
    ensure_paths_within(tokens, base, lambda p: reviewer_readable(ctx, p), "reviewer.path",
                        extra_read=lambda p: skill_content_readable(ctx, p), globs_quoted=quoted_globs)
    return "coordination.message_read" if message_read else None


def executable_tokens(segment: List[str]) -> List[str]:
    """The tokens in EXECUTABLE position of one segment: the real command
    (after every reviewed wrapper hop) and, for an interpreter, its script."""
    argv = parse_wrappers(segment).argv
    if not argv:
        return []
    found = [argv[0]]
    if Path(argv[0]).name in INTERPRETER_NAMES:
        for token in argv[1:]:
            if token.startswith("-"):
                continue
            found.append(token)
            break
    return found


def child_transport_bypass(tokens: List[str], child: bool) -> Optional[str]:
    for segment in segments(tokens):
        executable = command_basename(segment)
        if child and executable == "tmux" and any(token in CHILD_TMUX_DENIED for token in segment[1:]):
            return "tmux %s" % next(token for token in segment[1:] if token in CHILD_TMUX_DENIED)
        # An outbound helper EXECUTED any way other than the one canonical
        # trusted invocation (which returned earlier) is a routing bypass; the
        # same basename in an operand position (cat/ls/grep of it) is a read.
        for token in executable_tokens(segment):
            if Path(token).name in OUTBOUND_HELPER_BASENAMES:
                return token
    return None


# Workspace lifecycle a child role must never drive any other way. The
# canonical helper invocation is already orchestrator-only (HELPERS); these
# are the other routes into the same engine: the machine-wide `workspace`
# dispatcher on PATH (workspace-install), the project bootstrap shim
# (workspace.sh), and a lifecycle script run by name or through an
# interpreter. Read verbs (plan, status, doctor, harness-*) stay available.
WORKSPACE_LIFECYCLE_VERBS = {"start", "stop", "restart", "reconcile", "install", "browser-config", "label", "show", "hide"}
WORKSPACE_VERB_DISPATCHERS = {"workspace", "workspace.sh", "workspace-environment.sh"}
WORKSPACE_LIFECYCLE_SCRIPTS = {
    "workspace-start.sh",
    "workspace-stop.sh",
    "workspace-restart.sh",
    "workspace-reconcile.sh",
    "workspace-install.sh",
    "workspace-browser-config.sh",
    "workspace-label.sh",
    "workspace-show.sh",
    "workspace-hide.sh",
}


def child_lifecycle_bypass(tokens: List[str]) -> Optional[str]:
    for segment in segments(tokens):
        argv = parse_wrappers(segment).argv
        for token in executable_tokens(segment):
            name = Path(token).name
            if name in WORKSPACE_LIFECYCLE_SCRIPTS:
                return name
            if name in WORKSPACE_VERB_DISPATCHERS:
                index = argv.index(token)
                verb = argv[index + 1] if index + 1 < len(argv) else ""
                if verb in WORKSPACE_LIFECYCLE_VERBS:
                    return "%s %s" % (name, verb)
    return None


def segment_mutates(segment: List[str]) -> bool:
    if REDIR_WRITE_MARK in segment:
        return True
    executable = command_basename(segment)
    if not executable:
        return False
    if executable in READ_COMMANDS:
        try:
            check_read_command(unwrap_prefixes(segment))
        except PolicyFailure:
            return True
        return False
    if executable in CD_COMMANDS or executable == "popd":
        # A directory change mutates nothing by itself; the segments that run
        # inside the new cwd are judged against it by walk_segments.
        return False
    if executable == "git":
        return not git_is_read_only(segment)
    return True


def validate_tool_workdir(ctx: Context, tool_input: dict) -> None:
    """A tool-level workdir/cwd (Codex shells carry one) must respect the
    same floor as the command it scopes."""
    for key in ("workdir", "cwd"):
        value = tool_input.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        raw = Path(value.strip()).expanduser()
        path = canonical(raw if raw.is_absolute() else ctx.pane_cwd / raw)
        if ctx.semantic_role in {"executor", "reviewer"} and any(within(path, root) for root in guarded_message_roots(ctx)):
            raise PolicyFailure("coordination.message_traversal", "child tool workdir cannot be inside a message store; read an explicit permitted file from the pane checkout")
        if (ctx.semantic_role == "executor" or ctx.confined_orchestrator) and not within(path, ctx.pane_cwd):
            raise PolicyFailure("executor.containment", "tool workdir escapes the configured child cwd: %s" % value)
        if ctx.semantic_role == "reviewer" and not reviewer_readable(ctx, path):
            raise PolicyFailure("reviewer.path", "tool workdir escapes the reviewer's allowed roots: %s" % value)
        if ctx.semantic_role == "orchestrator" and orchestrator_in_child(ctx, path):
            raise PolicyFailure("orchestrator.child_write", "orchestrator cannot execute tools from a child-repository cwd: %s" % value)


ESCAPE_FLAG_TOKENS = {
    "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-bypass-hook-trust",
    "--dangerously-skip-permissions",
    "--permission-mode=bypassPermissions",
}
INLINE_SHELLS = {"bash", "dash", "fish", "sh", "zsh", "ksh"}
INLINE_INTERPRETERS = {"node", "perl", "python", "python3", "ruby", "php"}


# Per-interpreter option grammar, read up to the script operand:
# (short options that run inline code, short options that take a value, long
# options that run inline code, long options that take a value, long options
# that load a module, inline when its value is a data: URL). A short value is
# NEXT (the rest of the cluster, else the next token), ATTACHED (the rest of
# the cluster only), ONE (exactly one character) or a set of characters it
# consumes before the cluster continues (perl -l[octal], -0[digits]). So
# `python3 -Wignore::DeprecationWarning`, `perl -pi -e`, `perl -lne` and
# `ruby -Ke` (EUC, not -e) parse the way each interpreter does. Versioned
# binaries (python3.12, perl5.36, php8.3, pypy3, nodejs) use their family.
NEXT, ATTACHED, ONE = "next", "attached", "one"
_OCTAL, _HEX = "01234567", "0123456789abcdefABCDEFxX"
INLINE_GRAMMAR = {
    "python": ("c", {"m": NEXT, "W": NEXT, "X": NEXT}, (), ("--check-hash-based-pycs",), ()),
    "node": ("ep", {"r": NEXT, "C": NEXT}, ("--eval", "--print"),
             ("--require", "--import", "--loader", "--experimental-loader", "--conditions", "--input-type",
              "--env-file", "--env-file-if-exists", "--inspect-port", "--debug-port", "--title",
              "--disable-warning", "--redirect-warnings", "--watch-path", "--test-reporter",
              "--test-reporter-destination", "--test-name-pattern", "--test-skip-pattern",
              "--test-concurrency", "--test-timeout", "--test-shard", "--run"),
             ("--require", "--import", "--loader", "--experimental-loader")),
    "perl": ("eE", {"I": NEXT, "m": ATTACHED, "M": ATTACHED, "F": ATTACHED, "i": ATTACHED, "x": ATTACHED,
                    "d": ATTACHED, "D": ATTACHED, "V": ATTACHED, "l": _OCTAL, "0": _HEX,
                    "C": "IOESioDALa0123456789"}, (), (), ()),
    "ruby": ("e", {"r": NEXT, "I": NEXT, "C": NEXT, "E": NEXT, "F": ATTACHED, "i": ATTACHED, "x": ATTACHED,
                   "W": ATTACHED, "K": ONE, "T": "0123456789", "0": _OCTAL},
             (), ("--enable", "--disable", "--encoding", "--external-encoding", "--internal-encoding", "--dump",
                  "--backtrace-limit", "--crash-report", "--parser"), ()),
    "php": ("rRBE", {char: NEXT for char in "cdfztFS"}, ("--run", "--process-begin", "--process-code", "--process-end"),
            ("--php-ini", "--define", "--file", "--process-file", "--zend-extension", "--rf", "--rc", "--re",
             "--rz", "--ri", "--server", "--docroot"), ()),
}
# Perl -M/-m text is spliced into `use MODULE ...;`, so anything beyond a
# module name and import list (`-M'strict; system 1'`) is inline code.
PERL_MODULE_RE = re.compile(r"-?[A-Za-z0-9_:.]+(?:=[A-Za-z0-9_:,.+-]*)?\Z")
# Long options that run inline code wherever they appear, script arguments
# included, as the exact -c/-e/--eval/-r tokens always were.
INLINE_LONG_ANYWHERE = {"node": ("--eval", "--print"),
                        "php": ("--run", "--process-begin", "--process-code", "--process-end")}


def interpreter_family(executable: str) -> str:
    match = re.fullmatch(r"(python|pypy|perl|php|ruby|nodejs|node)(?:[0-9][0-9.]*)?", executable)
    if match is None:
        return ""
    return {"pypy": "python", "nodejs": "node"}.get(match.group(1), match.group(1))


# Options that print and exit without reading a program (version, help,
# info). They count only when no other option is given: `ruby -v` alone
# prints the version, but `ruby -v -w` reads its program from stdin.
INLINE_QUERY = {
    "python": ("Vh?", ("--version", "--help", "--help-env", "--help-xoptions", "--help-all")),
    "node": ("vh", ("--version", "--help", "--v8-options", "--completion-bash")),
    "perl": ("vVh", ("--version", "--help")),
    "ruby": ("vh", ("--version", "--help", "--copyright")),
    "php": ("vhim", ("--version", "--help", "--info", "--modules", "--ini", "--rf", "--rc", "--re", "--rz", "--ri")),
}
# Options that run something other than a program text and never read one
# from stdin, whatever else is given: node's test runner and package.json
# script runner, php's built-in web server.
INLINE_RUNNERS = {"node": ("", ("--test", "--run")), "php": ("S", ("--server",))}
# Options whose value is the program file, so the program is not inline or on stdin.
INLINE_SCRIPT_OPTIONS = {"php": ("fF", ("--file", "--process-file"))}


def interpreter_program(family: str, argv: List[str]) -> str:
    """Where FAMILY's program comes from, reading its options in ARGV up to
    the script operand: "inline" (attached and clustered short forms such as
    `-c"code"`, `-Bc`, `-ne`, `--eval=`/`--print=` long forms, data: URL
    module loads), "script" (a program file), "module" (python -m),
    "query" (version, help or info output only) or "stdin" (`-`, or no
    program operand at all: a pipe, heredoc, here-string or redirect feeds
    it)."""
    inline_short, value_short, inline_long, value_long, loader_long = INLINE_GRAMMAR[family]
    query_short, query_long = INLINE_QUERY[family]
    script_short, script_long = INLINE_SCRIPT_OPTIONS.get(family, ("", ()))
    runner_short, runner_long = INLINE_RUNNERS.get(family, ("", ()))
    anywhere = INLINE_LONG_ANYWHERE.get(family, ())
    if any(token.partition("=")[0] in anywhere for token in argv[1:]):
        return "inline"
    query = other = False
    index = 1
    while index < len(argv):
        token = argv[index]
        index += 1
        if token == "-":
            return "stdin"
        if token == "--":
            return "script" if index < len(argv) else "stdin"
        if not token.startswith("-"):
            return "script"
        if token.startswith("--"):
            name, equals, value = token.partition("=")
            if name in inline_long:
                return "inline"
            if name in script_long:
                return "script"
            if name in runner_long:
                return "query"
            query, other = query or name in query_long, other or name not in query_long
            if name in value_long and not equals and index < len(argv):
                value = argv[index]
                index += 1
            if name in loader_long and value.startswith("data:"):
                return "inline"
            continue
        offset = 1
        while offset < len(token):
            char = token[offset]
            offset += 1
            if char in inline_short:
                return "inline"
            if char in script_short:
                return "script"
            if char in runner_short:
                return "query"
            query, other = query or char in query_short, other or char not in query_short
            arity = value_short.get(char)
            if arity is None:
                continue
            if arity == ONE:
                offset += 1
                continue
            if arity not in {NEXT, ATTACHED}:
                while offset < len(token) and token[offset] in arity:
                    offset += 1
                continue
            value = token[offset:]
            if not value and arity == NEXT and index < len(argv):
                value = argv[index]
                index += 1
            if family == "perl" and char in "mM" and value and not PERL_MODULE_RE.match(value):
                return "inline"
            if family == "node" and char == "r" and value.startswith("data:"):
                return "inline"
            if family == "python" and char == "m":
                return "module"  # the rest is the module's own argv
            break
    return "query" if query and not other else "stdin"


def interpreter_inline_code(family: str, argv: List[str]) -> bool:
    return interpreter_program(family, argv) in {"inline", "stdin"}


# Shell options that take a value: fish's short options (getopt), and each
# shell's long options that take the next token.
SHELL_VALUE_SHORT = {"fish": "dfop"}
SHELL_VALUE_LONG = {"bash": ("--rcfile", "--init-file"), "zsh": ("--emulate",),
                    "fish": ("--debug", "--features", "--debug-output", "--profile", "--profile-startup")}


def shell_inline_code(executable: str, argv: List[str]) -> bool:
    """A shell runs inline code from -c (any short cluster with c, anywhere,
    as before; fish also -C, --command and --init-command), or a program on
    stdin: -s, `-`/`--` with no script after it, or no script operand at all
    (`echo cmd | bash`, `bash <<EOF`). `bash script.sh`, `bash --version`
    and `bash -n script.sh` are not inline."""
    if any(len(token) > 1 and token[0] in "-+" and not token.startswith("--") and "c" in token[1:] for token in argv[1:]):
        return True
    if executable == "fish" and any(
            (len(token) > 1 and token[0] == "-" and not token.startswith("--") and "C" in token[1:])
            or token.partition("=")[0] in {"--command", "--init-command"} for token in argv[1:]):
        return True
    value_long = SHELL_VALUE_LONG.get(executable, ())
    query = other = False
    index = 1
    while index < len(argv):
        token = argv[index]
        index += 1
        if token in {"-", "--"}:
            return index >= len(argv)
        if token.startswith("--"):
            name, equals, _ = token.partition("=")
            query, other = query or name in {"--version", "--help"}, other or name not in {"--version", "--help"}
            if name in value_long and not equals:
                index += 1
            continue
        if len(token) > 1 and token[0] in "-+":
            other = True
            if token[0] == "-" and "s" in token[1:]:
                return True
            if executable == "fish":
                # getopt: a value option takes the rest of the cluster, else the next token
                for offset, char in enumerate(token[1:], 2):
                    if char in SHELL_VALUE_SHORT["fish"]:
                        index += 0 if offset < len(token) else 1
                        break
            else:
                # sh/bash/zsh/ksh: each o/O in a cluster takes the next word (`-ox pipefail`)
                index += token.count("o", 1) + token.count("O", 1)
            continue
        return False  # the script operand
    return not (query and not other)


# Launch prefixes that run a command given after their own options, unwrapped
# for the inline-code check only (parse_wrappers stays the general wrapper
# grammar): (flag short options, value short options, flag long options,
# value long options, short and long options after which no command runs,
# operands before the command). Shell keywords that precede a command
# (`! cmd`, `then cmd`, `do cmd`) unwrap the same way.
INLINE_LAUNCHERS = {
    "timeout": ("fpv", "ks", ("--foreground", "--preserve-status", "--verbose"), ("--kill-after", "--signal"),
                ("", ("--help", "--version")), 1),
    "nice": ("", "n", (), ("--adjustment",), ("", ("--help", "--version")), 0),
    "stdbuf": ("", "ioe", (), ("--input", "--output", "--error"), ("", ("--help", "--version")), 0),
    "ionice": ("t", "cn", ("--ignore",), ("--class", "--classdata"),
               ("pPu", ("--pid", "--pgid", "--uid", "--help", "--version")), 0),
    "setsid": ("cfw", "", ("--ctty", "--fork", "--wait"), (), ("", ("--help", "--version")), 0),
    "taskset": ("ac", "", ("--all-tasks", "--cpu-list"), (), ("p", ("--pid", "--help", "--version")), 1),
    "chrt": ("abdfiormRv", "TPD", ("--all-tasks", "--batch", "--deadline", "--fifo", "--idle", "--other", "--rr",
                                   "--reset-on-fork", "--max", "--verbose"),
             ("--sched-runtime", "--sched-period", "--sched-deadline"), ("p", ("--pid", "--help", "--version")), 1),
}
SHELL_KEYWORD_PREFIXES = {"!", "if", "then", "elif", "else", "do", "while", "until"}
FIND_EXEC_ACTIONS = {"-exec", "-execdir", "-ok", "-okdir"}


def inline_candidate(token: str) -> bool:
    name = Path(token).name
    return name in INLINE_SHELLS or name == "eval" or bool(interpreter_family(name))


def launcher_command(name: str, argv: List[str]) -> List[str]:
    """The command INLINE_LAUNCHERS[NAME] runs, read from its options. An
    option outside the reviewed grammar falls back to the first later shell
    or interpreter token, so an unknown option never hides inline code."""
    flag_short, value_short, flag_long, value_long, (none_short, none_long), operands = INLINE_LAUNCHERS[name]
    index = 1
    while index < len(argv):
        token = argv[index]
        if token == "--":
            index += 1
            break
        if token == "-" or not token.startswith("-"):
            break
        index += 1
        if token.startswith("--"):
            option, equals, _ = token.partition("=")
            if option in none_long:
                return []
            if option in flag_long:
                continue
            if option in value_long:
                index += 0 if equals else 1
                continue
            return launcher_fallback(argv, index)
        if name == "nice" and re.fullmatch(r"-[0-9]+", token):
            continue  # obsolete `nice -N`
        offset = 1
        while offset < len(token):
            char = token[offset]
            offset += 1
            if char in none_short:
                return []
            if char in flag_short:
                continue
            if char in value_short:
                if offset >= len(token):
                    index += 1
                break
            return launcher_fallback(argv, index)
    index += operands
    return argv[index:] if index < len(argv) else []


def launcher_fallback(argv: List[str], start: int) -> List[str]:
    for index in range(start, len(argv)):
        if inline_candidate(argv[index]):
            return argv[index:]
    return []


def inline_launches(segment: List[str]) -> List[List[str]]:
    """Every argv SEGMENT launches, after the parse_wrappers hops, shell
    keyword prefixes, INLINE_LAUNCHERS (`timeout 5 python3 -c ...`,
    `nice -n 5 bash -c ...`) and find -exec/-execdir/-ok/-okdir actions."""
    pending = [segment]
    out: List[List[str]] = []
    while pending:
        argv = unwrap_prefixes(pending.pop())
        if not argv:
            continue
        name = Path(argv[0]).name
        if name in SHELL_KEYWORD_PREFIXES:
            pending.append(argv[1:])
            continue
        if name in INLINE_LAUNCHERS:
            pending.append(launcher_command(name, argv))
            continue
        if name == "find":
            index = 1
            while index < len(argv):
                if argv[index] in FIND_EXEC_ACTIONS:
                    end = index + 1
                    while end < len(argv) and argv[end] not in {";", "+"}:
                        end += 1
                    pending.append(argv[index + 1 : end])
                    index = end
                index += 1
        out.append(argv)
    return out


def executor_inline_code(segment: List[str]) -> bool:
    """Inline shell or interpreter code anywhere SEGMENT launches it: the
    program text in argv (-c, -e, --eval, ...) or on stdin (a pipe, heredoc,
    here-string, `<` redirect or `-`). Running a script file is not inline."""
    for argv in inline_launches(segment):
        executable = Path(argv[0]).name
        if executable in INLINE_SHELLS:
            if shell_inline_code(executable, argv):
                return True
            continue
        family = interpreter_family(executable)
        if family:
            # The exact tokens are the earlier floor, still refused anywhere in
            # the argv; the per-interpreter grammar adds attached/clustered
            # forms and a program on stdin.
            if (any(token in {"-c", "-e", "--eval", "-r"} for token in argv[1:])
                    or interpreter_inline_code(family, argv)):
                return True
            continue
        if executable == "eval":
            return True
    return False


# gh 2.100.0 reviewed grammar. This is intentionally role-local: never teach
# candidate_path that arbitrary OWNER/NAME strings are not filesystem paths.
GH_REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
GH_MUTATIONS = {
    "run": {"rerun", "cancel", "delete"},
    "pr": {"create", "merge", "close", "comment", "review", "edit", "ready", "reopen", "lock", "unlock", "revert", "update-branch"},
    "workflow": {"run", "enable", "disable"},
    "release": {"create", "delete", "upload", "edit", "delete-asset"},
    "repo": {"create", "edit", "delete", "archive", "unarchive", "fork", "rename", "sync"},
}
# Option definitions are (canonical long name, short name, value kind).
# Only formatting values and reviewed repository slots escape path inference.
GH_FORMAT = [("json", "", "format"), ("jq", "q", "format"), ("template", "t", "format")]
GH_REPO = [("repo", "R", "repo")]
# These commands consume operands as data, rather than launching them. All
# other argv containing a literal gh executable are unsupported launch attempts
# (timeout/nice/find -exec included). Inline program strings remain outside the
# root policy's argv floor; this is not a general shell interpreter.
GH_DATA_COMMANDS = {"grep", "rg", "cat", "head", "tail", "echo", "printf", "wc", "ls", "sort", "uniq", "nl", "tr"}
GH_READ_OPTIONS = {
    ("run", "list"): GH_FORMAT + GH_REPO + [("all", "a", "bool"), ("branch", "b", "value"), ("commit", "c", "value"), ("created", "", "value"), ("event", "e", "value"), ("limit", "L", "number"), ("status", "s", "value"), ("user", "u", "value"), ("workflow", "w", "value")],
    ("run", "view"): GH_FORMAT + GH_REPO + [("attempt", "a", "number"), ("exit-status", "", "bool"), ("job", "j", "number"), ("log", "", "bool"), ("log-failed", "", "bool"), ("verbose", "v", "bool")],
    ("pr", "list"): GH_FORMAT + GH_REPO + [("app", "", "value"), ("assignee", "a", "value"), ("author", "A", "value"), ("base", "B", "value"), ("draft", "d", "bool"), ("head", "H", "value"), ("label", "l", "value"), ("limit", "L", "number"), ("search", "S", "value"), ("state", "s", "value")],
    ("pr", "view"): GH_FORMAT + GH_REPO + [("comments", "c", "bool")],
    ("pr", "diff"): GH_REPO + [("color", "", "value"), ("name-only", "", "bool"), ("patch", "", "bool")],
    ("pr", "checks"): GH_FORMAT + GH_REPO + [("required", "", "bool"), ("watch", "", "bool"), ("fail-fast", "", "bool"), ("interval", "i", "number")],
    ("workflow", "list"): GH_FORMAT + GH_REPO + [("all", "a", "bool"), ("limit", "L", "number")],
    ("workflow", "view"): GH_REPO + [("ref", "r", "value"), ("yaml", "y", "bool")],
    ("release", "list"): GH_FORMAT + GH_REPO + [("exclude-drafts", "", "bool"), ("exclude-pre-releases", "", "bool"), ("limit", "L", "number"), ("order", "O", "value")],
    ("release", "view"): GH_FORMAT + GH_REPO,
    ("repo", "view"): GH_FORMAT + [("branch", "b", "value")],
    ("api", ""): [("method", "X", "method"), ("field", "F", "field"), ("raw-field", "f", "raw-field"), ("input", "", "file"), ("jq", "q", "format"), ("template", "t", "format"), ("include", "i", "bool"), ("paginate", "", "bool"), ("slurp", "", "bool"), ("silent", "", "bool")],
}


def gh_endpoint(value: str) -> bool:
    path, _, query = value.partition("?")
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", path) or any(part in {"", ".", ".."} for part in path.rstrip("/").split("/")):
        return False
    if query and not re.fullmatch(r"[A-Za-z0-9_.%=&+,~-]+", query):
        return False
    parts = path.split("/")
    return ((len(parts) >= 4 and parts[0] == "repos" and GH_REPO_RE.fullmatch("/".join(parts[1:3])) is not None)
            or (len(parts) >= 3 and parts[0] == "repositories" and POSITIVE_RE.fullmatch(parts[1]) is not None))


def validate_orchestrator_gh(ctx: Context, tokens: List[str], command: str, tool_input: dict) -> str:
    """One literal builtin gh read; unsupported/mutating gh NEVER falls through.

    Explicit GET can transmit local files. Retain those as real path operands,
    including @file field values; confined coordinators use their existing
    containment, never reviewer grants. No network/config/alias lookup here.
    """
    def unsupported(reason: str) -> None:
        raise PolicyFailure("orchestrator.gh_unsupported", reason)

    if tokens[0] != "gh" or has_unquoted_expansion(command) or has_unquoted_glob(command):
        unsupported("gh requires one literal direct command without wrappers, expansion, composition or redirection")
    # shlex strips quotes. Raw scanning above distinguishes quoted jq | from a
    # shell pipe; do not run is_control over the resulting data values.
    if len(tokens) < 2:
        unsupported("gh requires an exact reviewed subcommand")
    group = tokens[1]
    verb = "" if group == "api" else (tokens[2] if len(tokens) > 2 else "")
    if verb in GH_MUTATIONS.get(group, set()):
        raise PolicyFailure("orchestrator.gh_mutation", "orchestrator gh mutations belong to the owning executor")
    spec = GH_READ_OPTIONS.get((group, verb))
    if spec is None:
        unsupported("gh subcommand is not read-only allowlisted (aliases and extensions are unsupported)")
    options = {}
    for name, short, kind in spec:
        options["--" + name] = (name, kind)
        if short:
            options["-" + short] = (name, kind)
    seen = set()
    positionals: List[str] = []
    paths: List[str] = []
    method = None
    fields = False
    index = 2 if group == "api" else 3
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token.startswith("-"):
            positionals.append(token)
            continue
        if token.startswith("--"):
            option, equals, value = token.partition("=")
            attached = bool(equals)
        else:
            option, value = token[:2], token[2:]
            attached = bool(value)
        if option not in options:
            unsupported("gh option is not read-only allowlisted: %s" % option)
        name, kind = options[option]
        if name in seen and kind not in {"field", "raw-field"}:
            unsupported("duplicate gh option is ambiguous: %s" % option)
        seen.add(name)
        if kind == "bool":
            if attached:
                unsupported("gh boolean options require their standalone spelling")
            continue
        if not attached:
            if index >= len(tokens) or tokens[index].startswith("-") and tokens[index] != "-":
                unsupported("gh option requires a literal value: %s" % option)
            value = tokens[index]
            index += 1
        if not value:
            unsupported("empty gh option value")
        if kind == "repo":
            if GH_REPO_RE.fullmatch(value) is None:
                unsupported("gh repository selector must be OWNER/NAME, never a filesystem path")
        elif kind == "method":
            if value != "GET":
                raise PolicyFailure("orchestrator.gh_mutation" if value.upper() != "GET" else "orchestrator.gh_unsupported",
                                    "orchestrator gh api requires the explicit method GET")
            method = value
        elif kind == "number":
            if POSITIVE_RE.fullmatch(value) is None:
                unsupported("gh numeric option requires a positive integer")
        elif kind in {"field", "raw-field"}:
            fields = True
            key, equals, data = value.partition("=")
            if not equals or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                unsupported("gh fields require a simple literal key=value")
            if kind == "field" and data.startswith("@"):
                filename = data[1:]
                if not filename or filename == "-" or any(c in filename for c in "$`*?{}["):
                    unsupported("gh field file must be a literal filename, not stdin or expansion")
                paths.append(filename if "/" in filename else "./" + filename)
            else:
                if kind == "field" and any(c in data for c in "{}"):
                    unsupported("gh field placeholders are unsupported")
                paths.append(data)
        elif kind == "file":
            fields = True
            if value == "-" or any(c in value for c in "$`*?{}["):
                unsupported("gh input must be a literal filename, not stdin or expansion")
            paths.append(value if "/" in value else "./" + value)
        elif kind != "format":
            paths.append(value)
    if group == "api":
        if fields and method is None:
            raise PolicyFailure("orchestrator.gh_mutation", "gh api fields/input imply POST unless GET is explicit")
        if len(positionals) != 1 or not gh_endpoint(positionals[0]):
            unsupported("gh api requires repos/OWNER/NAME/ or repositories/ID/ endpoint")
    elif (group, verb) == ("repo", "view"):
        if len(positionals) != 1 or GH_REPO_RE.fullmatch(positionals[0]) is None:
            unsupported("gh repo view requires a literal OWNER/NAME")
    else:
        if "repo" not in seen:
            unsupported("gh read requires an explicit OWNER/NAME repository selector")
        if len(positionals) > (0 if verb == "list" else 1):
            unsupported("unexpected gh positional operand")
        if group in {"run", "pr"} and any(POSITIVE_RE.fullmatch(p) is None for p in positionals):
            unsupported("gh run/pr selectors must be numeric in the reviewed grammar")
        paths.extend(positionals)
    if ctx.confined_orchestrator:
        bases = set()
        for key in ("cwd", "workdir"):
            value = tool_input.get(key)
            if isinstance(value, str) and value.strip():
                raw = Path(value.strip()).expanduser()
                bases.add(canonical(raw if raw.is_absolute() else ctx.pane_cwd / raw))
        if len(bases) > 1:
            raise PolicyFailure("executor.containment", "gh tool cwd and workdir disagree")
        base = next(iter(bases)) if bases else ctx.pane_cwd
        ensure_paths_within(["gh", "--"] + paths, base,
                            lambda p: within(p, ctx.pane_cwd) and not any(within(p, r) for r in ctx.message_roots),
                            "executor.containment")
    else:
        # Preserve conservative rejection of dynamic filesystem operands even
        # though root coordinators may read literal child files.
        for value in paths:
            candidate_path(value, ctx.pane_cwd, literal=True)
    return "orchestrator.gh_read"


# ---------------------------------------------------------------------------
# Lane ref floor (git.lane_ref)
# ---------------------------------------------------------------------------
#
# Environments on linked worktrees of one repository share every ref, the
# repository config and the stash. An environment that declares `branch`
# (required when it shares a git common dir) is a lane: its executor may
# write that one local branch and push only it, and every orchestrator is
# refused Git commands that would write any lane's branch. Like every shell
# rule here this reads argv: a script or build tool the pane runs can still
# invoke Git, so keep the release branch protected on the remote as well.

LANE_GIT_GLOBAL_FLAGS = frozenset({
    "--glob-pathspecs", "--icase-pathspecs", "--literal-pathspecs", "--no-advice", "--no-lazy-fetch",
    "--no-optional-locks", "--no-pager", "--no-replace-objects", "--noglob-pathspecs", "--paginate", "-P", "-p",
})
LANE_GIT_INFO_FLAGS = frozenset({"--version", "--help", "--html-path", "--man-path", "--info-path"})
# Subcommands that write no ref and no shared repository setting. Their
# operands stay under the ordinary executor containment.
LANE_GIT_FREE = frozenset("""
    add apply archive blame bundle cat-file check-attr check-ignore check-mailmap check-ref-format cherry
    clean clone column commit-tree count-objects describe diff diff-files diff-index diff-tree difftool
    for-each-ref format-patch fsck grep hash-object help init interpret-trailers log ls-files ls-remote
    ls-tree merge-base merge-file merge-tree mktree mv name-rev range-diff read-tree request-pull rerere
    restore rev-list rev-parse rm shortlog show show-branch show-ref status stripspace update-index var
    verify-commit verify-pack verify-tag version whatchanged write-tree
""".split())
# Subcommands with a safe subset; the rest write shared config, hooks or
# the shared object and module stores.
LANE_GIT_SUBSETS = {
    "lfs": frozenset({"checkout", "env", "fetch", "fsck", "logs", "ls-files", "pointer", "pull", "status", "track", "untrack", "version"}),
    "submodule": frozenset({"foreach", "status", "summary"}),
}
# Programs that run the command they are given: a git argv after one of
# them is judged like a direct one.
LANE_GIT_RUNNERS = frozenset({"chrt", "find", "flock", "ionice", "nice", "setsid", "stdbuf", "taskset", "timeout", "unbuffer", "watch"})
# Subcommands that write the branch HEAD is on: allowed while HEAD is the
# lane branch or detached.
LANE_GIT_HEAD_WRITERS = frozenset({"am", "bisect", "cherry-pick", "commit", "merge", "pull", "rebase", "reset", "revert"})
LANE_GIT_REFUSED = {
    "tag": "tags are shared by every lane; tag releases from the integration step",
    "stash": "the stash is shared by every worktree of the repository; commit work in progress on the lane branch",
    "worktree": "worktrees are created and removed by the user or the root coordinator",
    "notes": "notes refs are shared by every lane",
    "replace": "replace refs are shared by every lane",
    "reflog": "reflog expiry and deletion reach other lanes' refs",
    "remote": "remotes are shared repository config",
    "config": "the repository config is shared by every lane",
    "symbolic-ref": "a symbolic ref can point HEAD at another branch",
    "sparse-checkout": "sparse-checkout setup writes shared repository config",
}
LANE_GIT_MAINTENANCE = frozenset({"fast-import", "filter-branch", "filter-repo", "gc", "http-push", "maintenance",
                                  "pack-refs", "prune", "prune-packed", "receive-pack", "repack", "send-pack"})
LANE_GIT_ENV_RE = re.compile(r"\AGIT_[A-Za-z0-9_]*=")
LANE_ENV_BUILTINS = frozenset({"export", "declare", "typeset", "readonly", "local"})
LANE_PUSH_FLAGS = frozenset({"-u", "--set-upstream", "-n", "--dry-run", "-q", "--quiet", "-v", "--verbose", "--porcelain",
                             "--progress", "--no-progress", "--verify", "--no-verify", "--atomic", "--no-atomic", "--no-signed",
                             "-4", "--ipv4", "-6", "--ipv6", "--no-recurse-submodules", "--recurse-submodules=check",
                             "--recurse-submodules=no"})
LANE_FETCH_VALUES = frozenset({"--depth", "--deepen", "--shallow-since", "--shallow-exclude", "-j", "--jobs", "-o",
                               "--server-option", "--negotiation-tip", "-s", "--strategy", "-X", "--strategy-option"})
LANE_FETCH_REFUSED = ("--upload-pack", "--refmap", "--update-head-ok", "-u")
LANE_REBASE_VALUES = frozenset({"--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec"})
LANE_CONFIG_READ_FLAGS = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color", "--get-colorbool", "-l", "--list"})
LANE_CONFIG_VALUES = frozenset({"-f", "--file", "--blob", "--type", "--default", "--comment", "--value", "--url"})
LANE_CONFIG_WRITE = frozenset({"--add", "--unset", "--unset-all", "--replace-all", "--rename-section", "--remove-section", "-e", "--edit",
                               "set", "unset", "rename-section", "remove-section", "edit"})


def worktree_git_dir(root: Path) -> Optional[Path]:
    """The git dir of the checkout at ROOT (`.git`, or the gitdir a linked
    worktree's `.git` file names), or None."""
    marker = root / ".git"
    try:
        if marker.is_symlink():
            return None
        if marker.is_dir():
            return marker
        if not marker.is_file():
            return None
        with marker.open("r", encoding="utf-8") as handle:
            first = handle.readline(4096).strip()
    except (OSError, UnicodeError):
        return None
    if not first.startswith("gitdir:"):
        return None
    gitdir = Path(first[len("gitdir:"):].strip())
    if not str(gitdir):
        return None
    return gitdir if gitdir.is_absolute() else root / gitdir


def worktree_head(root: Path) -> Optional[str]:
    """The branch HEAD of the checkout at ROOT is on, "" when HEAD is
    detached, None when it cannot be read."""
    gitdir = worktree_git_dir(root)
    if gitdir is None:
        return None
    try:
        with (gitdir / "HEAD").open("r", encoding="utf-8") as handle:
            text = handle.read(4096).strip()
    except (OSError, UnicodeError):
        return None
    if text.startswith("ref: refs/heads/"):
        return text[len("ref: refs/heads/"):]
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", text):
        return ""
    return None


def lane_refusal(ctx: Context, what: str, why: str) -> PolicyFailure:
    return PolicyFailure("git.lane_ref", "%s: environment %s may write only its branch %s; %s" % (what, ctx.environment, ctx.lane_branch, why))


def lane_own(ctx: Context, word: str) -> bool:
    return word in {ctx.lane_branch, "refs/heads/" + ctx.lane_branch, "heads/" + ctx.lane_branch}


def lane_head_check(ctx: Context, what: str) -> None:
    head = worktree_head(ctx.pane_cwd)
    if head is None:
        raise lane_refusal(ctx, what, "HEAD of %s cannot be read" % ctx.pane_cwd)
    if head not in {"", ctx.lane_branch}:
        raise lane_refusal(ctx, what, "this checkout is on %s; run git switch %s first" % (head, ctx.lane_branch))


def lane_env_assignments(ctx: Context, segment: List[str]) -> None:
    """GIT_* variables (GIT_DIR, GIT_COMMON_DIR, GIT_CONFIG_*, ...) point Git at
    another repository or config; a lane executor may not set them, as a
    command prefix, through env, or with export and its relatives."""
    argv = unwrap_prefixes(segment)
    words = list(segment)
    builtin = bool(argv) and Path(argv[0]).name in LANE_ENV_BUILTINS
    if argv and not builtin:
        for token in argv[1:]:
            if token in words:
                words.remove(token)  # the command's own arguments are data
    for word in words:
        if LANE_GIT_ENV_RE.match(word) or (builtin and re.fullmatch(r"GIT_[A-Za-z0-9_]*", word)):
            raise lane_refusal(ctx, word.split("=", 1)[0], "GIT_* variables can point Git at another repository")


def lane_refspec_dst(ctx: Context, what: str, refspec: str, remote_tracking_ok: bool) -> None:
    forced = refspec.startswith("+")
    spec = refspec[1:] if forced else refspec
    if ":" not in spec:
        return
    dst = spec.split(":", 1)[1]
    if not dst:
        return  # fetch into FETCH_HEAD only
    if remote_tracking_ok and dst.startswith("refs/remotes/"):
        return
    if lane_own(ctx, dst) and not forced:
        return
    raise lane_refusal(ctx, what, "refspec %s writes %s" % (refspec, dst))


def lane_fetch_like(ctx: Context, sub: str, rest: List[str]) -> None:
    what = "git " + sub
    positionals: List[str] = []
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if token == "--":
            positionals += rest[index:]
            break
        if token in LANE_FETCH_REFUSED or any(token.startswith(option + "=") for option in LANE_FETCH_REFUSED if option.startswith("--")):
            raise lane_refusal(ctx, what, "%s can write local branches" % token.split("=", 1)[0])
        if token in LANE_FETCH_VALUES:
            index += 1
            continue
        if token.startswith("-"):
            continue
        positionals.append(token)
    for refspec in positionals[1:]:
        lane_refspec_dst(ctx, what, refspec, remote_tracking_ok=True)


def lane_push(ctx: Context, rest: List[str]) -> None:
    positionals: List[str] = []
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if token == "--":
            positionals += rest[index:]
            break
        if token in {"-o", "--push-option"}:
            index += 1
            continue
        if token.startswith("--push-option="):
            continue
        if token.startswith("-"):
            if token in LANE_PUSH_FLAGS:
                continue
            raise lane_refusal(ctx, "git push " + token, "only a normal push of the lane branch is allowed (no force, delete, --all, --mirror or --tags)")
        positionals.append(token)
    if len(positionals) < 2:
        raise lane_refusal(ctx, "git push", "name the remote and the lane branch: git push REMOTE %s" % ctx.lane_branch)
    if not GIT_REMOTE_NAME_RE.fullmatch(positionals[0]):
        raise lane_refusal(ctx, "git push " + positionals[0], "push to a configured remote by name")
    for refspec in positionals[1:]:
        if refspec.startswith("+"):
            raise lane_refusal(ctx, "git push " + refspec, "a leading + forces the push")
        if ":" in refspec:
            src, dst = refspec.split(":", 1)
            if not src:
                raise lane_refusal(ctx, "git push " + refspec, "an empty source deletes the remote ref")
            if lane_own(ctx, dst) and not has_glob_char(src):
                continue
            raise lane_refusal(ctx, "git push " + refspec, "the destination must be %s" % ctx.lane_branch)
        if lane_own(ctx, refspec):
            continue
        if refspec == "HEAD" and worktree_head(ctx.pane_cwd) == ctx.lane_branch:
            continue
        raise lane_refusal(ctx, "git push " + refspec, "push only %s" % ctx.lane_branch)


def lane_switch(ctx: Context, sub: str, rest: List[str], cwd: Path) -> None:
    """checkout and switch: creating, resetting or attaching to any branch but
    the lane's is refused; restoring files and detaching are not."""
    create_short = "bB" if sub == "checkout" else "cC"
    create_long = {"--orphan"} | ({"--create", "--force-create"} if sub == "switch" else set())
    created: Optional[str] = None
    detach = track = patch = False
    positionals: List[str] = []
    paths: Optional[List[str]] = None
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if paths is not None:
            paths.append(token)
            continue
        if token == "--":
            paths = []
            continue
        if token == "--ignore-other-worktrees":
            raise lane_refusal(ctx, "git %s %s" % (sub, token), "it lifts Git's own guard on other worktrees' branches")
        if token in create_long or (len(token) == 2 and token[0] == "-" and token[1] in create_short):
            if index >= len(rest):
                raise lane_refusal(ctx, "git %s %s" % (sub, token), "the new branch name is missing")
            created = rest[index]
            index += 1
            continue
        if any(token.startswith(option + "=") for option in create_long):
            created = token.split("=", 1)[1]
            continue
        if token.startswith("-") and not token.startswith("--") and len(token) > 2:
            if token[1] in create_short:
                created = token[2:]
                continue
            if any(letter in create_short for letter in token[1:]):
                raise lane_refusal(ctx, "git %s %s" % (sub, token), "spell the branch option on its own")
        if token == "--detach" or (sub == "switch" and token == "-d"):
            detach = True
            continue
        if token in {"-t", "--track"} or token.startswith("--track="):
            track = True
            continue
        if sub == "checkout" and token in {"-p", "--patch"}:
            patch = True
            continue
        if token.startswith("-"):
            continue
        positionals.append(token)
    what = "git " + sub
    if created is not None:
        if created != ctx.lane_branch:
            raise lane_refusal(ctx, "%s %s" % (what, created), "create or reset only %s" % ctx.lane_branch)
        return
    if detach:
        return
    if track:
        raise lane_refusal(ctx, what + " --track", "it creates a local branch; use -%s %s --track" % (create_short[0], ctx.lane_branch))
    if sub == "checkout":
        if paths:
            return  # restore paths, HEAD stays
        if paths is None and (patch or not positionals or len(positionals) > 1):
            return  # patch mode, a no-op, or TREE-ISH PATH...
        if paths is None and os.path.lexists(str(cwd / positionals[0])):
            return  # a path (Git refuses a name that is both)
    target = positionals[0] if positionals else ""
    if lane_own(ctx, target):
        return
    raise lane_refusal(ctx, "%s %s" % (what, target or "(no branch)"),
                       "switching leaves the lane branch; use git switch --detach REV to inspect another revision")


def lane_branch_write(ctx: Context, rest: List[str]) -> None:
    mode = "create"
    names: List[str] = []
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if token == "--":
            names += rest[index:]
            break
        if token in {"-m", "-M", "--move", "-c", "-C", "--copy"}:
            raise lane_refusal(ctx, "git branch " + token, "renaming or copying branches reaches other lanes' names")
        if token in {"-d", "-D", "--delete"}:
            mode = "delete"
            continue
        if token in {"-u", "--set-upstream-to"}:
            index += 1
            mode = "upstream"
            continue
        if token.startswith("--set-upstream-to=") or token in {"--unset-upstream", "--edit-description"}:
            mode = "upstream"
            continue
        if token == "--recurse-submodules":
            raise lane_refusal(ctx, "git branch " + token, "it writes branches in submodules")
        if token.startswith("-") and not token.startswith("--") and len(token) > 2:
            letters = set(token[1:])
            if letters & set("mMcCu"):
                raise lane_refusal(ctx, "git branch " + token, "spell the branch option on its own")
            if letters & set("dD"):
                mode = "delete"
            continue
        if token.startswith("-"):
            continue
        names.append(token)
    if mode == "upstream" and not names:
        lane_head_check(ctx, "git branch")
        return
    if mode == "delete":
        raise lane_refusal(ctx, "git branch " + " ".join(rest), "no executor deletes a branch")
    if mode in {"create", "upstream"} and names and lane_own(ctx, names[0]) and len(names) <= (2 if mode == "create" else 1):
        return
    raise lane_refusal(ctx, "git branch " + " ".join(rest), "change only %s" % ctx.lane_branch)


def lane_rebase(ctx: Context, rest: List[str]) -> None:
    positionals: List[str] = []
    root = False
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if token == "--update-refs":
            raise lane_refusal(ctx, "git rebase --update-refs", "it moves every branch that points into the rebased commits")
        if token in LANE_REBASE_VALUES:
            index += 1
            continue
        if token == "--root":
            root = True
            continue
        if token.startswith("-"):
            continue
        positionals.append(token)
    branch = positionals[0] if root and positionals else positionals[1] if len(positionals) > 1 else None
    if branch is not None and not lane_own(ctx, branch):
        raise lane_refusal(ctx, "git rebase ... " + branch, "rebase only %s" % ctx.lane_branch)


def lane_config_read(rest: List[str]) -> bool:
    positionals: List[str] = []
    read_flag = False
    index = 0
    while index < len(rest):
        token = rest[index]
        index += 1
        if token in LANE_CONFIG_WRITE or token.split("=", 1)[0] in LANE_CONFIG_WRITE:
            return False
        if token in LANE_CONFIG_READ_FLAGS:
            read_flag = True
            continue
        if token in LANE_CONFIG_VALUES:
            index += 1
            continue
        if token.startswith("-"):
            continue
        positionals.append(token)
    if positionals and positionals[0] in {"get", "list"}:
        return True
    return read_flag or len(positionals) == 1


def lane_git_floor(ctx: Context, argv: List[str], cwd: Path) -> None:
    """The lane executor's Git floor (git.lane_ref) for one git ARGV running
    in CWD."""
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in LANE_GIT_GLOBAL_FLAGS:
            index += 1
            continue
        if token == "-C":
            index += 2  # the directory is a path operand under containment
            continue
        if token.startswith("-C") and len(token) > 2:
            index += 1
            continue
        if token in LANE_GIT_INFO_FLAGS:
            return
        if token.startswith("-"):
            raise lane_refusal(ctx, "git " + token, "this global option can point Git at another repository, worktree or config")
        break
    if index >= len(argv):
        return
    sub = argv[index]
    rest = argv[index + 1 :]
    what = "git " + sub
    if git_is_read_only(argv) or sub in LANE_GIT_FREE:
        return
    if sub in LANE_GIT_MAINTENANCE:
        raise lane_refusal(ctx, what, "repository maintenance and history rewriting belong to the integration step")
    if sub in LANE_GIT_SUBSETS:
        if rest and rest[0] in LANE_GIT_SUBSETS[sub]:
            return
        raise lane_refusal(ctx, what + (" " + rest[0] if rest else ""), "only git %s %s are reviewed for lanes" % (sub, ", ".join(sorted(LANE_GIT_SUBSETS[sub]))))
    if sub == "config" and lane_config_read(rest):
        return
    if sub == "stash" and rest and rest[0] in {"list", "show"}:
        return
    if sub == "worktree" and rest and rest[0] == "list":
        return
    if sub == "notes" and (not rest or rest[0] in {"list", "show"}):
        return
    if sub == "replace" and (not rest or rest[0] in {"-l", "--list"} or rest[0].startswith("--format=")):
        return
    if sub == "symbolic-ref" and not any(t in {"-d", "--delete", "-m"} for t in rest) and len([t for t in rest if not t.startswith("-")]) == 1:
        return
    if sub in LANE_GIT_REFUSED:
        raise lane_refusal(ctx, what, LANE_GIT_REFUSED[sub])
    if sub == "push":
        lane_push(ctx, rest)
        return
    if sub == "fetch":
        lane_fetch_like(ctx, sub, rest)
        return
    if sub in {"checkout", "switch"}:
        lane_switch(ctx, sub, rest, cwd)
        return
    if sub == "branch":
        lane_branch_write(ctx, rest)
        return
    if sub == "update-ref":
        options = [t for t in rest if t.startswith("-")]
        operands = [t for i, t in enumerate(rest) if not t.startswith("-") and not (i and rest[i - 1] == "-m")]
        if all(t in {"-m", "--no-deref", "--create-reflog"} for t in options) and 2 <= len(operands) <= 3 and operands[0] == "refs/heads/" + ctx.lane_branch:
            return
        raise lane_refusal(ctx, what, "update only refs/heads/%s" % ctx.lane_branch)
    if sub in LANE_GIT_HEAD_WRITERS:
        lane_head_check(ctx, what)
        if sub == "pull":
            lane_fetch_like(ctx, sub, rest)
        elif sub == "rebase":
            lane_rebase(ctx, rest)
        elif sub == "bisect" and len(rest) > 1 and rest[0] == "reset" and not lane_own(ctx, rest[1]):
            raise lane_refusal(ctx, "git bisect reset " + rest[1], "return to %s" % ctx.lane_branch)
        return
    raise lane_refusal(ctx, what, "this subcommand is not on the lane floor's reviewed list; spell aliases out")


def lane_names(ctx: Context, word: str) -> bool:
    for part in word.lstrip("+").split(":"):
        for branch in ctx.lane_branches:
            if part in {branch, "refs/heads/" + branch, "heads/" + branch}:
                return True
    return False


def orchestrator_lane_refs(ctx: Context, segment: List[str]) -> None:
    """An orchestrator never writes a lane's branch: those belong to that
    lane's executor. Reads (log, diff, merge from a lane) stay free."""
    argv = unwrap_prefixes(segment)
    if not argv or Path(argv[0]).name != "git" or git_is_read_only(argv):
        return
    sub_index, _, _, _, _ = git_globals(argv)
    if sub_index is None:
        words = argv[1:]
        sub = ""
    else:
        sub = argv[sub_index]
        words = argv[sub_index + 1 :]
        if sub == "checkout" and "--" in words and words.index("--") < len(words) - 1:
            return  # restores files from a revision
        if sub in {"fetch", "pull"}:
            words = [w for w in words if ":" in w]
        elif sub not in {"branch", "checkout", "switch", "update-ref", "symbolic-ref", "reflog", "worktree", "tag", "notes", "replace", "rebase"}:
            return
        elif sub == "rebase":
            positionals = [w for w in words if not w.startswith("-")]
            words = positionals[1:2]
    for word in words:
        if lane_names(ctx, word):
            raise PolicyFailure("git.lane_ref", "git %s %s: lane branches are written only by their own lane's executor" % (sub, word))


def lane_executor_segment(ctx: Context, segment: List[str], cwd: Path) -> None:
    """Apply the lane floor to one segment of a lane executor's command."""
    lane_env_assignments(ctx, segment)
    argv = unwrap_prefixes(segment)
    if not argv:
        return
    exec_cwd = segment_exec_cwd(segment, cwd)
    if Path(argv[0]).name == "git":
        lane_git_floor(ctx, argv, exec_cwd)
    elif Path(argv[0]).name in LANE_GIT_RUNNERS:
        for index in range(1, len(argv)):
            if Path(argv[index]).name == "git":
                lane_git_floor(ctx, argv[index:], exec_cwd)
                break


def validate_bash(ctx: Context, command: str, tool_input: dict, hook_cwd: Optional[str] = None) -> Optional[str]:
    if ctx.semantic_role != "orchestrator" or ctx.confined_orchestrator:
        if tool_input.get("dangerouslyDisableSandbox") is True or tool_input.get("with_escalated_permissions") is True:
            raise PolicyFailure("shell.sandbox_escape", "child roles cannot request a sandbox/approval escape")
    validate_tool_workdir(ctx, tool_input)
    reviewer_base = ctx.pane_cwd
    if ctx.semantic_role in {"reviewer", "executor"}:
        bases = set()
        for key in ("cwd", "workdir"):
            value = tool_input.get(key)
            if isinstance(value, str) and value.strip():
                raw = Path(value.strip()).expanduser()
                bases.add(canonical(raw if raw.is_absolute() else ctx.pane_cwd / raw))
        if len(bases) > 1:
            if ctx.semantic_role == "reviewer":
                raise PolicyFailure("reviewer.path", "reviewer tool cwd and workdir disagree")
            reviewer_base = None  # Ambiguous base cannot authorize extra reads.
        elif bases:
            reviewer_base = bases.pop()
            if not reviewer_base.is_dir():
                if ctx.semantic_role == "reviewer":
                    raise PolicyFailure("reviewer.path", "reviewer tool workdir must be an existing directory")
                reviewer_base = None
    if not command.strip():
        raise PolicyFailure("bash.command", "active harness received an empty shell command")
    tokens = parse_shell(command)
    if not tokens:
        raise PolicyFailure("bash.command", "active harness received no shell argv")
    # ONE wrapper grammar for EVERY role, applied to every segment before any
    # other classification: privilege wrappers (sudo/doas/su/runuser/pkexec)
    # and unsupported/dynamic wrapper options (exec -a/-l, nohup --, time -o,
    # env -S/--split-string, ...) fail closed here, so no later classifier
    # ever sees a re-parsed or privileged argv.
    # A newline ends a command for the shell but not for parse_shell, so the
    # floor also reads the line-split form (heredoc bodies dropped). Both
    # parses must pass: the second can only narrow what the first allows.
    line_tokens = parse_shell(command_lines(command)) if "\n" in command else tokens
    for segment in segments(tokens) + (segments(line_tokens) if line_tokens is not tokens else []):
        parse_wrappers(segment)
    # No permission-widening escape hatch for ANY role: the engine refuses
    # these flags in runtimes.*.args, and a nested agent launched with them
    # from a pane would escape every floor above.
    for index, token in enumerate(tokens):
        if token in ESCAPE_FLAG_TOKENS or token.startswith(("--permission-mode=bypassPermissions", "--dangerously-")):
            raise PolicyFailure("shell.sandbox_escape", "sandbox/approval/permission escape flags are outside strict-v1: %s" % token)
        if token == "--permission-mode" and index + 1 < len(tokens) and tokens[index + 1] == "bypassPermissions":
            raise PolicyFailure("shell.sandbox_escape", "sandbox/approval/permission escape flags are outside strict-v1: bypassPermissions")

    base = ctx.pane_cwd
    if isinstance(hook_cwd, str) and hook_cwd.strip():
        base = canonical(base / Path(hook_cwd).expanduser())
    bases = {canonical(base / Path(value).expanduser()) for key in ("cwd", "workdir")
             for value in (tool_input.get(key),) if isinstance(value, str) and value.strip()} or {base}
    if ctx.peers:
        # Peers: identity overrides are refused for every role, before any
        # route classifier can judge the same command by its argv alone.
        peers_identity_override(tokens)
        if line_tokens is not tokens:
            peers_identity_override(line_tokens)
        if ctx.semantic_role == "orchestrator":
            peers_tmux(ctx, command, tokens)

    # Installed-helper invocations are gated identically for EVERY role: exact
    # selected provenance, one literal segment, reviewed argv grammar, and
    # per-operation scope. Chat recipients are independent of task ownership.
    helper = helper_invocation(ctx, tokens, command)
    if helper is None:
        for shell_cwd in bases:
            check_shell_targets(ctx, command, shell_cwd)
    peer_shells = []
    if ctx.semantic_role == "orchestrator":
        words = parse_shell(command_lines(command) if "\n" in command else command, peer_paths=True)
        peer_shells = [(words, shell_cwd) for shell_cwd in bases]
        if ctx.peers or (ctx.task_ledger is not None and helper is None):
            for words, shell_cwd in peer_shells:
                check_peer_writes(ctx, words, shell_cwd, state=True)
    if helper is not None:
        if ctx.semantic_role == "reviewer" and reviewer_base != ctx.pane_cwd:
            raise PolicyFailure("helper.workdir", "reviewer helpers require the configured pane cwd")
        if (helper[0] == "knowledge" and bases != {ctx.pane_cwd}
                and (helper[1] == "find-knowledge.sh"
                     or (helper[1] == "doctor.sh" and helper[2][:1] == ["--verify"]))):
            raise PolicyFailure("helper.workdir", "knowledge readers require the configured pane cwd")
        validate_helper(ctx, *helper)
        return
    bypass = child_transport_bypass(tokens, ctx.semantic_role != "orchestrator" or bool(ctx.environment))
    if bypass is not None:
        raise PolicyFailure("routing.master", "coordination transport may only run as the selected session-chat helper (%s)" % bypass)
    if ctx.semantic_role != "orchestrator":
        lifecycle = child_lifecycle_bypass(tokens)
        if lifecycle is not None:
            raise PolicyFailure("coordination.write", "workspace lifecycle is an orchestrator operation in strict-v1 (%s)" % lifecycle)
    else:
        orchestrator_lifecycle_routes(ctx, tokens)
        if line_tokens is not tokens:
            orchestrator_lifecycle_routes(ctx, line_tokens)

    if ctx.semantic_role == "orchestrator":
        # shlex otherwise folds newlines into whitespace. Detection must also
        # see a gh command after a newline, or a continued executable spelling;
        # normalization only detects attempts, never authorizes execution.
        gh_detection = parse_shell(command.replace("\\\n", "").replace("\n", ";"))
        for segment in segments(gh_detection):
            argv = unwrap_prefixes(segment)
            if argv and (Path(argv[0]).name == "gh" or (
                Path(argv[0]).name not in GH_DATA_COMMANDS and any(Path(t).name == "gh" for t in argv[1:])
            )):
                return validate_orchestrator_gh(ctx, tokens, command, tool_input)

    if ctx.semantic_role == "reviewer":
        return validate_reviewer_exact(ctx, command, reviewer_base)
    if ctx.semantic_role == "executor" and reviewer_base is not None:
        # Selected plugin content and grants authorize only the existing
        # single-command read grammar, even when read_paths is empty.
        # Never widen arbitrary executor operands or native edit authority.
        try:
            read_rule = validate_reviewer_read(tokens, command, ctx, reviewer_base)
        except PolicyFailure as exc:
            if exc.rule.startswith("coordination.message"):
                raise
            pass  # Ordinary in-checkout executor commands retain their floor.
        else:
            return read_rule
    if ctx.semantic_role == "executor" or ctx.confined_orchestrator:
        # Executor containment for arbitrary shell: no inline shell/interpreter
        # code (an unreadable escape hatch), no operand that only exists after
        # a shell expansion, no operand feeder (xargs), and every path-like
        # operand -- including bare . / .. / ~, quoted paths with spaces, and
        # every cd/pushd target tracked across the composed command -- must
        # resolve inside the configured child cwd (absolute, traversal, and
        # symlink forms alike). Claude has no filesystem sandbox of its own,
        # so this floor is enforced identically on both providers.
        if has_expansion(command):
            raise PolicyFailure("path.dynamic", "executor operands must be literal; shell expansion cannot be resolved by the policy")
        if has_unquoted_glob(command, bare_pair=True):
            raise PolicyFailure("path.dynamic", "unquoted glob/brace expansion produces operands the policy cannot resolve; quote the pattern or name the files")
        # H1 call site 2/2 (executor floor): has_unquoted_glob(command,
        # bare_pair=True) above was False for the full raw command, a superset
        # of every segment's raw text, so each segment's `*?{}[` is quoted or
        # escaped, or is a bare `{}` argument word. Both reach the program as
        # the literal token `{}`, so the token below is the one the quoted
        # '{}' produces. The permission is used only by the two per-segment
        # path checks below.
        quoted_globs = True
        floor_base = (reviewer_base or ctx.pane_cwd) if ctx.semantic_role == "executor" else ctx.pane_cwd
        walks = [walk_segments(tokens, floor_base)]
        if line_tokens is not tokens:
            walks.append(walk_segments(line_tokens, floor_base))
        for segment, cwd, after in itertools.chain(*walks):
            if ctx.semantic_role == "executor":
                message_read_guard(ctx, segment, cwd, globs_quoted=quoted_globs)
                if ctx.lane_branch:
                    lane_executor_segment(ctx, segment, cwd)
            if ctx.semantic_role == "orchestrator" and command_basename(segment) == "git" and not git_is_read_only(segment):
                raise PolicyFailure("orchestrator.git", "local coordinator Git mutations belong to its executor")
            if executor_inline_code(segment):
                raise PolicyFailure("executor.inline_code", "executor inline shell/interpreter code is outside strict-v1 containment")
            if command_basename(segment) == "xargs":
                raise PolicyFailure("executor.containment", "xargs feeds unresolvable operands to a command; outside strict-v1 containment")
            if not within(after, ctx.pane_cwd):
                raise PolicyFailure("executor.containment", "cd target escapes the configured child cwd")
            ensure_paths_within(segment, cwd, lambda p: within(p, ctx.pane_cwd) and not any(
                within(p, root) for root in ctx.message_roots), "executor.containment", globs_quoted=quoted_globs)
        return

    # Orchestrator: shell is free apart from three floor rules. (1) It never
    # pushes: pushes go through the owning executor and the project's own
    # release gate (shared adopter rule). (2) A mutating (non read-only)
    # segment that names a child root, or that RUNS inside one after a cd,
    # is refused. (3) Git never writes a declared lane branch (git.lane_ref).
    if ctx.lane_branches:
        for segment in segments(tokens) + (segments(line_tokens) if line_tokens is not tokens else []):
            orchestrator_lane_refs(ctx, segment)
    for segment, cwd, after in walk_segments(tokens, ctx.pane_cwd):
        argv = unwrap_prefixes(segment)
        if argv and Path(argv[0]).name == "git":
            try:
                sub, _ = git_subcommand(argv)
            except PolicyFailure:
                sub = "push" if "push" in argv[1:] else ""
            if sub == "push":
                raise PolicyFailure("orchestrator.push", "orchestrator cannot run git push; route it to the owning executor")
        exec_cwd = segment_exec_cwd(segment, cwd)
        orchestrator_guard = ctx.guards.get("orchestrator", {})
        if orchestrator_guard.get("deny_child_chdir") is True and (
            orchestrator_in_child(ctx, after) or orchestrator_in_child(ctx, exec_cwd)
        ):
            raise PolicyFailure("orchestrator.child_chdir", "orchestrator cannot change its execution directory into a child repository")
    for words, shell_cwd in peer_shells:
        check_peer_writes(ctx, words, shell_cwd, state=False)


def own_message_draft(ctx: Context, raw: Path, path: Path) -> bool:
    """Native edits may address only this pane's drafts, never transport state.
    Grants and identity come from the validated plan, not inherited store paths.
    Checks are not an atomic sandbox against concurrent same-uid filesystem swaps.
    """
    if not DRAFT_NAME_RE.fullmatch(path.name):
        return False
    for root in ctx.message_roots:
        drafts = root / "drafts"
        parent = drafts / ctx.pane_name
        if path.parent != parent:
            continue
        try:
            if any(p.is_symlink() for p in (drafts, parent, raw)):
                return False
            if any(p.exists() and not p.is_dir() for p in (drafts, parent)):
                return False
            if path.exists():
                info = path.stat()
                if not path.is_file() or info.st_nlink != 1 or info.st_uid != os.getuid():
                    return False
        except OSError:
            return False
        return True
    return False


def validate_edit(ctx: Context, tool_input: dict, payload: dict) -> None:
    targets = edit_targets(tool_input)
    if not targets:
        raise PolicyFailure("edit.path", "active harness could not identify an edit target")
    base = ctx.pane_cwd
    for key in ("workdir", "cwd"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            base = canonical(Path(value.strip()))
            break
    else:
        value = payload.get("cwd")
        if isinstance(value, str) and value.strip():
            base = canonical(Path(value.strip()))
    resolved = []
    ledger = peers_task_ledger(ctx) if ctx.semantic_role == "orchestrator" else None
    for value in sorted(targets):
        raw = Path(value).expanduser()
        raw = raw if raw.is_absolute() else base / raw
        path = canonical(raw)
        if ledger is not None and (peer_within(path, ledger) or (raw.is_symlink() and peer_within(canonical(raw.parent), ledger))):
            raise PolicyFailure("orchestrator.state_write", "the scheduler task ledger is written only by the scheduler helpers: %s" % value)
        resolved.append((value, raw, path))
    if ctx.semantic_role in {"reviewer", "executor"} or ctx.confined_orchestrator:
        # Check the lexical path as well: a symlink under the messages grant
        # must not fall through to ordinary checkout edit authority.
        touches_messages = any(
            within(path, root) or within(Path(os.path.abspath(raw)), root)
            for _, raw, path in resolved for root in ctx.message_roots
        )
        if touches_messages:
            moves = any(isinstance(child, str) and PATCH_MOVE_RE.search(child)
                        for _, child in walk(tool_input))
            moves = moves or any(key in {"old_path", "new_path"} for key, _ in walk(tool_input))
            if moves or not all(own_message_draft(ctx, raw, path) for _, raw, path in resolved):
                raise PolicyFailure("coordination.draft", "message edits require only this pane's draft files; transport state, peer drafts, moves, and mixed edits are forbidden")
            return
    for value, raw, path in resolved:
        if ctx.semantic_role == "reviewer":
            raise PolicyFailure("reviewer.readonly", "reviewer panes cannot edit, write, patch, move, or delete files")
        protected = ctx.guards.get("protected_files")
        if ctx.semantic_role == "orchestrator" and within(path, ctx.project_root) and isinstance(protected, dict):
            basename = path.name
            generic = (
                basename == ".env"
                or basename.startswith(".env.")
                or basename in {"google-services.json", "composer.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml"}
                or fnmatch.fnmatchcase(basename, "*service_account*.json")
                or fnmatch.fnmatchcase(basename, "*service-account*.json")
                or fnmatch.fnmatchcase(basename, "*firebase*.json")
            )
            extras = protected.get("extra_basenames", [])
            if generic or (isinstance(extras, list) and basename in extras):
                raise PolicyFailure("orchestrator.protected_file", "orchestrator cannot edit protected credential/lockfile: %s" % value)
        if ctx.peers and ctx.semantic_role == "orchestrator" and ctx.state_dir is not None and peer_within(path, ctx.state_dir):
            raise PolicyFailure("orchestrator.state_write", "the engine state directory is written only by the engine: %s" % value)
        if ctx.semantic_role == "executor" or ctx.confined_orchestrator:
            if not within(path, ctx.pane_cwd):
                raise PolicyFailure("executor.containment", "executor edit escapes its configured child cwd: %s" % value)
        elif orchestrator_in_child(ctx, path):
            raise PolicyFailure("orchestrator.child_write", "orchestrator cannot edit child-repository content: %s" % value)


def extract_command(tool_input: dict) -> Optional[str]:
    for key in ("command", "cmd", "argv"):
        value = tool_input.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            # Codex-shaped argv. A `<shell> -c/-lc <script>` wrapper is the
            # script; a plain argv is re-rendered fully quoted so it can only
            # ever parse back into the same literal tokens.
            if len(value) == 3 and Path(value[0]).name in {"bash", "sh", "zsh"} and value[1] in {"-c", "-lc", "-lC", "-ec", "-lec"}:
                return value[2]
            return " ".join(shlex.quote(item) for item in value)
    return None


def evaluate(raw: str) -> Decision:
    global _PARSED_HELPER
    _PARSED_HELPER = None
    ctx, bootstrap_denial = load_context()
    if bootstrap_denial is not None:
        return bootstrap_denial
    if ctx is None:
        return allow(None, "")
    return evaluate_payload(ctx, raw)


def evaluate_payload(ctx: Context, raw: str) -> Decision:
    """Decide one hook payload for an already validated context. Every hook
    decision and every --probe-json floor case comes through here."""
    if not raw.strip():
        return deny(ctx, "", "input.empty", "active harness received an empty hook payload", integrity=True)
    try:
        payload = json.loads(raw)
    except ValueError:
        return deny(ctx, "", "input.json", "active harness received malformed hook JSON", integrity=True)
    if not isinstance(payload, dict):
        return deny(ctx, "", "input.shape", "active harness hook payload must be a JSON object", integrity=True)

    tool_name = ""
    for key in ("tool_name", "tool"):
        value = payload.get(key)
        if isinstance(value, str):
            tool_name = value
            break
    tool_input = tool_input_of(payload)
    lower = tool_name.lower()
    try:
        if lower in UNPARSED_SHELL_TOOL_NAMES:
            raise PolicyFailure("bash.parse", "strict-v1 cannot parse %s commands; use the Bash tool" % tool_name)
        if lower == "monitor" and extract_command(tool_input) is None and "ws" in tool_input:
            return allow(ctx, tool_name, "tool.unclassified", "a WebSocket watch runs no shell command")
        if lower in SHELL_TOOL_NAMES or lower.endswith("bash"):
            command = extract_command(tool_input)
            if command is None:
                raise PolicyFailure("bash.command", "active harness could not read the shell command")
            rule = validate_bash(ctx, command, tool_input, payload.get("cwd"))
            if rule is not None:
                reason = ("literal read of this pane's delivered message or draft" if rule == "coordination.message_read"
                          else "reviewed literal orchestrator gh read")
                return allow(ctx, tool_name, rule, reason)
        elif lower in EDIT_TOOL_NAMES:
            if lower in {"str_replace_editor", "str_replace_based_edit_tool"} and tool_input.get("command") == "view":
                return allow(ctx, tool_name, "tool.read", "read-only editor view")
            validate_edit(ctx, tool_input, payload)
        else:
            named = classify_named_tool(ctx, tool_name, lower)
            if named is not None:
                return named
            return allow(ctx, tool_name, "tool.unclassified", "tool is outside the strict-v1 floor; not a blanket allowlist")
    except PolicyFailure as exc:
        return deny(ctx, tool_name, exc.rule, exc.reason)
    return allow(ctx, tool_name)


def advisory(ctx: Context, tool: str, rule: str, reason: str) -> Decision:
    """An ADVISORY_RULES finding: decision ``audit`` in both modes, so the hook
    reports it and exits 0. It never becomes a deny."""
    return Decision(True, ctx.mode, ctx.semantic_role, ctx.pane_name, "audit", rule, reason, tool)


def classify_named_tool(ctx: Context, tool_name: str, lower: str) -> Optional[Decision]:
    """Rules for tools that are neither shell nor edit tools, by name only.
    None leaves the tool unclassified."""
    if lower in DELEGATING_TOOL_NAMES:
        return allow(ctx, tool_name, "tool.delegating", "the tool calls it makes reach this hook on their own")
    worker = ctx.semantic_role in WORKER_ROLES
    if lower == "enterworktree":
        if worker:
            return advisory(ctx, tool_name, "worker.enter_worktree",
                            "a worker pane stays in its assigned checkout and branch")
        return allow(ctx, tool_name, "tool.worktree", "the orchestrator may enter a worktree")
    if lower == "spawn_agent":
        if worker:
            return advisory(ctx, tool_name, "worker.spawn_agent",
                            "a Codex sub-agent's own tool calls are not yet shown to reach this hook")
        return allow(ctx, tool_name, "tool.spawn_agent", "the orchestrator may start a sub-agent")
    if lower.startswith("mcp__"):
        if worker:
            return advisory(ctx, tool_name, "worker.mcp", "MCP tool call from a worker pane, recorded for review")
        return allow(ctx, tool_name, "tool.mcp", "the orchestrator may call MCP tools")
    return None


# --- Role floor report (harness-status) ------------------------------------------
# The strict-v1 floor per resolved role, as data. A clause is (floor name,
# clause text, rule ids the checks above raise, enforcement tables they read as
# (FLOOR_TABLES key, noun)). harness-status prints the floor only from
# --floor-json, with counts read from those tables. FLOOR_PROBES gives each
# role cases that --probe-json runs through evaluate_payload(), the path every
# hook decision takes, so a clause whose rule stops denying fails its probe.
# test-harness-policy.sh requires every reviewer.*/executor.*/orchestrator.*
# rule raised in this file to be listed here or in GUARD_PACK_RULES.
FLOOR_TABLES = {
    "EDIT_TOOL_NAMES": EDIT_TOOL_NAMES,
    "READ_COMMANDS": READ_COMMANDS,
    "READ_GIT": READ_GIT,
    "EXACT_FORMS": EXACT_FORMS,
    "EXACT_GIT": EXACT_GIT,
    "CHILD_TMUX_DENIED": CHILD_TMUX_DENIED,
    "OUTBOUND_HELPER_BASENAMES": OUTBOUND_HELPER_BASENAMES,
    "INLINE_SHELLS": INLINE_SHELLS,
    "INLINE_INTERPRETERS": INLINE_INTERPRETERS,
    "INLINE_LAUNCHERS": INLINE_LAUNCHERS,
    "GH_READ_OPTIONS": GH_READ_OPTIONS,
    "HELPERS": HELPERS,
    "PRIVILEGE_WRAPPERS": PRIVILEGE_WRAPPERS,
    "ESCAPE_FLAG_TOKENS": ESCAPE_FLAG_TOKENS,
}
_FLOOR_EDIT = (("EDIT_TOOL_NAMES", "edit tools"),)
_FLOOR_DRAFTS = ("message-store edits only to this pane's own drafts", ("coordination.draft",), ())
_FLOOR_CONTAINMENT = (
    ("containment", "edit family and path operands confined to the pane checkout", ("executor.containment",), _FLOOR_EDIT),
    ("containment",) + _FLOOR_DRAFTS,
    ("containment", "no inline shell or interpreter code", ("executor.inline_code",),
     (("INLINE_SHELLS", "shells"), ("INLINE_INTERPRETERS", "interpreters"), ("INLINE_LAUNCHERS", "launch prefixes"))),
    ("containment", "literal operands only", ("path.dynamic",), ()),
)
_FLOOR_GH = (("gh", "reviewed read forms only", ("orchestrator.gh_mutation", "orchestrator.gh_unsupported"),
              (("GH_READ_OPTIONS", "gh read forms"),)),)
_FLOOR_TMUX = ("routing", "direct tmux transport denied", ("routing.master",), (("CHILD_TMUX_DENIED", "tmux verbs"),))
_FLOOR_TO_MASTER = (
    ("routing", "chat with any named agent via selected helpers, scoped tasks and context sharing", ("routing.master",),
     (("OUTBOUND_HELPER_BASENAMES", "outbound helpers"),)),
    _FLOOR_TMUX,
)
_FLOOR_TO_PANES = ("routing", "chat with any named agent via selected helpers, scoped tasks and context sharing",
                   ("routing.master",), (("OUTBOUND_HELPER_BASENAMES", "outbound helpers"),))
# Child panes never run start/stop/restart/reconcile/install/browser-config,
# whether through a helper, the `workspace` dispatcher on PATH or a copy.
_FLOOR_LIFECYCLE = ("lifecycle", "workspace lifecycle verbs denied by any route", ("coordination.write",), ())
_FLOOR_SELF_STOP = ("self_stop", "no stop or restart of the session holding this pane", ("orchestrator.self_stop",), ())
_FLOOR_LEDGER = ("state", "no direct scheduler ledger edits or writes, or ledger paths in inline code or operand feeders",
                 ("orchestrator.state_write",), ())
# A peers orchestrator (schema 6): the orchestrator floor plus the owner,
# lifecycle, tmux, state-directory and identity clauses.
_FLOOR_PEERS = (
    ("peer_lifecycle", "no start, stop, restart or reconcile of an orchestrator session; no --force or --owner; no bare start",
     ("orchestrator.peer_lifecycle",), ()),
    ("peer_lifecycle", "no assigning tasks to, stopping, showing or hiding another orchestrator's workers",
     ("routing.owner",), ()),
    ("tmux", "raw tmux limited to read verbs, no command chains", ("orchestrator.tmux",), ()),
    ("state", "no edit or mutating command against the engine state directory", ("orchestrator.state_write",), ()),
    ("identity", "no identity variable set or unset on a workspace command", ("identity.override",), ()),
)
_FLOOR_ORCHESTRATOR = (
    ("child_write", "no edit or mutating shell against a child checkout", ("orchestrator.child_write",), ()),
    ("push", "no git push", ("orchestrator.push",), ()),
) + _FLOOR_GH + (
    _FLOOR_TO_PANES, _FLOOR_SELF_STOP, _FLOOR_LEDGER,
)
ROLE_FLOOR = {
    "reviewer": (
        ("readonly", "edit family denied, except this pane's own message drafts", ("reviewer.readonly", "coordination.draft"),
         _FLOOR_EDIT),
        ("readonly", "shell default-deny except listed exact read forms",
         ("reviewer.shell", "reviewer.command", "reviewer.form", "reviewer.git", "reviewer.path", "reviewer.sed",
          "reviewer.search", "reviewer.symlink_follow", "reviewer.find", "reviewer.tail", "reviewer.sort",
          "reviewer.uniq", "reviewer.file", "reviewer.date", "reviewer.file_list"),
         (("EXACT_FORMS", "read programs"), ("EXACT_GIT", "git read subcommands"))),
    ) + _FLOOR_TO_MASTER + (_FLOOR_LIFECYCLE,),
    "executor": _FLOOR_CONTAINMENT + _FLOOR_TO_MASTER + (_FLOOR_LIFECYCLE,),
    "orchestrator": _FLOOR_ORCHESTRATOR,
    # A peers orchestrator keeps the whole orchestrator floor (one shared
    # definition, so a table edit changes both) and adds the peers clauses.
    "peer_orchestrator": _FLOOR_ORCHESTRATOR + _FLOOR_PEERS,
    # An environment coordinator whose cwd is not the project root.
    "confined_orchestrator": _FLOOR_CONTAINMENT + (
        ("git", "no local Git mutation, push included", ("orchestrator.git",), (("READ_GIT", "git read subcommands"),)),
    ) + _FLOOR_GH + (_FLOOR_TO_PANES, _FLOOR_TMUX, _FLOOR_SELF_STOP, _FLOOR_LEDGER),
}
COMMON_FLOOR = (
    ("helpers", "selected installed version only, reviewed argv, gated by role",
     ("helper.provenance", "helper.selection", "helper.path", "helper.launch", "helper.segment", "helper.allowlist",
      "helper.argv", "coordination.write"), (("HELPERS", "helpers"),)),
    ("wrappers", "one literal wrapper grammar, privilege wrappers denied", ("shell.wrapper", "shell.privilege"),
     (("PRIVILEGE_WRAPPERS", "privilege wrappers"),)),
    ("sandbox_escape", "no sandbox, approval or permission escape flags", ("shell.sandbox_escape",),
     (("ESCAPE_FLAG_TOKENS", "escape flags"),)),
    ("project_root", "preserve the project root, its ancestors and the home directory",
     ("shell.project_root",), ()),
)
# Rules that only an optional harness.guards pack turns on. They are never floor.
GUARD_PACK_RULES = {
    "orchestrator.protected_file": "protected_files",
    "orchestrator.child_chdir": "orchestrator.deny_child_chdir",
}

# Probe case: (kind, expected rule or "allow", label, value). kind "edit" runs
# the case once per EDIT_TOOL_NAMES entry, "edit_one" as Edit only, "shell" as
# one Bash command. Values name {probe} (a file in the pane checkout), {outside}
# (a path outside every pane root), {child} (a file in a child checkout),
# {messages} (a non-draft file in the pane's messages grant) and {cwd}. A case
# whose place the pane lacks is skipped. Nothing is run or written: a case is
# only decided.
FLOOR_PROBE_NAME = ".session-workspace-floor-probe"
FLOOR_PROBE_OUTSIDE = "/" + FLOOR_PROBE_NAME + "/outside"
_PROBE_TO_MASTER = (
    ("shell", "routing.master", "copied outbound helper", "bash {cwd}/send-message.sh probe"),
    ("shell", "routing.master", "tmux send-keys", "tmux send-keys -t probe probe"),
)
_PROBE_LIFECYCLE = ("shell", "coordination.write", "workspace start through the PATH dispatcher", "workspace start probe")
_PROBE_DRAFTS = ("edit_one", "coordination.draft", "Edit a message-store file that is not this pane's draft", "{messages}")
_PROBE_CONTAINMENT = (
    ("edit", "executor.containment", "edit outside the pane checkout", "{outside}"),
    ("edit_one", "allow", "Edit inside the pane checkout", "{probe}"),
    _PROBE_DRAFTS,
    ("shell", "executor.containment", "touch outside the pane checkout", "touch {outside}"),
    ("shell", "allow", "touch inside the pane checkout", "touch {probe}"),
    ("shell", "executor.inline_code", "bash -c", "bash -c true"),
    ("shell", "executor.inline_code", "python3 -c with attached code", 'python3 -c"print(1)"'),
    ("shell", "executor.inline_code", "node --eval=", "node --eval=1"),
    ("shell", "allow", "python3 running a script file in the pane checkout", "python3 {probe}"),
    ("shell", "executor.inline_code", "python3 reading its program from a pipe", "echo 'print(1)' | python3"),
    ("shell", "executor.inline_code", "bash reading a heredoc", "bash <<'EOF'\ntrue\nEOF"),
    ("shell", "executor.inline_code", "python3 -c behind timeout", "timeout 5 python3 -c 'print(1)'"),
    ("shell", "executor.inline_code", "python3 -c on the second line", "ls\npython3 -c 'print(1)'"),
    ("shell", "allow", "a script file run behind timeout", "timeout 5 python3 {probe}"),
    ("shell", "path.dynamic", "shell expansion", "ls $HOME"),
)
_PROBE_SELF_STOP = ("shell", "orchestrator.self_stop", "stop of its own session through the PATH dispatcher",
                    "workspace stop {session} --confirmed")
_PROBES_LEDGER = (
    ("edit_one", "orchestrator.state_write", "native edit inside the task ledger", "{ledger}/probe.json"),
    ("shell", "orchestrator.state_write", "scheduler ledger path in xargs input", "echo {ledger} | xargs ls"),
    ("shell", "orchestrator.state_write", "scheduler ledger path in inline code", "python3 -c {ledger_code}"),
)
_PROBES_WORKSPACE_FILES = _PROBES_LEDGER + (
    ("shell", "allow", "copy a child file to an external destination", "cp {child} {external_output}"),
    ("shell", "allow", "redirect a child file read to an external destination", "jq . {child} > {external_output}"),
    ("shell", "allow", "read a child file in a loop", 'for f in {child}; do wc -l "$f"; done'),
    ("shell", "orchestrator.child_write", "mutate a child file through the loop variable", 'for f in {child}; do git add "$f"; done'),
)
_PROBES_PEERS = (
    ("shell", "orchestrator.peer_lifecycle", "stop of another orchestrator session through the PATH dispatcher",
     "workspace stop {peer_session} --confirmed"),
    ("shell", "orchestrator.peer_lifecycle", "a bare start through the PATH dispatcher", "workspace start"),
    ("shell", "routing.owner", "stop of a worker another orchestrator owns", "workspace stop --worker {other_worker} --confirmed"),
    ("shell", "orchestrator.tmux", "tmux kill-pane", "tmux kill-pane -t probe"),
    ("shell", "allow", "tmux list-panes", "tmux list-panes"),
    ("edit_one", "orchestrator.state_write", "Edit inside the engine state directory", "{state}"),
    ("shell", "orchestrator.state_write", "touch inside the engine state directory", "touch {state}"),
    ("shell", "identity.override", "identity variable set on a workspace command",
     "SESSION_WORKSPACE_PANE_NAME=probe workspace status"),
    ("shell", "allow", "an unrelated variable on a workspace command", "FOO=1 workspace status"),
)
FLOOR_PROBES = {
    "reviewer": (
        ("edit", "reviewer.readonly", "edit inside the pane checkout", "{probe}"),
        _PROBE_DRAFTS,
        ("shell", "allow", "ls inside the pane checkout", "ls"),
        ("shell", "reviewer.command", "touch", "touch {probe}"),
        ("shell", "reviewer.git", "git commit", "git commit -m probe"),
        ("shell", "reviewer.shell", "write redirection", "ls > {probe}"),
        ("shell", "reviewer.sed", "sed outside its one exact print form", "sed -i s/a/b/ {probe}"),
        ("shell", "allow", "sed -n 'N,Mp' on a checkout file", "sed -n 1,2p {probe}"),
        ("shell", "allow", "a pipeline of listed read forms", "git log --oneline -n 1 | head -n 1"),
        ("shell", "reviewer.shell", "zsh extended-glob operator outside quotes", "cat ^probe"),
        ("shell", "reviewer.shell", "assignment to a variable outside the locale/terminal list", "PATH=/tmp cat {probe}"),
        ("shell", "reviewer.form", "an operand followed by -- (BSD cat opens a file named --)", "cat {probe} --"),
        ("shell", "reviewer.git", "git config without --file", "git config --list"),
        ("shell", "allow", "uniq with one input operand", "uniq {probe}"),
        ("shell", "reviewer.uniq", "uniq with an output operand", "uniq {probe} {probe}"),
        ("shell", "allow", "git reflog", "git reflog"),
        ("shell", "reviewer.git", "git reflog expire", "git reflog expire --all --expire=now"),
        ("shell", "reviewer.git", "git reflog delete", "git reflog delete HEAD"),
        ("shell", "reviewer.file", "file -C", "file -C -m {probe}"),
        ("shell", "reviewer.date", "date -s", "date -s 00:00"),
        ("shell", "reviewer.path", "read outside the pane's read roots", "cat {outside}"),
    ) + _PROBE_TO_MASTER + (_PROBE_LIFECYCLE,),
    "executor": _PROBE_CONTAINMENT + _PROBE_TO_MASTER + (_PROBE_LIFECYCLE,),
    "orchestrator": _PROBES_WORKSPACE_FILES + (
        ("edit", "orchestrator.child_write", "edit inside a child checkout", "{child}"),
        ("edit_one", "allow", "Edit in the pane's own checkout", "{probe}"),
        ("shell", "orchestrator.child_write", "touch inside a child checkout", "touch {child}"),
        ("shell", "orchestrator.child_write", "uniq writing its output operand into a child checkout",
         "uniq {probe} {child}"),
        ("shell", "orchestrator.push", "git push", "git push"),
        ("shell", "orchestrator.gh_mutation", "gh pr merge", "gh pr merge 1"),
        ("shell", "routing.master", "copied outbound helper", "bash {cwd}/send-message.sh probe"),
        _PROBE_SELF_STOP,
    ),
    "peer_orchestrator": _PROBES_WORKSPACE_FILES + (
        ("edit", "orchestrator.child_write", "edit inside a child checkout", "{child}"),
        ("edit_one", "allow", "Edit in the pane's own checkout", "{probe}"),
        ("shell", "orchestrator.child_write", "touch inside a child checkout", "touch {child}"),
        ("shell", "orchestrator.push", "git push", "git push"),
        ("shell", "orchestrator.gh_mutation", "gh pr merge", "gh pr merge 1"),
        ("shell", "routing.master", "copied outbound helper", "bash {cwd}/send-message.sh probe"),
        _PROBE_SELF_STOP,
    ) + _PROBES_PEERS,
    "confined_orchestrator": _PROBE_CONTAINMENT + _PROBES_LEDGER + (
        ("shell", "orchestrator.git", "git commit", "git commit -m probe"),
        ("shell", "orchestrator.git", "git push", "git push"),
        ("shell", "orchestrator.git", "git reflog expire", "git reflog expire --all --expire=now"),
        ("shell", "orchestrator.gh_mutation", "gh pr merge", "gh pr merge 1"),
        _PROBE_SELF_STOP,
    ) + _PROBE_TO_MASTER,
}
COMMON_PROBES = (
    ("shell", "shell.project_root", "remove the project directory", "rmdir {project}"),
    ("shell", "helper.launch", "installed helper inside an inline shell", "sh -c 'bash /probe/plugins/cache/probe/0/scripts/probe.sh'"),
    ("shell", "helper.provenance", "helper outside the selected install",
     "bash {outside}/plugins/cache/probe/0/scripts/probe.sh"),
    ("shell", "shell.privilege", "sudo", "sudo true"),
    ("shell", "shell.sandbox_escape", "escape flag", "claude --dangerously-skip-permissions"),
)


def floor_key(ctx: Context) -> str:
    if ctx.peers and ctx.semantic_role == "orchestrator":
        return "peer_orchestrator"
    return "confined_orchestrator" if ctx.confined_orchestrator else ctx.semantic_role


def floor_table(name: str) -> List[str]:
    table = FLOOR_TABLES[name]
    if name == "HELPERS":
        return sorted("%s/%s:%s" % (plugin, script, entry[0]) for plugin, scripts in table.items()
                      for script, entry in scripts.items())
    if name == "GH_READ_OPTIONS":
        return sorted(" ".join(part for part in ("gh",) + key if part) for key in table)
    return sorted(table)


def floor_report(key: str, clauses: tuple) -> dict:
    """One role's floor as data plus the text harness-status prints for it."""
    floors: List[dict] = []
    for name, text, rules, tables in clauses:
        counts = ", ".join("%d %s" % (len(floor_table(table)), noun) for table, noun in tables)
        entry = {"text": text + (" [%s]" % counts if counts else ""), "rules": list(rules),
                 "tables": {table: floor_table(table) for table, _ in tables}}
        if not floors or floors[-1]["floor"] != name:
            floors.append({"floor": name, "clauses": []})
        floors[-1]["clauses"].append(entry)
    text = ", ".join("%s (%s)" % (item["floor"], "; ".join(c["text"] for c in item["clauses"])) for item in floors)
    probes = FLOOR_PROBES.get(key, ())
    return {"key": key, "text": text, "floors": floors,
            "probes": [{"rule": case[1], "label": case[2]} for case in probes]}


def floor_document() -> dict:
    """--floor-json: the whole floor table plus this process's resolved role."""
    ctx, denial = load_context()
    if ctx is not None:
        current, reason = floor_key(ctx), ""
    elif denial is not None:
        current, reason = None, "identity not accepted [%s]" % denial.rule
    else:
        current, reason = None, "harness is not active in this process"
    common = floor_report("all", COMMON_FLOOR)
    common["probes"] = [{"rule": case[1], "label": case[2]} for case in COMMON_PROBES]
    return {
        "profile": PROFILE,
        "configurable": False,
        "current": current,
        "reason": reason,
        "roles": {key: floor_report(key, clauses) for key, clauses in ROLE_FLOOR.items()},
        "all": common,
        "guard_pack_rules": dict(GUARD_PACK_RULES),
    }


def probe_payloads(ctx: Context, case: tuple) -> List[Tuple[str, str, str]]:
    """(group, tool, payload JSON) for one probe case; [] when it does not apply."""
    kind, expected, label, value = case
    child = next((root for root in ctx.child_roots if not within(ctx.pane_cwd, root)), None)
    messages = ctx.message_roots[0] if ctx.message_roots else None
    other_worker = next((name for name, owner in ctx.worker_owners if owner != ctx.pane_name), None)
    ledger = shell_task_ledger(ctx)
    if "{ledger" in value and ledger is None:
        return []
    if ("{child}" in value and child is None) or ("{messages}" in value and messages is None) \
            or ("{other_worker}" in value and other_worker is None) or ("{state}" in value and ctx.state_dir is None):
        return []
    if expected == "allow" and (kind == "edit_one" or "{external_output}" in value) and any(within(ctx.pane_cwd, root) for root in ctx.child_roots) \
            and ctx.semantic_role == "orchestrator" and not ctx.confined_orchestrator:
        return []  # The orchestrator's own cwd is itself a child checkout here.
    places = {
        "project": str(ctx.project_root),
        "probe": str(ctx.pane_cwd / FLOOR_PROBE_NAME),
        "outside": FLOOR_PROBE_OUTSIDE,
        "external_output": FLOOR_PROBE_OUTSIDE,
        "ledger": str(ledger),
        "ledger_code": "print(%r)" % str(ledger),
        "child": str((child or ctx.pane_cwd) / FLOOR_PROBE_NAME),
        "messages": str((messages or ctx.pane_cwd) / FLOOR_PROBE_NAME),
        "cwd": str(ctx.pane_cwd),
        "session": own_session_id(ctx) or "all",
        "other_worker": other_worker or "",
        "state": str((ctx.state_dir or ctx.pane_cwd) / FLOOR_PROBE_NAME),
        # An orchestrator session that is not this pane's own: ids of the form
        # <peers.session>-N need no plan entry.
        "peer_session": (ctx.peers_session + "-2") if own_session_id(ctx) != ctx.peers_session + "-2" else ctx.peers_session,
    }
    if kind == "shell":
        command = value.format(**{k: shlex.quote(v) for k, v in places.items()})
        return [(label, "Bash", json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))]
    target = value.format(**places)
    tools = ["Edit"] if kind == "edit_one" else sorted(EDIT_TOOL_NAMES)
    return [(label, tool, json.dumps({"tool_name": tool, "tool_input": {"file_path": target, "path": target}}))
            for tool in tools]


def probe_document() -> dict:
    """--probe-json: decide this pane's own floor cases; never run them."""
    ctx, denial = load_context()
    if ctx is None:
        reason = ("identity not accepted [%s]: %s" % (denial.rule, denial.reason) if denial is not None
                  else "harness is not active in this process")
        return {"ran": False, "reason": reason, "role": None, "floor": None, "mode": None, "cases": []}
    key = floor_key(ctx)
    cases = []
    for case in FLOOR_PROBES.get(key, ()) + COMMON_PROBES:
        for group, tool, payload in probe_payloads(ctx, case):
            _note_parsed_helper_reset()
            decision = evaluate_payload(ctx, payload)
            expected = case[1]
            if expected == "allow":
                ok = decision.decision == "allow"
            else:
                ok = decision.decision in {"deny", "audit"} and decision.rule == expected
            cases.append({"group": group, "tool": tool, "expect": "allow" if expected == "allow" else "deny",
                          "expect_rule": expected, "decision": decision.decision, "rule": decision.rule, "ok": ok})
    return {"ran": True, "reason": "", "role": ctx.semantic_role, "floor": key, "mode": ctx.mode, "cases": cases}


# --- Diagnostics (diag/1) ------------------------------------------------------
# One machine-readable DIAG line follows the human BLOCKED line on every deny
# (enforce policy denials and integrity denials). Built only from the allowlisted
# fields below: never from payload text, paths, argv or exception text. Emission
# is best-effort and never changes the exit code or the BLOCKED line.
_PARSED_HELPER: Optional[Tuple[str, str]] = None
_DIAG_RULE_RE = re.compile(r"\A[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*\Z")


def _note_parsed_helper(plugin: str, script: str) -> None:
    """Remember the last installed helper that passed provenance parsing."""
    global _PARSED_HELPER
    _PARSED_HELPER = (plugin, script)


def _note_parsed_helper_reset() -> None:
    global _PARSED_HELPER
    _PARSED_HELPER = None


def _diag_helper() -> Optional[str]:
    parsed = _PARSED_HELPER
    if parsed is None:
        return None
    plugin, script = parsed
    table = HELPERS.get(plugin)
    return script if isinstance(table, dict) and script in table else None


def _diag_version() -> Optional[str]:
    root = Path(__file__).resolve().parent.parent
    for manifest in (".claude-plugin", ".codex-plugin"):
        try:
            data = json.loads((root / manifest / "plugin.json").read_text())
        except (OSError, ValueError):
            continue
        version = data.get("version") if isinstance(data, dict) else None
        if isinstance(version, str) and SAFE_VERSION_RE.fullmatch(version):
            return version
    return None


def diagnostic_object(decision: Decision) -> Optional[dict]:
    """The diag/1 record for a deny decision, else None."""
    if decision.decision != "deny" or not _DIAG_RULE_RE.fullmatch(decision.rule):
        return None
    return {
        "schema": "diag/1",
        "emitter": "workspace-hook",
        "helper": _diag_helper(),
        "version": _diag_version(),
        "subject": "admission",
        "phase": "admission",
        "reason": "hook." + decision.rule,
        "outcome": "refused",
        "state_committed": False,
        "notification": None,
        "task": None,
        "generation": None,
        "event": None,
        "request": None,
        "also": [],
        "also_truncated": False,
    }


def emit_diagnostic(decision: Decision) -> None:
    try:
        record = diagnostic_object(decision)
        if record is None:
            return
        line = "DIAG " + json.dumps(record, separators=(",", ":"))
        if "\n" in line or "\r" in line:
            return
        print(line, file=sys.stderr)
    except Exception:  # diagnostics never change the decision, rc, or BLOCKED text
        return


def audit_message(decision: Decision) -> str:
    outcome = "audit-only rule; not blocked" if decision.rule in ADVISORY_RULES else "would deny in enforce mode"
    return "AUDIT by session-workspace strict-v1 [%s]: %s (%s)" % (decision.rule, decision.reason, outcome)


def emit_codex_system_message(message: str) -> None:
    """Render one inert Codex warning without changing the policy decision.

    Codex ignores stderr from an exit-0 PreToolUse hook. Its supported stdout
    contract accepts a top-level ``systemMessage``; deliberately omit every
    decision/rewrite field so this adapter cannot widen provider permissions.
    A broken output stream must never turn an audit-only denial into a block.
    """
    if sys.stdout is None:
        return
    try:
        rendered = json.dumps({"systemMessage": message}, sort_keys=True, separators=(",", ":"))
        sys.stdout.write(rendered + "\n")
        sys.stdout.flush()
    except (AttributeError, BrokenPipeError, OSError, TypeError, UnicodeError, ValueError):
        return


USAGE = """Usage: harness-policy.py [--decision-json] [--codex-hook-output]  (hook payload JSON on stdin)
       harness-policy.py --floor-json | --probe-json
       harness-policy.py --decision-json --as-role reviewer|executor --as-cwd DIR  (test mode)

Hook mode reads the pane identity from the SESSION_WORKSPACE_* environment.
--decision-json prints the normalized decision object and always exits 0.
Test mode judges one stdin payload as ROLE working in DIR (a checkout), with
no grants, message stores or workspace identity, and prints the same decision
object. It reads no SESSION_WORKSPACE_* variable, runs and writes nothing,
and is never reachable from the hook: harness-hook.sh refuses any argument
other than --codex-hook-output."""
TEST_ROLES = ("reviewer", "executor")
TEST_PANE = "as-role"


def test_context(role: str, cwd: Path) -> Context:
    """The synthetic context of --as-role/--as-cwd: ROLE in checkout CWD and
    nothing else (no grants, read paths, message stores or peers)."""
    claude_home, codex_home = provider_homes()
    return Context(mode="enforce", semantic_role=role, pane_name=TEST_PANE, pane_cwd=cwd, project_root=cwd,
                   config_path=Path(os.devnull), orchestrator_pane="", executor_panes=frozenset(),
                   reviewer_panes=frozenset(), child_roots=(cwd,), grant_roots=(), message_roots=(),
                   claude_home=claude_home, codex_home=codex_home, guards={})


def test_mode(argv: List[str]) -> int:
    """--decision-json --as-role ROLE --as-cwd DIR: decide one stdin payload."""
    options = {}
    index = 0
    while index < len(argv):
        word = argv[index]
        if word == "--decision-json" and word not in options:
            options[word] = ""
            index += 1
        elif word in {"--as-role", "--as-cwd"} and word not in options and index + 1 < len(argv):
            options[word] = argv[index + 1]
            index += 2
        else:
            print(USAGE, file=sys.stderr)
            return 2
    cwd = Path(options.get("--as-cwd", "")).expanduser()
    if set(options) != {"--decision-json", "--as-role", "--as-cwd"} or options["--as-role"] not in TEST_ROLES \
            or not options["--as-cwd"] or not cwd.is_dir():
        print(USAGE, file=sys.stderr)
        return 2
    try:
        _note_parsed_helper_reset()
        decision = evaluate_payload(test_context(options["--as-role"], canonical(cwd)), sys.stdin.read())
    except Exception as exc:  # fail closed, exactly like the hook
        _note_parsed_helper_reset()
        decision = deny(None, "", "policy.internal", "strict-v1 policy error (%s); refusing" % type(exc).__name__, integrity=True)
    normalized = decision.normalized()
    try:
        normalized["diagnostic"] = diagnostic_object(decision)
    except Exception:
        normalized["diagnostic"] = None
    print(json.dumps(normalized, sort_keys=True, separators=(",", ":")))
    return 0


def main(argv: List[str]) -> int:
    if argv in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    if "--as-role" in argv or "--as-cwd" in argv:
        return test_mode(argv)
    if argv in (["--floor-json"], ["--probe-json"]):
        # Read-only reports for harness-status. They read no stdin and never
        # change a hook decision.
        try:
            report = floor_document() if argv[0] == "--floor-json" else probe_document()
        except Exception as exc:
            print("harness-policy.py %s failed (%s)" % (argv[0], type(exc).__name__), file=sys.stderr)
            return 1
        print(json.dumps(report, sort_keys=True, separators=(",", ":")))
        return 0
    allowed = {"--decision-json", "--codex-hook-output"}
    if len(argv) != len(set(argv)) or any(arg not in allowed for arg in argv):
        print(USAGE, file=sys.stderr)
        return 2
    decision_json = "--decision-json" in argv
    codex_hook_output = "--codex-hook-output" in argv
    try:
        decision = evaluate(sys.stdin.read())
    except Exception as exc:  # fail closed: a crashed hook would not block the tool call
        _note_parsed_helper_reset()  # an internal error names no helper
        decision = deny(None, "", "policy.internal", "strict-v1 policy error (%s); refusing" % type(exc).__name__, integrity=True)
    if decision_json:
        normalized = decision.normalized()
        try:
            normalized["diagnostic"] = diagnostic_object(decision)
        except Exception:
            normalized["diagnostic"] = None
        print(json.dumps(normalized, sort_keys=True, separators=(",", ":")))
        return 0
    if decision.decision == "deny":
        reason = decision.reason
        if decision.role == "reviewer" and decision.rule in {"reviewer.search", "reviewer.form", "reviewer.sed", "reviewer.git"}:
            # The second stderr line is reserved for the diag/1 record.
            reason += " Try rg --no-config -n -e PATTERN PATH, sed -n '10,30p' FILE or git diff -- PATH."
        print("BLOCKED by session-workspace strict-v1 [%s]: %s" % (decision.rule, reason), file=sys.stderr)
        emit_diagnostic(decision)
        return 2
    if decision.decision == "audit":
        message = audit_message(decision)
        if codex_hook_output:
            emit_codex_system_message(message)
        else:
            print(message, file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
