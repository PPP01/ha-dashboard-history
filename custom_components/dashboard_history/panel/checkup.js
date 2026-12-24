/**
 * The dashboard check: which views undo cannot rely on, and which
 * dashboards are not recorded at all.
 *
 * Pure on purpose, like rows.js - the answer of `checkup` in, markup out.
 */

const PARTS = new URL(import.meta.url).search;
const { escape, renderDiff } = await import(`./render.js${PARTS}`);

const hintWord = (count) => (count === 1 ? "hint" : "hints");

/** The hints nobody has hidden: all of them, or those of one dashboard. */
export const hintCount = (data, key = null) =>
  (data?.dashboards ?? [])
    .filter((d) => !d.hidden && (key === null || d.key === key))
    .reduce((sum, d) => sum + d.hints.length, 0);

/** The way into the overview, above the dashboard list. */
export const renderCheckupButton = (count, active) =>
  `<button class="checkbtn" data-checkup="1" aria-current="${Boolean(active)}">
     <span>Dashboard check</span>${count
    ? `<span class="hintmark" aria-hidden="true">${count}</span><span class="sr">, ${count} ${hintWord(count)}</span>`
    : ""}
   </button>`;

/** The line above a dashboard's history, or nothing. */
export const renderHintLine = (count) =>
  count
    ? `<div class="hintline">
         <span class="grow">${count} ${hintWord(count)} for this dashboard</span>
         <button class="act ghost" data-checkup="1">Open the dashboard check</button>
       </div>`
    : "";

const SENTENCES = {
  missing_path: (name) =>
    `${name} has no URL path. Once views are moved, added or deleted, `
    + "single changes to this dashboard can no longer be undone.",
  duplicate_path: (name, path) =>
    `${name} shares the URL path "${path}" with an earlier view. `
    + "Single changes to this dashboard cannot be undone.",
};

const REASONS = {
  never_saved:
    "Not recorded: it has no saved configuration. Recording starts with the next edit.",
  yaml:
    "Not recorded: it is kept in a YAML file, which Dashboard History cannot write back.",
  unsafe_key:
    "Not recorded: its URL holds characters that cannot be used as a file name.",
};

// Every button names its dashboard for a screen reader: a page of them
// would otherwise read as "Hide, Hide, Hide".
const toggle = (entry, what, hidden) =>
  `<button class="act ghost" data-${hidden ? "hide" : "show"}="${escape(entry.key)}" data-what="${what}"
           aria-label="${hidden ? "Hide" : "Show again:"} ${escape(entry.title)}">${hidden ? "Hide" : "Show again"}</button>`;

// `view` counts from 0, people count from 1.
const viewName = ({ title, view }) =>
  title ? `"${title}" (view ${view + 1})` : `View ${view + 1}`;

const renderHint = (dashboard, hint) => {
  const name = viewName(hint);
  const where = escape(`view ${hint.view + 1} of ${dashboard.title}`);
  return `<li>
      <p>${escape(SENTENCES[hint.rule]?.(name, hint.path) ?? name)}</p>
      <p class="muted">Suggested path: ${escape(hint.suggestion)}</p>
      <div class="acts">
        <button class="act" data-fix="${escape(dashboard.key)}" data-view="${escape(hint.view)}"
                aria-label="Fix… ${where}">Fix…</button>
        <a class="act ghost" href="${escape(hint.edit_url)}"
           aria-label="Open in editor: ${where}">Open in editor</a>
      </div>
    </li>`;
};

const entryCard = (entry, what, body) =>
  `<div class="card entry-check">
     <div class="checkhead">
       <h3>${escape(entry.title)}</h3>
       ${toggle(entry, what, true)}
     </div>
     ${body}
   </div>`;

const CHECKING = "Checking the dashboards…";
const UNCHECKED = "The dashboards could not be checked right now.";
const line = (text) => (text ? `<p class="empty muted">${text}</p>` : "");

/**
 * The overview. `data` is the last answer, or null before the first one;
 * `latest` says how the newest question went: "answered", "pending" or
 * "failed". Only an answered one may say that all is well.
 *
 * `hiddenOpen` because a render replaces the fold, which would otherwise
 * shut under the hand that just pressed "Show again" in it.
 */
export const renderCheckup = (data, hiddenOpen = false, latest = "answered") => {
  const head = (action = "") =>
    `<div class="checkhead"><h2>Dashboard check</h2>${action}</div>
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
  const hinted = data.dashboards
    .filter((d) => !d.hidden && d.hints.length)
    .map((d) =>
      entryCard(d, "hints",
        `<ul class="hintlist">${d.hints.map((h) => renderHint(d, h)).join("")}</ul>`))
    .join("");
  const unrecorded = data.unrecorded
    .filter((u) => !u.hidden)
    .map((u) =>
      entryCard(u, "unrecorded",
        `<p class="muted">${escape(REASONS[u.reason] ?? "Not recorded.")}</p>`))
    .join("");
  const hidden = [
    ...data.dashboards.filter((d) => d.hidden).map((d) => [d, "hints"]),
    ...data.unrecorded.filter((u) => u.hidden).map((u) => [u, "unrecorded"]),
  ];
  const fold = hidden.length
    ? `<details class="hiddenchecks" data-key="checkup-hidden"${hiddenOpen ? " open" : ""}>
         <summary>Hidden (${hidden.length})</summary>
         ${hidden
      .map(([entry, what]) =>
        `<div class="checkhead"><span>${escape(entry.title)}${what === "unrecorded" ? ' <span class="muted">(not recorded)</span>' : ""}</span>${toggle(entry, what, false)}</div>`)
      .join("")}
       </details>`
    : "";
  return head(fixAll) + status + failed + hinted + unrecorded + fold;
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
 * before every view.
 *
 * Later previews replace only `data-fix-error` and `data-fix-result`:
 * drawing the fields anew would move the caret of whoever is typing.
 */
export const renderFixPreview = (answer, many) =>
  answer.dashboards
    .map((dashboard, index) => `<section class="fixdash">
      <h3>${escape(dashboard.title)}</h3>
      ${dashboard.views.map((view) => renderFixView(dashboard, index, view, many)).join("")}
      <p class="fixerror" id="fix-error-${index}" role="alert" data-fix-error="${index}">${escape(dashboard.error)}</p>
      <div data-fix-result="${index}">${renderFixResult(dashboard)}</div>
    </section>`)
    .join("")
  + `<p class="muted">When comparing with older states, a view may be listed as missing although it is still there. Putting it back would add a second copy.</p>`;
