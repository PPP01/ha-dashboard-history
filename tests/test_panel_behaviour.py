"""The panel's own logic, run in Node rather than read by a regex.

`panel.js` is a custom element, but the parts of it that can be wrong in
a way nobody sees - what it does with an answer that arrives late - need
no browser. Node loads the module with a two-line stand-in for the DOM,
the tests replace `_call` with promises they settle by hand, and then
look at the state the panel is left in.

Skipped visibly when there is no `node`, never silently: a skip that
looks like a pass is how this class of test stops meaning anything.
"""

import json
import re
import shutil
import subprocess

import pytest
from conftest import PACKAGE

PANEL = PACKAGE / "panel.js"
RENDER = PACKAGE / "panel" / "render.js"
DIALOGS_FILE = PACKAGE / "panel" / "dialogs.js"

# The stand-in for the browser, and the two helpers every scenario uses:
# `settle` lets pending promises run, `answer` settles one held call the
# way the server would.
_PRELUDE = """
globalThis.HTMLElement = class {
  attachShadow() { return {}; }
  setAttribute(name, value) { (this._attrs ||= {})[name] = String(value); }
  getAttribute(name) { return this._attrs?.[name] ?? null; }
  removeAttribute(name) { delete this._attrs?.[name]; }
};
let Panel;
globalThis.customElements = {
  get() { return undefined; },
  define(name, cls) { Panel = cls; },
};
await import(%(url)s);
const settle = () => new Promise((r) => setTimeout(r, 0));
const answer = (call, mark) => {
  if (call.type === "explain") call.resolve({ groups: [], note: mark });
  else call.resolve({ available: false, reason: mark });
};

/**
 * A stand-in for one DOM node, deep enough for a dialog.
 *
 * Flat on purpose: every node answers a selector with a node of its
 * own, remembered per selector, and nothing looks inside anything
 * else. A scenario therefore has to query along the same path the code
 * does - `[data-keep]`, then `.keepbox`, never `.keepbox` straight from
 * the dialog - and that is the feature: a test that found a node the
 * code never touched would pass while proving nothing.
 *
 * The "remembered per selector" cache (`_seen`) is shared by the whole
 * tree, not kept one dictionary per node - `node(shared)` passes the
 * caller's own `_seen` down to whatever it hands back. A real
 * `querySelector` always resolves to the one live element no matter
 * which ancestor asks: `root.querySelectorAll(x)` and
 * `nested.querySelector(x)` find the same node when `x` matches only
 * once, wherever `nested` sits under `root`. Found by the 2026-09-12
 * review: with one cache per calling node instead, a click listener
 * the generic wiring attached via `root.querySelectorAll("[data-
 * compare-body]")` and the container `_openCompare` wrote its content
 * into via `dialog.querySelector("[data-compare-body]")` were two
 * disconnected phantom nodes - the listener bound to one, the content
 * went into the other - and the existing test never noticed, because
 * it queried the selector the listener was bound to and never went
 * anywhere near the one `_openCompare` actually populated.
 */
const node = (shared) => {
  const it = {
    textContent: "", innerHTML: "", value: "", checked: false,
    hidden: false, returnValue: "", open: false, dataset: {},
    // A textarea's own auto-grow (panel.js's growTextarea) reads
    // scrollHeight and writes style.height; a scenario sets the first
    // by hand - a real browser computes it - and reads the second
    // back.
    style: {}, scrollHeight: 0,
    _seen: shared || {}, _on: {},
    classList: {
      _classes: new Set(),
      toggle(c, force) {
        const has = this._classes.has(c);
        const should = force !== undefined ? Boolean(force) : !has;
        if (should) this._classes.add(c);
        else this._classes.delete(c);
        return should;
      },
      add(...cs) { cs.forEach((c) => this._classes.add(c)); },
      remove(...cs) { cs.forEach((c) => this._classes.delete(c)); },
      contains(c) { return this._classes.has(c); },
    },
    _attrs: {},
    querySelector(selector) {
      if (selector === "dialog[open]") {
        for (const key of Object.keys(it._seen)) {
          if (key.startsWith("dialog") && it._seen[key]?.open) return it._seen[key];
        }
        return null;
      }
      return (it._seen[selector] ||= node(it._seen));
    },
    querySelectorAll(selector) { return [it.querySelector(selector)]; },
    addEventListener(name, run) { it._on[name] = run; },
    // No real tree to walk, so a scenario that needs an ancestor sets it
    // by hand on `_closest` before firing the click - `element._closest =
    // { "dialog.compare": dialog }` - and an unset selector answers null,
    // same as an ordinary miss. Added once a click handler wired through
    // `onClick` (which always asks `.closest("summary")` first) needed
    // firing for real rather than calling the method it wires straight.
    _closest: {},
    closest(selector) {
      return Object.prototype.hasOwnProperty.call(it._closest, selector)
        ? it._closest[selector]
        : null;
    },
    // `setAttribute` remembers, the other two are no-ops: the version
    // dialog presses its level buttons into shape with `setAttribute`
    // and puts the cursor in the title field, and the description
    // dialog selects the text it prefilled. A stand-in that cannot be
    // told any of it makes those flows untestable for a reason that
    // has nothing to do with what they do. (Scenarios older than this
    // hand their own in; those still work, and are left alone.)
    //
    // Written down rather than dropped, since 2026-09-11: what a
    // control announces to somebody who cannot see it - aria-expanded
    // on the confirmation dialog's two panel buttons - is state like
    // any other, and a stand-in that forgets it makes the one kind of
    // regression that no screenshot shows untestable as well.
    setAttribute(name, value) { it._attrs[name] = String(value); },
    getAttribute(name) { return name in it._attrs ? it._attrs[name] : null; },
    // Added when the footnote strip learned to drop a tooltip it had set
    // for an earlier dialog: a stand-in that only remembers attributes
    // and never forgets them cannot tell "no tooltip" from "the one from
    // last time", which is exactly the bug that call prevents.
    removeAttribute(name) { delete it._attrs[name]; },
    focus() {},
    select() {},
    showModal() { it.open = true; },
    close(value) {
      it.open = false;
      // Exactly what a browser does: a value handed over by a button is
      // remembered, and a dialog dismissed with Escape leaves the last
      // one standing. That is the whole reason `_confirm` clears it
      // before opening.
      if (value !== undefined) it.returnValue = value;
      it._on.close?.();
    },
  };
  return it;
};

// One turn before any scenario starts. The parts arrive over dynamic
// imports, so `renderPlain` and `renderDiff` are still undefined in
// this module's first synchronous pass - measured on 2026-09-04: a
// scenario reaching either one dies with "renderPlain is not a
// function" before its first assertion, and the whole file goes red
// for a reason that has nothing to do with what it tests.
await settle();
"""


def _run_in_node(tmp_path_factory, name, scenario):
    """Run `scenario` after the prelude in Node; the last stdout line is JSON."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the panel's logic cannot be run here")
    harness = tmp_path_factory.mktemp("panel") / f"{name}.mjs"
    harness.write_text(
        (_PRELUDE + scenario) % {"url": json.dumps(PANEL.as_uri())}, encoding="utf-8"
    )
    run = subprocess.run(
        [node, str(harness)], capture_output=True, text=True, timeout=60, check=False
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


_HARNESS = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [
  { revision: "a", previous: "b" },
  { revision: "b", previous: "c" },
  { revision: "c", previous: null },
];

// Every WebSocket call is held until the test lets it go.
const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

// Row "a" is opened, then row "b" before "a" has answered.
el._expand("a");
el._expand("b");
const forA = calls.slice(0, 2);
const forB = calls.slice(2, 4);

// "b" answers first...
forB.forEach((call) => answer(call, "B"));
await settle();
const afterB = { open: el._open, explanation: el._explanation?.note, busy: !!el._busy };

// ...and "a" answers last, for a row nobody is looking at any more.
forA.forEach((call) => answer(call, "A"));
await settle();
const afterA = { open: el._open, explanation: el._explanation?.note, busy: !!el._busy };

console.log(JSON.stringify({ afterB, afterA }));
"""


@pytest.fixture(scope="module")
def outcome(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "late-answer", _HARNESS)


def test_a_late_answer_for_a_row_no_longer_open_is_dropped(outcome):
    # Measured on 2026-09-03: the answer for "a" landed after "b" had
    # been chosen and drawn, and the row marked "b" showed "a"'s answer.
    assert outcome["afterA"]["open"] == "b"
    assert outcome["afterA"]["explanation"] == "B"


def test_the_page_stays_busy_while_an_earlier_request_is_still_in_flight(outcome):
    # `_busy` was a boolean, so the first request to finish switched the
    # indicator off while the other was still running.
    assert outcome["afterB"]["busy"] is True
    assert outcome["afterA"]["busy"] is False


_HARNESS_STALE_CURSOR = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1 }];
el._cursor = "a";
el._cursorGeneration = 0;

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const older = el._loadOlder();
await settle();
calls[0].resolve({
  changes: [{ revision: "z", message: "9 cards moved", timestamp: 9 }],
  next_cursor: null,
  generation: 1,
  restarted: true,
});
await older;

console.log(JSON.stringify({
  sentBeforeGeneration: calls[0].extra.before_generation,
  changes: el._changes.map((c) => c.revision),
  cursor: el._cursor,
  cursorGeneration: el._cursorGeneration,
  restarted: el._historyRestarted,
}));
"""


@pytest.fixture(scope="module")
def stale_cursor_outcome(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "stale-cursor", _HARNESS_STALE_CURSOR)


def test_load_older_sends_the_remembered_generation(stale_cursor_outcome):
    assert stale_cursor_outcome["sentBeforeGeneration"] == 0


def test_a_restarted_answer_replaces_the_list_instead_of_appending(
    stale_cursor_outcome,
):
    # Not ["a", "z"] - the stale "a" is gone, the server sent the newest
    # page whole rather than a continuation of what was already shown.
    assert stale_cursor_outcome["changes"] == ["z"]


def test_a_restarted_answer_updates_the_cursor_and_is_remembered(
    stale_cursor_outcome,
):
    assert stale_cursor_outcome["cursor"] is None
    assert stale_cursor_outcome["cursorGeneration"] == 1
    assert stale_cursor_outcome["restarted"] is True


_HARNESS_ORDINARY_LOAD_OLDER = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1 }];
el._cursor = "a";
el._cursorGeneration = 0;
el._historyRestarted = true; // left over from an earlier restart

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const older = el._loadOlder();
await settle();
calls[0].resolve({
  changes: [{ revision: "b", message: "2 moved", timestamp: 2 }],
  next_cursor: null,
  generation: 0,
  restarted: false,
});
await older;

console.log(JSON.stringify({
  changes: el._changes.map((c) => c.revision),
  restarted: el._historyRestarted,
}));
"""


@pytest.fixture(scope="module")
def ordinary_load_older_outcome(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "ordinary-load-older", _HARNESS_ORDINARY_LOAD_OLDER
    )


def test_an_ordinary_answer_still_appends_and_clears_a_stale_restart_notice(
    ordinary_load_older_outcome,
):
    assert ordinary_load_older_outcome["changes"] == ["a", "b"]
    assert ordinary_load_older_outcome["restarted"] is False


_HARNESS_RESTART_NOTICE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._versions = [];
el._verOpen = new Set();
el._changes = [{ revision: "a", message: "1 card added", versions: [], timestamp: 1 }];
el._cursor = "a";
el._historyRestarted = false;
const withoutNotice = el._renderMain();
el._historyRestarted = true;
const withNotice = el._renderMain();

console.log(JSON.stringify({
  withoutNotice: withoutNotice.includes("History changed while loading"),
  withNotice: withNotice.includes("History changed while loading"),
}));
"""


@pytest.fixture(scope="module")
def restart_notice_outcome(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "restart-notice", _HARNESS_RESTART_NOTICE)


def test_the_restart_notice_only_renders_while_it_applies(restart_notice_outcome):
    assert restart_notice_outcome["withoutNotice"] is False
    assert restart_notice_outcome["withNotice"] is True


# -- errors and repeats belong to the request that made them ----------------
#
# Found by a second review on 2026-09-04. The stale check compared the
# selection (or the open revision) after the answer came - but `_guard`
# had already written a late *failure* into the error banner, and two
# requests for the same row could not be told apart at all.

_HARNESS_GENERATIONS = """
// 1. Dashboard A is chosen, then B. B answers; A fails, late.
//
// `_select` asks for both "history" and "versions" at once (task 5), so
// a fixed position no longer names a single dashboard's call - answered
// by type and by the dashboard each call named instead.
const one = new Panel();
one._render = () => {};
const calls = [];
one._call = (type, extra) =>
  new Promise((resolve, reject) => calls.push({ type, extra, resolve, reject }));
one._select("A");
one._select("B");
const forDash = (type, dashboard) =>
  calls.find((c) => c.type === type && c.extra.dashboard === dashboard);
forDash("history", "B").resolve({ changes: [{ revision: "B-new" }] });
forDash("versions", "B").resolve({ versions: [] });
await settle();
forDash("history", "A").reject(new Error("A failed late"));
await settle();
const lateFailure = {
  selected: one._selected,
  changes: one._changes.map((c) => c.revision),
  error: one._error,
};

// 2. Row "a" is opened, then "b", then "a" again. The second "a" answers
// first, the first "a" last.
const two = new Panel();
two._render = () => {};
two._selected = "dash";
two._changes = [
  { revision: "a", previous: "b" },
  { revision: "b", previous: "c" },
  { revision: "c", previous: null },
];
const opened = [];
two._call = (type, extra) =>
  new Promise((resolve) => opened.push({ type, extra, resolve }));
two._expand("a");
two._expand("b");
two._expand("a");
const firstA = opened.slice(0, 2);
const forB = opened.slice(2, 4);
const secondA = opened.slice(4, 6);
secondA.forEach((call) => answer(call, "A2"));
forB.forEach((call) => answer(call, "B"));
await settle();
firstA.forEach((call) => answer(call, "A1"));
await settle();
const repeat = { open: two._open, explanation: two._explanation?.note };

console.log(JSON.stringify({ lateFailure, repeat }));
"""


@pytest.fixture(scope="module")
def generations(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "generations", _HARNESS_GENERATIONS)


def test_a_late_failure_of_a_superseded_request_shows_no_error(generations):
    assert generations["lateFailure"]["selected"] == "B"
    assert generations["lateFailure"]["changes"] == ["B-new"]
    assert generations["lateFailure"]["error"] is None


def test_reopening_the_same_row_keeps_the_newer_answer(generations):
    assert generations["repeat"]["open"] == "a"
    assert generations["repeat"]["explanation"] == "A2"


# Answered by *type*, never by position, and tolerantly: task 5 gives
# `_select` a second call, and a scenario that popped a fixed number of
# them would go red there for a reason that has nothing to do with
# paging. This shape survives both.
_HELD = """
const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));
const waiting = (type) => calls.find((c) => c.type === type);
const reply = (type, value) => {
  const at = calls.findIndex((c) => c.type === type);
  if (at >= 0) calls.splice(at, 1)[0].resolve(value);
};
const openOn = async (key, changes, cursor) => {
  const done = el._select(key);
  await settle();
  reply("versions", { versions: [] });
  reply("history", { changes, next_cursor: cursor });
  await done;
};
"""

_PAGING = """
const el = new Panel();
el._render = () => {};
""" + _HELD + """
await openOn("dash", [{ revision: "a" }, { revision: "b" }], "b");

const older = el._loadOlder();
await settle();
const askedFor = waiting("history").extra;
reply("history", {
  changes: [{ revision: "c" }, { revision: "d" }],
  next_cursor: null,
});
await older;

console.log(JSON.stringify({
  revisions: el._changes.map((c) => c.revision),
  askedFor,
  cursor: el._cursor,
}));
"""


@pytest.fixture(scope="session")
def paging(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "paging", _PAGING)


def test_older_entries_are_appended_and_not_substituted(paging):
    # Replacing would lose the page above and leave the list shorter
    # after pressing a button labelled "load older".
    assert paging["revisions"] == ["a", "b", "c", "d"]


def test_the_next_page_is_asked_for_by_cursor(paging):
    # By the cursor the server handed out, never by an offset: an offset
    # drifts when somebody saves while the page is being read.
    assert paging["askedFor"]["before"] == "b"
    assert paging["askedFor"]["limit"] == 25


def test_the_end_of_the_history_is_remembered(paging):
    # None means there is nothing older. The button goes away rather
    # than fetching an empty page for whoever presses it again.
    assert paging["cursor"] is None


_PAGING_RESET = """
const el = new Panel();
el._render = () => {};
""" + _HELD + """
await openOn("a-dash", [{ revision: "x" }], "x");
const between = el._cursor;

const two = el._select("b-dash");
await settle();
const askedFor = waiting("history").extra;

// The switch is still in flight. Ask for an older page now: without the
// reset in `_select`, `_loadOlder` would still be holding a-dash's
// cursor while `_selected` already says b-dash, and would ask b-dash for
// the page before a commit only a-dash ever had. Not awaited - with the
// reset there is nothing to await, and without it there would be a
// request nobody answers.
el._loadOlder();
await settle();
const leaked = calls.filter(
  (c) => c.type === "history" && c.extra && c.extra.before,
).length;

reply("versions", { versions: [] });
reply("history", { changes: [{ revision: "y" }], next_cursor: null });
await two;

console.log(JSON.stringify({
  between,
  askedFor,
  leaked,
  after: el._changes.map((c) => c.revision),
}));
"""


@pytest.fixture(scope="session")
def paging_reset(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "paging_reset", _PAGING_RESET)


def test_another_dashboard_starts_at_the_top_again(paging_reset):
    # A cursor from one dashboard handed to another would ask for the
    # entries after a commit that dashboard never had.
    assert paging_reset["between"] == "x"
    assert "before" not in paging_reset["askedFor"]
    assert paging_reset["after"] == ["y"]
    # The one that needs the reset to be there. `_select` never sends a
    # `before` of its own, so the two lines above hold whether or not the
    # cursor was cleared; only pressing "load older" mid-switch tells
    # them apart. Deleting `this._cursor = null` from `_select` turns
    # this from 0 into 1.
    assert paging_reset["leaked"] == 0


_MODE = """
const stored = {};
globalThis.localStorage = {
  getItem: (k) => (k in stored ? stored[k] : null),
  setItem: (k, v) => { stored[k] = String(v); },
};

const el = new Panel();
el._render = () => {};
const fresh = el._mode;

el._setMode("advanced");
const afterSwitch = el._mode;
const remembered = stored["dashboard-history:mode"];

const second = new Panel();
second._render = () => {};
const carried = second._mode;

// A stored value nobody recognises must not leave the panel blank.
stored["dashboard-history:mode"] = "sideways";
const third = new Panel();
third._render = () => {};

console.log(JSON.stringify({
  fresh, afterSwitch, remembered, carried, nonsense: third._mode,
}));
"""


@pytest.fixture(scope="session")
def mode(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "mode", _MODE)


def test_a_fresh_panel_opens_in_the_simple_mode(mode):
    # Decision 17 makes it the normal way. Somebody who wants the other
    # one switches once; somebody who needs this one would never look.
    assert mode["fresh"] == "simple"


def test_the_choice_is_remembered(mode):
    assert mode["afterSwitch"] == "advanced"
    assert mode["remembered"] == "advanced"
    assert mode["carried"] == "advanced"


def test_a_stored_value_nobody_recognises_falls_back(mode):
    # Anything can be in there - an older version of this panel, a hand
    # edit. A blank page would be the one unrecoverable answer.
    assert mode["nonsense"] == "simple"


_NO_STORAGE = """
globalThis.localStorage = {
  getItem() { throw new Error("site data is blocked"); },
  setItem() { throw new Error("site data is blocked"); },
};
const el = new Panel();
el._render = () => {};
const fresh = el._mode;
el._setMode("advanced");
console.log(JSON.stringify({ fresh, afterSwitch: el._mode }));
"""


@pytest.fixture(scope="session")
def no_storage(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "no_storage", _NO_STORAGE)


def test_a_browser_that_refuses_to_remember_still_shows_the_panel(no_storage):
    # A private window, or site data switched off. It costs the memory
    # of the choice and must never cost the page.
    assert no_storage["fresh"] == "simple"
    assert no_storage["afterSwitch"] == "advanced"


_SEGMENTED_CONTROL = """
const el = new Panel();
el._render = () => {};

// Initial simple mode:
const simpleHtml = el._renderModeSwitch();

// Switch to advanced mode:
el._setMode("advanced");
const advancedHtml = el._renderModeSwitch();

console.log(JSON.stringify({
  simpleHtml,
  advancedHtml,
}));
"""


@pytest.fixture(scope="session")
def segmented_control(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "segmented_control", _SEGMENTED_CONTROL)


def test_segmented_control_renders_radiogroup_with_glider(segmented_control):
    html = segmented_control["simpleHtml"]
    assert 'class="segmented-control"' in html
    assert 'role="radiogroup"' in html
    assert 'class="segmented-control__glider"' in html
    assert 'value="simple"' in html
    assert 'value="advanced"' in html


def test_segmented_control_reflects_simple_mode(segmented_control):
    html = segmented_control["simpleHtml"]
    assert 'value="simple" checked' in html
    assert 'value="advanced" checked' not in html


def test_segmented_control_reflects_advanced_mode(segmented_control):
    html = segmented_control["advancedHtml"]
    assert 'value="advanced" checked' in html
    assert 'value="simple" checked' not in html


# -- the glider's 180 ms must not outlive the panel ------------------------

_MODE_SLIDE = """
const el = new Panel();
el._render = () => {};
el._mode = "simple";

// Clicked, then the panel is left before the glider has arrived.
el._modeAfterSlide("advanced");
const modeRightAfterClick = el._mode;
const timerWasHeld = el._modeSlide !== null;
el.disconnectedCallback();
const timerWasCleared = el._modeSlide === null;
await new Promise((r) => setTimeout(r, 300));
const modeAfterLeaving = el._mode;

// Nobody leaves: the switch lands.
const stays = new Panel();
stays._render = () => {};
stays._mode = "simple";
stays._modeAfterSlide("advanced");
await new Promise((r) => setTimeout(r, 300));
const modeAfterWaiting = stays._mode;

// Two clicks inside the window are one switch, not two.
const twice = new Panel();
twice._render = () => {};
twice._mode = "simple";
const switched = [];
twice._setMode = (m) => switched.push(m);
twice._modeAfterSlide("advanced");
twice._modeAfterSlide("simple");
await new Promise((r) => setTimeout(r, 300));

console.log(JSON.stringify({
  modeRightAfterClick,
  timerWasHeld,
  timerWasCleared,
  modeAfterLeaving,
  modeAfterWaiting,
  switched,
}));
"""


@pytest.fixture(scope="session")
def mode_slide(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "mode_slide", _MODE_SLIDE)


def test_the_mode_switch_waits_for_its_glider(mode_slide):
    assert mode_slide["modeRightAfterClick"] == "simple"
    assert mode_slide["timerWasHeld"] is True
    assert mode_slide["modeAfterWaiting"] == "advanced"


def test_leaving_the_panel_calls_off_a_pending_mode_switch(mode_slide):
    # `_setMode` puts a standing search again, and that walks the whole
    # history. Running it for a page nobody is on is what
    # `disconnectedCallback` already cancelled a keystroke for.
    assert mode_slide["timerWasCleared"] is True
    assert mode_slide["modeAfterLeaving"] == "simple"


def test_two_clicks_inside_the_window_make_one_switch(mode_slide):
    assert mode_slide["switched"] == ["simple"]



_VERSIONS_LOADED = """
const el = new Panel();
el._render = () => {};

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const picked = el._select("dash");
await settle();
// Both are asked for at once; the order they answer in must not matter.
const types = calls.map((c) => c.type).sort();
calls.find((c) => c.type === "versions").resolve({
  versions: [{ name: "dash/v1.0.0", title: "1 September 2026", revision: "b" }],
});
calls.find((c) => c.type === "history").resolve({
  changes: [{ revision: "a" }, { revision: "b" }],
  next_cursor: null,
});
await picked;

console.log(JSON.stringify({
  types,
  versions: el._versions.map((v) => v.name),
  changes: el._changes.map((c) => c.revision),
}));
"""


@pytest.fixture(scope="session")
def versions_loaded(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "versions_loaded", _VERSIONS_LOADED)


def test_picking_a_dashboard_fetches_its_versions_too(versions_loaded):
    # The simple mode is built from the complete version list, not from
    # the versions that happen to sit on a loaded change - which is the
    # finding project G exists for.
    assert versions_loaded["types"] == ["history", "versions"]
    assert versions_loaded["versions"] == ["dash/v1.0.0"]
    assert versions_loaded["changes"] == ["a", "b"]


_MATCHING_FROM_SERVER = """
const el = new Panel();
el._render = () => {};

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const picked = el._select("dash");
await settle();
calls.find((c) => c.type === "versions").resolve({ versions: [] });
// The version sits on `deep`, which the loaded window does not contain.
// That is the whole point: the server counted it, the panel could not.
calls.find((c) => c.type === "history").resolve({
  changes: [{ revision: "new", same_as_now: true, versions: [] }],
  next_cursor: "older",
  matching_versions: [{ name: "dash/v1.0.0", revision: "deep" }],
});
await picked;

console.log(JSON.stringify({
  loaded: el._changes.map((c) => c.revision),
  matching: el._versionsMatchingNow(),
  chip: el._matchingElsewhere(el._changes[0]),
}));
"""


@pytest.fixture(scope="session")
def matching_from_server(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "matching_from_server", _MATCHING_FROM_SERVER)


def test_a_matching_version_below_the_window_keeps_its_name(matching_from_server):
    # The negative control for reading `matching_versions` instead of
    # working it out again. `dash/v1.0.0` marks `deep`, and `deep` is not
    # among the loaded changes - so any answer computed over
    # `this._changes` is the empty list, and this case goes red. That
    # recomputation is exactly what the panel did before, and exactly
    # what project G measured as losing versions below the window.
    assert matching_from_server["loaded"] == ["new"]
    assert matching_from_server["matching"] == ["v1.0.0"]
    assert matching_from_server["chip"] == ["v1.0.0"]


_REFRESHED = """
const el = new Panel();
el._render = () => {};
""" + _HELD + """
await openOn("dash", [{ revision: "a" }], "older");

// Load a second page, so a refresh has something it could wrongly keep.
el._loadOlder();
await settle();
reply("history", { changes: [{ revision: "b" }], next_cursor: "deeper" });
await settle();
const paged = { rows: el._changes.map((c) => c.revision), cursor: el._cursor };

const again = el._refresh();
await settle();
reply("dashboards", { dashboards: [{ key: "dash", exists: true }] });
await settle();
const types = calls.map((c) => c.type).sort();
reply("history", {
  changes: [{ revision: "c" }, { revision: "a" }],
  next_cursor: "older",
  matching_versions: [{ name: "dash/v2.0.0", revision: "deep" }],
});
reply("versions", {
  versions: [{ name: "dash/v2.0.0", title: "t", revision: "deep" }],
});
await again;

console.log(JSON.stringify({
  paged,
  types,
  rows: el._changes.map((c) => c.revision),
  cursor: el._cursor,
  matching: el._versionsMatchingNow(),
  versions: el._versions.map((v) => v.name),
}));
"""


@pytest.fixture(scope="session")
def refreshed(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "refreshed", _REFRESHED)


def test_a_refresh_asks_for_both_and_starts_at_the_top(refreshed):
    # `_refresh` is reached by an event rather than by a click, so no
    # scenario had ever run it - and it carries the same two answers
    # `_select` does, plus a decision of its own about paging.
    assert refreshed["paged"] == {"rows": ["a", "b"], "cursor": "deeper"}
    # Both answers, not just the history: the simple mode is drawn from
    # the version list, and a refresh that renewed only one of them would
    # leave the two modes disagreeing about the same dashboard.
    # The dashboard check is asked beside them and nobody waits for it.
    assert refreshed["types"] == ["checkup", "history", "versions"]
    # Back to the first page on purpose. A refresh happens because the
    # history grew; stitching a fresh top onto pages fetched before it
    # grew would show a list that never existed.
    assert refreshed["rows"] == ["c", "a"]
    assert refreshed["cursor"] == "older"
    # And the server's answer is read here too, not worked out again:
    # `deep` is not among the loaded rows.
    assert refreshed["matching"] == ["v2.0.0"]
    assert refreshed["versions"] == ["dash/v2.0.0"]


_REFRESH_OPEN = """
const el = new Panel();
el._render = () => {};
""" + _HELD + """
await openOn("dash", [{ revision: "a", previous: "b" }], null);

// A row is open, and the history then grows behind it. The row keeps
// its place only if the panel can find it again by revision - by index
// it would now be one further down.
el._open = "a";

const again = el._refresh();
await settle();
reply("dashboards", { dashboards: [{ key: "dash", exists: true }] });
await settle();
reply("history", {
  changes: [
    { revision: "new", previous: "a" },
    { revision: "a", previous: "b" },
  ],
  next_cursor: null,
});
reply("versions", { versions: [] });
await settle();
// The detail is fetched again rather than kept, and explain asks
// against the row's own revision.
const explained = calls.find((c) => c.type === "explain")?.extra.revision;
reply("explain", { groups: [] });
reply("undo_change", { available: false });
await again;

console.log(JSON.stringify({
  open: el._open,
  rows: el._changes.map((c) => c.revision),
  explained,
}));
"""


@pytest.fixture(scope="session")
def refresh_open(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "refresh_open", _REFRESH_OPEN)


def test_an_open_row_survives_a_refresh_that_moved_it(refresh_open):
    # The row was first and is now second. Found by revision it is the
    # same row; found by index it would be the new one above it.
    assert refresh_open["rows"] == ["new", "a"]
    assert refresh_open["open"] == "a"
    assert refresh_open["explained"] == "a"


_KEEP = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._changes = [{ revision: "a" }, { revision: "b" }];
el.shadowRoot = node();
// A timer and a server event, neither of which says anything about
// what gets sent - and the three-second fallback would say it slowly.
el._recorded = () => Promise.resolve();

const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  if (type === "restore_state" && !extra.confirm)
    return Promise.resolve({
      applied: false,
      preview: "-a\\n+b",
      explanation: { groups: [], note: "one card removed" },
    });
  return Promise.resolve({ applied: true, changes: [], dashboards: [] });
};

const dialog = () => el.shadowRoot.querySelector("dialog.confirm");
const box = () =>
  el.shadowRoot.querySelector("[data-keep]").querySelector(".keepbox");
const press = async (value) => {
  const done = el._restoreState("b", "Back to this version");
  await settle();
  const seen = {
    body: dialog().querySelector(".body").innerHTML,
    footnote: dialog()
      .querySelector("[data-footnote]")
      .querySelector("[data-footnote-text]").textContent,
    ticked: box().checked,
    title: box() && el.shadowRoot
      .querySelector("[data-keep]").querySelector(".keeptitle").value,
    fieldsHidden: el.shadowRoot
      .querySelector("[data-keep]").querySelector(".keepfields").hidden,
  };
  dialog().close(value);
  await done;
  return seen;
};

const simple = await press("apply");
const kept = sent.filter((c) => c.type === "restore_state" && c.extra.confirm);

el._mode = "advanced";
const advanced = await press("apply");
const plain = sent.filter((c) => c.type === "restore_state" && c.extra.confirm);

// Dismissed without pressing anything - Escape. The stand-in still
// carries "apply" from the run above, exactly as a browser would.
const before = sent.length;
await press(undefined);

console.log(JSON.stringify({
  previewFirst: sent[0].extra.confirm === false,
  diffShown: simple.body.includes("Technical details"),
  keepsShown: simple.footnote.includes("Nothing is lost"),
  tickedInSimple: simple.ticked,
  fieldsHiddenInSimple: simple.fieldsHidden,
  offeredTitle: simple.title,
  clearInAdvanced: advanced.ticked,
  fieldsHiddenInAdvanced: advanced.fieldsHidden,
  withKeep: kept[0].extra.keep_as_version ?? null,
  withoutKeep: plain[1].extra.keep_as_version ?? null,
  afterEscape: sent.length - before,
}));
"""


@pytest.fixture(scope="session")
def keeping(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "keeping", _KEEP)


_KEEP_FAILED = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._changes = [{ revision: "a" }, { revision: "b" }];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();
el._select = async () => {};
el._loadDashboardsQuietly = async () => {};

let nextAnswer = {};
el._call = (type, extra) => {
  if (type === "restore_state" && !extra.confirm)
    return Promise.resolve({
      applied: false,
      preview: "-a\\n+b",
      explanation: { groups: [], note: "one card removed" },
    });
  if (type === "restore_state") return Promise.resolve(nextAnswer);
  return Promise.resolve({ applied: true, changes: [], dashboards: [] });
};

const dialog = () => el.shadowRoot.querySelector("dialog.confirm");
const press = async () => {
  el._error = "";
  const done = el._restoreState("b", "Back to this version");
  await settle();
  dialog().close("apply");
  await done;
  // No banner at all and an empty one mean the same thing here: `_guard`
  // clears the field to null on its way in, so only a written one differs.
  return el._error || "";
};

// The dashboard went back, but the state it replaced could not be
// marked. Nothing on the screen would say so otherwise: the restore
// itself succeeded.
nextAnswer = {
  applied: true,
  kept_as_version: { created: null, error: "the live state is not recorded" },
};
const spoken = await press();

// The same failure, reported twice by the server - `operations` hands
// the one into the other. Said once, or the reader thinks two things
// went wrong.
nextAnswer = {
  applied: true,
  note: "the live state is not recorded",
  kept_as_version: { created: null, error: "the live state is not recorded" },
};
const once = await press();

// A note about something else entirely, with a failed version beside
// it. Two different things went wrong, and the order decides which one
// is said: `note` is what the write itself answered, and it sits ahead
// of the version failure. Put the version failure first and this
// sentence disappears behind it.
nextAnswer = {
  applied: true,
  note: "the dashboard was recreated",
  kept_as_version: { created: null, error: "the live state is not recorded" },
};
const ordered = await press();

// It worked. There is nothing to report, and a banner here would be an
// alarm about a success.
nextAnswer = { applied: true, kept_as_version: { created: "dash/v1.0.1" } };
const quiet = await press();

console.log(JSON.stringify({ spoken, once, ordered, quiet }));
"""


@pytest.fixture(scope="session")
def keep_failed(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "keep_failed", _KEEP_FAILED)


def test_a_version_that_could_not_be_kept_is_said_out_loud(keep_failed):
    # The silent path. The restore worked, so the screen looks right;
    # only the banner can say the version was not made.
    assert keep_failed["spoken"] == (
        "the dashboard went back, but no version was made: "
        "the live state is not recorded"
    )


def test_the_note_from_the_write_is_said_ahead_of_a_failed_version(keep_failed):
    """The `||` order, which is the thing that decides anything here.

    This case used to be called `…the_same_failure_is_not_reported_twice`
    and asserted only the first line below. It could fail - but not for
    what its name promised: the condition `failed !== applied?.note` in
    `panel.js` decides no outcome at all, which the code says of itself
    ("Removing this condition changes no outcome (measured)"). What
    keeps the same sentence from being printed twice is the ordering,
    and the ordering is what a later edit has to leave alone.

    So both halves of it are held here. First: where the two are the
    same sentence - `operations` hands the one into the other when the
    live state could not be recorded - it is said once, because `note`
    comes first and nothing appends to it. Second, and this is the half
    the old name hid: where they are *different* sentences, the note
    still wins. Put `keptFailed` ahead of `note` and a dashboard that
    was recreated stops saying so.
    """
    assert keep_failed["once"] == "the live state is not recorded"
    assert keep_failed["ordered"] == "the dashboard was recreated"


def test_a_version_that_was_kept_says_nothing(keep_failed):
    # Success is not news. A banner here would be an alarm about a
    # thing that went right.
    assert keep_failed["quiet"] == ""


_KEEP_SUPPRESSED = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._changes = [{ revision: "a" }, { revision: "b" }];
el._recorded = () => Promise.resolve();
el._select = async () => {};
el._loadDashboardsQuietly = async () => {};

let preview = {};
const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  if (type === "restore_state" && !extra.confirm) return Promise.resolve(preview);
  return Promise.resolve({ applied: true, changes: [], dashboards: [] });
};

// A fresh stand-in per attempt: `querySelector` remembers what it
// handed out, so a box ticked in one case would still be ticked in the
// next and the answer would be about the wrong run.
const attempt = async (shape, matching = []) => {
  preview = shape;
  // What `history` answered about the live state, which is where the
  // panel's own answer to "is this already a version" comes from.
  // Handed in per attempt rather than set once: the default puts it
  // back to none, so the control case below cannot inherit it.
  el._matching = matching;
  el.shadowRoot = node();
  const at = sent.length;
  const done = el._restoreState("b", "Back to this version");
  await settle();
  const offered = !el.shadowRoot.querySelector("[data-keep]").hidden;
  // Along the same path the code walks - the stand-in remembers what it
  // handed out per node, so a second lookup from the shadow root would
  // be a different `.body` than the one `_confirm` wrote into.
  const dialog = el.shadowRoot.querySelector("dialog.confirm");
  const body = dialog.querySelector(".body").innerHTML;
  // Out of the body since the redesign: the sentence is a strip of its
  // own between body and buttons, so it has to be read where the code
  // writes it rather than where it used to sit.
  const footnote = dialog
    .querySelector("[data-footnote]")
    .querySelector("[data-footnote-text]").textContent;
  dialog.close("apply");
  await done;
  const confirming = sent
    .slice(at)
    .find((c) => c.type === "restore_state" && c.extra.confirm);
  return {
    offered,
    body,
    footnote,
    sentKeep: confirming ? confirming.extra.keep_as_version ?? null : null,
  };
};

// The state is already the live one. There is nothing to apply, so
// there is nothing being replaced that could be worth keeping.
const nothing = await attempt({
  applied: false,
  preview: "",
  note: "This state is what the dashboard holds right now",
});

// The dashboard is gone and this restore recreates it. There is no
// live state to keep, and a tick box whose only outcome is a failure
// is worse than none.
const recreating = await attempt({
  applied: false,
  preview: "-a\\n+b",
  creates_dashboard: true,
  explanation: { groups: [], note: "" },
});

// Going back while what the dashboard holds is what a version holds
// already. The box exists to stop a state disappearing from a list
// that shows nothing but versions - and this state is in that list,
// under a name, so there is nothing for it to save. Measured on the
// test rig 2026-09-08: two moves back and forth left v0.0.5 and
// v0.0.6, byte-identical to v0.0.3 and v0.0.4 and titled with the day.
//
// One preview for both runs below, bound rather than written twice: the
// control case only controls anything while it is the *same* restore
// with no version holding the state. Two literals drifting apart would
// break that silently.
const restoring = {
  applied: false,
  preview: "-a\\n+b",
  explanation: { groups: [], note: "one card removed" },
};
const covered = await attempt(restoring, [{ name: "dash/v0.0.4" }]);

// The ordinary case, in the same harness, so that "not offered" above
// means the offer was withheld rather than never reachable.
const ordinary = await attempt(restoring);

console.log(JSON.stringify({ nothing, recreating, covered, ordinary }));
"""


@pytest.fixture(scope="session")
def keep_suppressed(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "keep_suppressed", _KEEP_SUPPRESSED)


def test_nothing_to_apply_offers_nothing_to_keep(keep_suppressed):
    assert keep_suppressed["nothing"]["offered"] is False
    # And the offer being hidden is not enough on its own: a suppressed
    # offer must not send a version either, however the dialog is closed.
    assert keep_suppressed["nothing"]["sentKeep"] is None


def test_recreating_a_dashboard_offers_nothing_to_keep(keep_suppressed):
    assert keep_suppressed["recreating"]["offered"] is False
    assert keep_suppressed["recreating"]["sentKeep"] is None


def test_a_state_a_version_already_holds_offers_nothing_to_keep(keep_suppressed):
    """The tick box is about a loss, and here there is none.

    Going back and forth between two states used to collect one dated
    version per move, each byte-identical to an older one: the box is
    ticked by default in the simple mode, and nothing asked whether the
    state it was about was already named. Rows that duplicate a version
    are exactly the wall the simple mode exists to avoid - the same
    reason a day mark is skipped in `milestones.py` when the highest
    version already holds that state.
    """
    assert keep_suppressed["covered"]["offered"] is False
    assert keep_suppressed["covered"]["sentKeep"] is None
    # And the box's absence is explained rather than silent. Without
    # this the offer somebody is used to seeing is simply gone, which
    # reads as a fault in the tool. The sentence it replaces - "Nothing
    # is lost", for the case where no version holds the state - is held
    # by `test_the_dialog_carries_the_technical_diff_and_the_promise`.
    assert "v0.0.4" in keep_suppressed["covered"]["footnote"]


def test_an_ordinary_restore_still_offers_to_keep(keep_suppressed):
    # The control for the two above. Without it, "not offered" would
    # also be the answer if the harness could never show an offer at all.
    assert keep_suppressed["ordinary"]["offered"] is True
    assert keep_suppressed["ordinary"]["sentKeep"]["level"] == "patch"


def test_the_preview_is_fetched_before_anything_is_written(keeping):
    # The hard rule: nothing that writes a dashboard state goes without
    # a preview. Asking about a version does not change that.
    assert keeping["previewFirst"] is True


def test_the_dialog_carries_the_technical_diff_and_the_promise(keeping):
    # Both are load-bearing and both were once lost. The diff is the
    # exact account and the rule says it is always there; the sentence
    # about the present state answers the question somebody had to read
    # the source for.
    assert keeping["diffShown"] is True
    assert keeping["keepsShown"] is True


def test_the_box_follows_the_mode(keeping):
    # Simple mode: an unmarked state is invisible, so it is ticked and fields shown.
    # Advanced mode: everything shows anyway, and a mark per experiment
    # would pile up, so fields start hidden.
    assert keeping["tickedInSimple"] is True
    assert keeping["fieldsHiddenInSimple"] is False
    assert keeping["clearInAdvanced"] is False
    assert keeping["fieldsHiddenInAdvanced"] is True


def test_a_name_is_offered_in_the_spelling_the_automatic_ones_use(keeping):
    # So that a list of versions reads as one list. Built by hand rather
    # than with toLocaleDateString, which follows the browser's language.
    assert re.fullmatch(r"\d{1,2} [A-Z][a-z]+ \d{4}", keeping["offeredTitle"])


def test_keeping_the_state_sends_a_version_with_the_restore(keeping):
    # One call, not two: the only moment the newest recorded state is
    # the one on the screen sits inside restore_state.
    assert keeping["withKeep"]["level"] == "patch"
    assert keeping["withKeep"]["title"] == keeping["offeredTitle"]


def test_discarding_sends_no_version_at_all(keeping):
    # "Discard" means "do not mark", never "delete". Sending nothing is
    # exactly that, and the state stays in the history either way.
    assert keeping["withoutKeep"] is None


def test_a_dialog_dismissed_without_a_button_writes_nothing(keeping):
    # Escape leaves the previous returnValue standing, so a dialog that
    # was confirmed once would confirm itself for ever after. Only the
    # preview may be fetched here - one call, and no second one.
    assert keeping["afterEscape"] == 1


_CONFIRM_PILL = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [{ revision: "a" }, { revision: "b" }];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();

el._call = (type, extra) => {
  if (type === "restore_state" && !extra.confirm)
    return Promise.resolve({
      applied: false,
      preview: "-a\\n+b",
      explanation: { groups: [], note: "one card removed" },
    });
  return Promise.resolve({ applied: true, changes: [], dashboards: [] });
};

const done = el._restoreState("b", "Back to this version");
await settle();

const dialog = el.shadowRoot.querySelector("dialog.confirm");
const raw = dialog.querySelector("details.raw");
const bodyHtml = dialog.querySelector(".body").innerHTML;
const strip = dialog.querySelector("[data-footnote]");
const footnote = {
  hidden: strip.hidden,
  text: strip.querySelector("[data-footnote-text]").textContent,
};

const beforeOpen = { rawOpen: raw.open };
raw.open = true;
raw._on.toggle?.();
const afterOpen = { rawOpen: raw.open };

dialog.close("cancel");
await done;

console.log(JSON.stringify({ bodyHtml, footnote, beforeOpen, afterOpen }));
"""


@pytest.fixture(scope="session")
def confirm_pill(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "confirm_pill", _CONFIRM_PILL)


def test_the_confirm_dialog_uses_the_same_pill_as_the_card(confirm_pill):
    # One component everywhere, per the redesign - no second
    # disclosure pattern built just for this dialog.
    assert '<span class="glyph">&lt;/&gt;</span> Technical details' in confirm_pill["bodyHtml"]
    assert "confirm-seg-bar" not in confirm_pill["bodyHtml"]
    assert "confirm-info-panel" not in confirm_pill["bodyHtml"]


def test_the_confirm_dialogs_pill_starts_closed(confirm_pill):
    assert confirm_pill["beforeOpen"]["rawOpen"] is False


def test_the_footnote_is_visible_without_any_toggle(confirm_pill):
    # "Nothing is lost..." used to be behind a second, "Current state is
    # preserved" button. It is now always there whenever there is
    # anything to say - no click needed - and it sits in its own strip
    # between the body and the buttons rather than boxed inside the
    # body, because it reads identically in every dialog every time.
    assert confirm_pill["footnote"]["hidden"] is False
    assert confirm_pill["footnote"]["text"] == (
        "Nothing is lost — the state you leave stays in the history as its own entry."
    )
    assert "Nothing is lost" not in confirm_pill["bodyHtml"]


_KEEPBOX_CHANGE = """
const el = new Panel();
el.shadowRoot = node();
el._render();

// After _render(), the wiring code queries with "dialog .keepbox"
// but the test queries with "dialog.confirm .keepbox". In the mock,
// these are different selector keys, so they create different nodes.
// Set up aliases so both selectors resolve to the same nodes.
const realKeepbox = el.shadowRoot.querySelector("dialog .keepbox");
const realDataKeep = el.shadowRoot.querySelector("dialog [data-keep]");
const realFields = el.shadowRoot.querySelector("dialog .keepfields");

el.shadowRoot._seen["dialog.confirm .keepbox"] = realKeepbox;
el.shadowRoot._seen["dialog.confirm [data-keep]"] = realDataKeep;
el.shadowRoot._seen["dialog.confirm .keepfields"] = realFields;

// When the listener calls realDataKeep.querySelector(".keepfields"),
// it looks in realDataKeep._seen, which is the same as el.shadowRoot._seen
// (they share the _seen map). Alias the simple selector too.
el.shadowRoot._seen[".keepfields"] = realFields;
el.shadowRoot._seen[".keepbox"] = realKeepbox;

// The listener uses keepbox.closest("[data-keep]"), which in the mock
// requires _closest to be set up manually.
realKeepbox._closest["[data-keep]"] = realDataKeep;

const keepbox = el.shadowRoot.querySelector("dialog.confirm .keepbox");
const fields = el.shadowRoot.querySelector("dialog.confirm .keepfields");

keepbox._on.change({ target: { checked: true } });
const shownWhenChecked = fields.hidden;

keepbox._on.change({ target: { checked: false } });
const hiddenWhenUnchecked = fields.hidden;

console.log(JSON.stringify({
  shownWhenChecked,
  hiddenWhenUnchecked,
}));
"""


@pytest.fixture(scope="session")
def keepbox_change(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "keepbox_change", _KEEPBOX_CHANGE)


def test_keepbox_change_toggles_keepfields_visibility(keepbox_change):
    assert keepbox_change["shownWhenChecked"] is False
    assert keepbox_change["hiddenWhenUnchecked"] is True


_ARM_KEEP_SCOPED = """
const el = new Panel();

// Two independent stand-in dialogs, each with their own [data-keep].
const dialogA = node();
const dialogB = node();
dialogA._seen["[data-keep]"] = node();
dialogB._seen["[data-keep]"] = node();

const shownA = el._armKeep(true, dialogA);
const shownB = el._armKeep(false, dialogB);

console.log(JSON.stringify({
  shownA: shownA !== null,
  hiddenA: dialogA._seen["[data-keep]"].hidden,
  shownB: shownB !== null,
  hiddenB: dialogB._seen["[data-keep]"].hidden,
}));
"""


@pytest.fixture(scope="session")
def arm_keep_scoped(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "arm_keep_scoped", _ARM_KEEP_SCOPED)


def test_arm_keep_is_scoped_to_the_dialog_it_is_given(arm_keep_scoped):
    # _armKeep must query the dialog it is handed, never a shared
    # shadow root - otherwise arming one dialog's checkbox would find
    # (or fail to find) whichever [data-keep] happens to come first.
    assert arm_keep_scoped["shownA"] is True
    assert arm_keep_scoped["hiddenA"] is False
    assert arm_keep_scoped["shownB"] is False
    assert arm_keep_scoped["hiddenB"] is True


_ADDRESSING = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
// The bottom row of a page: its predecessor is a revision the panel has
// never loaded, which is the ordinary case as soon as anybody pages.
el._changes = [
  { revision: "a", previous: "b", message: "" },
  { revision: "b", previous: "c", message: "" },
];

const asked = [];
el._call = (type, extra) => {
  asked.push({ type, extra });
  return Promise.resolve({ items: [], groups: [], available: false });
};

await el._expand("b");
const bottom = {
  types: asked.map((c) => c.type).sort(),
  open: el._open,
};

// And the very first recorded state, which has nothing before it.
asked.length = 0;
el._changes = [{ revision: "z", previous: null, message: "" }];
el._open = null;
await el._expand("z");
const first = { types: asked.map((c) => c.type).sort() };

console.log(JSON.stringify({ bottom, first }));
"""


@pytest.fixture(scope="session")
def addressing(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "addressing", _ADDRESSING)


def test_a_row_is_opened_by_its_revision_and_asks_against_its_own_predecessor(
    addressing,
):
    # Worked out from the row below, the bottom row of every page said
    # "there is nothing before this" and offered no undo. The
    # predecessor is in the row now, so undo is asked too.
    assert addressing["bottom"]["open"] == "b"
    assert addressing["bottom"]["types"] == ["explain", "undo_change"]


def test_the_first_recorded_state_asks_about_nothing_before_it(addressing):
    # There genuinely is nothing there, and asking would be asking about
    # a revision that does not exist. `undo_change` is left out for a
    # second reason: `_renderDetail` returns before the undo section for
    # a change with no predecessor, so the answer had nowhere to go -
    # and it is the expensive one, 1.2 to 1.5 s on a large dashboard.
    assert addressing["first"]["types"] == ["explain"]


_COMPARE_SELECT = """
const el = new Panel();
el._render = () => {};
el._mode = "advanced";
el._changes = [];
// Reaching two picks fires _openCompare() once task 3 lands - a
// never-settling call and stand-ins for shadowRoot/_changes keep that
// harmless here, since this scenario only inspects the synchronous
// selection state and never awaits anything.
el._call = () => new Promise(() => {});
el.shadowRoot = node();

el._toggleCompareMode();
const afterOn = el._compareMode;

el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision("b", "2 moved");
const twoSelected = [...el._compareSelection];

// A third pick evicts the oldest, not the newest.
el._toggleCompareRevision("c", "1 added");
const afterThird = [...el._compareSelection];

// Picking an already-selected one again clears just that one.
el._toggleCompareRevision("c", "1 added");
const afterToggleOff = [...el._compareSelection];

el._toggleCompareMode();
const afterOff = { mode: el._compareMode, selection: [...el._compareSelection] };

console.log(JSON.stringify({ afterOn, twoSelected, afterThird, afterToggleOff, afterOff }));
"""


@pytest.fixture(scope="session")
def compare_select(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "compare_select", _COMPARE_SELECT)


def test_compare_mode_selection_keeps_at_most_two(compare_select):
    assert compare_select["afterOn"] is True
    assert [s["revision"] for s in compare_select["twoSelected"]] == ["a", "b"]
    # "a" was the oldest pick; the third eviction drops it, not "b".
    assert [s["revision"] for s in compare_select["afterThird"]] == ["b", "c"]
    assert [s["revision"] for s in compare_select["afterToggleOff"]] == ["b"]
    # Turning compare mode off clears the selection - reopening starts fresh.
    assert compare_select["afterOff"] == {"mode": False, "selection": []}


_COMPARE_CLEARED_ON_SWITCH = """
const el = new Panel();
el._render = () => {};
el._mode = "advanced";
el._changes = [];
el._call = () => Promise.resolve({ changes: [], next_cursor: null, versions: [] });
el.shadowRoot = node();

el._toggleCompareMode();
el._toggleCompareRevision("a", "1 removed");
// A standing pick that never reached two - one checkbox click on the
// next dashboard away from completing a compare against whatever it
// shows - plus leftover `_compareMissing` from an earlier dialog,
// which only `_openCompare` ever populates and only a switch should
// ever clear again.
el._compareMissing = [{ position: 0, kind: "card", label: "Gone card" }];

await el._select("other");

console.log(JSON.stringify({
  mode: el._compareMode,
  selection: el._compareSelection,
  missing: el._compareMissing,
}));
"""


@pytest.fixture(scope="session")
def compare_cleared_on_switch(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "compare_cleared_on_switch", _COMPARE_CLEARED_ON_SWITCH
    )


def test_switching_dashboards_clears_a_standing_compare_pick(compare_cleared_on_switch):
    # Found by the final review: a pick made while viewing one dashboard
    # survived a switch to another untouched, so one checkbox click on
    # the new dashboard could complete a stale two-item selection and
    # compare its fresh pick against the old dashboard's leftover
    # commit - mislabelled with the old dashboard's message and date -
    # or, with "current state" already picked, pop the dialog open on
    # the very next click.
    assert compare_cleared_on_switch["mode"] is False
    assert compare_cleared_on_switch["selection"] == []
    assert compare_cleared_on_switch["missing"] == []


_COMPARE_OPEN = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => {
  calls.push({ type, extra, resolve });
});

el._toggleCompareMode();
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision(null, "Current state");
await settle();

const compareCall = calls.find((c) => c.type === "compare");
// The backend decides order, not this scenario - "a" comes back as
// revision_a because it really is the older side. A non-empty diff:
// an empty one would mean the two states are byte-identical, and then
// deleted_since could not honestly report anything missing either.
compareCall.resolve({
  groups: [], note: "", diff: "-Gone card\\n",
  revision_a: "a", revision_b: null, time_a: 1731000000, time_b: null,
});
await settle();

const missingCall = calls.find((c) => c.type === "deleted_since");
missingCall.resolve({ items: [{ position: 0, kind: "card", label: "Gone card", view: "a" }] });
await settle();

const dialog = el.shadowRoot.querySelector("dialog.compare");
const body = dialog.querySelector("[data-compare-body]");

console.log(JSON.stringify({
  compareArgs: compareCall.extra,
  missingArgs: missingCall.extra,
  bodyHtml: body.innerHTML,
  dialogOpen: dialog.open,
}));
"""


@pytest.fixture(scope="session")
def compare_open(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "compare_open", _COMPARE_OPEN)


def test_compare_dialog_opens_on_two_picks_and_offers_put_back(compare_open):
    # "a" was picked first, "current" second - the backend's revision_a
    # says "a" is genuinely the older side, and the dialog trusts that
    # rather than re-deriving order from `_changes` itself.
    assert compare_open["compareArgs"] == {"dashboard": "dash", "revision_a": "a"}
    assert compare_open["missingArgs"] == {"dashboard": "dash", "revision": "a"}
    # Spec decision 19/9: each side names its own automatic message, not
    # a bare "between X and Y" that could be either of the two rows.
    # `renderPlain` escapes its whole heading, so the quotes `describe()`
    # wraps the label in come back as `&quot;` - correct once a browser
    # renders it, and the form this check has to look for in the raw
    # markup.
    assert "&quot;1 removed&quot;" in compare_open["bodyHtml"]
    assert "Current state" in compare_open["bodyHtml"]
    assert "Gone card" in compare_open["bodyHtml"]
    assert "Put back" in compare_open["bodyHtml"]
    assert compare_open["dialogOpen"] is True


_COMPARE_KNOWN_CURRENT_ROW = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => {
  calls.push({ type, extra, resolve });
});

el._toggleCompareMode();
// "b" is picked the way a row or version already marked same_as_now
// picks itself - `now: true`, not the pinned "Current state" pick's
// `revision: null`. A dashboard whose newest change already carries a
// version (the case a real installation showed: v1.0.1 sitting on the
// current state) has no pinned pick ticked at all here, and still
// ought to offer Put-back once the backend confirms "b" is the newer
// side.
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision("b", "v1.0.1", true);
await settle();

calls.find((c) => c.type === "compare").resolve({
  groups: [], note: "", diff: "-Gone card\\n",
  revision_a: "a", revision_b: "b", time_a: 1731000000, time_b: 1731100000,
});
await settle();

const missingCall = calls.find((c) => c.type === "deleted_since");
if (missingCall) {
  missingCall.resolve({ items: [{ position: 0, kind: "card", label: "Gone card", view: "a" }] });
  await settle();
}

const dialog = el.shadowRoot.querySelector("dialog.compare");
console.log(JSON.stringify({
  missingCalled: !!missingCall,
  missingArgs: missingCall ? missingCall.extra : null,
  bodyHtml: dialog.querySelector("[data-compare-body]").innerHTML,
}));
"""


@pytest.fixture(scope="session")
def compare_known_current_row(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "compare_known_current_row", _COMPARE_KNOWN_CURRENT_ROW
    )


def test_put_back_is_offered_against_a_row_already_known_to_be_current(
    compare_known_current_row,
):
    # Found from a real installation: a row or version can already be
    # marked "current state" (same_as_now, or a version sitting on the
    # newest change) without being the pinned "Current state" pick -
    # and Put-back used to stay hidden for it regardless, because the
    # only check was "is the newer side literally revision === null".
    result = compare_known_current_row
    assert result["missingCalled"] is True
    assert result["missingArgs"] == {"dashboard": "dash", "revision": "a"}
    assert "Put back" in result["bodyHtml"]


_COMPARE_TWO_HISTORICAL_REVISIONS = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => {
  calls.push({ type, extra, resolve });
});

el._toggleCompareMode();
// Neither side is "now": two ordinary past revisions, neither of them
// known to hold today's content. Put-back has nothing to put back
// *into* here - `deleted_since`/`restore_deleted` always write into
// the live dashboard, and nothing here says the live dashboard is
// either of these two states.
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision("b", "v1.0.0");
await settle();

calls.find((c) => c.type === "compare").resolve({
  groups: [], note: "", diff: "-Gone card\\n",
  revision_a: "a", revision_b: "b", time_a: 1731000000, time_b: 1731100000,
});
await settle();

const dialog = el.shadowRoot.querySelector("dialog.compare");
console.log(JSON.stringify({
  missingCalled: calls.some((c) => c.type === "deleted_since"),
  bodyHtml: dialog.querySelector("[data-compare-body]").innerHTML,
}));
"""


@pytest.fixture(scope="session")
def compare_two_historical_revisions(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory,
        "compare_two_historical_revisions",
        _COMPARE_TWO_HISTORICAL_REVISIONS,
    )


def test_put_back_stays_hidden_between_two_past_revisions(
    compare_two_historical_revisions,
):
    result = compare_two_historical_revisions
    assert result["missingCalled"] is False
    assert "Put back" not in result["bodyHtml"]


_COMPARE_NOW_HEAD_PICK = """
const el = new Panel();
el._selected = "dash";
el._mode = "advanced";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._versions = [];
el.shadowRoot = node();

// GitHub issue #34: the "Current state" pick used to float above the
// list as a row of its own, hidden whenever the newest change already
// stood for it (2026-09-13's fix for a real user's "why are there two
// checkboxes for the same thing?"). Hiding it there, though, left the
// ordinary case - an unversioned "Right now" that already matches
// today's live state, arguably the commonest state a fresh dashboard
// is ever in - with no reachable pick at all, only `_changes[0]`'s own
// checkbox, folded shut inside a collapsed disclosure by default. The
// pick now lives directly in the "Right now" head itself instead - a
// `<summary>`, never hidden by its own fold - in both shapes that head
// can take, whether or not anything downstream already stands for it.
el._changes = [
  { revision: "a", message: "1 removed", timestamp: 1731000000,
    same_as_now: true, versions: [] },
];
el._toggleCompareMode();
await settle();
const details = el.shadowRoot.querySelector("details.now-panel");
const cleanFront = {
  inHead: Boolean(details.querySelector(
    'summary.now-head [data-compare-label="Current state"]',
  )),
  stillFolded: !details.open,
};

// Decision 9's own edge case: the dashboard changed at Home Assistant's
// back, nothing recorded matches it any more - the pick has to stay
// reachable here too, same as before this change.
el._changes = [
  { revision: "a", message: "1 removed", timestamp: 1731000000,
    same_as_now: false, versions: [] },
];
el._render();
const drifted = {
  inHead: Boolean(el.shadowRoot.querySelector(
    'summary.now-head [data-compare-label="Current state"]',
  )),
};

console.log(JSON.stringify({ cleanFront, drifted }));
"""


@pytest.fixture(scope="session")
def compare_now_head_pick(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "compare_now_head_pick", _COMPARE_NOW_HEAD_PICK
    )


def test_the_current_state_pick_lives_in_the_right_now_head_either_way(
    compare_now_head_pick,
):
    result = compare_now_head_pick
    assert result["cleanFront"]["inHead"] is True
    assert result["cleanFront"]["stillFolded"] is True
    assert result["drifted"]["inHead"] is True


_COMPARE_SEARCH_PIN = """
const el = new Panel();
el._selected = "dash";
el._mode = "advanced";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._versions = [];
el.shadowRoot = node();

// Found in review: a search result is flat, drawn by neither
// `_renderNowSection` nor `_renderNowBanner` - the two places the
// "Current state" pick moved into. Without its own row here, turning
// on compare mode while a search is active left no way at all to pick
// "Current state", where before this change the old floating pin,
// being part of `topBar`, had covered exactly this case.
el._changes = [
  { revision: "a", message: "1 removed", timestamp: 1731000000,
    same_as_now: false, versions: [] },
];
el._query = "removed";
el._toggleCompareMode();
await settle();

const html = el.shadowRoot.innerHTML;
console.log(JSON.stringify({
  pinPresent: html.includes('class="card current-pick"'),
  pinLabelled: html.includes(">Current state<"),
  rowStillShown: html.includes("1 removed"),
}));
"""


@pytest.fixture(scope="session")
def compare_search_pin(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "compare_search_pin", _COMPARE_SEARCH_PIN)


def test_the_current_state_pick_survives_an_active_search(compare_search_pin):
    result = compare_search_pin
    assert result["pinPresent"] is True
    assert result["pinLabelled"] is True
    assert result["rowStillShown"] is True


_COMPARE_MISSING_GROUPED_BY_VIEW = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => {
  calls.push({ type, extra, resolve });
});

el._toggleCompareMode();
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision(null, "Current state");
await settle();

calls.find((c) => c.type === "compare").resolve({
  groups: [], note: "", diff: "-3 removed\\n",
  revision_a: "a", revision_b: null, time_a: 1731000000, time_b: null,
});
await settle();

// Two cards from the same view, one from another - arriving in view
// order the way `find_removed` itself walks the views, not sorted or
// shuffled by this scenario. Labels distinct from the diff text above,
// so `indexOf` below cannot accidentally match the raw diff instead of
// the grouped list this test is actually about.
calls.find((c) => c.type === "deleted_since").resolve({
  items: [
    { position: 0, kind: "card", label: "Card A", view: "erste", view_title: "Erste Ansicht" },
    { position: 1, kind: "card", label: "Card B", view: "erste", view_title: "Erste Ansicht" },
    { position: 2, kind: "card", label: "Card C", view: "zweite", view_title: "Zweite Ansicht" },
  ],
});
await settle();

const dialog = el.shadowRoot.querySelector("dialog.compare");
const bodyHtml = dialog.querySelector("[data-compare-body]").innerHTML;

console.log(JSON.stringify({
  bodyHtml,
  firstHeadingCount: bodyHtml.split("In the view Erste Ansicht").length - 1,
  secondHeadingCount: bodyHtml.split("In the view Zweite Ansicht").length - 1,
  order: [
    bodyHtml.indexOf("In the view Erste Ansicht"),
    bodyHtml.indexOf("Card A"),
    bodyHtml.indexOf("Card B"),
    bodyHtml.indexOf("In the view Zweite Ansicht"),
    bodyHtml.indexOf("Card C"),
  ],
}));
"""


@pytest.fixture(scope="session")
def compare_missing_grouped_by_view(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory,
        "compare_missing_grouped_by_view",
        _COMPARE_MISSING_GROUPED_BY_VIEW,
    )


def test_the_missing_list_is_grouped_by_view(compare_missing_grouped_by_view):
    # Found: the flat "Missing since then" list repeated its view as a
    # small badge on every single row instead of grouping like the diff
    # right above it already does - on a dashboard with a dozen views,
    # scanning for "everything from the Kitchen view" meant reading every
    # row's badge instead of looking at one heading.
    result = compare_missing_grouped_by_view
    # One heading per view, not one per item - two cards from "Erste
    # Ansicht" must not print its heading twice.
    assert result["firstHeadingCount"] == 1
    assert result["secondHeadingCount"] == 1
    (
        first_heading,
        card_a,
        card_b,
        second_heading,
        card_c,
    ) = result["order"]
    assert -1 not in result["order"]
    # Both of "Erste Ansicht"'s cards sit under its own heading, before
    # the next view's heading opens - not scattered across two groups.
    assert first_heading < card_a < card_b < second_heading < card_c


_COMPARE_RESTORE_CLICK = """
const el = new Panel();
el._selected = "dash";
el._mode = "advanced";
el._changes = [];
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._versions = [];
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => {
  calls.push({ type, extra, resolve });
});

// `_render` runs for real in this scenario, unlike most others in this
// file: the delegated `[data-compare-body]` listener is wired inside
// it, and a stubbed no-op would leave nothing to click.
el._toggleCompareMode();
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision(null, "Current state");
await settle();

calls.find((c) => c.type === "compare").resolve({
  groups: [], note: "", diff: "-Gone card\\n",
  revision_a: "a", revision_b: null, time_a: 1731000000, time_b: null,
});
await settle();

// A label the old row-level handler never had to deal with: rendered,
// `.label` nests a `.where` badge inside it, so reading the item back
// out of `.textContent` would run the two together.
calls.find((c) => c.type === "deleted_since").resolve({
  items: [{ position: 0, kind: "card", label: "Gone card", view: "a" }],
});
await settle();

const dialog = el.shadowRoot.querySelector("dialog.compare");

// The button itself is never real here - this stand-in does not parse
// the markup `_openCompare` writes into `[data-compare-body]`, so a
// button built by `querySelector` alone would prove nothing either
// way. Built by hand instead, the way a real one would be found by
// `event.target.closest(...)` once a click on it bubbles up.
const button = node();
button.dataset.compareRestore = "0";
button._closest["[data-compare-restore]"] = button;

// Found from the shadow root - exactly what the delegated wiring
// itself queries (`onClick("[data-compare-body]", ...)` in `_render`).
// Before the 2026-09-12 fix, this container and the one
// `_openCompare` writes its content into (reached via
// `dialog.querySelector(...)`) were two disconnected phantom nodes,
// and a test that grabbed a node for `[data-compare-restore]` straight
// from the root - as this one used to - found *a* node with a
// listener on it regardless, without ever proving the listener sat on
// the element a real click could actually reach. Querying the
// container here is what closes that gap: if the click listener were
// still bound to the wrong selector, `container._on.click` would not
// exist and this scenario would throw before it could log anything.
const container = el.shadowRoot.querySelector("[data-compare-body]");
// No real tree here to walk upward through, so the one ancestor the
// handler asks `.closest` for is handed to it directly - see `closest`
// on the stand-in node.
container._closest["dialog.compare"] = dialog;

let restoreArgs = null;
el._restoreItem = (revision, item) => { restoreArgs = { revision, item }; };

// A real click on the button bubbles up to the container the
// delegated listener is bound to; nothing here has a real tree to
// bubble through, so the event is fired on the container directly,
// carrying the button as `event.target` the way the browser would
// deliver it.
container._on.click({ target: button });

console.log(JSON.stringify({
  restoreArgs,
  dialogOpen: dialog.open,
  compareMode: el._compareMode,
  selection: el._compareSelection,
  missing: el._compareMissing,
}));
"""


@pytest.fixture(scope="session")
def compare_restore_click(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "compare_restore_click", _COMPARE_RESTORE_CLICK)


def test_put_back_from_the_compare_dialog_names_the_clean_label(compare_restore_click):
    # Found by review: the button's item was read back out of the
    # dialog's own rendered `.label` text, which nests a `.where` badge
    # inside it - so `.textContent` ran the two together into "Gone
    # card card - view a" instead of "Gone card". The handler looks the
    # item up by position in the retained `_compareMissing` array
    # instead, the same way the old row-level handler looks its item up
    # in `_items` rather than in what was drawn.
    assert compare_restore_click["restoreArgs"] == {
        "revision": "a",
        "item": {"position": 0, "kind": "card", "label": "Gone card", "view": "a"},
    }


def test_put_back_from_the_compare_dialog_closes_it(compare_restore_click):
    # Found by an outside review: putting one item back can shift the
    # positions of whatever else the dialog still lists, and it never
    # refreshes on its own - a second click on a button drawn before
    # this one would then act on a position that no longer means what
    # it did when the dialog opened. Closing it here, rather than
    # trying to keep it in step, is what rules that out - the compare
    # mode's own state goes back to empty too, the same shape a fresh
    # pick starts from.
    assert compare_restore_click["dialogOpen"] is False
    assert compare_restore_click["compareMode"] is False
    assert compare_restore_click["selection"] == []
    assert compare_restore_click["missing"] == []


_COMPARE_ABANDONED_ON_SWITCH = """
const el = new Panel();
el._render = () => {};
el._mode = "advanced";
el._selected = "dash";
el._changes = [];
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => {
  if (type === "compare" || type === "deleted_since") {
    return new Promise((resolve) => { calls.push({ type, extra, resolve }); });
  }
  // Whatever `_select`'s own refresh needs, answered at once - none of
  // it is what this scenario is testing.
  return Promise.resolve({ changes: [], next_cursor: null, versions: [] });
};

el._toggleCompareMode();
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision(null, "Current state");
await settle();

// The dashboard changes while `compare` is still in flight - `_select`
// claims "write" as one of its first lines, before it awaits anything.
await el._select("other");

const compareCall = calls.find((c) => c.type === "compare");
compareCall.resolve({
  groups: [], note: "", diff: "-Gone card\\n",
  revision_a: "a", revision_b: null, time_a: 1731000000, time_b: null,
});
await settle();

console.log(JSON.stringify({
  deletedSinceCalled: calls.some((c) => c.type === "deleted_since"),
  compareReference: el.shadowRoot.querySelector("dialog.compare").dataset.compareReference ?? null,
}));
"""


@pytest.fixture(scope="session")
def compare_abandoned_on_switch(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "compare_abandoned_on_switch", _COMPARE_ABANDONED_ON_SWITCH
    )


def test_a_compare_in_flight_is_abandoned_on_a_dashboard_switch(compare_abandoned_on_switch):
    # Found by an outside review: `_openCompare` used to re-read
    # `this._selected` after its first await, so a dashboard switch
    # while "Comparing..." was still up would ask `deleted_since` about
    # the picked revision against whatever dashboard somebody has since
    # switched to. Claiming "write" up front and checking it back after
    # each await is what `_select` claiming "write" on its own already
    # invalidates.
    assert compare_abandoned_on_switch["deletedSinceCalled"] is False
    assert compare_abandoned_on_switch["compareReference"] is None


_COMPARE_ABANDONED_ON_CLOSE = """
const el = new Panel();
el._render = () => {};
el._mode = "advanced";
el._selected = "dash";
el._changes = [];
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => {
  calls.push({ type, extra, resolve });
});

el._toggleCompareMode();
el._toggleCompareRevision("a", "1 removed");
el._toggleCompareRevision(null, "Current state");
await settle();

// Closed here, before `compare` has answered at all - no `close`
// listener is registered yet at this point (`_answerFrom` is only
// reached at the very end of `_openCompare`), so this is exactly what
// a user closing the dialog mid-fetch looks like from the inside.
el.shadowRoot.querySelector("dialog.compare").close();

calls.find((c) => c.type === "compare").resolve({
  groups: [], note: "", diff: "-Gone card\\n",
  revision_a: "a", revision_b: null, time_a: 1731000000, time_b: null,
});
await settle();

console.log(JSON.stringify({
  deletedSinceCalled: calls.some((c) => c.type === "deleted_since"),
}));
"""


@pytest.fixture(scope="session")
def compare_abandoned_on_close(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "compare_abandoned_on_close", _COMPARE_ABANDONED_ON_CLOSE
    )


def test_a_compare_closed_mid_fetch_does_not_finish_its_work(compare_abandoned_on_close):
    # Found by an outside review: `_answerFrom` only ever waits for a
    # *future* close event, so a dialog already closed before
    # `_openCompare` reached that line left the wait hanging forever -
    # and along the way, it would still have gone on to fetch
    # `deleted_since` for a dialog nobody was looking at. The `!dialog.open`
    # check added alongside the write-claim check rules out both: this
    # scenario completes (a hang would time this test out) and never
    # asks for the missing-items list.
    assert compare_abandoned_on_close["deletedSinceCalled"] is False


_UNDO_REFUSED_LINKS_TO_COMPARE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "b", previous: "a", message: "1 removed" }];
el._open = "b";
el._explanation = { groups: [], note: "" };
el._undo = { available: false, reason: "a section has no path to recognise it by" };
el._loadingDetail = null;
el._loadingUndo = null;

const html = el._renderDetail(el._changes[0]);
console.log(JSON.stringify({ html }));
"""


@pytest.fixture(scope="session")
def undo_refused_links_to_compare(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "undo_refused_links_to_compare", _UNDO_REFUSED_LINKS_TO_COMPARE
    )


def test_undo_refusal_offers_a_way_into_compare_mode(undo_refused_links_to_compare):
    html = undo_refused_links_to_compare["html"]
    assert "cannot be taken back exactly" in html
    assert 'data-compare-from="a"' in html


_UNDO_REFUSED_ON_A_DELETED_DASHBOARD = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
// The compare bar itself already hides "current state" for a dashboard
// Home Assistant does not currently have (`_renderMain`) - the jump a
// refused undo offers ends up picking exactly that "current state",
// so it must not be offered here either.
el._dashboards = [{ key: "dash", title: "Dash", exists: false }];
el._changes = [{ revision: "b", previous: "a", message: "1 removed" }];
el._open = "b";
el._explanation = { groups: [], note: "" };
el._undo = { available: false, reason: "a section has no path to recognise it by" };
el._loadingDetail = null;
el._loadingUndo = null;

const html = el._renderDetail(el._changes[0]);
console.log(JSON.stringify({ html }));
"""


@pytest.fixture(scope="session")
def undo_refused_on_a_deleted_dashboard(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory,
        "undo_refused_on_a_deleted_dashboard",
        _UNDO_REFUSED_ON_A_DELETED_DASHBOARD,
    )


def test_the_compare_jump_is_not_offered_for_a_deleted_dashboard(
    undo_refused_on_a_deleted_dashboard,
):
    html = undo_refused_on_a_deleted_dashboard["html"]
    # The refusal itself is still said - only the door into a "current
    # state" that does not exist is closed.
    assert "cannot be taken back exactly" in html
    assert "data-compare-from" not in html


_COMPARE_FROM_CLICK = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [
  { revision: "z", previous: "y", message: "unrelated" },
  { revision: "b", previous: "a", message: "1 removed" },
];
let openCount = 0;
el._openCompare = () => { openCount += 1; return Promise.resolve(); };

// Compare mode is already on, with an unrelated row already picked -
// exactly the state a naive toggle-based jump would mishandle: one
// _toggleCompareRevision call away from firing _openCompare with the
// wrong pair already.
el._toggleCompareMode();
el._toggleCompareRevision("z", "unrelated");

el._jumpToCompareFrom("a");

console.log(JSON.stringify({
  openCount,
  mode: el._compareMode,
  selection: el._compareSelection.map((s) => s.revision),
}));
"""


@pytest.fixture(scope="session")
def compare_from_click(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "compare_from_click", _COMPARE_FROM_CLICK)


def test_jump_to_compare_from_replaces_any_standing_selection(compare_from_click):
    # Exactly the predecessor and "current state" - the unrelated "z"
    # pick from before the call is gone, not merged into a triple, and
    # _openCompare fires exactly once rather than once with the wrong
    # pair and once more on top of the dialog that first call opened.
    assert compare_from_click["mode"] is True
    assert compare_from_click["selection"] == ["a", None]
    assert compare_from_click["openCount"] == 1


_COMPARE_FROM_VERSION_LABEL = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
// A version's own name is not in `_changes` - `_changeAt` would find
// nothing there - so this call carries its label along explicitly,
// the way the version head's button does, rather than leaving
// `_jumpToCompareFrom` to fall back to a lookup that cannot succeed.
el._changes = [];
el._openCompare = () => Promise.resolve();

el._jumpToCompareFrom("dash/v1.0.0", "Winter rebuild");

console.log(JSON.stringify({
  selection: el._compareSelection.map((s) => ({ revision: s.revision, label: s.label })),
}));
"""


@pytest.fixture(scope="session")
def compare_from_version_label(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "compare_from_version_label", _COMPARE_FROM_VERSION_LABEL
    )


def test_jump_to_compare_from_takes_an_explicit_label_for_a_version(
    compare_from_version_label,
):
    assert compare_from_version_label["selection"] == [
        {"revision": "dash/v1.0.0", "label": "Winter rebuild"},
        {"revision": None, "label": "Current state"},
    ]


_SEARCH = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [
  { revision: "a", message: "1 card added", description: "", versions: [] },
  { revision: "b", message: "2 views removed", description: "the rework",
    versions: [{ name: "dash/v1.0.0", title: "Winter rebuild" }] },
];
el._versions = [
  { name: "dash/v1.0.0", title: "Winter rebuild", description: "notes" },
  { name: "dash/v0.9.0", title: "Autumn", description: "" },
];

const asked = [];
el._call = (type, extra) => {
  asked.push(type);
  return Promise.resolve({ changes: [{ revision: "z", message: "old rework" }] });
};

await el._search("views");
const local = { shown: el._shown().map((c) => c.revision), asked: [...asked] };

await el._search("rework");
const own = el._shown().map((c) => c.revision);

await el._search("winter");
const byVersion = el._shown().map((c) => c.revision);

await el._search("needle");
const remote = { shown: el._shown().map((c) => c.revision), asked: [...asked] };

await el._search("");
const cleared = { shown: el._shown().map((c) => c.revision), found: el._found };

// The simple mode filters the complete version list, without a server.
el._mode = "simple";
asked.length = 0;
await el._search("autumn");
const simple = {
  names: el._matchingVersions().map((v) => v.name),
  asked: [...asked],
};

// Picking another dashboard drops the search with everything else.
el._call = () => Promise.resolve({ changes: [], next_cursor: null, versions: [] });
await el._select("other");
const afterSwitch = { query: el._query, found: el._found };

console.log(JSON.stringify({
  local, own, byVersion, remote, cleared, simple, afterSwitch,
}));
"""


@pytest.fixture(scope="session")
def searching(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "search", _SEARCH)


def test_a_hit_in_what_is_loaded_never_reaches_the_server(searching):
    # The common case, and it must cost nothing: what somebody searches
    # for is usually what they have just read.
    assert searching["local"]["shown"] == ["b"]
    assert searching["local"]["asked"] == []


def test_a_persons_own_description_is_searched_too(searching):
    # Both are what a row shows, and nobody remembers which of the two
    # they read.
    assert searching["own"] == ["b"]


def test_a_version_sitting_on_a_row_is_searched_too(searching):
    # The same four things the server looks at. A first step that found
    # less than the second would escalate for a hit it already had.
    assert searching["byVersion"] == ["b"]


def test_nothing_loaded_matching_asks_the_whole_history(searching):
    # "Nothing found" has to mean nothing found, not "nothing among the
    # twenty-five that happen to be loaded".
    assert searching["remote"]["asked"] == ["search"]
    assert searching["remote"]["shown"] == ["z"]


def test_clearing_the_box_goes_back_to_the_plain_list(searching):
    # An empty box is not a search for everything; it is no search.
    assert searching["cleared"]["shown"] == ["a", "b"]
    assert searching["cleared"]["found"] is None


def test_the_simple_mode_filters_versions_without_asking_anybody(searching):
    # `_versions` is the complete list, so a filter over it is complete
    # too - which is exactly what project G was for.
    assert searching["simple"]["names"] == ["dash/v0.9.0"]
    assert searching["simple"]["asked"] == []


def test_picking_another_dashboard_drops_the_search(searching):
    # A cursor from one dashboard handed to another was already refused;
    # a query is the same mistake with a different name.
    assert searching["afterSwitch"]["query"] == ""
    assert searching["afterSwitch"]["found"] is None


_FOUND_ROW = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
// A hit the server found, four hundred entries below the loaded window.
// That is the ordinary case for a search: if it were in `_changes` the
// local pass would have caught it and no request would have gone out.
el._changes = [{ revision: "a", previous: "b", message: "" }];
el._query = "winter";
el._found = [{ revision: "deep", previous: "deeper", message: "" }];

const asked = [];
el._call = (type, extra) => {
  asked.push({ type, extra });
  return Promise.resolve({ items: [], groups: [], available: false });
};

await el._expand("deep");
const opened = { open: el._open, shown: el._shown().map((c) => c.revision) };

// The same row, described. `_describe` reads the row through the same
// lookup, so a hit nobody can open is also a hit nobody can annotate.
// The dialog opening is the tell: on a lookup miss `_describe` returns
// before it ever gets there.
el.shadowRoot = node();
const box = el.shadowRoot.querySelector("dialog.describe");
const field = box.querySelector("input.text");
field.focus = () => {};
field.select = () => {};
const asking = el._describe("deep");
await settle();
const describing = box.open;
box.close("");
await asking;

console.log(JSON.stringify({ opened, describing }));
"""


@pytest.fixture(scope="session")
def found_row(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "found_row", _FOUND_ROW)


def test_a_row_the_server_found_can_be_opened(found_row):
    # The whole second stage of the search rests on this. A hit is drawn
    # from `_found`, never from `_changes` - so a lookup that reads only
    # the loaded list makes every remote hit inert, and inert without a
    # word: the row is there, the click does nothing, nothing says why.
    assert found_row["opened"]["shown"] == ["deep"]
    assert found_row["opened"]["open"] == "deep"


def test_a_row_the_server_found_can_be_described(found_row):
    # Same lookup, second caller. Named separately because a fix that
    # only reached `_expand` would leave this one silently broken.
    assert found_row["describing"] is True


_TWO_SEARCHES = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [];
""" + _HELD + """
// Type, wait, type again: the first answer lands while the second
// search is still out.
const first = el._search("winter");
await settle();
const second = el._search("summer");
await settle();

reply("search", { changes: [{ revision: "old" }], more: false });
await first;
const whileSecondRuns = el._searching;

reply("search", { changes: [{ revision: "new" }], more: false });
await second;

console.log(JSON.stringify({
  whileSecondRuns,
  after: el._searching,
  found: (el._found || []).map((c) => c.revision),
}));
"""


@pytest.fixture(scope="session")
def two_searches(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "two_searches", _TWO_SEARCHES)


def test_an_older_answer_does_not_blank_the_note(two_searches):
    # The indicator belongs to the newest run. Cleared by an older one,
    # the screen says nothing is happening while a search really is.
    assert two_searches["whileSecondRuns"] is True
    assert two_searches["after"] is False
    # And the older answer is dropped rather than drawn, which is the
    # claim ticket doing its own job.
    assert two_searches["found"] == ["new"]


# -- a preview belongs to the dashboard it was fetched for -----------------
#
# Found by the final review on 2026-09-05, and verified by running it:
# the request closures read `this._selected` when they were *called*, and
# they are called twice - once for the preview, once for the write. The
# dialog appears only after the preview is back, so the sidebar is live
# in between.

_WRONG_DASHBOARD = """
const el = new Panel();
el._render = () => {};
el._recorded = () => Promise.resolve();
el._loadDashboardsQuietly = async () => {};
el._loadDashboards = async () => {};
el._dashboards = [
  { key: "kitchen", title: "Kitchen", exists: false },
  { key: "garden", title: "Garden", exists: false },
];
el._changes = [{ revision: "b" }];

const sent = [];
const held = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  return new Promise((resolve) => held.push({ type, extra, resolve }));
};
const reply = (type, value) => {
  const at = held.findIndex((c) => c.type === type);
  if (at >= 0) held.splice(at, 1)[0].resolve(value);
};
const PREVIEW = {
  applied: false,
  preview: "-a\\n+b",
  explanation: { groups: [], note: "one card removed" },
};
const confirming = (type) =>
  sent.filter((c) => c.type === type && c.extra.confirm);
// `create_version` carries no `confirm` flag - it writes a tag, not a
// dashboard state, and decision 7 exempts it from the preview - so the
// writing call is simply the one that goes out.
const made = () => sent.filter((c) => c.type === "create_version");
const CANDIDATES = {
  candidates: {
    current: "kitchen/v1.0.0",
    patch: "kitchen/v1.0.1",
    minor: "kitchen/v1.1.0",
    major: "kitchen/v2.0.0",
  },
};
// Whether a flow has come to an end - without hanging the run when it
// has not. A refused dialog has to let its caller go, and a caller left
// waiting for a `close` that can never come is exactly the shape of
// failure this file exists to catch, so it is measured rather than
// waited for.
const finished = async (promise) => {
  let done = false;
  promise.then(() => { done = true; });
  await settle();
  return done;
};

// 1. Another dashboard is picked while the restore's preview is out.
el._selected = "kitchen";
el.shadowRoot = node();
let restoring = el._restoreState("b", "Back to the state after this change");
await settle();
const previewFor = sent[0].extra.dashboard;
let switching = el._select("garden");
await settle();
reply("restore_state", PREVIEW);
const restoreAfterSwitch = {
  settled: await finished(restoring),
  opened: el.shadowRoot.querySelector("dialog.confirm").open,
  wrote: confirming("restore_state").length,
};
reply("history", { changes: [], next_cursor: null });
reply("versions", { versions: [] });
await switching;

// 2. The same click while `forget` is counting what it would destroy.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
const forgetting = el._forget();
await settle();
switching = el._select("garden");
await settle();
reply("forget", { states: 3, described: 0, first: 1000, last: 2000 });
const forgetAfterSwitch = {
  settled: await finished(forgetting),
  opened: el.shadowRoot.querySelector("dialog.forget").open,
  deleted: confirming("forget").length,
};
reply("history", { changes: [], next_cursor: null });
reply("versions", { versions: [] });
await switching;

// 3. And the same click while the version dialog is fetching the three
// numbers it offers. `create_version` writes no dashboard state, so it
// never passes through `_confirm` and needs its own guard.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
// Put back by hand: the two runs above each went through the real
// `_select`, and that replaces the list with what the reply carried.
el._changes = [{ revision: "b" }];
const versioning = el._createVersion("b");
await settle();
switching = el._select("garden");
await settle();
reply("next_versions", CANDIDATES);
const versionAfterSwitch = {
  // Named, because "no dialog" and "nothing written" is also what a
  // flow that stopped at its first line would report.
  asked: sent[0].type,
  settled: await finished(versioning),
  opened: el.shadowRoot.querySelector("dialog.version").open,
  created: made().length,
};
reply("history", { changes: [], next_cursor: null });
reply("versions", { versions: [] });
await switching;

// From here the reload at the end of each flow is out of the way; what
// is measured is which dashboard the writing call names.
el._select = async () => {};
el._refreshQuietly = async () => {};
el._reloadAfterWrite = async () => null;

// 4. The control: nothing moves, the dialog opens, the write goes out.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
restoring = el._restoreState("b", "Back to the state after this change");
await settle();
reply("restore_state", PREVIEW);
await settle();
const openedNormally = el.shadowRoot.querySelector("dialog.confirm").open;
el.shadowRoot.querySelector("dialog.confirm").close("apply");
await settle();
const restoredTo = confirming("restore_state")[0].extra.dashboard;
reply("restore_state", { applied: true });
await restoring;

// 5. The selection moves without going through `_select`, so the claim
// ticket still holds: only the captured key can keep this write on the
// dashboard whose diff was on the screen.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
restoring = el._restoreState("b", "Back to the state after this change");
await settle();
el._selected = "garden";
reply("restore_state", PREVIEW);
await settle();
el.shadowRoot.querySelector("dialog.confirm").close("apply");
await settle();
const carriedTo = confirming("restore_state")[0].extra.dashboard;
reply("restore_state", { applied: true });
await restoring;

// 6. And the irreversible one, the same way round.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
const forgetAgain = el._forget();
await settle();
el._selected = "garden";
reply("forget", { states: 3, described: 0, first: 1000, last: 2000 });
await settle();
const dialogSaid = el.shadowRoot
  .querySelector("dialog.forget").querySelector(".body").innerHTML;
el.shadowRoot.querySelector("dialog.forget").close("forget");
await settle();
const forgotten = confirming("forget")[0].extra.dashboard;
reply("forget", { forgotten: true });
await forgetAgain;

// 7. The version, the same way round: the numbers on the three buttons
// were worked out for one dashboard, and only the captured key can keep
// the tag on it.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
// Put back by hand: the run above ended in `_forget`, which empties the
// list along with the dashboard it threw away.
el._changes = [{ revision: "b" }];
const versionAgain = el._createVersion("b");
await settle();
el._selected = "garden";
reply("next_versions", CANDIDATES);
await settle();
const versionOpened = el.shadowRoot.querySelector("dialog.version").open;
el.shadowRoot.querySelector("dialog.version").close("create");
await settle();
const versionedOn = made()[0].extra.dashboard;
reply("create_version", { created: "kitchen/v1.0.1" });
await versionAgain;

// 8. Putting one deleted card back. Its own closure, and it was
// repaired separately from `restore_state` - so it is measured
// separately too.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
el._restoreItem(
  { revision: "b", previous: "c" },
  { label: "Weather", position: 2 },
);
await settle();
el._selected = "garden";
reply("restore_deleted", PREVIEW);
await settle();
el.shadowRoot.querySelector("dialog.confirm").close("apply");
await settle();
const itemWentTo = confirming("restore_deleted")[0].extra.dashboard;
reply("restore_deleted", { applied: true });
await settle();

// 9. And taking a change back, the third closure of the same shape.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
el._undoChange("b");
await settle();
el._selected = "garden";
// The two `undo_change` calls this one flow sends: the preview before
// the write, the write itself. `preview` belongs on the first alone -
// the dialog it fills in has just been read off `reply` above; asking
// again on the write would pay for the same two dumps a second time
// for a screen already drawn. See operations.py on `async_undo_change`.
const undoPreviewFlag = sent.find(
  (c) => c.type === "undo_change" && !c.extra.confirm,
)?.extra?.preview;
reply("undo_change", PREVIEW);
await settle();
el.shadowRoot.querySelector("dialog.confirm").close("apply");
await settle();
const undoneOn = confirming("undo_change")[0].extra.dashboard;
const undoWriteFlag = confirming("undo_change")[0].extra.preview;
reply("undo_change", { applied: true });
await settle();

// 10. And the sentence that reports a write, which is not itself a
// write. Apply is pressed on Kitchen; the write runs, the recorder is
// waited for and the page is reloaded, and the sidebar is live for all
// of it. The note about Kitchen used to land over Garden's history.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
const noting = el._restoreState("b", "Back to the state after this change");
await settle();
reply("restore_state", PREVIEW);
await settle();
el.shadowRoot.querySelector("dialog.confirm").close("apply");
await settle();
el._selected = "garden";
reply("restore_state", {
  applied: true,
  note: "the live state could not be recorded",
});
await noting;
const bannerElsewhere = el._error;

// The control: nobody moves, and the same sentence is said.
el._selected = "kitchen";
el.shadowRoot = node();
sent.length = 0;
const staying = el._restoreState("b", "Back to the state after this change");
await settle();
reply("restore_state", PREVIEW);
await settle();
el.shadowRoot.querySelector("dialog.confirm").close("apply");
await settle();
reply("restore_state", {
  applied: true,
  note: "the live state could not be recorded",
});
await staying;
const bannerHere = el._error;

console.log(JSON.stringify({
  bannerElsewhere, bannerHere,
  previewFor, restoreAfterSwitch, forgetAfterSwitch, versionAfterSwitch,
  openedNormally, restoredTo, carriedTo,
  versionOpened, versionedOn, itemWentTo, undoneOn,
  undoPreviewFlag, undoWriteFlag,
  named: dialogSaid.includes("Kitchen"), forgotten,
}));
"""


@pytest.fixture(scope="session")
def wrong_dashboard(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "wrong_dashboard", _WRONG_DASHBOARD)


def test_a_note_about_a_write_lands_on_the_dashboard_it_was_about(
    wrong_dashboard,
):
    # The write has been pinned to the dashboard whose diff was approved
    # since the flows learned to hold the key; the sentence reporting it
    # was not. Dropped rather than kept for later: the person watched
    # this action start, and showing it over the page they moved on to
    # would be a second wrong place. The reloaded history says what
    # happened, and it is there when they come back.
    assert wrong_dashboard["bannerElsewhere"] is None
    assert wrong_dashboard["bannerHere"] == "the live state could not be recorded"


def test_a_preview_is_written_to_the_dashboard_it_was_fetched_for(wrong_dashboard):
    # The capture, on its own: the selection moved without invalidating
    # anything, and the write still names the dashboard whose diff was
    # shown. Reading `this._selected` in the closure again puts "garden"
    # here - a state written with nobody having seen its diff.
    assert wrong_dashboard["previewFor"] == "kitchen"
    assert wrong_dashboard["carriedTo"] == "kitchen"


def test_a_dashboard_picked_while_the_preview_is_out_cancels_the_dialog(
    wrong_dashboard,
):
    # The claim ticket, on its own: a diff for a dashboard nobody is
    # looking at any more must not be offered at all - it carries the
    # wrong title as well as the wrong content.
    # And it lets go of whoever was waiting for it, rather than sitting
    # on a `close` that can never arrive.
    assert wrong_dashboard["restoreAfterSwitch"] == {
        "settled": True,
        "opened": False,
        "wrote": 0,
    }


def test_forget_deletes_the_history_the_dialog_named(wrong_dashboard):
    # The expensive one. The dialog counts what is about to be lost and
    # says in bold that it cannot be undone; the confirming call used to
    # read the selection again, so the history that went was another
    # dashboard's.
    assert wrong_dashboard["named"] is True
    assert wrong_dashboard["forgotten"] == "kitchen"
    assert wrong_dashboard["forgetAfterSwitch"] == {
        "settled": True,
        "opened": False,
        "deleted": 0,
    }


def test_every_flow_that_writes_carries_its_own_dashboard(wrong_dashboard):
    # Five sites were repaired and two were measured. These are the
    # other three, each with its own request closure: a fix reaching
    # four of five is worse than none, because it looks finished - and
    # so is a measurement reaching two of five.
    #
    # Read together with the run above: the selection moves without
    # going through `_select`, so nothing is invalidated and the only
    # thing that can keep the write where the diff was is the key taken
    # before the first await.
    assert wrong_dashboard["itemWentTo"] == "kitchen"
    assert wrong_dashboard["undoneOn"] == "kitchen"
    # And the version, which writes with `create_version` rather than
    # through `_confirm`, so it is guarded on its own.
    assert wrong_dashboard["versionOpened"] is True
    assert wrong_dashboard["versionedOn"] == "kitchen"


def test_undo_asks_for_a_preview_only_before_the_write(wrong_dashboard):
    # Issue #5's second half: the diff and explanation cost two YAML
    # dumps, and only the call that fills the dialog needs them. The
    # first `undo_change` this flow sends is the preview, the second
    # the write - see operations.py's `async_undo_change` for why the
    # write does not ask again for a diff it already showed.
    assert wrong_dashboard["undoPreviewFlag"] is True
    assert wrong_dashboard["undoWriteFlag"] is False


def test_a_dashboard_picked_while_the_numbers_are_out_cancels_the_version(
    wrong_dashboard,
):
    # The claim ticket again, on the one flow the behaviour tests did
    # not mention at all. The three buttons carry finished version
    # numbers worked out for one dashboard; offering them under another
    # one's name would put a tag somewhere nobody chose.
    assert wrong_dashboard["versionAfterSwitch"] == {
        "asked": "next_versions",
        "settled": True,
        "opened": False,
        "created": 0,
    }


def test_an_undisturbed_restore_still_opens_and_writes(wrong_dashboard):
    # The control for the two above. Without it, "no dialog" and "no
    # write" would also be the answer if this harness could never
    # produce either.
    assert wrong_dashboard["openedNormally"] is True
    assert wrong_dashboard["restoredTo"] == "kitchen"


# -- a render must not tear an open dialog off the screen -------------------
#
# The one finding of the final review the other scenarios structurally
# cannot reach: they all stub `_render`. This one lets the real one run,
# against a stand-in root that models the single thing that matters -
# writing `innerHTML` throws the old nodes away, and a dialog that goes
# with them is gone from the screen without firing `close`.

_DIALOG_SURVIVES = """
const rootNode = () => {
  const it = node();
  Object.defineProperty(it, "innerHTML", {
    get: () => "",
    // Exactly what a browser does to the shadow root's children, the
    // open dialog included. Nothing fires; the nodes are simply gone.
    //
    // Kept as well, in `_written`: it is the page a person would be
    // looking at, and "did the render that was held ever reach the
    // screen" cannot be asked of a root that only throws things away.
    set(html) { it._written = html; it._seen = {}; },
  });
  const base = it.querySelector.bind(it);
  // The stand-in answers every selector with a node of its own, which
  // would make `dialog[open]` true for ever. This one selector is
  // answered honestly, because the whole scenario turns on it.
  it.querySelector = (selector) =>
    selector === "dialog[open]"
      ? (it._seen["dialog.confirm"]?.open ? it._seen["dialog.confirm"] : null)
      : base(selector);
  return it;
};

const finished = async (promise) => {
  let done = false;
  promise.then(() => { done = true; });
  await settle();
  return done;
};

const el = new Panel();
el.shadowRoot = rootNode();
el._selected = "dash";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1 }];
el._cursor = "older";
el._recorded = () => Promise.resolve();
el._select = async () => {};
el._refreshQuietly = async () => {};
el._reloadAfterWrite = async () => null;
el._loadDashboardsQuietly = async () => {};

const sent = [];
const held = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  return new Promise((resolve) => held.push({ type, extra, resolve }));
};
const reply = (type, value) => {
  const at = held.findIndex((c) => c.type === type);
  if (at >= 0) held.splice(at, 1)[0].resolve(value);
};

// The confirmation is up and being read.
const restoring = el._restoreState("a", "Back to the state after this change");
await settle();
reply("restore_state", {
  applied: false,
  preview: "-a\\n+b",
  explanation: { groups: [], note: "one card removed" },
});
await settle();
const dialog = el.shadowRoot.querySelector("dialog.confirm");
const opened = dialog.open;

// ...and a page of older changes lands underneath it. "Load older
// changes" is pressed, the old list stays on the screen and stays
// clickable, and a row above it opens this dialog - so the page
// arriving here is the ordinary case, not a contrivance.
const older = el._loadOlder();
await settle();
reply("history", {
  changes: [{ revision: "b", message: "2 moved", timestamp: 2 }],
  next_cursor: null,
});
await older;

const onScreen = el.shadowRoot.querySelector("dialog.confirm");
const stillThere = onScreen === dialog;
const owed = el._renderOwed;

// Answered the way a person can answer: through whatever the shadow
// root is showing. A dialog torn out of the document is not that.
onScreen.close("apply");
await settle();
const written = sent.filter((c) => c.type === "restore_state" && c.extra.confirm);
reply("restore_state", { applied: true });
// Drained here rather than in the output below, so that nothing left
// over from this flow renders into the next one's shadow root.
const settled = await finished(restoring);

// And the same thing with the dialog refused, which is where the debt
// really has to be paid. `_confirm` returns at `answer !== "apply"`
// without rendering again - so do `_describe` and `_createVersion` -
// so on this path the close handler is the only place left where a
// page held back while the dialog stood can reach the screen.
//
// The advanced view for this half: it lists the changes themselves,
// and what has to arrive is a page of them.
el._mode = "advanced";
el.shadowRoot = rootNode();
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1 }];
el._cursor = "older";
const refusing = el._restoreState("a", "Back to the state after this change");
await settle();
reply("restore_state", {
  applied: false,
  preview: "-a\\n+b",
  explanation: { groups: [], note: "one card removed" },
});
await settle();
const refused = el.shadowRoot.querySelector("dialog.confirm");
const refusedOpened = refused.open;

const olderAgain = el._loadOlder();
await settle();
reply("history", {
  changes: [{ revision: "z", message: "9 cards moved", timestamp: 9 }],
  next_cursor: null,
});
await olderAgain;
const owedWhileRefusing = el._renderOwed;
const beforeCancel = el.shadowRoot._written;

refused.close("cancel");
const refusedSettled = await finished(refusing);
const afterCancel = el.shadowRoot._written;

console.log(JSON.stringify({
  opened,
  stillThere,
  owed,
  settled,
  wrote: written.length,
  keep: written[0] ? written[0].extra.keep_as_version ?? null : null,
  rows: el._changes.map((c) => c.revision),
  refused: {
    opened: refusedOpened,
    owed: owedWhileRefusing,
    settled: refusedSettled,
    heldBack: !beforeCancel.includes("9 cards moved"),
    onScreen: afterCancel.includes("9 cards moved"),
    caughtUp: el._renderOwed,
  },
}));
"""


@pytest.fixture(scope="session")
def dialog_survives(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "dialog_survives", _DIALOG_SURVIVES)


def test_an_open_dialog_survives_a_page_arriving_underneath_it(dialog_survives):
    # Without the hold, `_loadOlder` re-renders, the shadow root hands
    # out a different dialog, and the one on the screen is detached: no
    # `close` ever fires, `_confirm` waits for ever, and the
    # confirmation is simply gone with nothing said.
    assert dialog_survives["opened"] is True
    assert dialog_survives["stillThere"] is True
    assert dialog_survives["settled"] is True
    assert dialog_survives["wrote"] == 1


def test_a_page_held_back_reaches_the_screen_when_the_dialog_is_refused(
    dialog_survives,
):
    # The catch-up render in `_answerFrom`, measured where it decides
    # something. This case used to press Apply, and Apply hides the
    # line it is meant to test: `_confirm` renders again anyway on its
    # way out, so deleting the catch-up changed nothing and the case
    # stayed green over its own missing feature.
    #
    # Cancel is the honest path. Every one of the three flows that open
    # a dialog returns without rendering when the answer is not the one
    # they wanted, so a page that arrived while the dialog stood would
    # stay invisible for good - the quieter return of the very fault the
    # hold was added to fix.
    held = dialog_survives["refused"]
    assert held["opened"] is True
    # Held while the dialog stood: the older page is in the list...
    assert held["owed"] is True
    assert held["heldBack"] is True
    assert dialog_survives["rows"] == ["a", "z"]
    # ...and on the screen the moment it closes, with nothing else left
    # in the flow that could have drawn it.
    assert held["settled"] is True
    assert held["onScreen"] is True
    assert held["caughtUp"] is False


def test_the_held_render_runs_when_the_dialog_closes(dialog_survives):
    # The same debt on the path that is written: the render owed while
    # the confirmation stood has been paid by the time the flow moves
    # on, and the older page is in the list rather than dropped.
    assert dialog_survives["owed"] is True
    assert dialog_survives["settled"] is True


def test_the_kept_version_survives_the_render_that_was_held(dialog_survives):
    # The catch-up render replaces the tick box along with everything
    # else, and it runs before `_confirm` reads the person's choice. Read
    # through the reference taken before the dialog opened it is still
    # ticked; looked up again it is a fresh, empty one and the version
    # somebody asked for is dropped without a word.
    assert dialog_survives["keep"] is not None
    assert dialog_survives["keep"]["level"] == "patch"


# -- an unanswered search is not an empty one ------------------------------
#
# Four findings of the final review with one root: `_shown()` could not
# tell "nobody has been asked" from "asked, and nothing there", so the
# page said "Nothing matches." over questions it had never put.

_UNASKED = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._changes = [
  { revision: "a", message: "1 card added", description: "", versions: [],
    timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "Winter rebuild", description: "",
    revision: "z" },
];

const sent = [];
const held = [];
el._call = (type, extra) => {
  sent.push(type);
  return new Promise((resolve) => held.push({ type, extra, resolve }));
};
const reply = (type, value) => {
  const at = held.findIndex((c) => c.type === type);
  if (at >= 0) held.splice(at, 1)[0].resolve(value);
};

// The simple mode finds the version without asking anybody.
await el._search("winter");
const inSimple = {
  hits: el._matchingVersions().map((v) => v.name),
  sent: [...sent],
};

// "Advanced view" is pressed with the word still in the box.
const switching = el._setMode("advanced");
await settle();
const whileWalking = {
  sent: [...sent],
  shown: el._shown(),
  note: el._searchNote(),
  main: el._renderMain(),
};
reply("search", {
  changes: [{ revision: "deep", message: "winter rework", timestamp: 2 }],
  more: false,
});
await switching;
const answered = {
  // Null-safe on purpose: with the switch not asking anybody there is
  // no answer here at all, and this case has to fail on its assertion
  // rather than die reading a property of null.
  shown: el._shown() && el._shown().map((c) => c.revision),
  note: el._searchNote(),
};

// A single character, which the second step will not run for.
await el._search("w");
const oneLetter = {
  sent: [...sent],
  shown: el._shown(),
  note: el._searchNote(),
  main: el._renderMain(),
};

console.log(JSON.stringify({ inSimple, whileWalking, answered, oneLetter }));
"""


@pytest.fixture(scope="session")
def unasked(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "unasked", _UNASKED)


def test_switching_to_the_advanced_view_puts_the_standing_query(unasked):
    # The simple mode never asks the server, so after the switch the
    # advanced list had a query, no local hits and `_found === null` -
    # and answered "Nothing matches." to a question nobody had put. Only
    # a further keystroke set the search going.
    assert unasked["inSimple"] == {"hits": ["dash/v1.0.0"], "sent": []}
    assert unasked["whileWalking"]["sent"] == ["search"]
    assert unasked["answered"]["shown"] == ["deep"]
    assert "1 in the whole history." in unasked["answered"]["note"]


def test_a_running_search_does_not_also_say_nothing_matches(unasked):
    # Both sentences stood on the page at once, for the half second per
    # thousand commits the walk takes.
    assert unasked["whileWalking"]["note"] == "Searching the whole history…"
    assert unasked["whileWalking"]["shown"] is None
    assert "Nothing matches." not in unasked["whileWalking"]["main"]


def test_a_query_too_short_to_send_says_so(unasked):
    # Nobody was asked, and nothing said why. An empty note under
    # "Nothing matches." reads as a search that ran and failed.
    assert unasked["oneLetter"]["sent"] == ["search"]  # still only the one
    assert unasked["oneLetter"]["shown"] is None
    assert "Type a second character" in unasked["oneLetter"]["note"]
    assert "Nothing matches." not in unasked["oneLetter"]["main"]


_SEARCH_THROUGH_REFRESH = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [{ revision: "a", message: "1 card added", versions: [] }];

const sent = [];
const held = [];
el._call = (type, extra) => {
  sent.push(type);
  return new Promise((resolve) => held.push({ type, extra, resolve }));
};
const reply = (type, value) => {
  const at = held.findIndex((c) => c.type === type);
  if (at >= 0) held.splice(at, 1)[0].resolve(value);
};

// The walk over the whole history is out...
const searching = el._search("winter");
await settle();
const walking = el._searching;

// ...and somebody saves a dashboard, which is what fires the refresh
// this panel listens for.
const refreshing = el._refreshQuietly();
await settle();
reply("dashboards", { dashboards: [{ key: "dash", exists: true }] });
await settle();
reply("history", {
  changes: [{ revision: "new", message: "2 moved", versions: [] }],
  next_cursor: null,
});
reply("versions", { versions: [] });
await settle();

// The first walk answers now, against a list that has been replaced
// underneath it. Dropped, and the refresh puts the question again.
reply("search", { changes: [{ revision: "old" }], more: false });
await searching;
await settle();
const asked = sent.filter((t) => t === "search").length;
reply("search", { changes: [{ revision: "deep" }], more: false });
await refreshing;

console.log(JSON.stringify({
  walking,
  asked,
  query: el._query,
  shown: el._shown() && el._shown().map((c) => c.revision),
  note: el._searchNote(),
  rows: el._changes.map((c) => c.revision),
}));
"""


@pytest.fixture(scope="session")
def search_through_refresh(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "search_through_refresh", _SEARCH_THROUGH_REFRESH
    )


def test_a_refresh_during_a_search_asks_the_question_again(search_through_refresh):
    # The search and the change list used to share one claim ticket, so
    # a refresh took the search's away: its answer was dropped - rightly,
    # the list it was worked out against is gone - and nobody started it
    # again. The page then said "Nothing matches." for good over a
    # history that held thirty.
    assert search_through_refresh["walking"] is True
    assert search_through_refresh["asked"] == 2
    assert search_through_refresh["query"] == "winter"
    assert search_through_refresh["rows"] == ["new"]
    assert search_through_refresh["shown"] == ["deep"]
    assert search_through_refresh["note"] == "1 in the whole history."


# -- the simple mode, which is the default one and had no test at all ------

_SIMPLE_MODE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
// Two of them alike on purpose: same title, same state, one commit.
// That is what an installation looks like where a routine makes the
// versions - on the bench a whole screen of rows read the same, and
// only the number and the time told them apart.
el._versions = [
  // Made by a routine, like most versions on an installation that has
  // any - which is what puts "saved automatically" on its line.
  { name: "dash/v1.2.0", title: "Kitchen rebuild", description: "",
    revision: "a", same_as_now: true, timestamp: 1757246400,
    annotated: true, automatic: true },
  { name: "dash/v1.1.0", title: "Kitchen rebuild", description: "",
    revision: "a", same_as_now: true, timestamp: 1757246300,
    annotated: true },
  { name: "dash/v1.0.0", title: "Autumn tidy", description: "",
    revision: "c", same_as_now: false, timestamp: 0, annotated: true },
  // Its commit is below the loaded window, so there is nothing under
  // this one to open - the usual case on a dashboard with hundreds.
  { name: "dash/v0.9.0", title: "Older still",
    description: "first line\\nsecond line",
    revision: "z", same_as_now: false, timestamp: 1757100000,
    annotated: true },
];
// The row somebody has open, remembered across renders the way the
// advanced mode remembers its sections.
el._verOpen = new Set(["dash/v1.0.0"]);
el._changes = [
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.2.0" }],
    timestamp: 1 },
  { revision: "b", message: "2 cards moved", versions: [], timestamp: 2 },
  { revision: "c", message: "3 cards removed",
    versions: [{ name: "dash/v1.0.0" }], timestamp: 3 },
];

const count = (text, needle) => text.split(needle).length - 1;
// The current-state block on its own. Counted over the whole page the
// version rows' own lines get mixed in, and what is asked here is what
// *this* block holds. Cut at the first row rather than at the block's
// own end tag: shut, the block has no end tag to cut at, and the cut
// then ran on into the row below and found its pen, its fold and its
// number - a probe that answered yes about the row it was written to
// exclude.
const box = (text) => text.split("class=\\"vrow\\"")[0];
// Whether the block is rendered open. Asked of two pages, so it is
// named once - the same regex twice four lines apart is the shape that
// drifts.
const boxOpen = (text) => /<details class="standing[^"]*"[^>]*\\sopen/.test(text);
const plain = el._renderMain();
// The same page with the block already open. Its fold rides the
// version's own name now, which is what makes it one fact across both
// modes rather than two lookalike pieces of furniture.
const everything = el._versions;
const opens = el._verOpen;
el._verOpen = new Set(["dash/v1.2.0"]);
const opened = el._renderMain();
el._verOpen = opens;
// Standing on an *older* version's state, which is where somebody
// lands after going back. The newest version is then not the one the
// block names, the rows above it are newer and say something else, and
// folding them together would put the wrong number in the block.
el._versions = everything.map((v) => ({
  ...v,
  same_as_now: v.name === "dash/v1.0.0",
}));
const older = el._renderMain();
el._versions = everything;
// A search that leaves the standing version at the top. The rows are
// the answer to what was typed and the block is a statement about the
// dashboard; folding them together here would make the block's content
// depend on the query.
await el._search("kitchen");
const hunting = el._renderMain();
// The simple mode filters the complete version list and asks nobody,
// so this needs no server at all.
await el._search("autumn");
const filtered = el._renderMain();

console.log(JSON.stringify({
  plain: {
    // The words are the person's own, so their breaks must survive.
    // Matched with the text after the tag: the class alone would also
    // pass for an empty paragraph.
    describedKeepsLineBreaks:
      plain.includes("class=\\"why typed\\">first line\\nsecond line"),
    standing: plain.includes("in the state of v1.2.0"),
    rows: count(plain, "class=\\"vrow\\""),
    twoChanges: plain.includes("The newest 2 changes in this version"),
    oneChange: plain.includes("The newest change in this version"),
    numbers: count(plain, "class=\\"name\\""),
    middle: plain.includes(">v1.1.0<"),
    here: count(plain, "where you are"),
    alike: count(plain, "same state as now"),
    dated: count(plain, "class=\\"made\\""),
    opens: count(plain, "<details class=\\"vrow\\""),
    flat: count(plain, "<div class=\\"vrow\\""),
    remembered: /data-key="dash\\/v1\\.0\\.0"\\s+open/.test(plain),
    shut: /data-key="dash\\/v1\\.2\\.0"\\s+open/.test(plain),
    badge: count(plain, "class=\\"chip now"),
    undo: count(plain, "Undo / Go back"),
    pens: count(plain, "data-retitle="),
    bins: count(plain, "data-remove="),
    named: count(plain, ">v1.2.0<"),
    boxNumber: box(plain).includes(">v1.2.0<"),
    boxTitle: box(plain).includes("Kitchen rebuild"),
    boxDated: box(plain).includes("class=\\"made\\""),
    boxAuto: box(plain).includes("saved automatically"),
    boxPen: box(plain).includes("data-retitle=\\"dash/v1.2.0\\""),
    boxBin: box(plain).includes("data-remove=\\"dash/v1.2.0\\""),
    boxSave: box(plain).includes("data-version=\\"now\\""),
    boxSpan: box(plain).includes("The newest 2 changes in this version"),
    boxSince: box(plain).includes("since the last version"),
    boxHere: box(plain).includes("where you are"),
    keyed: /<details class="standing[^"]*" data-key="dash\\/v1\\.2\\.0"/.test(plain),
    boxShut: boxOpen(plain),
    // The dashboard holds exactly what v1.2.0 holds, and stands on it -
    // GitHub issue #11's case 2. Both the box's own ring and the chip
    // inside it have to say "named", the same fact worn two ways.
    namedBox: /class="standing named"/.test(plain),
    namedChip: box(plain).includes("class=\\"chip now named\\""),
  },
  opened: {
    boxOpen: boxOpen(opened),
  },
  older: {
    standing: older.includes("in the state of v1.0.0"),
    rows: count(older, "class=\\"vrow\\""),
    here: count(older, "where you are"),
    // Case 3: clean, but standing on an *older* version - not the top
    // of the list, and not merged into one block with it either. The
    // ring answers the same question regardless: something recorded
    // holds this content, so it is blue.
    namedBox: /class="standing named"/.test(older),
  },
  hunting: {
    standing: hunting.includes("in the state of v1.2.0"),
    rows: count(hunting, "class=\\"vrow\\""),
    named: count(hunting, ">v1.2.0<"),
  },
  filtered: {
    standing: filtered.includes("in the state of v1.2.0"),
    drifted: filtered.includes("has changed since the last version"),
    rows: count(filtered, "class=\\"vrow\\""),
    autumn: filtered.includes("Autumn tidy"),
  },
}));
"""


@pytest.fixture(scope="session")
def simple_mode(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "simple_mode", _SIMPLE_MODE)


def test_the_simple_mode_says_where_the_dashboard_stands(simple_mode):
    # `same_as_now` comes from the server, worked out against every
    # version - including one whose commit is below the loaded window.
    # The sentence is for the case the block cannot say it by itself:
    # standing on an older version's state, with newer ones listed above
    # it. Where the newest version *is* the one being stood on, the
    # block carries that version instead of a sentence about it.
    assert simple_mode["older"]["standing"] is True
    assert simple_mode["older"]["rows"] == 4
    assert simple_mode["plain"]["standing"] is False


def test_the_current_state_rings_blue_wherever_a_version_holds_it(simple_mode):
    # GitHub issue #11: blue used to mean "this is the current state" in
    # this mode and "unclean" in the advanced one - two meanings for one
    # colour. Now it answers one question in both: does anything
    # recorded hold what the dashboard holds right now. Case 2, merged
    # into the top version, and case 3, standing on an older one further
    # down the list, both answer "yes" and both ring blue.
    assert simple_mode["plain"]["namedBox"] is True
    assert simple_mode["plain"]["namedChip"] is True
    assert simple_mode["older"]["namedBox"] is True


def test_the_state_and_the_version_it_holds_are_drawn_once(simple_mode):
    # The block said "the dashboard is in the state of v1.2.0" and the
    # row directly under it said "v1.2.0 - where you are": one version,
    # twice, in two vocabularies. There is nothing to do on that row
    # that the block does not offer, so the two become one and the
    # number is written where the other boxes write it.
    assert simple_mode["plain"]["rows"] == 3
    assert simple_mode["plain"]["named"] == 1
    assert simple_mode["plain"]["boxNumber"] is True
    assert simple_mode["plain"]["boxTitle"] is True
    assert simple_mode["plain"]["boxDated"] is True
    assert simple_mode["plain"]["boxAuto"] is True


def test_the_merged_block_folds_onto_the_versions_own_changes(simple_mode):
    # The version's span, not the block's. Where the two are folded
    # together the changes *since* the version are by definition the
    # ones that did not alter the state - otherwise it would no longer
    # match - so they answer nothing, while the changes the version
    # collected are what somebody came to read.
    assert simple_mode["plain"]["boxSpan"] is True
    assert simple_mode["plain"]["boxSince"] is False


def test_the_merged_block_keeps_what_the_row_could_do(simple_mode):
    # Everything the row offered that the block did not: the pen, the
    # bin. Withholding the pen here would take the newest version - the
    # one most likely to be renamed - out of reach in this mode
    # entirely, against the promise that any version can be renamed.
    assert simple_mode["plain"]["boxPen"] is True
    assert simple_mode["plain"]["boxBin"] is True


def test_the_merged_block_says_where_you_are_only_once(simple_mode):
    # The chip beside "Right now" already says it. "where you are" was
    # the row's way of saying the same thing, and inside one block the
    # two would sit four lines apart saying it twice.
    assert simple_mode["plain"]["boxHere"] is False
    assert simple_mode["plain"]["badge"] == 1


def test_the_merged_block_folds_under_the_versions_own_name(simple_mode):
    # Keyed by the version rather than by the block, because what it
    # holds is that version's changes - the same fact the advanced mode
    # folds under that name, and one fact should not need two keys. It
    # also means the version made by "Save this as a version" is open
    # when the page comes back, since the panel puts a created name into
    # that same set.
    assert simple_mode["plain"]["keyed"] is True
    assert simple_mode["plain"]["boxShut"] is False
    assert simple_mode["opened"]["boxOpen"] is True


def test_a_search_leaves_the_block_and_the_rows_apart(simple_mode):
    # Two subjects, and merging them would give the block a content that
    # depends on what somebody typed. The search matches both "Kitchen
    # rebuild" versions, so the standing one is the top row - which is
    # the whole condition for merging, minus the search.
    assert simple_mode["hunting"]["rows"] == 2
    assert simple_mode["hunting"]["standing"] is True
    assert simple_mode["hunting"]["named"] == 1


def test_every_row_carries_the_number_it_is_known_by(simple_mode):
    # The mark that is unique and ordered whatever anybody called the
    # version. Left out, this mode showed three rows reading "Kitchen
    # rebuild" with nothing to choose between them - which is what an
    # installation with automatic versions actually looks like.
    assert simple_mode["plain"]["numbers"] == 4
    assert simple_mode["plain"]["middle"] is True


def test_a_version_is_dated_where_the_date_is_known(simple_mode):
    # The second mark. A tag made by hand has no time of its own, and
    # then the row says nothing rather than showing a date of 1970 -
    # this is a list people read down, and one wrong date in it puts
    # every other one in doubt.
    assert simple_mode["plain"]["dated"] == 3


def test_only_one_row_is_where_you_are(simple_mode):
    # Three versions can hold what the dashboard holds; you still stand
    # in one place. Saying it on each of them was the whole confusion of
    # this mode - a screen on which the answer to "where am I" appeared
    # six times. The others say what is true of them: they hold the same
    # state. No button there, because going back would write nothing.
    #
    # Read off the drifted page, because on the plain one that row is
    # inside the current-state block and its chip says it instead.
    assert simple_mode["older"]["here"] == 1
    assert simple_mode["plain"]["here"] == 0
    assert simple_mode["plain"]["alike"] == 1


def test_a_row_with_nothing_under_it_does_not_pretend_to_open(simple_mode):
    # The whole row is the way in to its changes, so it may only look
    # like one where there are changes to show. A version whose commit
    # is below the loaded window has none - which on a dashboard with
    # hundreds is most of them - and stays a plain row.
    assert simple_mode["plain"]["opens"] == 2
    assert simple_mode["plain"]["flat"] == 1


def test_an_opened_row_survives_a_render(simple_mode):
    # The lesson the advanced mode's sections paid for: a render builds
    # new <details>, so native state alone shuts the row somebody is
    # working in. Here it would shut on the way to the confirm dialog -
    # _guard fetches the preview, which renders, and the row the button
    # was clicked in folds up under the hand that clicked it.
    assert simple_mode["plain"]["remembered"] is True
    assert simple_mode["plain"]["shut"] is False


def test_a_search_does_not_change_what_is_said_about_the_dashboard(simple_mode):
    # Two subjects on one page. The rows answer what was typed; the
    # sentence at the top is about the dashboard, and typing says
    # nothing about that. Handed only the filtered list, the page
    # flipped to "The dashboard has changed since the last version was
    # saved." the moment a search removed the version it is standing on.
    assert simple_mode["filtered"]["rows"] == 1
    assert simple_mode["filtered"]["autumn"] is True
    assert simple_mode["filtered"]["standing"] is True
    assert simple_mode["filtered"]["drifted"] is False


def test_the_fold_counts_only_what_it_can_show(simple_mode):
    # The fold holds the loaded changes of that version, cut at the
    # older end by whatever the window reaches. "2 changes in this
    # version" was flatly wrong for a version spanning a hundred, and
    # this mode has no "load older" that could ever make it right.
    assert simple_mode["plain"]["twoChanges"] is True
    assert simple_mode["plain"]["oneChange"] is True


def test_a_description_keeps_its_line_breaks_in_the_simple_mode(simple_mode):
    assert simple_mode["plain"]["describedKeepsLineBreaks"] is True


def test_every_version_offers_a_way_to_rename_itself(simple_mode):
    # Every one of the four, including the one whose commit is below the
    # window and the one somebody is standing in - which is drawn inside
    # the current-state block rather than as a row. Renaming touches a
    # tag's wording and nothing else, so none of the reasons a row
    # withholds its *button* - it holds the live state, it is where you
    # are - has any bearing on this one.
    assert simple_mode["plain"]["pens"] == 4


def test_every_version_in_the_simple_mode_offers_a_way_to_remove_itself(
    simple_mode,
):
    # The mode a fresh panel opens in, and the one `look_at_panel.py`
    # never reads - it only checks the advanced head. Without this, the
    # bin could be deleted from `simple.js` and nothing here would
    # notice.
    assert simple_mode["plain"]["bins"] == 4


def test_the_current_state_carries_the_badge_the_other_mode_carries(simple_mode):
    # One chip, and the advanced mode's chip word for word. What it
    # labels here is the box and not a recorded row, which is why it
    # needs no proof: "right now" is the live state by definition.
    assert simple_mode["plain"]["badge"] == 1


def test_no_way_back_is_offered_from_a_state_that_is_a_version(simple_mode):
    # The dashboard holds v1.2.0's state, so there is nothing to undo.
    # Offering it would open the confirm dialog on an empty diff with a
    # live Apply - the same reason the rows leave their button out.
    assert simple_mode["plain"]["undo"] == 0


# -- the current-state block, once the dashboard has drifted from every ----
# -- version: the badge, the way back, and the changes folded under it -----

_SIMPLE_NOW = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
// Nothing the dashboard holds is any version's state: somebody has been
// editing since the last one was saved. That is the case the
// current-state block exists for, and the only one offering a way back.
el._versions = [
  { name: "dash/v1.2.0", title: "Kitchen rebuild", description: "",
    revision: "c", same_as_now: false, timestamp: 1757246400 },
  { name: "dash/v1.0.0", title: "Autumn tidy", description: "",
    revision: "e", same_as_now: false, timestamp: 1757100000 },
];
// The box's fold, remembered in the one set that remembers folds in
// the main area. Not a second store beside it: the box carries a
// version's own name where the two are drawn as one, and a fact that
// changed shelves depending on the data was a fact in two places.
// "now" cannot collide with a version, which always carries a slash.
el._verOpen = new Set(["now"]);
const since = [
  { revision: "a", message: "1 card added", versions: [], timestamp: 1 },
  { revision: "b", message: "2 cards moved", versions: [], timestamp: 2 },
];
const marked = { revision: "c", message: "3 cards removed",
                 versions: [{ name: "dash/v1.2.0" }], timestamp: 3 };

const count = (text, needle) => text.split(needle).length - 1;
// Inside the current-state block and nothing else. Counted over the
// whole page, the lines of the version row below get mixed in - and the
// question here is what *this* block folded.
const inside = (text) =>
  text.split("<details class=\\"standing\\"")[1]?.split("</details>")[0] || "";

// The version bounding the changes sits in the window, so the count is
// the whole truth.
el._changes = since.concat([marked]);
const drifted = el._renderMain();

// It does not, so the count is whatever the window reached - and says so.
el._changes = since;
const cut = el._renderMain();

// Nothing recorded since the last version, and yet the dashboard holds
// something else: a change made at Home Assistant's back. Nothing to
// fold, and the way back is the one thing that matters.
el._changes = [marked];
const behind = el._renderMain();

console.log(JSON.stringify({
  drifted: {
    opens: count(drifted, "<details class=\\"standing\\""),
    flat: count(drifted, "<div class=\\"standing\\""),
    exact: drifted.includes("The 2 changes since the last version"),
    steps: count(inside(drifted), "class=\\"step\\""),
    ownStep: inside(drifted).includes("3 cards removed"),
    badge: count(drifted, "class=\\"chip now\\""),
    undo: drifted.includes(">Undo / Go back to v1.2.0<"),
    target: /data-state="dash\\/v1\\.2\\.0"[^>]*>Undo/.test(drifted),
    remembered: /data-key="now"\\s+open/.test(drifted),
    // Case 1, GitHub issue #11: nothing recorded holds this content, so
    // neither the box nor its chip may carry the "named" modifier that
    // turns the ring blue.
    unnamedBox: !drifted.includes("class=\\"standing named\\""),
    unnamedChip: !drifted.includes("class=\\"chip now named\\""),
  },
  cut: {
    hedged: cut.includes("The newest 2 changes since the last version"),
    exact: cut.includes("The 2 changes since the last version"),
    undo: cut.includes(">Undo / Go back to v1.2.0<"),
  },
  behind: {
    opens: count(behind, "<details class=\\"standing\\""),
    flat: count(behind, "<div class=\\"standing\\""),
    undo: behind.includes(">Undo / Go back to v1.2.0<"),
  },
}));
"""


@pytest.fixture(scope="session")
def simple_now(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "simple_now", _SIMPLE_NOW)


def test_the_current_state_offers_one_way_back_to_the_last_version(simple_now):
    # The whole point of the button: one press, and everything since the
    # last saved state is off the dashboard. It is the version rows'
    # "Go back to this" aimed at the top row, so it goes through
    # `restore_state` and shows its diff first like everything else.
    assert simple_now["drifted"]["undo"] is True
    assert simple_now["drifted"]["target"] is True
    assert simple_now["behind"]["undo"] is True
    assert simple_now["cut"]["undo"] is True


def test_the_current_state_rings_orange_where_nothing_holds_it(simple_now):
    # GitHub issue #11, case 1: unsaved changes, no matching version -
    # the ring and its chip stay unnamed, which is what turns them
    # orange in the stylesheet.
    assert simple_now["drifted"]["unnamedBox"] is True
    assert simple_now["drifted"]["unnamedChip"] is True


def test_the_current_state_opens_onto_the_changes_it_holds(simple_now):
    # Two changes since v1.2.0, and the third is the version's own - it
    # belongs to the row below, not in here.
    assert simple_now["drifted"]["opens"] == 1
    assert simple_now["drifted"]["flat"] == 0
    assert simple_now["drifted"]["steps"] == 2
    # And not the version's own change: that one is the state v1.2.0
    # marks, so it belongs to the row below rather than to the changes
    # made since it.
    assert simple_now["drifted"]["ownStep"] is False


def test_the_current_state_counts_exactly_where_it_can(simple_now):
    # The version bounding the fold is in the window, so nothing is cut
    # at the older end and the count needs no hedge. This is the one
    # place in this mode that can say so - a version row never knows
    # where its own span ends.
    assert simple_now["drifted"]["exact"] is True
    assert simple_now["cut"]["exact"] is False
    assert simple_now["cut"]["hedged"] is True


def test_the_current_state_does_not_open_onto_nothing(simple_now):
    # Same rule as the version rows: a fold with nothing behind it is a
    # promise broken as soon as it is taken up. Here it happens when the
    # dashboard was changed at Home Assistant's back - no change was
    # recorded since the version, and yet the state differs.
    assert simple_now["behind"]["opens"] == 0
    assert simple_now["behind"]["flat"] == 1


def test_the_opened_current_state_survives_a_render(simple_now):
    # The lesson the version rows paid for, and this block needs it
    # more: its own button re-renders the page on the way to the confirm
    # dialog, so without this the box folds up under the hand that
    # clicked it.
    assert simple_now["drifted"]["remembered"] is True


def test_the_drifted_current_state_still_carries_the_badge(simple_now):
    assert simple_now["drifted"]["badge"] == 1



_SIMPLE_SAVE_BUTTON = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
const marked = { revision: "c", message: "3 cards removed",
                 versions: [{ name: "dash/v1.2.0" }], timestamp: 3 };
const since = { revision: "a", message: "1 card added", versions: [], same_as_now: true,
                timestamp: 4 };
const version = (name, same, revision) => ({
  name, title: name, description: "", revision, same_as_now: same, timestamp: 1,
});

// Settled, standing on the newest version: no button.
el._versions = [version("dash/v1.2.0", true, "c")];
el._changes = [marked];
const settledOnNewest = el._renderMain();

// Settled, standing on an OLDER version's state (what going back leaves):
// newer versions are drawn above it, the block is not merged - and still
// settled, so still no button.
el._versions = [version("dash/v1.2.0", false, "c"), version("dash/v1.0.0", true, "e")];
el._changes = [since, marked];
const settledOnOlder = el._renderMain();

// Unsettled: nothing holds the state. The button stays, plain wording.
el._versions = [version("dash/v1.2.0", false, "c")];
el._changes = [since, marked];
const unsettled = el._renderMain();

// No version at all: the button is the only way to make the first one.
el._versions = [];
el._changes = [since];
const none = el._renderMain();

console.log(JSON.stringify({
  settledOnNewest: { button: settledOnNewest.includes('data-now') },
  settledOnOlder: { button: settledOnOlder.includes('data-now') },
  unsettled: {
    button: unsettled.includes('data-now'),
    plain: unsettled.includes(">Save this as a version<"),
    noAnother: !unsettled.includes("another version"),
  },
  none: {
    button: none.includes('data-now'),
    plain: none.includes(">Save this as a version<"),
  },
}));
"""


@pytest.fixture(scope="session")
def simple_save_button(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "simple_save_button", _SIMPLE_SAVE_BUTTON)


def test_a_settled_simple_box_offers_no_save_button(simple_save_button):
    # Issue #50. The box already names the version that holds this state;
    # a button that saves it again is an offer that has to be walked back
    # in a dialog. The way to a second version is the advanced mode.
    assert simple_save_button["settledOnNewest"]["button"] is False


def test_a_simple_box_standing_on_an_older_versions_state_offers_no_save_button(
    simple_save_button,
):
    assert simple_save_button["settledOnOlder"]["button"] is False


def test_an_unsettled_simple_box_keeps_the_plain_save_button(simple_save_button):
    assert simple_save_button["unsettled"]["button"] is True
    assert simple_save_button["unsettled"]["plain"] is True
    assert simple_save_button["unsettled"]["noAnother"] is True


def test_the_simple_mode_without_versions_still_offers_the_first_one(
    simple_save_button,
):
    assert simple_save_button["none"]["button"] is True
    assert simple_save_button["none"]["plain"] is True


# -- rows.js, the other half with no behavioural test ----------------------

_RETITLE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
// The complete list from the server, which is what this reads. Neither
// version's commit is in `_changes` below - the ordinary case on a
// dashboard with more versions than a window holds, and the one a
// lookup through the loaded marks would get wrong.
el._versions = [
  { name: "dash/v1.0.0", title: "Autumn tidy", description: "the old note",
    revision: "a", automatic: false },
  { name: "dash/v1.1.0", title: "7 September 2026", description: "",
    revision: "b", automatic: true },
];
el._changes = [{ revision: "z", message: "1 card added", versions: [] }];

const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  return Promise.resolve({ applied: true });
};
// The reload is the sibling flows' and is measured with them; what
// matters here is that this flow reaches it at all.
let reloaded = 0;
el._reloadAfterWrite = () => {
  reloaded += 1;
  return Promise.resolve(null);
};
el.shadowRoot = node();
const box = el.shadowRoot.querySelector("dialog.retitle");
const which = box.querySelector("[data-which]");
const title = box.querySelector("input.title");
const desc = box.querySelector("textarea.desc");

// A version somebody made: both fields arrive prefilled.
const editing = el._retitleVersion("dash/v1.0.0");
await settle();
const opened = {
  open: box.open,
  title: title.value,
  desc: desc.value,
  which: which.textContent,
};
title.value = "Before the rework";
desc.value = "handed over to the tenant";
box.close("save");
await editing;
const wrote = sent.map((call) => ({ type: call.type, ...call.extra }));

// One a routine made. The dialog promises the badge survives, which is
// the one thing about the version it changes nothing about.
sent.length = 0;
const automatic = el._retitleVersion("dash/v1.1.0");
await settle();
const badge = which.textContent;
const prefilled = title.value;
box.close("cancel");
await automatic;
const afterCancel = sent.length;

// A name that is not in the list opens nothing. Same shape as the
// lookup miss in `_describe`: the dialog never showing is the tell.
box.open = false;
await el._retitleVersion("dash/v9.9.9");
const missing = box.open;

console.log(JSON.stringify({
  opened, wrote, badge, prefilled, afterCancel, missing, reloaded,
}));
"""


@pytest.fixture(scope="session")
def retitling(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "retitling", _RETITLE)


def test_the_two_fields_arrive_carrying_what_the_version_says(retitling):
    # Prefilled, because this is a correction far more often than a
    # rewrite - and an empty title field would be a trap: a version
    # cannot be left without one, so somebody who only wanted to add a
    # note would have to retype the name to get past the refusal.
    assert retitling["opened"]["open"] is True
    assert retitling["opened"]["title"] == "Autumn tidy"
    assert retitling["opened"]["desc"] == "the old note"


def test_the_dialog_names_the_version_it_is_about(retitling):
    # Two rows of the simple mode can carry the same title - that is
    # what the numbers are for - so "this version" alone leaves
    # somebody checking behind themselves.
    assert retitling["opened"]["which"] == "v1.0.0"


def test_saving_sends_the_dashboard_the_name_and_both_fields(retitling):
    assert retitling["wrote"] == [
        {
            "type": "retitle_version",
            "dashboard": "dash",
            "name": "dash/v1.0.0",
            "title": "Before the rework",
            "description": "handed over to the tenant",
        }
    ]
    # And ends on the reload, or the row on the screen would go on
    # showing the title that was just replaced.
    assert retitling["reloaded"] == 1


def test_renaming_an_automatic_version_promises_the_badge_survives(retitling):
    # It does survive - `async_retitle_version` puts the marker back -
    # and the badge is the one thing next to the words that this dialog
    # visibly rewrites without touching. Said, rather than left to be
    # discovered by whoever wonders where it went.
    assert retitling["badge"] == (
        "v1.1.0 — it stays marked as saved automatically."
    )
    assert retitling["prefilled"] == "7 September 2026"


def test_a_dialog_dismissed_without_saving_writes_nothing(retitling):
    assert retitling["afterCancel"] == 0


def test_a_version_that_is_not_in_the_list_opens_nothing(retitling):
    assert retitling["missing"] is False


# -- the shared description field grows with what is typed into it ---------


def test_the_shared_description_field_is_really_a_textarea(tmp_path_factory):
    # The mock's querySelector answers any selector with a phantom node
    # regardless of what dialogs.js contains - this reads the real
    # markup instead, the same way Aufgabe 2's toggle-pair test does.
    html = _dialogs_html(tmp_path_factory)
    assert '<textarea class="text desc"' in html
    assert 'maxlength="500"' not in html
    assert '<input class="text desc"' not in html


_CREATE_GROWS = """
const changes = [{ revision: "c", message: "3rd card added", versions: [] }];
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = changes;
el.shadowRoot = node();
el._reloadAfterWrite = async () => null;
el._call = (type) =>
  type === "next_versions"
    ? Promise.resolve({ candidates: { patch: "dash/v1.0.1" } })
    : Promise.resolve({ created: "dash/v1.0.1" });

const versioning = el._createVersion("c");
await settle();
const dialog = el.shadowRoot.querySelector("dialog.version");
const description = dialog.querySelector("textarea.desc");
description.scrollHeight = 84;
description.value = "A longer note than the one line the field starts at.";
description._on.input();
const grownHeight = description.style.height;
dialog.close("create");
await versioning;
console.log(JSON.stringify({ grownHeight }));
"""


@pytest.fixture(scope="session")
def create_grows(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "create_grows", _CREATE_GROWS)


def test_the_create_dialogs_description_grows_with_its_content(create_grows):
    assert create_grows["grownHeight"] == "84px"


_RETITLE_GROWS = """
const versions = [
  { name: "dash/v1.0.0", title: "Autumn tidy", description: "the old note",
    revision: "a", automatic: false },
];
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._versions = versions;
el.shadowRoot = node();
el._reloadAfterWrite = async () => null;
el._call = () => Promise.resolve({ applied: true });

const editing = el._retitleVersion("dash/v1.0.0");
await settle();
const dialog = el.shadowRoot.querySelector("dialog.retitle");
const description = dialog.querySelector("textarea.desc");
description.scrollHeight = 96;
description.value = "the old note, now with a good deal more to it";
description._on.input();
const grownHeight = description.style.height;
dialog.close("save");
await editing;
console.log(JSON.stringify({ grownHeight }));
"""


@pytest.fixture(scope="session")
def retitle_grows(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "retitle_grows", _RETITLE_GROWS)


def test_the_retitle_dialogs_description_also_grows_with_its_content(retitle_grows):
    # The two dialogs share one description field by design (see the
    # comment over VERSION_FIELDS in dialogs.js) - wiring the fix into
    # only one of them would be exactly the drift that comment warns
    # about.
    assert retitle_grows["grownHeight"] == "96px"


_RETITLE_GROWS_ON_OPEN = """
const versions = [
  { name: "dash/v1.0.0", title: "Autumn tidy",
    description: "A note that already spans more than the one line the field starts collapsed to.",
    revision: "a", automatic: false },
];
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._versions = versions;
el.shadowRoot = node();
el._reloadAfterWrite = async () => null;
el._call = () => Promise.resolve({ applied: true });

const dialog = el.shadowRoot.querySelector("dialog.retitle");
const description = dialog.querySelector("textarea.desc");
// A closed <dialog> is not laid out in a real browser, so scrollHeight
// answers 0 until showModal() actually renders it. The stand-in cannot
// compute a real scrollHeight on its own, so this fakes the one fact
// that matters: it only becomes the real content height once
// showModal() has run - exactly the ordering growTextarea must match.
description.scrollHeight = 0;
const realShowModal = dialog.showModal.bind(dialog);
dialog.showModal = () => {
  realShowModal();
  description.scrollHeight = 130;
};

const editing = el._retitleVersion("dash/v1.0.0");
await settle();
const heightOnOpen = description.style.height;
dialog.close("save");
await editing;
console.log(JSON.stringify({ heightOnOpen }));
"""


@pytest.fixture(scope="session")
def retitle_grows_on_open(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "retitle_grows_on_open", _RETITLE_GROWS_ON_OPEN
    )


def test_a_prefilled_multiline_description_grows_the_moment_the_dialog_opens(
    retitle_grows_on_open,
):
    # growTextarea must run after dialog.showModal(), not before - a
    # closed <dialog> answers 0 for scrollHeight in a real browser, and
    # calling it too early would grow the field to fit nothing at all,
    # leaving a long prefilled description clipped until the first
    # keystroke recalculated it.
    assert retitle_grows_on_open["heightOnOpen"] == "130px"


_ROWS = """
const rows = await import(new URL("./panel/rows.js", %(url)s).href);
const annotated = { name: "dash/v1.0.0", title: "First", annotated: true };
const byHand = { name: "dash/v2.0.0", title: "", annotated: false };

// A version marks a state, so it heads the section running from its own
// change downwards to the next version below. Everything above the
// topmost version is not in a version yet.
const cut = rows.sections([
  { revision: "a", versions: [] },
  { revision: "b", versions: [{ name: "dash/v1.0.0", title: "One" }] },
  { revision: "c", versions: [] },
]);

const head = (here, top, extra = {}) =>
  rows.versionHead({
    version: { name: "dash/v1.0.0", title: "One", annotated: true },
    here,
    top,
    count: 2,
    ...extra,
  });
const headCompare = (here, top) =>
  rows.versionHead({
    version: { name: "dash/v1.0.0", title: "One", annotated: true },
    here,
    top,
    count: 2,
    compareMode: true,
  });
const crownedHead = rows.versionHead({
  version: { name: "dash/v1.0.0", title: "One", annotated: true },
  here: true,
  top: 0,
  count: 2,
  crowned: true,
});

// Two versions on one state: each gets a head of its own - stacked,
// not folded into one head naming both - so both need their own way
// to be renamed. The panel builds one of these per name in a
// section's `versions`, all opening onto the same rows.
const stackedFirst = rows.versionHead({
  version: { name: "dash/v1.0.0", title: "One", annotated: true },
  here: false,
  top: 2,
  count: 2,
});
const stackedSecond = rows.versionHead({
  version: { name: "dash/v1.1.0", title: "Also one", annotated: true },
  here: false,
  top: 2,
  count: 2,
});
const stacked = stackedFirst + stackedSecond;

const auto = rows.versionHead({
  version: { name: "dash/v1.0.0", title: "One", automatic: true },
  here: false,
  top: 2,
  count: 1,
});
const described = rows.versionHead({
  version: { name: "dash/v1.0.0", title: "One", description: "Why it was made" },
  here: false,
  top: 2,
  count: 1,
});
const undescribed = rows.versionHead({
  version: { name: "dash/v1.0.0", title: "One" },
  here: false,
  top: 2,
  count: 1,
});

const row = (change, extra) =>
  rows.renderRow({ change, ...extra });
const CHANGE = { revision: "abcdef012345", message: "2 cards moved",
                 timestamp: 1, same_as_now: true };

console.log(JSON.stringify({
  sections: cut.map((s) => ({
    named: s.versions ? s.versions[0].name : null,
    rows: s.rows,
  })),
  // "current state" is said once now, by the right-now element alone -
  // a version's own head says "same state as now" whether it is the
  // newest entry (top 0) or one further down (top 2).
  sameStateOnTop: head(true, 0).includes("same state as now"),
  noCurrentStateOnTop: head(true, 0).includes("current state"),
  sameState: head(true, 2).includes("same state as now"),
  wayBack: head(false, 2).includes("Back to this version"),
  noWayBackWhereYouAre: head(true, 0).includes("Back to this version"),
  // GitHub issue #34: a direct route into the compare dialog, without
  // turning compare mode on and without scrolling past however many
  // unversioned changes sit between this version and the top of the
  // list - suppressed under the same `here` condition the way back
  // already is, since a version already known to hold today's content
  // would only ever open on "No difference".
  compareFromOffered: head(false, 2).includes('data-compare-from-version="dash/v1.0.0"'),
  compareFromCarriesTheLabel: head(false, 2).includes('data-compare-from-label="One"'),
  noCompareFromWhereYouAre: head(true, 2).includes("data-compare-from-version"),
  noCompareFromWhereCrowned: crownedHead.includes("data-compare-from-version"),
  // GitHub issue #34, found in review: the button has no reachable way
  // to compare against a dashboard Home Assistant does not currently
  // have - the jump would only pick a "current state" that does not
  // exist, the same reason the refused-undo jump already guards itself
  // this way.
  noCompareFromOnADeletedDashboard: head(false, 2, { exists: false })
    .includes("data-compare-from-version"),
  names: [
    rows.someNames(["v1.0.0"]),
    rows.someNames(["v1.0.0", "v1.1.0"]),
    rows.someNames(["v1.0.0", "v1.1.0", "v1.2.0"]),
  ],
  newestChip: row(CHANGE, { newest: true }).includes("current state"),
  lowerChip: row(CHANGE, { newest: false }).includes("same state as now"),
  // GitHub issue #11: the crowned row's own chip has to agree with the
  // ring drawn around its card - orange where nothing recorded holds
  // this content, blue the moment a version does.
  nowChipUnnamed: row(CHANGE, { newest: true }).includes('class="chip now"'),
  nowChipNamed: row(CHANGE, { newest: true, matching: ["v1.0.0"] })
    .includes('class="chip now named"'),
  spokenFor: row(CHANGE, { newest: true, spokenFor: true })
    .includes("current state"),
  // A version sitting on the newest change is known-current for
  // compare mode even though nothing here calls it a "chip" - the
  // version head states it in plain text instead (`crowned` above).
  headNowWhereCrowned: headCompare(true, 0).includes('data-compare-now="1"'),
  // Further down, `here` still means "this is where this version's
  // state sits", but not on the newest change - "same state as now",
  // never "current state" - so it must not carry the flag either.
  headNowFurtherDown: headCompare(true, 2).includes('data-compare-now="1"'),
  headNowWhereNotHere: headCompare(false, 0).includes('data-compare-now="1"'),
  // `spokenFor` mutes only the chip's *text* - the checkbox underneath
  // a crowned version head is still the newest, still same_as_now, and
  // compare mode has to know that regardless of what the row says.
  rowNowWhenCrowned: row(CHANGE, { newest: true, compareMode: true, spokenFor: true })
    .includes('data-compare-now="1"'),
  rowNowWhenNotSameAsNow: row({ ...CHANGE, same_as_now: false }, { newest: true, compareMode: true })
    .includes('data-compare-now="1"'),
  // Byte-identical further down without being where you are (moved a
  // card back and forth) is not "now" for compare mode either - the
  // same distinction `lowerChip` above already draws.
  rowNowWhenNotNewest: row(CHANGE, { newest: false, compareMode: true })
    .includes('data-compare-now="1"'),
  movedOn: row({ ...CHANGE, same_as_now: false }, { newest: true })
    .includes("chip"),
  named: row(CHANGE, { newest: true, matching: ["v1.0.0"] })
    .includes("same state as v1.0.0"),
  pen: head(false, 2).includes('data-retitle="dash/v1.0.0"'),
  stackedPens: (stacked.match(/data-retitle=/g) || []).length,
  stackedBins: (stacked.match(/data-remove=/g) || []).length,
  autoBadge: auto.includes("saved automatically"),
  noAutoBadgeByDefault: head(false, 2).includes("saved automatically"),
  describedShowsIt: described.includes("Why it was made"),
  undescribedShowsNothing: undescribed.includes('class="why typed"'),
  // The class that keeps the typed line breaks, on the paragraph that
  // holds the words (CSS side: test_panel_assets.py).
  describedKeepsLineBreaks: described.includes('class="why typed"'),
  penOnAHandMadeTag: rows.pen({ name: "dash/by-hand", title: "", annotated: false }),
  penOnATitlelessAnnotatedTag: rows.pen({
    name: "dash/odd", title: "", annotated: true,
  }).includes("data-retitle"),
  binOnAnnotated: rows.bin(annotated).includes("data-remove"),
  binOnByHand: rows.bin(byHand).includes("data-remove"),
  binCarriesTheName: rows.bin(annotated).includes('data-remove="dash/v1.0.0"'),
  binIsRevealedLikeThePen: rows.bin(annotated).includes('class="pen bin"'),
}));
"""


@pytest.fixture(scope="session")
def row_parts(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "rows", _ROWS)


def test_the_history_is_cut_into_sections_at_the_versions(row_parts):
    # The first section can be version-less and the later ones cannot -
    # which is why `_renderMain` handles the unbundled case once,
    # outside the loop.
    assert row_parts["sections"] == [
        {"named": None, "rows": [0]},
        {"named": "dash/v1.0.0", "rows": [1, 2]},
    ]


def test_a_section_head_offers_the_way_back_only_where_it_leads_somewhere(
    row_parts,
):
    # Offering it on the state the dashboard already holds opens a
    # dialog reading "No difference." above a live Apply button.
    assert row_parts["wayBack"] is True
    assert row_parts["noWayBackWhereYouAre"] is False
    # One wording wherever it sits: "current state" belongs to the
    # right-now element alone now, so a version's own head says "same
    # state as now" whether it is the newest entry or one further down.
    assert row_parts["sameStateOnTop"] is True
    assert row_parts["noCurrentStateOnTop"] is False
    assert row_parts["sameState"] is True


def test_a_version_offers_a_direct_route_to_compare_with_current_state(row_parts):
    assert row_parts["compareFromOffered"] is True
    assert row_parts["compareFromCarriesTheLabel"] is True
    # Already known to be today's content either way - offering a
    # button that could only ever answer "No difference" is not an
    # offer, the same reasoning "Back to this version" already follows.
    assert row_parts["noCompareFromWhereYouAre"] is False
    assert row_parts["noCompareFromWhereCrowned"] is False
    # Found in review: comparing against a "current state" a deleted
    # dashboard does not have leaves a `null` pick standing in
    # `_compareSelection` with no checkbox left on screen to undo it.
    assert row_parts["noCompareFromOnADeletedDashboard"] is False


def test_a_chip_says_which_kind_of_sameness_it_means(row_parts):
    assert row_parts["newestChip"] is True
    assert row_parts["lowerChip"] is True
    # The head a few pixels above already carries it; twice is noise.
    assert row_parts["spokenFor"] is False
    # And nothing at all where the dashboard has moved on.
    assert row_parts["movedOn"] is False
    assert row_parts["named"] is True


def test_the_now_chip_rings_the_same_colour_as_its_card(row_parts):
    assert row_parts["nowChipUnnamed"] is True
    assert row_parts["nowChipNamed"] is True


def test_compare_mode_marks_a_pick_that_is_known_to_be_current(row_parts):
    # Found from a real installation: a version sitting on the newest
    # change is already known to be "current state" - the panel says so
    # in the version head's own text - but its compare-mode checkbox
    # used to carry only its own revision, with nothing distinguishing
    # it from an arbitrary past pick. `data-compare-now` is that
    # distinction, and it must land on exactly the picks the panel
    # already calls current, in either rendering path (a row, or a
    # version head), and nowhere else.
    assert row_parts["headNowWhereCrowned"] is True
    assert row_parts["headNowFurtherDown"] is False
    assert row_parts["headNowWhereNotHere"] is False
    assert row_parts["rowNowWhenCrowned"] is True
    assert row_parts["rowNowWhenNotSameAsNow"] is False
    assert row_parts["rowNowWhenNotNewest"] is False


def test_every_version_a_head_names_can_be_renamed(row_parts):
    # Two tags on one state get a head each, stacked - not one head
    # naming both - so both need their own way to be renamed.
    assert row_parts["pen"] is True
    assert row_parts["stackedPens"] == 2
    # The bin is offered on every version, unlike the pen, so it needs
    # the same twin assertion to be exercised at all in this shape.
    assert row_parts["stackedBins"] == 2


def test_a_versions_own_badge_and_note_show_in_the_advanced_head_too(row_parts):
    # Both used to be simple-mode-only, which made no sense: an
    # automatic version and a person's own words about a version are
    # facts about the version, not about which mode happens to draw it.
    assert row_parts["autoBadge"] is True
    assert row_parts["noAutoBadgeByDefault"] is False
    assert row_parts["describedShowsIt"] is True
    assert row_parts["undescribedShowsNothing"] is False
    assert row_parts["describedKeepsLineBreaks"] is True


def test_a_version_made_by_hand_gets_no_pen(row_parts):
    # A lightweight tag has no message, so there is nothing to change
    # and the store says so. An offer that can only produce that
    # sentence is not an offer.
    assert row_parts["penOnAHandMadeTag"] == ""


def test_the_pen_asks_the_kind_of_tag_and_not_the_title(row_parts):
    # This used to read "does it have a title", which was reading a fact
    # out of a name - and wrong in both directions. A hand-made
    # *annotated* tag with an empty first line can be renamed, and the
    # FAQ promises that any version can be.
    assert row_parts["penOnATitlelessAnnotatedTag"] is True


def test_a_long_list_of_names_is_cut_and_says_so(row_parts):
    # Measured on the test bench: eighteen versions sat on states equal
    # to the live one, and the chip listed every one of them.
    assert row_parts["names"] == [
        "v1.0.0",
        "v1.0.0 and v1.1.0",
        "v1.0.0 and 2 more",
    ]


# -- the current-state ring answers one question, in both modes -------------
# GitHub issue #11: blue used to mean "current state" in the simple view
# and "unclean" in the advanced one. Now both ask the same question -
# does anything recorded hold what the dashboard holds right now - and
# only the crowned row or version section can ever be asked it at all.

_CURRENT_STATE_COLOUR = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";

// Case 1: unsaved changes, no version holds them.
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [], same_as_now: false, timestamp: 1 },
];
el._versions = [];
el._matching = [];
const unclean = el._renderMain();

// Case 2: the newest change already carries a version, and it is what
// the dashboard holds right now - the version section itself is the
// crowned one. `sections()` reads a change's own `.versions` entries,
// not `el._versions` - the date has to sit there for `versionHead` to
// find it.
el._changes = [
  { revision: "a", message: "1 card added",
    versions: [{ name: "dash/v1.0.0", title: "First", timestamp: 1 }],
    same_as_now: true, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "a" },
];
el._matching = [];
const cleanOnTop = el._renderMain();

// Case 3: nothing recorded since v1.0.0, but the dashboard's content is
// still exactly what it holds - a version further down the list, not
// the newest change, so the ring belongs to the current-state box and
// not to that version's own section.
el._changes = [
  { revision: "b", message: "2 cards moved", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "a" },
];
el._matching = [{ name: "dash/v1.0.0" }];
const cleanOnOlder = el._renderMain();

console.log(JSON.stringify({
  unclean: {
    panel: unclean.includes('class="now-panel"'),
    named: unclean.includes('class="now-panel named"'),
    verNow: unclean.includes('class="ver now"'),
  },
  cleanOnTop: {
    verNow: cleanOnTop.includes('class="ver now"'),
    // The crowned section *is* the right-now element now - its own
    // head carries the "Right now" heading, the blue badge and a
    // date, and there is no second, bodyless element above it saying
    // the same thing again.
    rightNowHeading: cleanOnTop.includes('<p class="heading">Right now'),
    date: cleanOnTop.includes('class="made"'),
    noBanner: !cleanOnTop.includes('class="now-panel'),
    noCountTextAtAll: !cleanOnTop.includes('<span class="count">current state</span>')
      && !cleanOnTop.includes('<span class="count">same state as now</span>'),
  },
  cleanOnOlder: {
    named: cleanOnOlder.includes('class="now-panel named"'),
    verNow: cleanOnOlder.includes('class="ver now"'),
  },
}));
"""


@pytest.fixture(scope="session")
def current_state_colour(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "current_state_colour", _CURRENT_STATE_COLOUR)


def test_the_crowned_row_rings_orange_when_nothing_recorded_holds_it(
    current_state_colour,
):
    assert current_state_colour["unclean"]["panel"] is True
    assert current_state_colour["unclean"]["named"] is False
    assert current_state_colour["unclean"]["verNow"] is False


def test_a_version_section_rings_blue_when_it_is_also_the_current_state(
    current_state_colour,
):
    # Only the first section in the list can start at the newest change
    # at all, so this is the one place a version's own section can also
    # carry the current-state ring.
    assert current_state_colour["cleanOnTop"]["verNow"] is True


def test_a_tagged_clean_front_is_the_right_now_element_itself(
    current_state_colour,
):
    # No second, bodyless element above an otherwise ordinary section:
    # a version that is both the newest thing recorded and what the
    # dashboard holds right now carries the "Right now" heading and a
    # date on its own head, exactly the way the simple mode's merged
    # block draws it - and says neither "current state" nor "same
    # state as now" there, since the heading already says it once.
    assert current_state_colour["cleanOnTop"]["rightNowHeading"] is True
    assert current_state_colour["cleanOnTop"]["date"] is True
    assert current_state_colour["cleanOnTop"]["noBanner"] is True
    assert current_state_colour["cleanOnTop"]["noCountTextAtAll"] is True


def test_the_ring_follows_the_content_not_the_position_in_the_list(
    current_state_colour,
):
    # Standing on an older version's state rings the current-state box
    # blue - the same fact case 2 above marks on a version section
    # instead - and leaves that older version's own section unmarked,
    # since it is not the newest change.
    assert current_state_colour["cleanOnOlder"]["named"] is True
    assert current_state_colour["cleanOnOlder"]["verNow"] is False


# -- the advanced mode's own "right now" box, folded like a version's own --

_ADVANCED_NOW_BOX = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";

// The dashboard has changed since the last version, and nothing a
// version holds is what it holds now. The box has to appear here too,
// not only when the state happens to be named - that is the whole
// point of aligning it with the simple mode. The newest entry is the
// live state; where it is not, see `_SAVE_ONLY_WHAT_IS_RECORDED`.
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "b" },
];
el._matching = [];
const drifted = el._renderMain();

// The rarer shape of the same fact: the newest change is already
// tagged, so there is no unversioned span left to fold a box around -
// and yet the dashboard has drifted since that tag was made. Nothing
// crowned, and nothing to fold behind the sentence either.
el._changes = [
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "a" },
];
el._matching = [];
// Reached through a recording that failed, which the server reports.
el._unrecorded = true;
const behindTag = el._renderMain();

// The front is drifted (nothing recorded is provably current) *and*
// an older version happens to hold the exact same content anyway -
// the either/or a named match always wins, the same choice the simple
// mode's own box makes.
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: false, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "b" },
];
el._matching = [{ name: "dash/v1.0.0" }];
const matched = el._renderMain();

// The crowned newest change, unversioned, sits inside the box - point
// 2: no second "current state" chip on the row itself, and indented
// with the version-style left rule rather than the lighter one.
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "b" },
];
el._matching = [];
el._unrecorded = false;
const cleanBox = el._renderMain();

console.log(JSON.stringify({
  drifted: {
    folds: drifted.includes('<details class="now-panel" data-key="now"'),
    sentence: drifted.includes("The dashboard has changed since v1.0.0"),
    noDivider: !drifted.includes('class="divider"'),
    row: drifted.includes("1 card added"),
    // Section "a" alone: "b" already carries a mark, so sections()
    // starts a new section there and "a" is the only unversioned row.
    count: drifted.includes('<span class="count">1 change</span>'),
    // The two buttons the simple mode's own box offers wherever
    // nothing recorded matches - reused rather than redrawn.
    saveButton: drifted.includes('data-now'),
    undoButton: drifted.includes('data-state="dash/v1.0.0"')
      && drifted.includes("Undo / Go back to v1.0.0"),
  },
  behindTag: {
    div: behindTag.includes('class="now-panel now-head"'),
    sentence: behindTag.includes("The dashboard has changed since v1.0.0"),
    verNow: behindTag.includes('class="ver now"'),
    saveButton: behindTag.includes('data-now'),
  },
  // The either/or the simple mode's own box already draws: a named
  // match wins outright, and there is nothing left to explain about a
  // drift once the dashboard's content is already accounted for
  // somewhere recorded.
  matched: {
    noDrift: !matched.includes("has changed since"),
    matches: matched.includes("the same state as") && matched.includes('title="v1.0.0"'),
    anotherButton: matched.includes("Save this as another version"),
    // No way back is offered onto a state already known to be held
    // somewhere - the same rule a version's own row follows.
    noUndoButton: !matched.includes("Undo / Go back to"),
  },
  cleanBox: {
    innerClass: cleanBox.includes('<div class="now-inner">'),
    noVbody: cleanBox.includes('class="vbody"'),
    // Only one "current state" on the whole page: the heading's own
    // badge. The row inside must not carry a second one.
    chipCount: (cleanBox.match(/class="chip now/g) || []).length,
    // The ring belongs to .now-head; .now-inner (and the cards inside
    // it) must never carry the panel's own class, or the ring would
    // reach into the rows through it.
    innerNotPanel: !cleanBox.includes('class="now-inner now-panel"')
      && !cleanBox.includes('class="now-panel now-inner"'),
  },
}));
"""


@pytest.fixture(scope="session")
def advanced_now_box(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "advanced_now_box", _ADVANCED_NOW_BOX)


def test_the_advanced_mode_gets_its_own_right_now_box_when_drifted(advanced_now_box):
    assert advanced_now_box["drifted"]["folds"] is True
    # Named by the version it drifted from, not a generic "the last
    # version" - and with no separate "Since vX" label needed once the
    # sentence already names it.
    assert advanced_now_box["drifted"]["sentence"] is True
    assert advanced_now_box["drifted"]["noDivider"] is True
    assert advanced_now_box["drifted"]["row"] is True
    assert advanced_now_box["drifted"]["count"] is True


def test_the_drifted_box_offers_the_simple_modes_own_two_buttons(advanced_now_box):
    # Switching modes mid-task should find the same way out in both.
    assert advanced_now_box["drifted"]["saveButton"] is True
    assert advanced_now_box["drifted"]["undoButton"] is True


def test_a_tagged_but_drifted_newest_change_still_says_so(advanced_now_box):
    # Nothing in `cut` can carry this fact - the tag already owns the
    # newest change - so it has to be said outside the section loop,
    # with no rows behind it to fold.
    assert advanced_now_box["behindTag"]["div"] is True
    assert advanced_now_box["behindTag"]["sentence"] is True
    assert advanced_now_box["behindTag"]["verNow"] is False
    # The newest entry carries the tag and is not the live state, so a
    # "save this" would tag that entry rather than what the box says.
    assert advanced_now_box["behindTag"]["saveButton"] is False


def test_a_named_match_wins_over_the_drift_sentence(advanced_now_box):
    # Either/or, the same choice the simple mode's own box makes: a
    # named match already accounts for the content, so there is
    # nothing left to explain about drifting, and nowhere left to
    # offer a way back to - offering the way to a second name instead (#50).
    assert advanced_now_box["matched"]["noDrift"] is True
    assert advanced_now_box["matched"]["matches"] is True
    # The front is not the live state here, so there is no "another
    # version" on offer either: it would land on the front, not on the
    # state the sentence names (see `unrecorded` in `history`).
    assert advanced_now_box["matched"]["anotherButton"] is False
    assert advanced_now_box["matched"]["noUndoButton"] is True


def test_the_boxed_row_carries_no_second_current_state_chip(advanced_now_box):
    # The heading's own badge already says it; a chip on the row inside
    # would say the same fact a second time, a few pixels below it.
    assert advanced_now_box["cleanBox"]["chipCount"] == 1


def test_the_boxed_rows_are_indented_like_a_versions_own(advanced_now_box):
    assert advanced_now_box["cleanBox"]["innerClass"] is True
    assert advanced_now_box["cleanBox"]["noVbody"] is False



_ADVANCED_SAVE_ANOTHER = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
const count = (text, needle) => text.split(needle).length - 1;
const ANOTHER = "Save this as another version";

// Crowned: the newest change carries a version and is what the dashboard
// holds right now - that version's own section is the "Right now" box.
el._changes = [
  { revision: "a", message: "1 card added",
    versions: [{ name: "dash/v1.0.0", title: "First", timestamp: 1 }],
    same_as_now: true, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "a" },
];
el._matching = [];
const crowned = el._renderMain();

// Two versions on the same newest commit: two stacked crowned boxes.
el._changes = [
  { revision: "a", message: "1 card added",
    versions: [
      { name: "dash/v1.0.0", title: "First", timestamp: 1 },
      { name: "dash/v1.0.1", title: "Second", timestamp: 2 },
    ],
    same_as_now: true, timestamp: 2 },
];
el._versions = [
  { name: "dash/v1.0.1", title: "Second", same_as_now: true, revision: "a" },
  { name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "a" },
];
const stacked = el._renderMain();

// Reverted: nothing crowned, an older version holds the same content.
el._changes = [
  { revision: "b", message: "2 cards moved", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "a" },
];
el._matching = [{ name: "dash/v1.0.0" }];
const reverted = el._renderMain();

// Banner behind a tag, named: the newest change carries a version but
// is not what the dashboard holds (a change at Home Assistant's back),
// and an OLDER version holds exactly what the dashboard holds now.
el._changes = [
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.1.0" }],
    same_as_now: false, timestamp: 3 },
  { revision: "b", message: "2 cards moved", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.1.0", title: "Second", same_as_now: false, revision: "a" },
  { name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "b" },
];
el._matching = [{ name: "dash/v1.0.0" }];
el._unrecorded = true;
const namedBanner = el._renderMain();
el._unrecorded = false;

// Unsettled: the wording stays plain, as before.
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._matching = [];
const unsettled = el._renderMain();

// Not yet loaded: no buttons at all, as before.
el._versionsLoaded = false;
const loading = el._renderMain();

console.log(JSON.stringify({
  crowned: { another: count(crowned, ANOTHER), plain: count(crowned, ">Save this as a version<") },
  stacked: { another: count(stacked, ANOTHER), boxes: count(stacked, 'class="ver now"') },
  reverted: {
    another: count(reverted, ANOTHER),
    plain: count(reverted, ">Save this as a version<"),
    noUndo: !reverted.includes("Undo / Go back to"),
  },
  namedBanner: {
    banner: namedBanner.includes('class="now-panel now-head named"'),
    another: count(namedBanner, ANOTHER),
    plain: count(namedBanner, ">Save this as a version<"),
    noUndo: !namedBanner.includes("Undo / Go back to"),
  },
  unsettled: {
    plain: count(unsettled, ">Save this as a version<"),
    another: count(unsettled, ANOTHER),
  },
  loading: { buttons: count(loading, 'data-now') },
}));
"""


@pytest.fixture(scope="session")
def advanced_save_another(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "advanced_save_another", _ADVANCED_SAVE_ANOTHER)


def test_a_crowned_version_box_offers_another_version(advanced_save_another):
    assert advanced_save_another["crowned"]["another"] == 1
    assert advanced_save_another["crowned"]["plain"] == 0


def test_only_the_first_of_several_stacked_boxes_carries_the_button(
    advanced_save_another,
):
    # Two versions on one commit draw two crowned boxes; one button for
    # one state, in the first box.
    assert advanced_save_another["stacked"]["boxes"] == 2
    assert advanced_save_another["stacked"]["another"] == 1


def test_a_reverted_state_offers_another_version_and_no_undo(advanced_save_another):
    assert advanced_save_another["reverted"]["another"] == 1
    assert advanced_save_another["reverted"]["plain"] == 0
    assert advanced_save_another["reverted"]["noUndo"] is True


def test_a_named_banner_behind_a_tag_offers_no_version_and_no_undo(
    advanced_save_another,
):
    # The newest change carries a version but is not the live state, and
    # an older version holds the live content: settled, though drawn as
    # the bodyless banner rather than a crowned section or a folded box.
    # No "another version": the button would tag the newest entry, which
    # is not the state the banner names (see `unrecorded` in `history`).
    assert advanced_save_another["namedBanner"]["banner"] is True
    assert advanced_save_another["namedBanner"]["another"] == 0
    assert advanced_save_another["namedBanner"]["plain"] == 0
    assert advanced_save_another["namedBanner"]["noUndo"] is True


def test_an_unsettled_advanced_box_keeps_the_plain_wording(advanced_save_another):
    assert advanced_save_another["unsettled"]["plain"] == 1
    assert advanced_save_another["unsettled"]["another"] == 0


def test_no_save_button_before_the_versions_have_loaded(advanced_save_another):
    assert advanced_save_another["loading"]["buttons"] == 0


# -- no "save this" while the live state is not recorded --------------------

_SAVE_ONLY_WHAT_IS_RECORDED = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
const SAVE = 'data-now';
const UNDO = "Undo / Go back to ";
const v100 = { name: "dash/v1.0.0", title: "First", revision: "b", timestamp: 1 };
const v110 = { name: "dash/v1.1.0", title: "Second", revision: "a", timestamp: 2 };

// A recording failed: the dashboard holds something no entry holds,
// so the newest entry is not the live state (`same_as_now` false), and
// the server says so (`unrecorded`). The button would tag that newest
// entry - not what the box describes.
const untaggedGap = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: false, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [v100], same_as_now: false, timestamp: 1 },
];
const taggedGap = [
  { revision: "a", message: "1 card added", versions: [v110], same_as_now: false, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [v100], same_as_now: false, timestamp: 1 },
];

el._mode = "advanced";
el._unrecorded = true;

// The banner behind a tag, named: an older version holds the live state.
el._changes = taggedGap;
el._versions = [{ ...v110, same_as_now: false }, { ...v100, same_as_now: true }];
el._matching = [{ name: "dash/v1.0.0" }];
const namedBanner = el._renderMain();

// The banner behind a tag, not named: nothing holds the live state.
el._versions = [{ ...v110, same_as_now: false }, { ...v100, same_as_now: false }];
el._matching = [];
const plainBanner = el._renderMain();

// The untagged front in the same situation - no question would even be
// asked there, the stale entry would simply be tagged.
el._changes = untaggedGap;
el._versions = [{ ...v100, same_as_now: false }];
el._matching = [];
const untaggedFront = el._renderMain();

// The ordinary case the button exists for: the untagged front is live.
el._unrecorded = false;
el._changes = [{ ...untaggedGap[0], same_as_now: true }, untaggedGap[1]];
const recordedFront = el._renderMain();

// The live state cannot be read at all - Home Assistant will not hand
// the configuration out - so nothing is `same_as_now`, and yet nothing
// is missing either: the server reports no gap, and the button stays.
el._changes = untaggedGap;
const unreadable = el._renderMain();

el._mode = "simple";
el._unrecorded = true;

// The simple box over the same gap.
el._changes = untaggedGap;
el._versions = [{ ...v100, same_as_now: false }];
const simpleGap = el._renderMain();

// And with no version yet at all.
el._changes = [untaggedGap[0]];
el._versions = [];
const simpleNoneGap = el._renderMain();

console.log(JSON.stringify({
  namedBanner: { save: namedBanner.includes(SAVE) },
  plainBanner: { save: plainBanner.includes(SAVE), undo: plainBanner.includes(UNDO) },
  untaggedFront: { save: untaggedFront.includes(SAVE), undo: untaggedFront.includes(UNDO) },
  recordedFront: { save: recordedFront.includes(SAVE) },
  unreadable: { save: unreadable.includes(SAVE) },
  simpleGap: { save: simpleGap.includes(SAVE), undo: simpleGap.includes(UNDO) },
  simpleNoneGap: { save: simpleNoneGap.includes(SAVE) },
}));
"""


@pytest.fixture(scope="session")
def save_only_what_is_recorded(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "save_only_what_is_recorded", _SAVE_ONLY_WHAT_IS_RECORDED
    )


def test_no_save_button_on_a_banner_whose_live_state_is_not_recorded(
    save_only_what_is_recorded,
):
    # The button would tag the newest recorded entry, which already
    # carries a version and is not what the dashboard holds - measured
    # against a real instance on 2026-10-01: the box said "same state as
    # v0.0.1", the question "already carries v0.0.2", and the new
    # version landed beside v0.0.2.
    assert save_only_what_is_recorded["namedBanner"]["save"] is False
    assert save_only_what_is_recorded["plainBanner"]["save"] is False


def test_an_unrecorded_untagged_front_offers_no_save_button_either(
    save_only_what_is_recorded,
):
    # The same wrong target, silently: nothing names the stale entry,
    # so no question is asked before it is tagged.
    assert save_only_what_is_recorded["untaggedFront"]["save"] is False


def test_undo_stays_where_the_live_state_is_not_recorded(save_only_what_is_recorded):
    # Undo is a restore, and a restore records the live state first or
    # refuses (decision 23) - it is the one way out that cannot land
    # anywhere wrong.
    assert save_only_what_is_recorded["plainBanner"]["undo"] is True
    assert save_only_what_is_recorded["untaggedFront"]["undo"] is True
    assert save_only_what_is_recorded["simpleGap"]["undo"] is True


def test_a_recorded_front_keeps_its_save_button(save_only_what_is_recorded):
    assert save_only_what_is_recorded["recordedFront"]["save"] is True


def test_an_unreadable_live_state_is_no_gap_and_keeps_the_save_button(
    save_only_what_is_recorded,
):
    # One rule for one fact: the server's `unrecorded`, not `same_as_now`
    # read off the newest row, which is false here for another reason.
    assert save_only_what_is_recorded["unreadable"]["save"] is True


def test_the_simple_mode_offers_no_save_button_over_an_unrecorded_state(
    save_only_what_is_recorded,
):
    assert save_only_what_is_recorded["simpleGap"]["save"] is False
    assert save_only_what_is_recorded["simpleNoneGap"]["save"] is False


# -- saying so, and the button that closes the gap --------------------------

_UNRECORDED_NOTE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
const CHIP = ">not recorded<";
const LINE = "This state is not in the history yet.";
const BUTTON = "data-record-now";
const v100 = { name: "dash/v1.0.0", title: "First", revision: "b", timestamp: 1 };
const gap = [
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.1.0" }],
    same_as_now: false, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [v100], same_as_now: false, timestamp: 1 },
];
const seen = (html) => ({
  chip: html.includes(CHIP), line: html.includes(LINE), button: html.includes(BUTTON),
});
const out = {};

el._changes = gap;
el._versions = [
  { name: "dash/v1.1.0", title: "Second", revision: "a", same_as_now: false },
  { ...v100, same_as_now: true },
];
for (const [mode, matching] of [["advanced", [{ name: "dash/v1.0.0" }]], ["advanced", []]]) {
  el._mode = mode;
  el._matching = matching;
  el._unrecorded = true;
  out[`${mode}${matching.length ? "Named" : "Plain"}`] = seen(el._renderMain());
}
el._mode = "simple";
el._unrecorded = true;
out.simple = seen(el._renderMain());

// The server says nothing is missing: nothing is shown, in either mode.
el._unrecorded = false;
out.simpleRecorded = seen(el._renderMain());
el._mode = "advanced";
out.advancedRecorded = seen(el._renderMain());

// The button: a refusal names the log line, a success says nothing and
// reloads.
const calls = [];
let reloads = 0;
el._refresh = async () => { reloads += 1; };
let reply = { recorded: false };
el._call = (type, extra) => { calls.push({ type, extra }); return Promise.resolve(reply); };
const started = Date.now();
await el._recordNow();
// Nothing left waiting for an announcement: one that comes later is
// somebody else's and needs its own refresh (review of 2026-10-02).
out.failed = { calls: calls.splice(0), error: el._error, reloads, waiting: el._awaiting !== null && el._awaiting !== undefined };
reply = { recorded: true };
await el._recordNow();
out.worked = { calls: calls.splice(0), error: el._error, reloads, waiting: el._awaiting !== null && el._awaiting !== undefined };
// Neither waits out a recorder that never announces - a recording that
// found nothing new to write announces nothing.
out.quick = Date.now() - started < 1000;

// Paging that a forget restarted hands back a fresh first page, whose
// answer about the newest entry replaces the old one.
el._unrecorded = false;
el._cursor = "b";
el._call = () => Promise.resolve({
  changes: gap, restarted: true, unrecorded: true, next_cursor: null, generation: 2,
});
await el._loadOlder();
out.restarted = el._unrecorded;

console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="session")
def unrecorded_note(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "unrecorded_note", _UNRECORDED_NOTE)


@pytest.mark.parametrize("box", ["advancedNamed", "advancedPlain", "simple"])
def test_an_unrecorded_live_state_is_said_and_offered_a_way_in(unrecorded_note, box):
    assert unrecorded_note[box] == {"chip": True, "line": True, "button": True}


@pytest.mark.parametrize("box", ["advancedRecorded", "simpleRecorded"])
def test_nothing_is_said_where_the_server_reports_no_gap(unrecorded_note, box):
    assert unrecorded_note[box] == {"chip": False, "line": False, "button": False}


def test_recording_by_hand_asks_for_the_selected_dashboard(unrecorded_note):
    assert unrecorded_note["failed"]["calls"] == [
        {"type": "record_now", "extra": {"dashboard": "dash"}}
    ]


def test_a_failed_recording_points_at_the_log_line(unrecorded_note):
    # Only here: as long as nothing has failed yet, the log is not news.
    assert "Could not record dashboard dash" in unrecorded_note["failed"]["error"]
    assert unrecorded_note["failed"]["reloads"] == 0


def test_a_successful_recording_says_nothing_and_reloads(unrecorded_note):
    assert unrecorded_note["worked"]["error"] is None
    assert unrecorded_note["worked"]["reloads"] == 1


@pytest.mark.parametrize("outcome", ["failed", "worked"])
def test_recording_by_hand_leaves_nothing_waiting_for_an_announcement(
    unrecorded_note, outcome
):
    # A waiter left armed swallowed the next announcement - an unrelated
    # save got no refresh - and one with nothing announced held the page
    # busy for its whole three-second fallback.
    assert unrecorded_note[outcome]["waiting"] is False
    assert unrecorded_note["quick"] is True


def test_a_restarted_page_brings_its_own_answer_about_the_gap(unrecorded_note):
    assert unrecorded_note["restarted"] is True


# -- the save button names the entry it was drawn for -----------------------

_SAVE_CARRIES_ITS_REVISION = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._unrecorded = false;
// The revision every save button on the page should carry - the one the
// box speaks for - or "" where there is no save button at all.
const target = (html) => {
  const tag = html.match(/<button[^>]*data-now[^>]*>/);
  return tag ? (tag[0].match(/data-version="([^"]*)"/) || [, "?"])[1] : "";
};
const v100 = { name: "dash/v1.0.0", title: "First", timestamp: 1 };
const out = {};

el._mode = "advanced";
// Untagged front, live: "Save this as a version".
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [v100], same_as_now: false, timestamp: 1 },
];
el._versions = [{ ...v100, revision: "b", same_as_now: false }];
el._matching = [];
out.front = target(el._renderMain());
// Reverted: an older version holds the live front - "another version".
el._matching = [{ name: "dash/v1.0.0" }];
out.reverted = target(el._renderMain());
// Crowned: the version sits on the live newest entry.
el._changes = [{ revision: "c", message: "1 card added", versions: [v100],
                 same_as_now: true, timestamp: 2 }];
el._versions = [{ ...v100, revision: "c", same_as_now: true }];
el._matching = [{ name: "dash/v1.0.0" }];
out.crowned = target(el._renderMain());

el._mode = "simple";
el._changes = [
  { revision: "d", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [v100], same_as_now: false, timestamp: 1 },
];
el._versions = [{ ...v100, revision: "b", same_as_now: false }];
out.simple = target(el._renderMain());
el._changes = [{ revision: "e", message: "first", versions: [], same_as_now: true, timestamp: 1 }];
el._versions = [];
out.simpleNone = target(el._renderMain());

console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="session")
def save_carries_its_revision(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "save_carries_its_revision", _SAVE_CARRIES_ITS_REVISION
    )


@pytest.mark.parametrize(
    "box, revision",
    [("front", "a"), ("reverted", "a"), ("crowned", "c"), ("simple", "d"), ("simpleNone", "e")],
)
def test_the_save_button_carries_the_revision_it_was_drawn_for(
    save_carries_its_revision, box, revision
):
    # Found by the review of 2026-10-02 (Astra): `"now"` was turned into
    # `_changes[0]` at the moment of the click, and `_refresh` replaces
    # `_changes` before it draws - with a row open it waits for that
    # row's detail in between. A click on the button for A in that window
    # tagged B. Carrying the revision binds the click to what was drawn.
    assert save_carries_its_revision[box] == revision


# -- each row gets the brand icon's own node-on-a-strand connector ----------

_ROW_CONNECTOR = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";

// A row folded under a version's own bar.
el._changes = [
  { revision: "a", message: "1 card added", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: true, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "a" },
];
el._matching = [];
const inVersion = el._renderMain();

// A row folded under the unversioned "right now" box's own bar.
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: false, timestamp: 2 },
  { revision: "b", message: "2 cards moved", versions: [{ name: "dash/v1.0.0" }],
    same_as_now: false, timestamp: 1 },
];
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "b" },
];
el._matching = [];
const inNowBox = el._renderMain();

// The flat search list has no bar to draw a node against.
el._query = "card added";
const flat = el._renderMain();

console.log(JSON.stringify({
  inVersion: inVersion.includes('<div class="entry">\\n      <div class="card">'),
  inNowBox: inNowBox.includes('<div class="entry">\\n      <div class="card">'),
  flatHasNoEntry: !flat.includes('class="entry"'),
  flatStillHasCard: flat.includes('class="card"'),
}));
"""


@pytest.fixture(scope="session")
def row_connector(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "row_connector", _ROW_CONNECTOR)


def test_a_row_under_a_versions_bar_gets_the_icons_own_connector(row_connector):
    assert row_connector["inVersion"] is True


def test_a_row_in_the_unversioned_right_now_box_gets_it_too(row_connector):
    assert row_connector["inNowBox"] is True


def test_the_flat_search_list_draws_no_node_on_nothing(row_connector):
    assert row_connector["flatHasNoEntry"] is True
    assert row_connector["flatStillHasCard"] is True


# -- the right-now element stays silent while _select's fetch is out -------

_NOW_WHILE_LOADING = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";

// The exact shape _select leaves behind for the one render _guard
// draws before its fetch answers: _versions/_matching already
// cleared, _changes still the previous dashboard's rows. Without the
// flag this reads as "nothing has ever been recorded here".
el._changes = [
  { revision: "a", message: "1 card added", versions: [], same_as_now: true, timestamp: 2 },
];
el._versions = [];
el._matching = [];
el._versionsLoaded = false;
const loading = el._renderMain();

// The same shape, moments later, once the fetch has answered.
el._versions = [
  { name: "dash/v1.0.0", title: "First", same_as_now: false, revision: "z" },
];
el._versionsLoaded = true;
const loaded = el._renderMain();

console.log(JSON.stringify({
  loading: {
    // No chip, no sentence, no buttons - none of them could answer
    // honestly yet - but the box and its row count still show, since
    // those come from `_changes` alone and are not stale.
    noChip: !loading.includes('class="chip now'),
    noSentence: !loading.includes("has changed since"),
    noButtons: !loading.includes('data-now'),
    heading: loading.includes('<p class="heading">Right now'),
    count: loading.includes('<span class="count">1 change</span>'),
    row: loading.includes("1 card added"),
    unnamed: !loading.includes('class="now-panel named"'),
    // The ring itself, not only the chip and sentence: without this
    // class the CSS ring still defaults to orange even with an empty
    // badge, which is the same wrong answer worn silently instead of
    // out loud.
    loadingClass: loading.includes('class="now-panel loading"'),
  },
  loaded: {
    sentence: loaded.includes("The dashboard has changed since v1.0.0"),
    buttons: loaded.includes('data-now'),
    noLoadingClass: !loaded.includes("loading"),
  },
}));
"""


@pytest.fixture(scope="session")
def now_while_loading(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "now_while_loading", _NOW_WHILE_LOADING)


def test_the_right_now_element_says_nothing_while_versions_are_still_loading(
    now_while_loading,
):
    assert now_while_loading["loading"]["noChip"] is True
    assert now_while_loading["loading"]["noSentence"] is True
    assert now_while_loading["loading"]["noButtons"] is True
    assert now_while_loading["loading"]["heading"] is True
    assert now_while_loading["loading"]["count"] is True
    assert now_while_loading["loading"]["row"] is True
    assert now_while_loading["loading"]["unnamed"] is True
    assert now_while_loading["loading"]["loadingClass"] is True


def test_the_right_now_element_speaks_again_once_versions_have_loaded(
    now_while_loading,
):
    assert now_while_loading["loaded"]["sentence"] is True
    assert now_while_loading["loaded"]["buttons"] is True
    assert now_while_loading["loaded"]["noLoadingClass"] is True


# -- the compare toggle sits beside the search field, not below it ---------

_SEARCH_ROW = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._changes = [{ revision: "a", message: "1 card added", versions: [] }];
el._versions = [];

el._mode = "advanced";
const advancedSearch = el._renderSearch();

el._mode = "simple";
const simpleSearch = el._renderSearch();

console.log(JSON.stringify({
  // The button is part of the search row's own markup now, not a
  // second row `_renderMain` used to add beneath it - which is what
  // put the two modes' first elements at different heights on screen.
  toggleInAdvancedSearch: advancedSearch.includes("data-compare-toggle"),
  toggleInSimpleSearch: simpleSearch.includes("data-compare-toggle"),
  noSeparateBar: el._renderMain().includes('class="compare-bar"'),
}));
"""


@pytest.fixture(scope="session")
def search_row(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "search_row", _SEARCH_ROW)


def test_the_compare_toggle_moved_into_the_search_row(search_row):
    assert search_row["toggleInAdvancedSearch"] is True
    assert search_row["noSeparateBar"] is False


def test_the_simple_mode_never_offers_compare_mode(search_row):
    # Compare mode is an advanced-only capability - the simple mode's
    # search row stays exactly as wide as before, with nothing new to
    # make room for.
    assert search_row["toggleInSimpleSearch"] is False


# -- writing from a search result keeps the search --------------------------

_WRITE_KEEPS_SEARCH = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [{ revision: "a", message: "1 card added", versions: [] }];
// A hit four hundred entries below the loaded window, which is the
// ordinary case: anything nearer would have been found without asking.
el._query = "winter";
el._found = [
  { revision: "deep", message: "winter rework", description: "", versions: [] },
];
el.shadowRoot = node();

const sent = [];
const held = [];
el._call = (type, extra) => {
  sent.push(type);
  return new Promise((resolve) => held.push({ type, extra, resolve }));
};
const reply = (type, value) => {
  const at = held.findIndex((c) => c.type === type);
  if (at >= 0) held.splice(at, 1)[0].resolve(value);
};

const box = el.shadowRoot.querySelector("dialog.describe");
const field = box.querySelector("input.text");
field.focus = () => {};
field.select = () => {};

const describing = el._describe("deep");
await settle();
field.value = "the winter rework";
box.close("save");
await settle();
reply("describe", { ok: true });
await settle();

// The reload the flow ends on.
reply("dashboards", { dashboards: [{ key: "dash", exists: true }] });
await settle();
reply("history", {
  changes: [{ revision: "a", message: "1 card added", versions: [] }],
  next_cursor: null,
});
reply("versions", { versions: [] });
await settle();
reply("search", {
  changes: [
    { revision: "deep", message: "winter rework",
      description: "the winter rework", versions: [] },
  ],
  more: false,
});
await describing;

const describeSent = sent.slice();
const afterDescribe = {
  query: el._query,
  shown: el._shown() && el._shown().map((c) => c.revision),
  described: (el._found || []).map((c) => c.description),
};

// The reload at the end of a flow, three times over. `_describe` was
// the only one measured; `_confirm` and `_createVersion` end the same
// way and end it on the same reasoning, so they are put through the
// same run rather than trusted.
const reload = async () => {
  reply("dashboards", { dashboards: [{ key: "dash", exists: true }] });
  await settle();
  reply("history", {
    changes: [{ revision: "a", message: "1 card added", versions: [] }],
    next_cursor: null,
  });
  reply("versions", { versions: [] });
  await settle();
  reply("search", {
    changes: [
      { revision: "deep", message: "winter rework",
        description: "the winter rework", versions: [] },
    ],
    more: false,
  });
  await settle();
};

// The state somebody found is put back, from the search result itself.
el._recorded = () => Promise.resolve();
sent.length = 0;
const confirmBox = el.shadowRoot.querySelector("dialog.confirm");
const restoring = el._restoreState("deep", "Back to this state");
await settle();
reply("restore_state", {
  applied: false,
  preview: "-a\\n+b",
  explanation: { groups: [], note: "one card removed" },
});
await settle();
confirmBox.close("apply");
await settle();
reply("restore_state", { applied: true });
await settle();
await reload();
await restoring;
const afterRestore = {
  wrote: sent.filter((t) => t === "restore_state").length,
  query: el._query,
  shown: el._shown() && el._shown().map((c) => c.revision),
};

// And a version made on the same found row.
sent.length = 0;
const versionBox = el.shadowRoot.querySelector("dialog.version");
const versioning = el._createVersion("deep");
await settle();
reply("next_versions", {
  candidates: { current: "dash/v1.0.0", patch: "dash/v1.0.1",
                minor: "dash/v1.1.0", major: "dash/v2.0.0" },
});
await settle();
versionBox.close("create");
await settle();
reply("create_version", { created: "dash/v1.0.1" });
await settle();
await reload();
await versioning;
const afterVersion = {
  made: sent.filter((t) => t === "create_version").length,
  query: el._query,
  shown: el._shown() && el._shown().map((c) => c.revision),
};

console.log(JSON.stringify({
  sent: describeSent,
  query: afterDescribe.query,
  shown: afterDescribe.shown,
  described: afterDescribe.described,
  afterRestore,
  afterVersion,
}));
"""


@pytest.fixture(scope="session")
def write_keeps_search(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "write_keeps_search", _WRITE_KEEPS_SEARCH)


def test_describing_a_found_row_leaves_the_search_standing(write_keeps_search):
    # These flows used to end on `_select`, which clears the query, the
    # results and the cursor - so writing on a row the server had found
    # dropped whoever wrote it onto the unfiltered first page with an
    # empty box, to type the search again for every further hit.
    assert write_keeps_search["query"] == "winter"
    assert write_keeps_search["shown"] == ["deep"]
    # And the reload asked again, so the row shows what was just written
    # on it rather than the answer from before.
    assert write_keeps_search["sent"] == [
        "describe", "checkup", "dashboards", "history", "versions", "search",
    ]
    assert write_keeps_search["described"] == ["the winter rework"]


def test_a_restore_and_a_version_leave_the_search_standing(write_keeps_search):
    # The other two flows that end on a reload. All three were moved off
    # `_select` for the same reason and only `_describe` was measured -
    # so these two could be moved back with the whole suite staying
    # green, and the search would go on being thrown away by the two
    # actions that cost the most to reach.
    assert write_keeps_search["afterRestore"]["wrote"] == 2  # preview, write
    assert write_keeps_search["afterRestore"]["query"] == "winter"
    assert write_keeps_search["afterRestore"]["shown"] == ["deep"]
    assert write_keeps_search["afterVersion"]["made"] == 1
    assert write_keeps_search["afterVersion"]["query"] == "winter"
    assert write_keeps_search["afterVersion"]["shown"] == ["deep"]


# -- a reload that failed after a write is said out loud --------------------
#
# The flows used to end on `_select`, which runs through `_guard` and
# left a failure in the banner. Moved to a quiet refresh they swallowed
# it, and the line after cleared whatever else stood there: the write
# landed, the page went on showing the state from before it, and nothing
# said why.

_RELOAD_FAILS = """
const el = new Panel();
const drawn = [];
el._render = () => { drawn.push({ busy: el._busy, error: el._error }); };
el._selected = "dash";
el._mode = "advanced";
el._changes = [{ revision: "a", message: "1 card added", versions: [] }];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();

// Everything answers except the first call of the reload.
let busyWhileReloading = null;
el._call = (type, extra) => {
  if (type === "dashboards") {
    busyWhileReloading = el._busy;
    return Promise.reject(new Error("connection lost"));
  }
  if (type === "restore_state")
    return Promise.resolve(
      extra.confirm
        ? { applied: true }
        : { applied: false, preview: "-a\\n+b",
            explanation: { groups: [], note: "one card removed" } },
    );
  if (type === "next_versions")
    return Promise.resolve({ candidates: { patch: "dash/v1.0.1" } });
  if (type === "create_version")
    return Promise.resolve({ created: "dash/v1.0.1" });
  return Promise.resolve({});
};

const confirmBox = el.shadowRoot.querySelector("dialog.confirm");
const restoring = el._restoreState("a", "Back to this state");
await settle();
confirmBox.close("apply");
await restoring;
const afterRestore = { error: el._error, busy: el._busy };
const lastFrame = drawn[drawn.length - 1];

const describeBox = el.shadowRoot.querySelector("dialog.describe");
const describing = el._describe("a");
await settle();
describeBox.close("save");
await describing;
const afterDescribe = el._error;

const versionBox = el.shadowRoot.querySelector("dialog.version");
const versioning = el._createVersion("a");
await settle();
versionBox.close("create");
await versioning;
const afterVersion = el._error;

console.log(JSON.stringify({
  afterRestore, lastFrame, busyWhileReloading, afterDescribe, afterVersion,
}));
"""


@pytest.fixture(scope="session")
def reload_fails(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "reload_fails", _RELOAD_FAILS)


def test_a_reload_that_failed_after_a_write_says_so(reload_fails):
    # Both halves in one sentence: what did happen, and why the page
    # below does not show it. Swallowed, this is the worst outcome this
    # integration knows - a screen that is wrong and quiet about it,
    # with a reload button nothing tells you to press.
    assert reload_fails["afterRestore"]["error"] == (
        "the change was made, but the page could not be reloaded: "
        "connection lost"
    )
    # Every flow that writes, not just the one that was measured.
    assert reload_fails["afterDescribe"] == (
        "the description was saved, but the page could not be reloaded: "
        "connection lost"
    )
    assert reload_fails["afterVersion"] == (
        "the version was made, but the page could not be reloaded: "
        "connection lost"
    )


def test_the_reload_after_a_write_says_it_is_working(reload_fails):
    # `_refresh` draws no "working..." of its own, so the window between
    # Apply and a reloaded page was silent as well as still. And the
    # indicator has to come down again: the last thing drawn is the
    # banner, and it must not be drawn under a spinner that has nothing
    # left to do.
    assert reload_fails["busyWhileReloading"] == 1
    assert reload_fails["afterRestore"]["busy"] == 0
    assert reload_fails["lastFrame"]["busy"] == 0


# -- the caret belongs to the person, not to the render ---------------------
#
# `_render` replaces the search box along with everything else, so a
# keystroke needs its focus put back. It used to be put back on *every*
# render that found a word in the box, which is a different thing: a
# click in the list, or a save announced from elsewhere, pulled the
# caret out of wherever it was and dropped it at the end of the query.
#
# The real `_render` runs here, against a root that answers `dialog[open]`
# honestly - the stand-in otherwise hands out a node for every selector,
# and `_render` would hold every frame back for a dialog nobody opened.

_CARET = """
const rootFor = () => {
  const it = node();
  const base = it.querySelector.bind(it);
  it.querySelector = (selector) =>
    selector === "dialog[open]" ? null : base(selector);
  return it;
};

const el = new Panel();
el.shadowRoot = rootFor();
el._selected = "dash";
el._mode = "advanced";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._changes = [
  { revision: "a", message: "1 card added", timestamp: 1, versions: [] },
];
let searched = 0;
el._search = async () => { searched += 1; };

// The first paint, so that the box exists to be patched.
el._render();
const find = el.shadowRoot.querySelector("input.find");
let focused = 0;
let caret = null;
find.focus = () => { focused += 1; };
find.setSelectionRange = (at) => { caret = at; };

// 1. Two renders nobody typed for, with a word standing in the box.
// Opening a row does exactly this: `_guard` draws on the way in and on
// the way out.
el._query = "winter";
find.value = "winter";
el._render();
el._render();
const afterPlainRenders = { focused, caret };

// 2. Somebody types, in the middle of the word. The box has the focus,
// so the browser fired one, and the caret sits where they are working.
find._on.focus();
find.selectionStart = 3;
find._on.input();
el._render();
const afterTyping = { focused, caret };

// 3. ...and clicks into the list. A render must leave the caret there.
find._on.blur();
el._render();
const afterLeavingTheBox = { focused, caret };

// 4. A keystroke, and then the panel is left. The 400 ms walk over the
// whole history must not run for a page nobody is on.
find._on.focus();
find._on.input();
el.disconnectedCallback();
await new Promise((r) => setTimeout(r, 450));
const searchesAfterLeaving = searched;

// The control: the same keystroke on a panel nobody leaves.
find._on.input();
await new Promise((r) => setTimeout(r, 450));
const searchesAfterWaiting = searched;

console.log(JSON.stringify({
  afterPlainRenders, afterTyping, afterLeavingTheBox,
  searchesAfterLeaving, searchesAfterWaiting,
}));
"""


@pytest.fixture(scope="session")
def caret(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "caret", _CARET)


def test_a_render_alone_does_not_take_the_caret_into_the_search_box(caret):
    # The finding: `if (this._query) find.focus()` ran on every render.
    # Expanding a row renders twice, so a click in the list ended with
    # the caret in the search box.
    assert caret["afterPlainRenders"]["focused"] == 0
    assert caret["afterPlainRenders"]["caret"] is None


def test_the_caret_comes_back_where_the_typing_left_it(caret):
    # Typing still keeps its caret - that is what the focus call is for -
    # and it comes back to the position it was at, not to the end of the
    # line. Correcting a word in the middle is the case that hurt: an
    # event arriving mid-edit jumped the caret to the end.
    assert caret["afterTyping"]["focused"] == 1
    assert caret["afterTyping"]["caret"] == 3


def test_a_render_after_clicking_away_leaves_the_caret_where_it_went(caret):
    # Focus is a fact about the page. Once it has left the box, no
    # render may fetch it back.
    assert caret["afterLeavingTheBox"]["focused"] == 1


def test_leaving_the_panel_cancels_the_keystroke_still_in_flight(caret):
    # Half a second per thousand commits, for a page nobody is on, to
    # write its answer into an element off the screen. The control below
    # is what makes the zero mean something.
    assert caret["searchesAfterLeaving"] == 0
    assert caret["searchesAfterWaiting"] == 1


# -- what a row says about being taken back --------------------------------
#
# A detail that never arrived says so, rather than reporting a refusal
# the panel cannot know about.

_TAKING_BACK = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a", previous: "b" }];
el._explanation = { groups: [{ entries: [
  { kind: "removed", label: "Weather" },
  { kind: "removed", label: "Clock" },
] }] };
el._undo = { available: true, equals_state_before: false };

const row = (adds, message) =>
  el._renderDetail({ revision: "a", previous: "b", adds, message });
// Sentences in this file are written across several lines, indented to
// sit in their template. A test that searched for one as it stands
// would go red the next time somebody reflows a paragraph - a cosmetic
// edit failing a case about meaning.
const flat = (html) => html.replace(/\\s+/g, " ");

// The undo the server said yes to. The control for the two sentences
// below: without it, "does not claim a refusal" would also be true of a
// row that offered nothing at all.
const available = row(false, "2 cards removed");

// The server said no, and why.
el._undo = { available: false, reason: "the state before it is not recorded" };
const refused = row(false, "2 cards removed");
// Nothing was said at all: the request for the detail failed, or it is
// still out.
el._undo = null;
const unknown = row(false, "2 cards removed");

console.log(JSON.stringify({
  available: {
    offers: available.includes("data-undo="),
    saysNothingCannot: !flat(available).includes("cannot be taken back"),
  },
  refused: {
    said: flat(refused).includes("This change cannot be taken back exactly"),
    why: flat(refused).includes("the state before it is not recorded"),
  },
  unknown: {
    claimsRefusal: flat(unknown).includes("cannot be taken back exactly"),
    saysSo: flat(unknown).includes(
      "Whether this change can be taken back is not known"),
    blames: flat(unknown).includes("no reason given"),
  },
}));
"""


@pytest.fixture(scope="session")
def taking_back(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "taking_back", _TAKING_BACK)


def test_an_undo_the_server_allows_is_offered_as_a_button(taking_back):
    # The control that makes the two cases below mean something: a row
    # that rendered nothing at all would also fail to claim a refusal.
    assert taking_back["available"]["offers"] is True
    assert taking_back["available"]["saysNothingCannot"] is True


def test_a_refusal_the_server_explained_is_passed_on_as_it_stands(taking_back):
    # The other control: where there *is* an answer and it is a no, the
    # row still says so, and says why.
    assert taking_back["refused"]["said"] is True
    assert taking_back["refused"]["why"] is True


def test_a_detail_that_never_arrived_is_not_reported_as_a_refusal(taking_back):
    # With `_undo` null the row used to read "This change cannot be
    # taken back exactly: no reason given" - a statement about the
    # history, made out of a failure to reach the server. The banner
    # above carries the real cause.
    assert taking_back["unknown"]["claimsRefusal"] is False
    assert taking_back["unknown"]["blames"] is False
    assert taking_back["unknown"]["saysSo"] is True


# -- progressive expansion and in-card loading states -----------------------

_PROGRESSIVE_EXPAND = """
const el = new Panel();
const rendered = [];
el._render = () => {
  rendered.push({
    open: el._open,
    detailLoading: el._loadingDetail,
    undoLoading: el._loadingUndo,
    explanation: el._explanation ? Boolean(el._explanation) : false,
    undo: el._undo ? el._undo.available : null,
    html: el._open ? el._renderDetail(el._changeAt(el._open)) : "",
  });
};
el._selected = "dash";
el._changes = [
  { revision: "rev1", previous: "rev0", message: "edited card", adds: false },
];

const calls = {};
let undoExtra = null;
el._call = (type, extra) => new Promise((resolve) => {
  calls[type] = resolve;
  if (type === "undo_change") undoExtra = extra;
});

// Start expand
const expandPromise = el._expand("rev1");
await settle();
const frame0 = rendered[rendered.length - 1];

// Fast phase: resolve explain
calls["explain"]({
  groups: [],
  note: "",
  diff: "--- before/dash\\n+++ after/dash\\n@@ -1 +1 @@\\n-old\\n+new\\n",
});
await settle();
const frame1 = rendered[rendered.length - 1];

// User toggles the diff open while undo is still computing
el._diffOpen = true;

// Slow phase: resolve undo_change
calls["undo_change"]({ available: true });
await expandPromise;
await settle();
const frame2 = rendered[rendered.length - 1];

console.log(JSON.stringify({ frame0, frame1, frame2, undoExtra }));
"""


@pytest.fixture(scope="session")
def progressive_expand(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "progressive_expand", _PROGRESSIVE_EXPAND)


def test_expand_shows_incard_loader_without_error_message(progressive_expand):
    frame0 = progressive_expand["frame0"]
    assert frame0["detailLoading"] == "rev1"
    assert "Loading change details" in frame0["html"]
    assert "Whether this change can be taken back is not known" not in frame0["html"]


def test_expand_renders_explanation_while_undo_is_loading(progressive_expand):
    frame1 = progressive_expand["frame1"]
    assert frame1["detailLoading"] is None
    assert frame1["undoLoading"] == "rev1"
    assert "Checking whether this change can be undone" in frame1["html"]
    assert "Whether this change can be taken back is not known" not in frame1["html"]
    assert "data-undo=" not in frame1["html"]


def test_expand_renders_collapsible_technical_diff(progressive_expand):
    frame1 = progressive_expand["frame1"]
    assert 'details class="raw"' in frame1["html"]
    assert "Technical details" in frame1["html"]
    assert '<span class="del">-old</span>' in frame1["html"]
    assert '<span class="add">+new</span>' in frame1["html"]


def test_expand_preserves_diff_open_state_when_undo_resolves(progressive_expand):
    frame2 = progressive_expand["frame2"]
    assert 'details class="raw" open' in frame2["html"]
    assert "Technical details" in frame2["html"]


def test_expand_renders_undo_button_when_undo_resolves(progressive_expand):
    frame2 = progressive_expand["frame2"]
    assert frame2["detailLoading"] is None
    assert frame2["undoLoading"] is None
    assert 'data-undo="rev1"' in frame2["html"]
    assert "Undo this change" in frame2["html"]
    assert "Checking whether this change can be undone" not in frame2["html"]


def test_a_row_opening_does_not_ask_for_a_preview(progressive_expand):
    # The row reads only `available`, `reason` and `equals_state_before`
    # from this answer - `preview` left at its server-side default of
    # false keeps the two YAML dumps for the dialog that may show them,
    # not for every row opened. See operations.py's `async_undo_change`
    # and the companion assertion in the confirm-dialog flow above.
    assert progressive_expand["undoExtra"].get("preview") is not True


# -- the oldest change asks for nothing it cannot show ---------------------

_FIRST_RECORDED_EXPAND = """
const el = new Panel();
const rendered = [];
el._render = () => {
  rendered.push({
    detailLoading: el._loadingDetail,
    undoLoading: el._loadingUndo,
    html: el._open ? el._renderDetail(el._changeAt(el._open)) : "",
  });
};
el._selected = "dash";
// A dashboard's oldest recorded change. store.py answers `previous`
// None for exactly one entry - "the last entry of the walk has nobody
// behind it" - and `_renderDetail` returns before the undo section for
// it, so neither `deleted_since` nor `undo_change` has anywhere to go.
el._changes = [
  { revision: "rev1", previous: null, message: "edited card", adds: false },
];

const asked = [];
const calls = {};
el._call = (type, extra) => new Promise((resolve) => {
  asked.push(type);
  calls[type] = resolve;
});

const expanding = el._expand("rev1");
await settle();

calls["explain"]({ heading: "What this change did", groups: [] });
await expanding;
await settle();
const done = rendered[rendered.length - 1];

console.log(JSON.stringify({ asked, done, undo: el._undo }));
"""


@pytest.fixture(scope="session")
def first_recorded_expand(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "first_recorded_expand", _FIRST_RECORDED_EXPAND
    )


def test_the_oldest_change_says_there_is_nothing_before_it(first_recorded_expand):
    done = first_recorded_expand["done"]
    assert "This is the first" in done["html"]
    assert done["detailLoading"] is None
    assert done["undoLoading"] is None
    # Never the undo offer, and never the notice that stands in for a
    # missing answer: there is no answer owed here.
    assert "Undo this change" not in done["html"]
    assert "Whether this change can be taken back is not known" not in done["html"]
    assert first_recorded_expand["undo"] is None


# -- undo failure must not wipe out already loaded explanation --------------

_EXPAND_UNDO_FAILURE = """
const el = new Panel();
const rendered = [];
el._render = () => {
  rendered.push({
    open: el._open,
    detailLoading: el._loadingDetail,
    undoLoading: el._loadingUndo,
    error: el._error,
    html: el._open ? el._renderDetail(el._changeAt(el._open)) : "",
  });
};
el._selected = "dash";
el._changes = [
  { revision: "rev1", previous: "rev0", message: "edited card", adds: false },
];

const calls = {};
el._call = (type, extra) => new Promise((resolve, reject) => {
  calls[type] = { resolve, reject };
});

const expandPromise = el._expand("rev1");
await settle();

// Fast phase succeeds
calls["explain"].resolve({
  groups: [],
  note: "",
  diff: "--- before/dash\\n+++ after/dash\\n@@ -1 +1 @@\\n-old\\n+new\\n",
});
await settle();

// Slow phase fails / rejects
calls["undo_change"].reject(new Error("WebSocket timeout"));
await expandPromise;
await settle();
const frameAfterError = rendered[rendered.length - 1];

console.log(JSON.stringify({
  frameAfterError,
  error: el._error,
  errorWasRenderedWith: rendered.map((f) => f.error).filter(Boolean).length,
}));
"""


@pytest.fixture(scope="session")
def expand_undo_failure(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "expand_undo_failure", _EXPAND_UNDO_FAILURE)


def test_undo_failure_preserves_explanation_and_clears_loading_undo(expand_undo_failure):
    frame = expand_undo_failure["frameAfterError"]
    assert frame["detailLoading"] is None
    assert frame["undoLoading"] is None
    assert "Technical details" in frame["html"]
    flat_html = " ".join(frame["html"].split())
    assert "Whether this change can be taken back is not known" in flat_html


def test_undo_failure_leaves_a_message_the_row_can_point_at(expand_undo_failure):
    # The row's fallback says "the answer did not arrive. Any message
    # above says why". That sentence is a promise about the banner, and
    # for a while it was not kept: isolating the undo failure from the
    # explanation swallowed the rejection, so the row sent the reader
    # to a message that was never written.
    frame = expand_undo_failure["frameAfterError"]
    flat_html = " ".join(frame["html"].split())
    assert "Any message above says" in flat_html
    assert expand_undo_failure["error"] == "WebSocket timeout"


# -- what the detail cache is allowed to remember --------------------------

_CACHE_LIMITS = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [
  { revision: "rev1", previous: "rev0", message: "edited card", adds: false },
];

const asked = [];
let held = {};
el._call = (type) => new Promise((resolve, reject) => {
  asked.push(type);
  held[type] = { resolve, reject };
});

// First expand: the explanation arrives, the undo does not.
const first = el._expand("rev1");
await settle();
held["explain"].resolve({ groups: [], note: "", diff: "-a\\n+b\\n" });
await settle();
held["undo_change"].reject(new Error("WebSocket timeout"));
await first;
await settle();
const cachedAfterFailure = el._detailCache.has("rev1");

// Collapse, then open it again and count what that costs.
await el._expand("rev1");
await settle();
const countBefore = asked.length;
held = {};
const again = el._expand("rev1");
await settle();
const askedOnReExpand = asked.length - countBefore;
held["explain"]?.resolve({ groups: [], note: "", diff: "" });
held["undo_change"]?.resolve({ available: true });
await again;
await settle();
const cachedOnceItAnswered = el._detailCache.has("rev1");

// A second panel, opening far more rows than the cache may hold.
const many = new Panel();
many._render = () => {};
many._selected = "dash";
many._changes = [];
for (let i = 0; i < 40; i++)
  many._changes.push({ revision: "r" + i, previous: "p" + i, message: "m", adds: false });
many._call = (type) =>
  Promise.resolve(
    type === "explain"
      ? { groups: [], note: "", diff: "x" }
      : { available: true },
  );
for (const change of many._changes) {
  await many._expand(change.revision);
  await settle();
}

console.log(JSON.stringify({
  cachedAfterFailure,
  askedOnReExpand,
  cachedOnceItAnswered,
  size: many._detailCache.size,
  keptNewest: many._detailCache.has("r39"),
  droppedOldest: !many._detailCache.has("r0"),
}));
"""


@pytest.fixture(scope="session")
def cache_limits(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "cache_limits", _CACHE_LIMITS)


def test_a_failed_undo_is_not_remembered_as_an_answer(cache_limits):
    # Storing it turned one dropped WebSocket call into a row that had
    # no undo until the whole history was reloaded: re-opening asked
    # nothing and repeated "the answer did not arrive", pointing at a
    # banner the next action had already cleared.
    assert cache_limits["cachedAfterFailure"] is False
    assert cache_limits["askedOnReExpand"] == 2
    assert cache_limits["cachedOnceItAnswered"] is True


def test_the_detail_cache_holds_a_page_and_no_more(cache_limits):
    # An entry carries the technical diff, which is as large as the
    # dashboard for a change that rewrites it.
    assert cache_limits["size"] == 25
    assert cache_limits["keptNewest"] is True
    assert cache_limits["droppedOldest"] is True


# -- detail cache: re-expanding the same row must not re-fetch ---------------

_DETAIL_CACHE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [
  { revision: "rev1", previous: "rev0", message: "edited card", adds: false },
];

let callCount = 0;
el._call = (type, extra) => {
  callCount++;
  if (type === "explain") return Promise.resolve({ groups: [], note: "", diff: "diff" });
  if (type === "undo_change") return Promise.resolve({ available: true });
  return Promise.resolve({});
};

// First expand: must call the backend
await el._expand("rev1");
await settle();
const callsAfterFirst = callCount;
const cachedAfterFirst = el._detailCache.size;

// Collapse
await el._expand("rev1");
await settle();

// Re-expand the same row: should be instant from cache
callCount = 0;
await el._expand("rev1");
await settle();
const callsAfterReopen = callCount;
const hasExplanation = !!el._explanation;

console.log(JSON.stringify({
  callsAfterFirst,
  cachedAfterFirst,
  callsAfterReopen,
  hasExplanation,
}));
"""


@pytest.fixture(scope="session")
def detail_cache(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "detail_cache", _DETAIL_CACHE)


def test_first_expand_fetches_from_backend(detail_cache):
    assert detail_cache["callsAfterFirst"] == 2


def test_first_expand_populates_cache(detail_cache):
    assert detail_cache["cachedAfterFirst"] == 1


def test_reexpand_uses_cache_without_network_calls(detail_cache):
    assert detail_cache["callsAfterReopen"] == 0
    assert detail_cache["hasExplanation"] is True


# -- a level the server left out must not take the flow with it ------------

_MISSING_LEVEL = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a" }];
el.shadowRoot = node();
el._reloadAfterWrite = async () => null;

const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  // Patch, minor and major are all missing. Everywhere else in the
  // panel an answer is read with `?.` or `|| ""`; this one place split
  // the string it was handed.
  if (type === "next_versions")
    return Promise.resolve({ candidates: { current: "dash/v1.0.0" } });
  return Promise.resolve({ created: "dash/v1.0.1" });
};

let threw = null;
const making = el._createVersion("a").catch((err) => { threw = String(err); });
await settle();
const dialog = el.shadowRoot.querySelector("dialog.version");
const opened = dialog.open;
dialog.close("create");
await making;
const wrote = sent.filter((c) => c.type === "create_version");

console.log(JSON.stringify({
  threw,
  opened,
  wrote: wrote.length,
  title: wrote[0] ? wrote[0].extra.title : null,
}));
"""


@pytest.fixture(scope="session")
def missing_level(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "missing_level", _MISSING_LEVEL)


def test_a_version_offered_without_its_numbers_still_writes(missing_level):
    # The dialog is filled in and pressed before anything reads the
    # level's name, so a throw here loses the whole flow after the
    # person has done the work. An empty title is a thing the server
    # already accepts.
    assert missing_level["threw"] is None
    assert missing_level["opened"] is True
    assert missing_level["wrote"] == 1
    assert missing_level["title"] == ""


# -- the create-version dialog shows what it is about to name (#15) --------

_PENDING_CHANGES = """
const changes = [
  { revision: "c", message: "3rd card added", versions: [] },
  { revision: "b", message: "2nd card added", description: "a note", versions: [] },
  { revision: "a", message: "1st card added", versions: [{ name: "dash/v1.0.0" }] },
];
const dialogFor = async (revision) => {
  const el = new Panel();
  el._render = () => {};
  el._selected = "dash";
  el._changes = changes;
  el.shadowRoot = node();
  el._reloadAfterWrite = async () => null;
  el._call = (type) =>
    type === "next_versions"
      ? Promise.resolve({ candidates: { patch: "dash/v1.0.1" } })
      : Promise.resolve({ created: "dash/v1.0.1" });
  const versioning = el._createVersion(revision);
  await settle();
  // A change that already carries a version is asked about first (#51);
  // saying yes is what leads on to the dialog this scenario is about.
  const question = el.shadowRoot.querySelector("dialog.confirm");
  if (question.open) {
    question.close("apply");
    await settle();
  }
  const dialog = el.shadowRoot.querySelector("dialog.version");
  const facts = {
    hidden: dialog.querySelector("[data-pending]").hidden,
    summary: dialog.querySelector("[data-pending-summary]").textContent,
    body: dialog.querySelector("[data-pending-body]").innerHTML,
  };
  dialog.close("create");
  await versioning;
  return facts;
};

// Two unversioned changes sit above the tagged one - both belong to the
// version about to be made from the newest of them.
const two = await dialogFor("c");

// Naming the tagged change itself: its own span is only its own change,
// singular wording and all.
const one = await dialogFor("a");

console.log(JSON.stringify({ two, one }));
"""


@pytest.fixture(scope="session")
def pending_changes(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "pending_changes", _PENDING_CHANGES)


def test_the_version_dialog_shows_its_own_pending_changes(pending_changes):
    # The count and the messages of exactly the span the scope sentence
    # already describes - not the whole loaded history, and not the
    # change that already carries the older version.
    two = pending_changes["two"]
    assert two["hidden"] is False
    assert two["summary"] == "2 pending changes"
    assert "3rd card added" in two["body"]
    assert "a note" in two["body"]  # the description, not the raw message
    assert "1st card added" not in two["body"]


def test_the_version_dialog_uses_singular_wording_for_one_change(pending_changes):
    one = pending_changes["one"]
    assert one["hidden"] is False
    assert one["summary"] == "1 pending change"


# -- renderDiff's own markup, isolated from the rest of the panel ----------


def _render_diff(tmp_path_factory, diff_text):
    """Call the real renderDiff() directly, without the rest of panel.js.

    render.js is one of the "pure functions" modules - no element, no
    state, no calls of its own - so it needs none of panel.js's DOM
    stand-in to exercise on its own.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the panel's logic cannot be run here")
    harness = tmp_path_factory.mktemp("render") / "render_diff.mjs"
    harness.write_text(
        "import { renderDiff } from %s;\n"
        "process.stdout.write(JSON.stringify({ html: renderDiff(%s) }));\n"
        % (json.dumps(RENDER.as_uri()), json.dumps(diff_text)),
        encoding="utf-8",
    )
    run = subprocess.run(
        [node, str(harness)], capture_output=True, text=True, timeout=60, check=False
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])["html"]


def test_render_diff_wraps_every_line_in_its_own_block_span(tmp_path_factory):
    # Full-row backgrounds on "+"/"-"/"@@" lines need `display:block` on
    # their spans (style.js), and a block span sitting next to a raw
    # "\n" text node renders as a stray blank line in a real browser -
    # every line, classified or not, gets its own span and nothing else
    # is left over to cause that.
    #
    # No trailing "\n" on this input, on purpose: a real unified diff
    # always ends in one, and split("\n") turns that into a trailing
    # empty line needing its own <span></span> - but that concern
    # belongs entirely to test_render_diff_handles_a_trailing_blank_line
    # below. Mixing it into this one would test two things in one
    # assertion and made this exact mistake once already: an assert
    # that didn't count the trailing span its own input implied.
    html = _render_diff(
        tmp_path_factory,
        "--- before\n+++ after\n@@ -1 +1 @@\n context\n-old\n+new",
    )
    assert html == (
        "<pre>"
        '<span class="hdr-del">--- before</span>'
        '<span class="hdr-add">+++ after</span>'
        '<span class="at">@@ -1 +1 @@</span>'
        "<span> context</span>"
        '<span class="del">-old</span>'
        '<span class="add">+new</span>'
        "</pre>"
    )


def test_render_diff_gives_the_file_markers_their_own_class(tmp_path_factory):
    # "---"/"+++" name the file the diff is about, not a line that
    # changed - and both start with a single "-" or "+" too, the same
    # prefix a real removed or added line starts with. Classed the same
    # as "del"/"add", style.js's full-row background gave the file's own
    # name the same weight as an actual change (shipped 2026-09-29, caught
    # comparing the create-version dialog against its mockup pixel for
    # pixel - the mockup colours these two lines' text and nothing else).
    html = _render_diff(tmp_path_factory, "--- before\n+++ after\n-old\n+new")
    assert html == (
        "<pre>"
        '<span class="hdr-del">--- before</span>'
        '<span class="hdr-add">+++ after</span>'
        '<span class="del">-old</span>'
        '<span class="add">+new</span>'
        "</pre>"
    )


def test_render_diff_handles_a_trailing_blank_line(tmp_path_factory):
    # A unified diff ends in "\n", so split("\n") always leaves one
    # trailing empty string - it needs a span like any other line, or
    # it would be the one line the block-span rule above misses.
    html = _render_diff(tmp_path_factory, "@@ -1 +1 @@\n-old\n+new\n")
    assert html == (
        "<pre>"
        '<span class="at">@@ -1 +1 @@</span>'
        '<span class="del">-old</span>'
        '<span class="add">+new</span>'
        "<span></span>"
        "</pre>"
    )


def test_render_diff_still_says_no_difference_for_an_empty_diff(tmp_path_factory):
    assert _render_diff(tmp_path_factory, "") == '<p class="muted">No difference.</p>'


# -- the version dialog's real markup is a toggle pair, not <details> ------


def _dialogs_html(tmp_path_factory):
    """The real DIALOGS markup, parsed by nothing but Node's own import.

    The flat DOM stand-in the rest of this file uses (`node()`, in
    `_PRELUDE`) answers every selector with a fresh phantom node
    regardless of what dialogs.js actually contains - proof that a
    markup change really landed has to come from reading dialogs.js
    itself, not from asking the stand-in.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the panel's logic cannot be run here")
    harness = tmp_path_factory.mktemp("dialogs") / "dialogs_html.mjs"
    harness.write_text(
        "import { DIALOGS } from %s;\n"
        "process.stdout.write(JSON.stringify({ html: DIALOGS }));\n"
        % json.dumps(DIALOGS_FILE.as_uri()),
        encoding="utf-8",
    )
    run = subprocess.run(
        [node, str(harness)], capture_output=True, text=True, timeout=60, check=False
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])["html"]


def _version_dialog_html(tmp_path_factory):
    html = _dialogs_html(tmp_path_factory)
    return html.split('<dialog class="version">')[1].split("</dialog>")[0]


def test_the_version_dialogs_real_markup_has_a_toggle_pair_not_details(
    tmp_path_factory,
):
    version_dialog = _version_dialog_html(tmp_path_factory)
    assert "<details" not in version_dialog
    assert "data-pending-tab" in version_dialog
    assert "data-technical" in version_dialog
    switcher_tabs = version_dialog.split('<div class="switcher-tabs">')[1].split(
        "</div>"
    )[0]
    # Both start unpressed - the dialog opens with both bodies
    # collapsed, matching the reference mockup's resting state.
    assert switcher_tabs.count('aria-pressed="false"') == 2


# -- the two views switch each other off, and either collapses alone -------

_TAB_SWITCH = """
const changes = [{ revision: "c", message: "3rd card added", versions: [] }];
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = changes;
el.shadowRoot = node();
el._reloadAfterWrite = async () => null;
el._call = (type) =>
  type === "next_versions"
    ? Promise.resolve({ candidates: { patch: "dash/v1.0.1", current: "dash/v1.0.0" } })
    : type === "compare"
      ? Promise.resolve({ diff: "@@ -1 +1 @@\\n-old\\n+new\\n" })
      : Promise.resolve({ created: "dash/v1.0.1" });

const first = el._createVersion("c");
await settle();
const dialog = el.shadowRoot.querySelector("dialog.version");
const pendingTab = dialog.querySelector("[data-pending-tab]");
const technicalTab = dialog.querySelector("[data-technical]");
const pendingBody = dialog.querySelector("[data-pending-body]");
const technicalBody = dialog.querySelector("[data-technical-body]");
const state = () => ({
  pendingPressed: pendingTab.getAttribute("aria-pressed"),
  technicalPressed: technicalTab.getAttribute("aria-pressed"),
  pendingHidden: pendingBody.hidden,
  technicalHidden: technicalBody.hidden,
});
const opened = state();

technicalTab._on.click();
const afterOpeningTechnical = state();

// A second press of the same, already-pressed tab collapses it - the
// whole switcher goes back to the state it opened in, not to some
// third, always-one-open state.
technicalTab._on.click();
const afterClosingTechnical = state();

pendingTab._on.click();
const afterOpeningPending = state();

pendingTab._on.click();
const afterClosingPending = state();

// Opening one while the other is already open switches rather than
// showing both. Left open on the way out, on purpose - the next open
// must not remember it.
pendingTab._on.click();
technicalTab._on.click();
const afterSwitchingWhileOpen = state();

dialog.close("create");
await first;

const second = el._createVersion("c");
await settle();
const reopened = state();
dialog.close("create");
await second;

console.log(JSON.stringify({
  opened, afterOpeningTechnical, afterClosingTechnical,
  afterOpeningPending, afterClosingPending, afterSwitchingWhileOpen, reopened,
}));
"""


@pytest.fixture(scope="session")
def tab_switch(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "tab_switch", _TAB_SWITCH)


def test_the_version_dialog_opens_with_both_views_collapsed(tab_switch):
    assert tab_switch["opened"] == {
        "pendingPressed": "false",
        "technicalPressed": "false",
        "pendingHidden": True,
        "technicalHidden": True,
    }


def test_a_pressed_tab_collapses_again_on_a_second_click(tab_switch):
    assert tab_switch["afterOpeningTechnical"] == {
        "pendingPressed": "false",
        "technicalPressed": "true",
        "pendingHidden": True,
        "technicalHidden": False,
    }
    assert tab_switch["afterClosingTechnical"] == {
        "pendingPressed": "false",
        "technicalPressed": "false",
        "pendingHidden": True,
        "technicalHidden": True,
    }
    assert tab_switch["afterOpeningPending"] == {
        "pendingPressed": "true",
        "technicalPressed": "false",
        "pendingHidden": False,
        "technicalHidden": True,
    }
    assert tab_switch["afterClosingPending"] == {
        "pendingPressed": "false",
        "technicalPressed": "false",
        "pendingHidden": True,
        "technicalHidden": True,
    }


def test_opening_one_tab_switches_away_from_the_other(tab_switch):
    assert tab_switch["afterSwitchingWhileOpen"] == {
        "pendingPressed": "false",
        "technicalPressed": "true",
        "pendingHidden": True,
        "technicalHidden": False,
    }


def test_reopening_the_version_dialog_forgets_the_last_open_tab(tab_switch):
    assert tab_switch["reopened"] == {
        "pendingPressed": "false",
        "technicalPressed": "false",
        "pendingHidden": True,
        "technicalHidden": True,
    }


# -- the create-version dialog offers the diff behind the pending span -----

_TECHNICAL_DETAILS = """
const changes = [
  { revision: "c", message: "3rd card added", versions: [] },
  { revision: "b", message: "2nd card added", versions: [] },
  { revision: "a", message: "1st card added", versions: [{ name: "dash/v1.0.0" }] },
];
const dialogFor = async (current) => {
  const calls = [];
  const el = new Panel();
  el._render = () => {};
  el._selected = "dash";
  el._changes = changes;
  el.shadowRoot = node();
  el._reloadAfterWrite = async () => null;
  el._call = (type, extra) => {
    calls.push({ type, extra });
    if (type === "next_versions") {
      const candidates = { patch: "dash/v1.0.1" };
      if (current) candidates.current = current;
      return Promise.resolve({ candidates });
    }
    if (type === "compare") {
      return Promise.resolve({ diff: "--- before\\n+++ after\\n@@ -1 +1 @@\\n-old\\n+new\\n" });
    }
    return Promise.resolve({ created: "dash/v1.0.1" });
  };
  const versioning = el._createVersion("c");
  await settle();
  const dialog = el.shadowRoot.querySelector("dialog.version");
  const facts = {
    hidden: dialog.querySelector("[data-technical]").hidden,
    body: dialog.querySelector("[data-technical-body]").innerHTML,
    compareCall: calls.find((c) => c.type === "compare") || null,
  };
  dialog.close("create");
  await versioning;
  return facts;
};

// A prior version exists: the span has something to be diffed against.
const withVersion = await dialogFor("dash/v1.0.0");

// No prior version at all: nothing to diff against, same as the first
// recorded state elsewhere in the panel.
const withoutVersion = await dialogFor(null);

console.log(JSON.stringify({ withVersion, withoutVersion }));
"""


@pytest.fixture(scope="session")
def technical_details(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "technical_details", _TECHNICAL_DETAILS)


def test_the_version_dialog_shows_technical_details_for_the_pending_span(
    technical_details,
):
    # The same span the pending-changes bubble already counts, handed to
    # the already-existing `compare` command exactly as the compare
    # dialog and the row detail expander already call it - no new
    # backend command for what the panel can already ask for.
    with_version = technical_details["withVersion"]
    assert with_version["hidden"] is False
    assert "new" in with_version["body"]
    assert with_version["compareCall"]["extra"] == {
        "dashboard": "dash",
        "revision_a": "dash/v1.0.0",
        "revision_b": "c",
    }


def test_the_version_dialog_hides_technical_details_without_a_prior_version(
    technical_details,
):
    # An empty diff - here, none to even ask for - stays an empty
    # bubble rather than a hollow "no difference" note (panel.js's own
    # rule for the row detail expander).
    without_version = technical_details["withoutVersion"]
    assert without_version["hidden"] is True
    assert without_version["compareCall"] is None


# -- today is the installation's day, not the browser's --------------------
#
# The restore dialog offers to keep the state it replaces and fills the
# title in with today's date. Computed in the browser that is the
# browser's today: near midnight, from a laptop in another time zone, a
# different day from the one this installation would have written - and
# two names for one day in a list that shows nothing but names is what
# the simple mode cannot survive.

_TODAY = """
const el = new Panel();
el._render = () => {};
el._mode = "simple";
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));
const reply = (type, value) => {
  const at = calls.findIndex((c) => c.type === type);
  if (at >= 0) calls.splice(at, 1)[0].resolve(value);
};
const keepBlock = () => el.shadowRoot.querySelector("[data-keep]");
const dialog = el.shadowRoot.querySelector("dialog.confirm");

const first = el._select("dash");
await settle();
reply("versions", { versions: [] });
reply("history", {
  changes: [{ revision: "a" }],
  next_cursor: null,
  today: "1 January 2020",
});
await first;
const offered = el._armKeep(true, dialog).querySelector(".keeptitle").value;

// An emptied field falls back to the same string, not to the browser's.
keepBlock().querySelector(".keeptitle").value = "";
const cleared = el._keepChoice(keepBlock()).title;

// An answer without the field - an older integration behind a newer
// panel. The browser's own spelling is the fallback, and the string
// from the dashboard before must not be left standing.
const second = el._select("other");
await settle();
reply("versions", { versions: [] });
reply("history", { changes: [{ revision: "a" }], next_cursor: null });
await second;
const fallback = el._armKeep(true, dialog).querySelector(".keeptitle").value;

console.log(JSON.stringify({ offered, cleared, fallback }));
"""


@pytest.fixture(scope="session")
def day_title(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "today", _TODAY)


def test_the_offered_title_is_the_day_the_installation_is_having(day_title):
    # Spelled by `versions.day_title` on the machine Home Assistant runs
    # on, which is the same function the automatic daily versions use -
    # so a title somebody accepts unchanged reads like the ones already
    # in the list.
    assert day_title["offered"] == "1 January 2020"


def test_an_emptied_title_falls_back_to_the_same_day(day_title):
    # Two spellings of one day, one from the server and one from the
    # browser, would be exactly the confusion this closes.
    assert day_title["cleared"] == "1 January 2020"


def test_an_answer_without_the_day_falls_back_to_the_browser(day_title):
    # An older integration behind a newer panel. A date from the wrong
    # side of midnight still beats an empty title - and the day the
    # dashboard before it carried must not be left standing.
    assert day_title["fallback"] != "1 January 2020"
    assert re.fullmatch(r"\d{1,2} [A-Z][a-z]+ \d{4}", day_title["fallback"])


# -- a double click on "load older" asks once ------------------------------
#
# The claim ticket keeps the list right either way: the loser's page is
# dropped rather than stitched on twice. What it does not do is stop the
# request, and this is the button that invites the second press - it
# sits at the bottom of a list, nothing about it changes while it works,
# and the page it fetches is the slowest read the ordinary path makes.

_OLDER_TWICE = """
const el = new Panel();
el._render = () => {};
""" + _HELD + """
await openOn("dash", [{ revision: "a" }, { revision: "b" }], "b");

const first = el._loadOlder();
const second = el._loadOlder();
await settle();
const asked = calls.filter((c) => c.type === "history").length;
// Answered as many times as it was asked, so that a second request -
// the very thing being measured - cannot hang the run instead of
// failing the assertion.
while (calls.some((c) => c.type === "history"))
  reply("history", { changes: [{ revision: "c" }], next_cursor: "c" });
await first;
await second;
const rows = el._changes.map((c) => c.revision);

// The control: pressed again once the first page is in, it fetches.
const third = el._loadOlder();
await settle();
const askedAgain = calls.filter((c) => c.type === "history").length;
reply("history", { changes: [{ revision: "d" }], next_cursor: null });
await third;

console.log(JSON.stringify({
  asked, rows, askedAgain, then: el._changes.map((c) => c.revision),
}));
"""


@pytest.fixture(scope="session")
def older_twice(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "older_twice", _OLDER_TWICE)


def test_a_second_press_on_load_older_sends_nothing(older_twice):
    assert older_twice["asked"] == 1
    assert older_twice["rows"] == ["a", "b", "c"]


def test_the_button_works_again_once_the_page_is_in(older_twice):
    # The control, and the reason the flag is cleared in a `finally`: a
    # guard that stuck would leave the rest of the history unreachable
    # for as long as the page is open.
    assert older_twice["askedAgain"] == 1
    assert older_twice["then"] == ["a", "b", "c", "d"]


# A local hit ended the search, and "Load older" is gone while a query
# stands - so the rest of the history was out of reach for that word.
# The way on is offered rather than taken automatically: the common
# search still costs no round trip.

_WIDER = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._cursor = "older";
el._changes = [
  { revision: "a", message: "1 card added", description: "", versions: [] },
  { revision: "b", message: "2 views removed", description: "the rework",
    versions: [] },
];
el._versions = [];

const asked = [];
el._call = (type) => {
  asked.push(type);
  return Promise.resolve({
    changes: [
      { revision: "b", message: "2 views removed" },
      { revision: "z", message: "an older rework" },
    ],
  });
};

// 1. A word that is in the loaded page still answers without the server.
await el._search("rework");
const local = {
  shown: el._shown().map((c) => c.revision),
  asked: [...asked],
  note: el._searchNote(),
  offered: el._offersWider(),
};

// 2. Somebody takes the offer.
await el._searchWider();
const wider = {
  shown: el._shown().map((c) => c.revision),
  asked: [...asked],
  note: el._searchNote(),
  offered: el._offersWider(),
};

// 3. A refresh runs `_search` again with the same word. What somebody
// asked for must survive it.
await el._search("rework");
const afterRefresh = {
  shown: el._shown().map((c) => c.revision),
  asked: [...asked],
};

// 4. A new word is a new question, and the cheap step answers it again.
await el._search("card");
const afterNewWord = { asked: [...asked], shown: el._shown().map((c) => c.revision) };

// 5. The simple mode has no second step to offer: it filters the whole
// version list already.
el._mode = "simple";
await el._search("rework");
const inSimple = el._offersWider();

console.log(JSON.stringify({ local, wider, afterRefresh, afterNewWord, inSimple }));
"""


@pytest.fixture(scope="session")
def wider(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "wider", _WIDER)


def test_a_local_hit_still_answers_without_the_server(wider):
    # Unchanged, and it must stay so: the common search costs nothing.
    assert wider["local"]["shown"] == ["b"]
    assert wider["local"]["asked"] == []


def test_the_note_offers_the_rest_of_the_history(wider):
    # The finding: the note said "1 of the 2 loaded entries" and stopped
    # there, while "Load older" is hidden for as long as a query stands.
    # True, and no way onwards from it.
    assert wider["local"]["offered"] is True
    assert "loaded entries" in wider["local"]["note"]


def test_taking_the_offer_asks_the_whole_history(wider):
    assert wider["wider"]["asked"] == ["search"]
    assert wider["wider"]["shown"] == ["b", "z"]
    assert wider["wider"]["offered"] is False
    assert "whole history" in wider["wider"]["note"]


def test_a_refresh_keeps_the_wider_answer(wider):
    # `_search` runs again on every recorded change of this dashboard.
    # Falling back to the loaded page there would take away what
    # somebody asked for, seconds after they asked.
    assert wider["afterRefresh"]["asked"] == ["search", "search"]
    assert wider["afterRefresh"]["shown"] == ["b", "z"]


def test_a_new_word_asks_the_cheap_question_again(wider):
    # The wider search belongs to the word it was asked about.
    assert wider["afterNewWord"]["asked"] == ["search", "search"]
    assert wider["afterNewWord"]["shown"] == ["a"]


def test_the_simple_mode_offers_no_second_step(wider):
    # It filters the complete version list; there is no window to fall
    # out of, so there is nothing to widen.
    assert wider["inSimple"] is False


# The 400 ms wait is right for typing and wrong for somebody who has
# finished. A single field with one thing to do should behave like a
# form, the way the description dialog already does.

_ENTER = """
const rootFor = () => {
  const it = node();
  const base = it.querySelector.bind(it);
  it.querySelector = (selector) =>
    selector === "dialog[open]" ? null : base(selector);
  return it;
};

const el = new Panel();
el.shadowRoot = rootFor();
el._selected = "dash";
el._mode = "advanced";
el._dashboards = [{ key: "dash", title: "Dash", exists: true }];
el._changes = [
  { revision: "a", message: "1 card added", timestamp: 1, versions: [] },
];
const searched = [];
el._search = async (text) => { searched.push(text); };

el._render();
const find = el.shadowRoot.querySelector("input.find");
find.value = "winter";

// 1. Typing alone waits the debounce out.
find._on.input();
const whileTyping = [...searched];

// 2. Enter does not wait.
let prevented = 0;
find._on.keydown({ key: "Enter", preventDefault: () => { prevented += 1; } });
const afterEnter = [...searched];

// 3. And the wait it skipped must not then fire a second search.
await new Promise((r) => setTimeout(r, 450));
const afterTheWait = [...searched];

// 4. Any other key is still just typing.
find._on.input();
find._on.keydown({ key: "r", preventDefault: () => {} });
const afterAnotherKey = [...searched];
await new Promise((r) => setTimeout(r, 450));
const andItsWait = [...searched];

console.log(JSON.stringify({
  whileTyping, afterEnter, afterTheWait, afterAnotherKey, andItsWait, prevented,
}));
"""


@pytest.fixture(scope="session")
def entering(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "enter", _ENTER)


def test_enter_searches_without_waiting_out_the_debounce(entering):
    assert entering["whileTyping"] == []
    assert entering["afterEnter"] == ["winter"]
    assert entering["prevented"] == 1


def test_enter_does_not_leave_a_second_search_behind(entering):
    # The timer it overtook has to go, or the same word is walked twice
    # over the whole history for one keypress.
    assert entering["afterTheWait"] == ["winter"]


def test_any_other_key_is_still_only_typing(entering):
    assert entering["afterAnotherKey"] == ["winter"]
    assert entering["andItsWait"] == ["winter", "winter"]


# One panel as `hass.panels` hands it over. Shared by the scenarios
# below rather than written out in each: the shape belongs to Home
# Assistant, and hand-written copies of somebody else's shape drift
# apart without anything going red.
_PANEL_SHAPE = """
const panel = (url_path, title, extra) => ({
  url_path, title, component_name: "lovelace",
  show_in_sidebar: true, default_visible: true, ...extra,
});
"""

# The sidebar's order is not a property of the server: it lives in each
# user's own frontend data. So the split runs in the panel, and this is
# where it is checked - against `hass.panels` the way Home Assistant
# hands it over, not against a shape invented here.
_SIDEBAR = """
const { splitBySidebar } = await import(
  new URL("./panel/sidebar.js", %(url)s).href
);
""" + _PANEL_SHAPE + """
const panels = {
  lovelace: panel("lovelace", "\\u00dcbersicht"),
  "a-kitchen": panel("a-kitchen", "Kitchen"),
  "b-garden": panel("b-garden", "Garden"),
  "c-test": panel("c-test", "Test", { show_in_sidebar: false }),
  "d-mine": panel("d-mine", "Mine"),
};
// Deliberately in no order at all: whatever the server listed is what
// the panel used to show, and what it must now stop showing.
const dashboards = [
  { key: "c-test", title: "Test", exists: true },
  { key: "b-garden", title: "Garden", exists: true },
  { key: "_default", title: "\\u00dcbersicht", exists: true },
  { key: "a-kitchen", title: "Kitchen", exists: true },
  { key: "d-mine", title: "Mine", exists: true },
];
const view = (extra) => ({
  panels, defaultPanel: "home", order: [], hidden: [], language: "en", ...extra,
});
const keys = (split) => ({
  sidebar: split.sidebar.map((d) => d.key),
  apart: split.apart.map((d) => d.key),
});

const plain = keys(splitBySidebar(dashboards, view()));
const arranged = keys(splitBySidebar(dashboards, view({
  order: ["d-mine", "b-garden"],
})));
const userHid = keys(splitBySidebar(dashboards, view({
  hidden: ["a-kitchen"],
})));
const defaulted = keys(splitBySidebar(dashboards, view({
  defaultPanel: "d-mine",
})));
const noPanel = keys(splitBySidebar(
  [...dashboards, { key: "e-ghost", title: "Ghost", exists: true }], view(),
));

console.log(JSON.stringify({ plain, arranged, userHid, defaulted, noPanel }));
"""


@pytest.fixture(scope="session")
def sidebar(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "sidebar", _SIDEBAR)


def test_an_unarranged_sidebar_is_ordered_the_way_home_assistant_orders_it(sidebar):
    # Nobody has dragged anything, so Home Assistant sorts by title with
    # a collator - which puts "Ubersicht" after "Mine" and not before
    # "Garden", where a byte comparison would have put it.
    assert sidebar["plain"]["sidebar"] == ["b-garden", "a-kitchen", "d-mine", "_default"]


def test_a_dashboard_that_is_not_in_the_sidebar_is_set_apart(sidebar):
    assert sidebar["plain"]["apart"] == ["c-test"]


def test_an_arranged_sidebar_keeps_the_arrangement(sidebar):
    # The two that were dragged come first, in the order they were
    # dragged into; everything else keeps falling back to the title.
    assert sidebar["arranged"]["sidebar"] == [
        "d-mine", "b-garden", "a-kitchen", "_default",
    ]


def test_one_this_user_hid_joins_the_ones_nobody_sees(sidebar):
    # Hidden by this user and hidden for everyone are different causes
    # with one consequence: it is not in the sidebar in front of them.
    assert sidebar["userHid"]["sidebar"] == ["b-garden", "d-mine", "_default"]
    assert sidebar["userHid"]["apart"] == ["a-kitchen", "c-test"]


def test_the_default_dashboard_leads(sidebar):
    assert sidebar["defaulted"]["sidebar"] == [
        "d-mine", "b-garden", "a-kitchen", "_default",
    ]


def test_a_recorded_dashboard_home_assistant_has_no_panel_for_is_set_apart(sidebar):
    # It cannot be in a sidebar it is not registered in, and guessing a
    # position for it would put it somewhere it is not. Set apart, and
    # sorted by title with the rest of them: "Ghost" before "Test".
    assert sidebar["noPanel"]["apart"] == ["e-ghost", "c-test"]


# What the list looks like when the browser can say nothing about the
# sidebar - an old Home Assistant, a call that failed. The order the
# server gave has to survive that untouched, and no empty fold may
# appear beside it.
_SIDEBAR_SIDE = """
const el = new Panel();
el._dashboards = [
  { key: "b-garden", title: "Garden", exists: true },
  { key: "a-kitchen", title: "Kitchen", exists: true },
  { key: "gone", title: "Gone", exists: false },
];
const withoutHass = el._renderSide();

el._hass = {
  panels: {
    "a-kitchen": {
      url_path: "a-kitchen", title: "Kitchen", component_name: "lovelace",
      show_in_sidebar: true, default_visible: true,
    },
    "b-garden": {
      url_path: "b-garden", title: "Garden", component_name: "lovelace",
      show_in_sidebar: false, default_visible: true,
    },
  },
  locale: { language: "en" },
};
const withHass = el._renderSide();

const order = (markup) =>
  [...markup.matchAll(/data-key="([^"]+)"/g)].map((m) => m[1]);
const folds = (markup) =>
  [...markup.matchAll(/<summary>([^<]+)<\\/summary>/g)].map((m) => m[1].trim());

console.log(JSON.stringify({
  withoutHass: { order: order(withoutHass), folds: folds(withoutHass) },
  withHass: { order: order(withHass), folds: folds(withHass) },
}));
"""


@pytest.fixture(scope="session")
def sidebar_side(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "sidebar_side", _SIDEBAR_SIDE)


def test_without_a_readable_sidebar_the_list_is_left_as_the_server_gave_it(
    sidebar_side,
):
    assert sidebar_side["withoutHass"]["order"] == ["b-garden", "a-kitchen", "gone"]
    assert sidebar_side["withoutHass"]["folds"] == ["Deleted (1)"]


def test_the_two_folds_stand_in_their_order_below_the_sidebar_ones(sidebar_side):
    assert sidebar_side["withHass"]["order"] == ["a-kitchen", "b-garden", "gone"]
    assert sidebar_side["withHass"]["folds"] == [
        "Not in the sidebar (1)", "Deleted (1)",
    ]


# -- the view after a switch --------------------------------------------

_TOP_HARNESS = """
const el = new Panel();
el._render = () => {};
el._call = () => new Promise(() => {});   // never answers; the switch is what matters

// The panel sits in Home Assistant's own page, and that page is what
// scrolls when the panel is taller than the window. Both are recorded:
// whichever one the panel reaches for, the test sees it.
let broughtIntoView = 0;
el.scrollIntoView = () => { broughtIntoView += 1; };
const main = { scrollTop: 400 };
el.shadowRoot = { querySelector: (s) => (s === ".main" ? main : null) };

el._select("other");
await settle();

console.log(JSON.stringify({ broughtIntoView, mainScrollTop: main.scrollTop }));
"""


@pytest.fixture(scope="module")
def after_a_switch(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "back-to-the-top", _TOP_HARNESS)


def test_switching_dashboards_brings_the_view_back_to_the_top(after_a_switch):
    # Reported from a real installation: with enough dashboards the
    # sidebar is longer than the window, so the row somebody clicks sits
    # far down the page - and the history they asked for is drawn at the
    # top of a column they are no longer looking at. What they see is
    # the grey below it.
    assert after_a_switch["broughtIntoView"] == 1


def test_switching_dashboards_also_rewinds_a_scrolled_main_column(after_a_switch):
    # The other way the same page can be scrolled: where the panel does
    # get a height of its own, the column scrolls instead of the page,
    # and its offset outlives the switch just the same.
    assert after_a_switch["mainScrollTop"] == 0


# -- the dashboard the panel opens on ------------------------------------

# Which dashboard is showing when the panel is opened. The list beside
# it is in the sidebar's order (see `_SIDEBAR` above), and the opening
# choice has to be read off *that* list: reported from a real
# installation, where the panel always opened on the alphabetically
# first dashboard rather than on the one at the top of the sidebar.
_OPENING = _PANEL_SHAPE + """
const panels = {
  "a-attic": panel("a-attic", "Attic"),
  "b-garden": panel("b-garden", "Garden"),
  "c-test": panel("c-test", "Test", { show_in_sidebar: false }),
};
// This user dragged Garden above Attic. Everything the panel needs to
// know that comes from the browser, so both halves are answered here:
// `hass.panels` and this user's own arrangement.
const seeing = () => ({
  panels,
  locale: { language: "en" },
  callWS: async () => ({ value: { panelOrder: ["b-garden"], hiddenPanels: [] } }),
});

const opened = async (dashboards, hass) => {
  const el = new Panel();
  el._render = () => {};
  el._hass = hass;
  el._call = async (type) => (type === "dashboards" ? { dashboards } : {});
  const picked = [];
  el._select = async (key) => { picked.push(key); };
  await el._loadDashboards();
  return picked;
};

// As the server lists them: sorted by key, because that is all a server
// can do. The deleted one leads, so that a run which stopped filtering
// them out would answer "gone" and be caught.
const live = [
  { key: "gone", title: "Gone", exists: false },
  { key: "a-attic", title: "Attic", exists: true },
  { key: "b-garden", title: "Garden", exists: true },
];

const arranged = await opened(live, seeing());
const noSidebar = await opened(live, {});
const apartOnly = await opened(
  [
    { key: "gone", title: "Gone", exists: false },
    { key: "c-test", title: "Test", exists: true },
  ],
  seeing(),
);
const deadOnly = await opened(
  [{ key: "gone", title: "Gone", exists: false }],
  seeing(),
);

console.log(JSON.stringify({ arranged, noSidebar, apartOnly, deadOnly }));
"""


@pytest.fixture(scope="module")
def opening(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "opening", _OPENING)


def test_the_panel_opens_on_the_first_dashboard_in_its_own_list(opening):
    # Not "a-attic", which is what the server listed first and what the
    # panel used to open on. The list on the left starts with the one
    # this user dragged to the top of their sidebar, and a panel showing
    # a history belonging to the second row is a panel that ignored it.
    assert opening["arranged"] == ["b-garden"]


def test_without_a_readable_sidebar_it_opens_on_the_first_the_server_gave(opening):
    # No `hass.panels`, so there is no order to read - every render
    # before the first answer arrives is this case. The server's own
    # order stands, and a live dashboard still beats a deleted one.
    assert opening["noSidebar"] == ["a-attic"]


def test_one_that_is_not_in_the_sidebar_is_still_opened_on(opening):
    # Nothing is in this user's sidebar, so the fold below it is where
    # the only live dashboard is. Opening on the deleted one instead
    # would show a gravestone to somebody who has a dashboard.
    assert opening["apartOnly"] == ["c-test"]


def test_with_nothing_but_deleted_dashboards_one_of_those_is_opened(opening):
    # A history full of gravestones is exactly the history somebody
    # opens this tool with. An empty page would be the wrong answer.
    assert opening["deadOnly"] == ["gone"]


def test_the_bin_is_offered_on_a_version_made_by_hand_too(row_parts):
    # The one place the two controls part company. Renaming a
    # lightweight tag is refused by the server, so a pen there could only
    # ever produce that sentence; removing one is allowed, and has to be
    # offered, or a hand-made tag would hold its number for ever.
    assert row_parts["binOnAnnotated"] is True
    assert row_parts["binOnByHand"] is True


def test_the_bin_names_the_version_it_would_remove(row_parts):
    assert row_parts["binCarriesTheName"] is True


def test_the_bin_is_revealed_by_the_same_class_as_the_pen(row_parts):
    # The stylesheet reveals `.pen` from a class on whatever holds it,
    # rather than from a list of the buttons that exist - the comment
    # there says why, and the failure mode of a fourth place forgetting
    # itself is silent invisibility. So the bin carries that class too
    # instead of earning a fifth selector.
    assert row_parts["binIsRevealedLikeThePen"] is True


_REMOVE_VERSION = """
// Four removals through one helper, because only three things differ
// between them: the version, the preview the server answers, and how
// the dialog is closed. Written out four times first, and that put
// fifteen lines of identical scaffolding around each of the facts the
// tests are actually about - a new stub or a changed `_call` signature
// would have had to be repeated four times by hand.
const shared = [
  { name: "dash/v1.0.2", title: "Third", description: "a note",
    revision: "c", annotated: true, automatic: false },
];

async function tryRemoval(name, answer, closeAs) {
  const panel = new Panel();
  // Handed in, because `attachShadow()` in the prelude answers `{}` and
  // panel.js throws that answer away - so `this.shadowRoot` is
  // undefined in Node. Every scenario in this file that touches a
  // dialog does this.
  panel.shadowRoot = node();
  panel._render = () => {};
  panel._selected = "dash";
  panel._versions = shared;
  panel._refresh = async () => {};
  const calls = [];
  panel._call = (type, extra) =>
    new Promise((resolve) => calls.push({ type, extra, resolve }));

  const running = panel._removeVersion(name);
  await settle();
  const asked = { ...calls[0] };
  calls[0].resolve(answer);
  await settle();

  const dialog = panel.shadowRoot.querySelector("dialog.remove");
  // Read before the dialog is closed. The stand-in does not clear it,
  // but a body read after `close()` is the shape in which a negative
  // assertion goes quietly vacuous, so both sides read it the same way.
  const body = dialog.querySelector(".body").innerHTML;
  dialog.returnValue = closeAs;
  dialog.close();
  await settle();

  const confirmed = calls[1] ? { ...calls[1] } : null;
  if (calls[1]) calls[1].resolve({ applied: true, name });
  await running;
  return { asked, body, confirmed, calls: calls.length };
}

// Highest and described, confirmed.
const first = await tryRemoval(
  "dash/v1.0.2",
  { applied: false, name: "dash/v1.0.2", title: "Third", description: "a note",
    revision: "c", automatic: false, highest: true },
  "remove",
);
// Automatic and returning, cancelled - the negative case for the
// number sentence and the positive one for re-tagging.
const second = await tryRemoval(
  "dash/v1.0.2",
  { applied: false, name: "dash/v1.0.2", title: "Third", description: "",
    revision: "c", automatic: true, highest: false, returns: true },
  "cancel",
);
// Automatic but NOT the day the next save would close - found on a real
// screen. The old panel hung the bullet on `automatic` alone and told
// this version it would be re-created, which was false.
const midway = await tryRemoval(
  "dash/v0.0.3",
  { applied: false, name: "dash/v0.0.3", title: "7 September 2026",
    description: "", revision: "m", automatic: true, highest: false,
    returns: false },
  "cancel",
);
// A hand-made lightweight tag: no title, no description, nothing that
// would come back. The version `bin()` exists to extend the offer to.
const wordless = await tryRemoval(
  "dash/by-hand",
  { applied: false, name: "dash/by-hand", title: "", description: "",
    revision: "z", automatic: false, highest: false },
  "cancel",
);

console.log(JSON.stringify({
  asked: { type: first.asked.type, extra: first.asked.extra },
  confirmed: first.confirmed
    && { type: first.confirmed.type, extra: first.confirmed.extra },
  saysTheNumberComesFree: first.body.includes("Version number freed"),
  hidesTheNumberSentence: !second.body.includes("Version number freed"),
  // The number itself, not a sentence about it. Matched on the markup
  // so a bullet that lost the `<strong>` and said "the next patch will
  // reuse it" would fail here rather than read as a pass.
  namesTheFreedNumber: first.body.includes("reuse <strong>v1.0.2</strong>"),
  saysTheStateStays: first.body.includes("History is preserved"),
  namesTheVersion: first.body.includes("Third"),
  showsTheDescription: first.body.includes("a note"),
  labelsTheDescription: first.body.includes("<strong>Description:</strong>"),
  callsAfterCancel: second.calls,
  firstSaysAutomatic: first.body.includes("Automatic re-tagging"),
  secondSaysAutomatic: second.body.includes("Automatic re-tagging"),
  // The one that matters: automatic, but not the day the next save
  // would close. Both halves are read from the same body, so a panel
  // that dropped the bullet altogether fails `secondSaysAutomatic`
  // rather than passing this one for the wrong reason.
  midwaySaysAutomatic: midway.body.includes("Automatic re-tagging"),
  midwayStillNamesTheVersion: midway.body.includes("7 September 2026"),
  // A hand-made tag has no title, so the head is the number alone and
  // the lead stops at the tag. Both halves are checked: a head that
  // rendered "by-hand — undefined" would pass the second on its own.
  wordlessHeadIsTheNumberAlone: wordless.body.includes("<strong>by-hand</strong>"),
  wordlessNamesOnlyTheTag: wordless.body.includes("only deletes the tag:"),
  // Matched on "its title" rather than the whole clause: the lead reads
  // ", its title and its description" with both and " and its title"
  // with one, so a matcher tied to either phrasing would go quiet the
  // moment the other one appeared.
  wordlessHidesTheWordsParagraph: !wordless.body.includes("its title"),
  // Matched on the class the description actually carries. It was
  // `muted` until the words moved up beside the number on 2026-09-09
  // and became `why` - and this assertion went on passing, because
  // nothing in this dialog says `muted` any more. A negative matcher
  // tied to a class the code no longer emits is always true.
  describedKeepsLineBreaksInTheDialog:
    first.body.includes('<span class="why typed"><strong>Description:'),
  wordlessHasNoDescriptionParagraph: !wordless.body.includes('class="why typed"'),
  wordlessHasNoDescriptionLabel: !wordless.body.includes("Description:"),
}));
"""


@pytest.fixture(scope="module")
def removing(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "removing", _REMOVE_VERSION)


def test_the_dialog_is_filled_from_a_preview_the_server_answered(removing):
    # Asked without confirm first, exactly as `_forget` does: the panel
    # must not word the loss itself, and the words it shows are the ones
    # the server read off the tag a moment ago.
    assert removing["asked"]["type"] == "remove_version"
    assert removing["asked"]["extra"] == {
        "dashboard": "dash",
        "name": "dash/v1.0.2",
    }
    assert removing["namesTheVersion"] is True
    assert removing["saysTheStateStays"] is True


def test_the_dialog_shows_the_description_that_would_be_lost(removing):
    # The one string here that is genuinely unrecoverable, and until now
    # it appeared in neither the dialog nor the log - only its presence
    # as a boolean decided whether a paragraph was shown at all. Read
    # rather than taken on faith, as the FAQ's "there to be read rather
    # than clicked through" promises. Since 2026-09-09 it sits beside
    # the number rather than among the consequences, under a label of
    # its own - it says what the version *is*, and between the note and
    # its list it cut that sentence off from its own bullets.
    assert removing["showsTheDescription"] is True
    assert removing["labelsTheDescription"] is True
    assert removing["wordlessHasNoDescriptionLabel"] is True


def test_the_dialog_says_the_number_comes_free_where_it_does(removing):
    # The one sentence in this dialog somebody acts on. It comes from the
    # server's `highest`, never from the panel comparing numbers - that
    # calculation lives in versions.py by decision 13. Both halves of
    # the name are checked: a panel that printed this sentence
    # unconditionally, or worked it out itself from `this._versions`,
    # would pass the positive half alone.
    assert removing["saysTheNumberComesFree"] is True
    assert removing["hidesTheNumberSentence"] is True
    assert removing["describedKeepsLineBreaksInTheDialog"] is True
    # And it spells the number out. "That number is free again" made a
    # reader look up which number that was, on the row they had just
    # left; the bullet names `v1.0.2` instead.
    assert removing["namesTheFreedNumber"] is True


def test_the_automatic_paragraph_shows_only_where_it_applies(removing):
    # `facts.automatic` has the same shape as `facts.highest`: a
    # paragraph that only one of the two previews should carry. The
    # first run answers `automatic: false`, the second `automatic:
    # true`, so a panel that rendered this unconditionally - or never
    # rendered it at all - is caught in one direction or the other.
    assert removing["firstSaysAutomatic"] is False
    assert removing["secondSaysAutomatic"] is True


def test_a_day_mark_that_would_not_come_back_is_not_promised_one(removing):
    # Found on a real screen on 2026-09-09, on dh-probe: `v0.0.3` marks
    # 7 September, seven states from the 8th sit behind it, and the
    # dialog told it that saving would create it again. It never would -
    # `end_of_previous_day` finds the most recent earlier day, so at the
    # next save that is the 8th and never the 7th.
    #
    # The bullet therefore hangs on `returns`, which only the server can
    # answer, and not on `automatic`, which the panel can see. The third
    # run is automatic with `returns: false`: the bullet stays away, and
    # the rest of the dialog is unaffected.
    assert removing["midwaySaysAutomatic"] is False
    assert removing["midwayStillNamesTheVersion"] is True


def test_confirming_sends_confirm_and_nothing_else_changes_hands(removing):
    assert removing["confirmed"]["type"] == "remove_version"
    assert removing["confirmed"]["extra"] == {
        "dashboard": "dash",
        "name": "dash/v1.0.2",
        "confirm": True,
    }


def test_cancelling_sends_no_second_call(removing):
    # The preview is a read, so it happens either way; what must not
    # happen is the write. One call, not two.
    assert removing["callsAfterCancel"] == 1


def test_the_wordless_lightweight_tag_claims_nothing_it_does_not_have(removing):
    # A hand-made tag has neither a title nor a description - the very
    # version `bin()` exists to extend the offer to. Three branches at
    # once: the head is the number alone rather than a number followed
    # by an em dash and nothing, the lead stops at "the tag" instead of
    # naming words that are not there, and no description is rendered.
    # The dialog must not claim a loss that is not real.
    assert removing["wordlessHeadIsTheNumberAlone"] is True
    assert removing["wordlessNamesOnlyTheTag"] is True
    assert removing["wordlessHidesTheWordsParagraph"] is True
    assert removing["wordlessHasNoDescriptionParagraph"] is True


_CARD_DIFF_PILL = """
const el = new Panel();
el._render = () => {};
el._changes = [{ revision: "a", previous: "b" }];
el._explanation = { groups: [], note: "", diff: "-old\\n+new" };
el._undo = null;

const html = el._renderDetail(el._changes[0]);
console.log(JSON.stringify({ html }));
"""


@pytest.fixture(scope="session")
def card_diff_pill(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "card_diff_pill", _CARD_DIFF_PILL)


def test_the_cards_technical_details_summary_carries_the_pill_glyph(card_diff_pill):
    # The redesign turns the native triangle into a pill with a `</>`
    # glyph before the label; the label text itself does not change, so
    # the existing progressive-expand tests (which grep for exactly
    # "Technical details") keep passing unmodified.
    assert '<span class="glyph">&lt;/&gt;</span> Technical details' in card_diff_pill["html"]
    assert 'details class="raw"' in card_diff_pill["html"]


_ACTION_BAR = """
const el = new Panel();
el._render = () => {};
el._changes = [
  { revision: "a", previous: "b", same_as_now: false, timestamp: 20 },
  { revision: "b", previous: "c", same_as_now: false, timestamp: 10 },
  { revision: "c", previous: null, same_as_now: false, timestamp: 5 },
];
el._explanation = { groups: [], note: "" };

// Undo available, both replace candidates exist.
el._undo = { available: true, equals_state_before: false };
const withBoth = el._renderDetail(el._changes[0]);

// Undo refused: no undo button, replace candidates unaffected.
el._undo = { available: false, reason: "no reason given" };
const withoutUndo = el._renderDetail(el._changes[0]);

// The oldest loaded change has no previous at all: no replace trigger,
// only the version button - matching today's behaviour exactly.
const first = el._renderDetail(el._changes[2]);

console.log(JSON.stringify({ withBoth, withoutUndo, first }));
"""


@pytest.fixture(scope="session")
def action_bar(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "action_bar", _ACTION_BAR)


def test_the_action_bar_carries_version_undo_and_replace_together(action_bar):
    html = action_bar["withBoth"]
    assert '<div class="action-bar">' in html
    assert 'data-version="a"' in html
    assert 'data-undo="a"' in html
    assert 'data-replace="a"' in html
    assert "Replace the whole dashboard…" in html


def test_the_replace_trigger_is_absent_when_undo_is_refused_but_visible_anyway(action_bar):
    # Replace does not depend on Undo being available - they are two
    # independent offers in the same bar.
    html = action_bar["withoutUndo"]
    assert "data-undo=" not in html
    assert 'data-replace="a"' in html


def test_the_first_recorded_change_offers_no_replace_trigger(action_bar):
    # Unchanged from before this redesign: `_renderDetail`'s "no
    # previous" branch never called `_renderSetBack`, so it must never
    # call `_replaceCandidates` either.
    html = action_bar["first"]
    assert "data-replace=" not in html
    assert 'data-version="c"' in html


_OPEN_REPLACE_BOTH = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [
  { revision: "a", previous: "b", same_as_now: false, timestamp: 20 },
  { revision: "b", previous: "c", same_as_now: false, timestamp: 10 },
];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();
// Not part of what this scenario measures - `_openReplace` reloads the
// history after a successful write the same way `_confirm` does, and
// that reload runs through the same `_call` stub. Without this the
// scenario's own manual, resolve-by-hand `_call` would leave that
// reload's requests uncollected forever and `await done` below would
// never settle - the same reason several `_confirm`-flow scenarios
// earlier in this file stub it out too.
el._reloadAfterWrite = async () => null;

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const done = el._openReplace("a");
await settle();
const firstBatch = calls.map((c) => ({ type: c.type, extra: c.extra }));

calls[0].resolve({ preview: "-a\\n+b", explanation: { groups: [], note: "" } });
calls[1].resolve({ preview: "-c\\n+d", explanation: { groups: [], note: "" } });
await settle();

const dialog = el.shadowRoot.querySelector("dialog.replace");
const choice = dialog.querySelector("[data-replace-choice]");
const afterOpen = { bodyHtml: dialog.querySelector(".body").innerHTML };

// The stand-in caches one stand-in node per selector *string*, shared
// tree-wide, not one per real element - so both radios `_openReplace`
// builds via `choice.querySelectorAll('input[name="replace-target"]')`
// collapse onto the single node cached under that selector, and that
// is where `addEventListener("change", ...)` actually lands - not on
// `choice` itself. Read via the same selector the production code
// queries with, not through `choice._on` directly.
const radio = choice.querySelector('input[name="replace-target"]');
radio._on.change?.({ target: { value: "1" } });
const afterSwitch = { bodyHtml: dialog.querySelector(".body").innerHTML, calls: calls.length };

dialog.close("apply");
await settle();
const writeCall = calls[2] ? { type: calls[2].type, extra: calls[2].extra } : null;
calls[2]?.resolve({ applied: true });
await done;

console.log(JSON.stringify({ firstBatch, afterOpen, afterSwitch, writeCall }));
"""


@pytest.fixture(scope="session")
def open_replace_both(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "open_replace_both", _OPEN_REPLACE_BOTH)


def test_both_replace_previews_are_fetched_in_parallel(open_replace_both):
    # Not one after the other on radio click: both restore_state
    # previews go out together when the overlay opens.
    types = [c["type"] for c in open_replace_both["firstBatch"]]
    assert types == ["restore_state", "restore_state"]
    revisions = {c["extra"]["revision"] for c in open_replace_both["firstBatch"]}
    assert revisions == {"a", "b"}
    assert all(c["extra"]["confirm"] is False for c in open_replace_both["firstBatch"])


def test_switching_the_replace_radio_costs_no_extra_request(open_replace_both):
    assert "+b" in open_replace_both["afterOpen"]["bodyHtml"]
    assert "+d" in open_replace_both["afterSwitch"]["bodyHtml"]
    assert open_replace_both["afterSwitch"]["calls"] == 2


def test_confirming_the_replace_writes_the_selected_candidate(open_replace_both):
    # `_replaceCandidates` orders "before" (revision "b") first and
    # "after" (revision "a", the change itself) second; the radio was
    # switched to index 1 - "after" - before Apply, matching the "+d"
    # preview `test_switching_the_replace_radio_costs_no_extra_request`
    # already confirms is on screen at that point.
    assert open_replace_both["writeCall"] == {
        "type": "restore_state",
        "extra": {"dashboard": "dash", "revision": "a", "confirm": True},
    }


_OPEN_REPLACE_SINGLE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
// Only "after" applies: this is the newest change and its predecessor
// is already known to be today's live state.
el._changes = [{ revision: "a", previous: "b", same_as_now: false }];
el._changeAt = (rev) => rev === "b" ? { revision: "b", same_as_now: true } : el._changes.find((c) => c.revision === rev) || null;
el.shadowRoot = node();
el._recorded = () => Promise.resolve();

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const done = el._openReplace("a");
await settle();
calls[0].resolve({ preview: "-a\\n+b", explanation: { groups: [], note: "" } });
await settle();

const dialog = el.shadowRoot.querySelector("dialog.replace");
const choiceHtml = dialog.querySelector("[data-replace-choice]").innerHTML;

dialog.close("cancel");
await done;

console.log(JSON.stringify({ callCount: calls.length, choiceHtml }));
"""


@pytest.fixture(scope="session")
def open_replace_single(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "open_replace_single", _OPEN_REPLACE_SINGLE)


def test_a_single_replace_candidate_skips_the_radio_choice(open_replace_single):
    # Only one option: no server round trip wasted on a choice with one
    # answer, and nothing that reads as a UI asking a question with
    # only one possible reply.
    assert open_replace_single["callCount"] == 1
    assert open_replace_single["choiceHtml"] == ""


_UNDO_INTRO = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a" }, { revision: "b" }, { revision: "c" }];
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => calls.push({ type, extra, resolve }));

const done = el._undoChange("a");
await settle();
calls[0].resolve({ preview: "-x\\n+y", explanation: { groups: [], note: "" } });
await settle();

const dialog = el.shadowRoot.querySelector("dialog.confirm");
const bodyHtml = dialog.querySelector(".body").innerHTML;
const applyLabel = dialog
  .querySelector(".actions button[value=\\"apply\\"]").textContent;
dialog.close("cancel");
await done;

console.log(JSON.stringify({ bodyHtml, applyLabel }));
"""


@pytest.fixture(scope="session")
def undo_intro(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "undo_intro", _UNDO_INTRO)


def test_the_undo_dialogs_button_says_undo_not_apply(undo_intro):
    # The dialog is shared by four flows, so its button used to read
    # "Apply" in all of them - the one word that says nothing about
    # which of the four you are in. The last place somebody can notice
    # they opened the wrong one is the button they are about to press.
    assert undo_intro["applyLabel"] == "Undo this change"


def test_the_consequence_comes_before_the_itemised_account(undo_intro):
    # "Puts this change back and keeps the 2 changes made since" is the
    # answer to "what am I about to do"; the card-by-card list under
    # "What applying this does" is the detail it summarises. Printed
    # after the list it read as a stray line nobody could place.
    body = undo_intro["bodyHtml"]
    assert body.index("Puts this change back") < body.index("What applying this does")


def test_the_undo_dialog_carries_the_kept_since_sentence(undo_intro):
    # Moved out of the card (design handoff point 2): the reader sees
    # this sentence at the point they are asked to confirm, not before.
    # "a" is _changes[0], the newest of the three loaded changes, so
    # nothing was made since it - the sentence stays plain, with no
    # "and keeps" clause (the fix for a bug that used to invert this:
    # a prior version of this assertion expected "2" here, which was
    # the count of *older* loaded changes, not newer ones).
    assert undo_intro["bodyHtml"].count("Puts this change back.") == 1
    assert "and keeps" not in undo_intro["bodyHtml"]


_UNDO_INTRO_OLDEST = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a" }, { revision: "b" }, { revision: "c" }];
el.shadowRoot = node();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => calls.push({ type, extra, resolve }));

const done = el._undoChange("c");
await settle();
calls[0].resolve({ preview: "-x\\n+y", explanation: { groups: [], note: "" } });
await settle();

const dialog = el.shadowRoot.querySelector("dialog.confirm");
const bodyHtml = dialog.querySelector(".body").innerHTML;
dialog.close("cancel");
await done;

console.log(JSON.stringify({ bodyHtml }));
"""


@pytest.fixture(scope="session")
def undo_intro_oldest(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "undo_intro_oldest", _UNDO_INTRO_OLDEST)


def test_the_undo_dialog_counts_changes_made_since_the_oldest_loaded_change(
    undo_intro_oldest,
):
    # "c" is _changes[2], the oldest of the three loaded changes - two
    # newer changes ("a" and "b") were made since it. This is the case
    # that catches the inverted formula: the buggy version reported
    # this._changes.length - 1 - made, the count of *older* loaded
    # changes (0 here), not newer ones (2).
    assert (
        "Puts this change back and keeps the 2 changes made since."
        in undo_intro_oldest["bodyHtml"]
    )


# -- when the panel has to offer the way into the sidebar -------------------
#
# Home Assistant hides its sidebar below 870px and expects the page to
# provide the button. The condition is not only `narrow`: pinning the
# sidebar away changes it too, and it arrives through `hass`, which is
# assigned again and again without ever drawing.

_HARNESS_MENU = """
const make = () => {
  const p = new Panel();
  p._renders = 0;
  p._render = () => { p._renders += 1; };
  p._listen = () => {};
  // As if a first picture had been drawn: the setters below only redraw
  // once there is something to redraw.
  p.shadowRoot = { firstChild: {} };
  // So that assigning `hass` does not start loading dashboards.
  p._loaded = true;
  return p;
};

const asks = (hass, narrow) => {
  const p = make();
  p._hass = hass;
  p._narrow = narrow;
  return p._showsMenuButton();
};

// A dock change while the window stays wide still has to reach the bar,
// and an ordinary state update must not redraw the whole page.
const live = make();
live._hass = { dockedSidebar: "docked" };
live._menuShown = false;
live.hass = { dockedSidebar: "always_hidden" };
const drewOnDockChange = live._renders;
live.hass = { dockedSidebar: "always_hidden", states: {} };
const drewAgainOnNoChange = live._renders - drewOnDockChange;

console.log(JSON.stringify({
  narrowAlone: asks({}, true),
  pinnedAway: asks({ dockedSidebar: "always_hidden" }, false),
  wideAndDocked: asks({ dockedSidebar: "docked" }, false),
  kioskBeatsBoth: asks({ kioskMode: true, dockedSidebar: "always_hidden" }, true),
  withoutAnyKioskFlag: asks({ dockedSidebar: "always_hidden" }, false),
  drewOnDockChange,
  drewAgainOnNoChange,
}));
"""


@pytest.fixture(scope="module")
def menu(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "menu", _HARNESS_MENU)


def test_the_menu_button_shows_when_the_window_is_narrow(menu):
    assert menu["narrowAlone"] is True


def test_the_menu_button_shows_when_the_sidebar_is_pinned_away(menu):
    # Home Assistant's own rule, and the half that is easy to forget:
    # a wide window with `always_hidden` has no sidebar to click either.
    assert menu["pinnedAway"] is True


def test_the_menu_button_stays_away_where_the_sidebar_is(menu):
    assert menu["wideAndDocked"] is False


def test_kiosk_mode_beats_both(menu):
    assert menu["kioskBeatsBoth"] is False


def test_an_installation_without_kiosk_mode_still_gets_the_button(menu):
    # The one deliberate difference from Home Assistant's code, which
    # writes `false === kioskMode` because it reads the flag from a
    # context that always has one. Off `hass` it is simply absent, and
    # `=== false` would hide the button for everybody.
    assert menu["withoutAnyKioskFlag"] is True


def test_pinning_the_sidebar_away_redraws_the_bar(menu):
    # `set hass` runs on every state change in the house and never drew.
    # Without this the button appears only after something else happens
    # to redraw the page.
    assert menu["drewOnDockChange"] == 1


def test_an_ordinary_state_update_does_not_redraw(menu):
    # And the other side of it: comparing the condition rather than
    # rendering on every assignment, or the panel repaints per event.
    assert menu["drewAgainOnNoChange"] == 0


# -- one column: which one, and what a tap means ---------------------------
#
# `_pane` is read by CSS alone, so none of this is visible in a
# screenshot - and the one failure that matters is a race: the panel
# picks a dashboard for you at load time, and while that request is in
# flight the list is already on screen and clickable.

_HARNESS_PANE = """
// 1. A tap during the automatic first selection must not be undone by it.
const p = new Panel();
p._render = () => {};
p._loadSidebar = async () => {};
const calls = [];
p._call = (type, extra) =>
  new Promise((resolve, reject) => calls.push({ type, extra, resolve, reject }));
const find = (type, dashboard) =>
  calls.find((c) => c.type === type && (!dashboard || c.extra?.dashboard === dashboard));

const loading = p._loadDashboards();
await settle();
find("dashboards").resolve({
  dashboards: [{ key: "a", exists: true }, { key: "b", exists: true }],
});
await settle();
// `_select("a")` is in flight. The list is drawn and can be tapped.
const paneWhileLoading = p._pane;
p._pick("b");
const paneRightAfterTap = p._pane;
for (const type of ["history", "versions"]) {
  find(type, "a")?.resolve({ changes: [], versions: [] });
  find(type, "b")?.resolve({ changes: [], versions: [] });
}
await settle();
await loading;
const paneAfterItAllSettled = p._pane;

// 2. Tapping the row that is already selected only switches columns.
const q = new Panel();
q._render = () => {};
const qCalls = [];
q._call = (type, extra) => new Promise((resolve) => qCalls.push({ type, extra, resolve }));
q._selected = "a";
q._query = "kept";
q._pane = "list";
q._pick("a");
const sameRow = { pane: q._pane, calls: qCalls.length, query: q._query };
q._pick("b");
const otherRow = { pane: q._pane, calls: qCalls.length, query: q._query };

console.log(JSON.stringify({
  paneWhileLoading, paneRightAfterTap, paneAfterItAllSettled, sameRow, otherRow,
}));
"""


@pytest.fixture(scope="module")
def pane(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "pane", _HARNESS_PANE)


def test_the_automatic_first_pick_stays_on_the_list(pane):
    # Wide, the preselection keeps the second column from being empty.
    # Narrow, it would drop somebody into a dashboard they never chose.
    assert pane["paneWhileLoading"] == "list"


def test_a_tap_during_the_first_pick_wins(pane):
    # The race this test exists for: `_loadDashboards` awaits `_select`,
    # and the list is clickable throughout that await. Setting the pane
    # after the await put the panel back on the list under the finger
    # of somebody who had already chosen.
    assert pane["paneRightAfterTap"] == "detail"
    assert pane["paneAfterItAllSettled"] == "detail"


def test_tapping_the_selected_row_asks_the_server_for_nothing(pane):
    # `_select` clears the search word and refetches. Running it for the
    # row that is already selected turns "back, then in again" into a
    # reload with a second of grey in the middle - which is the opposite
    # of what the back arrow promises.
    assert pane["sameRow"] == {"pane": "detail", "calls": 0, "query": "kept"}


def test_tapping_another_row_is_still_a_full_switch(pane):
    # Two calls: history and versions, as `_select` has asked since
    # initiative G.
    assert pane["otherRow"] == {"pane": "detail", "calls": 2, "query": ""}




_FORGET_LOCKS = """
const el = new Panel();
el._render = () => {};
el.shadowRoot = node();
el._selected = "kitchen";
el._dashboards = [{ key: "kitchen", title: "Kitchen" }];
// The dialog is not what is under test here; its answer is.
el._answerFrom = () => Promise.resolve("forget");
el._loadSidebar = () => Promise.resolve();

let release;
const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  if (type === "forget" && extra.confirm) {
    // Held open, which is the whole point: everything below happens
    // while the rewrite is still running.
    return new Promise((resolve) => { release = resolve; });
  }
  if (type === "forget") {
    return Promise.resolve({ states: 3, described: 0, first: 1000, last: 2000 });
  }
  if (type === "dashboards") return Promise.resolve({ dashboards: [] });
  return Promise.resolve({});
};

const running = el._forget();
await settle();
await settle();

const whileRunning = {
  locked: !!el._forgetting,
  key: el._forgetting?.key ?? null,
  title: el._forgetting?.title ?? null,
  phase: el._forgetting?.phase ?? null,
};

// A step of the rewrite, as the bus delivers it.
el._onForgetting({
  data: { dashboard: "kitchen", phase: "rewriting", done: 100, total: 782 },
});
const counted = {
  phase: el._forgetting?.phase ?? null,
  done: el._forgetting?.done ?? null,
  total: el._forgetting?.total ?? null,
};

// Another dashboard's progress, which this page did not start.
const heardBefore = el._forgetting?.heard ?? null;
el._onForgetting({
  data: { dashboard: "garden", phase: "cleaning", done: 0, total: 0 },
});
const ignoredOther = {
  phase: el._forgetting?.phase ?? null,
  done: el._forgetting?.done ?? null,
  untouched: (el._forgetting?.heard ?? null) === heardBefore,
};

release({ applied: true, removed: 5 });
await running;
const afterwards = { locked: !!el._forgetting };

// And the same once more, with the call failing: a lock nobody can
// leave is worse than no lock.
el.shadowRoot = node();
el._selected = "kitchen";
el._dashboards = [{ key: "kitchen", title: "Kitchen" }];
el._call = (type, extra) => {
  if (type === "forget" && extra.confirm) return Promise.reject(new Error("boom"));
  if (type === "forget") {
    return Promise.resolve({ states: 1, described: 0, first: 1, last: 2 });
  }
  if (type === "dashboards") return Promise.resolve({ dashboards: [] });
  return Promise.resolve({});
};
await el._forget();
const afterFailure = { locked: !!el._forgetting };

console.log(JSON.stringify({
  whileRunning, counted, ignoredOther, afterwards, afterFailure,
}));
"""


@pytest.fixture(scope="session")
def forget_locks(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "forget_locks", _FORGET_LOCKS)


def test_the_page_is_locked_while_the_rewrite_runs(forget_locks):
    # Not decoration. Measured on the test bench on 2026-09-18: the same
    # forget takes 24 s undisturbed and 76 s while this panel keeps
    # asking questions, because the rewrite and every answer come out of
    # one Python interpreter. Taking the controls away is what makes it
    # finish three times sooner.
    assert forget_locks["whileRunning"] == {
        "locked": True,
        "key": "kitchen",
        "title": "Kitchen",
        "phase": "rewriting",
    }


def test_the_lock_counts_what_the_rewrite_reports(forget_locks):
    # A spinner that stands still for a minute is indistinguishable from
    # one that is stuck, and somebody who cannot tell presses reload -
    # in the middle of the one operation that rewrites history.
    assert forget_locks["counted"] == {"phase": "rewriting", "done": 100, "total": 782}


def test_another_dashboards_progress_does_not_touch_this_lock(forget_locks):
    # The event reaches every open panel. A second tab merely watching
    # must not have its own lock repainted by somebody else's rewrite -
    # and `heard` least of all, since a stale one is what the silence
    # warning reads.
    assert forget_locks["ignoredOther"] == {
        "phase": "rewriting",
        "done": 100,
        "untouched": True,
    }


def test_the_lock_is_released_whatever_happens(forget_locks):
    # Both ways out, and the second is the one that matters: a lock left
    # standing by a failed call leaves somebody with a spinner and no way
    # back except the reload this whole screen exists to prevent.
    assert forget_locks["afterwards"] == {"locked": False}
    assert forget_locks["afterFailure"] == {"locked": False}


_LOCK_SCREEN = """
const el = new Panel();
el.shadowRoot = node();
// The module starts loading its parts on import; STYLE and escape are
// undefined until that settles, and a lock screen built too early would
// throw where nobody is watching.
for (let i = 0; i < 50; i++) await settle();

el._forgetting = {
  key: "kitchen",
  title: "Kitchen <script>alert(1)</script>",
  phase: "rewriting",
  done: 100,
  total: 782,
  heard: Date.now(),
};
const screen = el._renderLock();

el._forgetting.heard = Date.now() - 120000;
const afterSilence = el._renderLock();

el._forgetting.heard = Date.now();
el._forgetting.phase = "cleaning";
el._forgetting.total = 0;
const uncounted = el._renderLock();

// And the render that puts it there, which must not bind anything.
el._render();
const painted = el.shadowRoot.innerHTML;

console.log(JSON.stringify({
  names: screen.includes("Kitchen"),
  escaped: !screen.includes("<script>alert"),
  counted: screen.includes("100") && screen.includes("782"),
  phrase: screen.includes("Rewriting the recorded states"),
  noControls: !/data-[a-z-]+=/i.test(screen),
  quietYet: screen.includes("reload it"),
  doubtsAfterSilence: afterSilence.includes("reload it"),
  uncountedHasNoNumbers: !/\\d+ of \\d+/.test(uncounted),
  paintedTheLock: painted.includes('class="lockbox"'),
  paintedNoLayout: !painted.includes('class="layout"'),
  hasRing: screen.includes('class="ring"'),
  // The ring belongs under the wording, not over it: the shared
  // SPINNER is absolutely positioned for the main column and left the
  // text stranded when it was used here.
  ringAfterWords: screen.indexOf('class="ring"') > screen.indexOf('class="muted"'),
  noVeil: !screen.includes('class="spin"'),
}));
"""


@pytest.fixture(scope="session")
def lock_screen(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "lock_screen", _LOCK_SCREEN)


def test_the_lock_screen_says_what_is_happening(lock_screen):
    # Built for real rather than read as source: STYLE and `escape` are
    # loaded asynchronously, and a lock screen that throws while building
    # leaves a blank page in the one moment somebody is watching hardest.
    assert lock_screen["names"] is True
    assert lock_screen["counted"] is True
    assert lock_screen["phrase"] is True
    # A dashboard title is somebody's own text and goes through `escape`
    # like every other one.
    assert lock_screen["escaped"] is True


def test_the_lock_screen_offers_nothing_to_click(lock_screen):
    # The point of the screen, and the measured one: markup that is not
    # there cannot start a request that competes with the rewrite for the
    # same interpreter. Not disabled buttons - no buttons.
    assert lock_screen["noControls"] is True
    assert lock_screen["paintedTheLock"] is True
    assert lock_screen["paintedNoLayout"] is True


def test_the_lock_screen_turns_its_ring_below_the_words(lock_screen):
    # The shared SPINNER is `position: absolute; inset: 0` with a veil,
    # built to lie over the main column. Dropped into the lock screen it
    # put the ring at the top of the page and left the wording halfway
    # down - seen in a screenshot on 2026-09-18, after the tests had
    # been green for hours. So the ring is asked for by position here,
    # not merely by presence.
    assert lock_screen["hasRing"] is True
    assert lock_screen["ringAfterWords"] is True
    assert lock_screen["noVeil"] is True


def test_the_lock_screen_admits_when_it_stops_hearing(lock_screen):
    # It never claims to know more than it does: while steps arrive it
    # shows them, and after a minute of silence it says the page can no
    # longer tell slow from stuck - which is the honest version of the
    # reload somebody would press anyway.
    assert lock_screen["quietYet"] is False
    assert lock_screen["doubtsAfterSilence"] is True


def test_a_phase_without_numbers_shows_none(lock_screen):
    # `cleaning` reports no count, because the collection walks the whole
    # object store and reports nothing back. "0 of 0" would be a lie
    # dressed as precision.
    assert lock_screen["uncountedHasNoNumbers"] is True


_LOCK_KEEPS_QUIET_WATCH = """
const el = new Panel();
el.shadowRoot = node();
for (let i = 0; i < 50; i++) await settle();

// Hold every timer the panel asks for, so the silence can be made to
// fall due without waiting a real minute for it.
const timers = [];
const realSetTimeout = globalThis.setTimeout;
globalThis.setTimeout = (fn, ms) => {
  // `settle` uses setTimeout too; only the long waits are the panel's.
  if (ms && ms > 1000) { timers.push({ fn, ms }); return timers.length; }
  return realSetTimeout(fn, ms);
};
globalThis.clearTimeout = (id) => { if (timers[id - 1]) timers[id - 1].cleared = true; };

let release;
const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  if (type === "forget" && extra.confirm) {
    return new Promise((resolve) => { release = resolve; });
  }
  if (type === "forget") {
    return Promise.resolve({ states: 1, described: 0, first: 1, last: 2 });
  }
  if (type === "dashboards") return Promise.resolve({ dashboards: [] });
  return Promise.resolve({});
};
el._loadSidebar = () => Promise.resolve();
// Closes the dialog, which is what the real `_answerFrom` ends up doing:
// it waits for `close`. Left open, the stand-in answers `dialog[open]`
// for ever and `_render` draws nothing at all - a test that would then
// be measuring its own stub.
el._answerFrom = (dialog) => { dialog.open = false; return Promise.resolve("forget"); };
el._selected = "kitchen";
el._dashboards = [{ key: "kitchen", title: "Kitchen" }];

const running = el._forget();
await settle();
await settle();

// A watch has to exist at all, or nothing will ever redraw the screen
// once the reports stop - which is precisely when the notice is needed.
const armed = { waiting: timers.filter((t) => !t.cleared).length };

// Let the silence fall due: the panel heard nothing for over a minute.
el._forgetting.heard = Date.now() - 120000;
const pending = timers.filter((t) => !t.cleared);
pending.forEach((t) => t.fn());
const painted = el.shadowRoot.innerHTML;
const doubts = painted.includes("reload it");

// A fresh report must restart the watch rather than leave a stale one.
timers.length = 0;
el._onForgetting({
  data: { dashboard: "kitchen", phase: "rewriting", done: 5, total: 10 },
});
const rearmed = { waiting: timers.filter((t) => !t.cleared).length };

release({ applied: true, removed: 1 });
await running;
const afterwards = {
  locked: !!el._forgetting,
  leftRunning: timers.filter((t) => !t.cleared).length,
};

globalThis.setTimeout = realSetTimeout;
console.log(JSON.stringify({ armed, doubts, rearmed, afterwards }));
"""


@pytest.fixture(scope="session")
def lock_quiet_watch(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "lock_quiet_watch", _LOCK_KEEPS_QUIET_WATCH)


def test_the_lock_watches_for_its_own_silence(lock_quiet_watch):
    # The notice is worked out while drawing, and the screen is drawn
    # when a report arrives - so without a timer of its own the one
    # message about reports having stopped is the one message that can
    # never appear. Reported as a review finding on 2026-09-18.
    assert lock_quiet_watch["armed"]["waiting"] >= 1
    assert lock_quiet_watch["doubts"] is True


def test_a_fresh_report_restarts_the_silence_watch(lock_quiet_watch):
    # Otherwise the first minute of the operation decides for the whole
    # of it: either the notice never comes, or it comes while steps are
    # still arriving and calls a working rewrite stuck.
    assert lock_quiet_watch["rearmed"]["waiting"] >= 1


def test_the_silence_watch_is_called_off_with_the_lock(lock_quiet_watch):
    # A timer outliving the screen it redraws would repaint a lock over
    # a page somebody is using again.
    assert lock_quiet_watch["afterwards"] == {"locked": False, "leftRunning": 0}


_LOCK_SILENCES_AUTO_REFRESH = """
const el = new Panel();
el.shadowRoot = node();
el._render = () => {};

const sent = [];
el._call = (type, extra) => {
  sent.push({ type, extra });
  return Promise.resolve({ dashboards: [], changes: [], versions: [] });
};
el._loadSidebar = () => Promise.resolve();
el._selected = "kitchen";
el._dashboards = [{ key: "kitchen", title: "Kitchen" }];

// Not locked: the recorder's announcements are what keeps the page live.
el._onRecorded({ data: { dashboards: ["garden"] } });
await settle();
const whenFree = sent.map((c) => c.type);

// Locked: the same announcements must not start anything. A forget is
// three times slower while this panel asks questions, and an automatic
// refresh is a question nobody even chose to ask.
sent.length = 0;
el._forgetting = {
  key: "kitchen", title: "Kitchen", phase: "rewriting",
  done: 0, total: 0, heard: Date.now(),
};
el._onRecorded({ data: { dashboards: ["garden"] } });
el._onRecorded({ data: { dashboards: ["kitchen"] } });
await settle();
await settle();
const whenLocked = sent.map((c) => c.type);

console.log(JSON.stringify({ whenFree, whenLocked }));
"""


@pytest.fixture(scope="session")
def lock_silences_refresh(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "lock_silences_refresh", _LOCK_SILENCES_AUTO_REFRESH
    )


def test_the_lock_holds_off_automatic_refreshes(lock_silences_refresh):
    # Taking the controls away is only half of it: the recorder keeps
    # announcing while a forget runs - a save waiting behind the lock, a
    # reconciliation pass - and each announcement used to start a request
    # of its own. That is the same competition for one interpreter the
    # lock exists to end, arriving through a door nobody thought to shut.
    # Reported as a review finding on 2026-09-18.
    assert lock_silences_refresh["whenFree"] != []
    assert lock_silences_refresh["whenLocked"] == []


_RING_KEEPS_TURNING = """
const el = new Panel();
el.shadowRoot = node();
for (let i = 0; i < 50; i++) await settle();

let renders = 0;
const realRender = el._render.bind(el);
el._render = () => { renders += 1; realRender(); };

el._forgetting = {
  key: "kitchen", title: "Kitchen", phase: "rewriting",
  done: 0, total: 7403, heard: Date.now(),
};
el._render();
const after = { renders };

// Ten reports in a row, the way the first phase sends them.
for (let n = 1; n <= 10; n++) {
  el._onForgetting({
    data: { dashboard: "kitchen", phase: "rewriting", done: n * 200, total: 7403 },
  });
}
const reporting = {
  renders: renders - after.renders,
  says: el.shadowRoot.querySelector(".lockbox .step").textContent,
};

// The notice is up: now a report has to rebuild, or it would stand for
// the rest of the operation.
el._forgetting.heard = Date.now() - 120000;
el._render();
const drawnDoubting = renders;
el._onForgetting({
  data: { dashboard: "kitchen", phase: "cleaning", done: 0, total: 0 },
});
const afterDoubt = { renders: renders - drawnDoubting };

// Or node waits out the silence watch's minute before it exits.
el._unwatchSilence();

console.log(JSON.stringify({ reporting, afterDoubt }));
"""


@pytest.fixture(scope="session")
def ring_keeps_turning(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "ring_keeps_turning", _RING_KEEPS_TURNING)


def test_a_report_moves_the_counter_without_rebuilding(ring_keeps_turning):
    # `_render` replaces the whole shadow root, so it builds a fresh ring
    # element - and a fresh element starts its animation at zero. The
    # first phase reports several times a second, and the ring visibly
    # jumped back on every one of them instead of turning. Seen on
    # 2026-09-18, in the running panel rather than in a test.
    assert ring_keeps_turning["reporting"]["renders"] == 0
    assert ring_keeps_turning["reporting"]["says"] == (
        "Rewriting the recorded states — 2000 of 7403"
    )


def test_a_report_does_rebuild_once_the_notice_is_up(ring_keeps_turning):
    # The one case where more than the counter changes: the silence
    # notice has to go now that something has been heard, and only a
    # rebuild takes it away. One jump of the ring, against a notice that
    # would otherwise stand for the rest of the operation.
    assert ring_keeps_turning["afterDoubt"]["renders"] == 1


_EMPTY_BEFORE_ANSWER = """
const el = new Panel();
el.shadowRoot = node();
for (let i = 0; i < 50; i++) await settle();

// Nothing asked yet - the state a reload starts in, and the state it
// stays in for as long as a forget holds the answer back.
el._selected = null;
const unasked = { side: el._renderSide(), main: el._renderMain() };

// Asked, and there really is nothing.
el._dashboards = [];
const empty = { side: el._renderSide(), main: el._renderMain() };

console.log(JSON.stringify({ unasked, empty }));
"""


@pytest.fixture(scope="session")
def empty_before_answer(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "empty_before_answer", _EMPTY_BEFORE_ANSWER)


def test_an_unanswered_list_does_not_claim_to_be_empty(empty_before_answer):
    # Seen in a screenshot on 2026-09-18: somebody reloaded while a
    # forget was running, the list's answer waited behind the rewrite,
    # and the page said "Nothing recorded yet." beside an invitation to
    # pick from it. Two statements about a state nobody had been told
    # yet - and the first of them is the worst thing this integration
    # can say, since its whole promise is that nothing is lost.
    assert "Nothing recorded yet" not in empty_before_answer["unasked"]["side"]
    assert "Reading the history" in empty_before_answer["unasked"]["side"]
    assert empty_before_answer["unasked"]["main"] == ""


def test_an_answered_empty_list_says_so(empty_before_answer):
    # And the other half: once the answer is in and it really is empty,
    # the old sentence is the right one.
    assert "Nothing recorded yet" in empty_before_answer["empty"]["side"]
    assert "Pick a dashboard on the left" in empty_before_answer["empty"]["main"]


_BORROWED_LOCK = """
const el = new Panel();
el.shadowRoot = node();
for (let i = 0; i < 50; i++) await settle();

let loads = 0;
el._loadDashboards = () => { loads += 1; return Promise.resolve(); };
el._loadSidebar = () => Promise.resolve();
el._call = () => Promise.resolve({ dashboards: [] });

// A page that started nothing, hearing a rewrite for the first time -
// somebody reloaded into the middle of one.
el._onForgetting({
  data: { dashboard: "kitchen", phase: "rewriting", done: 400, total: 7403 },
});
const picked = {
  locked: !!el._forgetting,
  borrowed: el._forgetting?.borrowed ?? null,
  title: el._forgetting?.title ?? null,
  says: el._renderLock().includes("400 of 7403"),
};

// The last report ends it, since this page has no call of its own.
el._onForgetting({ data: { dashboard: "kitchen", phase: "done", done: 0, total: 0 } });
const reloading = {
  stillLocked: !!el._forgetting,
  phase: el._forgetting?.phase ?? null,
  loads,
};
await settle();
await settle();
const released = { locked: !!el._forgetting, loads };

// And a lock of our own must NOT end on that report: the rewrite
// finishing is not the end of the wait.
el._forgetting = {
  key: "kitchen", title: "Kitchen", borrowed: false,
  phase: "rewriting", done: 0, total: 0, heard: Date.now(),
};
loads = 0;
el._onForgetting({ data: { dashboard: "kitchen", phase: "done", done: 0, total: 0 } });
const ownKept = { locked: !!el._forgetting, loads };

el._unwatchSilence();
console.log(JSON.stringify({ picked, reloading, released, ownKept }));
"""


@pytest.fixture(scope="session")
def borrowed_lock(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "borrowed_lock", _BORROWED_LOCK)


def test_a_reload_into_a_running_rewrite_picks_the_lock_up(borrowed_lock):
    # Seen in a screenshot on 2026-09-18: reloading during a forget gave
    # a page that looked idle while every question it asked waited
    # behind the rewrite. The reports go to every open panel, so a page
    # that hears one knows what is happening even though it started
    # nothing.
    assert borrowed_lock["picked"] == {
        "locked": True,
        "borrowed": True,
        "title": "kitchen",  # the list has not answered; the key stands in
        "says": True,
    }


def test_a_borrowed_lock_ends_on_the_last_report(borrowed_lock):
    # It has no call of its own to wait on. The reload happens inside
    # the lock, as it does for the panel that asked - the index rebuild
    # afterwards is part of the wait, not after it.
    assert borrowed_lock["reloading"] == {
        "stillLocked": True,
        "phase": "reloading",
        "loads": 1,
    }
    assert borrowed_lock["released"] == {"locked": False, "loads": 1}


def test_our_own_lock_ignores_the_last_report(borrowed_lock):
    # The panel that started the forget lifts its lock when its own call
    # returns. Lifting it on the report would hand back an interface
    # that then hangs for the index rebuild - 25 s in the container.
    assert borrowed_lock["ownKept"] == {"locked": True, "loads": 0}


_UNRECORDED_OVERRIDE = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "simple";
el._changes = [{ revision: "a" }, { revision: "b" }];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();
el._select = async () => {};
el._loadDashboardsQuietly = async () => {};
el._reloadAfterWrite = async () => null;

const dialog = () => el.shadowRoot.querySelector("dialog.confirm");
const preview = { applied: false, preview: "-a\\n+b", explanation: { groups: [], note: "one card removed" } };
const refusal = {
  applied: false,
  error: "what was on the dashboard just before this could not be recorded",
  unrecorded_state: true,
};

// Scenario 1: refused, then told to write anyway.
let calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

el._error = "";
const first = el._restoreState("b", "Back to this version");
await settle();
calls[0].resolve(preview);
await settle();
dialog().close("apply");
await settle();
calls[1].resolve(refusal);
await settle();
const secondDialogBody = dialog().querySelector(".body").innerHTML;
dialog().close("apply");
await settle();
const overrideCall = { type: calls[2]?.type, extra: { ...calls[2]?.extra } };
calls[2].resolve({ applied: true });
await first;

const scenario1 = {
  callCount: calls.length,
  overrideCall,
  secondDialogMentionsIt: secondDialogBody.includes(
    "what was on the dashboard just before this could not be recorded",
  ),
  error: el._error || "",
};

// Scenario 2: refused, and the person backs out instead.
calls = [];
el._error = "";
const second = el._restoreState("b", "Back to this version");
await settle();
calls[0].resolve(preview);
await settle();
dialog().close("apply");
await settle();
calls[1].resolve(refusal);
await settle();
dialog().close("cancel");
await second;

const scenario2 = { callCount: calls.length, error: el._error || "" };

// Scenario 3: an ordinary refusal - no unrecorded_state marker at all
// - must not offer this second question. Only the one specific
// refusal does.
calls = [];
el._error = "";
const third = el._restoreState("b", "Back to this version");
await settle();
calls[0].resolve(preview);
await settle();
dialog().close("apply");
await settle();
calls[1].resolve({ applied: false, error: "some other refusal" });
await third;

const scenario3 = { callCount: calls.length, error: el._error || "" };

console.log(JSON.stringify({ scenario1, scenario2, scenario3 }));
"""


@pytest.fixture(scope="session")
def unrecorded_override(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "unrecorded_override", _UNRECORDED_OVERRIDE)


def test_the_override_dialog_is_offered_only_after_that_specific_refusal(
    unrecorded_override,
):
    assert unrecorded_override["scenario1"]["secondDialogMentionsIt"]


def test_choosing_to_write_anyway_resends_with_the_override_flag(unrecorded_override):
    scenario1 = unrecorded_override["scenario1"]
    # Preview, the refused confirm, and the retry - nothing more.
    assert scenario1["callCount"] == 3
    assert scenario1["overrideCall"]["type"] == "restore_state"
    assert scenario1["overrideCall"]["extra"]["confirm"] is True
    assert scenario1["overrideCall"]["extra"]["override_unrecorded_state"] is True
    assert scenario1["error"] == ""


def test_backing_out_of_the_second_dialog_sends_nothing_further(unrecorded_override):
    scenario2 = unrecorded_override["scenario2"]
    # Preview and the refused confirm only - no third call was made.
    assert scenario2["callCount"] == 2
    assert scenario2["error"] == (
        "what was on the dashboard just before this could not be recorded"
    )


def test_an_ordinary_refusal_is_not_offered_the_override_dialog(unrecorded_override):
    scenario3 = unrecorded_override["scenario3"]
    assert scenario3["callCount"] == 2, "no retry - this refusal carries no unrecorded_state marker"
    assert scenario3["error"] == "some other refusal"


_OPEN_REPLACE_UNRECORDED = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
el._changes = [
  { revision: "a", previous: "b", same_as_now: false, timestamp: 20 },
  { revision: "b", previous: "c", same_as_now: false, timestamp: 10 },
];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();
el._reloadAfterWrite = async () => null;

const calls = [];
el._call = (type, extra) =>
  new Promise((resolve) => calls.push({ type, extra, resolve }));

const done = el._openReplace("a");
await settle();
calls[0].resolve({ preview: "-a\\n+b", explanation: { groups: [], note: "" } });
calls[1].resolve({ preview: "-c\\n+d", explanation: { groups: [], note: "" } });
await settle();

const dialog = el.shadowRoot.querySelector("dialog.replace");
dialog.close("apply");
await settle();
calls[2].resolve({
  applied: false,
  error: "what was on the dashboard just before this could not be recorded",
  unrecorded_state: true,
});
await settle();
const secondDialogBody = dialog.querySelector(".body").innerHTML;
// The candidate picker `_paintReplace` filled in before the first
// Apply must not still be standing beside this question.
const leftoverChoice = dialog.querySelector("[data-replace-choice]").innerHTML;
dialog.close("apply");
await settle();
const overrideCall = { type: calls[3]?.type, extra: { ...calls[3]?.extra } };
calls[3].resolve({ applied: true });
await done;

console.log(JSON.stringify({
  callCount: calls.length,
  secondDialogMentionsIt: secondDialogBody.includes(
    "what was on the dashboard just before this could not be recorded",
  ),
  leftoverChoice,
  overrideCall,
}));
"""


@pytest.fixture(scope="session")
def open_replace_unrecorded(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "open_replace_unrecorded", _OPEN_REPLACE_UNRECORDED
    )


def test_replace_also_offers_to_write_anyway_when_refused_for_it(
    open_replace_unrecorded,
):
    assert open_replace_unrecorded["secondDialogMentionsIt"]
    assert open_replace_unrecorded["leftoverChoice"] == ""
    assert open_replace_unrecorded["callCount"] == 4
    assert open_replace_unrecorded["overrideCall"]["extra"]["override_unrecorded_state"] is True


_PARKED_ACTION_BAR = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a" }];
el._undo = { available: true, parked: ["tile: Bett"] };
const starred = el._renderActionBar({ revision: "a" }, { offerReplace: false });
el._undo = { available: true, parked: [] };
const plain = el._renderActionBar({ revision: "a" }, { offerReplace: false });
console.log(JSON.stringify({ starred, plain }));
"""


@pytest.fixture(scope="session")
def parked_action_bar(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "parked_action_bar", _PARKED_ACTION_BAR)


def test_a_parking_undo_carries_an_asterisk_and_says_why(parked_action_bar):
    # Decision 26: one button, a second form of it. Nobody should expect
    # an exact undo where the cards only become available.
    assert "Undo this change*</button>" in parked_action_bar["starred"]
    assert "Imported cards" in parked_action_bar["starred"]
    assert "last section" in parked_action_bar["starred"]


def test_an_exact_undo_has_no_asterisk(parked_action_bar):
    assert "Undo this change</button>" in parked_action_bar["plain"]
    assert "Imported cards" not in parked_action_bar["plain"]


_PARKED_DIALOG = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a" }, { revision: "b" }];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => calls.push({ type, extra, resolve }));

el._undoChange("a");
await settle();
calls[0].resolve({
  available: true, parked: ["tile: Bett"],
  preview: "-x\\n+y", explanation: { groups: [], note: "" },
});
await settle();
const dialog = el.shadowRoot.querySelector("dialog.confirm");
const bodyHtml = dialog.querySelector(".body").innerHTML;
dialog.close("apply");
await settle();
await settle();
const confirmExtra = calls[1] ? calls[1].extra : null;
console.log(JSON.stringify({ bodyHtml, confirmExtra }));
"""


@pytest.fixture(scope="session")
def parked_dialog(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "parked_dialog", _PARKED_DIALOG)


def test_the_dialog_lists_every_parked_card_in_home_assistants_words(parked_dialog):
    body = parked_dialog["bodyHtml"]
    assert '"Imported cards"' in body or "&quot;Imported cards&quot;" in body
    assert "tile: Bett" in body
    assert body.index("Puts this change back") < body.index("Imported cards")
    assert "last section" in body


def test_the_confirmation_sends_back_what_the_dialog_showed(parked_dialog):
    assert parked_dialog["confirmExtra"]["expected_parked"] == ["tile: Bett"]


_PARKED_PUT_BACK = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._changes = [{ revision: "a" }];
el.shadowRoot = node();
el._recorded = () => Promise.resolve();

const calls = [];
el._call = (type, extra) => new Promise((resolve) => calls.push({ type, extra, resolve }));

el._restoreItem("a", { label: "tile: light.c", position: 0 });
await settle();
calls[0].resolve({
  applied: false, parked: ["tile: light.c"],
  preview: "-x\\n+y", explanation: { groups: [], note: "" },
});
await settle();
const dialog = el.shadowRoot.querySelector("dialog.confirm");
const bodyHtml = dialog.querySelector(".body").innerHTML;
dialog.close("apply");
await settle();
await settle();
const confirmExtra = calls[1] ? calls[1].extra : null;
console.log(JSON.stringify({ bodyHtml, confirmExtra }));
"""


@pytest.fixture(scope="session")
def parked_put_back(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "parked_put_back", _PARKED_PUT_BACK)


def test_a_parking_put_back_says_so_and_sends_it_back(parked_put_back):
    # Review finding K1: "Put back" re-plans on confirmation too, so it
    # needs the same guard as the undo - and the same sentence.
    assert "Imported cards" in parked_put_back["bodyHtml"]
    assert parked_put_back["confirmExtra"]["expected_parked"] == ["tile: light.c"]


_PLAIN_DASHBOARD_GROUP = """
const render = await import(new URL("./panel/render.js", %(url)s).href);
const html = render.renderPlain({
  groups: [
    { scope: "dashboard", view: "dashboard", more: 0,
      entries: [{ kind: "added", text: "the setting \\"strategy.show_clock_card\\" was set to false" }] },
    { scope: "view", view: "Home", more: 0,
      entries: [{ kind: "added", text: "tile: light.b was added" }] },
  ],
  note: "",
}, "What changed");
console.log(JSON.stringify({ html }));
"""


@pytest.fixture(scope="session")
def plain_dashboard_group(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "plain_dashboard_group", _PLAIN_DASHBOARD_GROUP)


def test_a_dashboard_group_is_not_headed_as_a_view(plain_dashboard_group):
    html = plain_dashboard_group["html"]
    assert "On the dashboard itself" in html
    assert "In the view dashboard" not in html
    assert "In the view Home" in html


_PLAIN_DETAILS = """
const render = await import(new URL("./panel/render.js", %(url)s).href);
const html = render.renderPlain({
  groups: [
    { scope: "view", view: "Home", more: 0,
      entries: [
        { kind: "edited", details: ["icon changed from \\"a\\" to \\"<b>\\""],
          text: "heading \\"Blau\\" was changed to \\"History\\"" },
        { kind: "added", text: "tile: light.b was added" },
      ] },
  ],
  note: "",
}, "What changed");
console.log(JSON.stringify({ html }));
"""


@pytest.fixture(scope="session")
def plain_details(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "plain_details", _PLAIN_DETAILS)


def test_the_detail_lines_of_an_entry_hang_under_it_as_a_nested_list(plain_details):
    html = plain_details["html"]
    assert re.search(r"was changed to[^<]*</li>|was changed to[^<]*<ul", html)
    assert '<ul class="details"><li>icon changed from' in html
    # Escaped like every other text the panel shows.
    assert "&lt;b&gt;" in html and "<b>" not in html
    # An entry without details gets no empty list.
    assert html.count('class="details"') == 1


# -- a panel opened during the server's warm-up says so ---------------------
#
# The first answer waits for an index the server builds once per start; a
# list that says only "Reading the history" for a minute looks like a hang.

_HARNESS_WARMUP = """
const el = new Panel();
const renders = [];
el._render = () => renders.push(el._renderSide());
const asked = [];
let warming = false;
el._call = (type) => {
  asked.push(type);
  return Promise.resolve({ warming_up: warming });
};

// The server is not warming up: the plain wording stays.
await el._pollWarmup();
const quiet = el._renderSide();

// Now it is.
warming = true;
await el._pollWarmup();
const warmingUp = el._renderSide();

// The list arrives: no more questions, and the list replaces the notice.
el._dashboards = [];
const before = asked.length;
await el._pollWarmup();
const after = asked.length;

// A failed load is shown by the load; the hint does not keep asking.
const failed = new Panel();
failed._render = () => {};
failed._call = () => { throw new Error("must not ask"); };
failed._error = "boom";
await failed._pollWarmup();

console.log(JSON.stringify({
  quiet, warmingUp, askedStatus: asked.every((t) => t === "status"),
  stoppedAsking: before === after, hintDoesNotThrow: true,
}));
"""


@pytest.fixture(scope="module")
def warmup_outcome(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "warmup", _HARNESS_WARMUP)


def test_the_list_says_warming_up_only_while_the_server_does(warmup_outcome):
    assert "Reading the history" in warmup_outcome["quiet"]
    assert "Warming up" in warmup_outcome["warmingUp"]
    assert warmup_outcome["askedStatus"] is True


def test_the_hint_stops_asking_once_there_is_a_list_or_an_error(warmup_outcome):
    assert warmup_outcome["stoppedAsking"] is True
    assert warmup_outcome["hintDoesNotThrow"] is True


# The list marks a dashboard whose newest change no version carries:
# an orange stripe and the number of changes since the last version.
_UNTIDY_SIDE = """
const el = new Panel();
el._dashboards = [
  { key: "many", title: "Many", exists: true, unversioned: 3 },
  { key: "one", title: "One", exists: true, unversioned: 1 },
  { key: "clean", title: "Clean", exists: true, unversioned: 0 },
  { key: "old", title: "Old", exists: true },
  { key: "gone", title: "Gone", exists: false, unversioned: 5 },
];
el._selected = "many";
const markup = el._renderSide();
// One entry per dashboard button, in the order they are drawn; the
// dashboard check's own button above them carries no key.
const buttons = markup.split("<button").slice(1)
  .filter((part) => part.includes("data-key=")).map((part) => {
  const head = part.slice(0, part.indexOf(">"));
  return {
    key: /data-key="([^"]+)"/.exec(head)[1],
    untidy: /class="dash[^"]*\\buntidy\\b/.test(head),
    deleted: /class="dash[^"]*\\bdeleted\\b/.test(head),
    current: /aria-current="true"/.test(head),
    chip: (/<span class="pending"[^>]*>(\\d+)/.exec(part) || [])[1] || null,
    title: (/<span class="pending" title="([^"]*)"/.exec(part) || [])[1] || null,
    sr: (/<span class="sr">([^<]*)<\\/span>/.exec(part) || [])[1] ?? null,
  };
});
console.log(JSON.stringify(Object.fromEntries(buttons.map((b) => [b.key, b]))));
"""


@pytest.fixture(scope="session")
def untidy_side(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "untidy_side", _UNTIDY_SIDE)


def test_a_dashboard_with_unversioned_changes_carries_the_mark(untidy_side):
    assert untidy_side["many"]["untidy"] is True
    assert untidy_side["many"]["chip"] == "3"


def test_the_chip_says_what_the_number_counts(untidy_side):
    assert untidy_side["many"]["title"] == "3 changes not saved as a version yet"
    assert untidy_side["one"]["title"] == "1 change not saved as a version yet"


def test_the_chip_is_read_out_in_words(untidy_side):
    # The visible number is the chip's own text, the hidden words follow
    # it: read together they say "3 changes not saved as a version yet".
    # Without the words a screen reader hears a bare "3" after the title.
    assert untidy_side["many"]["sr"] == " changes not saved as a version yet"
    assert untidy_side["one"]["sr"] == " change not saved as a version yet"


def test_only_a_deleted_dashboard_is_told_apart_from_the_live_ones(untidy_side):
    # The blue stripe of a clean dashboard is for live ones: a deleted
    # dashboard is behind its own fold and has nothing to be clean of.
    assert untidy_side["gone"]["deleted"] is True
    assert [k for k, v in untidy_side.items() if v["deleted"]] == ["gone"]


def test_a_clean_dashboard_carries_no_mark(untidy_side):
    assert untidy_side["clean"]["untidy"] is False
    assert untidy_side["clean"]["chip"] is None


def test_a_dashboard_the_server_gave_no_count_for_carries_no_mark(untidy_side):
    # An older backend, or a record without the field: no mark and no
    # error, the same list as before.
    assert untidy_side["old"]["untidy"] is False
    assert untidy_side["old"]["chip"] is None


def test_a_deleted_dashboard_never_carries_the_mark(untidy_side):
    assert untidy_side["gone"]["untidy"] is False
    assert untidy_side["gone"]["chip"] is None


def test_the_selected_dashboard_keeps_the_mark(untidy_side):
    assert untidy_side["many"]["current"] is True
    assert untidy_side["many"]["untidy"] is True
    assert untidy_side["one"]["current"] is False



# -- a second name for the same state is asked about first ------------------
# GitHub issue #51. The create dialog already says "this state already
# carries v1.0.1", under the number choice, where it was read past. The
# panel now asks before the dialog opens; "no" ends there.

_ANOTHER_VERSION_ASKED = """
const el = new Panel();
el._render = () => {};
el._selected = "dash";
el._mode = "advanced";
const CANDIDATES = { candidates: {
  patch: "dash/v1.0.1", minor: "dash/v1.1.0", major: "dash/v2.0.0",
  current: "dash/v1.0.0",
} };
let sent = [];
el._call = async (type) => {
  sent.push(type);
  return type === "next_versions" ? CANDIDATES : {};
};
const confirmBox = () => el.shadowRoot.querySelector("dialog.confirm");
const versionBox = () => el.shadowRoot.querySelector("dialog.version");

// Starts a fresh flow on a clean shadow root, so no dialog is left open
// by an earlier case.
const begin = (revision) => {
  el.shadowRoot = node();
  sent = [];
  return el._createVersion(revision);
};

// 1. The state carries a version: asked, and "no" ends it there.
el._versions = [{ name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "a" }];
el._matching = [];
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1,
  versions: [{ name: "dash/v1.0.0" }], same_as_now: true }];
let flow = begin("a");
await settle();
const carried = {
  asked: confirmBox().open,
  title: confirmBox().querySelector("h2").textContent,
  body: confirmBox().querySelector(".body").innerHTML,
  apply: confirmBox().querySelector('.actions button[value="apply"]').textContent,
  cancel: confirmBox().querySelector('.actions button[value="cancel"]').textContent,
};
confirmBox().close("cancel");
await settle();
carried.wroteAfterNo = sent.includes("create_version");
carried.versionDialogOpen = versionBox().open;

// 2. Dismissed with Escape: the dialog keeps an empty return value,
// and that is a "no" as well.
flow = begin("a");
await settle();
confirmBox().close();
await settle();
const escaped = { wrote: sent.includes("create_version"), versionDialogOpen: versionBox().open };

// 3. "Yes": on to the numbers and the create dialog, as before.
flow = begin("a");
await settle();
const yesAsked = confirmBox().open;
confirmBox().close("apply");
await settle();
const yes = {
  asked: yesAsked,
  closed: confirmBox().open === false,
  first: sent[0],
  versionDialogOpen: versionBox().open,
};
versionBox().close("cancel");
await settle();

// 4. The state holds what a version holds without carrying it - the
// shape after going back to an older version.
el._versions = [{ name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "z" }];
el._matching = [{ name: "dash/v1.0.0" }];
el._changes = [{ revision: "b", message: "2 cards moved", timestamp: 2,
  versions: [], same_as_now: true }];
flow = begin("b");
await settle();
const alike = {
  asked: confirmBox().open,
  body: confirmBox().querySelector(".body").innerHTML,
};
confirmBox().close("cancel");
await settle();

// 5. "Version up to here" on an older row that carries a version.
el._changes = [
  { revision: "n", message: "newest", timestamp: 3, versions: [], same_as_now: false },
  { revision: "o", message: "older", timestamp: 1,
    versions: [{ name: "dash/v1.0.0" }], same_as_now: false },
];
el._matching = [];
flow = begin("o");
await settle();
const olderRow = {
  asked: confirmBox().open,
  body: confirmBox().querySelector(".body").innerHTML,
};
confirmBox().close("cancel");
await settle();

// 5b. A hit the server found is not among the loaded changes: it lives
// in `_found`, and `_changeAt` looks there too.
el._changes = [{ revision: "n", message: "newest", timestamp: 3, versions: [], same_as_now: false }];
el._found = [{ revision: "s", message: "found", timestamp: 1,
  versions: [{ name: "dash/v1.0.0" }], same_as_now: false }];
flow = begin("s");
await settle();
const foundHit = {
  asked: confirmBox().open,
  body: confirmBox().querySelector(".body").innerHTML,
};
confirmBox().close("apply");
await settle();
foundHit.fetchedAfterYes = sent[0];
foundHit.versionDialogOpen = versionBox().open;
versionBox().close("cancel");
await settle();
el._found = null;

// 6. Nothing names this state: no question, straight to the numbers.
el._changes = [{ revision: "c", message: "3 cards removed", timestamp: 4,
  versions: [], same_as_now: false }];
flow = begin("c");
await settle();
const unnamed = {
  asked: confirmBox().open,
  first: sent[0],
  versionDialogOpen: versionBox().open,
};
versionBox().close("cancel");
await settle();

// 7. A version name comes from the server and is written as text.
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1,
  versions: [{ name: "dash/<i>x" }], same_as_now: true }];
flow = begin("a");
await settle();
const hostile = confirmBox().querySelector(".body").innerHTML;
confirmBox().close("cancel");
await settle();

// 8. The helper's own defaults are untouched for its other callers.
el.shadowRoot = node();
const plain = el._confirmOverride(confirmBox(), "Could not record.");
await settle();
const defaults = {
  title: confirmBox().querySelector("h2").textContent,
  apply: confirmBox().querySelector('.actions button[value="apply"]').textContent,
  cancel: confirmBox().querySelector('.actions button[value="cancel"]').textContent,
};
confirmBox().close("apply");
const defaultAnswer = await plain;

// 9. The same dialog, asked twice: the first answer is "yes" and leaves
// "apply" standing as its return value; the second is dismissed with
// Escape, which hands over no value. Without the reset before the dialog
// opens, the old "apply" would be read as a "yes" to a question nobody
// answered. A browser leaves the dialog in place after a "no" - nothing
// renders - so this is a reachable state, not a thought experiment.
el.shadowRoot = node();
const sharedBox = confirmBox();
const firstAsk = el._confirmOverride(sharedBox, "First.");
await settle();
sharedBox.close("apply");
const firstAnswer = await firstAsk;
const secondAsk = el._confirmOverride(sharedBox, "Second.");
await settle();
sharedBox.close();
const secondAnswer = await secondAsk;
const asTwice = { first: firstAnswer, second: secondAnswer };

console.log(JSON.stringify({
  carried, escaped, yes, alike, olderRow, foundHit, unnamed, hostile, defaults, defaultAnswer,
  asTwice,
}));
"""


@pytest.fixture(scope="session")
def another_version_asked(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "another_version_asked", _ANOTHER_VERSION_ASKED
    )


def test_a_state_that_carries_a_version_is_asked_about_before_the_dialog(
    another_version_asked,
):
    carried = another_version_asked["carried"]
    assert carried["asked"] is True
    assert carried["title"] == "Save another version?"
    assert "This state already carries v1.0.0." in carried["body"]
    assert carried["apply"] == "Save anyway"
    assert carried["cancel"] == "Cancel"


def test_answering_no_ends_it_before_the_dialog_and_before_any_write(
    another_version_asked,
):
    # The numbers are fetched while the question stands (see the handover
    # tests below), which reads and writes nothing; what "no" has to stop
    # is the dialog and a version being made.
    assert another_version_asked["carried"]["wroteAfterNo"] is False
    assert another_version_asked["carried"]["versionDialogOpen"] is False


def test_dismissing_the_question_counts_as_no(another_version_asked):
    assert another_version_asked["escaped"]["wrote"] is False
    assert another_version_asked["escaped"]["versionDialogOpen"] is False


def test_answering_yes_goes_on_to_the_create_dialog_as_before(another_version_asked):
    # The question stood, and answering it closed it - not only "the
    # dialog opened", which is also what happens without the question.
    assert another_version_asked["yes"]["asked"] is True
    assert another_version_asked["yes"]["closed"] is True
    assert another_version_asked["yes"]["first"] == "next_versions"
    assert another_version_asked["yes"]["versionDialogOpen"] is True


def test_a_state_equal_to_a_version_is_asked_about_too(another_version_asked):
    assert another_version_asked["alike"]["asked"] is True
    assert "This is the same state as v1.0.0." in another_version_asked["alike"]["body"]


def test_version_up_to_here_on_an_older_versioned_row_asks_as_well(
    another_version_asked,
):
    assert another_version_asked["olderRow"]["asked"] is True
    assert "already carries v1.0.0" in another_version_asked["olderRow"]["body"]


def test_a_search_hit_that_carries_a_version_asks_as_well(another_version_asked):
    hit = another_version_asked["foundHit"]
    assert hit["asked"] is True
    assert "already carries v1.0.0" in hit["body"]
    assert hit["fetchedAfterYes"] == "next_versions"
    assert hit["versionDialogOpen"] is True


def test_a_state_nothing_names_goes_straight_to_the_dialog(another_version_asked):
    unnamed = another_version_asked["unnamed"]
    assert unnamed["asked"] is False
    assert unnamed["first"] == "next_versions"
    assert unnamed["versionDialogOpen"] is True


def test_a_version_name_in_the_question_is_text_not_markup(another_version_asked):
    assert "<i>" not in another_version_asked["hostile"]
    assert "&lt;i&gt;x" in another_version_asked["hostile"]


def test_a_dismissed_question_is_not_answered_by_the_one_before_it(
    another_version_asked,
):
    # Escape hands over no value, so whatever the dialog still holds from
    # its last use would decide. `_confirmOverride` clears it first.
    assert another_version_asked["asTwice"] == {"first": True, "second": False}


def test_the_override_helper_keeps_its_own_wording_for_other_callers(
    another_version_asked,
):
    assert another_version_asked["defaults"] == {
        "title": "Write anyway?",
        "apply": "Write anyway",
        "cancel": "Cancel",
    }
    assert another_version_asked["defaultAnswer"] is True


# -- the question hands over to the dialog without a gap --------------------
# GitHub issue #51, found on the screen: after "Save anyway" the page went
# blank for about half a second before the version dialog opened. `_guard`
# draws the whole panel twice around the fetch of the numbers, and the
# confirmation had already closed, so the plain page showed through. The
# numbers are now asked for while the question stands; a render is held
# while a dialog is open, so nothing is drawn, and the answer is usually
# there by the time somebody clicks.

_ANOTHER_VERSION_HANDOVER = """
const el = new Panel();
let renders = 0;
el._render = () => { renders += 1; };
el._selected = "dash";
el._mode = "advanced";
const CANDIDATES = { candidates: {
  patch: "dash/v1.0.1", minor: "dash/v1.1.0", major: "dash/v2.0.0",
  current: "dash/v1.0.0",
} };
let sent = [];
let failNext = false;
el._call = async (type) => {
  sent.push(type);
  if (type === "next_versions" && failNext) {
    failNext = false;
    throw new Error("boom");
  }
  return type === "next_versions" ? CANDIDATES : {};
};
const confirmBox = () => el.shadowRoot.querySelector("dialog.confirm");
const versionBox = () => el.shadowRoot.querySelector("dialog.version");
const fetches = () => sent.filter((type) => type === "next_versions").length;
el._versions = [{ name: "dash/v1.0.0", title: "First", same_as_now: true, revision: "a" }];
el._matching = [];
el._changes = [{ revision: "a", message: "1 card added", timestamp: 1,
  versions: [{ name: "dash/v1.0.0" }], same_as_now: true }];
const begin = () => {
  el.shadowRoot = node();
  sent = [];
  renders = 0;
  el._error = null;
  return el._createVersion("a");
};

// 1. "Yes": the numbers were asked for while the question stood, once,
// and the page was not drawn between the answer and the dialog.
let flow = begin();
await settle();
const whileAsked = { fetches: fetches(), versionOpen: versionBox().open };
confirmBox().close("apply");
await settle();
const yes = {
  whileAsked,
  fetches: fetches(),
  renders,
  versionOpen: versionBox().open,
};
versionBox().close("cancel");
await settle();

// 2. "No" after a fetch that failed meanwhile: nobody asked for the
// numbers, so nobody is told they failed.
failNext = true;
flow = begin();
await settle();
confirmBox().close("cancel");
await settle();
const declined = { error: el._error, versionOpen: versionBox().open };

// 3. "Yes" after a fetch that failed meanwhile: the guarded fetch of
// old runs instead, and the dialog opens on its answer.
failNext = true;
flow = begin();
await settle();
confirmBox().close("apply");
await settle();
const fallback = { fetches: fetches(), versionOpen: versionBox().open };
versionBox().close("cancel");
await settle();

console.log(JSON.stringify({ yes, declined, fallback }));
"""


@pytest.fixture(scope="session")
def another_version_handover(tmp_path_factory):
    return _run_in_node(
        tmp_path_factory, "another_version_handover", _ANOTHER_VERSION_HANDOVER
    )


def test_the_numbers_are_fetched_while_the_question_is_open(another_version_handover):
    yes = another_version_handover["yes"]
    assert yes["whileAsked"]["fetches"] == 1
    # Still the question and not yet the dialog.
    assert yes["whileAsked"]["versionOpen"] is False
    # Not asked for a second time after the answer.
    assert yes["fetches"] == 1


def test_answering_yes_does_not_redraw_the_page_before_the_dialog(
    another_version_handover,
):
    yes = another_version_handover["yes"]
    assert yes["renders"] == 0
    assert yes["versionOpen"] is True


def test_a_declined_question_leaves_no_error_from_the_early_fetch(
    another_version_handover,
):
    assert another_version_handover["declined"]["error"] is None
    assert another_version_handover["declined"]["versionOpen"] is False


def test_a_failed_early_fetch_falls_back_to_the_guarded_one(another_version_handover):
    assert another_version_handover["fallback"]["fetches"] == 2
    assert another_version_handover["fallback"]["versionOpen"] is True


_HARNESS_RECONNECT = """
// A panel opened while Home Assistant restarts: the library rejects with
// the bare number 3, and later fires "ready" on the connection.
const listeners = {};
const connection = {
  addEventListener(name, fn) { listeners[name] = fn; },
  removeEventListener(name, fn) { if (listeners[name] === fn) delete listeners[name]; },
  subscribeEvents: () => new Promise(() => {}),
};
const el = new Panel();
el._render = () => {};
el._loadSidebar = async () => {};
el._select = async () => {};
el._hass = { connection };
let up = false;
el._call = async (type) => {
  if (!up) throw 3;
  return { dashboards: [{ key: "dash" }] };
};
el._listen();
await el._loadDashboards();
const down = { error: el._error, dashboards: el._dashboards };

up = true;
listeners.ready();
await settle();
const back = { error: el._error, dashboards: el._dashboards?.length };

// Once loaded, a further "ready" must not load again.
let again = 0;
el._call = async () => { again += 1; return { dashboards: [] }; };
listeners.ready();
await settle();

// A request already in flight is rejected with an object, not the number;
// the panel already has its list, and the notice must still be reloaded.
el._error = null;
let refreshes = 0;
el._refresh = async () => { refreshes += 1; };
await el._guard(async () => { throw { code: 3, message: "Connection lost" }; });
const objectForm = el._error;
listeners.ready();
await settle();
const afterObject = { refreshes, error: el._error };

// Any other error is not the notice and is left alone.
el._error = "Something else";
listeners.ready();
await settle();
const otherError = { refreshes, error: el._error };

// Leaving the panel takes the listener off - through the lifecycle hook.
el.isConnected = false;
el.disconnectedCallback();
console.log(JSON.stringify({
  down, back, again, objectForm, afterObject, otherError,
  listening: "ready" in listeners,
}));
"""


@pytest.fixture(scope="module")
def reconnect(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "reconnect", _HARNESS_RECONNECT)


def test_a_dropped_connection_is_said_in_words_not_as_a_number(reconnect):
    assert "Lost the connection" in reconnect["down"]["error"]
    assert reconnect["down"]["dashboards"] is None


def test_the_list_loads_by_itself_once_the_connection_is_back(reconnect):
    assert reconnect["back"] == {"error": None, "dashboards": 1}


def test_a_loaded_panel_does_not_reload_on_every_reconnect(reconnect):
    assert reconnect["again"] == 0


def test_leaving_the_panel_removes_the_reconnect_listener(reconnect):
    assert reconnect["listening"] is False


def test_the_object_form_of_the_error_reads_the_same(reconnect):
    assert "Lost the connection" in reconnect["objectForm"]


def test_a_loaded_panel_refreshes_when_it_shows_the_lost_notice(reconnect):
    assert reconnect["afterObject"] == {"refreshes": 1, "error": None}


def test_any_other_banner_is_left_alone_on_reconnect(reconnect):
    assert reconnect["otherError"] == {"refreshes": 1, "error": "Something else"}


# -- the hint badge and the sums on the folded groups (#53) ------------------

_BADGES = r"""
const hint = (view) => ({
  rule: "missing_path", view, title: "Home", path: null, suggestion: "home",
  edit_url: `/x/${view}?edit=1`,
});
const found = (key, n, hidden = false) => ({
  key, title: key, hidden, hints: Array.from({ length: n }, (_, view) => hint(view)),
});
const panelOf = (title, inSidebar) => ({
  url_path: title, title, component_name: "lovelace",
  show_in_sidebar: inSidebar, default_visible: true,
});

const el = new Panel();
el._render = () => {};
el._hass = {
  locale: { language: "en" },
  panels: {
    inside: panelOf("inside", true), quiet: panelOf("quiet", true),
    apart: panelOf("apart", false), loud: panelOf("loud", false),
    muted: panelOf("muted", false),
  },
};
el._dashboards = [
  { key: "inside", title: "inside", exists: true, unversioned: 2 },
  { key: "quiet", title: "quiet", exists: true, unversioned: 0 },
  { key: "apart", title: "apart", exists: true, unversioned: 3 },
  { key: "loud", title: "loud", exists: true, unversioned: 1 },
  { key: "muted", title: "muted", exists: true, unversioned: 0 },
  { key: "gone", title: "gone", exists: false, unversioned: 5 },
];
el._checkup = { checked: true, failed: [], unrecorded: [], dashboards: [
  found("inside", 2), found("apart", 1), found("loud", 3),
  found("muted", 4, true),
] };

const badges = (html) =>
  [...html.matchAll(/<span class="hintmark"[^>]*><span aria-hidden="true">(<svg[\s\S]*?<\/svg>)(\d+)<\/span><span class="sr">([^<]*)<\/span><\/span>/g)]
    .map(([, icon, count, said]) => ({ icon, count: Number(count), said }));
const read = () => {
  const html = el._renderSide();
  const summaries = Object.fromEntries(
    [...html.matchAll(/<details class="fold (\w+)"[^>]*>\s*<summary>([\s\S]*?)<\/summary>/g)]
      .map(([, kind, inner]) => [kind, {
        hints: badges(inner).map((b) => b.count),
        said: badges(inner).map((b) => b.said),
        pending: [...inner.matchAll(/<span class="pending" title="([^"]*)">(\d+)/g)]
          .map((m) => [Number(m[2]), m[1]]),
      }]));
  const rows = Object.fromEntries(
    [...html.matchAll(/<button class="dash[^"]*" data-key="(\w+)"[\s\S]*?<\/button>/g)]
      .map(([row, key]) => [key, badges(row).map((b) => b.count)]));
  return { html, summaries, rows, all: badges(html) };
};
const folded = read();
el._foldOpen = { apart: true, dead: true };
const unfolded = read();

const button = badges(/<button class="checkbtn"[\s\S]*?<\/button>/.exec(folded.html)[0]);
const line = check.renderHintLine(found("inside", 2), false);
el._checkup = { checked: true, failed: [], unrecorded: [], dashboards: [] };
el._dashboards.forEach((d) => { d.unversioned = 0; });
const clean = el._renderSide();

// An answer from before a dashboard was deleted still names it.
el._checkup = { checked: true, failed: [], unrecorded: [], dashboards: [found("gone", 7)] };
const stale = el._renderSide();

console.log(JSON.stringify({
  button, rows: folded.rows, folded: folded.summaries, unfolded: unfolded.summaries,
  shapes: [...new Set(folded.all.map((b) => b.icon))],
  text: folded.html,
  line: { summary: /<summary>([\s\S]*?)<\/summary>/.exec(line)[1], whole: line },
  clean, stale: badges(stale.slice(stale.indexOf('data-fold="dead"'))),
}));
"""


@pytest.fixture(scope="session")
def badges(tmp_path_factory):
    load = 'const check = await import(new URL("./panel/checkup.js", %(url)s).href);\n'
    return _run_in_node(tmp_path_factory, "badges", load + _BADGES.replace("%", "%%"))


def test_the_button_rows_and_groups_wear_the_same_badge(badges):
    assert badges["button"][0]["said"] == " 6 hints in the dashboard check"
    assert len(badges["shapes"]) == 1
    assert 'viewBox="0 0 24 24"' in badges["shapes"][0]
    assert badges["rows"]["inside"] == [2]
    assert badges["folded"]["apart"]["said"] == [" 4 hints in the dashboard check"]
    assert not re.search(r"! \d", badges["text"])


def test_the_line_above_the_history_wears_the_icon_without_a_second_number(badges):
    summary = badges["line"]["summary"]
    assert summary.startswith('<span class="hintmark" aria-hidden="true">' + badges["shapes"][0])
    assert summary.endswith("</span>2 hints for this dashboard")


def test_the_visible_numbers_add_up_to_the_button(badges):
    # One ignored dashboard and three outside the sidebar.
    outside_folds = sum(sum(badges["rows"][key]) for key in ("inside", "quiet"))
    groups = sum(sum(g["hints"]) for g in badges["folded"].values())
    assert badges["rows"]["muted"] == []
    assert outside_folds + groups == badges["button"][0]["count"] == 6


def test_a_group_sums_the_unsaved_changes_of_its_dashboards(badges):
    assert badges["folded"]["apart"]["pending"] == [
        [4, "4 changes not saved as a version yet"],
    ]


def test_the_sums_stay_on_an_unfolded_group_and_deleted_has_none(badges):
    assert badges["unfolded"] == badges["folded"]
    assert badges["folded"]["dead"] == {"hints": [], "said": [], "pending": []}
    assert badges["rows"]["gone"] == []
    assert badges["stale"] == []


def test_without_anything_to_count_there_is_no_badge(badges):
    assert "hintmark" not in badges["clean"]
    assert 'class="pending"' not in badges["clean"]


# -- the dashboard check ----------------------------------------------------

_CHECKUP_MARKUP = """
const check = await import(new URL("./panel/checkup.js", %(url)s).href);
const hint = (view, title, rule, path) => ({
  rule, view, title, path, suggestion: "home", edit_url: `/a/${view}?edit=1`,
});
const data = {
  checked: true, failed: [],
  dashboards: [
    { key: "a", title: "Alpha", hidden: false, hints: [
      hint(0, "<img src=x onerror=alert(1)>", "missing_path", null),
      hint(9, "", "duplicate_path", "x"),
    ] },
    { key: "b", title: "Beta", hidden: true, hints: [hint(0, "One", "missing_path", null)] },
  ],
  unrecorded: [
    { key: "_default", title: "Overview", reason: "never_saved", hidden: false },
  ],
};
const shared = { checked: true, failed: [], unrecorded: [], dashboards: [
  { key: "s", title: "Shared", hidden: false, hints: [
    hint(2, "<b>t</b>", "duplicate_path", "<i>p</i>"),
  ] },
] };
const nothing = { checked: true, failed: [], dashboards: [], unrecorded: [] };
const reason = (name) => check.renderCheckup({
  ...nothing,
  unrecorded: [{ key: "k", title: "Kitchen", reason: name, hidden: false }],
});
console.log(JSON.stringify({
  total: check.hintCount(data),
  ofHidden: check.hintCount(data, "b"),
  beforeLoading: check.hintCount(null),
  overview: check.renderCheckup(data),
  clean: check.renderCheckup(nothing),
  partly: check.renderCheckup({ ...nothing, failed: ["Kitchen"] }),
  unchecked: check.renderCheckup({ ...nothing, checked: false }),
  onlyHidden: check.renderCheckup({ ...data, dashboards: [data.dashboards[1]], unrecorded: [] }),
  ignoredShown: check.renderCheckup(data, { showIgnored: true }),
  onlyHiddenShown: check.renderCheckup(
    { ...data, dashboards: [data.dashboards[1]], unrecorded: [] }, { showIgnored: true }),
  threeIgnored: check.renderCheckup({
    ...nothing,
    dashboards: [
      data.dashboards[1],
      { key: "fixed-elsewhere", title: "Fixed", hidden: true, hints: [] },
    ],
    unrecorded: [{ key: "y", title: "Yaml", reason: "yaml", hidden: true }],
  }, { showIgnored: true }),
  // Its hints were ignored, then its configuration was deleted and that
  // note ignored too: two entries, one dashboard.
  twiceIgnored: check.renderCheckup({
    ...nothing,
    dashboards: [{ key: "y", title: "Yaml", hidden: true, hints: [] }],
    unrecorded: [{ key: "y", title: "Yaml", reason: "never_saved", hidden: true }],
  }),
  noLine: [
    undefined, { ...data.dashboards[0], hints: [] }, data.dashboards[1],
  ].map((d) => check.renderHintLine(d, true)),
  oneHint: check.renderHintLine({ ...data.dashboards[1], hidden: false }, false),
  twoHints: check.renderHintLine(data.dashboards[0], true),
  shared: check.renderCheckup(shared),
  missingOnly: check.renderHints(data.dashboards[1]),
  twoRows: check.renderHints(data.dashboards[0]),
  neverSaved: reason("never_saved"),
  yaml: reason("yaml"),
  unsafeKey: reason("unsafe_key"),
}));
"""


@pytest.fixture(scope="session")
def checkup_markup(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "checkup_markup", _CHECKUP_MARKUP)


def test_the_check_counts_only_what_is_not_hidden(checkup_markup):
    assert checkup_markup["total"] == 2
    assert checkup_markup["ofHidden"] == 0
    assert checkup_markup["beforeLoading"] == 0


def test_the_overview_offers_a_fix_a_link_and_a_way_to_ignore(checkup_markup):
    html = checkup_markup["overview"]
    assert 'data-fix="a" data-view="0"' in html
    assert 'href="/a/0?edit=1"' in html
    assert 'data-hide="a" data-what="hints"' in html
    assert 'data-hide="_default" data-what="unrecorded"' in html
    assert "Fix all (2)" in html


def test_the_overview_counts_views_from_one(checkup_markup):
    assert "view 1" in checkup_markup["overview"]


def _in_order(html, *parts):
    text = re.sub(r"<[^>]+>", "", html)
    text = " ".join(text.split())
    at = [text.find(part) for part in parts]
    assert -1 not in at and at == sorted(at), (parts, text)


def test_a_missing_path_says_problem_consequence_and_solution(checkup_markup):
    _in_order(
        checkup_markup["missingOnly"],
        "&quot;One&quot; (view 1) has no URL path.",
        "Without one, you may not be able to undo single changes later, "
        "such as an edited or deleted card.",
        "Solution: Give this view a URL path. Suggestion: home",
    )


def test_a_shared_path_says_problem_consequence_and_solution(checkup_markup):
    _in_order(
        checkup_markup["shared"],
        "(view 3) has the same URL path as an earlier view: &lt;i&gt;p&lt;/i&gt;.",
        "Because of this, you cannot undo single changes to this dashboard, "
        "such as an edited or deleted card.",
        "Solution: Give this view a URL path of its own. Suggestion: home",
    )
    assert "<i>" not in checkup_markup["shared"]
    assert "<b>" not in checkup_markup["shared"]


def test_the_editor_is_a_plain_link_and_its_hint_stands_once(checkup_markup):
    html = checkup_markup["twoRows"]
    assert html.count("Set URL path…</button>") == 2
    assert 'aria-label="Set URL path… view 1 of Alpha"' in html
    assert "Fix…" not in checkup_markup["overview"]
    assert '<a href="/a/0?edit=1"' in html
    text = re.sub(r"<[^>]+>", "", html)
    assert text.count(
        "In the editor, click the pencil next to the view's name and fill in URL."
    ) == 1


def test_a_title_is_text_and_never_markup(checkup_markup):
    # The title of the first view is `<img src=x onerror=alert(1)>`.
    assert "<img" not in checkup_markup["overview"]


def test_nothing_to_do_is_said_and_offers_no_button(checkup_markup):
    assert "data-fix-all" not in checkup_markup["clean"]
    assert "Nothing to fix. Every recorded view has" in checkup_markup["clean"]


def test_all_clear_is_never_said_about_what_was_not_read(checkup_markup):
    # `partly`: no hints, but `failed: ["Kitchen"]`. `unchecked`: `checked: false`.
    for name in ("partly", "unchecked"):
        assert "Nothing to fix" not in checkup_markup[name]
    assert "Kitchen" in checkup_markup["partly"]


def test_all_clear_is_not_said_over_hidden_hints(checkup_markup):
    # "Every recorded view has a URL path of its own" would simply be untrue.
    assert "Nothing to fix" not in checkup_markup["onlyHidden"]


def _words(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_what_is_ignored_is_announced_at_the_top_and_put_away(checkup_markup):
    html = checkup_markup["overview"]
    _in_order(_words(html), "Dashboard check", "1 dashboard ignored", "Show",
              "Fix all (2)", "Alpha")
    assert 'data-ignored="1"' in html
    assert 'aria-label="Show ignored dashboards"' in html
    assert "Beta" not in html
    assert "data-show" not in html


def test_without_anything_ignored_there_is_no_notice(checkup_markup):
    for name in ("clean", "shared"):
        assert "data-ignored" not in checkup_markup[name]
        assert " ignored" not in checkup_markup[name]


def test_shown_ignored_dashboards_keep_their_hints_but_offer_no_fix(checkup_markup):
    html = checkup_markup["ignoredShown"]
    _in_order(_words(html), "1 dashboard ignored", "Hide", "Fix all (2)",
              "Alpha", "Overview")
    below = html[html.index(">Ignored</h2>"):]
    _in_order(
        _words(below),
        "Ignored for all admins, and quiet about new hints until you unignore them.",
        "Beta", "Unignore", "has no URL path.", "Open in editor",
    )
    assert "Alpha" not in below
    assert 'aria-label="Hide ignored dashboards"' in html
    assert 'data-show="b" data-what="hints"' in html
    assert 'aria-label="Unignore Beta"' in html
    assert 'data-fix="b"' not in html
    assert html.count('data-fix="a"') == 2
    assert 'class="card entry-check ignored"' in html


def test_dashboards_of_both_lists_are_counted_and_shown(checkup_markup):
    html = checkup_markup["threeIgnored"]
    assert "3 dashboards ignored" in html
    assert 'data-show="fixed-elsewhere" data-what="hints"' in html
    assert 'data-show="y" data-what="unrecorded"' in html
    # A dashboard without a hint says so; one not recorded says why.
    _in_order(_words(html), "Fixed", "No hints right now.", "Yaml",
              "It is kept in a YAML file.")
    assert _words(html).count("No hints right now.") == 1
    assert "1 dashboard ignored" in checkup_markup["twiceIgnored"]


def test_a_card_never_says_hide_or_show_again(checkup_markup):
    for name in ("overview", "ignoredShown", "threeIgnored"):
        buttons = re.findall(
            r"<button[^>]*data-(?:hide|show)=[^>]*>([^<]*)</button>",
            checkup_markup[name],
        )
        assert buttons
        assert set(buttons) <= {"Ignore", "Unignore"}
        assert "Show again" not in checkup_markup[name]


def test_all_ignored_is_not_an_empty_page_and_not_all_clear(checkup_markup):
    for name in ("onlyHidden", "onlyHiddenShown"):
        assert "1 dashboard ignored" in checkup_markup[name]
        assert "Nothing to fix" not in checkup_markup[name]


def test_the_line_above_the_history_only_stands_where_there_is_something(checkup_markup):
    # Not in the check, without a hint, and ignored.
    assert checkup_markup["noLine"] == ["", "", ""]
    assert "</span>1 hint for this dashboard</summary>" in checkup_markup["oneHint"]
    assert "</span>2 hints for this dashboard</summary>" in checkup_markup["twoHints"]


def _is_open(line):
    return re.search(r"<details[^>]*\sopen\s*>", line) is not None


def test_the_line_unfolds_into_the_hints_of_the_overview(checkup_markup):
    one, two = checkup_markup["oneHint"], checkup_markup["twoHints"]
    assert (_is_open(one), _is_open(two)) == (False, True)
    assert checkup_markup["missingOnly"] in one
    assert checkup_markup["twoRows"] in two
    for line in (one, two):
        assert ">Show all dashboards</button>" in line
        assert "data-checkup" in line
    assert 'data-hide="b" data-what="hints"' in one


def test_one_button_for_all_paths_only_where_there_are_several(checkup_markup):
    assert "data-fix-dashboard" not in checkup_markup["oneHint"]
    assert re.search(
        r'data-fix-dashboard="a">Set all paths of this dashboard…</button>',
        checkup_markup["twoHints"],
    )


def test_a_dashboard_without_a_configuration_says_when_recording_starts(checkup_markup):
    # Also what a deleted configuration leaves behind, so "never saved" would be untrue.
    _in_order(
        checkup_markup["neverSaved"],
        "It has no saved configuration.",
        "It is not recorded. Recording starts with the next edit.",
    )


def test_a_yaml_dashboard_says_why_it_is_not_recorded(checkup_markup):
    _in_order(
        checkup_markup["yaml"],
        "It is kept in a YAML file.",
        "Dashboard History cannot write to that file, so it is not recorded. "
        "Nothing to do.",
    )


def test_an_unsafe_url_says_what_can_be_done(checkup_markup):
    _in_order(
        checkup_markup["unsafeKey"],
        "Home Assistant cannot open this dashboard.",
        "Its URL contains characters that are not allowed, such as /. "
        "It is not recorded.",
        "Solution: The URL cannot be changed afterwards. Delete the dashboard "
        "if you do not need it, or create it again with a valid URL.",
    )


_CHECKUP_BEHAVIOUR = """
const hints = (key, n) => ({
  checked: true, failed: [], unrecorded: [],
  dashboards: [{ key, title: key, hidden: false, hints: Array.from({ length: n }, (_, view) => ({
    rule: "missing_path", view, title: "Home", path: null, suggestion: "home",
    edit_url: `/${key}/${view}?edit=1`,
  })) }],
});
const panel = () => {
  const el = new Panel();
  el._render = () => {};
  el._loadSidebar = async () => {};
  const calls = [];
  el._call = (type, extra) =>
    new Promise((resolve, reject) => calls.push({ type, extra, resolve, reject }));
  const asked = (type) => calls.filter((c) => c.type === type);
  return { el, calls, asked };
};

// 1. The check fails while the list loads.
const failed = panel();
const loading = failed.el._loadDashboards();
failed.asked("checkup")[0].reject(new Error("nope"));
failed.asked("dashboards")[0].resolve({ dashboards: [{ key: "a", exists: true }] });
await settle();
failed.asked("history")[0].resolve({ changes: [] });
failed.asked("versions")[0].resolve({ versions: [] });
await loading;
const afterFailure = {
  dashboards: failed.el._dashboards.length,
  error: failed.el._error,
  checkup: failed.el._checkup,
};

// 2. Opening asks again, even with an answer at hand.
const again = panel();
again.el._checkup = hints("a", 1);
again.el._dashboards = [];
again.el._openCheckup();
const opened = {
  view: again.el._view, pane: again.el._pane, asked: again.asked("checkup").length,
  title: again.el._selectedTitle(),
};
again.asked("checkup")[0].reject(new Error("down"));
await settle();
const openFailed = again.el._error;

// 3. The button is there without a single recorded dashboard.
const emptySide = again.el._renderSide();

// 4. A late answer after another dashboard was picked.
const late = panel();
late.el._dashboards = [{ key: "a", title: "Alpha", exists: true }];
late.el._openCheckup();
late.el._pick("a");
late.asked("checkup")[0].resolve(hints("a", 2));
await settle();
const lateAnswer = { view: late.el._view, count: late.el._checkup?.dashboards[0].hints.length };

// 5. Picking the row already selected leaves the overview too.
late.el._openCheckup();
late.el._pick("a");
const sameRow = late.el._view;

// 6. The mark in the list and the line above the history.
const marked = late.el._renderSide();
const simple = late.el._renderMain();
late.el._mode = "advanced";
const advanced = late.el._renderMain();
late.el._view = "checkup";
const overview = late.el._renderMain();

// 7. Hiding takes over the answer of the server.
const hide = panel();
hide.el._checkup = hints("a", 2);
hide.el._view = "checkup";
const hiding = hide.el._hideHints("a", "hints", true);
const fresh = hints("a", 0);
hide.asked("hide_hints")[0].resolve(fresh);
await hiding;
const hidden = {
  sent: hide.asked("hide_hints")[0].extra,
  taken: hide.el._checkup === fresh,
  checks: hide.asked("checkup").length,
};

// 8. An older check must not overwrite what hiding brought back.
const race = panel();
race.el._view = "checkup";
race.el._loadCheckup();
const second = race.el._hideHints("a", "hints", true);
race.asked("hide_hints")[0].resolve(hints("a", 0));
await second;
race.asked("checkup")[0].resolve(hints("a", 2));
await settle();
const afterRace = race.el._checkup.dashboards[0].hints.length;

// 9. One column, no dashboard chosen: the overview is still on screen.
const narrow = new Panel();
narrow.shadowRoot = node();
narrow._loadSidebar = async () => {};
narrow._call = () => new Promise(() => {});
narrow._dashboards = [];
narrow._openCheckup();
const bare = {
  pane: narrow.getAttribute("data-pane"),
  html: narrow.shadowRoot.innerHTML,
};

// 10. The ignored dashboards stay shown from one render to the next.
const shown = new Panel();
const buttons = [];
shown.shadowRoot = node();
shown.shadowRoot.querySelectorAll = (selector) => {
  if (selector !== "[data-ignored]") return [];
  const button = { closest: () => null, addEventListener: (_, run) => buttons.push(run) };
  return [button];
};
shown._loadSidebar = async () => {};
shown._dashboards = [];
shown._view = "checkup";
shown._checkup = hints("a", 1);
shown._checkup.dashboards[0].hidden = true;
const press = () => buttons.at(-1)({});
const states = [];
const look = () => states.push(shown.shadowRoot.innerHTML.includes('data-show="a"'));
shown._render(); look();
press(); look();
shown._render(); look();
press(); look();

console.log(JSON.stringify({
  afterFailure, opened, openFailed, emptySide, lateAnswer, sameRow,
  marked, simple, advanced, overview, hidden, afterRace, bare, states,
}));
"""


@pytest.fixture(scope="session")
def checkup_behaviour(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "checkup_behaviour", _CHECKUP_BEHAVIOUR)


def test_a_failed_check_does_not_cost_the_dashboard_list(checkup_behaviour):
    assert checkup_behaviour["afterFailure"] == {
        "dashboards": 1, "error": None, "checkup": None,
    }


def test_showing_the_ignored_dashboards_outlasts_a_render(checkup_behaviour):
    assert checkup_behaviour["states"] == [False, True, True, False]


def test_opening_the_overview_always_asks_again(checkup_behaviour):
    assert checkup_behaviour["opened"] == {
        "view": "checkup", "pane": "list", "asked": 1, "title": "Dashboard check",
    }
    # And there a failure is shown: somebody asked.
    assert checkup_behaviour["openFailed"] == "down"


def test_the_check_is_reachable_without_any_recorded_dashboard(checkup_behaviour):
    assert "data-checkup" in checkup_behaviour["emptySide"]
    assert "Nothing recorded yet." in checkup_behaviour["emptySide"]


def test_a_late_answer_does_not_bring_the_overview_back(checkup_behaviour):
    assert checkup_behaviour["lateAnswer"] == {"view": "history", "count": 2}


def test_picking_a_dashboard_leaves_the_overview(checkup_behaviour):
    assert checkup_behaviour["sameRow"] == "history"


def test_a_dashboard_with_hints_is_marked_and_says_so_in_both_modes(checkup_behaviour):
    assert "2 hints in the dashboard check" in checkup_behaviour["marked"]
    for mode in ("simple", "advanced"):
        assert "2 hints for this dashboard" in checkup_behaviour[mode]
    assert 'data-fix="a"' in checkup_behaviour["overview"]
    assert "2 hints for this dashboard" not in checkup_behaviour["overview"]


def test_hiding_takes_over_the_fresh_answer(checkup_behaviour):
    assert checkup_behaviour["hidden"] == {
        "sent": {"dashboard": "a", "what": "hints", "hidden": True},
        "taken": True,
        "checks": 0,
    }


def test_an_older_check_does_not_undo_what_hiding_answered(checkup_behaviour):
    assert checkup_behaviour["afterRace"] == 0


def test_the_overview_is_on_screen_with_one_column_and_no_dashboard(checkup_behaviour):
    bare = checkup_behaviour["bare"]
    assert bare["pane"] == "detail"
    assert 'data-back="1"' in bare["html"]
    assert 'class="find"' not in bare["html"]


_CHECKUP_FRESHNESS = """
const clean = () => ({ checked: true, failed: [], dashboards: [], unrecorded: [] });
const hinted = () => ({ ...clean(), dashboards: [{ key: "a", title: "A", hidden: false, hints: [
  { rule: "missing_path", view: 0, title: "Home", path: null, suggestion: "home",
    edit_url: "/a/0?edit=1" },
] }] });
const panel = () => {
  const el = new Panel();
  el._render = () => {};
  el._loadSidebar = async () => {};
  el._dashboards = [];
  const calls = [];
  el._call = (type, extra) =>
    new Promise((resolve, reject) => calls.push({ type, extra, resolve, reject }));
  const asked = (type) => calls.filter((c) => c.type === type);
  const page = () => {
    const html = el._renderMain();
    return {
      clean: html.includes("Nothing to fix"),
      failed: html.includes("could not be checked right now"),
      checking: html.includes("Checking the dashboards"),
      card: html.includes('data-fix="a"'),
    };
  };
  return { el, asked, page };
};
const opened = async (first) => {
  const p = panel();
  p.el._openCheckup();
  p.asked("checkup")[0].resolve(first);
  await settle();
  return p;
};

// 1. A clean answer, then opened again and the new question fails.
const reopen = await opened(clean());
const before = reopen.page();
reopen.el._openCheckup();
const whileOut = reopen.page();
reopen.asked("checkup")[1].reject(new Error("down"));
await settle();
const reopenFailed = { ...reopen.page(), error: reopen.el._error };

// 2. The same with a check in the background; the counts stay.
const quiet = await opened(clean());
quiet.el._loadCheckup();
quiet.asked("checkup")[1].reject(new Error("down"));
await settle();
const quietFailed = { ...quiet.page(), error: quiet.el._error };
const counted = await opened(hinted());
counted.el._loadCheckup();
counted.asked("checkup")[1].reject(new Error("down"));
await settle();
const stale = { ...counted.page(), side: counted.el._renderSide().includes("1 hint") };

// 3. A background check overtakes the open request, which answers first.
const overtaken = panel();
overtaken.el._openCheckup();
overtaken.el._loadCheckup();
overtaken.asked("checkup")[0].resolve(hinted());
await settle();
const overtakenOpen = overtaken.page();
const early = panel();
early.el._openCheckup();
early.el._loadCheckup();
early.asked("checkup")[0].resolve(clean());
await settle();
const overtakenClean = early.page();

// 4. A background check fails while hiding is out.
const hide = await opened(hinted());
const hiding = hide.el._hideHints("a", "hints", true);
hide.el._loadCheckup();
hide.asked("checkup")[1].reject(new Error("down"));
await settle();
hide.asked("hide_hints")[0].resolve(clean());
await hiding;
const hidAnyway = hide.page();

// 5. The reload button on the overview.
const reload = await opened(clean());
reload.el._guard(() => reload.el._refresh());
reload.asked("checkup")[1].reject(new Error("down"));
reload.asked("dashboards")[0].resolve({ dashboards: [] });
await settle();
const reloaded = reload.page();

console.log(JSON.stringify({
  before, whileOut, reopenFailed, quietFailed, stale, overtakenOpen,
  overtakenClean, hidAnyway, reloaded,
}));
"""


@pytest.fixture(scope="session")
def checkup_freshness(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "checkup_freshness", _CHECKUP_FRESHNESS)


def test_an_old_all_clear_is_not_repeated_while_the_new_check_is_out(checkup_freshness):
    assert checkup_freshness["before"]["clean"] is True
    assert checkup_freshness["whileOut"]["clean"] is False
    assert checkup_freshness["whileOut"]["checking"] is True


def test_a_failed_reopen_takes_the_old_all_clear_away(checkup_freshness):
    page = checkup_freshness["reopenFailed"]
    assert (page["clean"], page["failed"], page["error"]) == (False, True, "down")


def test_a_failed_background_check_is_said_on_the_open_overview(checkup_freshness):
    page = checkup_freshness["quietFailed"]
    assert (page["clean"], page["failed"], page["error"]) == (False, True, None)
    # What the last good answer found stays, and so does its count.
    stale = checkup_freshness["stale"]
    assert (stale["failed"], stale["card"], stale["side"]) == (True, True, True)


def test_being_overtaken_is_not_reported_as_a_failure(checkup_freshness):
    page = checkup_freshness["overtakenOpen"]
    assert (page["failed"], page["card"]) == (False, True)
    early = checkup_freshness["overtakenClean"]
    assert (early["failed"], early["clean"], early["checking"]) == (False, False, True)


def test_what_hiding_answered_outlives_a_failed_background_check(checkup_freshness):
    page = checkup_freshness["hidAnyway"]
    assert (page["card"], page["clean"], page["failed"]) == (False, False, True)


def test_the_reload_button_on_the_overview_shows_a_failed_check(checkup_freshness):
    page = checkup_freshness["reloaded"]
    assert (page["clean"], page["failed"]) == (False, True)


# What is on the screen while the question is out is what `_render` drew,
# not what `_renderMain` would draw if somebody asked it now.
_CHECKUP_PAINTS = """
const clean = () => ({ checked: true, failed: [], dashboards: [], unrecorded: [] });
const opened = async () => {
  const el = new Panel();
  el._dashboards = [];
  const painted = [];
  el._render = () => {
    const html = el._renderMain();
    painted.push({
      clean: html.includes("Nothing to fix"),
      failed: html.includes("could not be checked right now"),
      checking: html.includes("Checking the dashboards"),
    });
  };
  const calls = [];
  el._call = (type) =>
    new Promise((resolve, reject) => calls.push({ type, resolve, reject }));
  el._openCheckup();
  calls[0].resolve(clean());
  await settle();
  // Everything painted from here on, until the next answer.
  const whileOut = async (ask) => {
    painted.length = 0;
    ask();
    await settle();
    return [...painted];
  };
  return { el, calls, whileOut };
};

const open = await opened();
const reopened = await open.whileOut(() => open.el._openCheckup());

const broken = await opened();
broken.el._openCheckup();
broken.calls[1].reject(new Error("down"));
await settle();
const afterFailure = await broken.whileOut(() => broken.el._openCheckup());

const quiet = await opened();
const background = await quiet.whileOut(() => quiet.el._loadCheckup());

const hide = await opened();
const hiding = await hide.whileOut(() => hide.el._hideHints("a", "hints", true));

console.log(JSON.stringify({ reopened, afterFailure, background, hiding }));
"""


@pytest.fixture(scope="session")
def checkup_paints(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "checkup_paints", _CHECKUP_PAINTS)


def _only_checking(paints):
    assert paints, "nothing was painted while the question was out"
    for paint in paints:
        assert paint == {"clean": False, "failed": False, "checking": True}


def test_opening_never_paints_the_old_all_clear(checkup_paints):
    _only_checking(checkup_paints["reopened"])


def test_reopening_never_paints_the_old_failure(checkup_paints):
    _only_checking(checkup_paints["afterFailure"])


def test_a_background_check_repaints_the_open_overview_at_once(checkup_paints):
    _only_checking(checkup_paints["background"])


def test_hiding_never_paints_an_all_clear_before_its_answer(checkup_paints):
    _only_checking(checkup_paints["hiding"])


# A browser history of our own, and Home Assistant on top of it: every
# `location-changed` and `popstate` hands the panel its `route` again.
_CHECKUP_ADDRESS = """
const HOME = "/dashboard-history";
const CHECK = HOME + "/check";
const answers = {
  checkup: () => ({ checked: true, failed: [], unrecorded: [], dashboards: [] }),
  dashboards: () => ({ dashboards: [
    { key: "a", title: "Alpha <b>", exists: true }, { key: "b", title: "Beta", exists: true },
  ] }),
  history: () => ({ changes: [{ revision: "r1", message: "m", timestamp: 1 }] }),
  versions: () => ({ versions: [] }),
};

// `start` is the address the panel is loaded at, below HOME.
const page = async (start = "", { load = true, held = [] } = {}) => {
  const el = new Panel();
  el.shadowRoot = node();
  el._loadSidebar = async () => {};
  const p = { el, calls: [], held: [], events: [], pushed: [], replaced: [], scrolled: [] };
  let entries = [{ path: "/lovelace", state: null }, { path: HOME + start, state: null }];
  let at = 1;
  p.route = () => { el.route = { prefix: HOME, path: entries[at].path.slice(HOME.length) }; };
  p.go = (by) => { at += by; p.route(); };
  p.path = () => entries[at].path;
  p.depth = () => at;
  globalThis.location = { get pathname() { return entries[at].path; } };
  globalThis.history = {
    get state() { return entries[at].state; },
    pushState(state, _, path) {
      p.pushed.push({ state, path });
      entries = [...entries.slice(0, at + 1), { state, path }];
      at += 1;
    },
    replaceState(state, _, path) {
      p.replaced.push({ state, path });
      entries[at] = { state, path };
    },
    // Not at once, as in a browser; and the browser scrolls, too.
    back() {
      setTimeout(() => {
        p.go(-1);
        popped.splice(0).forEach((run) => run());
        p.scrolled.push("browser");
      }, 0);
    },
  };
  const popped = [];
  globalThis.addEventListener = (type, run) => { if (type === "popstate") popped.push(run); };
  globalThis.requestAnimationFrame = (run) => setTimeout(run, 0);
  // One column: whichever `data-pane` says is the only one with a height.
  Object.defineProperty(el.shadowRoot.querySelector(".mainwrap"), "offsetHeight", {
    get: () => (p.oneColumn && el.getAttribute("data-pane") === "list" ? 0 : 500),
  });
  globalThis.dispatchEvent = (event) => {
    p.events.push({ type: event.type, detail: event.detail });
    p.route();
  };
  globalThis.scrollY = 0;
  globalThis.scrollTo = (_, top) => p.scrolled.push(top);
  el.scrollIntoView = () => p.scrolled.push("top");
  el._call = (type, extra) => {
    p.calls.push({ type, ...extra });
    if (!held.includes(type)) return Promise.resolve((answers[type] ?? (() => ({})))());
    return new Promise((resolve, reject) => p.held.push({ type, extra, resolve, reject }));
  };
  p.asked = (type) => p.calls.filter((c) => c.type === type).length;
  p.click = (selector) => el.shadowRoot.querySelector(selector)._on.click({ stopPropagation() {} });
  p.html = () => el.shadowRoot.innerHTML;
  p.now = () => ({
    view: el._view, path: p.path(), selected: el._selected, pane: el.getAttribute("data-pane"),
  });
  p.route();
  if (load) { await el._loadDashboards(); await settle(); }
  p.scrolled.length = 0;
  return p;
};
const out = {};

// 1. Opening, and opening what is open.
{
  const p = await page();
  p.click("[data-checkup]");
  await settle();
  out.opened = { pushed: p.pushed, events: p.events, asked: p.asked("checkup"), ...p.now() };
  p.click("[data-checkup]");
  await settle();
  out.openedTwice = { pushed: p.pushed.length, asked: p.asked("checkup") };
}

// 2. Back and forward; the dashboard is as it was left.
{
  const p = await page();
  Object.assign(p.el, {
    _query: "lamp", _open: "r1", _compareMode: true,
    _compareSelection: [{ revision: "r1", label: "m" }],
  });
  globalThis.scrollY = 640;
  p.click("[data-checkup]");
  await settle();
  const loads = p.asked("history");
  p.scrolled.length = 0;
  p.go(-1);
  await settle();
  out.back = {
    ...p.now(), query: p.el._query, open: p.el._open, compare: p.el._compareSelection.length,
    reloaded: p.asked("history") - loads, scrolled: [...p.scrolled],
  };
  const before = p.asked("checkup");
  p.go(1);
  p.route();
  p.route();
  await settle();
  out.forward = { ...p.now(), asked: p.asked("checkup") - before, pushed: p.pushed.length };
}

// 3. The same address again leaves everything alone.
{
  const p = await page();
  const dialog = p.el.shadowRoot.querySelector("dialog.describe");
  dialog.showModal();
  const calls = p.calls.length;
  p.route();
  out.same = { open: dialog.open, calls: p.calls.length - calls, view: p.el._view };
}

// 4. The ways out: button, arrow, the selected row, another row.
out.left = {};
for (const [name, leave] of Object.entries({
  button: (p) => p.click("[data-leave]"),
  arrow: (p) => p.click(".back"),
  same: (p) => p.el._pick("a"),
  other: (p) => p.el._pick("b"),
})) {
  const p = await page();
  globalThis.scrollY = 300;
  p.click("[data-checkup]");
  await settle();
  p.scrolled.length = 0;
  leave(p);
  const atOnce = p.el._view;
  await settle(); await settle(); await settle();
  out.left[name] = {
    ...p.now(), atOnce, depth: p.depth(), replaced: p.replaced.length, scrolled: [...p.scrolled],
  };
}

// 5. The same from an address nobody of ours has put there.
out.direct = {};
for (const [name, leave] of Object.entries({
  button: (p) => p.click("[data-leave]"),
  arrow: (p) => p.click(".back"),
  other: (p) => p.el._pick("b"),
})) {
  const p = await page("/check");
  const loaded = { ...p.now(), checks: p.asked("checkup"), html: p.html() };
  leave(p);
  await settle(); await settle(); await settle();
  out.direct[name] = {
    loaded, ...p.now(), depth: p.depth(), replaced: p.replaced, events: p.events,
  };
}

// 6. One column: opened from the list, or from a dashboard.
out.column = {};
for (const pane of ["list", "detail"]) {
  for (const way of [".back", "[data-leave]"]) {
    const p = await page();
    p.oneColumn = true;
    p.el._pane = pane;
    p.el._render();
    globalThis.scrollY = 90;
    p.click("[data-checkup]");
    await settle();
    const during = p.el.getAttribute("data-pane");
    const arrow = /Back to ([^"]*)"\\s+aria-label/.exec(p.html())[1];
    p.scrolled.length = 0;
    p.click(way);
    await settle(); await settle(); await settle();
    out.column[pane + way] = { during, arrow, pane: p.now().pane, scrolled: p.scrolled.at(-1) };
  }
}

// 7. The route arrives before anything is loaded: nothing to ask or draw.
{
  const p = await page("/check", { load: false });
  out.early = { view: p.el._view, calls: p.calls.length, html: p.html() };
}

// 8. A dialog is open when the address changes.
out.dialogs = {};
for (const [name, start, open] of [
  ["restore", "", (el) => el._restoreState("r1", "Back")],
  ["describe", "", (el) => el._describe("r1")],
  ["fix", "/check", (el) => el._openFix(null)],
]) {
  const p = await page(start);
  answers.fix_paths = () => ({ dashboards: [{ key: "a", title: "A", stamp: "s", error: null,
    diff: "+x", views: [{ view: 0, title: "Home", chosen: "home" }] }] });
  answers.restore_state = () => ({ preview: "+x" });
  if (!start) { p.click("[data-checkup]"); await settle(); p.go(-1); await settle(); }
  open(p.el);
  await settle();
  const dialog = p.el.shadowRoot.querySelector("dialog[open]");
  const calls = p.calls.length;
  if (start) p.el.route = { prefix: HOME, path: "" };
  else p.go(1);
  await settle();
  out.dialogs[name] = {
    wasOpen: Boolean(dialog), open: dialog?.open, answer: dialog?.returnValue,
    sent: p.calls.slice(calls).filter((c) => c.type !== "checkup").length,
    view: p.el._view, busy: p.el._busy,
  };
}

// 9. The preview is still out when the address changes, and changes back.
out.late = {};
for (const [name, type, start, open] of [
  ["restore", "restore_state", "", (el) => el._restoreState("r1", "Back")],
  ["fix", "fix_paths", "/check", (el) => el._openFix(null)],
]) {
  const p = await page(start, { held: [type] });
  open(p.el);
  p.el.route = { prefix: HOME, path: start ? "" : "/check" };
  p.el.route = { prefix: HOME, path: start };
  p.held[0].resolve(answers[type]());
  await settle();
  out.late[name] = {
    open: Boolean(p.el.shadowRoot.querySelector("dialog[open]")),
    calls: p.asked(type), view: p.el._view,
  };
}

// 10. A confirm that was sent finishes, and asks no second question.
{
  const p = await page("", { held: ["restore_state"] });
  p.el._recorded = async () => {};
  p.el._restoreState("r1", "Back");
  p.held[0].resolve({ preview: "+x" });
  await settle();
  p.el.shadowRoot.querySelector("dialog[open]").close("apply");
  await settle();
  const sent = p.held[1].extra.confirm;
  p.el.route = { prefix: HOME, path: "/check" };
  p.held[1].resolve({ error: "not recorded", unrecorded_state: true });
  await settle();
  out.confirmed = {
    sent, calls: p.asked("restore_state"), view: p.el._view,
    open: Boolean(p.el.shadowRoot.querySelector("dialog[open]")),
  };
}

// 11. The list selects a dashboard while a fix preview is out.
{
  const p = await page("/check", { load: false, held: ["dashboards", "fix_paths"] });
  const loading = p.el._loadDashboards();
  p.el._openFix(null);
  p.held.find((c) => c.type === "dashboards").resolve(answers.dashboards());
  await loading;
  const selected = p.el._selected;
  p.held.find((c) => c.type === "fix_paths").resolve(answers.fix_paths());
  await settle();
  out.duringLoad = {
    selected, scrolled: p.scrolled, view: p.el._view,
    open: Boolean(p.el.shadowRoot.querySelector("dialog[open]")),
  };
}

// 12. Forward while a history is being forgotten: it is gone afterwards.
{
  const p = await page("", { held: ["forget"] });
  p.el._forget();
  p.held[0].resolve({ states: 1 });
  await settle();
  p.el.shadowRoot.querySelector("dialog[open]").close("forget");
  await settle();
  p.el.route = { prefix: HOME, path: "/check" };
  answers.dashboards = () => ({ dashboards: [{ key: "b", title: "Beta", exists: true }] });
  p.held[1].resolve({});
  await settle(); await settle(); await settle();
  p.el._unwatchSilence();
  out.forgotten = { selected: p.el._selected, view: p.el._view, locked: Boolean(p.el._forgetting) };
}

// 13. No route, then no browser history either.
out.bare = [];
for (const without of [["route"], ["route", "history", "location"]]) {
  const p = await page();
  p.el._route = undefined;
  if (without.includes("history")) { delete globalThis.history; delete globalThis.location; }
  p.click("[data-checkup]");
  await settle();
  const open = p.el._view;
  p.click("[data-leave]");
  await settle();
  out.bare.push({ open, left: p.el._view, touched: p.pushed.length + p.replaced.length });
}

// 14. A confirmed write throws: still here, on the overview, or elsewhere.
// "lost" is the connection going away for the reload as well.
out.threw = {};
const both = () => ({ dashboards: [
  { key: "a", title: "Alpha <b>", exists: true }, { key: "b", title: "Beta", exists: true },
] });
for (const [flow, type, box, apply, open] of [
  ["restore", "restore_state", "dialog.confirm", "apply", (el) => el._restoreState("r1", "Back")],
  ["replace", "restore_state", "dialog.replace", "apply", (el) => el._openReplace("r1")],
  ["version", "create_version", "dialog.version", "create", (el) => el._createVersion("r1")],
]) {
  for (const way of ["stay", "overview", "other", "lost", "retry"]) {
    if (way === "retry" && flow === "version") continue;
    answers.dashboards = both;
    answers.next_versions = () => ({ candidates: { patch: "a/v1.0.1" } });
    const p = await page("", { held: [type] });
    p.el._recorded = async () => {};
    open(p.el);
    await settle();
    if (type === "restore_state") p.held.shift().resolve({ preview: "+x" });
    await settle();
    p.el.shadowRoot.querySelector(box).close(apply);
    await settle();
    if (way === "retry") {
      p.held.shift().resolve({ error: "not recorded", unrecorded_state: true });
      await settle();
      p.el.shadowRoot.querySelector(box).close("apply");
      await settle();
    }
    const sent = p.held[0].extra;
    if (way === "other") p.el._pick("b");
    else if (way !== "stay") p.click("[data-checkup]");
    await settle();
    if (way === "lost") answers.dashboards = () => Promise.reject(3);
    p.held[0].reject(way === "lost" ? 3 : new Error("went <away>"));
    await settle(); await settle(); await settle();
    out.threw[`${flow} ${way}`] = {
      confirmed: type === "create_version" || sent.confirm,
      override: Boolean(sent.override_unrecorded_state),
      error: p.el._error, view: p.el._view, busy: p.el._busy,
      shown: p.html().split("went &lt;away&gt;").length - 1,
      raw: p.html().includes("went <away>"),
    };
  }
}
answers.dashboards = both;

// 15. Another dashboard is picked while a history is being forgotten.
{
  const p = await page("", { held: ["forget"] });
  p.el._forget();
  p.held[0].resolve({ states: 1 });
  await settle();
  p.el.shadowRoot.querySelector("dialog[open]").close("forget");
  await settle();
  p.el._pick("b");
  await settle();
  // Were the page cleared, the list would select its first one, Gamma.
  answers.dashboards = () => ({ dashboards: [
    { key: "c", title: "Gamma", exists: true }, { key: "b", title: "Beta", exists: true },
  ] });
  p.held[1].resolve({});
  await settle(); await settle(); await settle();
  p.el._unwatchSilence();
  out.forgottenElsewhere = {
    selected: p.el._selected, pane: p.el._pane, changes: p.el._changes.length,
    locked: Boolean(p.el._forgetting),
  };
}

console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="session")
def checkup_address(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "checkup_address", _CHECKUP_ADDRESS)


_HISTORY = "/dashboard-history"
_CHECK = "/dashboard-history/check"


def test_opening_the_overview_adds_one_entry_and_announces_it(checkup_address):
    opened = checkup_address["opened"]
    assert opened["pushed"] == [
        {"state": {"from": _HISTORY, "dashboardHistory": True}, "path": _CHECK}
    ]
    assert opened["events"] == [
        {"type": "location-changed", "detail": {"replace": False}}
    ]
    # Once with the list, once for opening; the route it causes adds none.
    assert (opened["view"], opened["asked"]) == ("checkup", 2)
    assert checkup_address["openedTwice"] == {"pushed": 1, "asked": 3}


def test_browser_back_returns_to_the_dashboard_as_it_was(checkup_address):
    assert checkup_address["back"] == {
        "view": "history", "path": _HISTORY, "selected": "a", "pane": "list",
        "query": "lamp", "open": "r1", "compare": 1, "reloaded": 0,
        "scrolled": [640],
    }


def test_browser_forward_opens_the_overview_and_asks_once(checkup_address):
    forward = checkup_address["forward"]
    assert (forward["view"], forward["path"]) == ("checkup", _CHECK)
    assert (forward["asked"], forward["pushed"]) == (1, 1)


def test_the_same_address_again_does_nothing(checkup_address):
    assert checkup_address["same"] == {"open": True, "calls": 0, "view": "history"}


@pytest.mark.parametrize("way", ["button", "arrow", "same", "other"])
def test_leaving_takes_the_entry_back(checkup_address, way):
    left = checkup_address["left"][way]
    assert (left["atOnce"], left["view"], left["path"]) == (
        "history", "history", _HISTORY)
    assert (left["depth"], left["replaced"]) == (1, 0)
    assert left["selected"] == ("b" if way == "other" else "a")
    assert left["scrolled"][-1] == ("top" if way == "other" else 300)


@pytest.mark.parametrize("way", ["button", "arrow", "other"])
def test_loaded_directly_the_overview_stays_until_it_is_left(checkup_address, way):
    page = checkup_address["direct"][way]
    loaded = page["loaded"]
    assert (loaded["view"], loaded["selected"], loaded["pane"]) == (
        "checkup", "a", "detail")
    assert loaded["checks"] == 1
    assert "Back to Alpha &lt;b&gt;</button>" in loaded["html"]
    # There is no entry of ours to go back to, so the address is replaced.
    assert (page["view"], page["path"], page["depth"]) == ("history", _HISTORY, 1)
    assert page["replaced"] == [{"state": None, "path": _HISTORY}]
    assert page["events"] == [
        {"type": "location-changed", "detail": {"replace": True}}
    ]


def test_with_one_column_the_arrow_leads_where_the_overview_was_opened(checkup_address):
    column = checkup_address["column"]
    assert column["list.back"] == {
        "during": "detail", "arrow": "the dashboard list", "pane": "list",
        "scrolled": 90,
    }
    assert column["detail.back"] == {
        "during": "detail", "arrow": "Alpha &lt;b&gt;", "pane": "detail",
        "scrolled": 90,
    }
    # The button names a dashboard and shows it, wherever one came from.
    assert column["list[data-leave]"]["pane"] == "detail"
    assert column["list[data-leave]"]["scrolled"] == "top"
    assert column["detail[data-leave]"]["scrolled"] == 90


def test_a_route_before_anything_is_loaded_only_sets_the_view(checkup_address):
    assert checkup_address["early"] == {"view": "checkup", "calls": 0, "html": ""}


@pytest.mark.parametrize("name", ["restore", "describe", "fix"])
def test_an_open_dialog_is_cancelled_when_the_address_changes(checkup_address, name):
    assert checkup_address["dialogs"][name] == {
        "wasOpen": True, "open": False, "answer": "cancel", "sent": 0,
        "view": "history" if name == "fix" else "checkup", "busy": 0,
    }


@pytest.mark.parametrize("name", ["restore", "fix"])
def test_a_late_preview_opens_no_dialog_after_the_address_changed(checkup_address, name):
    late = checkup_address["late"][name]
    assert (late["open"], late["calls"]) == (False, 1)


def test_a_confirm_already_sent_asks_no_second_question(checkup_address):
    assert checkup_address["confirmed"] == {
        "sent": True, "calls": 2, "view": "checkup", "open": False,
    }


def test_the_automatic_selection_leaves_the_overview_alone(checkup_address):
    assert checkup_address["duringLoad"] == {
        "selected": "a", "scrolled": [], "view": "checkup", "open": True,
    }


def test_a_forgotten_dashboard_is_gone_even_if_the_view_changed(checkup_address):
    assert checkup_address["forgotten"] == {
        "selected": "b", "view": "checkup", "locked": False,
    }


def test_forgetting_leaves_a_dashboard_picked_meanwhile_alone(checkup_address):
    assert checkup_address["forgottenElsewhere"] == {
        "selected": "b", "pane": "detail", "changes": 1, "locked": False,
    }


_LOST = (
    "Lost the connection to Home Assistant. "
    "The history loads again once it is back."
)


@pytest.mark.parametrize("flow", ["restore", "replace", "version"])
def test_a_confirmed_write_that_throws_is_said_once(checkup_address, flow):
    def threw(way):
        return checkup_address["threw"][f"{flow} {way}"]

    first = {"confirmed": True, "override": False, "busy": 0, "raw": False}
    assert threw("stay") == {
        **first, "view": "history", "error": "went <away>", "shown": 1,
    }
    # The overview names no dashboard of its own, so the message does.
    assert threw("overview") == {
        **first, "view": "checkup", "error": "Alpha <b>: went <away>", "shown": 1,
    }
    # Over another dashboard's history it would be in the wrong place.
    assert threw("other") == {**first, "view": "history", "error": None, "shown": 0}
    # Word for word, or the reload on reconnect does not know it, and
    # without a claim that something was written.
    assert threw("lost") == {**first, "view": "checkup", "error": _LOST, "shown": 0}


@pytest.mark.parametrize("flow", ["restore", "replace"])
def test_a_second_write_that_throws_is_said_too(checkup_address, flow):
    assert checkup_address["threw"][f"{flow} retry"] == {
        "confirmed": True, "override": True, "busy": 0, "raw": False,
        "view": "checkup", "error": "Alpha <b>: went <away>", "shown": 1,
    }


def test_without_a_route_or_a_browser_history_the_view_still_changes(checkup_address):
    assert checkup_address["bare"] == [
        {"open": "checkup", "left": "history", "touched": 0}] * 2


# -- the check grouped like the dashboard list -------------------------------

_CHECKUP_GROUPS = """
const { when } = await import(new URL("./panel/render.js", %(url)s).href);
""" + _PANEL_SHAPE + """
const hint = (key) => ({
  rule: "missing_path", view: 0, title: "Home", path: null, suggestion: "home",
  edit_url: `/${key}/0?edit=1`,
});
const hinted = (key, title, more) => ({ key, title, hidden: false, hints: [hint(key)], ...more });
const without = (key, title, reason, more) => ({ key, title, reason, hidden: false, ...more });
const panels = {
  "s-one": panel("s-one", "One"),
  "s-two": panel("s-two", "Two"),
  "s-yaml": panel("s-yaml", "Yaml"),
  "x-old": panel("x-old", "Old", { show_in_sidebar: false }),
  "x-never": panel("x-never", "Never", { show_in_sidebar: false }),
  "x-quiet": panel("x-quiet", "Quiet", { show_in_sidebar: false }),
  lovelace: panel("lovelace", "Overview"),
};
// As the server lists them, which is nobody's sidebar.
const checked = () => ({ checked: true, failed: [], dashboards: [
  hinted("x-old", "Old"), hinted("s-one", "One"), hinted("ghost", "Ghost"),
  hinted("s-two", "Two"), hinted("x-quiet", "Quiet", { hidden: true }),
], unrecorded: [
  without("x-never", "Never", "never_saved"), without("s-yaml", "Yaml", "yaml"),
  without("bad/<b>", "Bad", "unsafe_key"),
] });
const recorded = (key, last_change, never_changed) =>
  ({ key, title: key, exists: true, last_change, never_changed });
const page = (data, hass) => {
  const el = new Panel();
  el._render = () => {};
  el._view = "checkup";
  el._checkup = data;
  el._showIgnored = true;
  el._hass = hass;
  el._sidebar = { panelOrder: ["s-two", "s-one"], hiddenPanels: [] };
  el._dashboards = [
    recorded("s-two", 1700000000, false), recorded("s-one", 1600000000, true),
    recorded("x-old", null, false), recorded("x-quiet", 1500000000, false),
    // Recorded once, and not any more: moved to YAML, and deleted before
    // another dashboard was made under the same URL.
    recorded("s-yaml", 1700000000, true),
    { ...recorded("x-never", 1700000000, false), exists: false },
  ];
  return el._renderMain();
};
const hass = { panels, locale: { language: "en" } };
const data = checked();
const inside = { ...checked(), unrecorded: [], dashboards: [hinted("s-one", "One")] };
const outside = { ...checked(), unrecorded: [], dashboards: [hinted("x-old", "Old")] };
const unrecorded = { ...checked(), dashboards: [], unrecorded: [
  without("s-yaml", "Yaml", "yaml"), without("x-never", "Never", "never_saved"),
] };
const ignoredToo = { ...unrecorded,
  unrecorded: unrecorded.unrecorded.map((u) => ({ ...u, hidden: true })) };
const home = { ...checked(), unrecorded: [], dashboards: [hinted("_default", "Overview")] };
console.log(JSON.stringify({
  grouped: page(data, hass), unknown: page(checked(), {}),
  inside: page(inside, hass), outside: page(outside, hass),
  unrecorded: page(unrecorded, hass), ignoredToo: page(ignoredToo, hass), home: page(home, hass),
  changed: when(1700000000), began: when(1600000000), quiet: when(1500000000),
}));
"""


@pytest.fixture(scope="session")
def checkup_groups(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "checkup_groups", _CHECKUP_GROUPS)


def _card_titles(html):
    return re.findall(r"<h3>([^<]*)</h3>", html)


def _card(html, title):
    return html[html.index(f"<h3>{title}</h3>"):].split('<div class="card', 1)[0]


def test_the_check_follows_the_sidebar_and_sets_the_rest_apart(checkup_groups):
    html = checkup_groups["grouped"]
    inside, rest = html.split(">Not in the sidebar</h2>")
    apart, ignored = rest.split(">Ignored</h2>")
    # The user's own arrangement; hints first, then what is not recorded.
    assert _card_titles(inside) == ["Two", "One", "Yaml"]
    # "Ghost" and "Bad" have no panel at all and are listed all the same.
    assert _card_titles(apart) == ["Ghost", "Old", "Bad", "Never"]
    assert _card_titles(ignored) == ["Quiet"]
    assert (
        "These dashboards still exist, but your sidebar does not show them." in apart
    )


def test_without_a_sidebar_to_go_by_the_check_is_one_list(checkup_groups):
    html = checkup_groups["unknown"]
    assert "Not in the sidebar" not in html
    assert _card_titles(html) == [
        "Old", "One", "Ghost", "Two", "Never", "Yaml", "Bad", "Quiet",
    ]


def test_an_empty_group_has_no_heading(checkup_groups):
    assert "Not in the sidebar" not in checkup_groups["inside"]
    assert "Not in the sidebar" in checkup_groups["outside"]


def test_a_card_shows_its_key_and_its_last_change(checkup_groups):
    html = checkup_groups["grouped"]
    _in_order(_card(html, "Two"), "Two", "s-two",
              f"Last changed {checkup_groups['changed']}")
    _in_order(_card(html, "One"), "One", "s-one",
              f"No change since recording began on {checkup_groups['began']}")
    # An ignored card is as recognisable as any other.
    _in_order(_card(html, "Quiet"), "x-quiet",
              f"Last changed {checkup_groups['quiet']}")
    # No date from the server, and a dashboard the list does not know.
    for title in ("Old", "Ghost", "Yaml"):
        assert "Last changed" not in _card(html, title)
        assert "No change since" not in _card(html, title)


def test_a_dashboard_not_recorded_shows_no_date_from_its_past(checkup_groups):
    for name in ("unrecorded", "ignoredToo"):
        html = checkup_groups[name]
        assert sorted(_card_titles(html)) == ["Never", "Yaml"]
        assert "Last changed" not in html
        assert "No change since" not in html


def test_a_card_links_to_its_dashboard_without_the_editor(checkup_groups):
    html = checkup_groups["grouped"]
    for title, key in (("Two", "s-two"), ("Yaml", "s-yaml"), ("Quiet", "x-quiet")):
        assert f'<a href="/{key}"' in _card(html, title)
        assert ">Open dashboard</a>" in _card(html, title)
    assert "Open dashboard" not in _card(html, "Bad")
    assert "bad/&lt;b&gt;" in _card(html, "Bad")
    # Home Assistant knows the default dashboard under another address.
    assert '<a href="/lovelace"' in _card(checkup_groups["home"], "Overview")


# -- the hints above a dashboard's history -----------------------------------

# The real `_render` against the stand-in shadow root. Alpha has two hints,
# Beta one, and Gamma's are ignored.
_HINTS_HERE = """
const hint = (view, suggestion) => ({
  rule: "missing_path", view, title: "Home", path: null, suggestion, edit_url: "/x",
});
const checkup = (forAlpha = 2) => ({ checked: true, failed: [], unrecorded: [], dashboards: [
  { key: "a", title: "Alpha", hidden: false,
    hints: [hint(0, "home"), hint(3, "home-2")].slice(0, forAlpha) },
  { key: "b", title: "Beta", hidden: false, hints: [hint(1, "home")] },
  { key: "c", title: "Gamma", hidden: true, hints: [hint(0, "home")] },
] });
const previewed = (key) => ({ applied: false, dashboards: [{
  key, title: key, stamp: "s", costs_undo: false, diff: "+x", error: null,
  views: [{ ...hint(0, "home"), chosen: "home" }],
}] });
const HELD = ["fix_paths", "hide_hints"];
const page = () => {
  const el = new Panel();
  el.shadowRoot = node();
  el._loadSidebar = async () => {};
  const list = ["a", "b", "c"].map((key) => ({ key, title: key, exists: true }));
  const p = { el, held: [], calls: [], now: checkup(), scrolls: 0 };
  Object.assign(el, { _dashboards: list, _checkup: checkup(), _selected: "a" });
  el.scrollIntoView = () => { p.scrolls += 1; };
  el._call = (type, extra) => {
    p.calls.push(type);
    if (HELD.includes(type))
      return new Promise((resolve, reject) => p.held.push({ type, extra, resolve, reject }));
    return Promise.resolve({
      checkup: p.now, dashboards: { dashboards: list },
      history: { changes: [{ revision: "new", message: "m", timestamp: 1 }] },
      versions: { versions: [] },
    }[type] ?? {});
  };
  p.click = (selector, dataset = {}) => {
    const button = el.shadowRoot.querySelector(selector);
    button.dataset = dataset;
    button._on.click({ stopPropagation() {} });
  };
  p.toggle = (key, open) => {
    const fold = el.shadowRoot.querySelector("details[data-key]");
    fold.dataset = { key };
    el._render();
    fold.open = open;
    fold._on.toggle();
    fold.open = false;
  };
  p.line = () => {
    const html = el.shadowRoot.innerHTML;
    const tag = /<details class="hintline"([^>]*)>/.exec(html);
    return tag ? { key: /data-key="([^"]*)"/.exec(tag[1])[1], open: tag[1].includes("open") } : null;
  };
  p.dialog = () => Boolean(el.shadowRoot.querySelector("dialog[open]"));
  p.count = () => /<\\/svg>([0-9]+)<\\/span>/.exec(
    el._renderSide())?.[1] ?? null;
  el._render();
  return p;
};
const out = {};

// 1. The fold: across renders, modes and dashboards.
{
  const p = page();
  const first = p.line();
  p.toggle(first.key, true);
  p.el._render();
  const kept = p.line().open;
  p.el._mode = p.el._mode === "simple" ? "advanced" : "simple";
  p.el._render();
  const otherMode = p.line().open;
  await p.el._pick("b");
  const other = p.line();
  await p.el._pick("a");
  out.fold = { first: first.open, kept, otherMode, other: other.open,
    ownKey: other.key !== first.key, back: p.line().open };
  // Nothing left, and later a new hint: that one starts closed.
  p.now = checkup(0);
  await p.el._loadCheckup();
  const gone = p.line();
  p.now = checkup();
  await p.el._loadCheckup();
  out.returned = { gone, open: p.line().open };
}

// 2. All paths of this dashboard, saved from here.
{
  const p = page();
  const { key } = p.line();
  p.toggle(key, true);
  p.click("[data-fix-dashboard]", { fixDashboard: "a" });
  const asked = p.held[0].extra;
  p.held[0].resolve(previewed("a"));
  await settle();
  const opened = p.dialog();
  p.el.shadowRoot.querySelector("dialog[open]").close("apply");
  await settle();
  p.now = checkup(1);
  p.held[1].resolve({ applied: true, dashboards: [{ key: "a", title: "Alpha", error: null }] });
  await settle();
  p.el._onRecorded({ data: { dashboards: ["a"] } });
  await settle(); await settle();
  out.saved = {
    asked, opened, confirm: p.held[1].extra.confirm, view: p.el._view, selected: p.el._selected,
    newest: p.el._changes[0]?.revision, hints: p.el._checkup.dashboards[0].hints.length,
    open: p.line().open, scrolls: p.scrolls, busy: p.el._busy, error: p.el._error,
  };
}

// 3. The preview arrives, or fails, after something else was picked.
out.late = {};
for (const [name, leave] of Object.entries({
  other: (p) => p.el._pick("b"),
  thereAndBack: (p) => { p.el._pick("b"); p.el._pick("a"); },
  overview: (p) => { p.el._openCheckup(); },
})) {
  for (const way of ["answers", "fails", "refuses"]) {
    const p = page();
    p.click("[data-fix]", { fix: "a", view: "3" });
    leave(p);
    await settle();
    if (way === "answers") p.held[0].resolve(previewed("a"));
    else if (way === "fails") p.held[0].reject(new Error("down"));
    else p.held[0].resolve({ applied: false, error: "refused" });
    await settle();
    out.late[`${name} ${way}`] = {
      dialog: p.dialog(), error: p.el._error, asked: p.held[0].extra.fixes,
    };
  }
}

// 4. A failure while still there is said, and brought into view.
{
  const p = page();
  p.click("[data-fix]", { fix: "a", view: "0" });
  p.held[0].reject(new Error("down"));
  await settle();
  const fix = { error: p.el._error, scrolls: p.scrolls };
  p.click("[data-hide]", { hide: "a", what: "hints" });
  p.held[1].reject(new Error("no"));
  await settle();
  out.failed = { fix, ignore: { error: p.el._error, scrolls: p.scrolls } };
}

// 5. Ignored from here: the line goes, and the count follows.
{
  const p = page();
  const before = p.count();
  p.click("[data-hide]", { hide: "a", what: "hints" });
  const sent = p.held[0].extra;
  const answer = checkup();
  answer.dashboards[0].hidden = true;
  p.held[0].resolve(answer);
  await settle();
  out.ignored = { sent, before, after: p.count(), line: p.line(),
    view: p.el._view, selected: p.el._selected, scrolls: p.scrolls };
}

// 6. Ignoring fails after something else was picked.
out.lateIgnore = {};
for (const [name, leave] of Object.entries({
  other: (p) => p.el._pick("b"),
  overview: (p) => { p.el._openCheckup(); },
})) {
  const p = page();
  p.click("[data-hide]", { hide: "a", what: "hints" });
  leave(p);
  await settle();
  const scrolls = p.scrolls;
  p.held[0].reject(new Error("no"));
  await settle();
  out.lateIgnore[name] = { error: p.el._error, scrolled: p.scrolls - scrolls };
}

// 7. The way to the overview.
{
  const p = page();
  p.click("[data-checkup]");
  await settle();
  out.overview = p.el._view;
}

// 8. The save itself fails: still here, or over another dashboard.
out.saveFailed = {};
for (const way of ["stay", "other"]) {
  const p = page();
  p.toggle(p.line().key, true);
  p.click("[data-fix-dashboard]", { fixDashboard: "a" });
  const answer = previewed("a");
  answer.dashboards[0].title = "Alpha <b>";
  p.held[0].resolve(answer);
  await settle();
  p.el.shadowRoot.querySelector("dialog[open]").close("apply");
  await settle();
  if (way === "other") await p.el._pick("b");
  p.held[1].reject(new Error("went away"));
  await settle(); await settle();
  const html = p.el.shadowRoot.innerHTML;
  out.saveFailed[way] = {
    confirm: p.held[1].extra.confirm, error: p.el._error, view: p.el._view,
    selected: p.el._selected, open: p.line().open,
    hints: p.el._checkup.dashboards[0].hints.length,
    shown: html.split("Alpha &lt;b&gt; failed: went away").length - 1,
    raw: html.includes("Alpha <b> failed"),
    inView: p.scrolls > 0, busy: p.el._busy,
  };
}

console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="session")
def hints_here(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "hints_here", _HINTS_HERE)


def test_the_fold_belongs_to_one_dashboard_and_outlasts_a_render(hints_here):
    assert hints_here["fold"] == {
        "first": False, "kept": True, "otherMode": True,
        "other": False, "ownKey": True, "back": True,
    }


def test_a_new_hint_after_the_last_one_was_fixed_starts_closed(hints_here):
    assert hints_here["returned"] == {"gone": None, "open": False}


def test_all_paths_means_those_of_this_dashboard(hints_here):
    assert hints_here["saved"]["asked"] == {
        "fixes": [{"dashboard": "a", "views": [
            {"view": 0, "path": "home"}, {"view": 3, "path": "home-2"},
        ]}],
        "confirm": False,
    }


def test_saving_from_the_dashboard_stays_there_and_shows_what_is_new(hints_here):
    saved = {k: v for k, v in hints_here["saved"].items() if k != "asked"}
    assert saved == {
        "opened": True, "confirm": True, "view": "history", "selected": "a",
        "newest": "new", "hints": 1, "open": True, "scrolls": 0, "busy": 0,
        "error": None,
    }


@pytest.mark.parametrize("way", ["answers", "fails", "refuses"])
@pytest.mark.parametrize("left_for", ["other", "thereAndBack", "overview"])
def test_a_late_preview_opens_and_says_nothing_elsewhere(hints_here, left_for, way):
    assert hints_here["late"][f"{left_for} {way}"] == {
        "dialog": False, "error": None,
        "asked": [{"dashboard": "a", "views": [{"view": 3, "path": "home-2"}]}],
    }


def test_a_failure_above_the_history_is_brought_into_view(hints_here):
    assert hints_here["failed"] == {
        "fix": {"error": "down", "scrolls": 1},
        "ignore": {"error": "no", "scrolls": 2},
    }


def test_ignoring_above_the_history_takes_the_line_and_the_count(hints_here):
    assert hints_here["ignored"] == {
        "sent": {"dashboard": "a", "what": "hints", "hidden": True},
        "before": "3", "after": "1", "line": None,
        "view": "history", "selected": "a", "scrolls": 0,
    }


@pytest.mark.parametrize("left_for", ["other", "overview"])
def test_a_late_failure_to_ignore_is_not_said_elsewhere(hints_here, left_for):
    assert hints_here["lateIgnore"][left_for] == {"error": None, "scrolled": 0}


@pytest.mark.parametrize("way", ["stay", "other"])
def test_a_failed_save_names_its_dashboard_wherever_it_is_said(hints_here, way):
    stay = way == "stay"
    assert hints_here["saveFailed"][way] == {
        "confirm": True, "view": "history", "selected": "a" if stay else "b",
        "error": "Saving the URL paths for Alpha <b> failed: went away",
        "open": stay, "hints": 2, "shown": 1, "raw": False,
        "inView": True, "busy": 0,
    }


def test_all_dashboards_are_one_click_away(hints_here):
    assert hints_here["overview"] == "checkup"


# -- the dialog that fixes view paths ---------------------------------------

_FIX_MARKUP = """
const check = await import(new URL("./panel/checkup.js", %(url)s).href);
const view = (number, title, chosen) => ({
  rule: "missing_path", view: number, title, path: null, suggestion: chosen,
  edit_url: `/k/${number}?edit=1`, chosen,
});
const entry = (key, more = {}) => ({
  key, title: key, stamp: `${key}-1`, costs_undo: false,
  views: [view(0, "Home", "home")], diff: `-old\\n+path: ${key}`, error: null, ...more,
});
const previewed = (...dashboards) => ({ applied: false, dashboards });
const nasty = '"><img src=x onerror=alert(1)>';
console.log(JSON.stringify({
  mixed: check.renderFixPreview(previewed(
    entry("a", { costs_undo: true }), entry("b"), entry("c", { costs_undo: true }),
  ), true),
  one: check.renderFixPreview(previewed(entry("a", { title: "Alpha" })), false),
  broken: check.renderFixPreview(previewed(
    entry("good"),
    entry("bad", { stamp: null, diff: "", error: "A URL path must not be a number." }),
  ), true),
  unknown: check.renderFixPreview(previewed(
    entry("gone", { stamp: null, diff: "", views: [], error: "no such dashboard" }),
  ), false),
  nasty: check.renderFixPreview(previewed(
    entry(nasty, { views: [view(0, nasty, nasty)], diff: `+${nasty}` }),
    entry("bad", { stamp: null, diff: "", error: nasty }),
  ), true),
}));
"""


@pytest.fixture(scope="session")
def fix_markup(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "fix_markup", _FIX_MARKUP)


def test_the_warning_stands_only_where_undo_is_lost(fix_markup):
    warning = "can then no longer be undone"
    assert fix_markup["mixed"].count(warning) == 2
    assert fix_markup["one"].count(warning) == 0


def test_an_error_of_one_dashboard_is_shown_beside_it(fix_markup):
    html = fix_markup["broken"]
    good, bad = html.split("<h3>bad</h3>")
    assert "must not be a number" in bad
    assert "must not be a number" not in good
    # The reason alone: an empty diff would claim there is no difference.
    assert "path: good" in good
    assert "Technical details" not in bad
    assert "No difference" not in html
    assert "no such dashboard" in fix_markup["unknown"]


def test_the_fix_preview_escapes_titles(fix_markup):
    # Title, view title, path, diff and error are all `"><img ...>`.
    assert "<img" not in fix_markup["nasty"]
    assert "&quot;&gt;&lt;img" in fix_markup["nasty"]


def test_the_fix_fields_are_named_for_a_screen_reader(fix_markup):
    # Several views: a tick before each, also for a dashboard with one.
    assert fix_markup["mixed"].count('type="checkbox" checked') == 3
    assert 'aria-label="Fix view 1 of a"' in fix_markup["mixed"]
    assert 'type="checkbox"' not in fix_markup["one"]
    assert 'aria-label="URL path for &quot;Home&quot; (view 1) of Alpha"' in fix_markup["one"]
    assert 'value="home"' in fix_markup["one"]
    assert 'role="alert"' in fix_markup["one"]


def test_the_fix_preview_warns_about_older_states(fix_markup):
    assert fix_markup["mixed"].count("Putting it back would add a second copy.") == 1


# The real `_render` runs throughout, against the stand-in shadow root:
# a render that reached an open dialog would show here. The timers of the
# panel are held and fired by hand, so nothing waits for real time and a
# timer left behind can be counted.
_FIX_DIALOG = """
const timers = new Map();
let nextTimer = 1000000;
const realSet = globalThis.setTimeout;
const realClear = globalThis.clearTimeout;
globalThis.setTimeout = (run, ms, ...rest) => {
  if (!ms) return realSet(run, ms, ...rest);
  timers.set(++nextTimer, { run, ms });
  return nextTimer;
};
globalThis.clearTimeout = (id) => { if (!timers.delete(id)) realClear(id); };
const waiting = (ms) => [...timers.values()].filter((t) => t.ms === ms).length;
const fire = async (ms) => {
  for (const [id, t] of [...timers]) if (t.ms === ms) { timers.delete(id); t.run(); }
  await settle();
};

const hint = (view, suggestion) => ({
  rule: "missing_path", view, title: "Home", path: null, suggestion,
  edit_url: `/k/${view}?edit=1`,
});
const checkup = () => ({ checked: true, failed: [], unrecorded: [], dashboards: [
  { key: "a", title: "Alpha", hidden: false, hints: [hint(0, "home"), hint(2, "home-2")] },
  { key: "b", title: "Beta", hidden: false, hints: [hint(1, "home")] },
] });
// What the server answers to a list of fixes; `mark` goes into the stamps
// and diffs, so that an answer can be recognised on the screen.
const preview = (fixes, mark, errors = {}) => ({ applied: false, dashboards: fixes.map((f) => ({
  key: f.dashboard, title: f.dashboard === "a" ? "Alpha" : "Beta",
  stamp: errors[f.dashboard] ? null : `${f.dashboard}-${mark}`,
  costs_undo: !errors[f.dashboard],
  views: f.views.map((v) => ({ ...hint(v.view, "home"), chosen: v.path })),
  diff: errors[f.dashboard] ? "" : `+${f.dashboard} ${mark}`,
  error: errors[f.dashboard] ?? null,
})) });
const all = () => [
  { dashboard: "a", views: [{ view: 0, path: "home" }, { view: 2, path: "home-2" }] },
  { dashboard: "b", views: [{ view: 1, path: "home" }] },
];

const panel = () => {
  timers.clear();
  const el = new Panel();
  el.shadowRoot = node();
  el._dashboards = [];
  el._checkup = checkup();
  el._view = "checkup";
  const calls = [];
  el._call = (type, extra) => {
    if (type !== "fix_paths")
      return Promise.resolve(type === "checkup" ? checkup() : { dashboards: [] });
    return new Promise((resolve, reject) => calls.push({ ...extra, resolve, reject }));
  };
  el._loadSidebar = async () => {};
  // The page as it stands under a card far down: scrolled, with the bar
  // stuck to the top of the window and the banner above it.
  const place = (selector, top, bottom) => {
    el.shadowRoot.querySelector(selector).getBoundingClientRect = () => ({ top, bottom });
  };
  const scrolledTo = (top) => { place(".bar", 0, 56); place(".banner", top, top + 50); };
  scrolledTo(-800);
  let scrolls = 0;
  // What is painted at that moment: scrolling to a banner that is not
  // there yet would help nobody.
  let bannerSeen = false;
  el.scrollIntoView = () => {
    scrolls += 1;
    bannerSeen = el.shadowRoot.innerHTML.includes('class="banner');
  };
  const view = () => ({ scrolls, bannerSeen });
  const dialog = el.shadowRoot.querySelector("dialog.fix");
  const body = dialog.querySelector("[data-fix-body]");
  const result = (index) => dialog.querySelector(`[data-fix-result="${index}"]`).innerHTML;
  const reason = (index) => dialog.querySelector(`[data-fix-error="${index}"]`).textContent;
  const failed = () => dialog.querySelector("[data-fix-failed]").textContent;
  const locked = () => dialog.querySelector('.actions button[value="apply"]').disabled;
  const type = (dash, view, value) => body._on.input({ target: {
    type: "text", value, dataset: { dash: String(dash), number: String(view) } } });
  const tick = (dash, view, checked) => body._on.input({ target: {
    type: "checkbox", checked, dataset: { dash: String(dash), number: String(view) } } });
  return { el, calls, dialog, body, result, reason, failed, locked, type, tick, view, scrolledTo };
};
// "Fix all", answered with everything there is.
const opened = async (errors) => {
  const p = panel();
  p.el._render();
  p.el.shadowRoot.querySelector("[data-fix-all]")._on.click({});
  p.calls[0].resolve(preview(all(), 1, errors));
  await settle();
  return p;
};

// 1. One view, through its button; then saved as it stands.
const single = panel();
single.el._render();
const fixButton = single.el.shadowRoot.querySelector("[data-fix]");
fixButton.dataset = { fix: "a", view: "2" };
fixButton._on.click({});
const singleAsked = { fixes: single.calls[0].fixes, confirm: single.calls[0].confirm };
single.calls[0].resolve(preview(single.calls[0].fixes, 1));
await settle();
const one = {
  asked: singleAsked, open: single.dialog.open, locked: single.locked(),
  ticks: single.body.innerHTML.includes("checkbox"),
};

// 2. All of them; one path is edited, and the edited preview confirmed.
const edit = await opened();
const askedForAll = edit.calls[0].fixes;
const markup = edit.body.innerHTML;
edit.type(0, 0, "start");
const typed = { locked: edit.locked(), sent: edit.calls.length };
edit.type(0, 0, "start-2");
const oneTimer = waiting(400);
await fire(400);
const asked = { fixes: edit.calls[1].fixes, confirm: edit.calls[1].confirm, locked: edit.locked() };
edit.calls[1].resolve(preview(edit.calls[1].fixes, 2));
await settle();
const answered = {
  locked: edit.locked(), result: edit.result(0), fieldsKept: edit.body.innerHTML === markup,
};
edit.dialog.close("apply");
await settle();
const confirmed = { fixes: edit.calls[2].fixes, confirm: edit.calls[2].confirm };

// 3. The older answer arrives last, and an old one during a new edit.
const race = await opened();
race.type(1, 1, "old");
await fire(400);
race.type(1, 1, "new");
race.calls[1].resolve(preview(race.calls[1].fixes, "OLD"));
await settle();
const duringEdit = { locked: race.locked(), old: race.result(1).includes("OLD") };
await fire(400);
race.type(1, 1, "newest");
await fire(400);
race.calls[3].resolve(preview(race.calls[3].fixes, "NEW"));
await settle();
race.calls[2].resolve(preview(race.calls[2].fixes, "OLD"));
await settle();
const lateAnswer = { locked: race.locked(), result: race.result(1) };
race.dialog.close("apply");
await settle();
const afterLate = race.calls[4].fixes[1];

// 4. The new preview fails: thrown, then refused as a whole.
const fail = await opened();
fail.type(0, 0, "x");
await fire(400);
fail.calls[1].reject(new Error("no answer"));
await settle();
const thrown = {
  open: fail.dialog.open, locked: fail.locked(), said: fail.failed(),
  banner: fail.el._error, result: fail.result(0),
};
fail.type(0, 0, "y");
await fire(400);
fail.calls[2].resolve({ applied: false, error: "refused" });
await settle();
const refused = { locked: fail.locked(), said: fail.failed() };
fail.type(0, 0, "z");
await fire(400);
fail.calls[3].resolve(preview(fail.calls[3].fixes, 4));
await settle();
const recovered = { locked: fail.locked(), said: fail.failed() };

// 5. One dashboard has an error, then all have.
const partly = await opened({ a: "bad path" });
const oneError = { locked: partly.locked() };
partly.type(1, 1, "9");
await fire(400);
partly.calls[1].resolve(preview(partly.calls[1].fixes, 2, { a: "bad path", b: "a number" }));
await settle();
const allErrors = {
  locked: partly.locked(), reasons: [partly.reason(0), partly.reason(1)], result: partly.result(1),
};
partly.type(1, 1, "home");
await fire(400);
partly.calls[2].resolve(preview(partly.calls[2].fixes, 3, { a: "bad path" }));
await settle();
partly.dialog.close("apply");
await settle();
const onlyGood = partly.calls[3].fixes;

// 6. A whole dashboard is unticked; then everything is.
const untick = await opened({ a: "bad path" });
untick.tick(0, 0, false);
untick.tick(0, 2, false);
const cleared = { locked: untick.locked(), reason: untick.reason(0), result: untick.result(0) };
await fire(400);
const askedWithout = untick.calls[1].fixes;
untick.calls[1].resolve(preview(untick.calls[1].fixes, 2));
await settle();
const without = { locked: untick.locked(), result: untick.result(0) };
untick.tick(1, 1, false);
await fire(400);
const nothing = { locked: untick.locked(), calls: untick.calls.length, result: untick.result(1) };
untick.tick(1, 1, true);
await fire(400);
untick.calls[2].resolve(preview(untick.calls[2].fixes, 3));
await settle();
untick.dialog.close("apply");
await settle();
const confirmedWithout = untick.calls[3].fixes;

// 7. The recorder is quicker than the answer.
const quick = await opened();
quick.dialog.close("apply");
await settle();
quick.el._onRecorded({ data: { dashboards: ["a"] } });
quick.calls[1].resolve({ applied: true, dashboards: [
  { key: "a", title: "Alpha", applied: true, error: null },
  { key: "b", title: "Beta", applied: true, error: null },
] });
await settle();
const cleanView = quick.view();
const early = { busy: quick.el._busy, error: quick.el._error, timers: waiting(3000) };

// 8. Cancelled with the preview's timer running, and with it in flight.
const cancel = await opened();
cancel.type(0, 0, "x");
cancel.dialog.close("cancel");
await settle();
const timersAfterCancel = waiting(400);
await fire(400);
const cancelled = { calls: cancel.calls.length, timers: timersAfterCancel };
const leave = await opened();
leave.type(0, 0, "x");
leave.el.disconnectedCallback();
const left = waiting(400);
const escaped = await opened();
escaped.dialog.close();
await settle();
const afterEscape = escaped.calls.length;

// 9. Partly failed, and refused as a whole.
const partial = await opened();
partial.dialog.close("apply");
await settle();
partial.calls[1].resolve({ applied: true, dashboards: [
  { key: "a", title: "Alpha", applied: true, error: null },
  { key: "b", title: "Beta", applied: false, error: "it was changed" },
] });
await settle();
const waited = partial.el._busy;
partial.el._onRecorded({ data: { dashboards: ["a"] } });
await settle();
const partialError = partial.el._error;
const partialView = partial.view();
const none = await opened();
none.dialog.close("apply");
await settle();
none.calls[1].resolve({ applied: false, error: "Beta: it was changed", dashboards: [
  { key: "b", title: "Beta", applied: false, error: "it was changed" },
] });
await settle();
const noneError = {
  error: none.el._error, busy: none.el._busy, timers: waiting(3000),
  stillWaiting: Boolean(none.el._awaiting),
};
const dead = await opened();
dead.dialog.close("apply");
await settle();
dead.calls[1].reject(new Error("went away"));
await settle();
const threwView = dead.view();
const writeThrew = { error: dead.el._error, busy: dead.el._busy, timers: waiting(3000) };

// 10. Refused before any dialog, and a dashboard picked meanwhile.
const early2 = panel();
early2.el._openFix(null);
early2.calls[0].resolve({ applied: false, error: "nothing left" });
await settle();
const refusedFirst = { open: early2.dialog.open, error: early2.el._error };
const refusedView = early2.view();
const thrownFirst = panel();
thrownFirst.el._openFix(null);
thrownFirst.calls[0].reject(new Error("down"));
await settle();
const thrownFirstView = { ...thrownFirst.view(), error: thrownFirst.el._error };
const moved = panel();
moved.el._selected = "a";
moved.el._openFix(null);
moved.el._pick("a");
moved.calls[0].resolve(preview(all(), 1));
await settle();
const movedOn = moved.dialog.open;

// 11. The overview is left while the write runs; the banner is in sight
// there, or it is not.
const away = async (settleWrite, top) => {
  const p = await opened();
  p.el._selected = "a";
  p.dialog.close("apply");
  await settle();
  p.el._pick("a");
  p.scrolledTo(top);
  const before = p.view().scrolls;
  settleWrite(p.calls[1]);
  await settle();
  p.el._onRecorded({ data: { dashboards: ["a"] } });
  await settle();
  return { error: p.el._error, view: p.el._view, scrolls: p.view().scrolls - before };
};
const someFailed = (call) => call.resolve({ applied: true, dashboards: [
  { key: "a", title: "Alpha", applied: true, error: null },
  { key: "b", title: "Beta", applied: false, error: "it was changed" },
] });
const awayPartial = await away(someFailed, 70);
const awayHidden = await away(someFailed, -300);
const awayThrown = await away((call) => call.reject(new Error("went away")), 70);
const otherBanner = await opened();
otherBanner.dialog.close("apply");
await settle();
otherBanner.el._pick("a");
await settle();
otherBanner.el._error = "about something else";
otherBanner.calls[1].resolve({ applied: true, dashboards: [] });
await settle();
otherBanner.el._onRecorded({ data: {} });
await settle();
const keptBanner = otherBanner.el._error;

// 12. A dashboard without views keeps its reason through every edit.
const gone = panel();
gone.el._openFix(null);
const withGone = preview(all(), 1, { a: "no such dashboard" });
withGone.dashboards[0].views = [];
gone.calls[0].resolve(withGone);
await settle();
gone.type(1, 1, "x");
await fire(400);
gone.calls[1].resolve(preview(gone.calls[1].fixes, 2));
await settle();
const goneAnswered = { reason: gone.reason(0), locked: gone.locked() };
gone.type(1, 1, "y");
await fire(400);
gone.calls[2].reject(new Error("down"));
await settle();
const goneFailed = gone.reason(0);

// 13. Nothing left to fix.
const empty = panel();
let checks = 0;
const ask = empty.el._call;
empty.el._call = (type, extra) => {
  if (type === "checkup") checks += 1;
  return ask(type, extra);
};
empty.el._openFix(null);
empty.calls[0].resolve({ applied: false, dashboards: [] });
await settle();
const nothingLeft = {
  open: empty.dialog.open, error: empty.el._error, checks, ...empty.view(),
};

// 14. A preview still out when the dialog is cancelled.
const inFlight = await opened();
inFlight.type(0, 0, "x");
await fire(400);
inFlight.dialog.close("cancel");
await settle();
const atCancel = [inFlight.result(0), inFlight.failed(), inFlight.locked()];
inFlight.calls[1].resolve(preview(inFlight.calls[1].fixes, "LATE"));
await settle();
const afterCancel = {
  painted: JSON.stringify([inFlight.result(0), inFlight.failed(), inFlight.locked()])
    !== JSON.stringify(atCancel),
  calls: inFlight.calls.length,
};

// 15. The sidebar puts Beta first and does not show Alpha at all, so the
// positions in the dialog are not the ones the server answered with.
const sorted = panel();
const shownIn = (url_path, title, show_in_sidebar) =>
  ({ url_path, title, show_in_sidebar, default_visible: true });
sorted.el._hass = {
  panels: { a: shownIn("a", "Alpha", false), b: shownIn("b", "Beta", true) },
  locale: { language: "en" },
};
sorted.el._openFix(null);
sorted.calls[0].resolve(preview(all(), 1));
await settle();
const reorderedMarkup = sorted.body.innerHTML;
sorted.type(0, 1, "for-beta");
sorted.type(1, 2, "for-alpha");
await fire(400);
// The server may answer in its own order again.
const inServerOrder = [...sorted.calls[1].fixes].reverse();
sorted.calls[1].resolve(preview(inServerOrder, 2));
await settle();
const reorderedResults = [sorted.result(0), sorted.result(1)];
sorted.dialog.close("apply");
await settle();
const reordered = {
  markup: reorderedMarkup, results: reorderedResults, fixes: sorted.calls[2].fixes,
};

// 16. Many dashboards, and the one left out of the save is not counted.
const many = panel();
many.el._openFix(null);
const five = preview(["a", "b", "c", "d", "e"].map((dashboard) => (
  { dashboard, views: [{ view: 0, path: "home" }] })), 1, { b: "bad path" });
many.calls[0].resolve(five);
await settle();
many.dialog.close("apply");
await settle();
many.calls[1].reject(new Error("went away"));
await settle();
const manyThrown = many.el._error;

console.log(JSON.stringify({
  manyThrown, reordered, one, askedForAll, markup, typed, oneTimer, asked, answered, confirmed,
  duringEdit, lateAnswer, afterLate, thrown, refused, recovered,
  oneError, allErrors, onlyGood, cleared, askedWithout, without, nothing,
  confirmedWithout, early, cancelled, left, afterEscape, waited, partialError,
  noneError, writeThrew, refusedFirst, movedOn,
  cleanView, partialView, threwView, refusedView, thrownFirstView,
  awayPartial, awayHidden, awayThrown, keptBanner, goneAnswered, goneFailed,
  nothingLeft, afterCancel,
}));
"""


@pytest.fixture(scope="session")
def fix_dialog(tmp_path_factory):
    return _run_in_node(tmp_path_factory, "fix_dialog", _FIX_DIALOG)


def test_fixing_one_view_asks_for_its_suggestion(fix_dialog):
    assert fix_dialog["one"] == {
        "asked": {
            "fixes": [{"dashboard": "a", "views": [{"view": 2, "path": "home-2"}]}],
            "confirm": False,
        },
        "open": True, "locked": False, "ticks": False,
    }


def test_fixing_all_leaves_the_choice_to_the_server(fix_dialog):
    assert fix_dialog["askedForAll"] is None
    assert fix_dialog["markup"].count('type="checkbox" checked') == 3


def test_a_fix_confirms_exactly_what_was_previewed(fix_dialog):
    assert fix_dialog["confirmed"] == {
        "confirm": True,
        "fixes": [
            {"dashboard": "a", "stamp": "a-2", "views": [
                {"view": 0, "path": "start-2"}, {"view": 2, "path": "home-2"},
            ]},
            {"dashboard": "b", "stamp": "b-2", "views": [{"view": 1, "path": "home"}]},
        ],
    }


def test_an_edited_path_waits_for_its_own_preview(fix_dialog):
    assert fix_dialog["typed"] == {"locked": True, "sent": 1}
    assert fix_dialog["oneTimer"] == 1
    assert fix_dialog["asked"]["locked"] is True
    assert fix_dialog["asked"]["confirm"] is False
    assert fix_dialog["asked"]["fixes"][0]["views"][0] == {"view": 0, "path": "start-2"}
    assert fix_dialog["answered"]["locked"] is False
    assert "a 2" in fix_dialog["answered"]["result"]
    # The fields are not redrawn, or the caret would jump.
    assert fix_dialog["answered"]["fieldsKept"] is True


def test_an_older_fix_preview_that_comes_late_is_dropped(fix_dialog):
    assert fix_dialog["duringEdit"] == {"locked": True, "old": False}
    assert fix_dialog["lateAnswer"]["locked"] is False
    assert "NEW" in fix_dialog["lateAnswer"]["result"]
    assert "OLD" not in fix_dialog["lateAnswer"]["result"]
    assert fix_dialog["afterLate"] == {
        "dashboard": "b", "stamp": "b-NEW", "views": [{"view": 1, "path": "newest"}],
    }


def test_a_failed_preview_is_said_inside_the_dialog(fix_dialog):
    assert fix_dialog["thrown"] == {
        "open": True, "locked": True, "said": "no answer", "banner": None, "result": "",
    }
    assert fix_dialog["refused"] == {"locked": True, "said": "refused"}
    assert fix_dialog["recovered"] == {"locked": False, "said": ""}


def test_a_dashboard_with_an_error_is_left_out_of_the_fix(fix_dialog):
    assert fix_dialog["oneError"] == {"locked": False}
    assert fix_dialog["allErrors"] == {
        "locked": True, "reasons": ["bad path", "a number"], "result": "",
    }
    assert [f["dashboard"] for f in fix_dialog["onlyGood"]] == ["b"]


def test_unticking_a_whole_dashboard_clears_its_preview(fix_dialog):
    assert fix_dialog["cleared"] == {"locked": True, "reason": "", "result": ""}
    assert [f["dashboard"] for f in fix_dialog["askedWithout"]] == ["b"]
    assert fix_dialog["without"] == {"locked": False, "result": ""}
    # Nothing ticked: locked, and not even a question goes out.
    assert fix_dialog["nothing"] == {"locked": True, "calls": 2, "result": ""}
    assert fix_dialog["confirmedWithout"] == [
        {"dashboard": "b", "stamp": "b-3", "views": [{"view": 1, "path": "home"}]},
    ]


def test_a_save_announced_before_the_answer_is_not_missed(fix_dialog):
    assert fix_dialog["early"] == {"busy": 0, "error": None, "timers": 0}


def test_cancelling_a_fix_writes_nothing(fix_dialog):
    # One call each: the preview the dialog opened with.
    assert fix_dialog["cancelled"] == {"calls": 1, "timers": 0}
    assert fix_dialog["afterEscape"] == 1
    assert fix_dialog["left"] == 0


def test_a_partly_failed_fix_names_the_dashboard_and_the_reason(fix_dialog):
    assert fix_dialog["waited"] == 1
    assert "Beta: it was changed" in fix_dialog["partialError"]
    assert "Alpha" not in fix_dialog["partialError"]


def test_a_fix_that_wrote_nothing_waits_for_no_announcement(fix_dialog):
    none = fix_dialog["noneError"]
    assert "Beta: it was changed" in none["error"]
    # Nor may a later save be swallowed by a wait nobody needs.
    assert (none["busy"], none["timers"], none["stillWaiting"]) == (0, 0, False)
    assert fix_dialog["writeThrew"] == {
        "error": "Saving the URL paths for Alpha and Beta failed: went away",
        "busy": 0, "timers": 0,
    }


def test_a_fix_nobody_waits_for_any_more_opens_no_dialog(fix_dialog):
    assert fix_dialog["refusedFirst"] == {"open": False, "error": "nothing left"}
    assert fix_dialog["movedOn"] is False


def test_a_message_of_a_fix_is_brought_into_view(fix_dialog):
    seen = {"scrolls": 1, "bannerSeen": True}
    assert fix_dialog["partialView"] == seen
    assert fix_dialog["threwView"] == seen
    assert fix_dialog["refusedView"] == seen
    assert fix_dialog["thrownFirstView"] == {**seen, "error": "down"}


def test_a_clean_fix_leaves_the_page_where_it_is(fix_dialog):
    assert fix_dialog["cleanView"]["scrolls"] == 0


def test_a_failed_fix_is_said_after_the_overview_was_left(fix_dialog):
    partial = fix_dialog["awayPartial"]
    assert partial["view"] == "history"
    assert "Beta: it was changed" in partial["error"]
    assert partial["scrolls"] == 0
    # Scrolled only where the banner would otherwise be out of sight.
    assert fix_dialog["awayHidden"]["scrolls"] == 1
    assert fix_dialog["awayThrown"]["error"] == (
        "Saving the URL paths for Alpha and Beta failed: went away"
    )
    assert fix_dialog["manyThrown"] == (
        "Saving the URL paths for Alpha and 3 more failed: went away"
    )


def test_a_clean_fix_leaves_a_banner_elsewhere_alone(fix_dialog):
    assert fix_dialog["keptBanner"] == "about something else"


def test_a_dashboard_without_views_keeps_its_first_error(fix_dialog):
    assert fix_dialog["goneAnswered"] == {"reason": "no such dashboard", "locked": False}
    assert fix_dialog["goneFailed"] == "no such dashboard"


def test_nothing_left_to_fix_opens_no_dialog(fix_dialog):
    assert fix_dialog["nothingLeft"] == {
        "open": False, "error": "There is nothing left to fix.", "checks": 1,
        "scrolls": 1, "bannerSeen": True,
    }


def test_a_preview_that_arrives_after_cancel_is_dropped(fix_dialog):
    # Two calls: the first preview, and the one that came too late.
    assert fix_dialog["afterCancel"] == {"painted": False, "calls": 2}


def test_a_typed_path_reaches_the_right_dashboard_after_reordering(fix_dialog):
    reordered = fix_dialog["reordered"]
    by_key = {fix["dashboard"]: fix for fix in reordered["fixes"]}
    assert by_key == {
        "a": {"dashboard": "a", "stamp": "a-2", "views": [
            {"view": 0, "path": "home"}, {"view": 2, "path": "for-alpha"},
        ]},
        "b": {"dashboard": "b", "stamp": "b-2", "views": [
            {"view": 1, "path": "for-beta"},
        ]},
    }
    # And each preview stands under the dashboard it is about.
    assert "b 2" in reordered["results"][0]
    assert "a 2" in reordered["results"][1]


def test_the_fix_dialog_follows_the_sidebar_and_marks_the_rest(fix_dialog):
    headings = re.findall(r"<h3>(.*?)</h3>", fix_dialog["reordered"]["markup"])
    assert [_words(heading) for heading in headings] == [
        "Beta", "Alpha not in the sidebar",
    ]
    # Without a sidebar to go by, the server's order and no mark.
    assert re.findall(r"<h3>(.*?)</h3>", fix_dialog["markup"]) == ["Alpha", "Beta"]
