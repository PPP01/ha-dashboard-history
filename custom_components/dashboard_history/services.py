"""Services: every operation, usable from Developer Tools.

A thin skin over `operations`. The panel wears the same skin over the same
module, so neither can drift from the other.

Nothing writes without `confirm: true`. Every restoring service returns a
preview otherwise.

Every service requires an administrator, exactly like the WebSocket
commands and the panel. Found on 2026-09-03: Home Assistant's
`call_service` checks no permissions of its own, so a plain
`async_register` let any signed-in user - one who may not edit a
dashboard in the frontend - restore one, read its whole configuration
from the preview, or forget a history for good. Registered as admin
services, a call from a user who is not one is refused with
`Unauthorized`; a call without a user, from an automation, still runs.

An action that fails raises. `operations` answers a failure as data,
because that is what the panel shows; for a script the same answer is a
success it carries on from. So it is translated here, at the one door
scripts come through, and `operations` stays as the panel needs it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from . import operations
from .const import DOMAIN, FIXES, KEEP_AS_VERSION
from .snapshot import async_get_all_configs
from .store import HistoryStore

_LOGGER = logging.getLogger(__name__)

DASHBOARD = vol.Schema({vol.Required("dashboard"): cv.string})


def _loaded_store(hass: HomeAssistant) -> HistoryStore:
    """The store of the loaded entry, or a refusal that says why not.

    Asked for on every call, never kept: the actions outlive the entry,
    and a store remembered from registration would go on answering, and
    writing, after the entry was unloaded.
    """
    store = hass.data.get(DOMAIN, {}).get("store")
    if store is None:
        raise ServiceValidationError(
            "Dashboard History is not set up or not loaded"
        )
    return store


def _raise_on_failure(answer: dict, confirm: bool) -> dict:
    """The answer, unless it says that what was asked did not happen.

    Only the top level counts. A `kept_as_version` with an error inside
    belongs to a restore that did write the dashboard, and raising there
    would report a success as a failure.
    """
    if error := answer.get("error"):
        if answer.get("unrecorded_state"):
            # The recording failed, not the caller's input.
            raise HomeAssistantError(error)
        raise ServiceValidationError(error)
    if confirm and answer.get("available") is False:
        # Without `confirm` this is a question, and "no, because" is
        # its answer.
        raise ServiceValidationError(answer["reason"])
    return answer


def _served(
    handler: Callable[[ServiceCall], Awaitable[dict]],
) -> Callable[[ServiceCall], Awaitable[dict]]:
    """Wrap one handler so that its failures are raised."""

    async def served(call: ServiceCall) -> dict:
        return _raise_on_failure(await handler(call), bool(call.data.get("confirm")))

    return served


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register every service. Once, from `async_setup`."""

    async def debug_snapshot(call: ServiceCall) -> dict:
        """Report what the integration can currently see.

        Kept permanently. On any later hunt for a fault this answers the
        first question - whether the dashboards are visible at all. In
        this table with the others so that every rule the table applies -
        admin only, response only - reaches it without a second place to
        remember.
        """
        configs = await async_get_all_configs(hass)
        return {
            "count": len(configs),
            "dashboards": {
                key: {"views": len(config.get("views") or [])}
                for key, config in sorted(configs.items())
            },
        }

    async def history(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_history(
            hass, store, call.data["dashboard"], call.data.get("limit", 50)
        )

    async def search(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_search(
            hass, store, call.data["dashboard"], call.data["text"],
            call.data.get("limit", 50),
        )

    async def deleted_since(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_deleted_since(
            hass, store, call.data["dashboard"], call.data["revision"]
        )

    async def restore_deleted(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_restore_deleted(
            hass,
            store,
            call.data["dashboard"],
            call.data["revision"],
            call.data["position"],
            bool(call.data.get("confirm")),
            bool(call.data.get("override_unrecorded_state")),
            # Not compared (None) only when parking was allowed; otherwise
            # [] - any parking at all is then a refusal, not a surprise.
            expected_parked=None if call.data.get("allow_parking") else [],
        )

    async def restore_state(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_restore_state(
            hass,
            store,
            call.data["dashboard"],
            call.data["revision"],
            call.data.get("confirm", False),
            call.data.get("keep_as_version"),
            bool(call.data.get("override_unrecorded_state")),
        )

    async def undo_change(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_undo_change(
            hass,
            store,
            call.data["dashboard"],
            call.data["revision"],
            bool(call.data.get("confirm")),
            override_unrecorded_state=bool(call.data.get("override_unrecorded_state")),
            # Not compared (None) only when parking was allowed; otherwise
            # [] - any parking at all is then a refusal, not a surprise.
            expected_parked=None if call.data.get("allow_parking") else [],
        )

    async def describe(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_describe(
            hass, store, call.data["revision"], call.data.get("text", "")
        )

    async def explain(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_explain(
            hass, store, call.data["dashboard"], call.data["revision"]
        )

    async def compare(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_compare(
            hass,
            store,
            call.data["dashboard"],
            call.data.get("revision_a"),
            call.data.get("revision_b"),
        )

    async def forget(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_forget(
            hass, store, call.data["dashboard"], bool(call.data.get("confirm"))
        )

    async def next_versions(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_next_versions(
            hass, store, call.data["dashboard"]
        )

    async def create_version(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_create_version(
            hass,
            store,
            call.data["dashboard"],
            call.data.get("level", "patch"),
            call.data["title"],
            call.data.get("description", ""),
            call.data.get("revision"),
        )

    async def retitle_version(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_retitle_version(
            hass,
            store,
            call.data["dashboard"],
            call.data["name"],
            call.data["title"],
            call.data.get("description", ""),
        )

    async def remove_version(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_remove_version(
            hass,
            store,
            call.data["dashboard"],
            call.data["name"],
            bool(call.data.get("confirm")),
        )

    async def versions(call: ServiceCall) -> dict:
        store = _loaded_store(hass)
        return await operations.async_versions(
            hass, store, call.data.get("dashboard")
        )

    registrations = [
        ("debug_snapshot", debug_snapshot, vol.Schema({})),
        ("history", history, DASHBOARD.extend({vol.Optional("limit", default=50): int})),
        ("search", search, DASHBOARD.extend({
            vol.Required("text"): cv.string,
            vol.Optional("limit", default=50): int,
        })),
        ("deleted_since", deleted_since,
         DASHBOARD.extend({vol.Required("revision"): cv.string})),
        ("restore_deleted", restore_deleted, DASHBOARD.extend({
            vol.Required("revision"): cv.string,
            vol.Required("position"): int,
            vol.Optional("confirm", default=False): bool,
            vol.Optional("override_unrecorded_state", default=False): bool,
            vol.Optional("allow_parking", default=False): bool,
        })),
        ("restore_state", restore_state, DASHBOARD.extend({
            vol.Required("revision"): cv.string,
            vol.Optional("confirm", default=False): bool,
            vol.Optional("keep_as_version"): KEEP_AS_VERSION,
            vol.Optional("override_unrecorded_state", default=False): bool,
        })),
        ("undo_change", undo_change, DASHBOARD.extend({
            vol.Required("revision"): cv.string,
            vol.Optional("confirm", default=False): bool,
            vol.Optional("override_unrecorded_state", default=False): bool,
            vol.Optional("allow_parking", default=False): bool,
        })),
        ("describe", describe, vol.Schema({
            vol.Required("revision"): cv.string,
            vol.Optional("text", default=""): cv.string,
        })),
        ("explain", explain, DASHBOARD.extend({vol.Required("revision"): cv.string})),
        ("compare", compare, DASHBOARD.extend({
            vol.Optional("revision_a"): cv.string,
            vol.Optional("revision_b"): cv.string,
        })),
        ("forget", forget, DASHBOARD.extend({
            vol.Optional("confirm", default=False): bool,
        })),
        ("next_versions", next_versions, DASHBOARD),
        ("create_version", create_version, DASHBOARD.extend({
            vol.Optional("level", default="patch"): cv.string,
            vol.Required("title"): cv.string,
            vol.Optional("description", default=""): cv.string,
            vol.Optional("revision"): cv.string,
        })),
        ("retitle_version", retitle_version, DASHBOARD.extend({
            vol.Required("name"): cv.string,
            vol.Required("title"): cv.string,
            vol.Optional("description", default=""): cv.string,
        })),
        ("remove_version", remove_version, DASHBOARD.extend({
            vol.Required("name"): cv.string,
            vol.Optional("confirm", default=False): bool,
        })),
        ("versions", versions, vol.Schema({vol.Optional("dashboard"): cv.string})),
    ]
    for name, handler, schema in registrations:
        async_register_admin_service(
            hass, DOMAIN, name, _served(handler), schema=schema,
            supports_response=SupportsResponse.ONLY,
        )


@callback
def async_register_checkup(hass: HomeAssistant) -> None:
    """Register the services of the dashboard check. Once, as above."""

    async def checkup(call: ServiceCall) -> dict:
        return await operations.async_checkup(hass, _loaded_store(hass))

    async def fix_paths(call: ServiceCall) -> dict:
        return await operations.async_fix_paths(
            hass, _loaded_store(hass), call.data.get("fixes"), call.data["confirm"]
        )

    registrations = [
        ("checkup", checkup, vol.Schema({})),
        ("fix_paths", fix_paths, vol.Schema({
            vol.Optional("fixes"): FIXES,
            vol.Optional("confirm", default=False): bool,
        })),
    ]
    for name, handler, schema in registrations:
        async_register_admin_service(
            hass, DOMAIN, name, _served(handler), schema=schema,
            supports_response=SupportsResponse.ONLY,
        )
