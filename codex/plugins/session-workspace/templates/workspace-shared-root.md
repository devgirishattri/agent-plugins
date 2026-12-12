# Shared-root template operating notes

`workspace-shared-root.json` has two root-scoped environment masters and no
unbound root orchestrator. Each master manages its own environment; neither has
authority for workspace installation, browser MCP configuration or shared-store
cleanup under the harness. Run `workspace install`,
`workspace browser-config --browser services` (or `vue3-services`) and the relevant
shared-store cleanup helpers from a user terminal outside the harness. Alternatively,
configure an unbound root orchestrator to own those operations. Do not unset or
edit launcher identity inside an active harness pane to bypass these restrictions.

Root-scoped and control-directory masters can message each other and workers
directly through session-chat. Task assignment and lifecycle actions still
follow ownership.
