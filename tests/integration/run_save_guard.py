"""Correcting view paths without overwriting anybody, where it can be timed.

Run it:

    docker exec -i dashboard-history-test python3 - < tests/integration/run_save_guard.py

The same third way as `run_unload.py`, and for the same reason: `pytest`
cannot import `operations.py`, and `run_checks.py` cannot save a
dashboard exactly between the recording and the write. This runs the real
functions and fakes what Home Assistant would hand them: the dashboards,
the dashboard check, and the history they ask.

Nothing here touches the instance in the container.
"""

from __future__ import annotations

import asyncio
import copy
import sys
from types import SimpleNamespace

sys.path.insert(0, "/config")

from custom_components.dashboard_history import operations, snapshot  # noqa: E402
from custom_components.dashboard_history.const import DOMAIN  # noqa: E402
from custom_components.dashboard_history.yaml_io import dump  # noqa: E402

_passed: list[str] = []
_failed: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    """Record one result and say so on the way past. As `run_checks`."""
    (_passed if ok else _failed).append(name)
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{f'  — {detail}' if detail else ''}")
    return ok


class Dashboard:
    """Hands out the same object until it is saved, as Home Assistant does."""

    mode = "storage"
    config = None

    def __init__(self, state: dict) -> None:
        self.state = state
        self.saves = 0
        self.unreadable = False
        self.unwritable = False

    async def async_load(self, _force: bool) -> dict:
        if self.unreadable:
            raise OSError("cannot be read")
        return self.state

    async def async_save(self, config: dict) -> None:
        if self.unwritable:
            raise OSError("cannot be written")
        self.saves += 1
        self.state = config


class Monitor:
    """The dashboard check, which only has to answer or to fail."""

    broken = False

    async def async_check(self) -> dict:
        if self.broken:
            raise OSError("the check failed")
        return {"checked": True, "failed": [], "dashboards": [], "unrecorded": []}


class Hass:
    """Enough Home Assistant for reading and saving dashboards."""

    def __init__(self, **dashboards: Dashboard) -> None:
        self.dashboards = dashboards
        self.monitor = Monitor()
        self.data = {
            "lovelace": SimpleNamespace(dashboards=dashboards),
            DOMAIN: {"monitor": self.monitor},
        }

    async def async_add_executor_job(self, func, *args):
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)


class History:
    """A history that always holds what is on the dashboard, or nothing."""

    def __init__(self, hass: Hass) -> None:
        self._hass = hass
        self.broken = False

    def read_at(self, key: str, _revision: str) -> str | None:
        return None if self.broken else dump(self._hass.dashboards[key].state)


def home(**more) -> dict:
    return {"views": [{"title": "Home", **more}]}


def bench() -> tuple[Hass, History]:
    hass = Hass(a=Dashboard(home()), b=Dashboard(home()))
    return hass, History(hass)


def wanted(*keys: str) -> list[dict]:
    return [{"dashboard": key, "views": [{"view": 0, "path": "home"}]} for key in keys]


async def previewed(hass: Hass, store: History, *keys: str) -> list[dict]:
    """The fixes for these dashboards, with the stamps of a preview."""
    answer = await operations.async_fix_paths(hass, store, wanted(*keys))
    return [
        {**fix, "stamp": shown["stamp"]}
        for fix, shown in zip(wanted(*keys), answer["dashboards"], strict=True)
    ]


async def run_saving() -> None:
    print("\n  -- Speichern nur über den gelesenen Stand --")
    hass, _ = bench()
    a = hass.dashboards["a"]
    read = await snapshot.async_get_config(hass, "a")
    saved = await snapshot.async_save_if_unchanged(hass, "a", read, home(path="home"))
    check(
        "an unchanged dashboard is saved once",
        saved is True and a.saves == 1 and a.state == home(path="home"),
        f"{saved} {a.saves}",
    )

    for name, before, foreign in (
        ("a save in between is not overwritten", home(), home(icon="mdi:home")),
        ("true and 1 are not the same state", home(max_columns=1), home(max_columns=True)),
    ):
        hass = Hass(a=Dashboard(before))
        a = hass.dashboards["a"]
        read = await snapshot.async_get_config(hass, "a")
        await a.async_save(foreign)
        saved = await snapshot.async_save_if_unchanged(
            hass, "a", read, home(path="home")
        )
        check(name, saved is False and a.saves == 1 and a.state is foreign, str(a.state))

    hass, _ = bench()
    hass.dashboards["b"].unreadable = True
    read = hass.dashboards["a"].state
    saved = await snapshot.async_save_if_unchanged(hass, "a", read, home(path="home"))
    check(
        "no other dashboard is loaded on the way",
        saved is True and hass.dashboards["a"].saves == 1,
    )


async def run_fixing() -> None:
    print("\n  -- Pfade korrigieren --")
    hass, store = bench()
    before = copy.deepcopy(hass.dashboards["a"].state)
    for fixes in (
        [],
        [{"dashboard": "a", "views": []}],
        wanted("a", "a"),
        [{"dashboard": "a", "views": wanted("a")[0]["views"] * 2}],
    ):
        answer = await operations.async_fix_paths(hass, store, fixes)
        check(
            f"a request that makes no sense is refused: {fixes}",
            answer["applied"] is False and bool(answer["error"]),
            str(answer),
        )
    fixes = await previewed(hass, store, "a", "b")
    del fixes[1]["stamp"]
    answer = await operations.async_fix_paths(hass, store, fixes, confirm=True)
    check(
        "one missing stamp stops them all",
        bool(answer["error"]) and hass.dashboards["a"].state == before,
        str(answer),
    )
    answer = await operations.async_fix_paths(hass, store, wanted("nowhere"))
    check(
        "an unknown dashboard gets an error and no stamp",
        bool(answer["dashboards"][0]["error"])
        and answer["dashboards"][0]["stamp"] is None,
        str(answer),
    )

    fixes = await previewed(hass, store, "a")
    foreign = home(icon="mdi:home")
    keep = operations._keep_the_live_state

    async def saved_meanwhile(_hass, _store, key, _text):
        await hass.dashboards[key].async_save(foreign)

    operations._keep_the_live_state = saved_meanwhile
    try:
        answer = await operations.async_fix_paths(hass, store, fixes, confirm=True)
    finally:
        operations._keep_the_live_state = keep
    a = hass.dashboards["a"]
    check(
        "a save during the recording wins",
        "changed since the preview" in (answer["dashboards"][0]["error"] or "")
        and a.saves == 1
        and a.state is foreign,
        str(answer),
    )

    hass, store = bench()
    fixes = await previewed(hass, store, "a")
    # Left to the real function: a history that lacks the state is what
    # makes it answer with its note.
    store.broken = True
    answer = await operations.async_fix_paths(hass, store, fixes, confirm=True)
    check(
        "nothing is written when the state could not be kept",
        bool(answer["dashboards"][0]["error"]) and hass.dashboards["a"].saves == 0,
        str(answer),
    )

    hass, store = bench()
    fixes = await previewed(hass, store, "a", "b")
    hass.dashboards["a"].unwritable = True
    answer = await operations.async_fix_paths(hass, store, fixes, confirm=True)
    first, second = answer["dashboards"]
    check(
        "one broken dashboard does not stop the others",
        bool(first["error"])
        and first["applied"] is False
        and second["applied"] is True
        and answer["applied"] is True
        and hass.dashboards["b"].state == home(path="home"),
        str(answer),
    )

    hass, store = bench()
    fixes = await previewed(hass, store, "a")
    hass.monitor.broken = True
    answer = await operations.async_fix_paths(hass, store, fixes, confirm=True)
    check(
        "a failed last check does not hide what was written",
        answer["applied"] is True and hass.dashboards["a"].saves == 1,
        str(answer),
    )


async def main() -> int:
    await run_saving()
    await run_fixing()
    print(f"\n{len(_passed)} von {len(_passed) + len(_failed)} Prüfungen bestanden")
    if _failed:
        print("Fehlgeschlagen: " + ", ".join(_failed))
    return 1 if _failed else 0


sys.exit(asyncio.run(main()))
