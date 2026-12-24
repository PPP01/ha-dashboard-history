"""Unloading while a recording is under way, checked where it can be timed.

Run it:

    docker exec -i dashboard-history-test python3 - < tests/integration/run_unload.py

The same third way as `run_day_marks.py`, and for the same reason:
`pytest` cannot import `capture.py`, and `run_checks.py` cannot stop a
running instance exactly between two writes of one pass. This runs the
real recorder against a real repository and fakes what Home Assistant
would hand it: the dashboards, the bus and the issue registry.

Nothing here touches the instance in the container; the repositories are
temporary folders.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, "/config")

from custom_components.dashboard_history import capture as recording  # noqa: E402
from custom_components.dashboard_history.store import HistoryStore  # noqa: E402

_passed: list[str] = []
_failed: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    """Record one result and say so on the way past. As `run_checks`."""
    (_passed if ok else _failed).append(name)
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{f'  — {detail}' if detail else ''}")
    return ok


class Gated(HistoryStore):
    """A store whose next write waits until it is let through."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.armed = False
        self.broken = False
        self.reached = threading.Event()
        self.release = threading.Event()

    def write_snapshot(self, *args, **kwargs):
        if self.armed:
            self.armed = False
            self.reached.set()
            assert self.release.wait(20), "nobody released the write"
        if self.broken:
            raise OSError("no space left on device")
        return super().write_snapshot(*args, **kwargs)


class Bus:
    """Counts who is still listening."""

    def __init__(self) -> None:
        self.listeners: list = []

    def async_listen(self, event, handler):
        entry = (event, handler)
        self.listeners.append(entry)
        return lambda: self.listeners.remove(entry)

    def async_fire(self, *_args) -> None:
        pass


class Hass:
    """Enough Home Assistant for the recorder."""

    def __init__(self, root: Path) -> None:
        self.bus = Bus()
        self.config = SimpleNamespace(path=lambda name: str(root / name))

    async def async_add_executor_job(self, func, *args):
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)


live: dict[str, dict] = {}
issues: list[str] = []


async def _configs(_hass):
    return dict(live)


async def _meta(_hass):
    return {}


async def _known(_hass):
    return set(live)


def titled(title: str) -> dict:
    return {"views": [{"title": title}]}


async def interrupted(where: Path):
    """A pass over `a` and `b`, held at its first write.

    Answers the store, the recorder and the running pass. `b` has been
    read by then, but not written.
    """
    live.clear()
    live.update(a=titled("a1"), b=titled("b1"))
    store = Gated(where)
    store.ensure()
    old = recording.HistoryCapture(Hass(where), store)
    old.async_start()
    await old.async_capture(reason="startup")
    live.update(a=titled("a2"), b=titled("b2"))
    store.armed = True
    running = asyncio.create_task(old.async_capture(reason="reconcile"))
    await asyncio.to_thread(store.reached.wait, 20)
    return store, old, running


async def main() -> int:
    recording.async_get_all_configs = _configs
    recording.async_get_all_meta = _meta
    recording.async_known_keys = _known
    recording.ir = SimpleNamespace(
        async_create_issue=lambda *_a, **_k: issues.append("created"),
        async_delete_issue=lambda *_a, **_k: issues.append("deleted"),
        IssueSeverity=SimpleNamespace(ERROR="error"),
    )
    root = Path(tempfile.mkdtemp(prefix="dashboard-history-unload-"))
    try:
        print("\n  -- Neu laden, während ein Abgleich schreibt --")
        store, old, running = await interrupted(root / "reload")
        stopping = asyncio.create_task(old.async_stop())
        await asyncio.sleep(0.2)
        waited = not stopping.done()
        check("unloading waits for the write under way", waited)
        live["b"] = titled("b3")
        fresh = recording.HistoryCapture(Hass(root), HistoryStore(root / "reload"))
        if waited:
            store.release.set()
            await stopping
            await fresh.async_capture(reason="startup")
        else:
            # What a reload does when unloading does not wait: the new
            # recorder is done before the old one goes on.
            await fresh.async_capture(reason="startup")
            store.release.set()
        await running
        newest = store.read_at("b", "HEAD")
        check("and the newest state stays the newest", "b3" in newest, newest.strip())
        check(
            "a stopped recorder takes nothing on any more",
            await old.async_capture(reason="reconcile") == [],
        )

        print("\n  -- Ein Speichern, das beim Entladen schon wartet --")
        store, old, running = await interrupted(root / "save")
        live["b"] = titled("saved")
        saving = asyncio.create_task(old.async_capture(key="b"))
        await asyncio.sleep(0.1)
        stopping = asyncio.create_task(old.async_stop())
        await asyncio.sleep(0.1)
        store.release.set()
        await stopping
        check("is written before unloading ends", saving.done())
        await asyncio.gather(saving, running)
        newest = store.read_at("b", "HEAD")
        check("and is in the history", "saved" in newest, newest.strip())

        print("\n  -- Entfernen, während das Schreiben scheitert --")
        store, old, running = await interrupted(root / "remove")
        store.broken = True
        stopping = asyncio.create_task(old.async_stop())
        await asyncio.sleep(0.1)
        if not stopping.done():
            store.release.set()
        await stopping
        issues.append("removed")  # what `async_remove_entry` does next
        store.release.set()
        await running
        check("no repair issue comes back", issues[-1] == "removed", str(issues[-3:]))

        print("\n  -- Entladen während des ersten Durchgangs --")
        live.clear()
        live.update(a=titled("a1"), b=titled("b1"))
        store = Gated(root / "opening")
        store.ensure()
        hass = Hass(root)
        old = recording.HistoryCapture(hass, store)
        old.async_start()
        store.armed = True
        opening = asyncio.create_task(old.async_opening_pass())
        await asyncio.to_thread(store.reached.wait, 20)
        stopping = asyncio.create_task(old.async_stop())
        await asyncio.sleep(0.1)
        store.release.set()
        await asyncio.gather(stopping, opening)
        check(
            "no listener is left behind",
            not hass.bus.listeners,
            str([event for event, _ in hass.bus.listeners]),
        )
        check(
            "and the pass stops after the write under way",
            store.list_dashboards() == ["a"],
            str(store.list_dashboards()),
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"\n{len(_passed)} von {len(_passed) + len(_failed)} Prüfungen bestanden")
    if _failed:
        print("Fehlgeschlagen: " + ", ".join(_failed))
    return 1 if _failed else 0


sys.exit(asyncio.run(main()))
