# User Guide

This guide covers everything you need to know about using **Dashboard History** from the Home Assistant panel.

---

## The Panel

Once installed, **Dashboard History** appears in the Home Assistant sidebar. Pick a dashboard from the left panel to see its history, newest first.

### Sidebar arrangement and hidden dashboards

The dashboard list reflects your personal sidebar, in your sidebar's order:
- An arrangement you dragged into place is personal to your user profile; Dashboard History honors that exact order.
- Dashboards that are hidden from the sidebar (either globally or for your user) are folded away at the bottom under **Not in the sidebar (N)**.
- A dashboard that holds changes no version carries yet shows an **orange count** (and stripe) in the list, so you can see which ones are worth a version without opening each. The **Not in the sidebar** group shows the sum for its dashboards. A dashboard whose newest state equals one of its versions counts as clean.
- If you rearrange your sidebar in another tab, click the **reload icon** in the top right to refresh the list.
- The built-in **Overview** does not appear in this list while it has no saved configuration. It is not recorded, and the [dashboard check](#dashboard-check) does not name it. See [Limitations & Boundaries](limitations.md#dashboards-that-never-appear).

### Dashboard check

Dashboard History tells the views of a dashboard apart by their URL path. A view without one is only known by its position, and two views with the same path cannot be told apart. You usually find that out only when an undo is refused. The dashboard check tells you earlier.

It reports two things:
- **A view has no URL path.** You may not be able to undo single changes later, such as an edited or deleted card. That happens once views are moved, added or deleted. A new dashboard with its first "Home" view often starts like this.
- **A view shares its URL path with an earlier view.** You cannot undo single changes to this dashboard.

Your dashboards work either way. The check never changes anything on its own.

**Where you see it** (in Simple and Advanced view):
- The **Dashboard check** button above the dashboard list, with the number of hints.
- A badge with the number next to each affected dashboard in the list. The **Not in the sidebar** group shows the sum of its dashboards.
- A line above the dashboard's history. Click it to see its hints, with **Set URL path…**, **Open in editor**, **Ignore** and **Show all dashboards**. With two or more hints there is also **Set all paths of this dashboard…**.
- One entry under **Settings → System → Repairs**. You can ignore it. It comes back when a dashboard gets more hints, and goes away once nothing is left.

The check runs when Home Assistant starts, after a dashboard is saved, created or deleted, and when you open the panel or the check.

**The page.** The check lists dashboards in your sidebar first, then those under **Not in the sidebar**. Each card shows the dashboard's key and, where Home Assistant can open it, **Open dashboard**. A card with hints also shows when the dashboard last changed, or since when it has been recorded without a change. To return to the history, click **Back to …** at the top. The browser's Back button does the same if you opened the check from the panel, but not if you came through **Learn more** or typed the address. The check has its own address, `/dashboard-history/check`; **Learn more** under Repairs leads there.

**Fixing:**
- **Set URL path…** opens the preview for one view. **Fix all** does the same for every dashboard that is not ignored. Its preview lists the dashboards in your sidebar first and marks the others **not in the sidebar**.
- Each view gets a suggested path, made from its title. You can change it. A path may hold letters without accents, digits, `-` and `_`, but must not be just a number or `hass-unused-entities`. No two views of a dashboard may end up with the same one.
- With several views in the list, you can untick the ones you want to leave as they are.
- **Technical details** shows the exact change. Nothing is written until you click **Save**.
- Before saving, Dashboard History records the current state. A dashboard that changed since the preview, or whose state cannot be recorded, is not written. The others still are, and a message says what was not saved.
- A dashboard whose preview shows an error, such as an invalid or duplicate path, is left out when saving.
- **Open in editor** takes you to the view in Home Assistant's editor, if you would rather set the path yourself. There, click the pencil next to the view's name and fill in **URL**.

**What a new path costs.** Read this before you fix an older dashboard:
- In a dashboard with several views, changes made **before** the new path can no longer be undone one by one. This also applies to views you did not touch, and to the fix itself. The preview warns you. Setting the whole dashboard back still works.
- In a dashboard with a single view, older changes can still be undone, until you add a second view.
- Giving a shared path its own name loses nothing: those changes could not be undone before either.
- When you compare with an older state, the view, or cards in it, may be listed as missing although they are still there. **Put back** would add a second copy.
- Changes made **after** the fix are safer than before. Once every view has its own path, moving or adding views no longer blocks their undo.
- Links you already have keep working, including links to a view by its number.

**Ignoring.** If you would rather leave a dashboard as it is, click **Ignore**. Its hints are no longer counted, **Fix all** skips it, and Repairs no longer names it. New hints for it stay quiet too. Ignoring applies to all admins. The top of the check says how many dashboards are ignored; click **Show** there to see them, and **Unignore** to bring one back.

**Not recorded.** The check also names dashboards that are not recorded, with the reason:
- It has no saved configuration. Recording starts with the next edit. (The built-in Overview is left out.)
- It is kept in a YAML file, which Dashboard History cannot write to.
- Its URL contains characters that are not allowed, such as `/`, and Home Assistant cannot open it. The URL cannot be changed, so delete the dashboard or create it again.

This is information, not a hint. You can ignore these entries too. If an ignored dashboard without a saved configuration gets one later, its hints are then shown as for any other dashboard.

A dashboard that cannot be read is listed under **Could not be read** instead.

### Current state indicators

At the top of the list sits the state your dashboard currently has. This mark is *worked out*, not assumed: if a dashboard was changed behind Home Assistant's back (a hand edit picked up on restart, for example), the newest recorded entry is not what you actually have, and then nothing at the top is marked at all.
- **Blue accent / ring:** The dashboard as it stands right now matches a recorded version.
- **Orange accent / ring:** The dashboard has unsaved or unversioned changes since the last version was tagged.
- If an older historical entry holds the exact same YAML content as today's state, it is explicitly marked with **same state as now** — which is what makes a history that went back and forth readable at all.

---

## Two Views

You can switch between two views using the segmented control in the top bar. Your choice is stored in your browser's local storage and remembered across sessions.

### Simple View

Simple view is designed for quick, everyday recovery (*"put it back to how it was on Tuesday"*):
- Shows only **named versions** (milestones), each forming a collapsible section.
- At the top, the **Right now** box shows where you stand:
  - If you are on a named version, it displays the version number, title, and date.
  - If changes were made since the last version, it displays **Undo / Go back to &lt;version&gt;** and **Save this as a version**.
  - Once the dashboard stands on a version, the box offers neither: to give the same state a second name, switch to the advanced view.
  - Clicking a version's **Back to this version** button opens the restore preview dialog.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/08-simple-mode-versions-dark.png">
  <img alt="Dashboard History Simple Mode" src="images/04-simple-mode-versions-light.png">
</picture>

### Advanced View

Advanced view exposes every single recorded change:
- Lists all saves in reverse chronological order, 25 at a time, with a **Load older changes** button.
- Version headers divide the changes into logical sections.
- Every row shows the automatic change summary (e.g. *"living-room: 1 removed"*), the timestamp, and the short commit hash.
- Click any row to expand its details and access the action bar.
- The **Right now** box carries **Save this as a version** while the dashboard has changed since the last version, and **Save this as another version** while it stands on one — the simple view only has the first. The second asks once whether you really want another name for the same state before the dialog opens. Neither appears, in either view, while the state the dashboard holds has not been recorded yet — after a recording failed — because a version can only name a recorded state. The box then says **not recorded** and offers **Record it now**, which writes that state into the history; if that fails too, the message names the line to look for in the Home Assistant log. As long as something is missing, Home Assistant also names the dashboard under **Settings → System → Repairs**, with what to check; that notice goes away by itself once the state is recorded. The next save, a restart, or **Undo** (going back records the current state first) catch up with it as well.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/05-history-overview-dark.png">
  <img alt="Dashboard History Advanced Mode" src="images/01-history-overview-light.png">
</picture>

---

## Searching History

A search box sits above the history list:
- In **Simple view**, searching filters the visible versions by title, number, or description.
- In **Advanced view**, searching filters the loaded changes. If no match is found among the loaded entries, a button appears offering **Search the whole history**. Clicking it queries the server to walk the entire recorded history across automatic summaries, your custom notes, and version metadata.

---

## Change Cards & The Action Bar

Clicking any change in the Advanced view expands it to reveal:

1. **Plain-language summary:** Describes what changed in human terms (e.g. *"In the view Living Room: tile: Ceiling Light was moved to Kitchen"*).
2. **Technical details:** A collapsible **Technical details** section (marked with a `</>` glyph) containing the exact unified YAML diff.
3. **The Action Bar:** A unified toolbar at the bottom of the expanded card with three core actions:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/06-diff-expanded-dark.png">
  <img alt="Expanded Change Card with Action Bar and Technical Details" src="images/02-diff-expanded-light.png">
</picture>

```
[ Undo this change ]  [ Version up to here ]  [ Replace the whole dashboard ]
```

### 1. Undo this change

Takes back that single save while leaving all subsequent changes untouched.
- **When it is available:** Offered only when the change can be *proven* exact: the card that was produced or altered must still exist in today's dashboard, byte for byte, and appear exactly once.
- **When it refuses:** If the card was modified again later, or if identical duplicate cards exist, the button is replaced by an explanatory message:
  > *This change cannot be taken back exactly: tile: Ceiling Light was changed again after this, so there is no exact version left to put back.*
- **Preview & confirmation:** Clicking the button shows a preview diff and the plain-language effect. The dashboard is not modified until you click the confirmation button.

### 2. Version up to here

Tags the exact state of the dashboard after this change as a named version.
- On a state that already carries a version, or equals one, the panel first asks once whether you want another name for it; the dialog below follows if you say yes.
- Opens a dialog offering three semantic versioning buttons: **Patch**, **Minor**, and **Major**.
- The version numbers are calculated automatically from the highest version that dashboard already possesses (e.g. bumping `v1.1.0` to `v1.1.1`, `v1.2.0`, or `v2.0.0`).
- Enter an optional title and description.
- Creating a version writes an annotated git tag; it does not alter dashboard contents and needs no preview or confirmation of its own.

### 3. Replace the whole dashboard

Replaces the current dashboard entirely with an earlier state:
- Opens a dedicated overlay offering a choice:
  - **(•) State before this change:** Restores the dashboard to the state right before this save took place.
  - **( ) State after this change:** Restores the dashboard to the state resulting from this save.
- Previews for both options are fetched in parallel so toggling between them is instantaneous.
- Includes a checkbox: **Save the state you are leaving as a version**. When checked, the state you are leaving is safely tagged with a version before the older state is written — ticked by default in Simple view, since a state with no name is, to that view, gone. The box is hidden when the state you are leaving already holds a version of its own.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/07-replace-dialog-dark.png">
  <img alt="Replace Dashboard Overlay" src="images/03-replace-dialog-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/07b-restore-dialog-checked-dark.png">
  <img alt="Replace Dashboard Overlay with the keep-as-version checkbox ticked" src="images/03b-restore-dialog-checked-light.png">
</picture>

---

## If Your Dashboard Uses Sections

Cards inside a section are handled exactly like cards in a view — deleted, edited, or dragged into another section, all recognised and recoverable with the same tools. The section itself is the weaker spot: Home Assistant's editor gives a section no identifier at all, so Dashboard History only knows one by its position in the row, cross-checked against its settings and neighbouring cards.

> **When a section cannot be recognised.** Home Assistant gives a section no identifier, so Dashboard History recognises one by its position, its settings and the cards around the one being restored. When that no longer fits — the sections were rearranged since — the card is not guessed into a section: it goes into the view's "Imported cards" area, visible in Home Assistant's edit mode, and the button says so with an asterisk. You drag it into place yourself. See [Limitations & Boundaries](limitations.md).

Setting the whole dashboard back to an earlier state always works for sections, exactly as for everything else — nothing is ever unrecoverable; what the narrow tools lose is precision, not content.

---

## Compare Mode & Putting Items Back

Compare Mode allows you to compare any two states in the dashboard's history and selectively restore missing cards.

### How to use Compare Mode:

1. In Advanced view, activate **Compare** mode.
2. Checkboxes appear next to each row and next to **Current state**, which sits directly in the **Right now** section's own header - reachable without expanding it.
3. Select **any two rows** to compare.
4. A comparison modal opens:
   - Differences are grouped by view.
   - For every card that existed in the older state but is missing in today's state, a **Put back** button is offered.
5. **Put back** is strictly additive: it inserts the missing item into today's dashboard at its original location without overwriting or modifying any other cards saved since then.

Every version also carries its own **compare icon (⇄)**, right next to the pencil and trash bin - hover over the version row to reveal it. It works independent of Compare mode: a direct shortcut to the same comparison against today's live state, without needing to scroll to a version buried behind older changes.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/08-compare-mode-dark.png">
  <img alt="Compare Mode Dialog" src="images/04-compare-mode-light.png">
</picture>

---

## Managing Versions

Versions are dashboard-scoped annotated git tags (e.g. `living-room/v1.2.0`). Because they belong to an individual dashboard, different dashboards can each have their own `v1.0.0`.

### Automatic versions

Two kinds of versions are created for you automatically:
- **`v1.0.0`:** A dashboard that has no version yet gets one when Home Assistant starts. It marks the oldest recorded state, so there is always an earlier state to go back to, and is titled with that state's date like a daily milestone.
- **Daily milestones:** If a dashboard contains unversioned changes from previous days, the next edit automatically generates a new version. This version captures the state immediately prior to the new changes and is tagged with the date of the last modification (e.g. `14 September 2026`). Days without changes receive no tag.

> [!TIP]
> You can toggle automatic daily versions on or off under **Settings → Devices & Services → Dashboard History → Configure**.

### Renaming a version

Hover over any version row or header to reveal the **pencil icon**:
- You can edit the **title** and **description** at any time.
- The **version number itself cannot be renamed** (it serves as the immutable ref name). See the [FAQ](../FAQ.md#why-cant-i-change-a-version-number-afterwards) for the rationale.

### Removing a version

Click the **trash bin icon** next to the pencil:
- Removing a version removes the tag and its title/description.
- **The underlying dashboard state is NOT deleted.** Every recorded state remains in the history and can be accessed in Advanced view.
- If you remove the highest version number, that number is freed for the next version you create.
- Removing one of the **automatic** versions (the initial baseline or a daily mark) doesn't necessarily make it go away for good: if a save right now would trigger the same automatic mark again, it comes back on its own. The confirmation dialog tells you when that applies.

---

## Adding Notes to Changes

Hover over any change row in Advanced view and click the **pencil icon**:
- Type your note and press Enter.
- Your note becomes the primary headline of that history entry, while the automatic summary remains visible underneath in muted text.
- Clearing the text removes the note.
- Notes are stored as Git notes and do not rewrite commit hashes.

---

## Renames, Icons, and Sidebar Visibility

A dashboard's title, icon, and sidebar setting live in Home Assistant's own registry rather than in the dashboard configuration, and Home Assistant fires no event when they change. Dashboard History picks them up the same way it notices a dashboard being created or deleted — through the sidebar-panel update — so a rename shows up in the history as *"renamed to '…'"*, and restoring an earlier state of a dashboard that still exists leaves its current name and icon alone. A deleted dashboard is recreated with the title and icon it had in the state you restore.

---

## Deleted Dashboards

When a dashboard is deleted in Home Assistant, Dashboard History detects the removal within about 10 seconds (via panel update events):
- The deleted dashboard is moved to a **Deleted (N)** section at the bottom of the panel sidebar.
- **Nothing is lost:** Its full history, cards, title, icon, and sidebar settings are preserved.
- Selecting the deleted dashboard displays a banner with **Bring it back**. Clicking it shows a preview; once you confirm, the dashboard is created again in Home Assistant with its last recorded content.

### Forgetting a dashboard for good

If you are certain you will never need a deleted dashboard again, the **Forget for good** button permanently purges its history.
- Prompts with a confirmation dialog showing the number of recorded states, their time range, and how many carry a note of yours.
- **This operation rewrites the internal git repository.**
- Live dashboards cannot be forgotten; a dashboard must be deleted in Home Assistant before its history can be purged.
