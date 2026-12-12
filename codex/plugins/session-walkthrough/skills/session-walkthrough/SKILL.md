---
name: session-walkthrough
description: 'Live walkthrough for requests such as "walk me through" a changed UI, "show me the changes" in the running app, /session-walkthrough, or a clickable mobile tour.'
---

# Session walkthrough

Use a live, user-controlled tour for a request to see the changed interface in the app.
For a code explanation, written summary or diff, answer in chat. If the intent is unclear,
summarize first and offer a tour. An offer alone never opens a tab.
For a recording or evidence bundle, offer a live tour instead. Explain that this plugin
offers only the live tour. Open it only if the user accepts. Never record or upload.

## Before opening the app

Only the authorized orchestrator drives the existing managed browser. Executors and reviewers
leave the tour to the orchestrator. The browser and app server must already be running.
If either is down, ask the user. Never start, replace or restart them.
Use a fresh tab with `new_page`. Leave working tabs and unsaved edits untouched.
Mark inaccessible, role-gated steps "not verified".

## Build the tour

Follow [the live tour reference](references/live-tour.md) for the overlay and the checks.
`<PLUGIN_ROOT>` is two directories above this installed guide.
Use `<PLUGIN_ROOT>/scripts/tour/overlay.js` and a scratch file outside the project.
See `<PLUGIN_ROOT>/examples/live-tour/` for an example.

Choose the sequence and explanations within each part of the user's flow.
Cover the overview, changed controls, relevant disabled states and the outcome.
Link each step to a request line or label it "Design decision". End with "Not shown" and reasons.
Prefer demo records. Keep customer data out of the file.
Read the viewport width and `devicePixelRatio`. For phones use `emulate`, never `resize_page`.
Restore emulation when finished.

## Verify and hand over

Review both files, then inject the overlay and steps with `evaluate_script`.
Dry-run every step with `goTo(i)`.
Check visibility and placement with geometry. Stop if styles are blocked.
Only user-triggered actions may set controls. Never submit, save, reset or discard.
Verify GET-only traffic and unchanged page data before handing over. Only the user saves.
Return to the first step, explain navigation and stop driving the tab once the user takes over.
Closing removes the overlay. A tour grants no authority to edit code, commit, push or deploy.
