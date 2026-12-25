/**
 * The dashboard check: which views undo cannot rely on, and which
 * dashboards are not recorded at all.
 *
 * Pure on purpose, like rows.js - the answer of `checkup` in, markup out.
 */

const PARTS = new URL(import.meta.url).search;
const { escape, renderDiff, when } = await import(`./render.js${PARTS}`);
const { pathFor } = await import(`./sidebar.js${PARTS}`);

const hintWord = (count) => (count === 1 ? "hint" : "hints");

/** The hints nobody has ignored: all of them, or those of one dashboard. */
export const hintCount = (data, key = null) =>
  (data?.dashboards ?? [])
    .filter((d) => !d.hidden && (key === null || d.key === key))
    .reduce((sum, d) => sum + d.hints.length, 0);

// A circle with an exclamation mark, the same wherever hints are counted.
const HINT_ICON = `<svg viewBox="0 0 24 24" width="17" height="17" fill="currentColor"><path d="M11 15h2v2h-2zm0-8h2v6h-2zm1-5a10 10 0 1 0 0 20 10 10 0 0 0 0-20m0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16"/></svg>`;

/** A number of hints as icon and number, or nothing when there are none. */
export const renderHintBadge = (count) => {
  if (!count) return "";
  const said = `${count} ${hintWord(count)} in the dashboard check`;
  return `<span class="hintmark" title="${said}"><span aria-hidden="true">${HINT_ICON}${count}</span><span class="sr"> ${said}</span></span>`;
};

/** The way into the overview, above the dashboard list. */
export const renderCheckupButton = (count, active) =>
  `<button class="checkbtn" data-checkup="1" aria-current="${Boolean(active)}">
     <span>Dashboard check</span>${renderHintBadge(count)}
   </button>`;

// Always in this order: what is wrong, what it means, what to do. The first
// two hold markup, so whatever goes into them is escaped on the way in.
const SENTENCES = {
  missing_path: (name) => ({
    problem: `${escape(name)} has no URL path.`,
    meaning: "Without one, you may not be able to undo single changes later, "
      + "such as an edited or deleted card.",
    solution: "Give this view a URL path.",
  }),
  duplicate_path: (name, path) => ({
    problem: `${escape(name)} has the same URL path as an earlier view: <code>${escape(path)}</code>.`,
    meaning: "Because of this, you cannot undo single changes to this dashboard, "
      + "such as an edited or deleted card.",
    solution: "Give this view a URL path of its own.",
  }),
};

const REASONS = {
  never_saved: {
    problem: "It has no saved configuration.",
    meaning: "It is not recorded. Recording starts with the next edit.",
  },
  yaml: {
    problem: "It is kept in a YAML file.",
    meaning: "Dashboard History cannot write to that file, so it is not recorded. "
      + "Nothing to do.",
  },
  unsafe_key: {
    problem: "Home Assistant cannot open this dashboard.",
    meaning: "Its URL contains characters that are not allowed, such as "
      + "<code>/</code>. It is not recorded.",
    solution: "The URL cannot be changed afterwards. Delete the dashboard if you "
      + "do not need it, or create it again with a valid URL.",
  },
};

const solutionLine = (text) => `<p><strong>Solution:</strong> ${text}</p>`;

// Every button names its dashboard for a screen reader: a page of them
// would otherwise read as "Ignore, Ignore, Ignore". `hide` and `show` are
// the server's names for the two directions.
const toggle = (entry, what) => {
  const [action, word] = entry.hidden ? ["show", "Unignore"] : ["hide", "Ignore"];
  return `<button class="act ghost" data-${action}="${escape(entry.key)}" data-what="${what}"
           aria-label="${word} ${escape(entry.title)}">${word}</button>`;
};

// `view` counts from 0, people count from 1.
const viewName = ({ title, view }) =>
  title ? `"${title}" (view ${view + 1})` : `View ${view + 1}`;

const renderHint = (dashboard, hint, fix) => {
  const name = viewName(hint);
  const said = SENTENCES[hint.rule]?.(name, hint.path);
  const where = escape(`view ${hint.view + 1} of ${dashboard.title}`);
  return `<li>
      <p><strong>${said?.problem ?? escape(name)}</strong></p>
      ${said ? `<p>${said.meaning}</p>` : ""}
      ${solutionLine(`${said ? `${said.solution} ` : ""}Suggestion: <code>${escape(hint.suggestion)}</code>`)}
      <div class="acts">
        ${fix
      ? `<button class="act" data-fix="${escape(dashboard.key)}" data-view="${escape(hint.view)}"
                aria-label="Set URL path… ${where}">Set URL path…</button>`
      : ""}
        <a href="${escape(hint.edit_url)}"
           aria-label="Open in editor: ${where}">Open in editor</a>
      </div>
    </li>`;
};

/**
 * The hints of one dashboard, and once below them the way in the editor.
 * `fix` is false where nothing is offered to be written.
 */
export const renderHints = (dashboard, { fix = true } = {}) =>
  `<ul class="hintlist">${dashboard.hints.map((h) => renderHint(dashboard, h, fix)).join("")}</ul>
   <p class="muted">In the editor, click the pencil next to the view's name and fill in <strong>URL</strong>.</p>`;

/** The name a dashboard's fold above its history is remembered by. */
export const hintFold = (key) => `hints:${key}`;

/**
 * The line above a dashboard's history, which unfolds into its hints, or
 * nothing. `dashboard` is its entry in the check, if it has one.
 */
export const renderHintLine = (dashboard, open) => {
  const count = dashboard?.hidden ? 0 : dashboard?.hints.length;
  if (!count) return "";
  const fixAll = count > 1
    ? `<button class="act" data-fix-dashboard="${escape(dashboard.key)}">Set all paths of this dashboard…</button>`
    : "";
  return `<details class="hintline" data-key="${escape(hintFold(dashboard.key))}"${open ? " open" : ""}>
     <summary><span class="hintmark" aria-hidden="true">${HINT_ICON}</span>${count} ${hintWord(count)} for this dashboard</summary>
     <div class="hintbody">
       ${renderHints(dashboard)}
       <div class="acts">
         ${fixAll}
         ${toggle(dashboard, "hints")}
         <button class="act ghost" data-checkup="1">Show all dashboards</button>
       </div>
     </div>
   </details>`;
};

const renderReason = (reason) => {
  const said = REASONS[reason];
  if (!said) return `<p class="muted">Not recorded.</p>`;
  return `<p><strong>${said.problem}</strong></p>
     <p>${said.meaning}</p>
     ${said.solution ? solutionLine(said.solution) : ""}`;
};

// `known` is the dashboard's entry in the list on the left, if it has one.
const lastChange = (known) => {
  if (known?.last_change == null) return "";
  const said = known.never_changed
    ? "No change since recording began on" : "Last changed";
  return `<span class="muted">${said} ${escape(when(known.last_change))}</span>`;
};

const openLink = (entry) =>
  entry.reason === "unsafe_key"
    ? ""
    : `<a href="/${escape(pathFor(entry.key))}"
          aria-label="Open dashboard: ${escape(entry.title)}">Open dashboard</a>`;

const entryCard = (entry, what, known, body) => {
  const about = lastChange(known) + openLink(entry);
  return `<div class="card entry-check${entry.hidden ? " ignored" : ""}">
     <div class="checkhead">
       <div class="who">
         <h3>${escape(entry.title)}</h3>
         <span class="key">${escape(entry.key)}</span>
       </div>
       ${toggle(entry, what)}
     </div>
     ${about && `<div class="acts">${about}</div>`}
     ${body}
   </div>`;
};

// One card for an entry of either list. An ignored one offers no fix, and
// may be left without a single hint.
const hintedCard = (dashboard, known) =>
  entryCard(dashboard, "hints", known, dashboard.hints.length
    ? renderHints(dashboard, { fix: !dashboard.hidden })
    : `<p class="muted">No hints right now.</p>`);

// No date here: the list may still hold an earlier dashboard of this URL.
const reasonCard = (entry) =>
  entryCard(entry, "unrecorded", null, renderReason(entry.reason));

/** How many dashboards are ignored, and the button that shows or hides them. */
const ignoredNotice = (entries, shown) => {
  // By key: one dashboard can stand in both lists.
  const count = new Set(entries.map((entry) => entry.key)).size;
  if (!count) return "";
  const word = shown ? "Hide" : "Show";
  return `<div class="ignorednote">
       <span>${count} ${count === 1 ? "dashboard" : "dashboards"} ignored</span>
       <button class="act ghost" data-ignored="1"
               aria-label="${word} ignored dashboards">${word}</button>
     </div>`;
};

const CHECKING = "Checking the dashboards…";
const UNCHECKED = "The dashboards could not be checked right now.";
const line = (text) => (text ? `<p class="empty muted">${text}</p>` : "");

/**
 * The overview. `data` is the last answer, or null before the first one;
 * `latest` says how the newest question went: "answered", "pending" or
 * "failed". Only an answered one may say that all is well.
 *
 * `showIgnored` is kept by the panel: a render draws the page anew.
 * `group` splits entries into `{ sidebar, apart }`, or answers null where
 * the browser knows no sidebar. `recorded` is the panel's dashboard list.
 * `backTo` names the dashboard the way back leads to, if there is one.
 */
export const renderCheckup = (data, {
  showIgnored = false, latest = "answered", group = () => null, recorded = [],
  backTo = "",
} = {}) => {
  const head = (action = "") =>
    `${backTo
      ? `<button class="act ghost leave" data-leave="1">Back to ${escape(backTo)}</button>`
      : ""}
     <div class="checkhead"><h2>Dashboard check</h2>${action}</div>
     <p class="muted">These settings decide whether single changes can be undone later. Your dashboards work either way.</p>`;
  const failedNow = latest === "failed";
  if (!data) return head() + line(failedNow ? UNCHECKED : CHECKING);
  if (!data.checked)
    return head() + line(latest === "pending" ? CHECKING : UNCHECKED);

  const total = hintCount(data);
  const fixAll = total
    ? `<button class="act" data-fix-all="1">Fix all (${total})</button>`
    : "";
  const failed = data.failed.length
    ? `<p>Could not be read, so not checked: ${escape(data.failed.join(", "))}. The log says why.</p>`
    : "";
  // Said only about what was read, and not over hidden hints: a view
  // without a path is still one, however quiet it has been made.
  const allClear =
    latest === "answered"
    && !data.failed.length
    && !data.dashboards.some((d) => d.hints.length);
  // A failure is said above whatever an older answer still shows. An
  // open question only where there would otherwise be a verdict, so the
  // cards do not jump every time something is saved.
  const status = line(
    failedNow ? UNCHECKED
      : latest === "pending" && !total ? CHECKING
        : allClear ? "Nothing to fix. Every recorded view has a URL path of its own." : "");
  const known = new Map(recorded.map((d) => [d.key, d]));
  const cards = (hinted, unrecorded) =>
    [
      ...hinted.map((d) => hintedCard(d, known.get(d.key))),
      ...unrecorded.map((u) => reasonCard(u)),
    ].join("");
  const split = (entries) => group(entries) ?? { sidebar: entries, apart: [] };
  const hinted = split(data.dashboards.filter((d) => !d.hidden && d.hints.length));
  const unrecorded = split(data.unrecorded.filter((u) => !u.hidden));
  const apart = cards(hinted.apart, unrecorded.apart);
  const groups = cards(hinted.sidebar, unrecorded.sidebar) + (apart
    ? `<h2 class="grouphead">Not in the sidebar</h2>
       <p class="muted">These dashboards still exist, but your sidebar does not show them.</p>
       ${apart}`
    : "");
  const ignoredHinted = data.dashboards.filter((d) => d.hidden);
  const ignoredUnrecorded = data.unrecorded.filter((u) => u.hidden);
  const notice = ignoredNotice([...ignoredHinted, ...ignoredUnrecorded], showIgnored);
  const ignored = notice && showIgnored
    ? `<h2 class="grouphead">Ignored</h2>
       <p class="muted">Ignored for all admins, and quiet about new hints until you unignore them.</p>
       ${cards(ignoredHinted, ignoredUnrecorded)}`
    : "";
  const actions = notice || fixAll ? `<div class="acts">${notice}${fixAll}</div>` : "";
  return head(actions) + status + failed + groups + ignored;
};

/**
 * What a fix does to one dashboard: the warning and the diff. Nothing
 * where there is an error, since an empty diff reads "No difference".
 */
export const renderFixResult = (entry) =>
  !entry || entry.error
    ? ""
    : `${entry.costs_undo
      ? `<p class="fixwarn">Older changes to this dashboard can then no longer be undone one by one. You can still set the whole dashboard back.</p>`
      : ""}
      <details class="raw">
        <summary><span class="glyph">&lt;/&gt;</span> Technical details</summary>
        ${renderDiff(entry.diff)}
      </details>`;

// `data-dash` is the position in the first answer: a key may hold
// anything, a number can go into a selector as it is.
const renderFixView = (dashboard, index, view, many) => {
  const name = viewName(view);
  const id = `fix-${index}-${escape(view.view)}`;
  const at = `data-dash="${index}" data-number="${escape(view.view)}"`;
  return `<div class="fixrow">
      ${many
      ? `<input type="checkbox" checked ${at}
             aria-label="${escape(`Fix view ${view.view + 1} of ${dashboard.title}`)}">`
      : ""}
      <label for="${id}">${escape(name)}</label>
      <input class="text" type="text" id="${id}" ${at} value="${escape(view.chosen)}"
             aria-label="${escape(`URL path for ${name} of ${dashboard.title}`)}"
             aria-describedby="fix-error-${index}"
             autocomplete="off" autocapitalize="off" spellcheck="false">
    </div>`;
};

/**
 * The body of the fix dialog, from the first preview. `many` puts a tick
 * before every view. A dashboard marked `apart` is not in the sidebar.
 *
 * Later previews replace only `data-fix-error` and `data-fix-result`:
 * drawing the fields anew would move the caret of whoever is typing.
 */
export const renderFixPreview = (answer, many) =>
  answer.dashboards
    .map((dashboard, index) => `<section class="fixdash">
      <h3>${escape(dashboard.title)}${dashboard.apart
      ? ' <span class="outside">not in the sidebar</span>' : ""}</h3>
      ${dashboard.views.map((view) => renderFixView(dashboard, index, view, many)).join("")}
      <p class="fixerror" id="fix-error-${index}" role="alert" data-fix-error="${index}">${escape(dashboard.error)}</p>
      <div data-fix-result="${index}">${renderFixResult(dashboard)}</div>
    </section>`)
    .join("")
  + `<p class="muted">When comparing with older states, a view may be listed as missing although it is still there. Putting it back would add a second copy.</p>`;
