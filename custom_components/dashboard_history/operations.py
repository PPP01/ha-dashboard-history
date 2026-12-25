"""Every operation the integration offers, in one place.

The services and the panel are both thin skins over this module. The panel
is the layer most likely to break, and letting it grow logic of its own
would put the important part exactly there. So it gets none.

Nothing here writes without an explicit `confirm`; without it each
restoring operation answers with a preview and changes nothing.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from dulwich.errors import MissingCommitError

from .analyze import (
    RECORDED_BY_HAND,
    explain_change,
    explain_effect,
    find_removed,
    message_adds,
    plan_undo,
    same_config,
)
from . import versions as versioning
from .checkup import apply_paths, costs_undo, edit_url, find_hints, stamp
from .const import DOMAIN, EVENT_FORGET_PROGRESS
from .keys import is_absent, is_live
from .restore import apply_undo, park, parked_label, parks, reinsert
from .snapshot import (
    async_create_dashboard,
    async_get_all_meta,
    async_get_config,
    async_known_keys,
    async_save_config,
    async_save_if_unchanged,
    async_survey,
)
from .store import HistoryStore, StaleCursorError, Version, _FORGET_RACE_RETRIES
from .yaml_io import dump, load_state

_LOGGER = logging.getLogger(__name__)

# A write that would park cards or sections nobody was shown - the dashboard changed
# between preview and confirmation, or a service call did not allow it.
# A button without an asterisk must not park a card (decision 26).
_UNEXPECTED_PARKING = (
    "what this would place elsewhere (in \"Imported cards\", or as the last "
    "section of a view) no longer matches what was shown - either the "
    "dashboard changed since the preview, or parking was not allowed for "
    "this call - so nothing was written"
)

_NO_CONFIGURATION = "there is no dashboard here with a stored configuration"
_CHANGED_SINCE_PREVIEW = (
    "the dashboard changed since the preview, so nothing was written"
)


def _preview(old: dict, new: dict, name: str) -> tuple[str, dict, str]:
    """The diff, the plain words for it, and the text of `old`.

    All real work - two YAML dumps and a difflib pass, then a second
    card-matching run - and all of it belongs off the event loop, so it
    is paired here to cost one executor hop. The dump of `old` is handed
    back because `_keep_the_live_state` needs exactly that text, and
    dumping twelve hundred cards a second time is not free.
    """
    old_text, new_text = dump(old), dump(new)
    diff = "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"live/{name}",
            tofile=f"restored/{name}",
        )
    )
    return diff, _as_dict(explain_effect(old, new)), old_text


# Every operation below that reads a state, matches cards or renders a
# diff does so through one of these, in an executor. Found on 2026-09-03:
# only `async_undo_change` kept that work off the event loop; the other
# three parsed YAML and matched cards on it, and `async_history` dumped
# the live dashboard there. Measured at 78 ms per matching pass on twelve
# hundred cards, that is a stalled Home Assistant on every row expanded.


def _removed_since(text: str, current: dict) -> list:
    """What `text` held that `current` no longer does."""
    return find_removed(load_state(text), current)


def _reinsertion(text: str, current: dict, position: int, key: str) -> dict:
    """Everything `restore_deleted` works out, in one hop.

    Answers with an `error` key when there is nothing to put back or the
    place it belonged to is gone, and otherwise with the item, the
    restored configuration and its preview. One shape for both so the
    caller reads it once.
    """
    items = _removed_since(text, current)
    if not items:
        return {"error": "nothing is missing since that revision"}
    if not 0 <= position < len(items):
        return {"error": f"position {position} out of range (0..{len(items) - 1})"}
    item = items[position]
    parked = parks(current, item)
    try:
        restored = park(current, item) if parked else reinsert(current, item)
    except LookupError as err:
        # The place it belonged to is gone. Every other failure here
        # answers with a message rather than an exception; so does this.
        return {"error": str(err)}
    diff, explanation, live_text = _preview(current, restored, key)
    return {
        "item": item,
        "restored": restored,
        "diff": diff,
        "explanation": explanation,
        "live_text": live_text,
        "parked": [parked_label(item)] if parked else [],
    }


def _target_and_preview(text: str, current: dict, key: str) -> tuple:
    """The recorded state as a configuration, and the preview of going there."""
    target = load_state(text)
    return (target, *_preview(current, target, key))


def _plan_undo(before_text: str, text: str, current: dict):
    """The undo plan for the change from `before_text` to `text`.

    Answers with the parsed `before` as well: the caller compares the
    undone state against it, and parsing the same text twice for that
    was the one piece of double work left on this path.
    """
    before = load_state(before_text)
    return plan_undo(before, load_state(text), current), before


def _same_as_live(store: HistoryStore, key: str, revisions: list, live: dict) -> set:
    """Which of these revisions hold exactly the live configuration."""
    return store.matching_revisions(key, revisions, dump(live))


def _version_dict(version: Version) -> dict:
    """One version as plain data, with its marker read rather than shown.

    Every version that leaves as a *payload* goes through here, so the
    panel sees one shape - and so `automatic` cannot be present in one
    answer and missing from the next, which is the kind of difference a
    frontend quietly renders as False.

    Not quite every reader: `store.search` calls `read_description`
    straight, because it wants the words a person wrote and nothing
    else. That is the one exception, and it is named here because the
    stronger claim used to stand in its place - and under it `search`
    matched the marker itself for a while, so a search for `automatic`
    found every automatically marked change. Anything that hands a
    version to a caller belongs here; anything that only needs the
    words may read them itself.
    """
    description, automatic = versioning.read_description(version.description)
    return {
        "name": version.name,
        "revision": version.revision,
        "title": version.title,
        "description": description,
        "automatic": automatic,
        # Zero where the store has no time to give - a tag made by hand
        # on a repository somebody opened themselves. The panel leaves
        # the place empty then; the reason it is a number and not a
        # missing key is the paragraph above.
        "timestamp": version.timestamp,
        # Whether there are words here to rewrite at all. A lightweight
        # tag is the ref itself and carries no message, so renaming it
        # is refused - and the panel needs to know that before it offers
        # the button, not after. It used to infer it from an empty
        # title, which is a field a person is now allowed to rewrite:
        # a hand-made *annotated* tag with an empty first line read as
        # unrenameable, and the FAQ promises any version can be renamed.
        "annotated": version.annotated,
    }


def _marks_by_revision(versions: list) -> dict[str, list[dict]]:
    """Which versions sit on which state.

    Gathered here rather than in the panel: the panel would need a
    second call and a join, and a join is logic. Two versions on one
    commit is allowed, so this is a list.

    What a version does *not* carry here is how many changes it spans,
    and that is a decision rather than an omission. The simple mode
    would like to say "eleven changes in this version" instead of
    counting the window it happens to have loaded, and working that out
    at read time means walking the dashboard's whole history: measured
    on 2026-09-05 on a throwaway repository of 1002 commits over five
    dashboards, a `history` click costs 120 ms and one full walk of the
    201 that belong to this dashboard costs 468 ms - and the naive form,
    one walk per version, 5.0 s. The gap is other dashboards' commits,
    which dulwich filters out by path but still walks past, so it grows
    with the whole repository while `history` stays flat. If the count
    is ever wanted, it belongs written into the tag body at the moment
    the version is made (`async_create_version`), where it is one number
    against a walk that is happening anyway - not counted again on every
    click for the rest of the repository's life.
    """
    marks: dict[str, list[dict]] = {}
    for version in versions:
        marks.setdefault(version.revision, []).append(_version_dict(version))
    return marks


def _rendered(changes: list, marks: dict, same: set) -> list[dict]:
    """Recorded changes as the rows a panel draws.

    One shape for `history` and for `search`. They differ in which
    changes they hand back and in nothing else, and a row that carried
    different fields depending on how it was found would be a difference
    the panel has to know about - which is logic in the panel.
    """
    return [
        {
            "revision": c.revision,
            "timestamp": c.timestamp,
            "message": c.message,
            "description": c.description,
            # What this row can be compared against and undone towards.
            # Said rather than left to be worked out from the row below:
            # in a page the row below may not exist, and in a search
            # result it is not the predecessor at all.
            "previous": c.previous,
            # Whether this change also *added* something, worked out
            # from the wording by the module that writes the wording.
            # The panel needs it to know that offering a plain put-back
            # would be a trap - put one removed card back and the added
            # one stays - and it used to run a regular expression over
            # the message to find out. The design record forbids exactly
            # that (a panel that reads generated text is a panel with
            # logic in it), and it was wrong besides: a dashboard
            # renamed to `3 added` read as a trap.
            "adds": message_adds(c.message),
            "same_as_now": c.revision in same,
            "versions": marks.get(c.revision, []),
        }
        for c in changes
    ]


async def _keep_the_live_state(
    hass: HomeAssistant, store: HistoryStore, key: str, current: str | None
) -> str | None:
    """Record what is on the dashboard now, before it is overwritten.

    Answers with a note if the state could not be kept, and with None if
    it is safely in the history - it never refuses. The case that
    settles that is a full disk, where reading works and writing does
    not: refusing there would leave somebody unable to restore anything
    at the moment they want it most, in the name of a snapshot that
    could not have been written either way.

    Ordinarily there is nothing to do here. The recorder hears every
    save, and three hours of ordinary use on the test rig produced no
    gap at all - in which case the state is already the newest entry and
    this writes nothing. It exists for the times "ordinarily" does not
    hold: a save made while Home Assistant was starting, a storage file
    edited from outside, a recorder that failed once. Without it the
    state being replaced is gone, with nothing in the history to go back
    to - and going back is the whole point of the tool.

    Announced to nobody, deliberately. The panel reads
    EVENT_HISTORY_UPDATED as "your page is stale, read it again", and
    firing it here would send it to reload in the middle of the
    operation: a page built from a history whose newest entry is the
    state about to be replaced. That page looks right, which is worse
    than looking wrong.

    The result is *checked*, not assumed. `async_capture` swallows its
    own failures by design - nothing in it may raise into Home Assistant
    - so asking it whether it worked answers nothing. Asking the store
    whether the live state is now its newest entry answers exactly the
    question that matters, and stays right no matter how the recording
    failed.
    """
    if current is None:
        # No live configuration at all - the dashboard was never saved -
        # so there is nothing to keep and nothing the recorder could have
        # missed. Saying otherwise here would put a warning on the one
        # case that is already understood. `None`, not "empty": a saved
        # `{}` is a state like any other, and Home Assistant does store
        # one. Found by a second review on 2026-09-04.
        return None
    capture = hass.data.get(DOMAIN, {}).get("capture")
    if capture is not None:
        try:
            await capture.async_capture(
                key=key, reason="before restoring", announce=False
            )
        except Exception:  # noqa: BLE001 - a note, never a refusal
            _LOGGER.exception("Could not record %s before restoring it", key)
    try:
        # `current` is the live state as text, dumped once by `_preview`.
        if await hass.async_add_executor_job(store.read_at, key, "HEAD") == current:
            return None
    except Exception:  # noqa: BLE001 - the check itself must not refuse either
        # A repository that cannot be read is the same disappointment as
        # one that cannot be written, and the answer is the same: the
        # restore goes ahead, and the note says what is missing.
        _LOGGER.exception("Could not check whether %s was recorded", key)
    _LOGGER.warning(
        "The state of %s at the time of the restore is not in the history", key
    )
    return (
        "what was on the dashboard just before this could not be recorded, "
        "so the history does not hold it"
    )


def _refuse_unrecorded_state(lost: str | None, override: bool) -> dict | None:
    """The refusal Decision 23 asks for, or `None` to proceed with the write.

    `lost` is `_keep_the_live_state`'s report: `None` means the state
    just before this write is safely in the history, and nothing here
    applies - every other write in this module keeps going exactly as
    it always has. Anything else means it is not, and is about to be
    overwritten for good. Decision 23 reverses the 2026-09-03 ruling
    that let that write through anyway with only a note (GitHub issue
    #18): the note used to reach the panel only after the write, when
    the state it warned about no longer existed.

    `override` is that ruling's escape hatch, kept for the reason it
    was written for - a full disk refuses nothing either way, because
    the snapshot could not have been written regardless, and refusing
    there helps nobody at the moment a restore is wanted most. A caller
    that has already seen this refusal and asks again with
    `override=True` gets the write; `lost` is not read again once
    `override` is true; it already did its job by being reported once.

    The exact wording does not depend on `lost`'s own text on purpose:
    `_keep_the_live_state` already answers with the same one sentence
    for every failure it can have (a capture that raised, or a read
    that came back different), so there is no second cause to describe
    here that its own warning log line has not already named.
    """
    if lost is None or override:
        return None
    return {
        "applied": False,
        "error": (
            "what was on the dashboard just before this could not be "
            "recorded, so the write was refused - it would be lost for "
            "good otherwise. Pass override_unrecorded_state to write "
            "anyway despite that."
        ),
        "unrecorded_state": True,
    }


def _as_dict(explanation) -> dict:
    """An Explanation as plain data, for a service result or the panel."""
    return {
        "groups": [
            {
                "view": group.view,
                "entries": [
                    {
                        "kind": entry.kind,
                        "what": entry.what,
                        "label": entry.label,
                        "text": entry.text,
                        "details": list(entry.details),
                    }
                    for entry in group.entries
                ],
                "more": group.more,
                "scope": group.scope,
            }
            for group in explanation.groups
        ],
        "note": explanation.note,
    }


async def _state_at(
    hass: HomeAssistant, store: HistoryStore, key: str, revision: str
) -> tuple[str | None, str | None, str | None]:
    """The dashboard text at a revision, or a message saying why not.

    The two failures are told apart on purpose. "Unknown revision" is a
    statement about the input; "did not exist" is a statement about the
    dashboard's history. Reporting the second when the first is true sends
    people looking for a fault in their dashboard instead of in what they
    typed - and an abbreviated hash, which is what `git log --oneline`
    prints, used to land exactly there.
    """
    full = await hass.async_add_executor_job(store.resolve, revision)
    if full is None:
        return None, None, f"unknown revision: {revision}"
    text = await hass.async_add_executor_job(store.read_at, key, full)
    if text is None:
        return full, None, f"{key} did not exist at {full[:10]}"
    return full, text, None


async def async_dashboards(hass: HomeAssistant, store: HistoryStore) -> dict:
    """Every dashboard the panel can offer, live ones and deleted ones.

    A deleted dashboard is listed too, and marked as such. That is not a
    courtesy: it is the one somebody opens this tool to find. Each entry
    reports how many changes it holds since the newest version
    (`unversioned`), or 0 where its state is the same as a version's, and
    when it was last recorded (`last_change`, Unix seconds, None where that
    is not known). `never_changed` says that this one recording is the only
    one, so its time is when recording began.
    """
    # One call for the names, counts and times: several would leave a gap for a
    # `forget` to run through (decision 24). Not part of `survey` alone,
    # which is cached by HEAD while a version does not move HEAD.
    found, unversioned, last_changes = await hass.async_add_executor_job(
        store.dashboard_listing
    )
    known = await async_known_keys(hass)
    meta = await async_get_all_meta(hass)

    dashboards = []
    for key in found.names:
        exists = is_live(key, found.live, known)
        info = meta.get(key)
        if info is None:
            # Gone, or live without a registry entry (the default
            # dashboard): Home Assistant can say nothing about it, and
            # its own last recorded name beats the bare key.
            info = load_state(found.last_meta.get(key))
        last = last_changes.get(key)
        dashboards.append(
            {
                "key": key,
                "title": info.get("title") or key,
                "icon": info.get("icon"),
                "exists": exists,
                # Changes no version carries. A dashboard that is gone has
                # nothing left to put a version on, and the panel marks
                # only live ones.
                "unversioned": unversioned.get(key, 0) if exists else 0,
                "last_change": last.time if last else None,
                "never_changed": bool(last and last.first),
            }
        )
    return {"dashboards": dashboards}


async def async_status(hass: HomeAssistant, store: HistoryStore) -> dict:
    """Whether the store is still warming up, for the panel to say so.

    Answered on the event loop and not in an executor: the question is
    asked while the executor is busy building what it is about.
    """
    return {"warming_up": store.index_warming()}


def _changes_and_generation(
    store: HistoryStore,
    key: str,
    limit: int,
    before: str | None,
    before_generation: int | None,
) -> tuple[list, int]:
    """`list_changes` and `forget_generation`, read from one executor hop.

    Deliberately not two independent jobs under the same
    `asyncio.gather` `list_versions` already runs alongside this one:
    two independent jobs can land on two different threads with no
    ordering between them at all, and a `forget` completing entirely
    in that gap could pair a still-valid cursor with a generation
    number from a `forget` that had not touched it yet - only for that
    same `forget` to be the one that later prunes it, leaving a
    cursor whose remembered generation is already too high to ever
    catch it as stale. Reading both here, sequentially, in one thread,
    does not eliminate that window on its own - nothing this side of
    `_retrying_a_forget_race` below does - but narrows it from
    "however long the executor takes to schedule a second job" to two
    adjacent Python statements, and that retry still catches a
    `forget` spanning even this narrower gap, the same way it already
    catches one spanning `async_search`'s own two calls. See issue
    #26 and the review that found the wider version of this gap.
    """
    changes = store.list_changes(key, limit, before, before_generation)
    return changes, store.forget_generation()


async def async_history(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    limit: int = 50,
    before: str | None = None,
    before_generation: int | None = None,
) -> dict:
    """The recorded states of one dashboard, newest first.

    Each entry says whether it holds exactly what the dashboard holds now
    (`same_as_now`). That is worked out rather than assumed, and the
    difference matters: normally the newest entry *is* the current state,
    but after a change made at Home Assistant's back - a restored backup, a
    hand-edited storage file - it is not, and will not be until the next
    start. A panel that simply crowned the top entry would be wrong exactly
    when being right matters.

    It also answers the question a repetitive history raises. Moving a card
    up and down leaves several entries with byte-identical content and, since
    the messages are generated, identical wording: seven reading "2 moved",
    every second one the state in front of you.

    Each entry also names the versions that sit on it, if any. The panel
    builds its sections from that, so it never has to join two calls
    together - a join in the panel is logic in the panel.

    It also says what day it is here, spelled the way an automatic
    version spells it. The dialog in front of a restore offers to keep
    the state being replaced and fills the title in with today's date;
    computed in the browser that is the *browser's* today, and near
    midnight from a laptop in another time zone it is a different day
    from the one this installation would have written. Two names for one
    day in a list that shows nothing but names is precisely the
    confusion the simple mode cannot survive.

    Carried here rather than anywhere else because the panel already has
    this answer in its hand at the moment it needs the string: the
    restore dialog is opened from a history row. `next_versions` is the
    other candidate and would be fresher still, but the keep block of
    the restore dialog does not call it - it needs no numbering, only a
    title. And `history` is re-read whenever the dashboard changes or is
    switched, so the string cannot age past a panel nobody is touching.

    Every answer also carries `generation` - read together with `changes`
    in `_changes_and_generation`, not as an independent job, and the
    whole combined read retried as one sequence (`_retrying_a_forget_
    race`, decision 24) alongside `list_versions` - so a caller paging
    further can hand `generation` back as `before_generation` on its
    next request. If `before` names a commit a `forget` has since
    rewritten past, and `before_generation` proves it (older than the
    generation right now), this restarts from the newest page instead
    of raising - `restarted` says so, so the caller can replace what it
    is showing rather than append to it. See issue #26.
    """

    async def attempt() -> tuple[list, dict]:
        (changes, generation), versions = await asyncio.gather(
            hass.async_add_executor_job(
                _changes_and_generation,
                store,
                key,
                limit + 1,
                before,
                before_generation,
            ),
            hass.async_add_executor_job(store.list_versions, key),
        )
        return changes, {"versions": versions, "generation": generation}

    try:
        # One more than asked for: its presence answers "is there anything
        # older?", and it costs one commit rather than a second query.
        changes, extra = await _retrying_a_forget_race(hass, store, attempt)
    except StaleCursorError:
        restarted = await async_history(hass, store, key, limit)
        restarted["restarted"] = True
        return restarted
    versions = extra["versions"]
    generation = extra["generation"]
    more = len(changes) > limit
    changes = changes[:limit]
    marks = _marks_by_revision(versions)
    live = await async_get_config(hass, key)
    same: set[str] = set()
    if live is not None:
        # Changes *and* versions in one pass: the comparison is by blob
        # id, and a second call would open the same repository again.
        # The versions join in because the badge would otherwise depend
        # on how far somebody has paged - the finding this project is for.
        wanted = [c.revision for c in changes] + [v.revision for v in versions]
        if wanted:
            same = await hass.async_add_executor_job(
                _same_as_live, store, key, wanted, live
            )
    rendered = _rendered(changes, marks, same)
    matching_versions = [
        _version_dict(v)
        for v in versioning.by_number(key, versions)
        if v.revision in same
    ]
    return {
        "changes": rendered,
        # The cursor for the next page: the oldest change handed out.
        # None means there is nothing older - the panel then leaves the
        # button out rather than fetching an empty page.
        "next_cursor": rendered[-1]["revision"] if more and rendered else None,
        "generation": generation,
        # Only ever true on the branch above, which returns early - a
        # plain field rather than an absent key, so a caller can check
        # it without a second `"restarted" in result`.
        "restarted": False,
        "matching_versions": matching_versions,
        # The live state is known and the newest entry does not hold it:
        # a recording failed and nothing has caught up yet. Said here
        # rather than read off `same_as_now` in the panel, because that
        # is false as well wherever the live state cannot be read - a
        # deleted dashboard, a configuration Home Assistant will not
        # hand out - and nothing is missing there. Only on the first
        # page, the one whose top row is the newest entry.
        "unrecorded": bool(
            before is None
            and live is not None
            and rendered
            and not rendered[0]["same_as_now"]
        ),
        # The installation's own today, not the browser's. Read at the
        # moment of answering and through the same function the
        # automatic versions use, so a title somebody accepts unchanged
        # is spelled exactly like the ones already in the list.
        "today": versioning.day_title(
            int(dt_util.utcnow().timestamp()), dt_util.DEFAULT_TIME_ZONE
        ),
    }


async def async_record_now(
    hass: HomeAssistant, store: HistoryStore, key: str
) -> dict:
    """Record what one dashboard holds right now, where the history lacks it.

    The repair for `unrecorded` in `async_history`: a recording that
    failed and has not been caught up with yet by a save, a restart or a
    reconcile. The same capture a restore runs first in
    `_keep_the_live_state`, asked for by hand.

    No `confirm`. It writes an entry into the history, not a dashboard -
    the recorder does exactly this on every save without asking - and
    the entry it writes is the state on the screen (decision 7).

    `recorded` is checked, not assumed, for the reason
    `_keep_the_live_state` gives: `async_capture` swallows its own
    failures by design, so only asking the store whether its newest
    entry now holds the live state answers the question. False where it
    does not - the cause is in the log - and where there is no live state
    to record at all.

    The live state is read *after* the capture, not before it. A save
    landing in between is recorded by the capture, and compared against
    what was read first it came back as a failure that sent somebody to
    the log for nothing (review of 2026-10-02).
    """
    capture = hass.data.get(DOMAIN, {}).get("capture")
    if capture is not None:
        try:
            await capture.async_capture(key=key, reason=RECORDED_BY_HAND)
        except Exception:  # noqa: BLE001 - answered below, never raised
            # Worded so the panel's pointer ("Could not record dashboard
            # <key>") finds this line too, not only capture.py's own.
            _LOGGER.exception("Could not record dashboard %s by hand", key)
    live = await async_get_config(hass, key)
    if live is None:
        return {"recorded": False}
    newest = await hass.async_add_executor_job(store.list_changes, key, 1)
    if not newest:
        return {"recorded": False}
    same = await hass.async_add_executor_job(
        _same_as_live, store, key, [newest[0].revision], live
    )
    return {"recorded": newest[0].revision in same}


async def _retrying_a_forget_race(
    hass: HomeAssistant,
    store: HistoryStore,
    attempt: Callable[[], Awaitable[tuple[list, dict]]],
) -> tuple[list, dict]:
    """The async twin of `HistoryStore._retrying_a_forget_race`.

    Cannot reuse that one directly: each attempt here is a sequence of
    awaited executor jobs, not one synchronous call, so the retry has
    to live on this side of the sync/async boundary. Same budget, same
    two signals, same reasoning - see decision 24.

    A result is trusted - whether `attempt()` raised or returned
    normally - only if, checked right after, HEAD reads the same as it
    did when this attempt began *and* `store.forget_in_progress()` is
    false. Checking only on failure would miss a `forget` that
    completes entirely between the two separate executor jobs inside
    `attempt()` - `list_versions` then `search_changes`, across a
    guaranteed `await` point - neither individually raises, so nothing
    would trigger a retry, yet the result mixes two generations. The
    checkpoint check catches what HEAD alone cannot: a call starting
    after HEAD already moved but before notes/tags catch up sees a
    HEAD that never moves again during its own execution at all.

    The last attempt is checked exactly the same way as every other -
    an `attempt()` that raises there propagates like it always did,
    but one that returns normally still has to pass the same trust
    check before this hands it back, matching
    `HistoryStore._retrying_a_forget_race`. Skipping that check on the
    last attempt would leave the one attempt with no more retries left
    to fall back on unvalidated. A concurrent `forget` that keeps
    racing every single attempt, including the last, is rare enough to
    raise on rather than design a quiet fallback for.
    """

    async def current_head() -> object:
        try:
            return await hass.async_add_executor_job(store.resolve, "HEAD")
        except (KeyError, MissingCommitError):
            return object()

    head = await current_head()
    for _ in range(_FORGET_RACE_RETRIES - 1):
        try:
            found = await attempt()
        except (KeyError, MissingCommitError):
            moved = await current_head()
            unsettled = await hass.async_add_executor_job(store.forget_in_progress)
            if moved == head and not unsettled:
                raise
            head = moved
            continue
        moved = await current_head()
        unsettled = await hass.async_add_executor_job(store.forget_in_progress)
        if moved == head and not unsettled:
            return found
        head = moved
    found = await attempt()
    moved = await current_head()
    unsettled = await hass.async_add_executor_job(store.forget_in_progress)
    if moved == head and not unsettled:
        return found
    raise RuntimeError(
        "a concurrent forget kept racing this search past all "
        f"{_FORGET_RACE_RETRIES} attempts"
    )


async def async_search(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    text: str,
    limit: int = 50,
) -> dict:
    """Recorded changes of one dashboard whose words hold `text`.

    Answers in the same shape as `history`, minus the cursor: a search
    result is not a page, and offering to page through one would invite
    a second search with a different answer. `more` says the limit was
    reached, so the panel can say "the first fifty" rather than "fifty".

    The longest read this integration has - the whole history - so it is
    a command of its own rather than a flag on `history`. That keeps the
    ordinary path, which the panel walks on every click, off it.

    One tag scan, not two, and that is why this does not gather the way
    `history` does. The search matches a version's title, its description
    and its number, so it wants exactly the list this wants to say which
    versions sit on the rows it hands back - and run side by side, the
    two read every tag of the dashboard twice for one answer. Read once
    here and handed down, the second scan is gone; what is left is one
    executor hop after another instead of two at once, and the walk was
    always the expensive half of the pair.

    Retried as one whole sequence - `list_versions`, `search_changes`,
    and this function's own `marks` - if a concurrent `forget` races it
    (decision 24). `store.search_changes` cannot safely retry on its
    own here: it does not own the `versions` list this function hands
    it, and this function's own `marks` is built from that same list
    outside `search_changes`'s reach. A rebuild inside `search_changes`
    alone would come back with new shas while `marks` still named the
    old ones, and every version match would fail with nothing to say
    why - so `search_changes` propagates instead, and this function
    retries everything together, re-reading `versions` fresh on every
    attempt.
    """

    async def attempt() -> tuple[list, dict]:
        versions = await hass.async_add_executor_job(store.list_versions, key)
        changes = await hass.async_add_executor_job(
            store.search_changes, key, text, limit + 1, versions
        )
        return changes, _marks_by_revision(versions)

    changes, marks = await _retrying_a_forget_race(hass, store, attempt)
    more = len(changes) > limit
    changes = changes[:limit]
    live = await async_get_config(hass, key)
    same: set[str] = set()
    if live is not None and changes:
        same = await hass.async_add_executor_job(
            _same_as_live, store, key, [c.revision for c in changes], live
        )
    return {"changes": _rendered(changes, marks, same), "more": more}


async def async_deleted_since(
    hass: HomeAssistant, store: HistoryStore, key: str, revision: str
) -> dict:
    """What was present at a revision and is gone now."""
    _, text, error = await _state_at(hass, store, key, revision)
    if error is not None:
        return {"items": [], "error": error}
    current = await async_get_config(hass, key) or {}
    items = await hass.async_add_executor_job(_removed_since, text, current)
    return {
        "items": [
            {
                "position": position,
                "kind": item.kind,
                "label": item.label,
                "view": item.view_path,
                "view_title": item.view_title,
            }
            for position, item in enumerate(items)
        ]
    }


async def async_restore_deleted(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    revision: str,
    position: int,
    confirm: bool = False,
    override_unrecorded_state: bool = False,
    expected_parked: list[str] | None = None,
) -> dict:
    """Put one disappeared card or view back."""
    _, text, error = await _state_at(hass, store, key, revision)
    if error is not None:
        return {"applied": False, "error": error}
    live = await async_get_config(hass, key)
    plan = await hass.async_add_executor_job(_reinsertion, text, live or {}, position, key)
    if "error" in plan:
        return {"applied": False, "error": plan["error"]}
    diff, explanation = plan["diff"], plan["explanation"]
    if not confirm:
        return {
            "applied": False,
            "preview": diff,
            "explanation": explanation,
            "parked": plan["parked"],
        }
    if expected_parked is not None and plan["parked"] != list(expected_parked):
        return {"applied": False, "error": _UNEXPECTED_PARKING}
    lost = await _keep_the_live_state(
        hass, store, key, plan["live_text"] if live is not None else None
    )
    refusal = _refuse_unrecorded_state(lost, override_unrecorded_state)
    if refusal is not None:
        return refusal
    await async_save_config(hass, key, plan["restored"])
    result = {
        "applied": True,
        "preview": diff,
        "explanation": explanation,
        "restored": plan["item"].label,
        "parked": plan["parked"],
    }
    if lost:
        result["note"] = lost
    return result


async def _async_keep_as_version(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    wanted: dict,
    gap: str | None,
) -> dict:
    """Mark the state that is about to be replaced, if it can be marked.

    Called after `_keep_the_live_state` and before the write, and that
    is the whole reason it exists here rather than in a caller: only
    between those two is the newest recorded state of this dashboard the
    one that is on the screen. A panel marking it beforehand would tag
    whatever was newest *then*, which after a save the recorder missed
    is the state before it - a tag that points somewhere else and looks
    perfectly right ever after.

    `gap` is what `_keep_the_live_state` reported. When it says
    something, the live state is not in the history at all, so there is
    nothing here that could be marked truthfully. Answered rather than
    raised: the restore itself goes ahead, for the same reason
    `_keep_the_live_state` never refuses either.
    """
    if gap is not None:
        return {"created": None, "error": gap}
    return await async_create_version(
        hass,
        store,
        key,
        level=wanted.get("level") or "patch",
        title=wanted.get("title") or "",
        description=wanted.get("description") or "",
    )


async def async_restore_state(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    revision: str,
    confirm: bool = False,
    keep_as_version: dict | None = None,
    override_unrecorded_state: bool = False,
) -> dict:
    """Set a dashboard back to an earlier state, creating it if it is gone.

    `keep_as_version` marks the state being replaced, so that going back
    is not a one-way door. Why it is answered here and not by whoever
    asked for the restore is argued in `_async_keep_as_version`.
    """
    full, text, error = await _state_at(hass, store, key, revision)
    if error is not None:
        return {"applied": False, "error": error}
    # A dashboard that is gone entirely is restored, not refused. It is the
    # heaviest loss this tool can witness; refusing exactly there while
    # offering everything for a single card made no sense.
    known = await async_known_keys(hass)
    missing = is_absent(key, known)
    live = None if missing else await async_get_config(hass, key)
    target, diff, explanation, live_text = await hass.async_add_executor_job(
        _target_and_preview, text, live or {}, key
    )
    if not diff and not missing:
        return {"applied": False, "preview": "", "note": "already identical"}
    if not confirm:
        return {
            "applied": False,
            "preview": diff,
            "explanation": explanation,
            "creates_dashboard": missing,
        }

    created = False
    note: str | None = None
    if missing:
        meta_text = await hass.async_add_executor_job(store.read_meta_at, key, full)
        if meta_text is None:
            # Nothing recorded at that exact point; the last name it had is
            # still much better than falling back to the bare key. The same
            # answer the panel lists it under.
            found = await hass.async_add_executor_job(store.survey)
            meta_text = found.last_meta.get(key)
        meta = load_state(meta_text)
        try:
            note = await async_create_dashboard(hass, key, meta)
        except HomeAssistantError as err:
            # Recreating needs Home Assistant's own dashboard collection,
            # and it refuses rather than write something that only looks
            # like a dashboard. That is an answer, not a crash: the message
            # says what a person can do instead.
            return {"applied": False, "error": str(err)}
        created = True
    else:
        # Only when there is a live state to keep. A dashboard that is
        # gone has none, and asking for one would record its absence a
        # second time.
        note = await _keep_the_live_state(
            hass, store, key, live_text if live is not None else None
        )
        refusal = _refuse_unrecorded_state(note, override_unrecorded_state)
        if refusal is not None:
            return refusal
    kept = None
    if keep_as_version is not None:
        kept = await _async_keep_as_version(
            hass,
            store,
            key,
            keep_as_version,
            # A dashboard that is gone has no live state at all, so there
            # is nothing to keep and nothing to mark. Said in the answer
            # rather than silently skipped: somebody asked for a version.
            "the dashboard was gone, so there was no state to mark"
            if missing
            else note,
        )
    await async_save_config(hass, key, target)
    result = {
        "applied": True,
        "preview": diff,
        "explanation": explanation,
        "created": created,
    }
    if note:
        result["note"] = note
    if kept is not None:
        result["kept_as_version"] = kept
    return result


def _undo_state_checks(result: dict, current: dict, before_state: dict) -> tuple[bool, bool]:
    """Whether the undo is already sitting at `current`, and separately,
    whether it lands on `before_state` - the two `same_config` questions
    `async_undo_change` asks, run together in the one executor job.
    """
    return same_config(result, current), same_config(result, before_state)


async def async_undo_change(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    revision: str,
    confirm: bool = False,
    preview: bool = False,
    override_unrecorded_state: bool = False,
    expected_parked: list[str] | None = None,
) -> dict:
    """Take one change back and keep everything since - if that is exact.

    The difference to `restore_state` is reach, not degree: this writes
    only the cards the change touched, that one replaces the dashboard.
    It is offered only where the plan can prove itself, and the proof is
    remade here on every call - including the confirming one. Somebody
    can save between seeing the preview and pressing the button, and
    writing a preview computed before that would throw their work away
    with a proof that was true a minute ago.

    `preview` decides whether the diff and the plain-language
    explanation are computed at all. The row that asks this on every
    expansion - `_expand` in the panel, not a click on "Undo this
    change" - only ever reads `available`, `reason`,
    `equals_state_before` and `parked`, and leaves `preview` at its
    default of `False`. Building the other two means two YAML dumps of a
    state that can run into the thousands of cards, and issue #5
    measured that at 613 ms against 118 ms without them on a dashboard
    the size of "Standard" - cost every row expansion paid for a dialog
    that may never open. Only the confirmation dialog sets
    `preview: True`, on the one call it makes before the write.

    `confirm` needs the live state dumped regardless of `preview`:
    `_keep_the_live_state` below wants that text to snapshot what is
    about to be overwritten, whether or not this same call is also
    asked to show a diff. The dialog's second call sets `confirm: True`
    and leaves `preview` at its default - it already showed the diff on
    the call before this one, and showing it twice would cost the same
    two dumps again for a screen already drawn.

    `parked` names what this undo can only make available elsewhere,
    not put back into its exact place: cards in the view's "Imported
    cards" (decision 26), a removed section as the last section of its
    view (GitHub #39). It is part of the cheap answer on purpose: the row asks on
    every expansion, and the asterisk on its button has to be right
    there already. `expected_parked` is what the dialog showed; a
    confirming call whose fresh plan parks differently writes nothing,
    because a button without an asterisk must not park a card. None
    means "not compared" and is only for callers that decided that for
    themselves - the service passes [] unless told `allow_parking`.
    """
    full, text, error = await _state_at(hass, store, key, revision)
    if error is not None:
        return {"available": False, "reason": error}

    before = await hass.async_add_executor_job(store.previous_change, key, full)
    if before is None:
        return {
            "available": False,
            "reason": "this is the first recorded state, so there is nothing "
            "before it to go back to",
        }
    _, before_text, error = await _state_at(hass, store, key, before)
    if error is not None:
        return {"available": False, "reason": error}

    known = await async_known_keys(hass)
    if is_absent(key, known):
        # Nothing to undo *into*. Bringing the whole dashboard back is a
        # different operation, and `restore_state` already offers it.
        return {"available": False, "reason": f"{key} does not exist right now"}

    live = await async_get_config(hass, key)
    current = live or {}
    plan, before_state = await hass.async_add_executor_job(
        _plan_undo, before_text, text, current
    )
    if plan.blocked is not None:
        return {"available": False, "reason": plan.blocked}
    try:
        result = await hass.async_add_executor_job(apply_undo, current, plan)
    except LookupError as err:
        return {"available": False, "reason": str(err)}

    # One executor hop for both `same_config` checks: `equals` is wanted
    # whenever `already_done` says no, which is the ordinary case, so
    # computing them apart would cost a second thread-pool round trip on
    # the row every expansion pays for.
    already_done, equals = await hass.async_add_executor_job(
        _undo_state_checks, result, current, before_state
    )
    if already_done:
        # What an empty diff used to stand for - `if not diff` - without
        # dumping either side to find out. Not a general equivalence:
        # Python dict equality does not see key order, `dump()` does,
        # so two equal objects built independently can render as
        # different text - test_yaml_io.py proves that gap rather than
        # papering over it. It does not open here, because `result`
        # never *is* built independently of `current`: `apply_undo`
        # either applies no step at all, in which case `result` is a
        # plain `copy.deepcopy(current)` and the two dump identically
        # by construction, or every step moves a whole card or view
        # verbatim, or writes one setting's value back, which may give
        # back a key `current` lacked but never reorders what `current`
        # has - never merges or rebuilds one - so nothing gets a key
        # order `current` did not already give it. See
        # test_restore.py for the case checked directly against
        # `apply_undo`.
        return {"available": False, "reason": "this change is already taken back"}

    parked = list(plan.parked)
    if confirm and expected_parked is not None and parked != list(expected_parked):
        return {"available": False, "reason": _UNEXPECTED_PARKING}

    answer = {
        "available": True,
        "applied": False,
        # Lets the panel drop the coarse "back to the state before this
        # change" button where it would write exactly the same thing.
        # Worked out here because it is a comparison, and a comparison in
        # the panel is logic in the panel.
        "equals_state_before": equals,
        "parked": parked,
    }

    # In an executor, and not out of habit: since the row itself asks for
    # this on every expansion of a change, running it on the event loop
    # would stall Home Assistant for as long as a dashboard with a few
    # hundred cards takes to dump twice and diff - which is exactly what
    # ran here unconditionally until issue #5's second half. `preview`
    # keeps that cost for the one caller that shows it; `confirm` alone
    # still needs the live text below, one dump rather than the pair.
    live_text = None
    if preview:
        diff, explanation, live_text = await hass.async_add_executor_job(
            _preview, current, result, key
        )
        answer["preview"] = diff
        answer["explanation"] = explanation
    elif confirm:
        live_text = await hass.async_add_executor_job(dump, current)

    if not confirm:
        return answer
    # The state about to be overwritten, kept first - the same net the
    # other two writing operations got. It answers with a note rather
    # than a refusal: somebody who cannot be given a snapshot still gets
    # their undo, and is told.
    lost = await _keep_the_live_state(
        hass, store, key, live_text if live is not None else None
    )
    refusal = _refuse_unrecorded_state(lost, override_unrecorded_state)
    if refusal is not None:
        return {**answer, **refusal}
    await async_save_config(hass, key, result)
    answer["applied"] = True
    if lost:
        answer["note"] = lost
    return answer


async def async_next_versions(
    hass: HomeAssistant, store: HistoryStore, key: str
) -> dict:
    """The three names the three buttons carry, and the current one.

    A read, so it needs no `confirm`. The panel must not work these out
    itself: the numbering is the one calculation here that can be quietly
    wrong, and it belongs where pytest reaches it.
    """
    found = await hass.async_add_executor_job(store.list_versions, key)
    return {"candidates": versioning.candidates(key, [v.name for v in found])}


async def async_create_version(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    level: str = "patch",
    title: str = "",
    description: str = "",
    revision: str | None = None,
) -> dict:
    """Mark a recorded state of one dashboard as a version.

    No `confirm`, for the same reason `describe` has none: this writes a
    tag, not a dashboard. Nothing anybody can see changes, and removing
    the tag would undo it.

    A version marks a state somebody can come back to, so it is refused
    where there is no state: at a deletion commit the dashboard's file has
    left the tree, and `restore_state` on it can only answer "did not
    exist at". That commit is the topmost row of every deleted dashboard
    and the one the fallback below lands on - which made the case the
    design record calls the most worthwhile one, a version on a dashboard
    that is gone, the only one that could not be returned to. Refused here
    rather than in the panel, so the service is fenced by the same line.
    """
    if level not in versioning.LEVELS:
        return {"created": None, "error": f"unknown level: {level}"}
    if not title.strip():
        # A version is a name for a state, so one without a name is not
        # a version - it is a row somebody cannot pick out of a list
        # again, and leaving a field blank is not a way of saying
        # anything. (It used to end "and this integration has nothing
        # that deletes a tag"; since decision 18 it has, and the fence
        # stands on its own reason instead.)
        # `const.KEEP_AS_VERSION` deliberately shapes without judging,
        # and `vol.Required("title"): str` accepts the empty string, so
        # the judgement belongs here - at the fence both ways in pass
        # through, the service and the button alike. Not filled in for:
        # the panel already falls back on the day's own date before it
        # asks, so anything arriving here empty is a caller's mistake,
        # and answering it is worth more than guessing at a name.
        return {"created": None, "error": "a version needs a title"}
    if not revision:
        # Emphatically not HEAD, which is what the store would fall back
        # to. One repository holds every dashboard, so HEAD is whichever
        # dashboard was saved last. Measured: marking `heizung` without a
        # revision just after `solar` was saved tags solar's commit - and
        # the version then never shows up in heizung's history at all,
        # because list_changes walks only the paths that dashboard
        # touched. Wrong, invisible, and impossible to notice later.
        newest = await hass.async_add_executor_job(store.list_changes, key, 1)
        if not newest:
            return {"created": None, "error": f"no recorded state for {key}"}
        revision = newest[0].revision
        # "The most recent one" is meant as the state the dashboard is in,
        # and after a recording failed the newest entry is not that state:
        # a version made here named one the dashboard had already left.
        # Refused rather than recorded first, because the gap is the
        # unusual case and `record_now` is its repair; an explicit
        # revision is unaffected - an older state is a legitimate choice.
        # Where the live state cannot be read at all, nothing says the
        # newest entry is stale, and it stays the answer it always was.
        live = await async_get_config(hass, key)
        if live is not None and revision not in await hass.async_add_executor_job(
            _same_as_live, store, key, [revision], live
        ):
            return {
                "created": None,
                "error": (
                    "the state the dashboard holds right now is not recorded "
                    "yet, so it cannot be named; record it first, or name a "
                    "revision"
                ),
            }
    # Both ways in end here, so the fence holds for the button and for the
    # service alike. The same separation `_state_at` makes: an unknown
    # revision is a statement about the input, an absent state one about
    # the dashboard's own history.
    full, _, error = await _state_at(hass, store, key, revision)
    if error is not None:
        return {"created": None, "error": error}
    revision = full
    found = await hass.async_add_executor_job(store.list_versions, key)
    name = versioning.candidates(key, [v.name for v in found])[level]
    try:
        await hass.async_add_executor_job(
            store.create_version, name, title, description, revision
        )
    except ValueError as err:
        # A name the store refuses: one git cannot hold beside the others,
        # or one git cannot accept at all - `store.py` turns dulwich's
        # RefFormatError into this same ValueError, so both arrive here.
        # It is an answer, not a crash: the message says what is in the way.
        return {"created": None, "error": str(err)}
    return {"created": name}


async def async_retitle_version(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    name: str,
    title: str,
    description: str = "",
) -> dict:
    """Give a version of one dashboard new words.

    The two fields the create dialog asks for, filled in or corrected
    afterwards - and only those two. The *number* is not among them, and
    that is a decision rather than an omission: decision 13 of the design
    record keeps the number out of anybody's typing on purpose, because a
    tag name is a technical artefact with ref rules behind it, and a
    version name is addressable as a revision - an automation calling
    `restore_state` with `heizung/v1.0.0` would break silently the moment
    the name moved. Whoever wants a different number puts a second
    version beside this one, which is one click and loses nothing. The
    reasoning is in `FAQ.md`, because it is the first question the
    screen provokes.

    No `confirm`, for the same reason `describe` and `create_version`
    have none: this changes a tag's wording. No dashboard changes, and
    nothing anybody can see is different afterwards.

    One executor job, and the store answers with the version it wrote.
    The ownership fence, the refusals and the marker of an automatic
    version all live down there, where the ref is: this used to list a
    dashboard's whole tag namespace first to find one name and read one
    description, which at 365 versions was 35 ms of looking around a
    2 ms write.
    """
    label = title.strip()
    if not label:
        # The same fence `async_create_version` puts up, for the same
        # reason: a version without a name is a row nobody can pick out
        # of a list again. Emptying the field would be a way to *unname*
        # a version, and that is not what an empty field means - whoever
        # wants the version gone says so with `remove_version`, which
        # asks first. A form whose emptiness destroys something would be
        # a trap.
        return {"applied": False, "error": "a version needs a title"}
    try:
        written = await hass.async_add_executor_job(
            store.retitle_version, key, name, label, description.strip()
        )
    except ValueError as err:
        # Every refusal the store has: not this dashboard's version, no
        # version by that name, or one somebody made by hand that has no
        # message to change. An answer with a sentence in it, like every
        # other refusal here.
        return {"applied": False, "error": str(err)}
    # Through `_version_dict` like every other version that leaves as a
    # payload, so the panel sees one shape and the marker is read rather
    # than shown.
    return {"applied": True, **_version_dict(written)}


async def _async_returns(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    revision: str,
    automatic: bool,
) -> bool:
    """Whether removing this version would only be undone at the next save.

    True for an automatic day mark that a save right now would make
    again. The answer is worked out by *running* the day rule over the
    window the marking itself reads, with a save at `now` put in front
    of it - see `versions.would_be_marked_again`, which also says why a
    prediction that re-derives the rule instead of running it was wrong
    in the most ordinary case there is.

    False for anything a person named themselves, without reading a
    thing: the automatic marking only ever makes automatic versions, so
    an own milestone can never come back and there is no calendar
    question to ask. That short circuit is why the ordinary removal - a
    version somebody made - costs no extra read at all.

    **No timestamp of the version's own is read**, and that closes a
    trap rather than avoiding it by care. A day mark is written at the
    first save of a later day - and any number of days later where Home
    Assistant was off in between - so a tag's own time names a different
    day than the one it marks; `day_is_marked` and `marks_since` both
    carry that warning, and an earlier draft of this function had to
    heed it by reaching for `commit_times`. Matching the **revision**
    the rule lands on needs no day of the mark's at all, so there is
    nothing left to get wrong.

    A dashboard with no recorded state answers False, and so does a
    version whose revision the window does not hold - the state went
    between the two reads, a `forget` in between, and a version whose
    state is gone is not one the day marking will reach for.
    """
    if not automatic:
        return False
    recent = await hass.async_add_executor_job(
        store.list_changes, key, versioning.RECENT_STATES
    )
    if not recent:
        return False
    return versioning.would_be_marked_again(
        revision, recent, int(dt_util.now().timestamp()), dt_util.DEFAULT_TIME_ZONE
    )


async def async_remove_version(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    name: str,
    confirm: bool = False,
) -> dict:
    """Take a version's mark away. The state it names stays where it is.

    Decision 18 of the design record, and the shortest way to say what
    this is: the discard of decision 17, made afterwards. "Discard"
    there means not marking rather than deleting, and this leaves a
    state in exactly that condition - in the history, findable in the
    advanced mode, without a name.

    **`confirm` is required**, which puts this beside `forget` rather
    than beside `describe`. No dashboard changes either way, so the
    reason is not visibility but reversibility: a title and a
    description live in the tag object, and once the ref is gone this
    integration cannot write them back. That is the second side of
    decision 7 - the rule says when `confirm` is *needed*, not when it
    alone suffices.

    Without `confirm` the answer is the version's own words. Not a diff:
    a diff of this would be empty, because nothing on the dashboard
    moves. `highest` comes with them and is the one field a person acts
    on - the number of the highest version becomes free again, which is
    the case this operation was built for.

    `returns` comes with them too, and it answers the other question a
    person has in front of this dialog: is this permanent? For an
    automatic day mark it is not always, and until 2026-09-09 the panel
    said it never was - see `_async_returns` and decision 18's fourth
    *Festlegung*. Both fields are in the preview and neither in the
    applied answer, for the reason the next paragraph gives.

    **`highest` is in the preview and not in the applied answer**, and
    that is deliberate rather than forgetful. Answering it costs a walk
    of the whole namespace, because it cannot be read off one ref; the
    removal is built to read one ref and nothing else. Whoever gets the
    applied answer has already seen the preview that led to it. The
    objection that moved `retitle_version` off the listing was about
    looking around *a write*, not about looking around at all - a dialog
    that is opening has 35 ms to spend, a 2 ms write does not.

    **One read per path, and each path catches its own refusal.** The
    preview reads the ref to show the words. The removal reads it again
    inside the store, under the lock that also does the delete - so
    reading it *here* first and then removing it would be two reads of
    one ref around a 2 ms write, and `remove_version`'s own docstring
    promises the opposite. The two refusals are the same two sentences
    either way, but on the confirming path they arrive from the write
    call, and that is where they have to be caught: `operations.py` is
    the layer that turns a ValueError into an answer, the WebSocket
    wrapper only swallows what escapes, and `services.py` has no
    `except` anywhere in it. Every other operation here wraps its
    raising store call; this one is not the exception.
    """
    if not confirm:
        try:
            version = await hass.async_add_executor_job(
                store.read_version, key, name
            )
        except ValueError as err:
            # Not this dashboard's version, or none by that name. An
            # answer with a sentence in it, like every other refusal
            # here.
            return {"applied": False, "error": str(err)}
        # Two walks that need nothing from each other - the namespace for
        # `highest`, the newest states for `returns` - so they go
        # together rather than one after the other. The same shape
        # `async_history` uses, and worth it here: measured on this
        # repository a namespace walk is 35 ms at 365 tags and 492 ms at
        # 3650, and a state walk 15 ms to 490 ms depending on how often
        # the dashboard is saved. Sequential those sum; together they
        # cost the slower one. `read_version` stays in front of both,
        # because it is what turns a mistyped name into a sentence
        # before either walk is spent on it.
        words = _version_dict(version)
        found, returns = await asyncio.gather(
            hass.async_add_executor_job(store.list_versions, key),
            _async_returns(
                hass, store, key, words["revision"], words["automatic"]
            ),
        )
        top = versioning.highest(key, found)
        return {
            "applied": False,
            **words,
            "highest": top is not None and top.name == version.name,
            "returns": returns,
        }
    try:
        removed = await hass.async_add_executor_job(store.remove_version, key, name)
    except ValueError as err:
        # The same two sentences, caught a second time because they
        # arrive from a different call. `remove_version` reads the ref
        # again under its own lock, and between a preview and this call
        # the version can be gone - two removals at once, or a `forget`
        # in between. Uncaught it leaves the service as a bare
        # traceback: `services.py` has no `except` in it.
        return {"applied": False, "error": str(err)}
    # At warning, and carrying the words. This log line is the only place
    # a removed version's title and description still exist - `forget`
    # is loud for a bigger loss, and somebody asking later where a
    # version went has nowhere else to look. The revision is in it so
    # that the same person can see the state was never touched.
    _LOGGER.warning(
        "Removed version %s of dashboard %s (%r, %r); the state it marked "
        "is untouched at %s",
        name,
        key,
        removed.title,
        removed.description,
        removed.revision,
    )
    return {"applied": True, **_version_dict(removed)}


async def async_versions(
    hass: HomeAssistant, store: HistoryStore, key: str | None = None
) -> dict:
    """Every named point, newest first. One dashboard's, or all of them.

    With a dashboard, each version also says whether it is the state the
    dashboard holds right now (`same_as_now`). The simple mode of
    decision 17 shows nothing but this list, so the list has to answer
    that on its own - and against every version, not the ones inside a
    window: a version outside the loaded window is exactly the one it
    must still find. Without a dashboard there is no single live state
    to compare against, and the field stays False.
    """
    found = await hass.async_add_executor_job(store.list_versions, key)
    same: set[str] = set()
    if key is not None:
        found = versioning.by_number(key, found)
        if found:
            # Inside the guard, not before it: `async_get_config` loads
            # every storage-mode dashboard there is, and a dashboard that
            # was never tagged has nothing to compare it against.
            live = await async_get_config(hass, key)
            if live is not None:
                same = await hass.async_add_executor_job(
                    _same_as_live, store, key, [v.revision for v in found], live
                )
    return {
        "versions": [
            {**_version_dict(v), "same_as_now": v.revision in same} for v in found
        ]
    }


async def async_describe(
    hass: HomeAssistant, store: HistoryStore, revision: str, text: str
) -> dict:
    """Attach a person's own words to a recorded change.

    No `confirm`, unlike every other writing operation here. The rule in
    the spec protects dashboards from unintended change; a description
    changes no dashboard, is undone by emptying the field, and is read by
    the same person who just wrote it. A dialog in front of it would be
    ceremony without protection - and the opposite of what was asked for.
    """
    ok = await hass.async_add_executor_job(store.set_description, revision, text)
    if not ok:
        return {"applied": False, "error": f"unknown revision: {revision}"}
    return {"applied": True, "description": text.strip()}


def _explain_sync(store: HistoryStore, key: str, revision: str) -> dict:
    """The change between two recorded states, in words and diff. Off the loop."""
    full = store.resolve(revision)
    if full is None:
        return {"groups": [], "note": "", "diff": "", "error": f"unknown revision: {revision}"}
    before = store.previous_change(key, full)
    if before is None:
        return {"groups": [], "note": "This is the first recorded state.", "diff": ""}

    # Deliberately not `_state_at`, which reports an absent state as an
    # error. Here an absent state *is* the answer: at a deletion commit
    # the dashboard's file has left the tree, and comparing against
    # nothing is what says "the whole view was deleted". Reporting "did
    # not exist at" for the one change people most want explained would
    # be the same class of mistake this project has fixed three times.
    old = store.read_at(key, before)
    new = store.read_at(key, full)
    return _explain_texts(old, new, key)


async def async_explain(
    hass: HomeAssistant, store: HistoryStore, key: str, revision: str
) -> dict:
    """What one recorded change did, in words.

    `revision` is the change itself, not the state before it - the panel
    must not have to work that out, because working it out wrongly is the
    trap decision 9 of the design record removed rather than signposted.
    """
    return await hass.async_add_executor_job(_explain_sync, store, key, revision)


async def async_compare(
    hass: HomeAssistant,
    store: HistoryStore,
    key: str,
    revision_a: str | None = None,
    revision_b: str | None = None,
) -> dict:
    """The difference between two states of one dashboard, any two at all.

    Unlike `async_explain`, which always compares a change against its
    own predecessor, this takes two revisions with no assumed relation
    between them - adjacent, far apart, or either one the dashboard's
    current live state. `_explain_texts` already makes no such
    assumption; only the caller above it did.

    `None` on a side means the current live state. It is not a
    revision - nothing committed it. At least one side must be an
    actual revision: comparing "now" against "now" is not a question
    this operation has an answer for.

    Deliberately not `_state_at` for a real revision: that reports an
    absent state as an error, and an absent state *is* a legitimate
    answer here - the deletion row of a deleted dashboard, which the
    spec's edge-case table says must stay comparable. `_explain_sync`
    made the same choice for the same reason; this mirrors it.

    The panel sends its two picks in whatever order somebody clicked
    them, and cannot always tell which is older itself - a picked row
    can survive a refresh that removed it from what is loaded (spec,
    same table). Ordering by chronology is therefore done here, not in
    the panel: `revision_a`/`revision_b` in the answer are the caller's
    own values, but reassigned so the older side is always `a`. Getting
    this backwards reads the whole explanation in reverse - "X added"
    for a card the dashboard actually lost - which is the trap decision
    9 removed for the single-change case and re-opens here if skipped.
    """
    if revision_a is None and revision_b is None:
        return {
            "groups": [],
            "note": "",
            "diff": "",
            "error": "nothing to compare: both sides are the current state",
        }

    async def resolved(revision):
        if revision is None:
            live = await async_get_config(hass, key)
            if live is None:
                return None, None, f"{key} does not exist right now"
            text = await hass.async_add_executor_job(dump, live)
            return None, text, None
        full = await hass.async_add_executor_job(store.resolve, revision)
        if full is None:
            return None, None, f"unknown revision: {revision}"
        text = await hass.async_add_executor_job(store.read_at, key, full)
        return full, text, None

    full_a, text_a, error = await resolved(revision_a)
    if error is not None:
        return {"groups": [], "note": "", "diff": "", "error": error}
    full_b, text_b, error = await resolved(revision_b)
    if error is not None:
        return {"groups": [], "note": "", "diff": "", "error": error}

    # Whichever side(s) are real revisions, not only where both are.
    # The "current state" pair - the only pair that ever offers put-back,
    # and the one a refused undo's jump into compare mode prefills - has
    # exactly one real side and one `None` ("current") side, and that
    # real side still needs its own commit time: left at `{}`, `when()`
    # in the panel falls back to the Unix epoch and shows it as
    # 01.01.1970.
    real = [full for full in (full_a, full_b) if full is not None]
    times = (
        await hass.async_add_executor_job(store.commit_times, real) if real else {}
    )
    # `commit_times` alone ties on two commits made in the same
    # wall-clock second - git's own timestamp resolution is one second,
    # and a fast save (or a fast test rig) hits that regularly. Where
    # that happens, the argument order the caller happened to use would
    # otherwise decide it, reading the whole explanation backwards for
    # one of the two calling orders. `commit_order` is the same total
    # order the store's own index is built from, and never ties.
    order = (
        await hass.async_add_executor_job(store.commit_order, real) if real else {}
    )

    def newer(x_full, y_full):
        if x_full is None:  # "current" - always the newest
            return True
        if y_full is None:
            return False
        if x_full in order and y_full in order:
            return order[x_full] < order[y_full]  # lower position is newer
        return times.get(x_full, 0) > times.get(y_full, 0)

    if newer(full_a, full_b):
        full_a, full_b = full_b, full_a
        text_a, text_b = text_b, text_a
        revision_a, revision_b = revision_b, revision_a

    result = {
        "revision_a": revision_a,
        "revision_b": revision_b,
        "time_a": times.get(full_a),
        "time_b": times.get(full_b),
    }

    # Where both sides are real revisions, whether they hold the same
    # state is a question this store already answers - decision 13 asks
    # that the next place this comes up not become a second comparison
    # method beside it. Where one side is "current", `same_state` has
    # nothing to compare (no commit for a live state), and the diff
    # `_explain_texts` builds anyway is trusted instead: both texts
    # already resolved without error above, so an empty diff here is
    # never the accidental kind - only ever genuine equality.
    if full_a is not None and full_b is not None:
        same = await hass.async_add_executor_job(store.same_state, key, full_a, full_b)
        if same:
            return {**result, "groups": [], "note": "", "diff": ""}

    explanation = await hass.async_add_executor_job(_explain_texts, text_a, text_b, key)
    return {**result, **explanation}


def _explain_texts(old: str | None, new: str | None, key: str) -> dict:
    """The change between two recorded texts, in words and diff. Off the loop."""
    explanation = _as_dict(explain_change(load_state(old), load_state(new)))
    diff = "".join(
        difflib.unified_diff(
            (old or "").splitlines(keepends=True),
            (new or "").splitlines(keepends=True),
            fromfile=f"before/{key}" if key else "before",
            tofile=f"after/{key}" if key else "after",
        )
    )
    explanation["diff"] = diff
    return explanation


async def async_forget(
    hass: HomeAssistant, store: HistoryStore, key: str, confirm: bool = False
) -> dict:
    """Remove a deleted dashboard's history for good.

    Irreversible, so it is fenced on three sides. (What is unique about
    it - the one operation that rewrites the stored history - is said in
    `store.forget` and in the README, where a reader needs it to decide
    whether to trust the tool. A claim about the whole set of operations
    has to be reworded every time the set changes, and this branch spent
    five commits learning that.)

    * **Only a deleted dashboard.** Forgetting a live one would throw away
      the history of something somebody is using. `is_absent` answers
      False when Home Assistant cannot be asked at all, which refuses
      rather than guesses - the right way round for this operation.
    * **`confirm` is required**, and without it the answer is a count of
      what would be lost, not a diff. A diff of a deletion would be the
      whole history.
    * **The rewrite is named, not hidden.** Every revision from the first
      affected commit onwards changes, and the response says so, because
      anyone who wrote a revision down somewhere is about to find it
      stale.
    """
    tracked = set(await hass.async_add_executor_job(store.list_all_dashboards))
    if key not in tracked:
        return {"applied": False, "error": f"no history for dashboard: {key}"}

    known = await async_known_keys(hass)
    if not is_absent(key, known):
        return {
            "applied": False,
            "error": (
                f"{key} is not a deleted dashboard. Only a dashboard Home "
                "Assistant no longer has can be forgotten - delete it first "
                "if that is what you want."
            ),
        }

    changes = await hass.async_add_executor_job(store.list_changes, key, None)
    facts = {
        "states": len(changes),
        "described": sum(1 for c in changes if c.description),
        "first": changes[-1].timestamp if changes else None,
        "last": changes[0].timestamp if changes else None,
        "revisions_change": True,
    }
    if not confirm:
        return {"applied": False, **facts}

    def announce(phase: str, done: int, total: int) -> None:
        """Pass one step of the rewrite to whoever is watching.

        Runs in the executor thread the rewrite runs in, and the event
        bus belongs to the event loop - hence the hand-over. `async_fire`
        called straight from here would be a threading bug that shows up
        as a corrupted loop rather than as an error anybody can read.
        """
        hass.loop.call_soon_threadsafe(
            hass.bus.async_fire,
            EVENT_FORGET_PROGRESS,
            {"dashboard": key, "phase": phase, "done": done, "total": total},
        )

    try:
        removed = await hass.async_add_executor_job(store.forget, key, announce)
    except ValueError as err:
        # A lock left by an earlier attempt that has not been cleared
        # yet - `store.py` turns dulwich's `FileLocked` into this same
        # ValueError, with a sentence naming the lock and how to clear
        # it, rather than the bare tuple issue #19 was filed over.
        return {"applied": False, "error": str(err)}
    finally:
        # A last word, and it is not for the panel that asked: that one
        # has this call to wait on. It is for every other open panel -
        # somebody who reloaded into the middle of the rewrite has no
        # call of their own and would otherwise sit behind a lock that
        # never lifts. In a `finally`, because a rewrite that failed
        # ended just as much as one that worked.
        announce("done", 0, 0)
    _LOGGER.warning(
        "Forgot the history of dashboard %s for good: %s commits removed",
        key,
        removed,
    )
    return {"applied": True, "removed": removed, **facts}


async def async_checkup(hass: HomeAssistant, store: HistoryStore) -> dict:
    """Every dashboard with views that undo cannot rely on, checked now."""
    return await hass.data[DOMAIN]["monitor"].async_check()


async def async_hide_hints(
    hass: HomeAssistant, store: HistoryStore, key: str, what: str, hidden: bool
) -> dict:
    """Hide or show what the check says about one dashboard.

    No `confirm`: no dashboard changes, and it can be taken back.
    """
    await hass.data[DOMAIN]["monitor"].async_hide(key, what, hidden)
    return await async_checkup(hass, store)


async def async_fix_paths(
    hass: HomeAssistant,
    store: HistoryStore,
    fixes: list[dict] | None = None,
    confirm: bool = False,
) -> dict:
    """Give views the URL paths undo needs to recognise them.

    The confirmation has to hand back the `stamp` of each dashboard's
    preview. It covers the dashboard and the chosen paths, so nothing is
    written that nobody saw - and an automation cannot confirm blindly.

    Dashboards are written one after the other, each completely or not at
    all, and one that fails does not stop the rest.
    """
    if fixes is None and not confirm:
        checked = await async_checkup(hass, store)
        if not checked["checked"]:
            return {"applied": False, "error": "the dashboards could not be checked"}
        fixes = _suggested_fixes(checked)
    elif error := _unusable_fixes(fixes, confirm):
        return {"applied": False, "error": error}

    titles = {state.key: state.title for state in await async_survey(hass) or []}
    handle = _async_write_fix if confirm else _async_preview_fix
    dashboards = []
    for fix in fixes:
        key = fix["dashboard"]
        try:
            result = await handle(hass, store, fix)
        except Exception as err:  # noqa: BLE001 - the others still get their turn
            _LOGGER.exception("Could not fix the URL paths of %s", key)
            result = _failed_fix(confirm, str(err) or type(err).__name__)
        dashboards.append({"key": key, "title": titles.get(key, key), **result})
    if not confirm:
        return {"applied": False, "dashboards": dashboards}
    return await _async_fix_summary(hass, dashboards)


def _suggested_fixes(checked: dict) -> list[dict]:
    """Every suggestion of a check, except for hidden dashboards."""
    return [
        {
            "dashboard": entry["key"],
            "views": [
                {"view": hint["view"], "path": hint["suggestion"]}
                for hint in entry["hints"]
            ],
        }
        for entry in checked["dashboards"]
        if not entry["hidden"]
    ]


def _unusable_fixes(fixes: list[dict] | None, confirm: bool) -> str | None:
    """Why this request cannot be carried out as a whole, or None."""
    if not fixes:
        return "name the dashboards and views to fix"
    if len({fix["dashboard"] for fix in fixes}) < len(fixes):
        return "a dashboard is named more than once"
    for fix in fixes:
        views = [chosen["view"] for chosen in fix["views"]]
        if not views:
            return f"no view is named for {fix['dashboard']}"
        if len(set(views)) < len(views):
            return f"a view of {fix['dashboard']} is named more than once"
        if confirm and not fix.get("stamp"):
            return (
                f"the stamp from the preview is missing for {fix['dashboard']}, "
                "so nothing was written"
            )
    return None


def _failed_fix(confirm: bool, error: str) -> dict:
    """One dashboard's part of the answer when it cannot be fixed."""
    if confirm:
        return {"applied": False, "error": error}
    return {
        "stamp": None, "costs_undo": False, "views": [], "diff": "", "error": error,
    }


def _path_fix(
    key: str, live: dict, chosen: list[dict]
) -> tuple[dict, dict | None, str | None]:
    """The preview of one dashboard, its corrected copy and its live text.

    All of it in one executor job, for the preview and for the write.
    """
    paths = {view["view"]: view["path"] for view in chosen}
    views = [
        {**asdict(hint), "edit_url": edit_url(key, hint), "chosen": paths[hint.view]}
        for hint in find_hints(live)
        if hint.view in paths
    ]
    try:
        fixed = apply_paths(live, paths)
    except ValueError as err:
        return {**_failed_fix(False, str(err)), "views": views}, None, None
    diff, _, live_text = _preview(live, fixed, key)
    shown = {
        "stamp": stamp(live, paths),
        "costs_undo": costs_undo(live, paths),
        "views": views,
        "diff": diff,
        "error": None,
    }
    return shown, fixed, live_text


async def _async_preview_fix(
    hass: HomeAssistant, store: HistoryStore, fix: dict
) -> dict:
    """What fixing one dashboard would do."""
    key = fix["dashboard"]
    live = await async_get_config(hass, key)
    if live is None:
        return _failed_fix(False, _NO_CONFIGURATION)
    shown, _, _ = await hass.async_add_executor_job(_path_fix, key, live, fix["views"])
    return shown


async def _async_write_fix(
    hass: HomeAssistant, store: HistoryStore, fix: dict
) -> dict:
    """Fix one dashboard, if it is still the one the preview showed.

    Compared twice: by stamp against the preview, and once more by the
    save itself, because recording the live state takes time in which
    somebody else may save.
    """
    key = fix["dashboard"]
    # Kept as the object it is: the save below compares by identity.
    live = await async_get_config(hass, key)
    if live is None:
        return _failed_fix(True, _NO_CONFIGURATION)
    shown, fixed, live_text = await hass.async_add_executor_job(
        _path_fix, key, live, fix["views"]
    )
    if shown["stamp"] != fix["stamp"]:
        # Also where the paths no longer fit: the preview had a stamp, so
        # they did when it was made.
        return _failed_fix(True, _CHANGED_SINCE_PREVIEW)
    if await _keep_the_live_state(hass, store, key, live_text) is not None:
        # No override as for a restore: a fix is never that urgent.
        return _failed_fix(
            True,
            "what is on the dashboard now could not be recorded first, "
            "so nothing was written",
        )
    if not await async_save_if_unchanged(hass, key, live, fixed):
        return _failed_fix(True, _CHANGED_SINCE_PREVIEW)
    return {"applied": True, "error": None}


async def _async_fix_summary(hass: HomeAssistant, dashboards: list[dict]) -> dict:
    """The answer after writing, with the repair issue brought up to date."""
    try:
        await hass.data[DOMAIN]["monitor"].async_check()
    except Exception:  # noqa: BLE001 - what was written stays written
        _LOGGER.exception("Could not check the dashboards after fixing them")
    if any(entry["applied"] for entry in dashboards):
        return {"applied": True, "dashboards": dashboards}
    return {
        "applied": False,
        "dashboards": dashboards,
        "error": "; ".join(f"{d['title']}: {d['error']}" for d in dashboards),
    }
