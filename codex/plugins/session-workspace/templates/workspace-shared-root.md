# Shared-root template operating notes

`workspace-shared-root.json` has two root-scoped environment masters and no
unbound root orchestrator. Each master coordinates its own environment.
Agree on who manages installation, shared stores and browser MCP changes.
The template uses `services` and `vue3-services` as the browser selectors.
Check the preview before applying a browser configuration.

Root-scoped and control-directory masters can message each other and workers
directly through session-chat. Task assignment and lifecycle actions still
follow ownership.
