---
name: session-walkthrough
description: "Guide the user through a running app with a live, clickable tour of its changed controls. Use for an interactive UI demo, including a mobile layout."
---

# Session walkthrough

Choose the outcome the user asked for.

| Request | Response |
| --- | --- |
| Walk me through the form in the running app. | Live tour |
| Walk me through the parser. | Explain in chat |
| What changed since my request? | Summarize in chat |
| Check that the filter works. | Verify |
| Show me the changes. | Summarize and offer |
| Send me a recording. | Separate request |

For an unclear request, summarize first and offer a tour. Wait for acceptance
before opening a tab. Use the relevant checks for a verification request.
A tour neither proves correctness nor authorizes a change. Handle screenshots
and recordings separately. This skill makes no recordings or uploads.

## Run the tour

Use one driver per tab. Any pane with browser access, including a reviewer,
can drive a requested tour within the project’s permissions. Default project layouts
require no separate reviewer grant. Prefer a running managed browser and
demo app. Follow the [live tour reference](references/live-tour.md) for
startup, injection and recovery. If access is unclear or an OS prompt appears,
stop and tell the user. Open a fresh tab with `new_page`. Preserve working tabs.

Choose the shortest sequence that demonstrates the request. Use demo records.
Start with observation. Avoid actions on controls that autosave or have
unknown effects. Only a user action may change a field. Leave submit, save,
reset and discard to the user. Never remove an unsaved edit.

Resolve these paths in the selected plugin's installed directory.

- `${CLAUDE_PLUGIN_ROOT}/scripts/tour/overlay.js`
- `${CLAUDE_PLUGIN_ROOT}/examples/live-tour/`

Review the overlay and your tour definition. Dry-run the steps without taking
actions. Check the target, styling and `overlaps` on the intended viewport.
If the user closes or replaces the tour, stop. Report anything you could not
show. Return to the first step and explain the controls. Once the user takes
over, leave the tab alone until asked.
