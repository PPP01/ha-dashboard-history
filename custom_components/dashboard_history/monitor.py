"""Running the dashboard check, and telling about it under Repairs.

What counts as a hint, and whether there is news, is decided in
`checkup.py`. This module asks Home Assistant for the dashboards,
remembers what was hidden and what was last counted, and keeps the one
repair issue in step.

Independent of the recording on purpose: the check looks at what Home
Assistant holds now, whether or not the history could write it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .checkup import Hint, Standing, edit_url, find_hints, settle, unrecorded
from .const import (
    CHECKUP_DELAY,
    DOMAIN,
    EVENT_LOVELACE_UPDATED,
    ISSUE_CHECKUP,
    PANEL_URL_PATH,
)
from .keys import is_safe_key
from .snapshot import DashboardState, async_survey

try:  # The authoritative source; the literal below is only a fallback.
    from homeassistant.components.frontend import EVENT_PANELS_UPDATED
except ImportError:  # pragma: no cover - layout differs across releases
    EVENT_PANELS_UPDATED = "panels_updated"

_LOGGER = logging.getLogger(__name__)

# What can be hidden, and the list it is remembered in.
_HIDDEN_LISTS = {"hints": "hidden", "unrecorded": "hidden_unrecorded"}


def _store(hass: HomeAssistant) -> Store:
    return Store(hass, 1, f"{DOMAIN}.checkup")


class CheckupMonitor:
    """Checks the dashboards at start and whenever one changes."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store = _store(hass)
        # What is in the store, once loaded. Replaced, never changed in
        # place, so that a comparison tells whether there is news.
        self._data: dict | None = None
        self._unsubscribe: list = []
        self._pending = None
        self._stopped = False
        # Held over a whole check and a whole change of the hidden lists:
        # both read the same data, wait, and write it back.
        self._lock = asyncio.Lock()

    async def async_start(self) -> None:
        """Listen for changes, then check once."""
        if self._stopped:
            # Unloaded while the opening pass was still running. A
            # listener added now would never be taken away.
            return
        self._unsubscribe = [
            self._hass.bus.async_listen(event, self._handle_change)
            # The second one tells of dashboards created and deleted.
            for event in (EVENT_LOVELACE_UPDATED, EVENT_PANELS_UPDATED)
        ]
        await self.async_check()

    async def async_stop(self) -> None:
        """Stop listening, and end only once no check is running any more.

        A removal deletes the issue and the stored file next, and a check
        still under way must not bring either back.
        """
        self._stopped = True
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        if self._pending is not None:
            self._pending()
            self._pending = None
        async with self._lock:
            pass

    @callback
    def _handle_change(self, _event: Event) -> None:
        """Check shortly, and only once for a burst of events."""
        if self._pending is not None:
            self._pending()
        self._pending = async_call_later(
            self._hass, CHECKUP_DELAY, self._async_check_later
        )

    async def _async_check_later(self, _now) -> None:
        self._pending = None
        try:
            await self.async_check()
        except Exception:  # noqa: BLE001 - a failed check must not disturb anything
            _LOGGER.exception("Could not check the dashboards")

    async def async_check(self) -> dict:
        """Check every dashboard, update the repair issue and answer.

        `checked` is False when Home Assistant could not be asked or the
        integration is being unloaded. Nothing is changed then.
        """
        async with self._lock:
            data = await self._async_load()
            states = await async_survey(self._hass)
            if states is None or self._stopped:
                return {
                    "checked": False, "failed": [], "dashboards": [], "unrecorded": [],
                }
            hints = {
                state.key: find_hints(state.config)
                for state in states
                if state.status == "ok" and is_safe_key(state.key)
            }
            seen = {
                state.key: None
                if state.status == "failed"
                else len(hints.get(state.key, []))
                for state in states
            }
            # A deleted dashboard is forgotten, so that a later one under
            # the same key does not start out hidden.
            data = {
                **data,
                **{
                    name: [key for key in data[name] if key in seen]
                    for name in _HIDDEN_LISTS.values()
                },
            }
            standing = settle(data["counts"], seen, set(data["hidden"]))
            # Ahead of the save, which waits: the issue is only touched
            # while `_stopped` is known to be unset.
            self._report(standing, states)
            await self._async_save({**data, "counts": standing.counts})
            return _answer(states, hints, data)

    async def async_hide(self, key: str, what: str, hidden: bool) -> None:
        """Hide or show a dashboard's hints, or its "not recorded" note.

        Changes only what is remembered; the caller checks again after.
        """
        if what not in _HIDDEN_LISTS:
            raise ValueError(f"Cannot hide {what!r}")
        if self._stopped:
            # Saving now could recreate the file a removal has deleted.
            raise HomeAssistantError("Dashboard History is not loaded")
        name = _HIDDEN_LISTS[what]
        async with self._lock:
            data = await self._async_load()
            keys = set(data[name]) - {key}
            if hidden:
                keys.add(key)
            await self._async_save({**data, name: sorted(keys)})

    async def _async_load(self) -> dict:
        if self._data is None:
            self._data = {
                "hidden": [],
                "hidden_unrecorded": [],
                "counts": {},
                **(await self._store.async_load() or {}),
            }
        return self._data

    async def _async_save(self, data: dict) -> None:
        """Remember, on disk too if something changed.

        Kept in memory even if writing fails: otherwise every following
        check would take the same hints for new and raise the issue again.
        """
        if data == self._data:
            return
        self._data = data
        try:
            await self._store.async_save(data)
        except Exception:  # noqa: BLE001 - the answer matters more
            _LOGGER.exception("Could not save the state of the dashboard check")

    @callback
    def _report(self, standing: Standing, states: list[DashboardState]) -> None:
        """Keep the repair issue in step with the visible hints."""
        try:
            if not standing.visible or standing.raise_again:
                # Home Assistant keeps "ignored" on the issue itself, so
                # only a new issue is seen again.
                ir.async_delete_issue(self._hass, DOMAIN, ISSUE_CHECKUP)
            if not standing.visible:
                return
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                ISSUE_CHECKUP,
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                learn_more_url=f"homeassistant://{PANEL_URL_PATH}/check",
                translation_key=ISSUE_CHECKUP,
                translation_placeholders={
                    "count": str(sum(standing.visible.values())),
                    "dashboards": ", ".join(
                        state.title for state in states if state.key in standing.visible
                    ),
                },
            )
        except Exception:  # noqa: BLE001 - telling is a courtesy, not the point
            _LOGGER.exception("Could not update the repair issue")


def _answer(
    states: list[DashboardState], hints: dict[str, list[Hint]], data: dict
) -> dict:
    """What the panel and the actions get to see."""
    hidden = data["hidden"]
    reasons = unrecorded(
        [(state.key, state.status, is_safe_key(state.key)) for state in states]
    )
    return {
        "checked": True,
        "failed": [state.title for state in states if state.status == "failed"],
        "dashboards": [
            {
                "key": state.key,
                "title": state.title,
                "hidden": state.key in hidden,
                "hints": [
                    {**asdict(hint), "edit_url": edit_url(state.key, hint)}
                    for hint in hints.get(state.key, [])
                ],
            }
            for state in states
            if hints.get(state.key) or state.key in hidden
        ],
        "unrecorded": [
            {
                "key": state.key,
                "title": state.title,
                "reason": reasons[state.key],
                "hidden": state.key in data["hidden_unrecorded"],
            }
            for state in states
            if state.key in reasons
        ],
    }


async def async_forget(hass: HomeAssistant) -> None:
    """Take the issue and the stored state along with the integration."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CHECKUP)
    await _store(hass).async_remove()
