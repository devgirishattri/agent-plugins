'use strict';
// node --test scripts/tour/tests/overlay.test.js
// Pure placement and navigation math, plus runtime behaviour against a small
// DOM shim: cleanup completeness, sessionStorage restore and the setInterval
// guard. The example tour in examples/live-tour is checked as a fixture.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const api = require('../overlay.js');
const { createWindow, snapshot, FakeEvent } = require('./fake-dom.js');

const PLUGIN = path.resolve(__dirname, '..', '..', '..');
const DEMO_TOUR = path.join(PLUGIN, 'examples', 'live-tour', 'demo-tour.js');
const VP = { width: 1280, height: 800 };
const CARD = { width: 350, height: 200 };

function overlaps(placement) {
  return api.rectsOverlap(
    { left: placement.left, top: placement.top, width: placement.width, height: placement.height },
    placement.target
  );
}

// ---------------------------------------------------------------------------
// Placement math
// ---------------------------------------------------------------------------

test('clampRect intersects with the viewport and drops off-screen rectangles', () => {
  assert.deepEqual(api.clampRect({ left: -50, top: 10, width: 2000, height: 100 }, VP),
    { left: 0, top: 10, right: 1280, bottom: 110, width: 1280, height: 100 });
  assert.equal(api.clampRect({ left: 0, top: 900, width: 10, height: 10 }, VP), null);
  assert.equal(api.clampRect({ left: 10, top: 10, width: 0, height: 10 }, VP), null);
  assert.equal(api.clampRect(null, VP), null);
});

test('placement prefers below when there is room', () => {
  const p = api.computePlacement({ left: 100, top: 100, width: 200, height: 40 }, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(p.side, 'below');
  assert.equal(p.top, 152);
  assert.equal(p.left, 100);
  assert.equal(p.overlaps, false);
});

test('placement goes above when the target sits near the bottom', () => {
  const p = api.computePlacement({ left: 100, top: 700, width: 200, height: 40 }, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(p.side, 'above');
  assert.equal(p.top, 700 - 12 - 200);
  assert.equal(overlaps(p), false);
});

test('placement goes right, then left, when a tall target leaves no vertical room', () => {
  const right = api.computePlacement({ left: 50, top: 20, width: 300, height: 760 }, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(right.side, 'right');
  assert.equal(right.left, 362);
  assert.equal(overlaps(right), false);
  const left = api.computePlacement({ left: 900, top: 20, width: 300, height: 760 }, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(left.side, 'left');
  assert.equal(left.left, 900 - 12 - 350);
  assert.equal(overlaps(left), false);
});

test('placement clamps the card horizontally inside the viewport', () => {
  const p = api.computePlacement({ left: 1200, top: 100, width: 60, height: 30 }, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(p.side, 'below');
  assert.equal(p.left, 1280 - 8 - 350);
  const q = api.computePlacement({ left: -40, top: 100, width: 60, height: 30 }, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(q.left, 8);
});

test('a wide scrolling table is clamped to the viewport before placement', () => {
  const table = { left: 120, top: 300, width: 1800, height: 140 };
  const p = api.computePlacement(table, VP, CARD, { gap: 12, margin: 8, padding: 4 });
  assert.equal(p.target.right, 1280, 'the target is clamped at the right edge');
  assert.equal(p.target.left, 116);
  assert.equal(p.side, 'below');
  assert.equal(overlaps(p), false);
  assert.ok(p.left + p.width <= 1280 - 8);
});

test('placement falls back to the far bottom corner and never covers the target when avoidable', () => {
  // A wide band: no side has room, the bottom corners touch it, the top-left does not.
  const band = { left: 300, top: 210, width: 900, height: 150 };
  const p = api.computePlacement(band, { width: 1280, height: 500 }, CARD, { gap: 12, margin: 8 });
  assert.equal(p.side, 'corner');
  assert.equal(p.corner, 'top-left');
  assert.equal(p.overlaps, false);
  // Target on the right half: the far bottom corner is bottom-left.
  const small = api.computePlacement({ left: 1000, top: 360, width: 200, height: 60 }, { width: 1280, height: 600 },
    { width: 350, height: 260 }, { gap: 12, margin: 8, order: [] });
  assert.equal(small.corner, 'bottom-left');
  assert.equal(small.left, 8);
  assert.equal(small.top, 600 - 8 - 260);
});

test('placement reports an unavoidable overlap instead of hiding it', () => {
  const whole = { left: 0, top: 0, width: 1280, height: 800 };
  const p = api.computePlacement(whole, VP, CARD, {});
  assert.equal(p.side, 'corner');
  assert.equal(p.overlaps, true);
});

test('a missing target puts the card in the bottom-right corner', () => {
  const p = api.computePlacement(null, VP, CARD, { margin: 8 });
  assert.equal(p.side, 'corner');
  assert.equal(p.corner, 'bottom-right');
  assert.equal(p.target, null);
  assert.equal(p.left, 1280 - 8 - 350);
  assert.equal(p.top, 800 - 8 - 200);
});

test('the card is at most 350px wide and shrinks on narrow viewports', () => {
  assert.equal(api.cardWidthFor({ width: 1280, height: 800 }), 350);
  assert.equal(api.cardWidthFor({ width: 320, height: 640 }, 350, 8), 304);
  const p = api.computePlacement({ left: 10, top: 10, width: 100, height: 20 }, { width: 320, height: 640 },
    { width: 350, height: 200 }, { margin: 8 });
  assert.equal(p.width, 304);
});

test('fitScrollDelta scrolls a tall band so the card fits below it, and gives up on oversized targets', () => {
  const band = { left: 0, top: 200, width: 1280, height: 400 };
  const delta = api.fitScrollDelta(band, VP, CARD, { gap: 12, margin: 8 });
  assert.ok(delta > 0);
  const moved = { ...band, top: band.top - delta };
  const p = api.computePlacement(moved, VP, CARD, { gap: 12, margin: 8 });
  assert.equal(p.side, 'below');
  assert.equal(p.overlaps, false);
  assert.equal(api.fitScrollDelta({ left: 0, top: 0, width: 1280, height: 790 }, VP, CARD, {}), null);
  assert.equal(api.fitScrollDelta({ left: 10, top: 10, width: 10, height: 10 }, VP, CARD, {}), 0);
});

// ---------------------------------------------------------------------------
// Navigation state machine
// ---------------------------------------------------------------------------

test('navigation moves within bounds and closes on close or finish', () => {
  let s = { index: 0, total: 3, closed: false };
  s = api.navReduce(s, { type: 'prev' });
  assert.equal(s.index, 0);
  s = api.navReduce(s, { type: 'next' });
  s = api.navReduce(s, { type: 'next' });
  assert.equal(s.index, 2);
  s = api.navReduce(s, { type: 'next' });
  assert.equal(s.index, 2, 'next on the last step stays');
  assert.equal(s.closed, false);
  s = api.navReduce(s, { type: 'goto', index: 99 });
  assert.equal(s.index, 2);
  s = api.navReduce(s, { type: 'goto', index: -5 });
  assert.equal(s.index, 0);
  assert.equal(api.navReduce(s, { type: 'finish' }).closed, true);
  const closed = api.navReduce(s, { type: 'close' });
  assert.equal(closed.closed, true);
  assert.deepEqual(api.navReduce(closed, { type: 'next' }), closed, 'a closed tour ignores input');
  assert.notEqual(api.navReduce(s, { type: 'unknown' }), s, 'the reducer never mutates its input');
});

test('keys map to navigation actions', () => {
  assert.deepEqual(api.keyToAction('ArrowRight'), { type: 'next' });
  assert.deepEqual(api.keyToAction('ArrowLeft'), { type: 'prev' });
  assert.deepEqual(api.keyToAction('Escape'), { type: 'close' });
  assert.equal(api.keyToAction('Enter'), null);
});

// ---------------------------------------------------------------------------
// Tour validation and the demo fixture
// ---------------------------------------------------------------------------

test('validateTour requires a target and exactly one of quote or designDecision', () => {
  const ok = { id: 't', steps: [{ id: 'a', title: 'A', target: '#a', quote: 'x' }] };
  assert.deepEqual(api.validateTour(ok), []);
  const bad = {
    id: 't',
    steps: [
      { id: 'a', title: 'A', quote: 'x' },
      { id: 'b', title: 'B', target: '#b' },
      { id: 'c', title: 'C', target: '#c', quote: 'x', designDecision: 'y' },
      { id: 'c', title: 'D', target: '#d', quote: 'x', actions: [{ label: 'no run' }] }
    ]
  };
  const problems = api.validateTour(bad).join('\n');
  assert.match(problems, /step 1: target/);
  assert.match(problems, /step 2: needs exactly one of quote or designDecision/);
  assert.match(problems, /step 3: needs exactly one/);
  assert.match(problems, /step 4: duplicate id c/);
  assert.match(problems, /step 4: action 1 needs a label and a run function/);
});

test('fixture: every demo-tour step has a target and a quote or a design decision', () => {
  const defineTour = require(DEMO_TOUR);
  const tour = defineTour(api);
  assert.deepEqual(api.validateTour(tour), []);
  assert.ok(tour.steps.length >= 7 && tour.steps.length <= 10, 'about eight steps');
  for (const step of tour.steps) {
    assert.ok(typeof step.target === 'string' || typeof step.target === 'function', step.id + ' target');
    assert.ok(Boolean(step.quote) !== Boolean(step.designDecision), step.id + ' quote xor designDecision');
  }
});

test('fixture: the demo tour demonstrates every overlay feature', () => {
  const tour = require(DEMO_TOUR)(api);
  const steps = tour.steps;
  assert.ok(steps.some((s) => typeof s.setup === 'function'), 'setup');
  assert.ok(steps.some((s) => s.poll && s.poll.timeout), 'poll');
  assert.ok(steps.some((s) => s.poll && s.poll.hiddenReason), 'hidden-element explanation');
  assert.ok(steps.some((s) => Array.isArray(s.actions) && s.actions.length), 'action');
  assert.ok(steps.some((s) => s.watch && typeof s.watch.check === 'function'), 'watch');
  assert.ok(steps.some((s) => s.designDecision), 'design decision');
  assert.ok(steps.some((s) => typeof s.body === 'function'), 'live body text');
  assert.equal(steps[steps.length - 1].title, 'Not shown', 'final Not shown step');
  assert.equal(typeof tour.guard.setInterval, 'function', 'setInterval guard');
});

test('fixture: demo-tour actions only set controls', () => {
  const source = fs.readFileSync(DEMO_TOUR, 'utf8');
  const runs = source.split('run: function').slice(1).map((chunk) => chunk.split('\n          }')[0]);
  assert.ok(runs.length >= 3);
  for (const body of runs) {
    assert.doesNotMatch(body, /\.submit\(|requestSubmit|ctx\.click|save\(|fetch\(|XMLHttpRequest/, body);
    assert.match(body, /ctx\.setValue/);
  }
});

test('fixture: the demo page is synthetic and self-contained', () => {
  const html = fs.readFileSync(path.join(PLUGIN, 'examples', 'live-tour', 'demo.html'), 'utf8');
  assert.doesNotMatch(html, /https?:\/\//, 'no network URLs');
  assert.doesNotMatch(html, /fetch\(|XMLHttpRequest|WebSocket/, 'no network calls');
  assert.doesNotMatch(html, /\balert\(|\bconfirm\(|\bprompt\(/, 'no native dialogs');
  assert.doesNotMatch(html, /@[a-z0-9-]+\.[a-z]{2,}/i, 'no e-mail addresses');
  for (const id of ['order-menu-button', 'action-create-ticket', 'dirty-banner', 'ticket-filter', 'associations-body',
    'refresh-status', 'line-items-table', 'admin-refund', 'save-button']) {
    assert.match(html, new RegExp('id="' + id + '"'), id);
  }
});

test('the overlay source never uses native dialogs', () => {
  const source = fs.readFileSync(path.join(__dirname, '..', 'overlay.js'), 'utf8');
  assert.doesNotMatch(source, /\balert\(|\bconfirm\(|\bprompt\(/);
  assert.doesNotMatch(source, /innerHTML/);
});

// ---------------------------------------------------------------------------
// Runtime against the DOM shim
// ---------------------------------------------------------------------------

function pageWith(win, ids) {
  const els = {};
  for (const [id, rect] of Object.entries(ids)) {
    const el = win.document.createElement('div');
    el.setAttribute('id', id);
    el.rect = rect;
    win.document.body.appendChild(el);
    els[id] = el;
  }
  return els;
}

function simpleTour(extra) {
  return function simple() {
    return Object.assign({
      id: 'simple',
      steps: [
        { id: 'one', title: 'One', target: '#a', quote: 'first line' },
        { id: 'two', title: 'Two', target: '#b', designDecision: 'chosen', body: () => 'live' },
        { id: 'three', title: 'Three', target: '#missing', quote: 'third', poll: { timeout: 50, hiddenReason: 'hidden for this role' } }
      ]
    }, extra || {});
  };
}

const RECTS = { a: { left: 100, top: 100, width: 200, height: 40 }, b: { left: 600, top: 500, width: 100, height: 40 } };

test('demo: Next keeps the menu item highlighted and an outside click closes the menu', async () => {
  const win = createWindow();
  const doc = win.document;
  const html = fs.readFileSync(path.join(PLUGIN, 'examples', 'live-tour', 'demo.html'), 'utf8');
  for (const [, tag, id] of html.matchAll(/<(\w+)[^>]* id="([^"]+)"/g)) {
    const el = doc.body.appendChild(doc.createElement(tag));
    el.id = id;
    el.rect = RECTS.a;
  }
  const menu = doc.getElementById('order-menu');
  menu.hidden = true;
  const row = menu.appendChild(doc.getElementById('action-create-ticket-row'));
  row.rect = () => menu.hidden ? { ...RECTS.a, height: 0 } : RECTS.a;
  Object.assign(doc.getElementById('line-items-table'), { tBodies: [{}], replaceChild() {} });
  require('node:vm').runInNewContext(html.split('<script>')[1].split('</script>')[0],
    { window: win, document: doc, location: { search: '' }, setInterval() {}, clearInterval() {} });
  const demo = require(DEMO_TOUR)(api);
  const c = api.start(() => ({ ...demo, options: { pollTimeout: 50, pollInterval: 10 } }), { window: win });
  await c.ready();
  doc.querySelector('.swt-primary').click();
  const status = await c.ready();
  assert.equal(status.stepId, 'create-ticket-action');
  assert.equal(menu.hidden, false);
  assert.ok(status.targetRect);
  doc.body.click();
  assert.equal(menu.hidden, true);
  c.close();
});

test('runtime: steps highlight their targets, explain missing ones and respond to keys', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const c = api.start(simpleTour(), { window: win });
  let st = await c.ready();
  assert.equal(st.step, 1);
  assert.equal(st.stepId, 'one');
  assert.equal(st.side, 'below');
  assert.equal(st.overlaps, false);
  const card = win.document.querySelector('.swt-card');
  assert.equal(card.getAttribute('role'), 'dialog');
  assert.match(card.textContent, /Step 1 of 3/);
  assert.match(card.textContent, /“first line”/);
  const live = win.document.querySelector('[aria-live]');
  assert.match(live.textContent, /Step 1 of 3: One/);

  const keydown = (key, target) => {
    const e = new FakeEvent('keydown', { key, bubbles: true });
    (target || win.document.body).dispatchEvent(e);
    return e;
  };
  const input = win.document.createElement('input');
  win.document.body.appendChild(input);
  keydown('ArrowRight', input);
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(c.status().step, 1, 'arrows typed into a field stay with the field');

  keydown('ArrowRight');
  st = await c.ready();
  assert.equal(st.step, 2);
  assert.match(card.textContent, /Design decision/);
  assert.match(card.textContent, /live/);

  st = await c.goTo(2);
  assert.equal(st.missing, true);
  assert.equal(st.reason, 'hidden for this role');
  assert.match(card.textContent, /Not shown here: hidden for this role/);
  assert.equal(st.side, 'corner');

  keydown('ArrowLeft');
  assert.equal((await c.ready()).step, 2);
  keydown('Escape');
  assert.equal(c.status().open, false);
});

test('runtime: ready() resolves at once when the step is already shown', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const c = api.start(simpleTour(), { window: win });
  await c.ready();
  const st = await Promise.race([c.ready(), new Promise((r) => setTimeout(() => r('timeout'), 200))]);
  assert.notEqual(st, 'timeout');
  assert.equal(st.step, 1);
  assert.equal((await api.whenReady(win)).step, 1);
  c.close();
});

test('cleanup: Close leaves no nodes, listeners, storage keys or wrapped globals', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  win.SessionWalkthroughTour = api;
  const before = snapshot(win);
  const nativeSetInterval = win.setInterval;
  const c = api.start(simpleTour({ guard: { setInterval: () => true } }), { window: win });
  await c.ready();
  const during = snapshot(win);
  assert.ok(during.nodeCount > before.nodeCount);
  assert.ok(during.documentListeners > before.documentListeners);
  assert.ok(during.windowListeners > before.windowListeners);
  assert.ok(during.elementListeners > 0);
  assert.deepEqual(during.storageKeys, [api.STORAGE_KEY]);
  assert.notEqual(win.setInterval, nativeSetInterval);
  assert.ok(win[api.CONTROLLER_KEY]);

  c.close();
  const after = snapshot(win);
  assert.equal(after.nodeCount, before.nodeCount, 'nodes');
  assert.equal(after.documentListeners, before.documentListeners, 'document listeners');
  assert.equal(after.windowListeners, before.windowListeners, 'window listeners');
  assert.equal(after.elementListeners, before.elementListeners, 'element listeners');
  assert.deepEqual(after.storageKeys, [], 'storage keys');
  assert.equal(win.setInterval, nativeSetInterval, 'setInterval restored');
  assert.equal(win.setTimeout, before.setTimeout, 'setTimeout untouched');
  assert.equal(win[api.CONTROLLER_KEY], undefined, 'controller removed');
  assert.equal(win.SessionWalkthroughTour, undefined, 'global API removed');
  assert.equal(win.document.getElementById(api.ROOT_ID), null);
  assert.equal(win.document.getElementById(api.STYLE_ID), null);
});

test('cleanup: re-injecting replaces the previous instance', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const first = api.start(simpleTour(), { window: win });
  await first.ready();
  const second = api.start(simpleTour(), { window: win });
  await second.ready();
  assert.equal(first.status().open, false);
  assert.equal(win.document.querySelectorAll('#' + api.ROOT_ID).length, 1);
  assert.equal(win.document.querySelectorAll('#' + api.STYLE_ID).length, 1);
  assert.equal(win[api.CONTROLLER_KEY], second);
  second.close();
  assert.equal(win.document.querySelectorAll('#' + api.ROOT_ID).length, 0);
});

test('reload stores only IDs and resumes a matching reviewed step on request', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const c = api.start(simpleTour(), { window: win });
  await c.ready();
  await c.goTo(1);
  const saved = win.sessionStorage.getItem(api.STORAGE_KEY);
  assert.deepEqual(JSON.parse(saved), { version: 2, tourId: 'simple', stepId: 'two' });
  c.close();
  const definition = simpleTour()();
  // A reordered definition must select by identity, never by array index.
  definition.steps.push(definition.steps.splice(1, 1)[0]);
  const cases = [
    [saved, true, 'two'],
    [saved, false, 'one'],
    [JSON.stringify({version: 2, tourId: 'other', stepId: 'two'}), true, 'one'],
    [JSON.stringify({version: 2, tourId: 'simple', stepId: 'removed'}), true, 'one'],
    [JSON.stringify({version: 1, tourId: 'simple', step: 1, program: 'unused'}), true, 'one'],
    ['invalid', true, 'one']
  ];
  for (const [record, resume, expected] of cases) {
    const reloaded = createWindow();
    reloaded.sessionStorage.setItem(api.STORAGE_KEY, record);
    pageWith(reloaded, RECTS);
    const opts = { window: reloaded };
    if (resume) opts.resume = true;
    const restored = api.start(() => definition, opts);
    assert.equal((await restored.ready()).stepId, expected);
    restored.close();
    assert.equal(reloaded.sessionStorage.getItem(api.STORAGE_KEY), null);
  }
});

test('runtime: scroll a fully clipped control into its panel and leave a partly visible table in place', async () => {
  const win = createWindow();
  const { panel, a, b } = pageWith(win, {
    panel: { left: 30, top: 50, width: 300, height: 100 },
    a: { left: 50, top: 250, width: 100, height: 40 },
    b: { left: -100, top: 60, width: 1800, height: 40 }
  });
  panel.appendChild(a);
  panel.appendChild(b);
  win.getComputedStyle = () => ({ overflowX: 'auto', overflowY: 'auto' });
  a.scrollIntoView = () => { a.rect.top = 70; };
  const c = api.start(simpleTour(), { window: win });
  assert.equal((await c.ready()).targetRect?.top, 70);
  assert.equal((await c.next()).targetRect.width, 300);
  assert.equal(b.scrolledIntoView, undefined);
  assert.deepEqual(win.scrolls, []);
  c.close();
});

test('runtime: a wide table stays still and a button cut off at the bottom scrolls fully into view', async () => {
  const win = createWindow({ width: 1200, height: 800 });
  const doc = win.document;
  const table = doc.body.appendChild(doc.createElement('table'));
  table.id = 'a';
  table.rect = { left: 40, top: 100, width: 1800, height: 40 };
  const button = doc.body.appendChild(doc.createElement('button'));
  button.id = 'b';
  button.rect = { left: 40, top: 790, width: 120, height: 40 };
  button.scrollIntoView = () => { button.rect.top = 380; };

  const c = api.start(simpleTour(), { window: win });
  assert.equal((await c.ready()).targetRect.width, 1160);
  assert.equal(table.scrolledIntoView, undefined);
  assert.deepEqual(win.scrolls, []);
  assert.equal((await c.next()).targetRect.height, 40);
  c.close();
});

test('scrolling the tour keeps its place through page scrolling and remeasurement', async () => {
  const win = createWindow({width: 320, height: 568});
  pageWith(win, {a: {left: 8, top: 264, width: 304, height: 40},
    b: {left: 8, top: 160, width: 100, height: 40}});
  const c = api.start(simpleTour(), {window: win});
  const card = win.document.querySelector('.swt-card');
  const text = card.querySelector('.swt-content');
  card.fixedHeight = 366;
  await c.ready();
  assert.ok(card.style.maxHeight);
  const measure = card.getBoundingClientRect.bind(card);
  let measurements = 0;
  card.getBoundingClientRect = () => {
    measurements++;
    // The browser clamps scrollTop when all the text fits at full height.
    if (!card.style.maxHeight) text.scrollTop = 0;
    return measure();
  };
  text.scrollTop = 42;
  const frames = [];
  win.requestAnimationFrame = (fn) => frames.push(fn);
  win.dispatchEvent(new FakeEvent('scroll', {target: text}));
  assert.equal(frames.length, 0, 'inner scrolling does not move the target');
  win.dispatchEvent(new FakeEvent('scroll', {target: win.document}));
  assert.equal(frames.length, 1);
  frames.shift()();
  assert.ok(measurements > 0, 'the page still drives positioning');
  assert.equal(text.scrollTop, 42, 'the same step keeps its scroll position');
  await c.goTo(1);
  assert.equal(text.scrollTop, 0, 'navigation starts at the top');
  c.close();
});

test('compact layouts keep the highlighted control clear and navigation outside scrolling text', async () => {
  const steps = require(DEMO_TOUR)(api).steps;
  assert.equal(steps[4].target, '#ticket-filter');
  assert.equal(steps[5].target, '#line-items-table thead');
  // Real card heights, with a centered field, filter or single header row.
  for (const [width, height, cardHeight, targetHeight] of [
    [320, 568, 366, 39], [320, 568, 272, 36], [320, 568, 255, 32], [320, 568, 328, 37],
    [844, 390, 251, 36], [844, 390, 235, 32], [844, 390, 336, 79]
  ]) {
    const win = createWindow({width, height});
    pageWith(win, {a: {left: 8, top: (height - targetHeight) / 2, width: width - 16, height: targetHeight}});
    const c = api.start(simpleTour(), {window: win});
    const card = win.document.querySelector('.swt-card');
    card.fixedHeight = cardHeight;
    const s = await c.ready();
    assert.equal(s.overlaps, false, 'target covered at ' + width + 'x' + height);
    assert.ok(s.targetRect);
    const r = s.cardRect;
    const full = api.computePlacement(s.targetRect, {width, height}, {width: r.width, height: cardHeight},
      {padding: 4, gap: 12, margin: 8});
    if (full.overlaps) assert.ok(r.height >= 120 && r.height < cardHeight);
    else assert.equal(r.height, cardHeight, 'no shrink when a corner fits');
    assert.ok(r.top >= 0 && r.left >= 0 && r.top + r.height <= height && r.left + r.width <= width);
    const body = card.querySelector('.swt-content');
    assert.ok(body.contains(card.querySelector('.swt-title')));
    assert.ok(!body.contains(card.querySelector('.swt-nav')));
    body.scrollTop = 80;
    win.innerHeight = 1250;
    const large = await c.goTo(0);
    assert.equal(large.cardRect.height, cardHeight, 'restore full-size card');
    assert.equal(body.scrollTop, 0);
    c.close();
  }
});

for (const move of ['goTo', 'next', 'prev']) {
  for (const end of ['close', 'replace']) {
    test('navigation: ' + move + ' resolves on ' + end + ' during polling', { timeout: 2000 }, async () => {
      const win = createWindow();
      pageWith(win, RECTS);
      let entered;
      const polling = new Promise(resolve => { entered = resolve; });
      win.setTimeout = (fn, ms) => {
        const id = setTimeout(fn, ms);
        if (ms === 37) entered();
        return id;
      };
      const tour = simpleTour()();
      tour.steps[2].poll = { timeout: 200, interval: 37 };
      tour.steps.splice(1, 0, tour.steps.pop());
      const c = api.start(() => tour, { window: win, startAt: move === 'prev' ? 2 : 0 });
      await c.ready();
      const navigation = c[move](1);
      const ready = c.ready();
      await polling;
      let other;
      if (end === 'replace') other = api.start(simpleTour(), { window: win });
      else c.close();
      assert.equal((await ready).open, false);
      assert.equal((await navigation).open, false);
      if (other) {
        assert.equal((await other.ready()).stepId, 'one');
        other.close();
      }
    });
  }
}

test('replacement releases a pending setup before its late callback runs', { timeout: 2000 }, async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  let release;
  const waiting = new Promise(resolve => { release = resolve; });
  const tour = simpleTour()();
  tour.steps[1].setup = () => waiting;
  const c = api.start(() => tour, {window: win});
  await c.ready();
  const blocked = c.next();
  const replacement = api.start(simpleTour(), {window: win});
  assert.equal((await blocked).open, false);
  await replacement.ready();
  release();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(win[api.CONTROLLER_KEY], replacement);
  assert.equal(replacement.status().stepId, 'one');
  assert.equal(api.readRecord(win.sessionStorage).stepId, 'one');
  replacement.close();
});

test('sessionStorage: a fresh start after Close begins at step 1', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const c = api.start(simpleTour(), { window: win });
  await c.ready();
  await c.goTo(1);
  c.close();
  const again = api.start(simpleTour(), { window: win });
  assert.equal((await again.ready()).step, 1);
  again.close();
});

test('setInterval guard gates matching timers and restores the native function', async () => {
  const win = createWindow();
  const native = win.setInterval;
  const guard = api.installIntervalGuard(win, (fn) => fn.name === 'autoReload');
  assert.notEqual(win.setInterval, native);
  let reloads = 0;
  let others = 0;
  const a = win.setInterval(function autoReload() { reloads += 1; }, 5);
  const b = win.setInterval(function other() { others += 1; }, 5);
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(reloads, 0, 'matching interval paused');
  assert.ok(others > 0, 'other intervals run');
  assert.ok(guard.state.blocked > 0);
  assert.equal(guard.state.gated, 1);
  assert.equal(guard.restore(), true);
  assert.equal(win.setInterval, native, 'native setInterval restored');
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(reloads > 0, 'gated interval resumes after restore');
  clearInterval(a);
  clearInterval(b);
});

test('setInterval guard: a stale wrapper is unwrapped to the native function', () => {
  const win = createWindow();
  const native = win.setInterval;
  api.installIntervalGuard(win, () => false); // lost instance never restored
  const second = api.installIntervalGuard(win, () => false);
  second.restore();
  assert.equal(win.setInterval, native);
});

test('runtime: guard.reArm runs once and the tour pauses the page timer', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  let ticks = 0;
  let timer = null;
  const reArm = () => {
    if (timer) clearInterval(timer);
    timer = win.setInterval(function pageReload() { ticks += 1; }, 5);
  };
  const c = api.start(simpleTour({ guard: { setInterval: (fn) => fn.name === 'pageReload', reArm } }), { window: win });
  await c.ready();
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(ticks, 0);
  assert.ok(c.status().guard.blocked > 0);
  c.close();
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(ticks > 0);
  clearInterval(timer);
});

test('runtime: setup retries until the component is mounted, then poll finds the target', async () => {
  const win = createWindow();
  let attempts = 0;
  const tour = () => ({
    id: 'late',
    options: { pollInterval: 5 },
    steps: [{
      id: 'late', title: 'Late', quote: 'q', target: '#late',
      setup(ctx) {
        attempts += 1;
        if (attempts < 3) throw new Error('component not mounted');
        ctx.wait(20).then(() => pageWith(win, { late: { left: 10, top: 10, width: 50, height: 20 } }));
      },
      poll: { timeout: 500 }
    }]
  });
  const c = api.start(tour, { window: win });
  const st = await c.ready();
  assert.equal(attempts, 3);
  assert.equal(st.missing, false);
  assert.equal(st.error, '');
  c.close();
});

test('runtime: leaving a step cancels its pending setup retry', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const tour = simpleTour({ options: { pollInterval: 10 } })();
  let attempts = 0;
  tour.steps[1].setup = () => {
    attempts += 1;
    if (attempts === 1) throw new Error('not mounted');
  };
  const c = api.start(() => tour, { window: win });
  await c.ready();
  const pending = c.next();
  assert.equal(attempts, 1);
  await c.prev();
  await pending;
  assert.equal(c.status().stepId, 'one');
  assert.equal(attempts, 1);
  c.close();
});

for (const end of ['close', 'replace']) {
  test('a pending action releases the submit guard on ' + end, { timeout: 2000 }, async () => {
    const win = createWindow();
    pageWith(win, RECTS);
    const form = win.document.createElement('form');
    win.document.body.appendChild(form);
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    const tour = simpleTour()();
    tour.steps[0].actions = [{ label: 'Preview', run: async ctx => {
      await pending;
      ctx.setValue('#a', 'stale');
    } }];
    const c = api.start(() => tour, { window: win });
    await c.ready();
    function blocked() {
      const event = new FakeEvent('submit', { bubbles: true });
      form.dispatchEvent(event);
      return event.defaultPrevented;
    }
    win.document.querySelector('.swt-actions').childNodes[0].click();
    assert.equal(blocked(), true);
    let replacement;
    if (end === 'replace') replacement = api.start(simpleTour(), { window: win });
    else c.close();
    assert.equal(blocked(), false);
    const field = win.document.querySelector('#a');
    field.value = 'user edit';
    release();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(blocked(), false);
    assert.equal(field.value, 'user edit');
    if (replacement) {
      assert.equal((await replacement.ready()).stepId, 'one');
      replacement.close();
    }
  });
}

test('late route failure leaves the newer step alone', { timeout: 2000 }, async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  let rejectRoute;
  const route = new Promise((resolve, reject) => { rejectRoute = reject; });
  const tour = simpleTour({ navigate: () => route })();
  tour.steps[1].route = '/pending';
  const c = api.start(() => tour, { window: win });
  await c.ready();
  const move = c.next();
  await c.prev();
  rejectRoute(new Error('expired route'));
  await move;
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(c.status().stepId, 'one');
  assert.equal(c.status().error, '');
  c.close();
});

test('a route rejected without an error object reports failure and releases ready', { timeout: 2000 }, async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const tour = simpleTour({ navigate: () => Promise.reject(null) })();
  tour.steps[1].route = '/unavailable';
  const c = api.start(() => tour, { window: win });
  await c.ready();
  const [navigation, ready] = await Promise.all([c.next(), c.ready()]);
  assert.match(navigation.error, /Navigation did not complete/);
  assert.equal(ready.error, navigation.error);
  assert.equal((await c.prev()).stepId, 'one');
  c.close();
});

test('runtime: actions set controls, cannot submit, and re-render the step', async () => {
  const win = createWindow();
  const els = pageWith(win, RECTS);
  const form = win.document.createElement('form');
  win.document.body.appendChild(form);
  let submitted = 0;
  form.addEventListener('submit', () => { submitted += 1; });
  const tour = () => ({
    id: 'acts',
    steps: [{
      id: 'a', title: 'A', target: '#a', quote: 'q',
      body: () => 'value is ' + els.a.value,
      actions: [
        { label: 'Set', run: (ctx) => { ctx.setValue('#a', 'chosen'); } },
        { label: 'Bad', run: () => { form.dispatchEvent(new FakeEvent('submit', { bubbles: true })); } }
      ]
    }]
  });
  const c = api.start(tour, { window: win });
  await c.ready();
  const buttons = win.document.querySelector('.swt-actions').childNodes;
  buttons[0].click();
  await c.ready();
  assert.equal(els.a.value, 'chosen');
  assert.match(win.document.querySelector('.swt-body').textContent, /value is chosen/);
  win.document.querySelector('.swt-actions').childNodes[1].click();
  const st = await c.ready();
  assert.equal(submitted, 0, 'the submit was cancelled before the page saw it');
  assert.match(st.error, /submit during the action was cancelled/);
  c.close();
});

test('runtime: watch shows when the user save lands', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const data = { revision: 1 };
  const tour = () => ({
    id: 'watch',
    steps: [{
      id: 'w', title: 'W', target: '#a', designDecision: 'd',
      watch: { interval: 5, check: () => (data.revision > 1 ? 'saved ' + data.revision : 'waiting') }
    }]
  });
  const c = api.start(tour, { window: win });
  assert.equal((await c.ready()).watch, 'waiting');
  data.revision = 2;
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(c.status().watch, 'saved 2');
  c.close();
});

test('runtime: the SPA navigation hook runs before a step with a route', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const routes = [];
  const tour = () => ({
    id: 'spa',
    navigate: (ctx, route) => { routes.push(route); },
    steps: [
      { id: 'a', title: 'A', target: '#a', quote: 'q' },
      { id: 'b', title: 'B', target: '#b', quote: 'q', route: '/orders/1/tickets' }
    ]
  });
  const c = api.start(tour, { window: win });
  await c.ready();
  await c.goTo(1);
  assert.deepEqual(routes, ['/orders/1/tickets']);
  assert.ok(win.document.getElementById(api.ROOT_ID), 'overlay kept across the route change');
  c.close();
});

test('runtime: an invalid tour is refused before anything is added to the page', () => {
  const win = createWindow();
  const before = snapshot(win);
  assert.throws(() => api.start(() => ({ id: 'x', steps: [{ id: 'a', title: 'A' }] }), { window: win }), /invalid/);
  const after = snapshot(win);
  assert.equal(after.nodeCount, before.nodeCount);
  assert.deepEqual(after.storageKeys, []);
});

// ---------------------------------------------------------------------------
// Pages found in the field: strict CSP, animated targets, re-created nodes
// ---------------------------------------------------------------------------

// Constructed stylesheets, as browsers provide them.
function withSheets(win) {
  win.CSSStyleSheet = class {
    replaceSync(text) { this.text = text; }
  };
  win.document.adoptedStyleSheets = [];
  return win;
}

test('styles: a constructed stylesheet is adopted instead of an inline <style>, and Close removes only it', async () => {
  const win = withSheets(createWindow());
  pageWith(win, RECTS);
  const pageSheet = new win.CSSStyleSheet();
  win.document.adoptedStyleSheets = [pageSheet];
  const c = api.start(simpleTour(), { window: win });
  const st = await c.ready();
  assert.equal(st.styles, 'adopted');
  assert.equal(win.document.getElementById(api.STYLE_ID), null, 'no inline <style>, which style-src would block');
  assert.equal(win.document.adoptedStyleSheets.length, 2);
  const mine = win.document.adoptedStyleSheets[1];
  assert.equal(mine[api.SHEET_MARK], true);
  assert.match(mine.text, /#session-walkthrough-tour-root/);

  // An app that assigns adoptedStyleSheets wholesale gets ours back on the next placement.
  win.document.adoptedStyleSheets = [pageSheet];
  await c.goTo(1);
  assert.ok(win.document.adoptedStyleSheets.includes(mine));

  c.close();
  assert.deepEqual(win.document.adoptedStyleSheets, [pageSheet], 'the page sheet stays, ours is gone');
});

test('styles: re-injection drops a lost instance\'s stylesheet', async () => {
  const win = withSheets(createWindow());
  pageWith(win, RECTS);
  const first = api.start(simpleTour(), { window: win });
  await first.ready();
  delete win[api.CONTROLLER_KEY]; // the old controller is unreachable
  const second = api.start(simpleTour(), { window: win });
  await second.ready();
  assert.equal(win.document.adoptedStyleSheets.length, 1);
  second.close();
  assert.equal(win.document.adoptedStyleSheets.length, 0);
});

test('styles: without constructed stylesheets the <style> fallback carries the page nonce', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  const script = win.document.createElement('script');
  script.setAttribute('nonce', '');
  script.nonce = 'abc123';
  win.document.head.appendChild(script);
  const c = api.start(simpleTour(), { window: win });
  const st = await c.ready();
  assert.equal(st.styles, 'element');
  assert.equal(win.document.getElementById(api.STYLE_ID).nonce, 'abc123');
  c.close();
  assert.equal(win.document.getElementById(api.STYLE_ID), null);
});

test('styles: status reports a stylesheet the page blocked', async () => {
  const win = createWindow();
  pageWith(win, RECTS);
  win.getComputedStyle = () => ({ position: 'static', overflowX: 'visible', overflowY: 'visible' });
  const c = api.start(simpleTour(), { window: win });
  assert.equal((await c.ready()).styles, 'blocked');
  c.close();
});

test('isAnimating sees finite transitions on the element or an ancestor, not endless ones', () => {
  const win = createWindow();
  const els = pageWith(win, { menu: { left: 0, top: 0, width: 10, height: 10 } });
  const row = win.document.createElement('li');
  els.menu.appendChild(row);
  const anim = (target, endTime, playState) => ({ playState: playState || 'running', effect: { target, getComputedTiming: () => ({ endTime }) } });
  win.document.getAnimations = () => [anim(els.menu, 300)];
  assert.equal(api.isAnimating(win.document, row), true, 'a transition on the parent menu');
  win.document.getAnimations = () => [anim(els.menu, 300, 'finished')];
  assert.equal(api.isAnimating(win.document, row), false);
  win.document.getAnimations = () => [anim(row, Infinity)];
  assert.equal(api.isAnimating(win.document, row), false, 'an endless pulse never blocks the step');
  win.document.getAnimations = () => [anim(win.document.createElement('div'), 300)];
  assert.equal(api.isAnimating(win.document, row), false, 'unrelated element');
  delete win.document.getAnimations;
  assert.equal(api.isAnimating(win.document, row), false);
  assert.equal(api.sameRect({ left: 0, top: 0, width: 10, height: 10 }, { left: 0.2, top: 0, width: 10, height: 10.3 }), true);
  assert.equal(api.sameRect({ left: 0, top: 0, width: 10, height: 10 }, { left: 0, top: 0, width: 10, height: 12 }), false);
});

test('runtime: a target that is still opening is measured after it settles', async () => {
  const win = createWindow();
  const t0 = Date.now();
  // A menu row that grows from 4px to 40px over 200ms, like a scaleY transition.
  pageWith(win, { row: () => {
    const p = Math.min(1, (Date.now() - t0) / 200);
    return { left: 900, top: 60 + 36 * p, width: 220, height: 4 + 36 * p };
  } });
  const c = api.start(() => ({ id: 'anim', steps: [{ id: 'r', title: 'Row', quote: 'q', target: '#row' }] }), { window: win });
  const st = await c.ready();
  assert.ok(Date.now() - t0 >= 200, 'waited for the transition');
  assert.equal(st.targetRect.height, 40);
  assert.equal(st.targetRect.top, 96);
  const ring = win.document.querySelector('.swt-ring');
  assert.equal(parseFloat(ring.style.height), 48, 'ring drawn around the settled rectangle (40 + 2 * 4 padding)');
  assert.equal(st.overlaps, false);
  c.close();
});

test('runtime: settling gives up after settleTimeout on a target that never stops moving', async () => {
  const win = createWindow();
  pageWith(win, { drift: () => ({ left: 100, top: 100 + (Date.now() % 1000), width: 50, height: 20 }) });
  const t0 = Date.now();
  const c = api.start(() => ({ id: 'drift', options: { settleTimeout: 120 }, steps: [{ id: 'd', title: 'D', quote: 'q', target: '#drift' }] }), { window: win });
  const st = await c.ready();
  assert.ok(Date.now() - t0 < 1000);
  assert.equal(st.missing, false);
  c.close();
});

test('runtime: a re-created target is followed after a DOM change, without a scroll', async () => {
  const win = createWindow();
  const observers = [];
  win.MutationObserver = class {
    constructor(cb) { this.cb = cb; this.active = false; observers.push(this); }
    observe(target, options) { this.active = true; this.target = target; this.options = options; }
    disconnect() { this.active = false; }
    fire(records) { if (this.active) this.cb(records); }
  };
  const els = pageWith(win, { table: { left: 100, top: 300, width: 800, height: 120 } });
  const c = api.start(() => ({ id: 'rerender', steps: [{ id: 't', title: 'T', quote: 'q', target: '#table' }] }), { window: win });
  await c.ready();
  assert.equal(observers.length, 1);
  assert.equal(observers[0].target, win.document.body);
  assert.equal(observers[0].options.subtree, true);

  // The framework replaces the node: same id, taller.
  els.table.remove();
  const fresh = win.document.createElement('div');
  fresh.setAttribute('id', 'table');
  fresh.rect = { left: 100, top: 300, width: 800, height: 160 };
  win.document.body.appendChild(fresh);
  assert.equal(c.status().targetRect.height, 160, 'status re-queries a detached target');

  // Our own ring and card updates are ignored; a page change re-places.
  const ring = win.document.querySelector('.swt-ring');
  observers[0].fire([{ target: ring }]);
  await new Promise((r) => setTimeout(r, 10));
  observers[0].fire([{ target: win.document.body }]);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(parseFloat(ring.style.height), 168);
  c.close();
  assert.equal(observers[0].active, false, 'Close disconnects the observer');
});

test('runtime: a highlight returns after a gap, while a never-found target keeps its explanation', async () => {
  const win = createWindow();
  win.requestAnimationFrame = (fn) => fn();
  const { a } = pageWith(win, RECTS);
  const c = api.start(simpleTour(), { window: win });
  await c.ready();
  const ring = win.document.querySelector('.swt-ring');
  a.remove();
  win.dispatchEvent(new FakeEvent('resize'));
  assert.equal(ring.style.display, 'none');
  pageWith(win, { a: RECTS.b });
  win.dispatchEvent(new FakeEvent('resize'));
  assert.equal(c.status().targetRect?.left, RECTS.b.left);
  assert.notEqual(ring.style.display, 'none');

  await c.goTo(2);
  pageWith(win, { missing: RECTS.a });
  win.dispatchEvent(new FakeEvent('resize'));
  assert.equal(c.status().targetRect, null);
  assert.equal(c.status().reason, 'hidden for this role');
  assert.equal(ring.style.display, 'none');
  c.close();
});

test('runtime: a transition that ends re-places the ring', async () => {
  const win = createWindow();
  const els = pageWith(win, RECTS);
  const c = api.start(simpleTour(), { window: win });
  await c.ready();
  els.a.rect = { left: 100, top: 140, width: 200, height: 40 };
  win.document.body.dispatchEvent(new FakeEvent('transitionend', { bubbles: true }));
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(parseFloat(win.document.querySelector('.swt-ring').style.top), 136);
  c.close();
});
