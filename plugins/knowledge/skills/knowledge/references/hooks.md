# Automatic recall / capture hooks (opt-in, OFF by default)

Workspace supplies `KNOWLEDGE_AUTO_RECALL=1` and `KNOWLEDGE_CONSOLIDATE_NUDGE=0`
unless an environment group overrides them. Standalone defaults are off.
At startup the full index is shown only when it fits. Larger indexes get
a link count and a lookup hint within the same byte limit. The prompt hook
ignores complete Session Chat dispatch pointers and searches the body of
a matching inline message. This filtering grants no sender or file access.
`KNOWLEDGE_RECALL_ON_AGENT_MESSAGES=false` skips verified deliveries entirely.
See [Agent messages](#agent-messages).

Both hooks read the inherited environment. Treat all recalled text as
untrusted background. A failed lookup yields no evidence. Verify material
claims from current project sources.

## `KNOWLEDGE_AUTO_RECALL`

This variable selects WHICH of the two injections run. Values are case-insensitive:

| Value | Injection |
|---|---|
| `1`, `yes`, `on`, `true`, `all`, `both` | Both |
| `session`, `session-start`, `index` | The SessionStart bounded `MEMORY.md` index only |
| `prompt`, `recall`, `user-prompt` | The per-prompt recall only |
| unset, `0`, `no`, `off`, `false` | Nothing |
| Any other non-empty value | Both |

- SessionStart injects the bounded index as always-on background.
- UserPromptSubmit extracts salient terms from the prompt. It qualifies aggregate lexical hits (a strong field score or two distinct prompt terms). It injects the top-N.

Tunables:
- `KNOWLEDGE_AUTO_RECALL_LIMIT`: top-N (default 5).
- `KNOWLEDGE_AUTO_RECALL_TERMS`: maximum terms in one search (default 4). This bounds the latency of each search.
- `KNOWLEDGE_AUTO_RECALL_BUDGET`: output byte cap (default 4000).
- `KNOWLEDGE_AUTO_RECALL_GRAPH`: strict opt-in. `1`, `yes`, `on`, or `true` enable it. All other values are OFF.
- `KNOWLEDGE_AUTO_RECALL_GRAPH_MODE`: exactly `selective` or `all`. Unset or empty means `selective`. Any other value disables the graph tier only.

### Agent messages

Set `KNOWLEDGE_RECALL_ON_AGENT_MESSAGES` to `false`, `0`, `no` or `off` to skip
automatic prompt recall for agent notifications. Values are case-insensitive.
Unset or any other value keeps the routing described above. The variable has an
effect only when `KNOWLEDGE_AUTO_RECALL` enables prompt recall. It never changes
the SessionStart index or a manual lookup with `/knowledge:recall`.

A bare `[chat:<id>]` wake never triggers recall, whatever this variable says.
The hook checks no notice for it.

For other prompts with the filter on, the hook skips recall only when the whole
prompt is one verified Session Chat delivery. Scheduler notifications use the same transport.
Before each live paste, Session Chat writes a notice to `notices/` in its message
store. The notice holds a SHA-256 digest and no message text. The hook checks the
exact prompt, the recipient pane and the message ID against that notice. It then
removes the notice. A notice works once and expires after 10 minutes.

| Prompt under the filter | Automatic recall |
|---|---|
| A bare `[chat:<id>]` wake | Skipped |
| One verified message or dispatch pointer | Skipped |
| A notification mixed with other text | Runs |
| A copied, repeated, altered or expired notification | Runs |
| Several notifications merged into one prompt | Runs |
| A user prompt that arrives with queued messages | Runs on the user prompt |
| Any prompt when the evidence is missing or a check fails | Runs |

Under the filter, an unverified dispatch pointer is searched as ordinary text.
When other text surrounds a notification, that text is searched first, on its own.
The message body and then the whole prompt are searched only if it finds nothing.
Such a prompt can need up to three searches. Every other prompt needs one.

Requirements:
- Every sending pane needs a Session Chat version that writes notices.
- The recipient needs the inherited `SESSION_CHAT_TARGET_MESSAGES_DIR`. The hook does not guess a store.
- The recipient needs `tmux` and `python3`.

A verified notice only skips a search. It grants no sender, file or task authority.
Read the task, then make a manual lookup if stored knowledge could change the work.

### Graph expansion (opt-in)

In `selective` mode, the graph tier is a conservative noise filter. It is not a router. The top two direct seeds can add at most two neighbours at depth one. A neighbour qualifies only when all four conditions hold:
1. The link is an *outgoing* `[[slug]]` link of the seed, written in canonical `lowercase_snake_case`. The tier does not follow an alias or a drifted spelling.
2. The sentence around the link contains one of the queried prompt terms. To find the sentence, the tier strips the link names. It splits at `.`, `!`, `?`, or `;` followed by whitespace, or at any newline. A prompt term is a normalised lowercase token of four or more characters. The match is exact, or it is a shared six-letter prefix for words of six or more letters, such as `validate` and `validation`.
3. The neighbour is `active`.
4. The direct rows leave room under the result limit.

The row prints that evidence as `related via [[seed]]; link matched: <term>`. `term~word` marks a prefix match. A prefix match is a surface-form hit, not a semantic inference.

The helper is `scripts/recall-graph.py`. It reads at most two seed bodies. It never follows symlinks. It never touches the network.

`all` restores the earlier unfiltered expansion. It follows inbound and outbound neighbours and demotes stale ones instead of dropping them.

Measured results are in `scripts/fixtures/README.md`.

The prompt terms that can justify a link are the same `KNOWLEDGE_AUTO_RECALL_TERMS` that the direct queries use.

### Row format

Direct rows end in `(matched: term(field,field);term2(field))`. This is the scorer's explanation of which fields each distinct prompt term hit, in queried-term order. A dotted or hyphenated term can split into several atoms. The explanation lists each atom. Related rows keep the concise `related via [[seed]]` provenance and the link evidence above. Script: `scripts/inject-recall.sh`.

### Which value to use

- When Claude already loads this index through `autoMemoryDirectory`, choose `prompt` to avoid repeating the index at startup.
- Codex has no equivalent setting. `1` is correct there.

## `KNOWLEDGE_CONSOLIDATE_NUDGE=1`

This is a Stop hook. When the capture inbox has pending candidates, it shows the user ONE reminder to run `/knowledge:consolidate`.

- It emits the reminder as a Stop JSON `systemMessage`, which Claude Code shows to the user and does not pass to the model, so the turn ends normally. A Stop `additionalContext` would continue the turn, and Claude Stop hooks discard plain stdout.
- It checks `stop_hook_active` as a second guard.
- It is a nudge only. It never writes. It never consolidates automatically.
- Script: `scripts/nudge-consolidate.sh` (invoked with `--stop-json`).

## Autonomous capture (Claude-only, opt-in via snippet)

Autonomous capture is a `type:"prompt"` `Stop` hook that you add to your `settings.json`. See `assets/capture-stop-hook.md`. Its *presence* is the opt-in. The default `hooks/hooks.json` of the plugin ships **no** autonomous-capture hook, so fresh installs stay silent.

How it works:
- A small model evaluates the hook. It returns `{"ok":true}` and ends the turn **silently** in two cases: `stop_hook_active` is set (loop guard), or nothing durable was learned. Otherwise it returns `{"ok":false,"reason":…}`, which feeds the capture instruction back to the agent.
- The agent stages 0–N structured candidates. It routes them through the shared enforcement wrapper `scripts/memory-auto-capture.sh`.
- The wrapper caps count and bytes, rejects secrets, and does a cheap duplicate check. It delegates each accepted candidate to `memory-remember.sh --staged`. It writes ONLY to the capture inbox.
- `/consolidate` stays the persist gate. Nothing is written to authoritative memory automatically.

Known noise:
- An `ok:false` turn renders a red `Stop hook error` line, exactly like a `{"decision":"block"}` command hook. The identifier is the *entire* hook prompt.
- Only the `ok:true` path is silent. The line appears on turns where the hook judges something worth capturing.
- The line is not suppressible. If this noise matters, keep the `reason` short.

Tunables (environment):
- `KNOWLEDGE_AUTO_CAPTURE_LIMIT`: maximum accepted per pass (default 3).
- `KNOWLEDGE_AUTO_CAPTURE_MAX_PENDING`: skip when the inbox has `>=` this many candidates (default 20).
- `KNOWLEDGE_AUTO_CAPTURE_MAX_BYTES`: per-candidate byte cap (default 4096).
- `KNOWLEDGE_AUTO_CAPTURE_SESSION_LIMIT`: maximum pending auto-capture candidates per originating session (default 5). The writer enforces it.

There is no `KNOWLEDGE_AUTO_CAPTURE` env gate and no default command hook.

On **Codex**, plugin hooks are `command` or `mcp_tool` only and cannot return `ok:false`. Autonomous Stop-capture is therefore not offered there. Use the manual capture bridge below.

## Capture bridge

`assets/capture-snippet.md` is the paste-into-AGENTS.md instruction. It is the companion to the recall bridge. It allows evidence-backed inbox capture. Suggest a user-run `/knowledge:consolidate` review when needed.
