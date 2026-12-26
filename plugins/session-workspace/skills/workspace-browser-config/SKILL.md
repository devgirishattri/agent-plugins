---
name: workspace-browser-config
disable-model-invocation: true
description: "Render or explicitly apply project-scoped Codex and Claude MCP entries for a configured session-workspace browser."
---

# workspace-browser-config

Resolve `PLUGIN_ROOT` from this selected skill's installed source path: it is
the directory two levels above this `SKILL.md`. Never infer it from cwd or
hardcode a marketplace-cache version.

Run:

```bash
bash "$PLUGIN_ROOT/scripts/workspace-browser-config.sh" $ARGUMENTS
```

Flags: `--config PATH`, `--provider codex|claude|all`, `--apply`, and
`--json`. Without `--apply` the command is read-only. Apply backs up existing
files and refuses conflicting unmanaged entries; relay that refusal rather
than overwriting the entry.

Project files accept `browser` or `browsers`. For multiple browsers or
a versioned `browsers` list, select one with `--browser SESSION_ID`. Use unique
ports and MCP server names. Preview with `--json` before an authorized `--apply`.

Omit `mcp_port` for stdio. Set a unique `mcp_port` to share the browser's DevTools backend over loopback HTTP.
Check that both clients support local HTTP header helpers. Tell the user that the first apply runs the pinned package
with `npx` to cache tool schemas. Never print the private header file.
Resolve existing conflicting registrations with the user. Leave standalone plugins alone.
Restart managed agents once after migration. Check `endpoint.mcp_ready` in `workspace status --json` after starting Chrome.
Use `list_pages` and pass an explicit `pageId` for each page tool. List pages again after a restart.
Check the result of an interrupted call before retrying it.
