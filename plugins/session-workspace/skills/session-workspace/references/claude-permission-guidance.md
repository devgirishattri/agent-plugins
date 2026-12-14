# Claude permissions

Workspace leaves directory reads and tool decisions to Claude Code. It does
not change the selected permission mode. Let Auto decide when selected.
Keep the project's own trust check and native approval prompts.

A store inside the pane's working directory normally needs no extra setting.
For another shared store Workspace supplies `permissions.additionalDirectories`
in the launch settings. If runtime arguments already include `--settings`,
Workspace preserves them and uses `--add-dir` for additional stores. In that
case Claude can still ask for trust. Inspect the configured paths before
approving them. Do not delete Git metadata to suppress a prompt.
