/* The panel's stylesheet, kept apart so panel.js stays readable. */

export const STYLE = `
  :host {
    /* A column, so that .layout can take the rest of the height
       without anybody having to name the bar's height twice. The bar
       used to be exactly 56px and .layout was told calc(100% - 56px)
       - two places that had to agree, and they stop agreeing the moment
       the bar is allowed to wrap. */
    display: flex;
    flex-direction: column;
    /* Two different questions are easy to mistake for one. "Is Home
       Assistant's sidebar hidden?" decides the menu button, and
       narrow answers it. "How much room do I have?" decides how many
       columns there are - and narrow answers that one wrongly. At a
       900px window narrow is false, Home Assistant docks its 256px
       sidebar, and this panel really has about 640px. A media query
       inside the panel measures the window regardless and says "wide".
       Measured on 2026-09-17.

       Containment on the inline axis only: the height still follows the
       content, which the long note beside .main below relies on. */
    container-type: inline-size;
    container-name: panel;
    height: 100%;
    background: var(--primary-background-color, #f5f5f5);
    color: var(--primary-text-color, #212121);
    font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
    /* The mode switch in the bar. It arrived with seven fixed colours
       and a prefers-color-scheme block - the only such block this file
       ever had - so it followed the operating system while everything
       around it followed the Home Assistant theme. The two come apart
       the moment somebody pins a theme the system does not agree with:
       measured on 2026-09-11, a dark theme under a light system drew a
       pale switch on a dark bar, and a light theme under a dark system
       the other way round.

       The same variables the dialogs' segmented bar reads, so the two
       controls in this panel stay one thing. The fallbacks are the
       light values it had before, so a Home Assistant that sets none
       of these looks exactly as it did. */
    /* Halfway between the two backgrounds Home Assistant sets, not
       either one straight: on a real installation (2026-09-29)
       --primary-background-color reads as too pale a track for a
       raised pill to sit on, and --secondary-background-color a shade
       too dark for a control this quiet. color-mix keeps it theme-aware
       rather than pinning a colour neither variable actually holds. */
    --sc-bg: color-mix(
      in srgb,
      var(--primary-background-color, #f5f5f5),
      var(--secondary-background-color, #e5e5e5)
    );
    --sc-border: var(--divider-color, #e2e8f0);
    --sc-text-muted: var(--secondary-text-color, #64748b);
    --sc-text-active: var(--primary-text-color, #0f172a);
    /* Lifted a touch towards white rather than the card colour
       straight: a real dark theme's --card-background-color
       (2026-09-29) sits only a handful of hex values from this
       track's own --sc-bg, so the pressed segment's background swap
       nearly vanished there, and an added ring around it (tried first)
       showed up as a stray blue outline the mockup never has - it was
       only ever meant to cover for dark mode, not a thing to draw in a
       light one. Mixing towards white instead does that on its own:
       a light theme's card is already white, so mixing more white
       into white changes nothing, while a dark theme's card is not,
       so the same mix visibly lightens it - one formula, no branch
       for which theme is active and no extra element to hide again. */
    --sc-card-active: color-mix(in srgb, var(--card-background-color, #fff), white 12%);
    /* Neutral grey rather than white: a lift of the unselected half
       that reads on a pale bar and on a dark one, with no second
       value to keep in step. */
    --sc-hover-bg: rgba(127, 127, 127, 0.16);
    --sc-accent: var(--primary-color, #2563eb);
    /* A diff's own padding has to equal this exactly, on both the
       generic pre rule below and .switcher-body pre further down: the
       pre-span bleed trick right after the generic rule cancels that
       padding with a matching negative margin, so a mismatch does not
       error, it just leaves a sliver of the container's own background
       unlit at the edge. One token instead of the same number spelled
       out in three places that have to stay in step by convention alone. */
    --pre-pad: 12px;
  }
  .bar {
    display: flex;
    align-items: center;
    gap: 16px;
    /* A floor, not a height. Below the narrow band the bar carries a
       second row - the mode switch drops under the title rather than
       being taken away from a phone, which would cost it one of the two
       modes. align-items: center keeps a single row looking exactly
       as it did. */
    min-height: 56px;
    flex-wrap: wrap;
    padding: 0 16px;
    background: var(--app-header-background-color, var(--primary-color, #03a9f4));
    color: var(--app-header-text-color, #fff);
    font-size: 20px;
    box-sizing: border-box;
    /* Sticky and not fixed, which was the ask but not the better fit:
       fixed leaves the flow, so the layout under it jumps up by 56px
       and has to be padded back down, and a fixed bar has to be told
       its own width. Sticky keeps its place and its width and stops at
       the top of whichever ancestor scrolls - the page when the panel
       is taller than the window, and nothing at all when it is not,
       which is exactly when there is nothing to stick to anyway. */
    position: sticky;
    top: 0;
    /* Above the cards, and above the spinner's veil, so the bar stays
       readable while the middle of the screen is greyed out. */
    z-index: 4;
  }
  /* The dashboard being looked at, named where the eye already is. It
     shrinks before the buttons do and gives up with an ellipsis: a long
     title must not push the reload button off a narrow window. */
  .bar .which {
    font-size: 16px;
    font-weight: 500;
    opacity: .9;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  /* Pushed to the far end by margin, not by a spacer element: the bar is
     a flex row and "working..." comes and goes between the two. */
  .bar .reload {
    margin-left: auto;
    padding: 2px 10px 4px;
    border: 1px solid currentColor;
    border-radius: 4px;
    background: transparent;
    color: inherit;
    font-size: 18px;
    line-height: 1.2;
    cursor: pointer;
    opacity: .8;
  }
  .bar .reload:hover { opacity: 1; }
  /* Home Assistant's menu button, drawn here because a custom panel has
     to provide its own - see _showsMenuButton for the rule that
     decides when. Sized like the built-in one and inheriting the bar's
     colour, so it does not read as a control belonging to this panel
     rather than to the page around it. */
  .bar .menu {
    flex: 0 0 auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    margin-left: -8px;
    padding: 0;
    border: 0;
    border-radius: 50%;
    background: transparent;
    color: inherit;
    cursor: pointer;
  }
  .bar .menu svg { width: 24px; height: 24px; fill: currentColor; }
  .bar .menu:hover { background: rgba(127, 127, 127, 0.16); }
  /* Below the narrow band the title gets the first row to itself,
     between the two round buttons, and the mode switch takes the
     second. order rather than a different markup: the switch is one
     element drawn once, and moving it in JavaScript would mean either
     duplicate radio inputs sharing a name - which makes one group out of
     two controls - or measuring the width in JavaScript, which is what
     the _pane note argues against. */
  @container panel (max-width: 560px) {
    .bar { gap: 8px 12px; padding: 6px 12px; }
    .bar > .segmented-control { order: 10; flex-basis: 100%; }
    .bar .which { flex: 1 1 auto; }
    /* One label in the bar, and which one depends on the column.
       Built with both, the bar came out three rows tall: "Dashboard
       History" filled the first by itself, the dashboard name dropped
       to the second, and reload stranded at the right of it on
       margin-left: auto. 124px of bar for four controls, against 86px
       with one label. Seen on a screenshot; the measurement reported
       the height and said nothing about the shape.

       On the history it is the dashboard's name: Home Assistant's
       sidebar entry and the page title already say "Dashboard History",
       and what a phone is missing is which dashboard it is showing.

       On the list it is the other way round, and that came from
       somebody using it. Nothing is chosen there yet - the first row is
       preselected, but the person is standing in front of the choice,
       not looking at a result. A dashboard's name over a list of
       dashboards answers a question nobody has asked yet. */
    :host([data-pane="detail"]) .bar .app { display: none; }
    :host([data-pane="list"]) .bar .which { display: none; }
  }
  .layout { display: flex; align-items: stretch; flex: 1 1 auto; min-height: 0; }
  .side {
    width: 280px;
    flex: 0 0 280px;
    overflow-y: auto;
    border-right: 1px solid var(--divider-color, #e0e0e0);
    background: var(--card-background-color, #fff);
  }
  /* Below a wide window the fixed 280px stops being a width and starts
     being a claim on space there is not. It gives way before the main
     column does - a history nobody can read is worse than a list of
     names set a little tighter - but never below 200px, where the two
     lines of a row start wrapping.

     The band starts at 1000px of PANEL width, not window width. With
     the sidebar docked that is roughly a 1260px window. */
  @container panel (max-width: 1000px) {
    .side {
      flex: 0 0 clamp(200px, 30cqw, 280px);
      width: clamp(200px, 30cqw, 280px);
    }
  }
  /* Below this the two columns stop fitting: a 200px list next to a
     main column of less than about 360px is two things neither of which
     can be read. One column then, and which one is the only thing
     _pane decides. Everything is drawn on every render; this band is
     the only thing that knows there is a narrow case at all. */
  .bar .back { display: none; }
  @container panel (max-width: 560px) {
    .side {
      flex: 1 1 auto;
      width: auto;
      border-right: 0;
    }
    :host([data-pane="list"]) .mainwrap { display: none; }
    :host([data-pane="detail"]) .side { display: none; }
    /* Bound to the pane as well, not only to the band: with the
       automatic first pick something is selected the moment the panel
       opens, so a back arrow that asked only about the width would sit
       on the list doing nothing. */
    :host([data-pane="detail"]) .bar .back {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex: 0 0 auto;
      width: 40px;
      height: 40px;
      padding: 0;
      border: 0;
      border-radius: 50%;
      background: transparent;
      color: inherit;
      cursor: pointer;
    }
    .bar .back svg { width: 24px; height: 24px; fill: currentColor; }
  }
  /* Holds the main column and the spinner that covers it. The wrapper
     exists so the veil can sit still: laid inside .main, which is the
     element that scrolls, it would be pinned to the content and scroll
     out of sight the moment anybody moved. */
  .mainwrap {
    position: relative;
    flex: 1 1 auto;
    display: flex;
    min-width: 0;
  }
  /* The overflow here, and the one on .side, read like a statement
     about scrolling and are not one. The host sizes to its content
     rather than to the window, so .layout's height is measured
     against a height the content itself set, and neither column ever
     holds more than fits: both answer clientHeight == scrollHeight at
     every window size. Measured in Chrome on 2026-09-11 at 900, 300
     and 200 px tall - at 200 it is the *document* that scrolls, which
     is what the sticky bar is for.

     Kept rather than deleted: they are the right declarations the day
     this panel is given a height of its own, and they cost nothing
     until then. The note is here so nobody reasons from them. The one
     thing in this panel that really scrolls inside itself is the diff
     in a detail card, which is why _render puts its offset back. */
  .main { flex: 1 1 auto; overflow-y: auto; padding: 16px; }
  /* Over the main column only. The sidebar stays live underneath, and
     so does everything else: pointer-events none means this says
     what is happening without taking the page away while it happens. */
  /* Covers the whole main column, however tall it is. The ring inside
     is *not* centred in it: this panel is often taller than the window
     - the page scrolls, which is why the bar is sticky - and a ring
     centred in the column came out at y=1326 in a 950px window, which
     is to say nowhere. Measured in Chrome on 2026-09-07. */
  .spin {
    position: absolute;
    inset: 0;
    pointer-events: none;
  }
  /* The veil is a layer of its own and not an opacity on the whole
     overlay: opacity applies to every child and cannot be taken back
     from the inside, so the ring faded with the page behind it and came
     out invisible - seen in a screenshot, not in a test, because the
     element was there all along. */
  .spin::before {
    content: "";
    position: absolute;
    inset: 0;
    background: var(--primary-background-color, #f5f5f5);
    opacity: .6;
  }
  /* Sticky just under the bar, and centred across the column: wherever
     somebody has scrolled to, the ring is in front of them rather than
     in the middle of a column they cannot see. Above the veil because
     it is a later sibling of the ::before that draws it. */
  /* What both rings are, said once. The base used to be .spin .ring,
     which the in-card ring cannot reach - it sits inside a card, not
     inside the veil - so the accent colour, the radius and the turn
     stood twice, and the reduced-motion query below had to name two
     selectors to find them. Size and placement are all that differs,
     and that is what the two rules under this one carry. */
  .ring {
    box-sizing: border-box;
    border: 4px solid var(--divider-color, #bdbdbd);
    border-top-color: var(--primary-color, #03a9f4);
    border-radius: 50%;
    animation: dh-spin .9s linear infinite;
    will-change: transform;
  }
  .spin .ring {
    position: sticky;
    top: 84px;
    display: block;
    width: 40px;
    height: 40px;
    margin: 28px auto 0;
  }
  /* Under the wording on the lock screen, in the flow rather than over
     it: there is no page behind it to veil, and nothing to be sticky
     against. */
  .lockspin .ring {
    display: block;
    width: 36px;
    height: 36px;
    margin: 32px auto 0;
  }
  /* In a row rather than over the page: beside the words that say what
     is being waited for. Only the border width here, so the colours
     stay in the one place above. */
  .ring.mini {
    display: inline-block;
    vertical-align: middle;
    width: 14px;
    height: 14px;
    margin: 0 8px 0 0;
    border-width: 2px;
  }
  .row-loading {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 8px 0;
  }
  @keyframes dh-spin { to { transform: rotate(360deg); } }
  /* Reduced motion: keep the ring turning at a gentle pace rather than
     stopping it, so an in-flight operation does not look frozen. */
  @media (prefers-reduced-motion: reduce) {
    .ring { animation-duration: 2s; }
  }
  /* Read out, never shown. */
  .sr {
    position: absolute;
    width: 1px;
    height: 1px;
    margin: -1px;
    padding: 0;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
    border: 0;
  }
  .search { display:flex; flex-wrap: wrap; align-items:center; gap:12px; margin-bottom:12px; }
  /* Capped rather than left at flex:1 alone, so the field is the same
     width whether or not the compare-mode toggle sits beside it - the
     advanced mode carries that button, the simple mode never does, and
     an uncapped field would make the row a different shape in each,
     which is what put their own first elements at two different
     heights on screen. */
  .search .find { flex: 1 1 auto; max-width: 420px; }
  /* The 420px cap exists so that simple and advanced mode have the same
     row shape whether or not the compare toggle sits beside the field -
     the note above says so. That reason stops applying once every
     element has a row of its own anyway, and the cap then only makes
     the field narrower than the space it has. */
  @container panel (max-width: 560px) {
    .search { gap: 8px; }
    .search .find { flex: 1 1 100%; max-width: none; }
  }
  .dash {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 12px 16px;
    border: 0;
    border-bottom: 1px solid var(--divider-color, #e0e0e0);
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  /* A live dashboard always has a stripe: blue where its current state
     is one a version holds, orange (below) where it is not. Not
     written on the base rule above, because that would reach the
     deleted dashboards as well, and those are not clean, only gone. */
  .dash:not(.deleted) { box-shadow: inset 3px 0 0 var(--primary-color, #03a9f4); }
  .dash:hover { background: var(--secondary-background-color, #fafafa); }
  .dash[aria-current="true"] {
    background: var(--secondary-background-color, #fafafa);
    box-shadow: inset 3px 0 0 var(--primary-color, #03a9f4);
  }
  /* Changes no version carries. Orange, the colour the current-state
     card and its chip already wear, and it stays orange when the row
     is selected: the grey background says which one is open, the
     stripe says which ones are not saved. Written after the selected
     rule and with the same specificity on purpose - the later one wins,
     so a selected, unversioned dashboard does not go blue. */
  .dash.untidy { box-shadow: inset 3px 0 0 var(--accent-color, #ff9800); }
  .dash .what {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .dash .pending, .fold .pending {
    display: inline-block;
    margin-left: 6px;
    padding: 0 6px;
    border-radius: 8px;
    background: var(--accent-color, #ff9800);
    color: #fff;
    font-size: 11px;
    vertical-align: 1px;
  }
  .dash .key { font-size: 12px; color: var(--secondary-text-color, #727272); }
  .gone {
    display: inline-block;
    margin-left: 6px;
    padding: 0 6px;
    border-radius: 8px;
    background: var(--error-color, #db4437);
    color: #fff;
    font-size: 11px;
    vertical-align: 1px;
  }
  details.fold > summary {
    padding: 12px 16px;
    border-bottom: 1px solid var(--divider-color, #e0e0e0);
    color: var(--secondary-text-color, #727272);
    font-size: 12px;
    font-weight: 500;
    letter-spacing: .06em;
    text-transform: uppercase;
    cursor: pointer;
  }
  /* The dashboard check. Its hints are an icon and a number, never a
     filled pill: that is the count of unsaved changes. */
  .checkbtn {
    display: flex;
    align-items: center;
    gap: 6px;
    width: 100%;
    padding: 12px 16px;
    border: 0;
    border-bottom: 1px solid var(--divider-color, #e0e0e0);
    background: none;
    color: var(--primary-color, #03a9f4);
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .checkbtn:hover,
  .checkbtn[aria-current="true"] { background: var(--secondary-background-color, #fafafa); }
  /* The accent alone is too pale on white (2.2:1), so it is mixed with
     the text colour, which darkens it on light and lightens it on dark.
     48% keeps 4.5:1 on a selected row too, whose light grey is #e5e5e5
     in Home Assistant and not the fallback written here. */
  .hintmark {
    display: inline-flex;
    flex: 0 0 auto;
    align-items: center;
    color: color-mix(in srgb, var(--accent-color, #ff9800) 48%, var(--primary-text-color, #212121));
    font-size: 13px;
    font-weight: 500;
    letter-spacing: normal;
    white-space: nowrap;
  }
  .hintmark > [aria-hidden] { display: inline-flex; align-items: center; gap: 4px; }
  /* At the right edge, in one column. The summary stays a list item, or
     it would lose its fold marker. */
  .dash .hintmark, .checkbtn .hintmark { margin-left: auto; }
  details.fold > summary { position: relative; }
  details.fold > summary:has(.hintmark) { padding-right: 64px; }
  details.fold > summary .hintmark {
    position: absolute;
    top: 50%;
    right: 16px;
    transform: translateY(-50%);
  }
  .hintline > summary .hintmark { margin-right: 6px; vertical-align: -4px; }
  .hintline {
    margin-bottom: 12px;
    border: 1px solid var(--accent-color, #ff9800);
    border-radius: 8px;
  }
  .hintline > summary { padding: 12px 16px; cursor: pointer; }
  .hintbody { padding: 0 16px 12px; }
  .hintbody p { margin: 4px 0; }
  /* Titles, paths and links are the user's and can be one long word. */
  .checkhead, .entry-check, .hintline { overflow-wrap: anywhere; }
  .checkhead {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 12px;
  }
  .checkhead h2 { margin: 0; font-size: 18px; }
  .leave { max-width: 100%; margin-bottom: 12px; overflow-wrap: anywhere; }
  .checkhead h3 { margin: 0; font-size: 15px; min-width: 0; }
  .entry-check { padding: 12px 16px; }
  .entry-check p { margin: 4px 0; }
  .who { min-width: 0; }
  .who .key { font-size: 12px; color: var(--secondary-text-color, #727272); }
  .hintlist { margin: 0; padding: 0; list-style: none; }
  .hintlist li {
    margin-top: 12px;
    padding-top: 8px;
    border-top: 1px solid var(--divider-color, #e0e0e0);
  }
  .acts { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin-top: 8px; }
  .acts a { color: var(--primary-color, #03a9f4); }
  .fixdash { margin-bottom: 20px; overflow-wrap: anywhere; }
  .fixdash h3 { margin: 0; font-size: 15px; }
  .outside {
    display: inline-block;
    margin-left: 6px;
    padding: 0 6px;
    border: 1px solid var(--divider-color, #e0e0e0);
    border-radius: 8px;
    color: var(--secondary-text-color, #727272);
    font-size: 11px;
    font-weight: normal;
    vertical-align: 1px;
  }
  .fixrow {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: center;
    gap: 4px 10px;
    margin-top: 10px;
  }
  .fixrow:has(input[type="checkbox"]) { grid-template-columns: auto minmax(0, 1fr); }
  .fixrow input[type="checkbox"] {
    width: 18px;
    height: 18px;
    margin: 0;
    accent-color: var(--primary-color, #03a9f4);
  }
  .fixrow input.text { grid-column: -2 / -1; }
  .fixrow input.text:disabled { opacity: .5; }
  .fixwarn {
    margin: 12px 0 0;
    padding-left: 12px;
    border-left: 3px solid var(--accent-color, #ff9800);
  }
  /* Always in the page, even while empty: a screen reader announces only
     what changes in a region it already knows. */
  .fixerror { margin: 0; color: var(--error-color, #db4437); overflow-wrap: anywhere; }
  .fixerror:not(:empty) { margin-top: 10px; }
  dialog.fix > .fixerror { padding: 0 16px; }
  /* The notice about ignored dashboards, beside "Fix all" at the top. */
  .checkhead > .acts { margin-top: 0; }
  .ignorednote {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    padding: 4px 4px 4px 12px;
    border: 1px solid var(--primary-color, #03a9f4);
    border-radius: 8px;
  }
  .grouphead { margin: 24px 0 0; font-size: 16px; }
  /* Toned down by the colour of its text; the buttons stay at full strength. */
  .entry-check.ignored { color: var(--secondary-text-color, #727272); }
  .card {
    margin-bottom: 12px;
    border-radius: 8px;
    background: var(--card-background-color, #fff);
    box-shadow: var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15));
    overflow: hidden;
  }
  .change { display: flex; align-items: baseline; gap: 12px; padding: 14px 16px; cursor: pointer; }
  .change:hover { background: var(--secondary-background-color, #fafafa); }
  .change .what { flex: 1 1 auto; font-weight: 500; }
  .change .when { color: var(--secondary-text-color, #727272); font-size: 13px; white-space: nowrap; }
  .change .rev { color: var(--secondary-text-color, #727272); font-family: monospace; font-size: 12px; }
  .detail { padding: 0 16px 16px; border-top: 1px solid var(--divider-color, #e0e0e0); }
  .item {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px 0;
    border-bottom: 1px solid var(--divider-color, #eee);
  }
  .item .label { flex: 1 1 auto; }
  .item .where { color: var(--secondary-text-color, #727272); font-size: 12px; }
  button.act {
    padding: 6px 14px;
    border: 0;
    border-radius: 4px;
    background: var(--primary-color, #03a9f4);
    color: var(--text-primary-color, #fff);
    font: inherit;
    cursor: pointer;
  }
  button.act.ghost {
    background: none;
    color: var(--primary-color, #03a9f4);
    border: 1px solid var(--divider-color, #e0e0e0);
  }
  button.act[disabled] { opacity: .5; cursor: default; }
  .muted { color: var(--secondary-text-color, #727272); }
  .empty { padding: 32px 16px; text-align: center; }
  .banner {
    display: flex;
    align-items: center;
    gap: 16px;
    margin-bottom: 12px;
    padding: 16px;
    border-radius: 8px;
    background: var(--error-color, #db4437);
    color: #fff;
  }
  .banner .grow { flex: 1 1 auto; }
  /* Not a fault of this panel: the dark of Home Assistant's own
     "connection lost" snackbar, standing right above it so the two read
     as one message. The snackbar is centred at the bottom of the window
     and about 48px high; 96px leaves a gap. Colours are the toast's own
     variables, with the dark it shows today as fallback. */
  .banner.notice {
    position: fixed;
    left: 50%;
    bottom: 96px;
    transform: translateX(-50%);
    z-index: 10;
    margin: 0;
    max-width: min(560px, calc(100vw - 32px));
    box-sizing: border-box;
    background: var(--ha-color-neutral-10, #323232);
    color: var(--ha-color-on-neutral-loud, #fff);
    box-shadow: 0 2px 8px rgba(0, 0, 0, .3);
  }
  .banner button.act { background: #fff; color: var(--error-color, #db4437); }
  .banner button.act.ghost {
    background: none;
    color: #fff;
    border: 1px solid rgba(255, 255, 255, .7);
  }
  button.act.danger { background: var(--error-color, #db4437); color: #fff; }
  dialog .loss { margin: 12px 0; padding-left: 18px; }
  dialog .loss li { margin: 4px 0; }
  dialog {
    width: min(900px, 92vw);
    padding: 0;
    border: 0;
    border-radius: 8px;
    background: var(--card-background-color, #fff);
    color: var(--primary-text-color, #212121);
  }
  dialog::backdrop { background: rgba(0,0,0,.4); }
  dialog h2 { margin: 0; padding: 16px; font-size: 18px; }
  dialog .body { max-height: 55vh; overflow: auto; padding: 0 16px; }
  dialog .actions { display: flex; justify-content: flex-end; gap: 8px; padding: 16px; }
  pre {
    margin: 0;
    padding: var(--pre-pad);
    border: 1px solid var(--divider-color, #e0e0e0);
    border-radius: 4px;
    background: var(--primary-background-color, #f5f5f5);
    font-size: 12px;
    line-height: 1.5;
    white-space: pre;
    overflow-x: auto;
    max-height: 400px;
    overflow-y: auto;
  }
  /* One rule for every pen: the one on a change, the one on a version
     row in the simple mode, the one on a section head in the advanced
     one. Written for the first alone, it was copied twice before the
     third asked to exist.

     The pointer-events line, and not opacity alone. An invisible
     button is still a click target, so a hidden pen sat in the corner
     of a row taking taps meant for the row behind it - and that is
     true wherever it is hidden, not only on a device with no pointer
     at all. */
  .pen {
    padding: 4px 8px;
    border: 0;
    border-radius: 4px;
    background: none;
    color: var(--secondary-text-color, #727272);
    font: inherit;
    font-size: 15px;
    cursor: pointer;
    opacity: 0;
    pointer-events: none;
  }
  /* Revealed by a class on whatever carries the pen, rather than by a
     list of the things that do. The list had grown to three selectors
     living far from the markup they name, and the failure mode of a
     fourth place forgetting itself is silent invisibility - which is
     why look_at_panel.py had to grow a check reading the computed
     opacity. Keyboard focus reveals it too, or the pen would be
     reachable by Tab and still not visible. */
  .penholder:hover .pen, .pen:focus {
    opacity: 1;
    pointer-events: auto;
  }
  /* The bin borrows the pen's shape and reveal - see bin() in
     rows.js - and differs only where it is about to take something
     away: on hover it says so in the warning colour rather than
     staying grey like the pen beside it. Not red in its resting
     state, because it sits on every version row and a row of red
     glyphs reads as a list of problems. */
  .bin:hover, .bin:focus {
    color: var(--error-color, #db4437);
  }
  /* Where there is no pointer there is no hover, and a control that
     only appears on hover is a control that does not exist. Since the
     simple mode is the one opened on a phone, and renaming a version is
     one of the three things it offers - going back, renaming, removing
     - they are all shown there. */
  @media (hover: none) {
    .pen { opacity: 1; pointer-events: auto; }
    /* Touch, not width, is the criterion: a phone in landscape is wide
       and still a finger, a narrow browser window on a desktop is
       narrow and still a mouse. The reload button works out to just
       under 30px tall from its line-height and padding - about two
       thirds of a usable target. */
    .bar .reload { min-height: 44px; padding: 8px 14px; }
    details.fold > summary { padding: 16px; }
  }
  .change .what .auto {
    display: block;
    margin-top: 2px;
    color: var(--secondary-text-color, #727272);
    font-size: 13px;
    font-weight: 400;
  }
  dialog input.text, dialog textarea.text {
    width: 100%;
    padding: 10px 12px;
    border: 1px solid var(--divider-color, #e0e0e0);
    border-radius: 4px;
    background: var(--card-background-color, #fff);
    color: inherit;
    font: inherit;
    box-sizing: border-box;
  }
  dialog textarea.text {
    resize: none;
    overflow: hidden;
    min-height: 40px;
  }
  .chip {
    display: inline-block;
    margin-left: 8px;
    padding: 0 8px;
    border-radius: 8px;
    font-size: 11px;
    font-weight: 500;
    vertical-align: 1px;
    white-space: nowrap;
  }
  /* Unnamed by default - nothing recorded holds this content yet - and
     blue where a version does, the same rule the ring around this chip's
     box follows. Two places say one fact; see the comment on .current
     below for why it is one fact and not two. */
  .chip.now { background: var(--accent-color, #ff9800); color: #fff; }
  .chip.now.named { background: var(--primary-color, #03a9f4); }
  /* The live state missing from the history. A fixed tone rather than
     --warning-color, for the contrast reason given at
     button.act.replace-confirm below: white on Home Assistant's default
     warning colour is about 2:1. */
  .chip.unrecorded { background: #b3541e; color: #fff; }
  .why.unrecorded { margin-top: 4px; }
  .chip.sameas {
    background: var(--secondary-background-color, #eee);
    color: var(--secondary-text-color, #727272);
  }
  /* The same muted look as "sameas": the blue "current state" stays the
     one signal, and this rides along beside it. Allowed to wrap, unlike
     the other chips - it carries a version name and a narrow window
     should break the line rather than the layout. */
  .chip.ver {
    background: var(--secondary-background-color, #eee);
    color: var(--secondary-text-color, #727272);
    white-space: normal;
  }
  /* The ring answers one question: does anything recorded hold what the
     dashboard holds right now? Orange where nothing does, blue where a
     version does - never a statement about being new or being versioned
     by itself, which is why .named is a second class and not a second
     selector keyed to a version. The same two colours, the same
     question, on .standing below and on a version's own row further
     down; one fact drawn in three places, not three facts that happen to
     agree. */
  .current .card { box-shadow: 0 0 0 2px var(--accent-color, #ff9800); }
  .current.named .card { box-shadow: 0 0 0 2px var(--primary-color, #03a9f4); }
  .heading {
    margin: 0 0 8px;
    color: var(--secondary-text-color, #727272);
    font-size: 12px;
    font-weight: 500;
    letter-spacing: .08em;
    text-transform: uppercase;
  }
  .divider {
    display: flex;
    align-items: center;
    gap: 12px;
    margin: 20px 0 12px;
    color: var(--secondary-text-color, #727272);
    font-size: 12px;
    font-weight: 500;
    letter-spacing: .08em;
    text-transform: uppercase;
  }
  .divider::before, .divider::after {
    content: "";
    flex: 1 1 auto;
    height: 1px;
    background: var(--divider-color, #e0e0e0);
  }
  .backto {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 16px;
  }
  .action-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    margin-top: 16px;
  }
  .action-bar .named {
    color: var(--secondary-text-color, #727272);
    font-size: 13px;
  }
  button.act.replace-trigger {
    margin-left: auto;
    background: none;
    color: var(--warning-color, #b3541e);
    padding: 8px 10px;
  }
  button.act.replace-trigger:hover {
    background: rgba(179, 84, 30, 0.08);
    background: color-mix(in srgb, var(--warning-color, #b3541e) 10%, transparent);
  }
  .why {
    display: block;
    margin-top: 16px;
    color: var(--secondary-text-color, #727272);
    font-size: 13px;
  }
  /* Words a person typed into a description: the line breaks they
     wrote are shown. Not on .why itself, which also carries fixed
     hints whose breaks are only the source being wrapped. */
  .typed { white-space: pre-line; }
  /* The line a removal dialog opens with: which version this is, and
     underneath it in the muted voice the words somebody gave it. They
     belong to what the version *is*, so they sit in the identity block
     rather than down among the consequences - between the note and its
     list, which is where they were first put, they cut a sentence in
     two on the way to its own bullets.

     Set off by a line's worth of space and not by the 16px that .why
     carries in a row: there it separates two unrelated things, here it
     joins two halves of one.

     No backticks in this comment, and that is not a style note - see
     the rule two hundred lines up. This file is one template literal;
     a backtick ends the string and takes the file apart. Written with
     them once on 2026-09-08 and again on 2026-09-09, both times caught
     by test_the_style_is_one_unbroken_template_literal within the
     minute, which is exactly what that test is for. */
  dialog .who { margin-bottom: 18px; }
  dialog .who .why { margin-top: 4px; }
  /* The same voice as .why, in a dialog body rather than a row. */
  .keeps {
    margin: 0 0 12px;
    color: var(--secondary-text-color, #727272);
    font-size: 13px;
  }
  /* Deliberately not muted: it sits under the muted scope line, and a
     second grey sentence there reads as more small print to skip. */
  .carries {
    margin: 0 0 8px;
    font-size: 13px;
  }
  .plain { margin: 0 0 12px; }
  .plain h3 { margin: 0 0 8px; font-size: 15px; }
  .plain .view {
    margin: 0 0 10px;
    padding-left: 12px;
    border-left: 3px solid var(--divider-color, #e0e0e0);
  }
  .plain .view > strong { display: block; font-size: 13px; }
  .plain ul { margin: 4px 0 0; padding-left: 18px; }
  .plain li { margin: 2px 0; }
  .plain li.removed { color: var(--error-color, #db4437); }
  .plain li.added { color: var(--success-color, #0f9d58); }
  .plain .note { margin: 8px 0 0; font-size: 13px; }
  details.raw > summary {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 7px 14px;
    margin: 8px 0;
    border: 1px solid var(--divider-color, #dfe3e8);
    border-radius: 18px;
    background: var(--primary-background-color, #f5f5f5);
    color: var(--primary-text-color, #37474f);
    font-size: 13.5px;
    font-weight: 500;
    cursor: pointer;
    list-style: none;
    user-select: none;
  }
  details.raw > summary::-webkit-details-marker { display: none; }
  details.raw > summary:hover {
    background: var(--divider-color, #e7ebee);
  }
  details.raw > summary .glyph {
    font-family: monospace;
    font-size: 12px;
    color: var(--secondary-text-color, #607d8b);
  }
  /* 25BC, the full-size triangle, and not 25BE beside it: at the pill's
     13.5px the small one renders as a speck - it was read as a stray
     mark rather than as "this opens". Sized down to 10px so the glyph
     itself carries the weight, and lightened, because a marker that is
     as dark as the label competes with it. */
  details.raw > summary::after {
    content: "\\25BC";
    margin-left: 2px;
    font-size: 10px;
    opacity: .7;
    color: var(--secondary-text-color, #90a4ae);
    display: inline-block;
    transition: transform .15s ease;
  }
  details.raw[open] > summary::after {
    transform: rotate(180deg);
  }
  .detail details.raw pre {
    margin-top: 4px;
    margin-bottom: 8px;
    max-height: 400px;
    overflow: auto;
  }
  /* Every line of a diff is its own block-level span (render.js) so a
     full-row tint can sit behind it - the bleed to pre's own edge is
     padding plus a negative margin the size of pre's own padding, the
     standard trick for a highlight that reaches a scrollable box's
     border. */
  pre span {
    display: block;
    margin: 0 calc(-1 * var(--pre-pad));
    padding: 0 var(--pre-pad);
  }
  pre .add {
    color: var(--success-color, #0f9d58);
    background: rgba(15, 157, 88, 0.1);
    background: color-mix(in srgb, var(--success-color, #0f9d58) 10%, transparent);
  }
  pre .del {
    color: var(--error-color, #db4437);
    background: rgba(219, 68, 55, 0.1);
    background: color-mix(in srgb, var(--error-color, #db4437) 10%, transparent);
  }
  pre .at {
    color: var(--secondary-text-color, #727272);
    background: rgba(224, 224, 224, 0.45);
    background: color-mix(in srgb, var(--divider-color, #e0e0e0) 45%, transparent);
  }
  /* The "---"/"+++" file markers: coloured the same as a real add or
     del line so the sign still reads at a glance, but with no block of
     their own - they name the file the diff is about, not a line that
     changed, and a full-row tint the same weight as an actual change
     read as one more change in the list rather than as the header
     sitting above all of them. */
  pre .hdr-add { color: var(--success-color, #0f9d58); }
  pre .hdr-del { color: var(--error-color, #db4437); }
  /* The create-version dialog's own switch between the plain-language
     span and its exact diff (GitHub issue #15, redesigned 2026-09-29):
     one row, a muted label and one pill-shaped segmented control - the
     same flat-track-plus-raised-segment look as .levels and
     .segmented-control above, not two separate floating buttons.
     Either segment can be pressed, the other, or neither (a second
     click on the pressed one collapses both bodies) - unlike the
     independent details.raw pairs above, which can both be open
     together, this pair cannot show both bodies at once. */
  .switcher { margin: 20px 0; }
  .switcher-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }
  .switcher-heading { display: flex; flex-direction: column; gap: 2px; }
  .switcher-label {
    color: var(--secondary-text-color, #727272);
    font-size: 11px;
    font-weight: 600;
    letter-spacing: .06em;
    text-transform: uppercase;
  }
  .switcher-range { margin: 0; font-size: 12.5px; }
  /* The span's content itself, revealed under whichever tab is pressed:
     a bordered, rounded card so the pill it hangs from reads as the lid
     of a box rather than a label floating over bare dialog background -
     the live version had neither a border nor a background here before
     2026-09-29 and the diff's <pre> (render.js) supplied its own
     instead, leaving a gap of plain dialog background above its first
     line. Reset to flush against this card's own padding now that the
     card carries the border and the background both. */
  .switcher-body {
    margin-top: 8px;
    padding: 8px 14px;
    border: 1px solid var(--sc-border);
    border-radius: 8px;
    background: var(--card-background-color, #fff);
    max-height: 260px;
    overflow: auto;
  }
  /* The diff keeps its own padding rather than inheriting the card's,
     and at exactly --pre-pad (:host above, the same value the generic
     pre rule below uses): the shared pre-span rule bleeds a line's
     colour into that padding by the same amount, on the assumption
     that the padding it is cancelling is the pre's own - true for
     every other pre in this file, and only true here once the card
     stops supplying it instead. Get this wrong and the colour stops a
     few pixels short of the border on every line, which is what
     shipped on 2026-09-29 before somebody compared it against the
     mockup pixel for pixel.

     max-height and overflow reset for the second reason this pre is
     not the generic one: the generic rule also caps it at 400px with
     its own scrollbar, nested inside the card's, which already caps
     and scrolls at 260px - two scrollbars for one span of text where a
     person expects one. */
  .switcher-body:has(pre) { padding: 0; }
  .switcher-body pre {
    margin: 0;
    padding: var(--pre-pad);
    border: 0;
    /* The same base every other diff in this panel sits on (the
       generic pre rule above) - not "none": leaving it transparent
       showed the card's white through every unclassed context line and
       through this padding, which is exactly the white the mockup has
       nowhere in its diff area. */
    background: var(--primary-background-color, #f5f5f5);
    max-height: none;
    overflow: visible;
  }
  .switcher-body .step { margin-top: 10px; }
  .switcher-body .step:first-child { margin-top: 0; }
  .switcher-tabs {
    display: flex;
    gap: 2px;
    padding: 2px;
    background: var(--sc-bg);
    border: 1px solid var(--sc-border);
    border-radius: 999px;
  }
  .switcher-tab {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 14px;
    border: 0;
    border-radius: 999px;
    background: none;
    color: var(--secondary-text-color, #607d8b);
    font: inherit;
    font-size: 13.5px;
    font-weight: 500;
    cursor: pointer;
  }
  .switcher-tab .glyph { font-family: monospace; font-size: 12px; }
  .switcher-tab::after {
    content: "\\25BC";
    margin-left: 2px;
    font-size: 10px;
    opacity: .7;
    display: inline-block;
    transition: transform .15s ease;
  }
  .switcher-tab[aria-pressed="true"] {
    background: var(--sc-card-active);
    color: var(--primary-text-color, #37474f);
    box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.08), 0 1px 2px -1px rgba(0, 0, 0, 0.06);
  }
  .switcher-tab[aria-pressed="true"]::after { transform: rotate(180deg); }
  @media (max-width: 600px) {
    .switcher-bar {
      flex-direction: column;
      align-items: flex-start;
      gap: 6px;
    }
  }
  details.ver { margin-bottom: 12px; }
  /* Centred, and deliberately not on the baseline like .vhead further
     down, whose comment argues the other way for the same pairing of a
     monospace number with a proportional title. The difference is what
     else stands in the line: there it is a title and a date, here a
     chevron and two buttons, and those have no baseline worth sharing.
     One rule departs from the other on purpose; neither is a leftover.

     list-style as well as display:flex. Flex is what actually removes
     the native triangle in the engines this was drawn in, but that is
     an assumption about engines, and the two other summaries in this
     file say it outright rather than rely on it. */
  details.ver > summary {
    display: block;
    padding: 10px 16px 10px 12px;
    border-radius: 8px;
    background: var(--card-background-color, #fff);
    box-shadow: var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15));
    /* Blue, the same as the current-state ring: a version is by
       definition a name on a state, so it always answers the ring's
       question with "yes". */
    border-left: 4px solid var(--primary-color, #03a9f4);
    cursor: pointer;
    user-select: none;
    list-style: none;
  }
  /* The one version section that is also where the dashboard stands
     right now - only the first can be, since only the newest change
     sits in front of the panel at all. The left border already says
     "named"; this ring on top says "and it is this one", the same ring
     .current and .standing wear for the same reason. */
  details.ver.now > summary {
    box-shadow: 0 0 0 2px var(--primary-color, #03a9f4),
      var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15));
  }
  details.ver > summary::-webkit-details-marker { display: none; }
  /* The row's own flex line - chevron, number, title, buttons - kept
     apart from <summary> itself, so that the optional description
     below it (.why) gets a full-width line of its own instead of
     fighting the row for flex space. The same split the simple mode's
     .vhead/.vsum pair already makes, and for the same reason. */
  details.ver > summary .verhead {
    display: flex;
    /* Wraps everywhere, and not inside a width band - the same way
       .search does, and for the same reason: flex-wrap: wrap is not a
       narrow-screen rule, it is "give way rather than demand room that
       is not there", and a row with room never uses it.

       It sat in the 560px band first, which measured the wrong thing.
       That band asks how wide the PANEL is, and what decides this is
       how wide the content COLUMN is - two numbers that come apart the
       moment there are two columns. Measured on 2026-09-17: at a 900px
       window with Home Assistant's sidebar docked, the panel is 644px,
       far outside the band, while the content column is 433px and this
       row wanted 424px of its 369px. It overflowed at every width from
       580px up, invisibly, because .main swallows what it cannot show.

       min-width on the children because auto is the flex default and
       means min-content: without it the title refuses to give way and
       the row stays as wide as its longest word. */
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
  }
  details.ver > summary .verhead > * { min-width: 0; }
  /* The same triangle the two other chevrons in this panel use, written
     the same way: 25B8 is the small one, and an escape rather than the
     character itself keeps this file to plain ASCII. It arrived as a
     literal U+25B6 - the large triangle - which was the only byte above
     ASCII in the whole stylesheet and a second glyph for one job. */
  details.ver > summary .verhead::before {
    content: "\\25B8";
    display: inline-block;
    width: 9px;
    margin-right: 2px;
    color: var(--secondary-text-color, #727272);
    transition: transform .15s ease;
    transform-origin: center;
  }
  details.ver[open] > summary .verhead::before {
    transform: rotate(90deg);
  }
  details.ver > summary .name {
    font-family: monospace;
    font-weight: 500;
    color: var(--primary-color, #03a9f4);
  }
  details.ver > summary .grow { flex: 1 1 auto; }
  details.ver > summary .count {
    color: var(--secondary-text-color, #727272);
    font-size: 13px;
  }
  details.ver > summary .auto { margin-left: 8px; font-size: 12px; opacity: .6; }
  details.ver > summary .made {
    color: var(--secondary-text-color, #727272);
    font-size: 13px;
    white-space: nowrap;
  }
  /* Indented past the chevron, so the note stands under the title
     rather than under the marker - the same reasoning .vsum .why
     follows in the simple mode. */
  details.ver > summary .why { margin: 4px 0 0 19px; }
  details.ver > summary .acts { display: flex; flex-wrap: wrap; gap: 8px;
    margin: 10px 0 0 19px; }
  /* The crowned section's own "Right now" line, drawn by the same
     heading class the boxes below use - and the same override their
     chip needs, widened past .standing so this one is not read
     shouting-case too. */
  details.ver > summary .heading { margin: 0 0 8px; }
  .heading .chip { text-transform: none; letter-spacing: normal; }
  details.ver > .inner {
    --line-color: var(--divider-color, #e0e0e0);
    padding: 12px 0 0 16px;
    border-left: 2px solid var(--line-color);
    margin-left: 14px;
  }
  /* The one section whose .inner line is never neutral: a crowned
     section is the right-now element itself, and every other line this
     panel draws for the right-now element answers the same "named"
     question in blue rather than in the plain divider grey every other
     version's .inner wears. */
  details.ver.now > .inner { --line-color: var(--primary-color, #03a9f4); }
  /* The advanced mode's own "right now" element, for the span nothing
     has named yet - .now-head carries the ring, .now-inner never does.
     Opened onto full change cards rather than the simple mode's
     compact steps, a ring around the whole fold would have framed a
     list that can run to dozens of rows in one colour, which said far
     less than it looked like it said - so the ring stops at the head,
     exactly where a version's own border-left already stops before its
     .inner. */
  /* One colour decision, read by both the ring below and .now-inner's
     own line further down - not one custom property per consumer. Set
     here regardless of which of the two shapes carries the class:
     _renderNowSection nests .now-head inside .now-panel (a
     details/summary pair), _renderNowBanner puts both classes on the
     one div it draws, and a custom property resolves the same way
     whether .now-head reads it from an ancestor or from its own
     element. */
  .now-panel {
    --line-color: var(--accent-color, #ff9800);
    border-radius: 8px;
    margin-bottom: 12px;
  }
  .now-panel.named { --line-color: var(--primary-color, #03a9f4); }
  /* Neutral while _versionsLoaded is false: the ring and the line both
     answer "does anything recorded hold this content", and for the one
     render drawn before _select's fetch has answered, neither knows
     yet. Orange by default would have answered "no" anyway -
     confidently, and often wrongly. */
  .now-panel.loading { --line-color: var(--divider-color, #e0e0e0); }
  details.now-panel { display: block; }
  .now-head {
    display: block;
    padding: 10px 16px;
    border-radius: 8px;
    background: var(--card-background-color, #fff);
    box-shadow: 0 0 0 2px var(--line-color),
      var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15));
  }
  details.now-panel > summary.now-head {
    cursor: pointer;
    user-select: none;
    list-style: none;
  }
  details.now-panel > summary.now-head::-webkit-details-marker { display: none; }
  .now-head .heading {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 0 0 4px;
    font-size: 13px;
  }
  .now-head .heading .count { margin-left: auto; font-size: 13px;
            color: var(--secondary-text-color, #727272); text-transform: none;
            letter-spacing: normal; }
  .now-head .heading::before { content: "\\25B8"; display: inline-block;
            width: 9px; margin-right: 2px; transition: transform .15s; }
  div.now-head .heading::before { visibility: hidden; }
  details.now-panel[open] .now-head .heading::before { transform: rotate(90deg); }
  .now-head > p:not(.heading) { margin: 8px 0 0; }
  .now-head .acts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  /* The exact geometry details.ver > .inner uses - no gap of its own
     above it, flush against the head the same way a version's own
     .inner is flush against its summary. Reads --line-color from
     .now-panel above rather than restating the same three-way colour
     decision a second time - this line and the head's own ring always
     agree because they read the one answer. */
  .now-panel > .now-inner {
    padding: 12px 0 0 16px;
    border-left: 2px solid var(--line-color);
    margin-left: 14px;
  }
  /* The brand icon's own motif, on every row: a node on the strand,
     connected to its card by a short stroke - not a ring or object of
     its own, echoing the icon's own connector lines and commit nodes.
     Inherits --line-color from whichever .inner it sits under, so it
     answers the same "named" question the bar itself already answers,
     with no colour logic of its own. */
  /* Centred on the card's own height, not a guessed pixel offset: a
     row can run one line or several (a wrapped badge, a description
     subtitle), and .card's bottom margin collapses through .entry's
     unpadded, unbordered box - so .entry's rendered height already
     tracks .card's own, whatever that turns out to be. */
  .entry { position: relative; }
  .entry::before, .entry::after {
    content: "";
    position: absolute;
    top: 50%;
    transform: translateY(-50%);
    background: var(--line-color);
  }
  .entry::before { left: -16px; width: 16px; height: 2px; }
  .entry::after { left: -21px; width: 8px; height: 8px; border-radius: 50%; }
  /* The same flat-track-plus-raised-pill look as .segmented-control
     below, and the same tokens (--sc-bg/--sc-border/--sc-card-active) -
     two segmented controls in one panel reading as one design rather
     than two, redesigned 2026-09-29 to match the create-version
     dialog's reference mockup. Still three plain buttons driven by
     aria-pressed from _createVersion, not a radio group - unlike
     .segmented-control, three options rather than two suit a button
     group's simpler semantics better than a two-cell glider grid. */
  .levels {
    display: flex;
    gap: 2px;
    margin: 16px 0;
    padding: 2px;
    background: var(--sc-bg);
    border: 1px solid var(--sc-border);
    border-radius: 8px;
  }
  .levels button {
    flex: 1 1 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 10px;
    border: 0;
    border-radius: 6px;
    background: none;
    color: inherit;
    font: inherit;
    cursor: pointer;
  }
  .levels button[aria-pressed="true"] {
    background: var(--sc-card-active);
    box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.08), 0 1px 2px -1px rgba(0, 0, 0, 0.06);
  }
  .levels button strong { font-family: monospace; font-size: 15px; }
  .levels button span {
    color: var(--secondary-text-color, #727272);
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: .06em;
  }
  /* Segmented control: Simple / Advanced switcher */
  .segmented-control {
    all: unset;
    display: inline-flex;
    vertical-align: middle;
  }
  .segmented-control__track {
    position: relative;
    display: grid;
    grid-template-columns: 1fr 1fr;
    background-color: var(--sc-bg);
    border: 1px solid var(--sc-border);
    border-radius: 8px;
    padding: 2px;
    box-sizing: border-box;
    user-select: none;
    height: 26px;
    align-items: center;
  }
  .segmented-control__glider {
    position: absolute;
    top: 2px;
    bottom: 2px;
    left: 2px;
    width: calc((100% - 4px) / 2);
    background-color: var(--sc-card-active);
    border-radius: 6px;
    box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.08), 0 1px 2px -1px rgba(0, 0, 0, 0.06);
    pointer-events: none;
    z-index: 1;
    transition: transform 0.24s cubic-bezier(0.16, 1, 0.3, 1);
  }
  @media (prefers-reduced-motion: reduce) {
    .segmented-control__glider {
      transition: none;
    }
  }
  .segmented-control__track:has(input[value="advanced"]:checked) .segmented-control__glider {
    transform: translateX(100%);
  }
  .segmented-control__option {
    position: relative;
    z-index: 2;
    display: flex;
    margin: 0;
    cursor: pointer;
    height: 100%;
  }
  .segmented-control__option input[type="radio"] {
    position: absolute;
    opacity: 0;
    width: 0;
    height: 0;
    pointer-events: none;
    margin: 0;
  }
  .segmented-control__label {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    gap: 6px;
    padding: 0 10px;
    font-family: inherit;
    font-size: 12px;
    font-weight: 500;
    color: var(--sc-text-muted);
    border-radius: 6px;
    line-height: 1;
    transition: color 0.18s ease, background-color 0.18s ease;
    white-space: nowrap;
  }
  .segmented-control__icon {
    width: 14px;
    height: 14px;
    opacity: 0.7;
    transition: opacity 0.18s ease;
    flex-shrink: 0;
  }
  .segmented-control__option:hover input:not(:checked) + .segmented-control__label {
    color: var(--sc-text-active);
    background-color: var(--sc-hover-bg);
  }
  .segmented-control__option:hover input:not(:checked) + .segmented-control__label .segmented-control__icon {
    opacity: 0.95;
  }
  .segmented-control__option input:checked + .segmented-control__label {
    color: var(--sc-text-active);
    font-weight: 600;
  }
  .segmented-control__option input:checked + .segmented-control__label .segmented-control__icon {
    opacity: 1;
  }
  .segmented-control__option input:focus-visible + .segmented-control__label {
    outline: 2px solid var(--sc-accent);
    outline-offset: 1px;
  }
  /* The card the versions wear, so that the box above them is not the
     one thing on the page drawn in another language - and the ring the
     advanced mode puts round its current-state card, out of the same
     two variables. That box and this one are one subject seen from two
     modes, so they answer the same question the same way: orange where
     nothing recorded holds this content, blue where a version does -
     see the comment on .current in the advanced-mode rules above. */
  .standing { border-radius:8px; padding:12px 16px; margin-bottom:14px;
            background:var(--card-background-color,#fff);
            box-shadow:0 0 0 2px var(--accent-color,#ff9800); }
  .standing.named { box-shadow:0 0 0 2px var(--primary-color,#03a9f4); }
  /* No opacity here. It took the chip down with it - the one
     deliberately vivid thing in the box went grey for no reason other
     than sitting inside the heading - and the muted colour it was doing
     by hand is already what the shared .heading sets. */
  .standing .heading { margin:0 0 4px; font-size:13px; }
  /* The box's own two paragraphs, and not every paragraph inside it:
     unscoped, this reached the fold's lines as well and the shared
     .step and .stephead margins had to be restated at higher
     specificity to win them back. Three rules where the child selector
     does the job. */
  .standing > p, .standing > summary > p { margin:0 0 10px; }
  /* Two buttons where there was one, and on a phone the second drops to
     its own line rather than squeezing the first to nothing. */
  .standing .acts { display:flex; flex-wrap:wrap; gap:8px; }
  /* The whole head is the way in, exactly as a version row's is. */
  details.standing > summary { display:block; list-style:none; cursor:pointer; }
  details.standing > summary::-webkit-details-marker { display:none; }
  /* The chevron keeps its place even where it is invisible, the same as
     a version row's: whether this box folds depends on whether anything
     was recorded since the last version, and a heading that jumps 11px
     sideways the moment somebody saves is worse than no chevron. */
  .standing .heading::before { content:"\\25B8"; display:inline-block;
            width:9px; margin-right:2px; transition:transform .15s; }
  div.standing .heading::before { visibility:hidden; }
  details.standing[open] .heading::before { transform:rotate(90deg); }
  /* The box brings its own side padding, so the fold needs only the
     indent that puts its lines under the words and not under the
     chevron. */
  .standing .vbody { padding:0 0 2px 11px; }
  /* Where the box and the version it holds are drawn as one, the
     version's line moves in - and its own chevron with it. One box, one
     chevron: the box's sits on the heading above, and a second one on
     the line under it would offer a way in that is not there. Removed
     rather than hidden, because here nothing needs to keep a column -
     this line stands alone, not in a list of numbers. */
  .standing .vhead::before { display:none; }
  /* The gap goes on what follows the line rather than under the line
     itself, so that the note - which is there on some versions and not
     on others - can sit close to the title it belongs to without a
     margin being subtracted again further down. */
  .standing .vhead ~ .acts { margin-top:10px; }
  /* One pill per version - the same card the advanced mode's sections
     wear, and clickable for the same reason: the row is the way in to
     the changes underneath it. A pill that looked like that one and did
     not open was the objection to wearing it at all.
     No backtick in here, nor anywhere in this file - the whole
     stylesheet is one template literal, and one backtick in a comment
     ends it mid-rule. */
  .vrow { margin-bottom:10px; border-radius:8px;
        background:var(--card-background-color,#fff);
        box-shadow:var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15)); }
  /* The same blue as the advanced mode's version pill
     (details.ver > summary) - a row here is a version exactly as much
     as one there is, and wore no mark of its own until now. */
  .vsum { display:block; padding:10px 16px 10px 12px; list-style:none;
        cursor:pointer; border-left:4px solid var(--primary-color, #03a9f4); }
  /* Safari drew its own triangle until 16, and this file brings a
     chevron of its own. Two of them is one too many. */
  .vsum::-webkit-details-marker { display:none; }
  /* A row with nothing behind it is not a way in, and does not offer
     itself as one. */
  div.vrow > .vsum { cursor:default; }
  /* The head line, read down a column. It wraps because this panel is
     opened on a phone as well, and there the date and the button drop
     to a second line rather than squeezing the title to nothing.
     Aligned on the baseline and not centred: the number is monospace
     and the title is not. */
  .vhead { display:flex; flex-wrap:wrap; align-items:baseline; gap:4px 10px; }
  /* Kept in its place even where it is invisible: the numbers stand in
     one column whether or not the loaded window reaches that far down,
     and a column that steps sideways halfway is worse than no chevron. */
  .vhead::before { content:"\\25B8"; display:inline-block; width:9px;
                 color:var(--secondary-text-color,#727272);
                 transition:transform .15s; }
  div.vrow .vhead::before { visibility:hidden; }
  details.vrow[open] .vhead::before { transform:rotate(90deg); }
  .vhead .name { font-family:monospace; font-weight:500;
                 color:var(--primary-color,#03a9f4); }
  .vhead .grow { flex:1 1 auto; }
  .vhead .made, .vhead .count { font-size:13px; white-space:nowrap;
                 color:var(--secondary-text-color,#727272); }
  .vhead .auto { margin-left:8px; font-size:12px; opacity:.6; }
  /* The note under a version's line, wherever that line is drawn: in a
     row, or inside the current-state block where the two are one. By
     the sibling it follows rather than by the container it sits in -
     vhead() emits the line and the note as siblings, so one rule serves
     both, and the alternative was the same 4px written a second time
     under a selector with a different logic.

     .why brings a 16px top margin of its own for the places it stands
     alone, which is what has to be overridden here. */
  .vhead + .why { margin:4px 0 0; }
  /* And indented past the chevron where a chevron holds a column, so
     that everything a row says stands under the title rather than under
     the marker. */
  .vsum .why { margin-left:19px; }
  .vbody { padding:0 16px 12px 35px; }
  /* The note above a list of changes, read as a heading rather than as
     the first faint line of the list. Three things make it one, and
     none of them is size: it keeps the 13px of the steps under it, so
     the fold stays one column and nothing shifts.
     Weight and colour instead of opacity - .7 over the body colour was
     a heading dimmer than its own content, which is the wrong way
     round. The colour is the one every other heading in this panel
     wears, so this reads as a label and the steps under it read as the
     content.
     And the space above it, which is the point in the "right now" box:
     with margin:0 the line sat straight under the two buttons and
     looked like a caption belonging to them. */
  .stephead { margin:14px 0 0; font-size:13px; font-weight:600;
            color:var(--secondary-text-color,#727272); }
  .step { margin:6px 0 0; font-size:13px; display:flex; gap:10px; }
  .step .when { margin-left:auto; opacity:.6; }
  .hint { margin-top:18px; }
  .linky { background:none; border:none; padding:0; color:inherit;
         text-decoration:underline; cursor:pointer; font:inherit; }
  /* The strip between a dialog's body and its buttons. Deliberately
     quiet - no accent edge, no tint from the theme colour: it says the
     same sentence in every dialog every time, and a box that shouts
     gets read once and skipped for ever after. It earns its place by
     always being there, not by standing out. */
  .footnote {
    display: flex;
    align-items: center;
    gap: 9px;
    padding: 10px 26px;
    border-top: 1px solid var(--divider-color, #eceff1);
    background: var(--primary-background-color, #f5f5f5);
    color: var(--secondary-text-color, #78909c);
    font-size: 12.5px;
    line-height: 1.45;
  }
  .footnote[hidden] { display: none; }
  .footnote__icon { flex-shrink: 0; opacity: .7; }

  /* The one sentence of consequence a dialog opens with, above the
     itemised account. Not muted like .why: it is the answer to "what
     am I about to do", and it is read before anything else here. */
  .lead {
    margin: 0 0 14px;
    font-size: 14px;
    line-height: 1.5;
    color: var(--secondary-text-color, #727272);
  }

  /* The two dialogs the redesign shapes: narrower than the 900px the
     rest get, because everything in them is one column of prose and a
     diff - at 900px the sentences run too wide to scan. */
  dialog.confirm, dialog.replace {
    width: min(640px, 92vw);
    border-radius: 10px;
  }
  dialog.confirm > h2, dialog.replace > h2 {
    padding: 22px 26px 6px;
    font-size: 19px;
  }
  dialog.confirm > .body, dialog.replace > .body {
    padding: 0 26px 18px;
  }
  dialog.confirm > .confirm-footer, dialog.replace > .confirm-footer {
    padding: 16px 26px;
  }
  dialog.replace > .why {
    margin: 0 0 16px;
    padding: 0 26px;
  }
  .replace-choice {
    padding: 4px 16px 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .replace-option {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    border: 2px solid var(--divider-color, #e0e4e8);
    border-radius: 8px;
    cursor: pointer;
  }
  .replace-option:has(input:checked) {
    border-color: var(--primary-color, #03a9f4);
  }
  .replace-option .when {
    margin-left: auto;
    color: var(--secondary-text-color, #888);
    font-size: 13px;
  }
  /* The one colour in this panel that is NOT read from the theme, and
     the reason is contrast rather than taste: --warning-color is a
     signal colour, and Home Assistant's default for it is around
     #ffa600 - white on that measures about 2:1, well under what is
     readable, and the button carries white text because every filled
     button here does. The design's own tone sits near 5:1. A theme
     that sets a darker warning colour would read fine; one that sets a
     brighter one would not, and this button is the last step before a
     dashboard is overwritten. */
  button.act.replace-confirm {
    background: #b3541e;
  }

  /* Confirm dialog footer with conditional version name fields */
  .confirm-footer {
    display: grid;
    grid-template-columns: 1fr auto;
    align-items: center;
    padding: 12px 16px;
    gap: 12px 16px;
    border-top: 1px solid var(--divider-color, rgba(0, 0, 0, .08));
  }
  .confirm-footer .keep {
    display: contents;
    padding: 0;
  }
  .confirm-footer .keep[hidden] {
    display: none;
  }
  .confirm-footer .save-checkbox-label {
    grid-column: 1;
    grid-row: 1;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    cursor: pointer;
    font-size: 13.5px;
    font-weight: 500;
    user-select: none;
    margin: 0;
  }
  .confirm-footer .save-checkbox-label input[type="checkbox"] {
    margin: 0;
    cursor: pointer;
    accent-color: var(--primary-color, #03a9f4);
  }
  .confirm-footer .actions {
    grid-column: 2;
    grid-row: 1;
    display: flex;
    justify-content: flex-end;
    align-items: center;
    gap: 8px;
    padding: 0;
  }
  .confirm-footer .keepfields {
    grid-column: 1 / span 2;
    grid-row: 2;
  }
  .confirm-footer .keepfields[hidden] {
    display: none;
  }
  .confirm-footer .keepfields input.keeptitle {
    width: 100%;
    box-sizing: border-box;
    margin-bottom: 6px;
  }
  .confirm-footer .keepfields p {
    margin: 0;
  }
  @media (max-width: 600px) {
    .confirm-footer {
      display: flex;
      flex-direction: column;
      align-items: stretch;
      gap: 12px;
    }
    .confirm-footer .actions {
      justify-content: flex-end;
    }
  }
  .compare-check { margin-right: 8px; width: 16px; height: 16px; flex-shrink: 0; }
  /* The search list's own "Current state" row (_searchComparePin) -
     the only place this pick still needs a label of its own, since it
     has no "Right now" heading beside it saying so already. */
  .current-pick .change { background: var(--secondary-background-color, #eee); }
  /* The lock screen a running forget puts over everything. Centred in
     the viewport rather than in a layout, because at that moment there
     is no layout - see _renderLock. No backticks in here: one ends the
     template literal and takes the rest of the sheet with it. */
  .lock {
    display: flex;
    justify-content: center;
    padding: 16px;
    box-sizing: border-box;
  }
  /* Near the top, not in the middle of the viewport. Centred vertically
     it drifted with the window height: on a tall screen the wording sat
     far below where somebody looks after clicking, and the taller the
     monitor the further it fell. The top gap scales with the height
     instead - a tenth of it, never less than 32px so it does not touch
     the edge on a laptop, never more than 96px so it does not run away
     on a large display. */
  .lockbox {
    width: 100%;
    max-width: 34rem;
    margin-top: clamp(32px, 10vh, 96px);
    text-align: center;
  }
  .lockbox h2 {
    margin: 0 0 8px;
    font-size: clamp(19px, 1.2vw + 16px, 24px);
    font-weight: 500;
    color: var(--primary-text-color, #212121);
  }
  .lockbox .step {
    margin: 0 0 20px;
    font-variant-numeric: tabular-nums;
    color: var(--primary-color, #03a9f4);
  }
  .lockbox .muted { margin: 20px 0 0; font-size: 14px; line-height: 1.5; }
  .lockbox .doubt {
    margin: 16px 0 0;
    padding: 12px;
    border-radius: 8px;
    font-size: 14px;
    line-height: 1.5;
    background: var(--secondary-background-color, #f5f5f5);
  }
`;
