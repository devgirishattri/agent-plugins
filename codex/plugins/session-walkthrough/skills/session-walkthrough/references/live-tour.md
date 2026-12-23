# Live tour

A live tour highlights controls in a running app. The user advances at
their own pace. Give written explanations and progress reports in chat.
Use the project's checks to verify behavior. For an ambiguous request,
summarize first and offer an interactive demonstration.

## Authority and startup

- Use one driver in a fresh tab. A reviewer with browser access can
  demonstrate the requested UI without an extra role grant in the default
  workspace layout. The driver chooses the steps. Honor any active project policy
  and runtime permissions. A tour gives no authority to edit code, commit,
  release or persist data.
- Prefer an existing managed demo session. If it is down, start only a
  documented demo service or dedicated browser that the user authorized
  you to launch. Check its identity, startup effects and readiness first.
  If it might migrate data, change settings or use a personal profile, ask
  before proceeding. Never take over, replace or restart a running service.
  Stop on a sign-in or system prompt. Leave credentials and Keychain settings
  alone. Report the missing prerequisite without claiming a demonstration.
- Confirm that the connected tools can open a fresh tab, evaluate reviewed
  scripts, and inspect the page and requests. Check the available schema and
  target the same page ID throughout. If unavailable, explain the limitation
  and offer a written summary.
- Prefer synthetic data. Do not record, upload, or copy customer data into a
  tour definition. Use a short, non-sensitive request excerpt or paraphrase.
  Label other choices "Design decision". Remove the tour with Close.
- Treat changes as opt-in. Even a field change can trigger persistence.
  Leave autosaving or unknown controls untouched. Never submit, save,
  discard or reset a form. Do not navigate away from unsaved edits.

## Runtime

`scripts/tour/overlay.js` is dependency-free. The page cannot read local files,
so the agent passes the full overlay source and then the tour file source in
one chrome-devtools `evaluate_script` function:

```js
async () => {
  /* full text of scripts/tour/overlay.js */
  /* full text of the tour file, which calls SessionWalkthroughTour.start(...) */
  return await SessionWalkthroughTour.whenReady();
}
```

If the connected `evaluate_script` tool accepts `sourcePath` with
`format: "script"`, you can inject the two reviewed files in order and call
`SessionWalkthroughTour.whenReady()`. Use permitted paths. Otherwise supply
the reviewed text in the function above.

The result is plain JSON: the current step, its target and card rectangles,
whether they overlap, the viewport and `devicePixelRatio`, and `styles`.
Each rectangle reports `left`, `top`, `width` and `height`. Add the width and
height to get its right and bottom edges. If `open` is false, stop driving.
Closing or replacing the tour resolves outstanding navigation as closed.
`styles` is `adopted` or `element` when the overlay's stylesheet applies, and
`blocked` when the page refused it. Other calls, each returning the same
status object:

| Call | Effect |
|---|---|
| `SessionWalkthroughTour.status()` | Current state and geometry, synchronous |
| `SessionWalkthroughTour.goTo(i)` | Show step `i` (from 0); resolves when it is ready |
| `SessionWalkthroughTour.next()` / `.prev()` | Move one step |
| `SessionWalkthroughTour.close()` | Close the tour and remove its overlay, listeners and saved tour state |

The overlay adds one root (`#session-walkthrough-tour-root`) and one
stylesheet. The stylesheet is a constructed stylesheet in
`document.adoptedStyleSheets`, which a Content Security Policy `style-src`
does not block. Where constructed stylesheets are missing, it is a `<style>`
element that carries the page's nonce when the page has one. The root holds
the highlight ring and the card. The card shows a
title, a short body, and a request excerpt or a "Design decision" label.
It also shows "Step x of y", Previous, Next, Close and optional action
buttons. It is a
`role="dialog"` with an `aria-live` region that announces each step. Focus goes
to Next on start and returns to the previous element on Close. The keys are
←, → and Esc; arrow keys typed into a form field stay with the field. The
overlay never calls `alert`, `confirm` or `prompt`.

### Placement

The card is at most 350px wide. The target rectangle is first cut to its
scrolling containers and then clamped to the viewport, because wide tables
exceed both. The card goes below, above, right or left of the target, the
first side with room. Otherwise it goes to a corner, far bottom corner first,
choosing one that does not cover the target. When nothing fits, the overlay
scrolls the page once so the card fits below the target. Placement is
recomputed on scroll, resize (browser zoom included), page DOM changes and
the end of any CSS transition or animation. If there is too little space, the
card shortens its scrolling text region and keeps navigation outside it.
For `overlaps: true`, select a smaller target such as the filter instead of
a panel or a table header instead of a table. Recheck before handoff. If
there is still no room, mark that step "Not shown" and explain why.

Before it places the card, the overlay waits until the target stops moving,
for at most `settleTimeout` (1000 ms). A menu that opens with a CSS transition
is measured when the transition ends, not halfway through. When a framework
re-creates the target node, the overlay queries the step's `target` again.

### Tour definition

Use a factory with stable, non-sensitive tour and step IDs. A normal
injection starts at the beginning. For recovery see [Reload](#resilience).

```js
(function (root, defineTour) {
  if (typeof module === 'object' && module && module.exports) { module.exports = defineTour; return; }
  root.SessionWalkthroughTour.start(defineTour);
})(typeof globalThis !== 'undefined' ? globalThis : window, function myTour(api) {
  return {
    id: 'orders-create-ticket',
    title: 'Create Ticket action',
    guard: { setInterval: function (fn, delay) { return delay === 30000; }, reArm: function (ctx) {} },
    navigate: function (ctx, route) { /* optional SPA router push */ },
    onClose: function (ctx) { /* optional: undo what the tour itself set */ },
    steps: [ /* step objects */ ]
  };
});
```

`onClose` runs once when the tour closes, before the overlay removes itself.
It may close a menu the tour opened, or put back a value that an action set
while the control still holds that value. It never resets a whole form: a
form-wide discard also drops the edits the user made during the tour.

Step fields:

| Field | Meaning |
|---|---|
| `id`, `title` | Required. A unique id and a short title naming the new or changed element |
| `quote` or `designDecision` | Exactly one. A safe excerpt or paraphrase of the requested outcome, or the reason for another design choice (shown as "Design decision") |
| `target` | Required. A selector, or `function (ctx)` returning an element. Re-queried on every step and after every action, because frameworks re-create nodes |
| `body` | A string, or `function (ctx)` that reads live page values. Never hard-code figures |
| `list` | Optional bullet items, or a function returning them |
| `setup` | `async function (ctx)`. Puts the page into the state the step explains through adapter hooks, such as the page component's own methods. Retried until it stops throwing or `setupTimeout` passes, so it can wait for a component to mount. Re-run after each action, so keep it idempotent |
| `poll` | A timeout in ms, or `{ timeout, interval, hiddenReason }`. Waits for a visible target. If none appears, the card says why, using `hiddenReason` (for example "hidden for this role") |
| `actions` | `[{ label, run(ctx) }]`. User-triggered changes to known, non-persisting controls only. The submit guard cannot prevent autosave listeners |
| `watch` | `{ interval, check(ctx) }`. Polls page data and shows the returned text, for example when the user's own save has landed |
| `route` | Optional. Passed to the tour's `navigate` hook before the step, so one tour can span client-side routes |

`ctx` gives `window`, `document`, `$`, `$$`, `text(selector)`, `wait(ms)`,
`poll(fn, opts)`, `setValue(target, value)` (sets the value and fires `input`
and `change`), `click(target)` (only to open a menu or tab), `navigate(route)`,
`index`, `total` and `state` (an object kept per step for the whole tour).
The `setValue`, `click` and `navigate` helpers expire when the step changes
or the tour closes. Closing a tour releases its form listener immediately.
It cannot cancel a request already sent by page code. Keep callbacks short
and avoid deferred writes or direct page mutations.

### Adapter hooks

The core has no framework code. Reach a component through the page itself.
For Vue 2, find the component instance through `el.__vue__` and call its
methods. Vue 2 sets `__vue__` in production builds too.

```js
function vm(ctx, selector) {
  var el = ctx.$(selector);
  while (el && !el.__vue__) el = el.parentElement;
  if (!el) throw new Error('component not mounted yet');
  // On a root element shared with a parent (the app root, a wrapper),
  // el.__vue__ is the outermost instance. Step down to the one that renders el.
  var inst = el.__vue__;
  for (var i = 0; i < inst.$children.length; i++) {
    if (inst.$children[i].$el === el) { inst = inst.$children[i]; i = -1; }
  }
  return inst;
}
// setup: function (ctx) { vm(ctx, '.order-view').openActionsMenu(); }
```

Throwing from `setup` while the component is not mounted makes the overlay
retry.

### Resilience

- **Reload.** The overlay stores only a format version, tour ID and step ID
  under `session-walkthrough-tour` in `sessionStorage`. Close removes the key.
  Only resume when asked. Review the original files again. Inject the overlay
  and change the final start call in your scratch tour to
  `root.SessionWalkthroughTour.start(defineTour, {resume: true})`.
  The matching step must still exist in the same tour. Legacy, missing,
  mismatched or unreadable records start at the first step. Treat page
  storage as untrusted data. Never execute code retrieved from it.
- **Auto-reload timers.** `guard.setInterval` is a predicate over
  `(fn, delay)`. While the tour is open the overlay wraps `window.setInterval`,
  and matching intervals do nothing. Only intervals registered after injection
  are gated. `guard.reArm(ctx)` runs once after the wrap so the page can
  re-register its timer, for example through a component method. Close
  restores the native `setInterval` and lets gated timers run again.
- **SPA routes.** The overlay root survives client-side navigation. Steps with
  `route` call the tour's `navigate` hook (for example a router push) first.
- **Re-injection** closes the previous instance. Use the same explicit resume procedure to retain the position.

### Cleanup

Close (button, × or Esc) removes every node, listener, stylesheet, observer
and storage key the overlay added, restores every wrapped global, and removes
the `SessionWalkthroughTour` global.

## Authoring a tour

- Put every change to a field value behind an action button, so the user
  chooses it. `setup` opens menus, tabs and panels, and leaves field values
  as they are. Never call the page's discard or reset from a step.
- Name the control and explain what changes for the user. Cover useful
  disabled states and the result. Adapt the order and length to the flow.
  List omissions under "Not shown" when relevant.
- Keep setup idempotent. Opening a menu or tab must preserve edits.
  Leave autosaving fields untouched, even in an action callback.
- A route change can lose unsaved work. Complete route steps before any
  edits and avoid steps that navigate away from an edited page.

## Procedure

1. Check authority, readiness and identity as above. Mark inaccessible
   steps "not verified". Use `new_page` and a new tab. Leave the user's
   tabs untouched.
2. Read `window.innerWidth` and `window.devicePixelRatio`. Use `emulate`
   for phone layouts, never `resize_page`. Restore any changed emulation
   after the tour, including on error. If the user is driving, wait for an
   agreed handback before changing the tab.
3. Review both files. Put the tour in scratch space outside the app.
   Inject the overlay and tour with `evaluate_script`. Check `open` before
   each call. Stop when the user takes over or closes the tour. Close removes
   the `SessionWalkthroughTour` global, so a later call fails as undefined.
   Treat that as closed, and do not re-inject the tour. After a page reload,
   follow the reload procedure instead.
4. Dry-run each step with `goTo(i)`. Do not trigger actions. Check the target,
   card, visible text, and navigation with the reported geometry or
   `getBoundingClientRect()`. Check `error`, `missing` and `overlaps`.
   Explain any inaccessible control. Close the tour if styles are blocked.
5. Compare page data before and after the dry run. Inspect requests for
   unexpected writes. Use a read-only demo when effects are unclear.
   If anything changed unexpectedly, stop and report the observed effects.
   Never retry a write to test it.
6. With the tour still open and control still yours, call `goTo(0)`.
   Explain Next, Previous, the arrow keys and Esc. Leave the tab to the user.
   A live demonstration grants no permission to capture screenshots or video.

## Example

`examples/live-tour/` has a synthetic demo page and a nine-step tour that
exercises every feature. Its README explains both ways to run it.
