"""Checks that need a running Home Assistant.

Deliberately not named `test_*`: `python3 -m pytest tests/` must keep
working without a Home Assistant anywhere in sight. Run this explicitly:

    python3 tests/integration/run_checks.py

Why it exists. Every defect found in this project so far has been in the
modules that import Home Assistant - `capture.py`, `services.py`,
`snapshot.py`, `operations.py` - and none of them can be reached by the
plain pytest suite, which is why the suite stayed green through all of
them. This closes that gap: it drives a real Home Assistant over its own
HTTP and WebSocket API, the same way the frontend does.

It expects the throwaway instance from `docker/compose.yaml`. It creates
an owner account on first run and keeps the token beside the instance's
configuration, outside this repository.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import re
import sys
import time

import requests
import websockets

BASE = os.environ.get("HA_TEST_URL", "http://127.0.0.1:8124")
# Read from the integration rather than repeated here: this file cannot
# import it (no Home Assistant), and a second copy of an event name is a
# second thing to forget when it changes.
EVENT_HISTORY_UPDATED = re.search(
    r'^EVENT_HISTORY_UPDATED = "([^"]+)"',
    (
        pathlib.Path(__file__).resolve().parents[2]
        / "custom_components"
        / "dashboard_history"
        / "const.py"
    ).read_text(encoding="utf-8"),
    re.M,
).group(1)
REPO_DIRNAME = re.search(
    r'^REPO_DIRNAME = "([^"]+)"',
    (
        pathlib.Path(__file__).resolve().parents[2]
        / "custom_components"
        / "dashboard_history"
        / "const.py"
    ).read_text(encoding="utf-8"),
    re.M,
).group(1)
CHECKUP_DELAY = int(
    re.search(
        r"^CHECKUP_DELAY = (\d+)",
        (
            pathlib.Path(__file__).resolve().parents[2]
            / "custom_components"
            / "dashboard_history"
            / "const.py"
        ).read_text(encoding="utf-8"),
        re.M,
    ).group(1)
)
CONFIG = pathlib.Path(
    os.environ.get(
        "HA_TEST_CONFIG",
        pathlib.Path(__file__).resolve().parents[2].parent
        / "ha-dashboard-history-test"
        / "config",
    )
)
TOKEN_FILE = CONFIG.parent / "token.txt"


def _clear_stale_lock() -> None:
    """Remove an `index.lock` an interrupted run of a lock check left behind.

    Bounds the one failure nothing here can prevent: a crash - a power
    loss being the sharpest case - between `_lock_repository` creating
    the lock and removing it again. Left in place, it would block every
    write to every dashboard, forever, not only the next check's own
    attempt.
    """
    stale_lock = CONFIG / REPO_DIRNAME / ".git" / "index.lock"
    if stale_lock.exists():
        print(
            f"  note: removing a leftover {stale_lock} from an earlier, "
            "interrupted run before continuing"
        )
        stale_lock.unlink()


def _lock_repository(locked: bool) -> None:
    """Make new commits to the repository fail, without touching reads.

    Creates or removes `.git/index.lock` - see the two rejected
    alternatives recorded above this function for why neither `chmod`
    nor renaming `.git` away works here. `os.O_EXCL` makes the create
    fail loudly (`FileExistsError`) if a lock is already there rather
    than silently overwriting one - which would either mean this
    function was called out of order, or that a previous run's lock
    survived (see the note on power loss at the call site below).
    """
    lock_path = CONFIG / REPO_DIRNAME / ".git" / "index.lock"
    if locked:
        os.close(os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    else:
        lock_path.unlink()


# Which dashboard the checks work against. A name out of one installation
# does not belong in a public repository, and hard-coding one makes these
# checks unrunnable for anybody else besides. Beside the instance like the
# token, or from the environment; failing both, it is chosen (pick_target).
TARGET_FILE = CONFIG.parent / "check-dashboard.txt"
TARGET = os.environ.get("DASHBOARD_HISTORY_CHECK_DASHBOARD", "") or (
    TARGET_FILE.read_text(encoding="utf-8").strip() if TARGET_FILE.exists() else ""
)
OWNER = {"name": "Testbench", "username": "testbench", "password": "testbench-only"}

# Comfortably longer than RECONCILE_DELAY in const.py, which is 10 seconds.
RECONCILE_WAIT = 15

# How long a check may wait for the recorder to have written something.
# Measured on 2026-09-04 against a repository grown by a day of test
# runs: a save appeared after 14.1 s, a deletion after 45.9 s - the
# latter is reconciliation, which walks every tracked dashboard. The
# ceiling here used to be RECORDING_WAIT, which is 45 s, and it sat
# just under that measurement: a slow pass came out as a failed check.
# Every wait ends the moment its condition holds, so a generous ceiling
# costs nothing except in the case it exists for.
RECORDING_WAIT = 120

_passed: list[str] = []
_failed: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    """Record one result and say so on the way past."""
    (_passed if ok else _failed).append(name)
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{f'  — {detail}' if detail else ''}")
    return ok


# -- getting in ---------------------------------------------------------


def wait_for_api(seconds: int = 180) -> bool:
    """Home Assistant takes its time on a cold start."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if requests.get(f"{BASE}/manifest.json", timeout=5).status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(3)
    return False


def wait_for_integration(access: str, seconds: int = 120) -> bool:
    """Wait until the integration's config entry is actually loaded.

    /manifest.json answers long before this. On a restart the config entry
    is already there, so ensure_integration returns at once - and the very
    first check then ran against a Home Assistant that had not set the
    integration up yet. That produced two false failures and a crash, twice
    in a row, and cost a container restart to chase. A readiness signal has
    to be the thing the checks depend on, not the nearest thing answering.

    Which is why this no longer looks at the registered actions: they are
    registered before the entry is set up, and stay while it is unloaded.
    """
    headers = {"Authorization": f"Bearer {access}"}
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            answer = requests.get(
                f"{BASE}/api/config/config_entries/entry", headers=headers, timeout=10
            )
            if answer.status_code == 200 and any(
                entry.get("domain") == "dashboard_history"
                and entry.get("state") == "loaded"
                for entry in answer.json()
            ):
                return True
        except requests.RequestException:
            pass
        time.sleep(2)
    return False


def onboard() -> str | None:
    """Create the owner account, if this instance has none yet."""
    steps = requests.get(f"{BASE}/api/onboarding", timeout=10).json()
    if not any(s["step"] == "user" and not s["done"] for s in steps):
        return None
    answer = requests.post(
        f"{BASE}/api/onboarding/users",
        json={"client_id": f"{BASE}/", "language": "de", **OWNER},
        timeout=30,
    )
    answer.raise_for_status()
    access = _exchange_code(answer.json()["auth_code"])
    requests.post(
        f"{BASE}/api/onboarding/core_config",
        headers={"Authorization": f"Bearer {access}"},
        json={},
        timeout=30,
    )
    return access


def _exchange_code(code: str) -> str:
    """Trade an authorization code for an access token, as a browser would."""
    granted = requests.post(
        f"{BASE}/auth/token",
        data={"grant_type": "authorization_code", "code": code, "client_id": f"{BASE}/"},
        timeout=30,
    )
    granted.raise_for_status()
    return granted.json()["access_token"]


def token() -> str:
    """A token for this instance, made once and kept outside the repo."""
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    access = onboard()
    if access is None:
        raise SystemExit(
            "This instance is already onboarded but no token was kept. "
            f"Put a long-lived token in {TOKEN_FILE}, or start from an "
            "empty configuration directory."
        )
    long_lived = asyncio.run(_make_long_lived(access))
    TOKEN_FILE.write_text(long_lived + "\n", encoding="utf-8")
    TOKEN_FILE.chmod(0o600)
    return long_lived


async def _make_long_lived(access: str) -> str:
    async with Socket(access) as socket:
        return await socket.call(
            "auth/long_lived_access_token",
            client_name=f"dashboard-history-checks-{int(time.time())}",
            lifespan=365,
        )


# -- the WebSocket, as the frontend uses it -----------------------------


class Socket:
    """Just enough of Home Assistant's WebSocket protocol."""

    def __init__(self, access: str) -> None:
        self._access = access
        self._id = 0
        self._connection = None

    async def __aenter__(self) -> Socket:
        url = BASE.replace("http", "ws", 1) + "/api/websocket"
        self._connection = await websockets.connect(url, max_size=32 * 1024 * 1024)
        hello = json.loads(await self._connection.recv())
        assert hello["type"] == "auth_required", hello
        await self._connection.send(
            json.dumps({"type": "auth", "access_token": self._access})
        )
        result = json.loads(await self._connection.recv())
        assert result["type"] == "auth_ok", result
        return self

    async def __aexit__(self, *_) -> None:
        await self._connection.close()

    async def call(self, type_: str, **payload):
        """Send one command and return its result, or raise its error."""
        self._id += 1
        await self._connection.send(
            json.dumps({"id": self._id, "type": type_, **payload})
        )
        while True:
            message = json.loads(await self._connection.recv())
            if message.get("id") != self._id or message.get("type") != "result":
                continue
            if not message.get("success"):
                raise RuntimeError(f"{type_}: {message.get('error')}")
            return message.get("result")

    async def wait_for_event(self, event_type: str, seconds: float = 10):
        """Read pushed messages until one is the event asked for.

        Its own reader, because `call` throws away every message that is
        not the answer it waits for - subscribed events included. Answers
        None on timeout rather than raising: "it never came" is a result
        a check wants to report, not an exception.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while True:
            left = deadline - loop.time()
            if left <= 0:
                return None
            try:
                raw = await asyncio.wait_for(self._connection.recv(), timeout=left)
            except (asyncio.TimeoutError, TimeoutError):
                return None
            message = json.loads(raw)
            if message.get("type") != "event":
                continue
            if message.get("event", {}).get("event_type") == event_type:
                return message["event"]


# -- setting the integration up ----------------------------------------


def ensure_integration(access: str) -> bool:
    """Add the config entry, unless it is already there."""
    headers = {"Authorization": f"Bearer {access}"}
    entries = requests.get(
        f"{BASE}/api/config/config_entries/entry", headers=headers, timeout=30
    ).json()
    if any(entry.get("domain") == "dashboard_history" for entry in entries):
        return True
    flow = requests.post(
        f"{BASE}/api/config/config_entries/flow",
        headers=headers,
        json={"handler": "dashboard_history", "show_advanced_options": False},
        # Generous: the very first setup makes Home Assistant install the
        # integration's requirement, which is a package download.
        timeout=600,
    )
    flow.raise_for_status()
    step = flow.json()
    if step.get("type") == "create_entry":
        return True
    done = requests.post(
        f"{BASE}/api/config/config_entries/flow/{step['flow_id']}",
        headers=headers,
        json={},
        timeout=60,
    )
    done.raise_for_status()
    return done.json().get("type") == "create_entry"


def entry_id(access: str) -> str:
    """This integration's config entry, by id. Empty when it has none."""
    entries = requests.get(
        f"{BASE}/api/config/config_entries/entry",
        headers={"Authorization": f"Bearer {access}"},
        timeout=30,
    ).json()
    for entry in entries:
        if entry.get("domain") == "dashboard_history":
            return entry.get("entry_id", "")
    return ""


def stored_daily_versions(access: str):
    """What the config entry actually holds for the switch, or None.

    The answer of the options flow says only that the flow finished, and
    `async_create_entry` storing nothing at all would look exactly the
    same from outside. So this asks the entry - through the only door
    there is.

    Read off the form rather than off the entry, because the entry does
    not offer it: `GET /api/config/config_entries/entry` returns
    `state`, `supports_options` and fifteen more fields, and no
    `options` among them. Measured on 2026-09-05, after a check written
    against the obvious guess reported an empty dict twice while the
    stored options were right all along. What the form does carry is the
    `default` of its one field, and `async_step_init` builds that
    straight from `self.config_entry.options` - so a form showing
    `False` is an entry holding `False`.

    The flow is opened and thrown away again, never answered: answering
    would write the value this is trying to observe.
    """
    headers = {"Authorization": f"Bearer {access}"}
    identifier = entry_id(access)
    if not identifier:
        return None
    started = requests.post(
        f"{BASE}/api/config/config_entries/options/flow",
        headers=headers,
        json={"handler": identifier, "show_advanced_options": False},
        timeout=60,
    )
    started.raise_for_status()
    step = started.json()
    try:
        for field in step.get("data_schema") or []:
            if field.get("name") == "daily_versions":
                return field.get("default")
        return None
    finally:
        requests.delete(
            f"{BASE}/api/config/config_entries/options/flow/{step['flow_id']}",
            headers=headers,
            timeout=60,
        )


def reload_entry(access: str) -> bool:
    """Set the integration up again, without restarting Home Assistant.

    The supported way to run `async_setup_entry` a second time, which is
    where the first versions are made. A full restart would do it too and
    is deliberately not used: polling an instance through its restart is
    what gets the caller shut out by Home Assistant's own IP ban, and
    this project learned that the expensive way.

    The call waits for the whole setup, and the setup makes a pass over
    every dashboard - about twenty seconds on a grown bench.
    """
    identifier = entry_id(access)
    if not identifier:
        return False
    answer = requests.post(
        f"{BASE}/api/config/config_entries/entry/{identifier}/reload",
        headers={"Authorization": f"Bearer {access}"},
        timeout=300,
    )
    return answer.ok and answer.json().get("require_restart") is False


def daily_versions_switch(access: str, enabled: bool) -> tuple[bool, list]:
    """Set the switch the way a person does, and report what was offered.

    Driven over the options flow rather than by writing the entry:
    whether the form exists at all, and whether it accepts this field, is
    exactly what is being checked.
    """
    headers = {"Authorization": f"Bearer {access}"}
    identifier = entry_id(access)
    if not identifier:
        return False, []
    started = requests.post(
        f"{BASE}/api/config/config_entries/options/flow",
        headers=headers,
        json={"handler": identifier, "show_advanced_options": False},
        timeout=60,
    )
    started.raise_for_status()
    step = started.json()
    offered = step.get("data_schema") or []
    done = requests.post(
        f"{BASE}/api/config/config_entries/options/flow/{step['flow_id']}",
        headers=headers,
        json={"daily_versions": enabled},
        timeout=60,
    )
    done.raise_for_status()
    return done.json().get("type") == "create_entry", offered


async def pick_target(access: str) -> str:
    """Which dashboard the checks work on, when nobody has named one.

    The live dashboard with the most recorded states: these checks need
    history to read and an existing dashboard to write back to. Chosen
    rather than named, so that somebody else can run them at all.
    """
    async with Socket(access) as socket:
        listing = await socket.call("dashboard_history/dashboards")
        best, most = "", -1
        for entry in listing.get("dashboards") or []:
            if not entry.get("exists"):
                continue
            answer = await socket.call(
                "dashboard_history/history", dashboard=entry["key"]
            )
            if len(answer["changes"]) > most:
                best, most = entry["key"], len(answer["changes"])
    return best

# -- the checks ---------------------------------------------------------


async def run(access: str) -> None:
    headers = {"Authorization": f"Bearer {access}"}

    # The panel's module has to be served, or the sidebar entry is a dead end.
    module = requests.get(f"{BASE}/dashboard_history/panel.js", timeout=30)
    source = (
        pathlib.Path(__file__).resolve().parents[2]
        / "custom_components"
        / "dashboard_history"
        / "panel.js"
    )
    check(
        "panel.js is served",
        module.status_code == 200 and len(module.content) == source.stat().st_size,
        f"HTTP {module.status_code}, {len(module.content)} bytes",
    )

    # And so do the parts it imports. The directory is registered as a
    # static path of its own, separately from panel.js - so it can break on
    # its own too, and then the panel loads and draws nothing. Naming each
    # part in the check means a failure says which one is missing.
    for part in ("style.js", "render.js"):
        served = requests.get(f"{BASE}/dashboard_history/panel/{part}", timeout=30)
        on_disk = source.parent / "panel" / part
        size = on_disk.stat().st_size if on_disk.exists() else -1
        check(
            f"panel/{part} is served",
            served.status_code == 200 and len(served.content) == size,
            f"HTTP {served.status_code}, {len(served.content)} bytes"
            f" against {size} on disk",
        )

    # And it is served under a URL that changes when the file does. This
    # used to be a hand-maintained constant, so a changed panel kept being
    # served from the browser cache under the same URL - which is how a
    # finished feature reached somebody as "the button is not there".
    async with Socket(access) as socket:
        panels = await socket.call("get_panels")
    module_url = (panels.get("dashboard-history") or {}).get("config", {}).get(
        "_panel_custom", {}
    ).get("module_url", "")
    # Mirrors panel.py's _fingerprint: every file the panel is built from,
    # entry point first and the parts sorted after it, each one's path
    # relative to the package plus its content. Digesting panel.js alone
    # would let a changed part keep its cached URL.
    digest = hashlib.sha256()
    for path in [source, *sorted((source.parent / "panel").rglob("*.js"))]:
        digest.update(path.relative_to(source.parent).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    want = digest.hexdigest()[:12]
    fresh = f"v={want}" in module_url
    if not module_url:
        detail = "no module_url found"
    elif fresh:
        detail = module_url
    else:
        detail = (
            f"{module_url} but the files hash to {want} - either the panel "
            "changed since Home Assistant registered it, so restart the "
            "container, or this digest has drifted apart from _fingerprint "
            "in panel.py and the two no longer compute the same thing"
        )
    check("the panel module URL carries a fingerprint of the file", fresh, detail)

    panels = requests.get(f"{BASE}/api/config", headers=headers, timeout=30)
    check("Home Assistant answers /api/config", panels.status_code == 200)

    async with Socket(access) as socket:
        # What the integration can see at all - the first question worth
        # asking when anything else looks wrong.
        snapshot = await socket.call(
            "call_service",
            domain="dashboard_history",
            service="debug_snapshot",
            return_response=True,
        )
        seen = snapshot["response"]["count"]
        check("debug_snapshot sees the dashboards", seen >= 10, f"count={seen}")

        listed = await socket.call("dashboard_history/dashboards")
        keys = [d["key"] for d in listed["dashboards"]]
        check(
            "the panel's dashboard list is populated",
            len(keys) >= 10,
            f"{len(keys)} dashboards",
        )
        check(
            "every listed dashboard says how many changes no version carries",
            all(
                isinstance(d.get("unversioned"), int) and d["unversioned"] >= 0
                for d in listed["dashboards"]
            ),
            f"{[d.get('unversioned') for d in listed['dashboards']][:10]}",
        )
        check(
            "every listed dashboard says when it was last changed",
            all(
                isinstance(d.get("last_change"), int)
                and 0 < d["last_change"] <= time.time() + 60
                and isinstance(d.get("never_changed"), bool)
                for d in listed["dashboards"]
            ),
            f"{[(d.get('last_change'), d.get('never_changed')) for d in listed['dashboards']][:5]}",
        )

        target = TARGET
        history = await socket.call("dashboard_history/history", dashboard=target)
        first = history["changes"][0]["message"] if history["changes"] else "-"
        check(
            f"history of {target} is recorded",
            bool(history["changes"]),
            f"{len(history['changes'])} entries, newest: {first!r}",
        )
        entry = next((d for d in listed["dashboards"] if d["key"] == target), {})
        check(
            "and the list dates it by its newest entry",
            bool(history["changes"])
            and entry.get("last_change") == history["changes"][0]["timestamp"]
            and entry.get("never_changed") is (len(history["changes"]) == 1),
            f"{entry.get('last_change')} {entry.get('never_changed')}",
        )

        # The false alarm this project shipped once: a metadata-only commit
        # must not claim somebody changed the dashboard from outside. The
        # newest entry only - that is the one a startup pass writes. Every
        # entry used to be asked, and a genuine outside change anywhere in
        # the last fifty (this bench has one: a save lost to a crashed run,
        # recorded at the next start, correctly) failed the check for weeks.
        messages = [c["message"] for c in history["changes"]]
        check(
            "no bogus 'changed outside Home Assistant' on a first run",
            "changed outside" not in messages[0],
            f"newest: {messages[0]!r}",
        )

        # Now edit a dashboard the way the frontend does, and see whether the
        # change is recorded - the whole point of the integration.
        config = await socket.call("lovelace/config", url_path=target)
        before = json.loads(json.dumps(config))
        removed = _drop_first_card(config)
        check("a card could be dropped for the test", removed is not None)
        if removed is None:
            return
        await socket.call("lovelace/config/save", url_path=target, config=config)
        # Polled, not slept: right after a restart the recorder is still
        # in its startup pass over every dashboard, and a save heard then
        # waits for the write lock behind it - about twenty seconds on
        # this bench. Measured on 2026-09-04, a three-second sleep looked
        # at the history before the save had reached it.
        newest = await _wait_for_newest(socket, target, "removed", RECORDING_WAIT)
        after = await socket.call("dashboard_history/history", dashboard=target)
        check(
            "the deletion was recorded with a summary",
            "removed" in newest,
            f"{newest!r}",
        )
        check(
            "the summary is free of shifted-card noise",
            # Not `"moved" not in newest`: "removed" contains "moved".
            re.search(r"\d+ moved", newest) is None,
            f"{newest!r}",
        )

        # Clicking the change, as the panel does: the state *before* it.
        before_revision = after["changes"][1]["revision"]
        missing = await socket.call(
            "dashboard_history/deleted_since",
            dashboard=target,
            revision=before_revision,
        )
        check(
            "the missing card is found and named",
            len(missing["items"]) == 1 and ":" in missing["items"][0]["label"],
            f"{missing['items']}",
        )

        # An abbreviated revision has to work: it is what git log prints.
        short = await socket.call(
            "dashboard_history/deleted_since",
            dashboard=target,
            revision=before_revision[:7],
        )
        check(
            "an abbreviated revision resolves",
            short.get("items") == missing["items"],
            short.get("error", ""),
        )

        preview = await socket.call(
            "dashboard_history/restore_deleted",
            dashboard=target,
            revision=before_revision,
            position=0,
        )
        live = await socket.call("lovelace/config", url_path=target)
        check(
            "without confirm there is a preview and no write",
            preview["applied"] is False
            and bool(preview.get("preview"))
            and live == config,
            preview.get("error", ""),
        )

        applied = await socket.call(
            "dashboard_history/restore_deleted",
            dashboard=target,
            revision=before_revision,
            position=0,
            confirm=True,
        )
        await asyncio.sleep(2)
        restored = await socket.call("lovelace/config", url_path=target)
        check(
            "with confirm the card is back where it was",
            applied["applied"] is True and restored == before,
            applied.get("restored", ""),
        )


async def run_lifecycle(access: str) -> None:
    """The three things Home Assistant announces with no event of its own.

    Creating, renaming and deleting a dashboard all move a *panel*, and a
    moved panel is announced - which is what the integration listens for.
    None of this could be checked before: every attempt cost a restart of a
    production installation running heating, solar and a gate, so it went
    unchecked instead.

    Everything happens on a dashboard of its own, so the copied ones stay
    untouched.
    """
    # One key for every run, not one per run.
    #
    # It used to carry a timestamp, because a restored dashboard could not
    # be deleted again and a reused name would have collided with the
    # leftover. That reason is gone: restoring now goes through Home
    # Assistant's own collection, so the cleanup below actually works.
    #
    # The timestamp had a cost that only showed up in the panel. A deleted
    # dashboard keeps its history forever - that is the point of the tool -
    # so every run added another dead "DH Probe" to the dashboard list, and
    # after a dozen runs that list was mostly litter.
    key = "dh-probe-check"
    title, icon = "DH Probe", "mdi:test-tube"
    renamed_title = "DH Probe umbenannt"
    async with Socket(access) as socket:
        # Clear a leftover from an earlier run - this key and nothing else.
        #
        # It used to match on the prefix "dh-probe", and on 2026-09-01 that
        # swept up a dashboard somebody was working in, because "dh-probe"
        # starts with "dh-probe". It had been wrong for days without
        # showing: deleting a restored dashboard failed with not_found back
        # then, so the loop was destructive in intent and harmless in
        # effect. Fixing that failure made it bite. A test that deletes
        # things must name them exactly.
        for existing in (await socket.call("lovelace/dashboards/list")) or []:
            if existing.get("url_path") == key:
                try:
                    await socket.call(
                        "lovelace/dashboards/delete", dashboard_id=existing["id"]
                    )
                except RuntimeError:
                    pass  # Not there in a shape we can delete; the run goes on.

        made = await socket.call(
            "lovelace/dashboards/create",
            url_path=key,
            title=title,
            icon=icon,
            show_in_sidebar=True,
            require_admin=False,
        )
        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config={
                "views": [
                    {
                        "path": "probe",
                        "title": "Probe",
                        "cards": [
                            {"type": "heading", "heading": "Erste"},
                            {"type": "markdown", "content": "# Zweite\n\nText."},
                            {"type": "tile", "entity": "sun.sun"},
                        ],
                    }
                ]
            },
        )
        await _wait_until_recorded(socket, key)
        history = await socket.call("dashboard_history/history", dashboard=key)
        check(
            "a new dashboard is recorded",
            bool(history["changes"]),
            f"{len(history['changes'])} entries",
        )

        # 1. Renaming. There is no lovelace_updated for this.
        await socket.call(
            "lovelace/dashboards/update",
            dashboard_id=made["id"],
            title=renamed_title,
        )
        # Polled rather than slept for a fixed time. The reconciliation
        # starts RECONCILE_DELAY after the rename and then walks every
        # dashboard under the write lock - measured on 2026-09-04 at
        # about ten seconds for the eighteen on this bench, which put the
        # rename commit within a second of a fixed fifteen-second wait
        # and made this check fail one run in three.
        newest = await _wait_for_newest(socket, key, "renamed to", RECORDING_WAIT)
        check("a rename is recorded and named", "renamed to" in newest, f"{newest!r}")

        # 2. Deleting the whole dashboard while Home Assistant runs.
        await socket.call("lovelace/dashboards/delete", dashboard_id=made["id"])
        newest = await _wait_for_newest(socket, key, "dashboard deleted", RECORDING_WAIT)
        check(
            "a deletion is recorded without a restart",
            "dashboard deleted" in newest,
            f"{newest!r}",
        )
        listed = await socket.call("dashboard_history/dashboards")
        entry = next((d for d in listed["dashboards"] if d["key"] == key), None)
        check(
            "the panel offers it, under the name it last had",
            entry is not None
            and entry["exists"] is False
            and entry["title"] == renamed_title
            and entry["unversioned"] == 0,
            f"{entry}",
        )

        # 3. Bringing it back - the least-tested path in the project.
        history = await socket.call("dashboard_history/history", dashboard=key)
        before_deletion = history["changes"][1]["revision"]
        preview = await socket.call(
            "dashboard_history/restore_state", dashboard=key, revision=before_deletion
        )
        check(
            "restoring says in advance that it will recreate the dashboard",
            preview.get("creates_dashboard") is True and preview["applied"] is False,
            str({k: v for k, v in preview.items() if k != "preview"}),
        )
        applied = await socket.call(
            "dashboard_history/restore_state",
            dashboard=key,
            revision=before_deletion,
            confirm=True,
        )
        check(
            "the dashboard is recreated",
            applied["applied"] is True and applied["created"] is True,
            applied.get("note", "no caveat reported"),
        )
        check(
            "no caveat is left to report",
            not applied.get("note"),
            applied.get("note") or "none - the dashboard is fully restored",
        )
        await asyncio.sleep(3)
        dashboards = await socket.call("lovelace/dashboards/list")
        back = next((d for d in dashboards if d.get("url_path") == key), None)
        check(
            "it is back with its title and its icon",
            back is not None
            and back.get("title") == renamed_title
            and back.get("icon") == icon,
            f"{back}",
        )
        if back is not None:
            config = await socket.call("lovelace/config", url_path=key)
            check(
                "and with its cards",
                len(config["views"][0]["cards"]) == 3,
                f"{len(config['views'][0]['cards'])} cards",
            )
            # Home Assistant reads a dashboard list from one place and
            # applies changes to another: `lovelace/dashboards/list` is
            # overridden to report LovelaceData.dashboards, while update and
            # delete go to its own DashboardsCollection. A restored
            # dashboard that only reached the first looks perfectly healthy
            # and cannot be renamed - which is what a person hits, and what
            # these three checks are for.
            try:
                await socket.call(
                    "lovelace/dashboards/update",
                    dashboard_id=back["id"],
                    title=f"{renamed_title} II",
                )
                renamed = True
                detail = "renamed through Home Assistant's own settings"
            except RuntimeError as err:
                renamed = False
                detail = str(err)
            check("a restored dashboard can be renamed", renamed, detail)

            # And the harder half. Home Assistant's collection writes its
            # whole in-memory state back to the store on any create or
            # delete. An entry it does not know is therefore dropped from
            # disk without a word, and the dashboard is gone at the next
            # restart. Measured on 2026-08-31: exactly that had happened to
            # two restored dashboards, still in the sidebar, no longer on
            # disk.
            on_disk = await _wait_for_store_entry(back["id"])
            check(
                "and it is on disk, not only in memory",
                on_disk,
                f"{back['id']} in lovelace_dashboards"
                if on_disk
                else f"{back['id']} MISSING from lovelace_dashboards - it would "
                "vanish at the next restart",
            )

            # Durability on disk, which the two checks above cannot show on
            # their own: the entry was just written, so of course it is
            # there. This provokes a save by Home Assistant itself - a
            # create and a delete through its own commands - and then looks
            # again.
            #
            # Honest about what this does and does not catch: measured on
            # 2026-08-31, the old fallback path passed here too. The
            # suspicion that Home Assistant's own save dropped the entry was
            # wrong. What was observed instead was a state where a restored
            # dashboard was in memory and not on disk, whose mechanism was
            # never established. This check guards the property that
            # matters - the entry stays on disk across a foreign save - and
            # claims nothing about the bug it did not find.
            touch = f"{key}-touch"
            touch_id = touch.replace("-", "_")
            await socket.call(
                "lovelace/dashboards/create", url_path=touch, title="DH Touch"
            )
            await socket.call("lovelace/dashboards/delete", dashboard_id=touch_id)
            # Waiting for the touch entry to *leave* the file is the whole
            # trick. Home Assistant saves a collection with a delay, so
            # simply looking for the restored entry finds it immediately -
            # before the destructive save has even happened. The touch entry
            # disappearing is proof that the save has been written.
            wrote = await _wait_for_store_absence(touch_id)
            check(
                "Home Assistant wrote the registry while we watched",
                wrote,
                "its own save landed"
                if wrote
                else "no save observed - the check below proves nothing",
            )
            survived = _store_has(back["id"])
            check(
                "and the restored dashboard survived that save",
                survived,
                "still on disk"
                if survived
                else f"{back['id']} was dropped from disk by Home Assistant's "
                "own save - the dashboard would be gone at the next restart",
            )

            try:
                await socket.call(
                    "lovelace/dashboards/delete", dashboard_id=back["id"]
                )
                deleted = True
                detail = "deleted at once, no restart needed"
            except RuntimeError as err:
                deleted = False
                detail = str(err)
            check("and it can be deleted again", deleted, detail)


async def _wait_for(fetch, accept, seconds: float, every: float = 1.0):
    """Poll `fetch` until `accept` likes its answer; hand back the last one.

    The one loop behind every wait in this file. A fixed sleep was the
    alternative, and it failed one run in three wherever the recorder's
    pass ran close to the sleep's length; the last answer is returned
    either way, so the check that follows can say what was there.
    """
    deadline = time.time() + seconds
    while True:
        value = await fetch()
        if accept(value) or time.time() >= deadline:
            return value
        await asyncio.sleep(every)


async def _newest_message(socket, key: str) -> str:
    history = await socket.call("dashboard_history/history", dashboard=key)
    return history["changes"][0]["message"] if history["changes"] else ""


async def _wait_for_newest(socket, key: str, phrase: str, seconds: float) -> str:
    """The newest history message for `key`, once it contains `phrase`."""
    return await _wait_for(
        lambda: _newest_message(socket, key), lambda m: phrase in m, seconds
    )


async def _wait_for_floor(socket, key: str, seconds: float = RECORDING_WAIT) -> list:
    """The versions of `key`, once its floor is among them.

    An integration that answers used to be an integration that had
    finished starting: `async_setup_entry` awaited the opening pass and
    the floor behind it, so `wait_for_integration` covered both. Since
    2026-09-07 both are a background task of the config entry - the pass
    took 6.2 s of a 7.3 s setup on this bench and Home Assistant said so
    in the log - and the floor now lands some seconds after the entry is
    up. Which is the whole point, and the reason a check that looks for
    it has to wait for it rather than assume it.

    Waits for a floor, not for silence: the floor is what the checks
    below read, and `v1.0.0` is the one version whose name says so.
    """

    async def fetch():
        answer = await socket.call("dashboard_history/versions", dashboard=key)
        return answer["versions"]

    return await _wait_for(
        fetch,
        lambda versions: any(v["name"].endswith("/v1.0.0") for v in versions),
        seconds,
    )


async def _wait_until_recorded(socket, key: str, seconds: float = RECORDING_WAIT):
    """Wait until the newest recorded state is the one the dashboard holds.

    `same_as_now` is the recorder's own answer to that question, so this
    needs no bookkeeping from the caller and stays right for a save that
    changed nothing.

    What stood here was `asyncio.sleep(4)`, and four seconds is not a
    measurement. capture.py has the numbers: a reconciliation over a
    grown repository held the write lock for 16.6 s while a save waited
    7.2 s for it, and RECONCILE_DELAY is 10 s on its own. On a quiet
    instance four seconds pass; in the middle of a full run, where the
    repository has grown, two saves land in one commit and every
    revision the check reaches for afterwards is the wrong one. Three
    checks failed that way on 2026-09-04 - in `run_undo` and in
    `run_forget` - and every one of them passed when run alone, which is
    the signature of a wait that is too short rather than a defect.
    """

    async def fetch():
        answer = await socket.call("dashboard_history/history", dashboard=key)
        return answer["changes"]

    return await _wait_for(fetch, lambda c: bool(c) and c[0].get("same_as_now"), seconds)


async def _wait_for_history_to_move(socket, key: str, seen: str, seconds: float) -> list:
    """The history of `key`, once its newest revision is no longer `seen`."""
    async def fetch():
        return (await socket.call("dashboard_history/history", dashboard=key))["changes"]

    return await _wait_for(fetch, lambda c: bool(c) and c[0]["revision"] != seen, seconds)


async def _wait_for_new_state(socket, key: str, seen: str, seconds: float) -> list:
    """The history of `key`, once a *new* entry holds what is live.

    Both halves are needed and each one alone has been measured wrong.
    `same_as_now` on its own is true for a moment after every save,
    before Home Assistant has applied it - the previous entry still
    matches - so a wait built on it ends early and the next save lands
    inside the recorder's debounce, where the pair cancels out and no
    commit is written at all. A moved revision on its own is satisfied
    by a commit still pending from an earlier save, which is a different
    state entirely; measured on 2026-09-05, a section that waited that
    way read a row belonging to the step before it.

    Together they pin one state: an entry that is not the one we started
    from, and that holds exactly what the dashboard holds now.
    """

    async def fetch():
        return (await socket.call("dashboard_history/history", dashboard=key))["changes"]

    return await _wait_for(
        fetch,
        lambda c: bool(c) and c[0]["revision"] != seen and c[0].get("same_as_now"),
        seconds,
    )


async def _versions_settled(socket, key: str, seconds: float = 20) -> list:
    """The versions of `key`, once two reads in a row agree.

    A daily version is written by a task the recorder's announcement
    starts, so it lands shortly *after* the change that caused it is
    readable. Counting versions straight after a save would race that
    task. Two equal reads are the cheapest honest answer to "is it
    finished"; a fixed sleep would be a guess, and this file has paid for
    guesses before.
    """
    seen: list | None = None

    async def fetch():
        nonlocal seen
        now = [
            v["name"]
            for v in (
                await socket.call("dashboard_history/versions", dashboard=key)
            )["versions"]
        ]
        settled = seen is not None and seen == now
        seen = now
        return now, settled

    found, _ = await _wait_for(fetch, lambda pair: pair[1], seconds)
    return found


def _store_has(dashboard_id: str) -> bool:
    """Whether the dashboard registry *on disk* holds this entry.

    Reading the file is deliberate. The failure being guarded against is
    invisible over the API: `lovelace/dashboards/list` is overridden to
    answer from memory, so a dashboard can be listed, opened and used
    while its registry entry is no longer on disk - and then be gone at
    the next restart.
    """
    path = CONFIG / ".storage" / "lovelace_dashboards"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))["data"]["items"]
    except (OSError, KeyError, json.JSONDecodeError):
        return False
    return any(item.get("id") == dashboard_id for item in items)


async def _wait_for_store_entry(dashboard_id: str, seconds: int = 20) -> bool:
    """Wait until the registry on disk holds this entry."""
    async def fetch():
        return _store_has(dashboard_id)

    return await _wait_for(fetch, bool, seconds)


async def _wait_for_store_absence(dashboard_id: str, seconds: int = 30) -> bool:
    """Wait until the registry on disk no longer holds this entry.

    Used as evidence that Home Assistant has actually written the file,
    which its delayed save makes impossible to assume.
    """
    async def fetch():
        return not _store_has(dashboard_id)

    return await _wait_for(fetch, bool, seconds)


async def run_current_marker(access: str) -> None:
    """Which recorded entry is the state in front of you.

    A history that went back and forth holds several entries with identical
    content and identical wording. Without a mark the panel is a wall of
    "2 moved" - which is what a person hit, and what sent them clicking a
    button whose preview then said "No difference."
    """
    async with Socket(access) as socket:
        key = TARGET
        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        check(
            "every entry says whether it is the state in front of you",
            all("same_as_now" in change for change in changes),
            f"{len(changes)} entries",
        )
        check(
            "and the newest one is",
            changes[0]["same_as_now"] is True,
            f"{changes[0]['revision'][:8]} {changes[0]['message']!r}",
        )

        # Undo the newest change. What must NOT happen is the mark staying
        # on an entry that is no longer the current state.
        before_newest = changes[1]["revision"]
        applied = await socket.call(
            "dashboard_history/restore_state",
            dashboard=key,
            revision=before_newest,
            confirm=True,
        )
        check("the newest change can be undone", applied["applied"] is True, str(applied.get("note")))
        after = await _wait_for_history_to_move(
            socket, key, changes[0]["revision"], RECORDING_WAIT
        )
        # Counting is the wrong measure: `history` answers at most 50
        # entries, and this history passed that a while ago - a new entry at
        # the top pushes one off the bottom, so the count cannot grow. What
        # "appends" actually means is that the previous newest is still
        # there, one place down.
        check(
            "undoing appends a new entry rather than replacing one",
            after[0]["revision"] != changes[0]["revision"]
            and after[1]["revision"] == changes[0]["revision"],
            f"{changes[0]['revision'][:8]} moved from position 0 to 1",
        )
        check(
            "the mark moved to it",
            after[0]["same_as_now"] is True,
            f"{after[0]['revision'][:8]} {after[0]['message']!r}",
        )
        check(
            "and left the entry that is no longer current",
            after[1]["same_as_now"] is False,
            f"{after[1]['revision'][:8]} was newest before",
        )
        # The entry whose content the undo brought back holds it again, and
        # says so. That run of look-alike entries is exactly what the chip
        # explains.
        older = next(
            (c for c in after[1:] if c["revision"] == before_newest), None
        )
        check(
            "the state we went back to is marked as identical, not as current",
            older is not None and older["same_as_now"] is True,
            f"{before_newest[:8]} same_as_now="
            f"{older['same_as_now'] if older else 'not found'}",
        )

        # And the button that used to be offered pointlessly: its target is
        # now the current state, so the preview says there is nothing to do.
        pointless = await socket.call(
            "dashboard_history/restore_state", dashboard=key, revision=after[0]["revision"]
        )
        check(
            "restoring to the current state reports nothing to do",
            pointless.get("note") == "already identical"
            and not pointless.get("preview"),
            str(pointless),
        )

        # Put the dashboard back the way it was found.
        #
        # This section undoes a change to prove the mark follows, and it
        # used to leave it undone. That is one card fewer on a real
        # dashboard per run of this suite, until no card list had two left
        # and the very first check of the suite failed for want of a card to
        # drop. The history growing by these entries is fine - that is what
        # a history is - but the dashboard itself has to end where it
        # started.
        await socket.call(
            "dashboard_history/restore_state",
            dashboard=key,
            revision=changes[0]["revision"],
            confirm=True,
        )
        restored = await _wait_for_history_to_move(
            socket, key, after[0]["revision"], RECORDING_WAIT
        )
        check(
            "and this section leaves the dashboard as it found it",
            restored[0]["same_as_now"] is True
            and _same_content(restored, changes[0]["revision"], restored[0]["revision"]),
            f"back to the content of {changes[0]['revision'][:8]}",
        )


def _same_content(changes: list, one: str, other: str) -> bool:
    """Whether two entries hold the same dashboard content.

    Read off `same_as_now`, which the integration works out against the
    live dashboard: if both entries are marked, both hold what is there.
    """
    marked = {c["revision"] for c in changes if c["same_as_now"]}
    return one in marked and other in marked


async def run_forget(access: str) -> None:
    """Forgetting a deleted dashboard for good.

    The only operation here that rewrites the stored history. Which is
    why the interesting check is not that the dashboard is gone - that is
    easy - but that a description on a *different* dashboard survived.
    Descriptions are git notes keyed by commit sha, and a rewrite changes
    every sha; carrying them across is the part that can go silently
    wrong.
    """
    key = "dh-forget-check"
    async with Socket(access) as socket:
        # A live dashboard must be refused, whatever else happens.
        refused = await socket.call(
            "dashboard_history/forget", dashboard=TARGET
        )
        check(
            "forgetting a live dashboard is refused",
            refused.get("applied") is False
            and "not a deleted dashboard" in refused.get("error", ""),
            str(refused.get("error"))[:80],
        )
        unknown = await socket.call("dashboard_history/forget", dashboard="nope-nope")
        check(
            "forgetting something with no history is refused",
            unknown.get("applied") is False and "no history" in unknown.get("error", ""),
            str(unknown.get("error")),
        )

        # A sacrificial dashboard of its own, so nothing else is touched.
        for existing in (await socket.call("lovelace/dashboards/list")) or []:
            if existing.get("url_path") == key:
                try:
                    await socket.call(
                        "lovelace/dashboards/delete", dashboard_id=existing["id"]
                    )
                except RuntimeError:
                    pass
        await socket.call(
            "lovelace/dashboards/create", url_path=key, title="DH Forget", icon="mdi:delete"
        )
        # Not `_wait_until_recorded` here, and the difference matters: that
        # one waits for the newest state to match what the dashboard holds,
        # and this dashboard is about to be deleted - `same_as_now` is
        # false for every entry of a dashboard that is gone, so the wait
        # would sit out its timeout while reconciliation moved the ground
        # underneath the checks below. What this needs is narrower anyway:
        # that the save was recorded at all, before the deletion follows.
        seen = (await socket.call("dashboard_history/history", dashboard=key))["changes"]
        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config={"views": [{"path": "p", "title": "P", "cards": [{"type": "map"}]}]},
        )
        await _wait_for_history_to_move(
            socket, key, seen[0]["revision"] if seen else "", RECORDING_WAIT
        )
        made = await socket.call(
            "lovelace/dashboards/list"
        )
        await socket.call(
            "lovelace/dashboards/delete",
            dashboard_id=next(d["id"] for d in made if d["url_path"] == key),
        )
        # Recorded, not merely gone: the list says `exists: False` as soon
        # as Home Assistant has dropped the dashboard, while the recorder
        # writes the deletion up to RECONCILE_DELAY later. Forgetting in
        # that gap was what uncovered the stale index on 2026-09-04, so
        # the wait here is for the history, and the list is read after.
        newest = await _wait_for_newest(socket, key, "dashboard deleted", RECORDING_WAIT)
        listed = (await socket.call("dashboard_history/dashboards"))["dashboards"]
        check(
            "the sacrificial dashboard is recorded as deleted",
            "dashboard deleted" in newest
            and any(d["key"] == key and not d["exists"] for d in listed),
            f"{newest!r}",
        )

        # A description on another dashboard, which the rewrite must carry.
        other = TARGET
        # Asked for without a cap on purpose. The default limit of 50 is
        # what left the check at the end of this section unable to fail;
        # the comment there says why.
        changes = (
            await socket.call(
                "dashboard_history/history", dashboard=other, limit=100_000
            )
        )["changes"]
        keepsake = "Diese Beschreibung muss die Umschreibung überleben"
        await socket.call(
            "dashboard_history/describe",
            revision=changes[0]["revision"],
            text=keepsake,
        )
        # What each recorded state IS, not how many there are. `forget`
        # rewrites every revision, so revisions cannot be compared across
        # it - but it copies each commit's message and time over verbatim,
        # so those two identify a state on both sides of the rewrite.
        before_states = [(c["timestamp"], c["message"]) for c in changes]

        facts = await socket.call("dashboard_history/forget", dashboard=key)
        check(
            "without confirm it counts what would be lost and writes nothing",
            facts.get("applied") is False and facts.get("states", 0) > 0,
            f"{facts.get('states')} states, revisions_change="
            f"{facts.get('revisions_change')}",
        )
        still_there = (await socket.call("dashboard_history/dashboards"))["dashboards"]
        check(
            "and the dashboard is still listed",
            any(d["key"] == key for d in still_there),
            key,
        )

        done = await socket.call(
            "dashboard_history/forget", dashboard=key, confirm=True
        )
        check(
            "with confirm the history is removed",
            done.get("applied") is True and done.get("removed", 0) > 0,
            f"{done.get('removed')} commits removed",
        )
        after = (await socket.call("dashboard_history/dashboards"))["dashboards"]
        check(
            "and it is gone from the list for good",
            not any(d["key"] == key for d in after),
            f"{len(listed)} -> {len(after)} dashboards",
        )
        check(
            "no history left to read",
            (await socket.call("dashboard_history/history", dashboard=key))["changes"]
            == [],
            "empty",
        )

        # The part that can go wrong silently.
        survivor = (
            await socket.call(
                "dashboard_history/history", dashboard=other, limit=100_000
            )
        )["changes"]
        # Counting the entries could not show this, for the same reason it
        # could not in `run_versions`: `history` answers with a default
        # limit of 50, this bench adds states to TARGET on every run, and
        # once it has reached fifty both sides read 50 whatever the rewrite
        # did to the history underneath. Both lists are asked for without a
        # cap now, and compared entry by entry: a state dropped anywhere in
        # the history changes the sequence, and no limit can swallow that.
        kept = [(c["timestamp"], c["message"]) for c in survivor]
        gap = next(
            (
                i
                for i, state in enumerate(before_states)
                if i >= len(kept) or kept[i] != state
            ),
            None,
        )
        check(
            "the other dashboard's states all came through the rewrite",
            kept == before_states,
            f"{len(before_states)} -> {len(kept)}"
            + ("" if gap is None else f", first difference at entry {gap}"),
        )
        check(
            "and the description written on it survived the rewrite",
            survivor[0]["description"] == keepsake,
            survivor[0]["description"] or "GONE",
        )
        check(
            "its revisions still resolve, new ones though they are",
            (
                await socket.call(
                    "dashboard_history/explain",
                    dashboard=other,
                    revision=survivor[0]["revision"],
                )
            ).get("error")
            is None,
            survivor[0]["revision"][:10],
        )

        # Take the keepsake back off. It served its purpose, and a check
        # that leaves a description behind leaves one more every run - four
        # had piled up before this was noticed.
        await socket.call(
            "dashboard_history/describe", revision=survivor[0]["revision"], text=""
        )


async def run_descriptions(access: str) -> None:
    """A description of one's own: written, read back, replaced, removed.

    The whole point is that the commit is untouched, so that is checked
    rather than assumed: a rewritten commit would invalidate every
    revision this tool hands out.
    """
    async with Socket(access) as socket:
        key = TARGET
        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        check("there is a change to describe", bool(changes), f"{len(changes)} changes")
        if not changes:
            return
        revision = changes[0]["revision"]
        text = "Vor dem Umbau der Heizungskarten — äöüß"

        result = await socket.call(
            "dashboard_history/describe", revision=revision, text=text
        )
        check("a description is accepted", result.get("applied") is True, str(result))

        newest = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ][0]
        check(
            "it comes back with the history, umlauts intact",
            newest["description"] == text,
            newest["description"],
        )
        check(
            "the revision is unchanged - the commit was not rewritten",
            newest["revision"] == revision,
            newest["revision"][:10],
        )
        check(
            "the automatic message is still there underneath it",
            newest["message"] == changes[0]["message"],
            newest["message"],
        )

        await socket.call(
            "dashboard_history/describe", revision=revision, text="Zweite Fassung"
        )
        replaced = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ][0]
        check(
            "a second description replaces the first",
            replaced["description"] == "Zweite Fassung",
            replaced["description"],
        )

        await socket.call("dashboard_history/describe", revision=revision, text="   ")
        emptied = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ][0]
        check(
            "emptying it removes the description rather than blanking it",
            emptied["description"] == "",
            repr(emptied["description"]),
        )

        bad = await socket.call(
            "dashboard_history/describe", revision="f" * 40, text="Nowhere"
        )
        check(
            "an unknown revision is refused, and says so",
            bad.get("applied") is False and "unknown revision" in bad.get("error", ""),
            str(bad),
        )


async def run_explanation(access: str) -> None:
    """The plain-language explanation, against real dashboards."""
    async with Socket(access) as socket:
        key = TARGET
        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        check(
            "there is a change with a state before it",
            len(changes) > 1,
            f"{len(changes)} changes",
        )
        result = await socket.call(
            "dashboard_history/explain", dashboard=key, revision=changes[0]["revision"]
        )
        check(
            "explain answers in shape",
            "groups" in result
            and "note" in result
            and "diff" in result
            and "error" not in result,
            str(sorted(result)),
        )
        # The diff was added to this answer on 2026-09-10 and nothing
        # reached it: `operations.py` imports Home Assistant, so the
        # pytest suite cannot load it, and the panel's own tests feed
        # themselves a diff written by hand. This is the only place that
        # can see the real one.
        diff = result.get("diff") or ""
        head = diff.splitlines()[:2]
        check(
            "the explanation carries a unified diff naming the dashboard",
            len(head) == 2
            and head[0] == f"--- before/{key}"
            and head[1] == f"+++ after/{key}",
            str(head) if head else "no diff at all",
        )
        check(
            "and that diff says what the words say - it is not empty",
            any(
                line.startswith(("+", "-"))
                and not line.startswith(("+++", "---"))
                for line in diff.splitlines()
            ),
            f"{len(diff)} characters",
        )
        # The oldest recorded state has nothing to compare against, and
        # answers the empty string rather than a diff against nothing.
        # Only where this page reaches that far back: `history` hands
        # out one page, and on a long history the oldest is not in it.
        first = [c for c in changes if not c.get("previous")]
        if first:
            oldest = await socket.call(
                "dashboard_history/explain", dashboard=key, revision=first[0]["revision"]
            )
            check(
                "the first recorded state answers with no diff, not with nothing",
                oldest.get("diff") == "" and "error" not in oldest,
                str(sorted(oldest)) + f" diff={oldest.get('diff')!r}",
            )
        else:
            # Said out loud rather than passed over. A page that does
            # not reach the beginning is the ordinary case on a long
            # history, and a check that quietly does not run is how a
            # run of green stops meaning anything.
            print(
                "  --   the first recorded state answers with no diff"
                f"  — not checked: no change without a predecessor in {len(changes)}"
            )
        named = [
            entry["text"] for group in result["groups"] for entry in group["entries"]
        ]
        check(
            "it either names something or admits it cannot - never both silent",
            bool(named) or "see the details" in result["note"],
            str(named[:3]) or result["note"],
        )
        for group in result["groups"]:
            check(
                f"the list for view {group['view']!r} is capped",
                len(group["entries"]) <= 12,
                f"{len(group['entries'])} entries, {group['more']} hidden",
            )

        # The change most in need of an explanation, and the one that used
        # to answer "did not exist at": a deletion, where the dashboard's
        # file has left the tree. Every deleted dashboard is asked, not
        # the first in the list: since the list stopped ending at a
        # thousand commits (2026-09-04) it begins with a probe that never
        # had a view, and for that one "cannot be described in terms of
        # cards" is the truth. None may answer with an error, and at least
        # one has to name the view it lost.
        deleted = [
            dashboard["key"]
            for dashboard in (await socket.call("dashboard_history/dashboards"))[
                "dashboards"
            ]
            if not dashboard["exists"]
        ]
        errors, named = [], []
        for key in deleted:
            gone = (await socket.call("dashboard_history/history", dashboard=key))[
                "changes"
            ]
            answer = await socket.call(
                "dashboard_history/explain", dashboard=key, revision=gone[0]["revision"]
            )
            if "error" in answer:
                errors.append(f"{key}: {answer['error']}")
            named += [
                f"{key}: {entry['text']}"
                for group in answer["groups"]
                for entry in group["entries"]
                if "deleted" in entry["text"]
            ]
        if deleted:
            check(
                "a deletion is explained rather than reported as an error",
                not errors and bool(named),
                str(errors[:2] or named[:2]),
            )


async def run_preview_explains(access: str) -> None:
    """What a person sees before pressing Apply."""
    async with Socket(access) as socket:
        key = TARGET
        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        before = changes[1]["revision"]
        preview = await socket.call(
            "dashboard_history/restore_state", dashboard=key, revision=before
        )
        check(
            "nothing is written without confirm",
            preview.get("applied") is False,
            str(preview.get("applied")),
        )
        check(
            "the preview carries words AND the diff, not one instead of the other",
            "explanation" in preview and "preview" in preview,
            str(sorted(preview)),
        )
        entries = [
            entry["text"]
            for group in preview.get("explanation", {}).get("groups", [])
            for entry in group["entries"]
        ]
        check(
            "and the words are in the future tense, since nothing has happened yet",
            not entries
            or all(
                "will be" in text or "comes back" in text or "goes back" in text
                or "moves back" in text
                for text in entries
            ),
            str(entries[:3]),
        )


async def run_moves(access: str) -> None:
    """A card that moved is not missing, over the real path.

    pytest settles the rule inside `analyze.py`. What it cannot reach is
    the path a person actually travels: Home Assistant saves, the
    recorder writes a commit, and the panel asks `deleted_since` what to
    offer. Every bug this project has found lived in exactly that gap.
    """
    key = "dh-move-check"
    a_card = {"type": "markdown", "content": "Stays where it is"}
    travels = {"type": "markdown", "content": "Travels between the views"}
    b_card = {"type": "markdown", "content": "Waits in the other view"}

    def state(a_cards, b_cards):
        return {
            "views": [
                {"path": "a", "title": "A", "cards": list(a_cards)},
                {"path": "b", "title": "B", "cards": list(b_cards)},
            ]
        }

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        # The exact key, never a prefix, and never deleted-then-created:
        # Home Assistant collapses that pair inside the debounce and the
        # recorder never sees the deletion.
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Move"
            )
            await asyncio.sleep(4)

        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config=state([a_card, travels], [b_card]),
        )
        await _wait_until_recorded(socket, key)
        before = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ][0]["revision"]

        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config=state([a_card], [b_card, travels]),
        )
        await _wait_until_recorded(socket, key)

        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        message = changes[0]["message"]
        check(
            "moving a card between views is recorded as a move",
            "moved" in message and "removed" not in message,
            f"{message!r}",
        )

        offered = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=before
        )
        check(
            "and nothing is offered back, because nothing is missing",
            offered["items"] == [],
            f"{[item['label'] for item in offered['items']]}"
            if offered["items"]
            else "no offer - the card is on the dashboard, elsewhere",
        )

        # The revision of the move itself, not the state before it:
        # `explain` is given the change, and working that out wrongly is
        # the trap decision 9 removed rather than signposted.
        words = await socket.call(
            "dashboard_history/explain", dashboard=key, revision=changes[0]["revision"]
        )
        said = [
            entry["text"] for group in words["groups"] for entry in group["entries"]
        ]
        check(
            "and the words say which view it went to",
            any('moved to "B"' in line for line in said),
            f"{said}",
        )

        # The control. Without it this section could not tell a working
        # rule from one that stopped offering anything at all.
        await socket.call(
            "lovelace/config/save", url_path=key, config=state([a_card], [b_card])
        )
        await _wait_until_recorded(socket, key)
        gone = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=before
        )
        check(
            "a card really deleted is still offered back",
            [item["label"] for item in gone["items"]] != [],
            f"{[item['label'] for item in gone['items']]}",
        )


async def run_undo(access: str) -> None:
    """Taking one change back while keeping the ones after it.

    pytest settles the arithmetic. What it cannot reach is the path a
    person travels: Home Assistant saves, the recorder commits, the
    panel asks, and only then does anything get written back.
    """
    key = "dh-undo-check"
    keep = {"type": "markdown", "content": "Untouched"}
    first = {"type": "markdown", "content": "Card one\n\nOriginal body"}
    edited = {"type": "markdown", "content": "Card one\n\nEdited body"}
    later = {"type": "markdown", "content": "Added afterwards"}

    fresh = {"type": "markdown", "content": "Brand new"}
    tail = {"type": "markdown", "content": "Saved after that"}

    def state(cards):
        return {"views": [{"path": "a", "title": "A", "cards": list(cards)}]}

    async def save(socket, cards):
        # The revision before the save, and then a wait for a *new* one
        # that holds what is live - `_wait_for_new_state`, not
        # `_wait_until_recorded`. On its own the second is true for a
        # moment after every save, before Home Assistant has applied it,
        # and this section then reads a revision belonging to the step
        # before. Measured on 2026-09-05: with a change left in the
        # recorder's debounce by the run before it, `the_edit` named a
        # commit of that earlier run and the undo put a card back that
        # this section never removed. Every state saved here differs
        # from the one before it, so the wait always has a commit coming.
        before = await socket.call("dashboard_history/history", dashboard=key, limit=1)
        rows = before["changes"]
        await socket.call(
            "lovelace/config/save", url_path=key, config=state(cards)
        )
        await _wait_for_new_state(
            socket, key, rows[0]["revision"] if rows else "", RECORDING_WAIT
        )

    async def newest(socket):
        answer = await socket.call("dashboard_history/history", dashboard=key)
        return answer["changes"][0]["revision"]

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Undo"
            )
            await asyncio.sleep(4)

        await save(socket, [keep, first])
        await save(socket, [keep, edited])
        the_edit = await newest(socket)
        await save(socket, [keep, edited, later])

        # `preview` left out: the row-open shape, which now answers
        # without the two YAML dumps a real preview costs (issue #5's
        # second half). It must still say enough to draw the row.
        answer = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=the_edit
        )
        check(
            "an edit two saves back is still exactly undoable",
            answer.get("available") is True,
            answer.get("reason", ""),
        )
        check(
            "the row-open shape carries no preview or explanation",
            "preview" not in answer and "explanation" not in answer,
            str(sorted(answer.keys())),
        )

        # The confirmation dialog's shape: the same call, `preview=True`.
        answer = await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=the_edit,
            preview=True,
        )
        check(
            "asked for a preview, the dialog's shape carries one",
            answer.get("applied") is False and bool(answer.get("preview")),
        )
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "the dashboard is untouched after a preview",
            live["views"][0]["cards"] == [keep, edited, later],
        )

        answer = await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=the_edit,
            confirm=True,
        )
        await asyncio.sleep(4)
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "the undo restores the old card and keeps the later one",
            live["views"][0]["cards"] == [keep, first, later],
            str(live["views"][0]["cards"]),
        )
        check(
            "the undo leaves exactly one copy, not two",
            len(live["views"][0]["cards"]) == 3,
        )

        # The control. Edit the same card twice, then ask for the first
        # edit back: there is no exact version left, and a tool that said
        # yes here would overwrite the second edit.
        await save(socket, [keep, first, later])
        await save(socket, [keep, edited, later])
        once = await newest(socket)
        await save(socket, [keep, {"type": "markdown", "content": "Card one\n\nThird body"}, later])
        answer = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=once
        )
        check(
            "a card edited again since refuses the undo",
            answer.get("available") is False
            and "changed again" in (answer.get("reason") or ""),
            answer.get("reason", ""),
        )

        # `equals_state_before` is what the panel drops its coarse "back
        # to the state before this change" button on, so a wrong answer
        # here either hides a real way back or offers two buttons that
        # look alike and are not. Both directions, because a flag that is
        # always true would pass one of them on its own.
        await save(socket, [keep, first, later])
        await save(socket, [keep, later])
        lone = await newest(socket)
        answer = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=lone
        )
        check(
            "one deletion, nothing since: the undo writes the whole old state",
            answer.get("available") is True
            and answer.get("equals_state_before") is True,
            f"available={answer.get('available')} "
            f"equals={answer.get('equals_state_before')} "
            f"{answer.get('reason', '')}",
        )

        await save(socket, [keep, first, later])
        await save(socket, [keep, later])
        mixed = await newest(socket)
        # A later save the undo leaves standing: the one way to "no" that
        # no future undo can reach. A renamed view title served here
        # until named settings became undoable (GitHub #28).
        await save(socket, [keep, later, fresh])
        the_add = await newest(socket)
        answer = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=mixed
        )
        check(
            "a change with a later save after it says so",
            answer.get("available") is True
            and answer.get("equals_state_before") is False,
            f"available={answer.get('available')} "
            f"equals={answer.get('equals_state_before')} "
            f"{answer.get('reason', '')}",
        )

        # The undo that *deletes*. Decision 15 calls this the first time
        # this tool removes a card, so it is checked against the exact
        # card list rather than against a count: what has to hold is that
        # the added card goes and the one saved after it stays.
        await save(socket, [keep, later, fresh, tail])
        answer = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=the_add
        )
        check(
            "an added card can be taken back away again",
            answer.get("available") is True,
            answer.get("reason", ""),
        )
        await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=the_add,
            confirm=True,
        )
        await asyncio.sleep(4)
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "the added card is gone and the later one is still there",
            live["views"][0]["cards"] == [keep, later, tail],
            str(live["views"][0]["cards"]),
        )


async def run_compare(access: str) -> None:
    """Comparing two arbitrary states, not necessarily adjacent ones."""
    key = "dh-compare-check"
    first = {"type": "markdown", "content": "First card"}
    second = {"type": "markdown", "content": "Second card"}
    third = {"type": "markdown", "content": "Third card"}

    def state(cards):
        return {"views": [{"path": "a", "title": "A", "cards": list(cards)}]}

    async def save(socket, cards):
        before = await socket.call("dashboard_history/history", dashboard=key, limit=1)
        rows = before["changes"]
        await socket.call(
            "lovelace/config/save", url_path=key, config=state(cards)
        )
        await _wait_for_new_state(
            socket, key, rows[0]["revision"] if rows else "", RECORDING_WAIT
        )

    async def newest(socket):
        answer = await socket.call("dashboard_history/history", dashboard=key)
        return answer["changes"][0]["revision"]

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        made_id = next(
            (entry["id"] for entry in listed if entry.get("url_path") == key), None
        )
        if made_id is None:
            made = await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Compare"
            )
            made_id = made["id"]
            await asyncio.sleep(4)

        await save(socket, [first])
        first_rev = await newest(socket)
        await save(socket, [first, second])
        middle_rev = await newest(socket)
        await save(socket, [first, second, third])
        newest_rev = await newest(socket)

        # Two non-adjacent, real revisions.
        answer = await socket.call(
            "dashboard_history/compare",
            dashboard=key,
            revision_a=first_rev,
            revision_b=newest_rev,
        )
        check(
            "a compare across two non-adjacent states names both additions",
            len(answer.get("groups", [])) == 1
            and len(answer["groups"][0]["entries"]) == 2,
            str(answer.get("groups")),
        )
        check("no error on two known revisions", "error" not in answer)
        check(
            "the answer echoes back which side is the older one",
            answer.get("revision_a") == first_rev
            and answer.get("revision_b") == newest_rev,
            str({k: answer.get(k) for k in ("revision_a", "revision_b")}),
        )
        check(
            "both real sides carry their own commit time",
            isinstance(answer.get("time_a"), int) and isinstance(answer.get("time_b"), int)
            and answer["time_a"] <= answer["time_b"],
            str({k: answer.get(k) for k in ("time_a", "time_b")}),
        )

        # The same pair, arguments the other way round - the panel does
        # not always know which of its two picks is older (a picked row
        # can outlive a refresh that dropped it from what is loaded), so
        # sending them in click order rather than chronological order
        # must produce the identical, correctly-oriented answer.
        reversed_answer = await socket.call(
            "dashboard_history/compare",
            dashboard=key,
            revision_a=newest_rev,
            revision_b=first_rev,
        )
        check(
            "argument order does not change which side ends up 'a'",
            reversed_answer.get("revision_a") == first_rev
            and reversed_answer.get("revision_b") == newest_rev
            and reversed_answer.get("groups") == answer.get("groups"),
            str(reversed_answer),
        )

        # One side is the current live state.
        answer = await socket.call(
            "dashboard_history/compare",
            dashboard=key,
            revision_a=middle_rev,
        )
        check(
            "against the current state, one addition shows up",
            len(answer.get("groups", [])) == 1
            and len(answer["groups"][0]["entries"]) == 1,
            str(answer.get("groups")),
        )
        check(
            "'current state' always lands as the newer side, argument slot aside",
            answer.get("revision_a") == middle_rev and answer.get("revision_b") is None
            and answer.get("time_b") is None,
            str({k: answer.get(k) for k in ("revision_a", "revision_b", "time_b")}),
        )
        check(
            "the real side of a 'current state' pair still carries its own "
            "commit time, not the 1970 fallback a missing one renders as",
            isinstance(answer.get("time_a"), int),
            str({k: answer.get(k) for k in ("time_a", "time_b")}),
        )

        # Identical content on both sides.
        answer = await socket.call(
            "dashboard_history/compare",
            dashboard=key,
            revision_a=newest_rev,
            revision_b=newest_rev,
        )
        check(
            "comparing a state against itself yields an empty diff",
            answer.get("diff", "x") == "",
            repr(answer.get("diff")),
        )

        # Both sides the current state: refused, not silently answered.
        answer = await socket.call("dashboard_history/compare", dashboard=key)
        check(
            "comparing 'now' against 'now' is refused",
            bool(answer.get("error")),
            str(answer),
        )

        # Unknown revision.
        answer = await socket.call(
            "dashboard_history/compare",
            dashboard=key,
            revision_a="0" * 40,
            revision_b=newest_rev,
        )
        check(
            "an unresolvable revision is named as the error, not silently empty",
            "unknown revision" in (answer.get("error") or ""),
            str(answer.get("error")),
        )

        # One side is the deletion row itself - the case `_state_at`
        # would have wrongly turned into an error (see task 1's aside).
        # `_wait_for_newest` hands back the newest history *message*, not
        # its revision (every other call site here only ever checks a
        # phrase against it) - the actual revision still has to come from
        # `history` once the message says the deletion has landed.
        await socket.call("lovelace/dashboards/delete", dashboard_id=made_id)
        await _wait_for_newest(socket, key, "dashboard deleted", RECORDING_WAIT)
        deletion_rev = await newest(socket)
        answer = await socket.call(
            "dashboard_history/compare",
            dashboard=key,
            revision_a=newest_rev,
            revision_b=deletion_rev,
        )
        check(
            "comparing against a dashboard's own deletion row is not an error",
            "error" not in answer,
            str(answer),
        )
        check(
            "the deletion shows up as removals, not a silently empty diff",
            len(answer.get("groups", [])) >= 1,
            str(answer.get("groups")),
        )


async def run_positions(access: str) -> None:
    """A position is an address, not an identity.

    Found on 2026-09-04. A view without a URL path is keyed by where it
    sits, and a section has nothing else at all - Home Assistant gives it
    neither path nor id. Delete the view in front of such a view, or drop
    a new one before it, and the same key names something else. Measured
    before the fix: the undo wrote a card onto a view nobody had touched,
    and in one case left the dashboard empty, both times behind a preview
    that read like any other undo.

    None of it was reachable from pytest, and every case here writes
    nothing - the refusal has to happen while the plan is made.
    """
    light = {"type": "markdown", "content": "# Licht"}
    weather = {"type": "markdown", "content": "# Wetter"}
    guest = {"type": "markdown", "content": "# Gast"}

    def sections(*blocks):
        return {
            "views": [
                {
                    "path": "home",
                    "title": "Home",
                    "type": "sections",
                    "sections": [dict(block) for block in blocks],
                }
            ]
        }

    async def ready(socket, key: str) -> None:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

    async def save(socket, key: str, config: dict) -> list:
        """Save, then wait for the recorder to move past what stood before.

        Counting entries was the first attempt and it does not hold:
        creating a dashboard records a state of its own, so the count is
        already where the wait wants it before the save is even seen.
        """
        await socket.call("lovelace/config/save", url_path=key, config=config)
        return await _wait_until_recorded(socket, key)

    async def undo_of_the_last_change(socket, key: str, before: dict, after: dict):
        await ready(socket, key)
        await save(socket, key, before)
        changes = await save(socket, key, after)
        return await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=changes[0]["revision"]
        )

    refused = (
        (
            "dh-position-gone",
            "a pathless view deleted before another is refused",
            {
                "views": [
                    {"title": "Home", "cards": [light]},
                    {"title": "Wetter", "cards": [weather]},
                ]
            },
            {"views": [{"title": "Wetter", "cards": [weather]}]},
            "URL path",
        ),
        (
            "dh-position-shifted",
            "a pathless view shifted by a deletion is refused",
            {
                "views": [
                    {"path": "a", "title": "Erd", "cards": [light]},
                    {"path": "b", "title": "Gaeste", "cards": [guest]},
                    {"title": "Home", "cards": [weather]},
                ]
            },
            {
                "views": [
                    {"path": "a", "title": "Erd", "cards": [light]},
                    {"title": "Home", "cards": [weather]},
                ]
            },
            "URL path",
        ),
        (
            "dh-position-pushed",
            "a view inserted before a pathless one is refused",
            {"views": [{"title": "Home", "cards": [weather]}]},
            {
                "views": [
                    {"path": "neu", "title": "Neu", "cards": [guest]},
                    {"title": "Home", "cards": [weather]},
                ]
            },
            "URL path",
        ),
    )

    async with Socket(access) as socket:
        for key, name, before, after, phrase in refused:
            answer = await undo_of_the_last_change(socket, key, before, after)
            check(
                name,
                answer.get("available") is False and phrase in (answer.get("reason") or ""),
                answer.get("reason", "the undo was offered"),
            )

        # The everyday case has to survive all of that: nothing moved, so
        # the position does mean the same view, and the undo stands.
        answer = await undo_of_the_last_change(
            socket,
            "dh-position-steady",
            {
                "views": [
                    {"path": "a", "title": "Erd", "cards": [light]},
                    {"title": "Home", "cards": [weather, guest]},
                ]
            },
            {
                "views": [
                    {"path": "a", "title": "Erd", "cards": [light]},
                    {"title": "Home", "cards": [guest]},
                ]
            },
        )
        check(
            "a card deleted from a pathless view that stayed put is still undoable",
            answer.get("available") is True,
            answer.get("reason", ""),
        )

        # Since GitHub #31, a section inserted before another is recognized
        # as an atomic `sections_list` step and cleanly undone, instead of
        # being refused as a rebuild (analogous to
        # `test_a_section_inserted_before_another_is_taken_out_again`).
        key = "dh-position-section"
        await ready(socket, key)
        changes = await save(
            socket, key, sections({"title": "Unten", "cards": [weather]})
        )
        changes = await save(
            socket,
            key,
            sections(
                {"title": "Neu", "cards": [guest]}, {"title": "Unten", "cards": [weather]}
            ),
        )
        answer = await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=changes[0]["revision"],
            confirm=True,
            expected_parked=[],
        )
        await asyncio.sleep(2)
        live = await socket.call("lovelace/config", url_path=key)
        titles = [s.get("title") for s in live["views"][0].get("sections") or []]
        check(
            "a section inserted before another is cleanly undone",
            answer.get("applied") is True and titles == ["Unten"],
            f"applied={answer.get('applied')!r}, titles={titles!r}, reason={answer.get('reason')!r}",
        )

        # And the other way back, which walks the same section index.
        key = "dh-position-putback"
        await ready(socket, key)
        changes = await save(
            socket,
            key,
            sections(
                {"title": "Oben", "cards": [light]},
                {"title": "Unten", "cards": [weather, guest]},
            ),
        )
        base = changes[0]["revision"]
        await save(
            socket,
            key,
            sections(
                {"title": "Neu", "cards": []},
                {"title": "Oben", "cards": [light]},
                {"title": "Unten", "cards": [weather]},
            ),
        )
        gone = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=base
        )
        answer = await socket.call(
            "dashboard_history/restore_deleted",
            dashboard=key,
            revision=base,
            position=0,
        )
        # Since GitHub #30 the card is parked in "Imported cards" rather
        # than refused - what stays true is the point of this check: it
        # never goes into the section that now stands at its old index.
        # Written and looked at, not only previewed: the preview says
        # where it would go, the live state says where it went.
        label = gone["items"][0]["label"] if gone.get("items") else ""
        before_write = await socket.call("lovelace/config", url_path=key)
        written = await socket.call(
            "dashboard_history/restore_deleted",
            dashboard=key,
            revision=base,
            position=0,
            confirm=True,
            expected_parked=[label],
        )
        await asyncio.sleep(2)
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "a card whose section was pushed along is parked, not filed in a stranger",
            bool(label)
            and not answer.get("error")
            and answer.get("parked") == [label]
            and written.get("applied") is True
            and live["views"][0].get("sections") == before_write["views"][0].get("sections")
            and live["views"][0].get("cards") == [guest],
            answer.get("error") or written.get("error")
            or f"parked={answer.get('parked')!r}, cards={live['views'][0].get('cards')!r}",
        )

        key = "dh-position-putback-steady"
        await ready(socket, key)
        changes = await save(
            socket, key, sections({"title": "Oben", "cards": [light, weather]})
        )
        base = changes[0]["revision"]
        await save(socket, key, sections({"title": "Oben", "cards": [light]}))
        answer = await socket.call(
            "dashboard_history/restore_deleted",
            dashboard=key,
            revision=base,
            position=0,
        )
        check(
            "a card still goes back into the section it came from",
            bool(answer.get("preview")) and not answer.get("error"),
            answer.get("error", ""),
        )


async def run_sections(access: str) -> None:
    """A whole section, offered and put back as one thing.

    W1 of the 2026-09-04 review, closed on 2026-09-09. Before it,
    `find_removed` knew "view" and "card" and nothing between them, so a
    deleted section arrived as a row of cards that each refused: the
    section a card names is not the one standing at that index any more.
    The panel was offering buttons that reliably fail.

    None of this is reachable from pytest. The proof lives in
    `restore._section_gap_holds`, which pytest covers - but whether the
    new kind survives `operations.async_deleted_since`, the WebSocket
    schema and the round trip back onto a live dashboard is exactly the
    kind of question that only a running Home Assistant answers. Every
    defect this project has found so far was in that gap.
    """
    key = "dh-sections-back"
    a = {"type": "markdown", "content": "# A"}
    b = {"type": "markdown", "content": "# B"}
    c = {"type": "markdown", "content": "# C"}
    d = {"type": "markdown", "content": "# D"}

    def sections(*blocks):
        return {
            "views": [
                {
                    "path": "home",
                    "title": "Home",
                    "type": "sections",
                    "sections": [dict(block) for block in blocks],
                }
            ]
        }

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

        async def save(config: dict) -> list:
            await socket.call("lovelace/config/save", url_path=key, config=config)
            return await _wait_until_recorded(socket, key)

        # The state to come back from. `history` answers newest first, so
        # this is the revision that still holds both sections - and taking
        # the newest entry *after* the deletion instead is the mistake
        # that makes `deleted_since` answer with nothing at all, because
        # from there nothing has gone.
        both = await save(sections({"cards": [a, b]}, {"cards": [c]}))
        base = both[0]["revision"]
        await save(sections({"cards": [c]}))

        gone = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=base
        )
        kinds = [item["kind"] for item in gone["items"]]
        offered = check(
            "a deleted section is offered as one item",
            kinds == ["section"],
            f"kinds={kinds}, labels={[i['label'] for i in gone['items']]}",
        )

        if offered:
            preview = await socket.call(
                "dashboard_history/restore_deleted", dashboard=key, revision=base, position=0
            )
            check(
                "and it previews without an error",
                bool(preview.get("preview")) and not preview.get("error"),
                preview.get("error", ""),
            )

            await socket.call(
                "dashboard_history/restore_deleted",
                dashboard=key,
                revision=base,
                position=0,
                confirm=True,
            )
            await asyncio.sleep(2)
            live = await socket.call("lovelace/config", url_path=key)
            standing = [
                [card["content"] for card in section["cards"]]
                for section in live["views"][0]["sections"]
            ]
            check(
                "and goes back into the gap it left",
                standing == [["# A", "# B"], ["# C"]],
                f"{standing}",
            )

        # Changed next door: since Vorhaben O (GitHub #31, Task 8) the
        # neighbour now in the alike section means a swap and a drag
        # across leave the same bytes. Instead of a whole-section refusal,
        # the cards are reported as single removed cards and their restore
        # parks them in "Imported cards".
        both = await save(sections({"cards": [a, b]}, {"cards": [c]}))
        base = both[0]["revision"]
        await save(sections({"cards": [c]}))
        await save(sections({"cards": [c, d]}))
        gone = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=base
        )
        kinds = [item["kind"] for item in gone.get("items", [])]
        check(
            "a changed neighbour turns the section into single card items",
            kinds == ["card", "card"],
            f"kinds={kinds}",
        )
        answer = await socket.call(
            "dashboard_history/restore_deleted", dashboard=key, revision=base, position=0
        )
        label = gone["items"][0]["label"] if gone.get("items") else ""
        check(
            "and restoring it parks rather than refusing with a neighbour error",
            bool(label)
            and not answer.get("error")
            and answer.get("parked") == [label],
            answer.get("error") or f"parked={answer.get('parked')!r}",
        )

        # A card of the deleted section found elsewhere counts as moved,
        # not as removed - so the section is not whole in the eyes of the
        # matching and no section item is made. Measured on 2026-09-09,
        # after a first draft of this check built exactly that state and
        # then wondered why the card anchor answered.
        both = await save(sections({"cards": [a, b]}, {"cards": [c]}))
        base = both[0]["revision"]
        await save(sections({"cards": [c, a]}))
        mixed = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=base
        )
        kinds = [item["kind"] for item in mixed["items"]]
        check(
            "a section whose card turned up elsewhere is not one item",
            "section" not in kinds,
            f"kinds={kinds}",
        )

        # Named, never by prefix: this instance holds other dh-* boards.
        listed = (await socket.call("lovelace/dashboards/list")) or []
        mine = next((e for e in listed if e.get("url_path") == key), None)
        if mine is not None:
            await socket.call(
                "lovelace/dashboards/delete", dashboard_id=mine["id"]
            )


async def run_parking(access: str) -> None:
    """A card whose section moved since is parked, and Home Assistant keeps it.

    Decision 26, GitHub #30. pytest proves the plan and the write; only a
    running Home Assistant shows that its backend stores and returns a
    sections view's `cards:` list unchanged, and that the refusal for a
    preview that no longer matches reaches the caller. What the editor
    then shows is decision 26's measurement, not this one's.
    """
    key = "dh-parking"
    old = {"type": "markdown", "content": "# Licht\nalt"}
    new = {"type": "markdown", "content": "# Licht\nneu"}
    other = {"type": "markdown", "content": "# Wetter"}

    def sections(*blocks):
        return {
            "views": [
                {
                    "path": "home",
                    "title": "Home",
                    "type": "sections",
                    "sections": [dict(block) for block in blocks],
                }
            ]
        }

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

        async def save(config: dict) -> list:
            await socket.call("lovelace/config/save", url_path=key, config=config)
            return await _wait_until_recorded(socket, key)

        await save(sections({"cards": [old, other]}))
        edited = await save(sections({"cards": [new, other]}))
        revision = edited[0]["revision"]
        await save(sections({"column_span": 2, "cards": []}, {"cards": [new, other]}))

        asked = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=revision
        )
        check(
            "an edit whose section moved since is undoable, parked",
            asked.get("available") is True and asked.get("parked") == ["markdown: Licht"],
            asked.get("reason") or f"parked={asked.get('parked')!r}",
        )

        stale = await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=revision,
            confirm=True,
            expected_parked=[],
        )
        check(
            "a confirmation that did not show the parking writes nothing",
            stale.get("available") is False and "preview" in (stale.get("reason") or ""),
            stale.get("reason", ""),
        )

        await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=revision,
            confirm=True,
            expected_parked=["markdown: Licht"],
        )
        await asyncio.sleep(2)
        live = await socket.call("lovelace/config", url_path=key)
        view = live["views"][0]
        check(
            "the old card lands in Imported cards, the edited one is gone",
            view.get("cards") == [old]
            and [s.get("cards") for s in view["sections"]] == [[], [other]],
            f"cards={view.get('cards')!r}, sections={view.get('sections')!r}",
        )

        # Saved once more through Home Assistant's API, untouched. This
        # shows the backend stores and returns the list as it is - not
        # what the editor does with it; decision 26 measured that in the
        # editor, and no API reaches it.
        await save(live)
        again = await socket.call("lovelace/config", url_path=key)
        check(
            "and Home Assistant keeps it across the next save",
            again["views"][0].get("cards") == [old],
            f"cards={again['views'][0].get('cards')!r}",
        )

        # Named, never by prefix: this instance holds other dh-* boards.
        listed = (await socket.call("lovelace/dashboards/list")) or []
        mine = next((e for e in listed if e.get("url_path") == key), None)
        if mine is not None:
            await socket.call("lovelace/dashboards/delete", dashboard_id=mine["id"])


async def run_settings(access: str) -> None:
    """Named settings, explained, counted and taken back (GitHub #28)."""
    key = "dh-settings"

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

        async def save(config: dict) -> dict:
            # The newest entry *after* this save - `_wait_for_new_state`,
            # not `_wait_until_recorded`, for the reason in `run_undo`'s
            # `save`: the latter is satisfied by the entry before, and
            # every check below hangs on the entry it returns. Every state
            # saved here differs from the one before it, so a commit is
            # always coming.
            rows = (
                await socket.call("dashboard_history/history", dashboard=key, limit=1)
            )["changes"]
            await socket.call("lovelace/config/save", url_path=key, config=config)
            changes = await _wait_for_new_state(
                socket, key, rows[0]["revision"] if rows else "", RECORDING_WAIT
            )
            return changes[0]

        async def undo(revision: str) -> tuple[dict, dict]:
            asked = await socket.call(
                "dashboard_history/undo_change", dashboard=key, revision=revision
            )
            if asked.get("available") is True:
                await socket.call(
                    "dashboard_history/undo_change",
                    dashboard=key,
                    revision=revision,
                    confirm=True,
                    expected_parked=[],
                )
                await asyncio.sleep(2)
            return asked, await socket.call("lovelace/config", url_path=key)

        # A view's icon: counted, explained by name, taken back.
        view = {"path": "home", "title": "Home", "icon": "mdi:home", "cards": []}
        await save({"views": [view]})
        entry = await save({"views": [{**view, "icon": "mdi:sofa"}]})
        check(
            "a setting-only save is counted",
            entry["message"].endswith("1 setting changed"),
            entry["message"],
        )
        told = await socket.call(
            "dashboard_history/explain", dashboard=key, revision=entry["revision"]
        )
        texts = [e["text"] for g in told["groups"] for e in g["entries"]]
        check(
            "and explained by name",
            texts == ['the setting "icon" was changed from "mdi:home" to "mdi:sofa"'],
            f"{texts}",
        )
        asked, live = await undo(entry["revision"])
        check("and undoable", asked.get("available") is True, asked.get("reason", ""))
        check(
            "and the icon goes back",
            live["views"][0].get("icon") == "mdi:home",
            f"{live['views'][0]!r}",
        )

        # The case issue #28 is about: a key in a strategy dashboard's
        # `strategy:` block. Only the running instance shows that a state
        # without `views:` is saved and handed back as such - the undo
        # must not slip in the empty list `apply_undo` keeps for itself.
        strategy = {"type": "original-states"}
        await save({"strategy": strategy})
        entry = await save({"strategy": {**strategy, "show_clock_card": False}})
        asked, live = await undo(entry["revision"])
        check(
            "a strategy key is taken back",
            asked.get("available") is True
            and "views" not in live
            and live.get("strategy") == strategy,
            f"{asked.get('reason', '')} {live!r}",
        )

        # 1 against true, which Python's == calls equal: the history line
        # must count it, and the undo must write rather than answer
        # "already taken back". The half of this in operations.py has no
        # pytest to reach it.
        await save({"views": [{**view, "max_columns": 1}]})
        entry = await save({"views": [{**view, "max_columns": True}]})
        check(
            "1 becoming true is counted as a setting",
            entry["message"].endswith("1 setting changed"),
            entry["message"],
        )
        asked, live = await undo(entry["revision"])
        standing = live["views"][0].get("max_columns")
        check(
            "and taken back to 1, not reported as already back",
            asked.get("available") is True and standing == 1 and standing is not True,
            f"{asked.get('reason', '')} max_columns={standing!r}",
        )

        listed = (await socket.call("lovelace/dashboards/list")) or []
        mine = next((e for e in listed if e.get("url_path") == key), None)
        if mine is not None:
            await socket.call("lovelace/dashboards/delete", dashboard_id=mine["id"])

async def run_badges(access: str) -> None:
    """A badge added beside a copy on another view, undone (GitHub #29)."""
    key = "dh-badges"
    sun = {"type": "entity", "entity": "sun.sun"}

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

        async def save(config: dict) -> list:
            # `_wait_for_new_state`, not `_wait_until_recorded`: see
            # `save` in `run_settings` (Vorhaben M) and in `run_undo`.
            rows = (
                await socket.call("dashboard_history/history", dashboard=key, limit=1)
            )["changes"]
            await socket.call("lovelace/config/save", url_path=key, config=config)
            return await _wait_for_new_state(
                socket, key, rows[0]["revision"] if rows else "", RECORDING_WAIT
            )

        other = {"path": "other", "title": "Other", "badges": [sun], "cards": []}
        await save({"views": [{"path": "home", "title": "Home", "badges": [], "cards": []}, other]})
        added = await save({"views": [{"path": "home", "title": "Home", "badges": [sun], "cards": []}, other]})
        entry = added[0]
        check(
            "a badge-only save is counted",
            entry["message"].endswith("1 badge changed"),
            entry["message"],
        )
        asked = await socket.call(
            "dashboard_history/undo_change", dashboard=key, revision=entry["revision"]
        )
        check(
            "and undoable although the same badge stands on another view",
            asked.get("available") is True,
            asked.get("reason", ""),
        )
        await socket.call(
            "dashboard_history/undo_change",
            dashboard=key,
            revision=entry["revision"],
            confirm=True,
            expected_parked=[],
        )
        await asyncio.sleep(2)
        live = await socket.call("lovelace/config", url_path=key)
        badges = [view.get("badges") for view in live["views"]]
        check(
            "and only the added one goes",
            badges == [[], [sun]],
            f"{badges}",
        )

        listed = (await socket.call("lovelace/dashboards/list")) or []
        mine = next((e for e in listed if e.get("url_path") == key), None)
        if mine is not None:
            await socket.call("lovelace/dashboards/delete", dashboard_id=mine["id"])



async def run_section_moves(access: str) -> None:
    """Sections swapped or added whole, named and undone as one thing (GitHub #31)."""
    key = "dh-section-moves"
    heading = {"type": "heading", "heading": "Oben"}
    a = {"type": "markdown", "content": "# A"}
    b = {"type": "markdown", "content": "# B"}
    c = {"type": "markdown", "content": "# C"}

    def sections(*blocks):
        return {
            "views": [
                {
                    "path": "home",
                    "title": "Home",
                    "type": "sections",
                    "sections": [{"type": "grid", "cards": list(block)} for block in blocks],
                }
            ]
        }

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

        async def save(config: dict) -> list:
            # `_wait_for_new_state`, not `_wait_until_recorded`: see
            # `save` in `run_settings` (Vorhaben M) and in `run_undo`.
            rows = (
                await socket.call("dashboard_history/history", dashboard=key, limit=1)
            )["changes"]
            await socket.call("lovelace/config/save", url_path=key, config=config)
            return await _wait_for_new_state(
                socket, key, rows[0]["revision"] if rows else "", RECORDING_WAIT
            )

        async def undo(revision: str) -> dict:
            rows = (
                await socket.call("dashboard_history/history", dashboard=key, limit=1)
            )["changes"]
            asked = await socket.call(
                "dashboard_history/undo_change", dashboard=key, revision=revision
            )
            if asked.get("available") is True:
                await socket.call(
                    "dashboard_history/undo_change",
                    dashboard=key,
                    revision=revision,
                    confirm=True,
                    expected_parked=[],
                )
                # The undo is a save of its own; the next `save` must not
                # mistake its row for the one it waits for.
                await _wait_for_new_state(socket, key, rows[0]["revision"], RECORDING_WAIT)
            return asked

        def standing(live: dict) -> list:
            return [
                [card.get("heading") or card.get("content") for card in section["cards"]]
                for section in live["views"][0]["sections"]
            ]

        await save(sections([heading, a], [b]))
        swapped = (await save(sections([b], [heading, a])))[0]
        check(
            "a swap of two sections is one move",
            swapped["message"].endswith("1 section moved"),
            swapped["message"],
        )
        asked = await undo(swapped["revision"])
        check("and undoable", asked.get("available") is True, asked.get("reason", ""))
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "and the sections stand as before",
            standing(live) == [["Oben", "# A"], ["# B"]],
            f"{standing(live)}",
        )

        grown = (
            await save(sections([heading, a], [b], [{"type": "heading", "heading": "Neu"}, c]))
        )[0]
        check(
            "an added section is one line",
            grown["message"].endswith("1 section added"),
            grown["message"],
        )
        asked = await undo(grown["revision"])
        check(
            "and undoing it is available", asked.get("available") is True, asked.get("reason", "")
        )
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "and takes it out again",
            standing(live) == [["Oben", "# A"], ["# B"]],
            f"{standing(live)}",
        )

        # Named, never by prefix: this instance holds other dh-* boards.
        listed = (await socket.call("lovelace/dashboards/list")) or []
        mine = next((e for e in listed if e.get("url_path") == key), None)
        if mine is not None:
            await socket.call("lovelace/dashboards/delete", dashboard_id=mine["id"])


async def run_section_parking(access: str) -> None:
    """A removed section is parked when the row changed since (GitHub #39).

    pytest proves the plan and the write; only a running Home Assistant
    shows that its backend stores and returns the view's `cards:` list
    unchanged, and that the confirming call reads `expected_parked`.
    """
    a = {"type": "markdown", "content": "A"}
    b = {"type": "markdown", "content": "B"}
    c = {"type": "markdown", "content": "C"}

    def sections(*blocks):
        return {
            "views": [
                {
                    "path": "home",
                    "title": "Home",
                    "type": "sections",
                    "sections": [{"type": "grid", "cards": list(block)} for block in blocks],
                }
            ]
        }

    async with Socket(access) as socket:

        async def ready(key: str) -> None:
            listed = (await socket.call("lovelace/dashboards/list")) or []
            if not any(entry.get("url_path") == key for entry in listed):
                await socket.call("lovelace/dashboards/create", url_path=key, title=key)
                await asyncio.sleep(3)

        async def newest(key: str) -> str:
            rows = (
                await socket.call("dashboard_history/history", dashboard=key, limit=1)
            )["changes"]
            return rows[0]["revision"] if rows else ""

        async def save(key: str, config: dict) -> list:
            # `_wait_for_new_state`, not `_wait_until_recorded`: see `save`
            # in `run_section_moves` - three saves in a row land in the
            # recorder's debounce otherwise.
            seen = await newest(key)
            await socket.call("lovelace/config/save", url_path=key, config=config)
            return await _wait_for_new_state(socket, key, seen, RECORDING_WAIT)

        async def undo(key: str, revision: str) -> dict:
            seen = await newest(key)
            asked = await socket.call(
                "dashboard_history/undo_change", dashboard=key, revision=revision
            )
            if asked.get("available") is True:
                await socket.call(
                    "dashboard_history/undo_change",
                    dashboard=key,
                    revision=revision,
                    confirm=True,
                    expected_parked=asked.get("parked", []),
                )
                # The undo is a save of its own; wait for its row.
                await _wait_for_new_state(socket, key, seen, RECORDING_WAIT)
            return asked

        async def drop(key: str) -> None:
            # Named, never by prefix: this instance holds other dh-* boards.
            listed = (await socket.call("lovelace/dashboards/list")) or []
            mine = next((e for e in listed if e.get("url_path") == key), None)
            if mine is not None:
                await socket.call("lovelace/dashboards/delete", dashboard_id=mine["id"])

        # -- undo -----------------------------------------------------------
        key = "dh-section-parking"
        await ready(key)
        await save(key, sections([a], [b]))
        removed = await save(key, sections([b]))
        revision = removed[0]["revision"]
        await save(key, sections([b], [c]))

        asked = await undo(key, revision)
        live = await socket.call("lovelace/config", url_path=key)
        # The section comes back as a real section at the end of the row
        # (GitHub #39), named by its own title - "section 1", it has no
        # heading - and where it went.
        check(
            "the undo of a removed section is available, parked",
            asked.get("available") is True and asked.get("parked") == ["section 1 (as the last section)"],
            asked.get("reason") or f"parked={asked.get('parked')!r}",
        )
        check(
            "the section is the last one, and cards: is untouched",
            [section["cards"] for section in live["views"][0]["sections"]] == [[b], [c], [a]]
            and not live["views"][0].get("cards"),
            f"sections={live['views'][0]['sections']!r}",
        )

        # The same change once more: the card is there, nothing is added.
        await undo(key, revision)
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "a second undo of the same change adds nothing",
            [section["cards"] for section in live["views"][0]["sections"]] == [[b], [c], [a]],
            f"sections={live['views'][0]['sections']!r}",
        )
        await drop(key)

        # -- put back -------------------------------------------------------
        # A section is only offered as one where today's view is exactly one
        # shorter than the recorded one; with two sections again (a new one
        # instead) `find_removed` offers its cards one by one, and those
        # already park since vorhaben L. A swap of the survivors is what
        # makes the gap unprovable.
        key = "dh-section-parking-putback"
        await ready(key)
        base = (await save(key, sections([a], [b], [c])))[0]["revision"]
        await save(key, sections([b], [c]))
        await save(key, sections([c], [b]))

        gone = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=base
        )
        item = gone["items"][0] if gone.get("items") else {}
        label = item.get("label", "")
        check("a lost section is offered as a section", item.get("kind") == "section", f"{item!r}")
        answer = await socket.call(
            "dashboard_history/restore_deleted", dashboard=key, revision=base, position=0
        )
        written = await socket.call(
            "dashboard_history/restore_deleted",
            dashboard=key,
            revision=base,
            position=0,
            confirm=True,
            # What the dialog showed, as the panel sends it back - the
            # label with where it went, not the bare one of the item.
            expected_parked=answer.get("parked", []),
        )
        await asyncio.sleep(2)
        live = await socket.call("lovelace/config", url_path=key)
        check(
            "and is put back as the last section",
            bool(label)
            and not answer.get("error")
            and answer.get("parked") == [label + " (as the last section)"]
            and written.get("applied") is True
            and [section["cards"] for section in live["views"][0]["sections"]] == [[c], [b], [a]],
            answer.get("error") or written.get("error")
            or f"parked={answer.get('parked')!r}, sections={live['views'][0]['sections']!r}",
        )
        await drop(key)


async def run_missing_grouped_by_view(access: str) -> None:
    """`deleted_since` names each item's view by its title, not its path.

    The panel groups the "still gone" list under one heading per view
    (vorhaben J, 2026-09-12) - the same heading the plain-language diff
    above it already uses for its own groups. That heading is a view's
    *title*; `view_path` alone would print the raw URL slug instead
    ("wohnzimmer" rather than "Wohnzimmer"), and would print nothing at
    all for a view with no path. None of this is reachable from pytest:
    the value only exists once `operations.async_deleted_since` has
    turned a `RemovedItem` into a WebSocket answer.
    """
    key = "dh-view-title-check"
    a = {"type": "markdown", "content": "# A"}
    b = {"type": "markdown", "content": "# B"}

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

        async def save(config: dict) -> list:
            await socket.call("lovelace/config/save", url_path=key, config=config)
            return await _wait_until_recorded(socket, key)

        both = await save(
            {
                "views": [
                    {"path": "erste", "title": "Erste Ansicht", "cards": [a]},
                    {"path": "zweite", "title": "Zweite Ansicht", "cards": [b]},
                ]
            }
        )
        base = both[0]["revision"]
        await save(
            {
                "views": [
                    {"path": "erste", "title": "Erste Ansicht", "cards": []},
                    {"path": "zweite", "title": "Zweite Ansicht", "cards": []},
                ]
            }
        )

        gone = await socket.call(
            "dashboard_history/deleted_since", dashboard=key, revision=base
        )
        titles = {item["label"]: item["view_title"] for item in gone["items"]}
        check(
            "each missing card names the title of the view it came from",
            all(
                title in ("Erste Ansicht", "Zweite Ansicht") for title in titles.values()
            )
            and len(set(titles.values())) == 2,
            f"titles={titles}",
        )

        # Named, never by prefix: this instance holds other dh-* boards.
        listed = (await socket.call("lovelace/dashboards/list")) or []
        mine = next((e for e in listed if e.get("url_path") == key), None)
        if mine is not None:
            await socket.call(
                "lovelace/dashboards/delete", dashboard_id=mine["id"]
            )


async def run_paging(access: str) -> None:
    """Paging by commit cursor.

    Out of pytest's reach: `async_history` imports Home Assistant. And
    the question only arises on a history longer than one page.
    """
    key = "dh-paging-check"

    async def save(socket, index: int):
        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config={"views": [{"path": "p", "title": f"Stand {index}", "cards": []}]},
        )
        # Not `_wait_for_history_to_move`: after the first run the
        # dashboard is back on "Stand 0" (restored below), so the first
        # save of the next run changes nothing, and waiting for movement
        # would sit out RECORDING_WAIT. `same_as_now` is true at once for
        # a save that changed nothing - the shape `run_undo` uses.
        await _wait_until_recorded(socket, key)

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Paging"
            )
            await asyncio.sleep(4)
        for index in range(5):
            await save(socket, index)

        first = await socket.call("dashboard_history/history", dashboard=key, limit=2)
        check(
            "a page carries a cursor to the next one",
            len(first["changes"]) == 2 and bool(first.get("next_cursor")),
            str(first.get("next_cursor"))[:12],
        )
        second = await socket.call(
            "dashboard_history/history",
            dashboard=key,
            limit=2,
            before=first["next_cursor"],
        )
        seen_first = {c["revision"] for c in first["changes"]}
        seen_second = {c["revision"] for c in second["changes"]}
        check(
            "the second page repeats nothing from the first",
            not (seen_first & seen_second) and len(seen_second) == 2,
            f"{len(seen_first)} + {len(seen_second)}, overlap {len(seen_first & seen_second)}",
        )
        everything = await socket.call(
            "dashboard_history/history", dashboard=key, limit=1000
        )
        check(
            "the last page says there is nothing older",
            everything.get("next_cursor") is None,
            str(everything.get("next_cursor")),
        )
        combined = [c["revision"] for c in first["changes"] + second["changes"]]
        first_four = [c["revision"] for c in everything["changes"]][:4]
        check(
            "the two pages together are the history's first four, in order",
            combined == first_four,
            f"{combined} vs {first_four}",
        )

        # The badge must not depend on how far somebody has paged.
        # `everything` above is the whole history already - proven by its
        # `next_cursor` being None - so the oldest entry is its last one.
        oldest = everything["changes"][-1]["revision"]
        await socket.call(
            "dashboard_history/create_version",
            dashboard=key,
            revision=oldest,
            level="major",
            title="Der alte Stand",
        )
        restored = await socket.call(
            "dashboard_history/restore_state",
            dashboard=key,
            revision=oldest,
            confirm=True,
        )
        await _wait_until_recorded(socket, key)
        narrow = await socket.call("dashboard_history/history", dashboard=key, limit=1)
        names = [v["name"].split("/")[-1] for v in narrow.get("matching_versions", [])]
        check(
            "a matching version is reported even from outside the window",
            restored.get("applied") is True and "v1.0.0" in names,
            f"applied={restored.get('applied')} matching={names}",
        )

        listing = await socket.call("dashboard_history/versions", dashboard=key)
        names = [v["name"].split("/")[-1] for v in listing.get("versions", [])]
        check(
            "every version of a dashboard is listed, newest number first",
            bool(names) and names == sorted(
                names,
                key=lambda n: [int(p) for p in n.lstrip("v").split(".")],
                reverse=True,
            ),
            str(names),
        )
        check(
            "the listing says which version the dashboard holds right now",
            any(v.get("same_as_now") for v in listing.get("versions", [])),
            str([(v["name"].split("/")[-1], v.get("same_as_now"))
                 for v in listing.get("versions", [])]),
        )


async def run_live_updates(access: str) -> None:
    """The panel is told when the history has grown - and only then.

    The panel used to reload the moment a service returned, which is
    before the recorder has written anything: measured on 2026-09-03,
    restore_state answered after 26 ms and the commit landed 150 ms
    later. In that window the newest recorded entry is the state that was
    just replaced, so nothing matches the live configuration and the page
    shows no current state at all.
    """
    key = "dh-live-check"
    same = {
        "views": [
            {"path": "p", "title": "P", "cards": [{"type": "markdown", "content": "one"}]}
        ]
    }
    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        # The exact key, never a prefix, and never deleted-then-created.
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Live"
            )
            await asyncio.sleep(4)
        await socket.call("lovelace/config/save", url_path=key, config=same)
        await _wait_until_recorded(socket, key)

        await socket.call("subscribe_events", event_type=EVENT_HISTORY_UPDATED)

        changed = json.loads(json.dumps(same))
        changed["views"][0]["cards"].append(
            {"type": "markdown", "content": f"two {time.time()}"}
        )
        await socket.call("lovelace/config/save", url_path=key, config=changed)
        seen = await socket.wait_for_event(EVENT_HISTORY_UPDATED, 10)
        check(
            "a recorded change is announced on the bus",
            seen is not None,
            str(seen and seen.get("data")),
        )
        if seen:
            named = (seen.get("data") or {}).get("dashboards") or []
            check(
                "and the announcement names the dashboard that changed",
                key in named,
                f"{named}",
            )

        # The control, and the reason this section can fail at all: saving
        # the very same configuration writes no commit, so there is
        # nothing to announce. A panel that reloaded on every save would
        # pass every check above and still be wrong.
        await socket.call("lovelace/config/save", url_path=key, config=changed)
        again = await socket.wait_for_event(EVENT_HISTORY_UPDATED, 6)
        check(
            "a save that changes nothing announces nothing",
            again is None,
            "silent"
            if again is None
            else f"announced anyway: {again.get('data')}",
        )


async def run_versions(access: str) -> None:
    """Versions of one dashboard: counting up, marking, going back.

    The interesting part is that nothing here writes a commit. A version
    marks a state that is already recorded, so the history must be
    exactly as long afterwards as it was before.
    """
    async with Socket(access) as socket:
        key = TARGET
        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        check(
            "there are two states, so one can be marked that is not the newest",
            len(changes) > 1,
            f"{len(changes)} changes",
        )
        if len(changes) < 2:
            return
        # The newest recorded revision, not the number of entries. See the
        # check further down that uses it.
        newest_before = changes[0]["revision"]
        # The second-newest, deliberately. The newest is also this
        # dashboard's HEAD state, so a version placed there proves nothing:
        # an implementation that ignored the revision entirely and tagged
        # the newest state would pass every check below. The trap this
        # section exists to guard is exactly that fallback.
        revision = changes[1]["revision"]

        # Socket.call raises on a WebSocket error, and an unregistered
        # command is one. Guarded so a missing or misregistered command
        # reports a failed check instead of taking the whole run down with
        # a traceback - the same shape the other checks in this file use.
        try:
            offered = await socket.call(
                "dashboard_history/next_versions", dashboard=key
            )
        except RuntimeError as err:
            check("the next_versions command answers", False, str(err))
            return
        candidates = offered.get("candidates", {})
        check(
            "three candidates are offered, patch among them",
            set(candidates) == {"patch", "minor", "major", "current"},
            str(candidates),
        )

        made = await socket.call(
            "dashboard_history/create_version",
            dashboard=key,
            level="patch",
            title="Prüflauf äöüß",
            description="Von run_checks angelegt.",
            revision=revision,
        )
        created = made.get("created")
        check(
            "the patch candidate is what gets created",
            created == candidates.get("patch"),
            f"{created} vs {candidates.get('patch')}",
        )
        if not created:
            return

        listed = (await socket.call("dashboard_history/versions", dashboard=key))[
            "versions"
        ]
        mine = [v for v in listed if v["name"] == created]
        check("it comes back in the list", len(mine) == 1, str(listed))
        check(
            "with its title, umlauts intact",
            bool(mine) and mine[0]["title"] == "Prüflauf äöüß",
            str(mine[:1]),
        )
        check(
            "pointing at the state it was made from",
            bool(mine) and mine[0]["revision"] == revision,
            str(mine[:1]),
        )

        after = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        # Counting the entries could not show this. `history` answers with
        # a default limit of 50, and this bench adds states to TARGET on
        # every run - once a dashboard has reached fifty, both sides are
        # 50 and the check passes no matter what marking did. A limit
        # cannot hide the newest revision, though: a commit written here
        # would put a different one at the top of the list.
        check(
            "marking wrote no commit - the newest recorded state is unchanged",
            after[0]["revision"] == newest_before,
            f"{newest_before[:10]} -> {after[0]['revision'][:10]}",
        )
        check(
            "the marked change names its version",
            created in [v["name"] for v in after[1].get("versions", [])],
            str(after[1].get("versions")),
        )

        # The whole point of the namespace: the name is a revision.
        preview = await socket.call(
            "dashboard_history/restore_state", dashboard=key, revision=created
        )
        check(
            "a version name works as a revision",
            "unknown revision" not in preview.get("error", ""),
            str(preview.get("error", "no error"))[:120],
        )

        again = await socket.call("dashboard_history/next_versions", dashboard=key)
        check(
            "the next patch counts up from the one just made",
            again.get("candidates", {}).get("current") == created,
            str(again.get("candidates")),
        )

        bad = await socket.call(
            "dashboard_history/create_version",
            dashboard=key,
            level="enormous",
            title="Nowhere",
        )
        check(
            "an unknown level is refused, and says so",
            bad.get("created") is None and "unknown level" in bad.get("error", ""),
            str(bad),
        )

        # Without a revision the store would fall back to HEAD, and HEAD
        # is whichever dashboard was saved last - one repository holds
        # them all. Measured before this plan was written: it tags a
        # stranger's commit, and the version is then invisible in this
        # dashboard's history for good.
        # The fixture that lets the check below fail. Without it both
        # sides of that comparison were the same commit: TARGET is
        # normally the dashboard saved last, so the repository's HEAD and
        # TARGET's own newest state coincided, and the old fallback to
        # HEAD - the very bug the check is named after - would have
        # passed here unnoticed. A dashboard of its own, saved *after*
        # TARGET's last save, puts a stranger's commit at HEAD.
        #
        # And it is asserted rather than assumed. If the save did not
        # land, or landed on the same commit, the check below is back to
        # comparing something with itself, and that has to be visible in
        # the run rather than hidden in it.
        stranger = "dh-head-check"
        for existing in (await socket.call("lovelace/dashboards/list")) or []:
            # By the exact key, never by a prefix. On 2026-09-01 a prefix
            # match in this file swept up a dashboard somebody was
            # working in, because the prefix was a prefix of that one too.
            if existing.get("url_path") == stranger:
                try:
                    await socket.call(
                        "lovelace/dashboards/delete", dashboard_id=existing["id"]
                    )
                except RuntimeError:
                    pass
        await socket.call(
            "lovelace/dashboards/create", url_path=stranger, title="DH Head"
        )
        await socket.call(
            "lovelace/config/save",
            url_path=stranger,
            config={"views": [{"path": "h", "title": "H", "cards": [{"type": "map"}]}]},
        )
        await _wait_until_recorded(socket, stranger)
        mine = (await socket.call("dashboard_history/history", dashboard=key))["changes"]
        theirs = (await socket.call("dashboard_history/history", dashboard=stranger))[
            "changes"
        ]
        at_head = theirs[0]["revision"] if theirs else None
        foreign = bool(at_head) and bool(mine) and at_head != mine[0]["revision"]
        check(
            "a stranger's save sits at HEAD, so the next check can fail",
            foreign,
            f"HEAD at {at_head[:10]}, {key} newest at {mine[0]['revision'][:10]}"
            if foreign
            else "HEAD and this dashboard's newest state are the same commit - "
            "the check below is comparing something with itself",
        )

        loose = await socket.call(
            "dashboard_history/create_version",
            dashboard=key,
            level="minor",
            title="Ohne Revision",
        )
        placed = loose.get("created")
        check("a version without a revision is still created", bool(placed), str(loose))
        if placed:
            newest = (await socket.call("dashboard_history/versions", dashboard=key))[
                "versions"
            ]
            mark = next((v for v in newest if v["name"] == placed), None)
            history = (await socket.call("dashboard_history/history", dashboard=key))[
                "changes"
            ]
            # Three sides, not two, and the third is the point: the
            # version must sit on this dashboard's newest state *and* not
            # on HEAD, which the fixture above has just made a stranger's
            # commit. The fallback this guards against would land exactly
            # there, and the version would then never appear in this
            # dashboard's history at all - list_changes walks only the
            # paths the dashboard touched.
            check(
                "and it lands on this dashboard's own newest state, not on HEAD",
                bool(mark)
                and mark["revision"] == history[0]["revision"]
                and mark["revision"] != at_head,
                f"{mark and mark['revision'][:10]} vs {history[0]['revision'][:10]}"
                f" for {key}, HEAD at {at_head and at_head[:10]}",
            )

        # Taken down by its own id, never by a prefix. Its history stays -
        # nothing in a check script deletes history - so HEAD stays
        # foreign for the service checks below, which ask the same thing
        # through the other skin.
        made = await socket.call("lovelace/dashboards/list")
        leftover = next((d["id"] for d in made if d["url_path"] == stranger), None)
        if leftover:
            try:
                await socket.call(
                    "lovelace/dashboards/delete", dashboard_id=leftover
                )
            except RuntimeError:
                pass
            # Waited out, not left pending. A deletion is noticed by the
            # reconcile, ten seconds later, and a run that ends before
            # that leaves the burst to collide with the *next* run's
            # first checks - measured on 2026-09-03, where exactly such a
            # collision was recorded as one commit reading "2 removed"
            # and cost two runs to understand. Fifteen seconds here buys
            # an instance that is settled when the run ends.
            await asyncio.sleep(RECONCILE_WAIT)

        # The services layer, not the WebSocket one. Both are thin skins
        # over the same operations, and the point of that design is that
        # they cannot drift - which holds only if both are exercised.
        # services.py passes its arguments positionally, so a reordering
        # there would be invisible to every check above this line.
        offered_by_service = await socket.call(
            "call_service",
            domain="dashboard_history",
            service="next_versions",
            service_data={"dashboard": key},
            return_response=True,
        )
        service_candidates = offered_by_service["response"].get("candidates", {})
        check(
            "the next_versions service answers like the command",
            set(service_candidates) == {"patch", "minor", "major", "current"},
            str(service_candidates),
        )

        made_by_service = await socket.call(
            "call_service",
            domain="dashboard_history",
            service="create_version",
            service_data={
                "dashboard": key,
                "level": "patch",
                "title": "Über den Dienst angelegt",
                "description": "Beweist die Reihenfolge der Argumente.",
            },
            return_response=True,
        )
        by_service = made_by_service["response"].get("created")
        check(
            "the create_version service creates the patch candidate",
            by_service == service_candidates.get("patch"),
            f"{by_service} vs {service_candidates.get('patch')}",
        )
        if not by_service:
            return

        # The title has to have landed in the title. A positional slip in
        # services.py would put it in the description or the level and
        # still answer with a plausible name.
        listed_by_service = await socket.call(
            "call_service",
            domain="dashboard_history",
            service="versions",
            service_data={"dashboard": key},
            return_response=True,
        )
        service_mark = next(
            (
                v
                for v in listed_by_service["response"]["versions"]
                if v["name"] == by_service
            ),
            None,
        )
        check(
            "the versions service puts the title in the title",
            bool(service_mark)
            and service_mark["title"] == "Über den Dienst angelegt",
            str(service_mark),
        )

        # Every version in the installation, not one dashboard's. The only
        # call in this file that leaves the dashboard out, and so the only
        # one that would catch a filter applied when none was asked for.
        everywhere = await socket.call("dashboard_history/versions")
        names = [v["name"] for v in everywhere["versions"]]
        own = [
            v["name"]
            for v in (
                await socket.call("dashboard_history/versions", dashboard=key)
            )["versions"]
        ]
        check(
            "versions without a dashboard answers across all of them",
            by_service in names and set(own) <= set(names),
            f"{len(names)} in total, {len(own)} for this dashboard",
        )


async def run_retitle(access: str) -> None:
    """Giving an existing version new words, without moving it.

    The condition this was built under is the one `pytest` can state but
    not demonstrate: the order must not change. `list_versions` orders
    by the time the tag was made, so a rebuilt tag carrying a fresh time
    would send a corrected typo to the top of the list. Checked here
    against a real installation because the whole way in - the
    WebSocket command, the schema, the argument order in `services.py` -
    is the part plain pytest cannot reach.
    """
    async with Socket(access) as socket:
        key = TARGET

        async def listed(dash: str) -> list:
            return (
                await socket.call("dashboard_history/versions", dashboard=dash)
            )["versions"]

        async def one(dash: str, name: str):
            """One version of one dashboard, by name, or None."""
            return next((v for v in await listed(dash) if v["name"] == name), None)

        async def rename(dash: str, name: str, title: str, description: str = ""):
            return await socket.call(
                "dashboard_history/retitle_version",
                dashboard=dash,
                name=name,
                title=title,
                description=description,
            )

        before = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        marks = await listed(key)
        if not check(
            "this dashboard has a version to rename", bool(marks), str(len(marks))
        ):
            return
        # One with words in it. A lightweight tag somebody left in the
        # repository has none, and the refusal for it is checked below.
        target = next((v for v in marks if v["annotated"]), None)
        if not check("one of them is annotated", bool(target), str(marks[:1])):
            return
        was = dict(target)

        try:
            answer = await rename(
                key, was["name"], "Umbenannt im Prüflauf äöüß", "Die Nummer bleibt."
            )
        except RuntimeError as err:
            check("the retitle_version command answers", False, str(err))
            return
        check(
            "the words are reported back as applied",
            answer.get("applied") is True
            and answer.get("title") == "Umbenannt im Prüflauf äöüß"
            and answer.get("description") == "Die Nummer bleibt.",
            str(answer),
        )

        after = await listed(key)
        now = next((v for v in after if v["name"] == was["name"]), None)
        check(
            "reading it back gives the new words",
            bool(now)
            and now["title"] == "Umbenannt im Prüflauf äöüß"
            and now["description"] == "Die Nummer bleibt.",
            str(now),
        )
        # The three things that must not have moved. The timestamp is the
        # one the list is ordered by; the revision is the state the
        # version marks; the name is what a script addresses it by. The
        # answer has to agree with the list, or a caller would need a
        # second read to trust it.
        check(
            "the mark, the time and the name are where they were",
            bool(now)
            and (now["revision"], now["timestamp"])
            == (was["revision"], was["timestamp"])
            == (answer.get("revision"), answer.get("timestamp")),
            f"{now} vs {was} vs {answer}",
        )
        order_before = [v["name"] for v in marks]
        order_after = [v["name"] for v in after]
        check(
            "the version list is in the same order as before",
            order_after == order_before,
            f"{len(order_after)} versions, first {order_after[:3]}",
        )
        # And nothing was recorded. A version marks a state; new words
        # about it are not a new state.
        again = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        check(
            "renaming writes no change to the history",
            len(again) == len(before)
            and (not again or again[0]["revision"] == before[0]["revision"]),
            f"{len(again)} vs {len(before)}",
        )

        # A version a routine made keeps its badge. The marker lives in
        # the first line of the stored description and is stripped before
        # the panel sees it, so this is the check that a rename neither
        # drops it nor leaks it into somebody's own words - and the day
        # mark reads that same flag to know which days are already
        # marked.
        #
        # Looked for across the whole installation rather than on the
        # dashboard this phase works on: the bench's main dashboard is
        # the one every other phase makes versions on by hand, and after
        # a few hundred of those it has no automatic one left to find.
        # The dashboard it does turn up on is derived from the name - a
        # version is `<key>/vX.Y.Z`, so the key is everything before the
        # last slash.
        every = (await socket.call("dashboard_history/versions"))["versions"]
        automatic = next((v for v in every if v["automatic"]), None)
        if automatic is None:
            check(
                "an automatic version exists somewhere to try it on",
                False,
                f"none among {len(every)}",
            )
        else:
            owner = automatic["name"].rsplit("/", 1)[0]
            kept = await rename(
                owner, automatic["name"], "Vor dem Umbau", "Eigene Worte."
            )
            reread = await one(owner, automatic["name"])
            check(
                "an automatic version keeps its badge when renamed",
                kept.get("applied") is True
                and kept.get("automatic") is True
                and bool(reread)
                and reread["automatic"] is True
                and reread["title"] == "Vor dem Umbau"
                and reread["description"] == "Eigene Worte.",
                f"{kept} / {reread}",
            )
            # And put back what it said. This one version belongs to
            # another phase's dashboard - `run_milestones` checks that a
            # floor is titled after the day it marks - and a check that
            # quietly spoils the bench for the next one is the failure
            # mode this file has already been repaired for once.
            await rename(
                owner,
                automatic["name"],
                automatic["title"],
                automatic["description"],
            )
            back = await one(owner, automatic["name"])
            check(
                "and the words it had can be put back exactly",
                bool(back)
                and (back["title"], back["description"], back["automatic"])
                == (automatic["title"], automatic["description"], True),
                f"{back} vs {automatic}",
            )

        # An empty title is refused rather than accepted. A version
        # without a name is a row nobody can pick out of a list again,
        # and leaving a field blank is not a way of saying anything.
        empty = await rename(key, was["name"], "   ")
        check(
            "an empty title is refused with a sentence",
            empty.get("applied") is False and "title" in (empty.get("error") or ""),
            str(empty),
        )

        # Another dashboard's version cannot be reached through this
        # dashboard's key. `_owns` in the store decides that, so the
        # refusal names the dashboard rather than pretending the version
        # does not exist.
        foreign = next(
            (v["name"] for v in every if not v["name"].startswith(f"{key}/")),
            None,
        )
        if foreign is None:
            check("another dashboard has a version to try it on", False, "none listed")
        else:
            refused = await rename(key, foreign, "Sollte nicht durchgehen")
            check(
                "a version of another dashboard is not reachable from this key",
                refused.get("applied") is False
                and key in (refused.get("error") or ""),
                str(refused),
            )

        # The services skin over the same operation. `services.py` hands
        # its arguments over positionally, so a reordering there would be
        # invisible to every check above this line - the same trap
        # `run_versions` names for `create_version`.
        by_service = await socket.call(
            "call_service",
            domain="dashboard_history",
            service="retitle_version",
            service_data={
                "dashboard": key,
                "name": was["name"],
                "title": "Über den Dienst umbenannt",
                "description": "Beweist die Reihenfolge der Argumente.",
            },
            return_response=True,
        )
        told = by_service["response"]
        settled = await one(key, was["name"])
        check(
            "the retitle_version service puts the title in the title",
            told.get("applied") is True
            and bool(settled)
            and settled["title"] == "Über den Dienst umbenannt"
            and settled["description"] == "Beweist die Reihenfolge der Argumente.",
            f"{told} / {settled}",
        )


async def run_remove_version(access: str) -> None:
    """Taking a version's mark away, with the state left standing.

    Everything plain pytest cannot reach is in here: the WebSocket
    command, the schema, the argument order in `services.py`, and the
    two-step shape of a preview followed by a confirmation. Every fault
    this project has found so far lived in exactly that layer.

    It brings its own version and takes it away again, so the bench is
    left as it was found. That matters here more than usually: the
    checks below this one read the history of the same dashboard, and a
    check that eats a version other checks rely on turns a real failure
    into a puzzle about which check ran first.
    """
    async with Socket(access) as socket:
        key = TARGET

        async def listed() -> list:
            return (
                await socket.call("dashboard_history/versions", dashboard=key)
            )["versions"]

        async def remove(name: str, **extra):
            return await socket.call(
                "dashboard_history/remove_version",
                dashboard=key,
                name=name,
                **extra,
            )

        async def unversioned() -> int:
            listing = await socket.call("dashboard_history/dashboards")
            return next(d["unversioned"] for d in listing["dashboards"] if d["key"] == key)

        changes = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        if not check("this dashboard has a state to mark", bool(changes), str(len(changes))):
            return
        before = {v["name"] for v in await listed()}
        made = await socket.call(
            "dashboard_history/create_version",
            dashboard=key,
            level="patch",
            title="Aufgehoben im Prüflauf äöüß",
            description="Diese Version wird gleich wieder entfernt.",
            revision=changes[0]["revision"],
        )
        name = made.get("created")
        if not check("a version to remove was made", bool(name), str(made)):
            return

        check(
            "the newest state carries the version just made, so nothing is unversioned",
            await unversioned() == 0,
            str(await unversioned()),
        )

        # The preview: the words, and nothing changed by asking.
        facts = await remove(name)
        check(
            "the preview answers with the version's own words",
            facts.get("applied") is False
            and facts.get("title") == "Aufgehoben im Prüflauf äöüß"
            and facts.get("description") == "Diese Version wird gleich wieder entfernt."
            and facts.get("revision") == changes[0]["revision"],
            str(facts),
        )
        check(
            "and says the number would come free",
            facts.get("highest") is True,
            str(facts.get("highest")),
        )
        check(
            "and the version is still there after asking",
            name in {v["name"] for v in await listed()},
            name,
        )

        # The fence, from the outside: another dashboard's namespace.
        refused = await remove("someone-else/v1.0.0")
        check(
            "a version of another dashboard is refused with a sentence",
            refused.get("applied") is False
            and "not a version of" in str(refused.get("error", "")),
            str(refused),
        )
        unknown = await remove(f"{key}/v99.99.99")
        check(
            "and so is one that does not exist",
            unknown.get("applied") is False
            and "unknown version" in str(unknown.get("error", "")),
            str(unknown),
        )

        # And the removal itself.
        done = await remove(name, confirm=True)
        check(
            "confirming takes the version away",
            done.get("applied") is True and done.get("name") == name,
            str(done),
        )
        # `_versions_settled` already returns bare names, not the
        # dashboard-history/versions dicts `listed()` yields - the same
        # shape `run_daily_switch` above compares two reads of it by.
        after = await _versions_settled(socket, key)
        check(
            "the list no longer holds it",
            name not in after,
            name,
        )
        remaining = {v["revision"] for v in await listed()}
        expected = next(
            (at for at, c in enumerate(changes) if c["revision"] in remaining), None
        )
        # None: no remaining version sits within the page of changes read
        # above, so the true count is beyond it and cannot be told here.
        if expected is not None:
            check(
                "taking the version away counts the changes in front of the next one",
                await unversioned() == expected,
                f"{await unversioned()} vs {expected}",
            )
        check(
            "and the bench is as it was found",
            set(after) == before,
            f"{sorted(after)} vs {sorted(before)}",
        )
        # The state is the whole point: the mark went, the history did
        # not. Read back by revision, which is how going back to it works.
        still = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ]
        check(
            "the state the version marked is still in the history",
            any(c["revision"] == changes[0]["revision"] for c in still),
            changes[0]["revision"],
        )
        check(
            "and no other revision moved",
            [c["revision"] for c in still] == [c["revision"] for c in changes],
            f"{len(still)} vs {len(changes)}",
        )


async def run_permissions(access: str) -> None:
    """A user who is not an administrator gets nothing from the services.

    Found on 2026-09-03: `call_service` checks no permissions of its own,
    so a plainly registered service was open to every signed-in user -
    one who cannot edit a dashboard in the frontend could restore one, or
    forget a history for good. The WebSocket commands were admin-only
    from the start; this checks that the services are now too, by making
    a user of the ordinary kind, signing in as them, and asking.

    The user is created and removed here, by their own id, and nothing
    else on the instance is touched.
    """
    headers = {"Authorization": f"Bearer {access}"}
    client = f"{BASE}/"
    made = None
    try:
        async with Socket(access) as socket:
            made = await socket.call(
                "config/auth/create",
                name="Dashboard History non-admin check",
                group_ids=["system-users"],
            )
            user_id = made["user"]["id"]
            await socket.call(
                "config/auth_provider/homeassistant/create",
                user_id=user_id,
                username="dh-nonadmin",
                password="dh-nonadmin-only",
            )
        # Sign in as that user, the way the frontend does.
        flow = requests.post(
            f"{BASE}/auth/login_flow",
            json={"client_id": client, "handler": ["homeassistant", None], "redirect_uri": client},
            timeout=30,
        ).json()
        step = requests.post(
            f"{BASE}/auth/login_flow/{flow['flow_id']}",
            json={"client_id": client, "username": "dh-nonadmin", "password": "dh-nonadmin-only"},
            timeout=30,
        ).json()
        code = step.get("result")
        if not code:
            check("a non-admin user could be signed in", False, json.dumps(step)[:200])
            return
        theirs = {"Authorization": f"Bearer {_exchange_code(code)}"}

        # A read, and a write with confirm: both must be refused, not
        # merely the write. The preview of a restore is the whole
        # configuration, which this user is not shown anywhere else.
        for service, body in (
            ("history", {"dashboard": TARGET}),
            ("restore_state", {"dashboard": TARGET, "revision": "HEAD", "confirm": True}),
            ("checkup", {}),
            ("fix_paths", {}),
        ):
            answer = requests.post(
                f"{BASE}/api/services/dashboard_history/{service}?return_response",
                headers=theirs,
                json=body,
                timeout=30,
            )
            check(
                f"a non-admin is refused {service}",
                answer.status_code == 401,
                f"HTTP {answer.status_code}",
            )
        async with Socket(theirs["Authorization"].removeprefix("Bearer ")) as socket:
            for command, body in (
                ("checkup", {}),
                ("fix_paths", {}),
                ("hide_hints", {"dashboard": TARGET, "what": "hints", "hidden": True}),
            ):
                refused = ""
                try:
                    await socket.call(f"dashboard_history/{command}", **body)
                except RuntimeError as err:
                    refused = str(err)
                check(
                    f"a non-admin is refused the command {command}",
                    "unauthorized" in refused,
                    refused,
                )
        # And the same call from the administrator still works, so the
        # refusal above is a permission and not a broken service.
        answer = requests.post(
            f"{BASE}/api/services/dashboard_history/history?return_response",
            headers=headers,
            json={"dashboard": TARGET},
            timeout=30,
        )
        check(
            "the administrator still gets history",
            answer.status_code == 200 and "changes" in answer.json().get("service_response", {}),
            f"HTTP {answer.status_code}",
        )
    finally:
        if made is not None:
            async with Socket(access) as socket:
                await socket.call("config/auth/delete", user_id=made["user"]["id"])


async def run_unloaded(access: str) -> None:
    """The actions outlive the entry, and say so instead of working on.

    They used to keep the store they were registered with, so an action
    called after the entry was disabled went on writing to a history
    nobody was recording any more.
    """
    entry = entry_id(access)
    async with Socket(access) as socket:
        await socket.call("config_entries/disable", entry_id=entry, disabled_by="user")
        try:
            listed = await socket.call("get_services")
            check(
                "the actions stay registered while the entry is unloaded",
                "history" in listed.get("dashboard_history", {}),
            )
            refused = ""
            try:
                await socket.call(
                    "call_service", domain="dashboard_history", service="history",
                    service_data={"dashboard": TARGET}, return_response=True,
                )
            except RuntimeError as err:
                refused = str(err)
            check(
                "and refuse with a reason",
                "service_validation_error" in refused and "not loaded" in refused,
                refused,
            )
        finally:
            await socket.call("config_entries/disable", entry_id=entry, disabled_by=None)
    check("the integration comes back", wait_for_integration(access))


async def run_refusals(access: str) -> None:
    """An action that cannot do what was asked raises.

    An answer with an `error` in it is a success as far as a script is
    concerned, and it carries on. The panel needs exactly that answer, so
    the translation sits at the service door and nowhere else.
    """
    key = "dh-refusals"

    def cfg(text: str) -> dict:
        return {"views": [{"title": "Home", "cards": [{"type": "markdown", "content": text}]}]}

    async with Socket(access) as socket:

        async def asked(service: str, **data) -> tuple[dict | None, str]:
            try:
                answer = await socket.call(
                    "call_service", domain="dashboard_history", service=service,
                    service_data=data, return_response=True,
                )
            except RuntimeError as err:
                return None, str(err)
            return answer["response"], ""

        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
        for text in ("# one", "# two"):
            await socket.call("lovelace/config/save", url_path=key, config=cfg(text))
            await _wait_until_recorded(socket, key)
        history = await socket.call("dashboard_history/history", dashboard=key, limit=500)
        first = history["changes"][-1]["revision"]

        _, refused = await asked("restore_state", dashboard=key, revision="deadbeef")
        check(
            "an unknown revision raises",
            "service_validation_error" in refused and "unknown revision" in refused,
            refused,
        )
        _, refused = await asked("create_version", dashboard=key, title="")
        check("a version without a title raises", "a version needs a title" in refused, refused)
        answer, refused = await asked("undo_change", dashboard=key, revision=first)
        check(
            "asking about an undo still answers",
            bool(answer) and answer["available"] is False and bool(answer["reason"]),
            refused,
        )
        _, refused = await asked("undo_change", dashboard=key, revision=first, confirm=True)
        check(
            "a confirmed undo that cannot be done raises",
            "first recorded state" in refused,
            refused,
        )


async def run_checkup(access: str) -> None:
    """The repair issue about views that undo cannot rely on.

    Other dashboards on the bench have such views too, so the issue may
    be there before this starts. Only the own titles are looked for,
    never the total.
    """
    one, two, gone = "dh-checkup", "dh-checkup-two", "dh-checkup-gone"
    titles = {one: "Checkup One", two: "Checkup Two", gone: "Checkup Gone"}

    async with Socket(access) as socket:

        async def save(key: str, path: str | None, cards: int = 1) -> None:
            view = {
                "title": "Home",
                "cards": [
                    {"type": "markdown", "content": f"# {n}"} for n in range(cards)
                ],
            }
            if path:
                view["path"] = path
            await socket.call(
                "lovelace/config/save", url_path=key, config={"views": [view]}
            )

        async def issue() -> dict:
            # The check has to have run, also where it changes nothing.
            await asyncio.sleep(CHECKUP_DELAY + 2)
            listed = await socket.call("repairs/list_issues")
            for entry in listed["issues"]:
                if (entry["domain"], entry["issue_id"]) == (
                    "dashboard_history", "dashboard_hints",
                ):
                    return entry
            return {}

        def names(entry: dict, key: str) -> bool:
            placeholders = entry.get("translation_placeholders") or {}
            return titles[key] in placeholders.get("dashboards", "").split(", ")

        listed = (await socket.call("lovelace/dashboards/list")) or []
        there = {entry.get("url_path") for entry in listed}
        for key, title in titles.items():
            if key not in there:
                await socket.call(
                    "lovelace/dashboards/create", url_path=key, title=title
                )
        await save(one, "home")
        await save(two, "home")
        before = await issue()

        try:
            await save(one, None)
            found = await issue()
            check(
                "a view without a path raises the checkup issue",
                not names(before, one) and names(found, one),
                str(found.get("translation_placeholders")),
            )
            check(
                "its Learn more leads into the dashboard check",
                found.get("learn_more_url")
                == "homeassistant://dashboard-history/check",
                str(found.get("learn_more_url")),
            )

            if found:
                await socket.call(
                    "repairs/ignore_issue",
                    domain="dashboard_history", issue_id="dashboard_hints", ignore=True,
                )
            await save(one, None, cards=2)
            found = await issue()
            check(
                "an ignored notice stays ignored on an unrelated save",
                found.get("ignored") is True,
                str(found),
            )

            # A reload starts from what is stored: without the counts
            # there, every hint would be new and undo the "ignore".
            reloaded = await asyncio.to_thread(reload_entry, access)
            # In a thread: it opens an event loop of its own.
            revisions = (await asyncio.to_thread(entity_ids, access)).get("revisions", "")

            async def reading() -> str | None:
                return entity_state(access, revisions)

            # The opening pass is over once this reads again; the next
            # save then finds the check listening.
            await _wait_for(reading, lambda value: value not in (None, "unknown"), 60)
            await socket.call("dashboard_history/checkup")
            found = await issue()
            check(
                "and stays ignored after a reload",
                reloaded and found.get("ignored") is True,
                f"reloaded={reloaded} {found}",
            )

            await save(two, None)
            found = await issue()
            check(
                "and returns for a new dashboard",
                found.get("ignored") is False and names(found, two),
                str(found),
            )

            await save(gone, None)
            shown = names(await issue(), gone)
            listed = (await socket.call("lovelace/dashboards/list")) or []
            for entry in listed:
                if entry.get("url_path") == gone:
                    await socket.call(
                        "lovelace/dashboards/delete", dashboard_id=entry["id"]
                    )
            found = await issue()
            check(
                "a deleted dashboard leaves the notice",
                shown and not names(found, gone),
                f"shown={shown} {found.get('translation_placeholders')}",
            )

            await _check_fixing_paths(access, socket, one, two)
            await _check_deleting_unusable_url(socket)
        finally:
            # Valid again, or the next run would find nothing new.
            await save(one, "home")
            await save(two, "home")


async def _check_deleting_unusable_url(socket) -> None:
    """The dashboard check says such a dashboard can be deleted.

    Home Assistant's dialog never allows that URL, only the API does.
    """
    key = "dh-checkup-bad/url"

    async def mine() -> dict:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        return next((d for d in listed if d.get("url_path") == key), {})

    async def delete() -> None:
        if entry := await mine():
            await socket.call("lovelace/dashboards/delete", dashboard_id=entry["id"])

    if not await mine():
        await socket.call(
            "lovelace/dashboards/create", url_path=key, title="Checkup Bad URL"
        )
    try:
        await socket.call(
            "lovelace/config/save", url_path=key, config={"views": []}
        )
        answer = await socket.call("dashboard_history/checkup")
        reasons = {entry["key"]: entry["reason"] for entry in answer["unrecorded"]}
        await delete()
        check(
            "a dashboard with an unusable URL is named and can be deleted",
            reasons.get(key) == "unsafe_key" and not await mine(),
            str(reasons),
        )
    finally:
        await delete()


async def _check_fixing_paths(access: str, socket, one: str, two: str) -> None:
    """Preview, stamp and write, on the two dashboards of `run_checkup`.

    `one` gets two views and `two` a single one: only the first loses the
    undo of its older changes.
    """

    def home(text: str) -> dict:
        return {"title": "Home", "cards": [{"type": "markdown", "content": text}]}

    async def save(key: str, *views: dict) -> None:
        await socket.call(
            "lovelace/config/save", url_path=key, config={"views": list(views)}
        )

    async def config(key: str) -> dict:
        return await socket.call("lovelace/config", url_path=key)

    async def fix(*fixes: dict, **more) -> dict:
        return await socket.call(
            "dashboard_history/fix_paths", fixes=list(fixes), **more
        )

    async def hide(key: str, hidden: bool) -> dict:
        return await socket.call(
            "dashboard_history/hide_hints", dashboard=key, what="hints", hidden=hidden
        )

    async def notice() -> dict:
        listed = await socket.call("repairs/list_issues")
        for entry in listed["issues"]:
            if entry["issue_id"] == "dashboard_hints":
                return entry.get("translation_placeholders") or {}
        return {}

    def of(answer: dict, key: str) -> dict:
        return next((d for d in answer["dashboards"] if d["key"] == key), {})

    first = {
        "dashboard": one,
        "views": [{"view": 0, "path": "home"}, {"view": 1, "path": "home-2"}],
    }
    second = {"dashboard": two, "views": [{"view": 0, "path": "home"}]}

    await save(one, home("# one"), home("# two"))
    await save(two, home("# one"))
    before = await config(one)

    found = of(await socket.call("dashboard_history/checkup"), one)
    hints = found.get("hints", [])
    check(
        "the check names view, suggestion and editor link",
        [h["suggestion"] for h in hints] == ["home", "home-2"]
        and [h["view"] for h in hints] == [0, 1]
        and hints[0]["edit_url"] == f"/{one}/0?edit=1",
        str(found),
    )

    shown = await fix(first, second)
    check(
        "a preview writes nothing",
        shown["applied"] is False
        and bool(of(shown, one)["diff"])
        and await config(one) == before,
    )
    check(
        "the preview warns only where undo is lost",
        of(shown, one)["costs_undo"] is True and of(shown, two)["costs_undo"] is False,
    )

    refused = await fix(first, confirm=True)
    check(
        "a confirmation without a stamp is refused",
        refused["applied"] is False
        and bool(refused.get("error"))
        and await config(one) == before,
        str(refused),
    )

    stamp = of(shown, one)["stamp"]
    other = {
        "dashboard": one,
        "views": [{"view": 0, "path": "start"}, {"view": 1, "path": "home-2"}],
        "stamp": stamp,
    }
    refused = await fix(other, confirm=True)
    check(
        "a stamp does not cover other paths",
        refused["applied"] is False
        and bool(of(refused, one)["error"])
        and await config(one) == before,
        str(refused),
    )

    invalid = of(await fix({**second, "views": [{"view": 0, "path": "a b"}]}), two)
    check(
        "an invalid path is refused by the server",
        bool(invalid["error"]) and invalid["stamp"] is None and invalid["diff"] == "",
        str(invalid),
    )

    refused = ""
    try:
        await socket.call(
            "call_service", domain="dashboard_history", service="fix_paths",
            service_data={"fixes": [first], "confirm": True}, return_response=True,
        )
    except RuntimeError as err:
        refused = str(err)
    check(
        "the service raises where nothing was fixed",
        "service_validation_error" in refused,
        refused,
    )

    # The events of the saves above are out before anybody listens.
    seen = (await _wait_until_recorded(socket, two))[0]["revision"]
    changed = [home("# one"), home("# two"), home("# added meanwhile")]
    async with Socket(access) as ear:
        await ear.call("subscribe_events", event_type="lovelace_updated")
        await save(one, *changed)
        done = await fix(
            {**first, "stamp": stamp},
            {**second, "stamp": of(shown, two)["stamp"]},
            confirm=True,
        )
        saves = 0
        while event := await ear.wait_for_event("lovelace_updated", 3):
            saves += event["data"].get("url_path") == two
    check(
        "a dashboard changed meanwhile is left alone, the other is fixed",
        bool(of(done, one)["error"])
        and (await config(one))["views"] == changed
        and of(done, two)["applied"] is True
        and (await config(two))["views"][0].get("path") == "home",
        str(done),
    )
    moved = await _wait_for_new_state(socket, two, seen, RECORDING_WAIT)
    check(
        "one fix is one save",
        saves == 1 and moved[0]["revision"] != seen and moved[0]["same_as_now"],
        f"{saves} events",
    )

    await save(two, home("# one"))
    try:
        answer = await hide(one, True)
        offered = await socket.call("dashboard_history/fix_paths", fixes=None)
        keys = [d["key"] for d in offered["dashboards"]]
        told = (await notice()).get("dashboards", "").split(", ")
        check(
            "a hidden dashboard is skipped by fix all",
            of(answer, one).get("hidden") is True
            and one not in keys
            and two in keys
            and "Checkup One" not in told
            and "Checkup Two" in told,
            f"{keys} {told}",
        )
    finally:
        answer = await hide(one, False)

    hidden = []
    try:
        for entry in answer["dashboards"]:
            if entry["key"] not in (one, two) and not entry["hidden"]:
                hidden.append(entry["key"])
                await hide(entry["key"], True)
        offered = await socket.call("dashboard_history/fix_paths")
        left = {d["key"] for d in offered["dashboards"]}
        listed = await notice()
        # Nothing is confirmed unless it is about the own two only.
        if left == {one, two}:
            await fix(
                *(
                    {
                        "dashboard": d["key"],
                        "views": [
                            {"view": v["view"], "path": v["chosen"]} for v in d["views"]
                        ],
                        "stamp": d["stamp"],
                    }
                    for d in offered["dashboards"]
                ),
                confirm=True,
            )
        check(
            "the notice goes when nothing visible is left",
            left == {one, two} and bool(listed) and await notice() == {},
            f"{left} {await notice()}",
        )
    finally:
        for key in hidden:
            await hide(key, False)


async def run_milestones(access: str) -> None:
    """The versions nobody asked for.

    Out of pytest's reach twice over: the floor is laid while the
    integration sets itself up, and `milestones` imports Home Assistant.
    So it is driven the way a person would - make a dashboard, set the
    integration up again, and look at what is there.

    Runs after every check that examines state it built up earlier, and
    that is on purpose: it sets the integration up again, and doing that
    in the middle would pull the ground out from under those. Checks
    added after this one may assume a freshly set-up integration.
    """
    key = "dh-floor-check"
    aged = "dh-floor-aged"
    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Floor"
            )
            await asyncio.sleep(4)
        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config={"views": [{"path": "p", "title": "Floor", "cards": []}]},
        )
        await _wait_until_recorded(socket, key)

        # A second one, for the single thing the first cannot show.
        # `dh-floor-check` gets its floor while it holds exactly one
        # state, so its oldest and its newest are the same entry and a
        # check on "the floor sits on the oldest" would pass whatever
        # the code did. This one is wiped back to nothing, then given
        # three states before the setup runs - only then do the two
        # answers differ, and only then does the check mean anything.
        for existing in (await socket.call("lovelace/dashboards/list")) or []:
            if existing.get("url_path") == aged:
                try:
                    await socket.call(
                        "lovelace/dashboards/delete", dashboard_id=existing["id"]
                    )
                except RuntimeError:
                    pass
                await _wait_for_newest(
                    socket, aged, "dashboard deleted", RECORDING_WAIT
                )
        # Its history and its versions both, by the exact key and never
        # by a prefix. Without this the dashboard comes back carrying
        # the floor of the previous run, `_async_floor_for` leaves it
        # alone, and the check below goes quietly back to proving
        # nothing.
        await socket.call("dashboard_history/forget", dashboard=aged, confirm=True)
        await socket.call(
            "lovelace/dashboards/create", url_path=aged, title="DH Aged"
        )
        await asyncio.sleep(4)
        for number in range(3):
            seen = (await socket.call("dashboard_history/history", dashboard=aged))[
                "changes"
            ]
            await socket.call(
                "lovelace/config/save",
                url_path=aged,
                config={
                    "views": [
                        {"path": "p", "title": f"State {number}", "cards": []}
                    ]
                },
            )
            await _wait_for_history_to_move(
                socket, aged, seen[0]["revision"] if seen else "", RECORDING_WAIT
            )

    if not check("the integration can be set up again", reload_entry(access)):
        return
    if not check("and it comes back", wait_for_integration(access)):
        return

    async with Socket(access) as socket:
        # Waited for rather than read straight: the floor arrives with
        # the background task now, not with the entry. See
        # `_wait_for_floor`.
        found = await _wait_for_floor(socket, key)
        names = [v["name"].split("/")[-1] for v in found]
        # The floor, picked out by name rather than assumed to be the
        # only version there is. An instance that lives across a
        # midnight collects a day mark beside it, and a check demanding
        # exactly one entry would go red every morning because of the
        # very feature it exists to watch. Measured on 2026-09-05: this
        # run came back with ['v1.0.1', 'v1.0.0'], v1.0.1 titled after
        # the day before. What still has to hold is that there is
        # exactly one floor - that is the "and none of them twice" half
        # of the promise.
        floor = next((v for v in found if v["name"].endswith("/v1.0.0")), None)
        check(
            "a dashboard without versions is given v1.0.0 when the integration starts",
            floor is not None and names.count("v1.0.0") == 1,
            str(names),
        )
        check(
            "and it says that nobody asked for it",
            floor is not None and floor.get("automatic") is True,
            str(floor),
        )
        check(
            "and it is called after the day it marks",
            floor is not None
            and bool(re.fullmatch(r"\d{1,2} [A-Z][a-z]+ \d{4}", floor["title"])),
            floor["title"] if floor else "",
        )

        # And it sits on the *oldest* state this dashboard has, not on
        # its newest. The design record calls the floor "the state to
        # come back to before anything happened"; on a dashboard created
        # while Home Assistant was running - which is exactly what this
        # check makes - the newest state is what is on the screen right
        # now, and a floor you can go back to without anything changing
        # is not an offer. Read through `history` with no cursor and
        # walked to its end, because that is the only way to name the
        # oldest entry over the API.
        recorded = []
        cursor = None
        while True:
            page = await socket.call(
                "dashboard_history/history", dashboard=key, **(
                    {"before": cursor} if cursor else {}
                )
            )
            recorded.extend(page["changes"])
            cursor = page.get("next_cursor")
            if not cursor or not page["changes"]:
                break
        check(
            "and it sits on the oldest state that dashboard has",
            floor is not None
            and bool(recorded)
            and floor["revision"] == recorded[-1]["revision"],
            f"{floor['revision'][:8] if floor else '-'} of {len(recorded)} states",
        )

        # And now the one that can tell the two readings apart: a
        # dashboard that already held three states when its floor was
        # laid. On the old rule - the newest state - the floor would sit
        # on `states[0]`, which is what is on the screen; going back to
        # it changes nothing, and that is not an offer. The design
        # record asks for the state "before anything happened".
        # This dashboard's floor is laid by the same background task, and
        # it is laid last - one dashboard at a time. Waited for on its
        # own name rather than trusting the wait above to have covered
        # it.
        marks = await _wait_for_floor(socket, aged)
        states = (
            await socket.call(
                "dashboard_history/history", dashboard=aged, limit=100_000
            )
        )["changes"]
        aged_floor = next(
            (v for v in marks if v["name"].endswith("/v1.0.0")), None
        )
        check(
            "a dashboard with a history behind it gets its floor on its oldest state",
            aged_floor is not None
            and len(states) >= 3
            and aged_floor["revision"] == states[-1]["revision"],
            f"{len(states)} states, floor on "
            f"{aged_floor['revision'][:8] if aged_floor else '-'}, "
            f"oldest {states[-1]['revision'][:8] if states else '-'}",
        )

        # The day mark, in the one direction a running instance can be
        # made to show. Two changes in a row, and the second is measured:
        # its predecessor was recorded minutes ago, so it is certainly
        # from today whatever day the bench happens to run on. That the
        # *other* direction works - a predecessor from an earlier day
        # does get a mark - is settled in pytest, on `versions.same_day`.
        # No API can backdate a commit, so it cannot be shown from here,
        # and pretending otherwise with a sleep would be worse than
        # saying it plainly.
        async def save(title: str) -> None:
            await socket.call(
                "lovelace/config/save",
                url_path=key,
                config={"views": [{"path": "p", "title": title, "cards": []}]},
            )
            await _wait_until_recorded(socket, key)

        await save("Floor A")
        settled = await _versions_settled(socket, key)
        await save("Floor B")
        again = await _versions_settled(socket, key)
        check(
            "a second change on the same day adds no further version",
            again == settled,
            f"{settled} -> {again}",
        )


async def run_daily_switch(access: str) -> None:
    """The switch that stops the automatic daily versions.

    What it does on a day boundary cannot be shown here, for the reason
    named in `run_milestones`. What can be shown is everything else: that
    the form exists, that it offers this one field, that it takes both
    answers, and that the recording carries on regardless - because the
    switch deliberately triggers no reload.
    """
    off, offered = daily_versions_switch(access, False)
    check("the options offer the daily versions as a switch",
          any(field.get("name") == "daily_versions" for field in offered),
          str([field.get("name") for field in offered]))
    check("turning the daily versions off is accepted", off)
    stored = stored_daily_versions(access)
    check(
        "and the answer reaches the config entry",
        stored is False,
        f"the form now offers {stored!r}",
    )

    on, _ = daily_versions_switch(access, True)
    check("and turning them back on is accepted", on)
    stored = stored_daily_versions(access)
    check(
        "and that answer reaches it too",
        stored is True,
        f"the form now offers {stored!r}",
    )

    # Left switched on, and checked rather than assumed: every later run
    # of this file expects the ordinary behaviour, and a bench left in a
    # configuration nobody chose is how a check starts failing for
    # reasons that have nothing to do with it.
    async with Socket(access) as socket:
        answer = await socket.call("dashboard_history/dashboards")
    check(
        "and the integration is still answering afterwards",
        bool(answer.get("dashboards")),
        str(len(answer.get("dashboards") or [])),
    )


async def run_keep_as_version(access: str) -> None:
    """Marking the state a restore is about to replace.

    Only reachable here: the ordering that makes it correct sits between
    two awaits inside `async_restore_state`, and pytest cannot import
    that module at all.
    """
    key = "dh-keep-check"

    async def save(socket, title: str) -> None:
        await socket.call(
            "lovelace/config/save",
            url_path=key,
            config={"views": [{"path": "p", "title": title, "cards": []}]},
        )
        await _wait_until_recorded(socket, key)

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Keep"
            )
            await asyncio.sleep(4)
        await save(socket, "Older")
        older = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ][0]["revision"]
        await save(socket, "Newer")
        newest = (await socket.call("dashboard_history/history", dashboard=key))[
            "changes"
        ][0]["revision"]

        answer = await socket.call(
            "dashboard_history/restore_state",
            dashboard=key,
            revision=older,
            confirm=True,
            keep_as_version={"level": "minor", "title": "Before going back"},
        )
        kept = answer.get("kept_as_version") or {}
        check(
            "going back can mark the state it replaces",
            answer.get("applied") is True and bool(kept.get("created")),
            f"applied={answer.get('applied')} kept={kept}",
        )
        # The point of the whole exercise: the tag sits on the state that
        # was on the screen, not on the one before it. Two saves were
        # made above so that those two are different revisions.
        listing = (await socket.call("dashboard_history/versions", dashboard=key))[
            "versions"
        ]
        mine = [v for v in listing if v["name"] == kept.get("created")]
        check(
            "and it marks the state that was there, not the one before it",
            bool(mine) and mine[0]["revision"] == newest,
            f"{mine[:1]} vs newest {newest[:10]}",
        )
        check(
            "and it is not marked as one nobody asked for",
            bool(mine) and mine[0].get("automatic") is False,
            str(mine[:1]),
        )

        # A version with no name at all, asked for the only way it can
        # be: through the service, where nobody types. The panel falls
        # back on the day's own date, so this is unreachable from the
        # interface - but a tag once made is a tag for good, and the
        # schema deliberately shapes without judging, so the refusal has
        # to sit at the fence both ways in pass through.
        before = (await socket.call("dashboard_history/versions", dashboard=key))[
            "versions"
        ]
        blank = await socket.call(
            "dashboard_history/create_version", dashboard=key, title="   "
        )
        check(
            "a version with no name is refused rather than made",
            blank.get("created") is None and bool(blank.get("error")),
            str(blank),
        )
        after = (await socket.call("dashboard_history/versions", dashboard=key))[
            "versions"
        ]
        check(
            "and nothing was written while refusing it",
            len(after) == len(before),
            f"{len(before)} -> {len(after)}",
        )


async def check_an_unrecorded_state_is_refused_and_can_be_overridden(access):
    """Decision 23, against the real thing rather than a fake registry.

    `run_unrecorded_state_refusal.py` proves the decision logic and
    all three write operations in isolation; this proves the one thing
    that cannot be faked - that a repository genuinely unable to
    record a state produces exactly the gap `_keep_the_live_state` is
    meant to catch - and that both answers, refused then overridden,
    come back through the real WebSocket door, plus once through the
    real service door.
    """
    _clear_stale_lock()

    key = "dh-unrecorded-gap"

    async def ready(socket) -> None:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call("lovelace/dashboards/create", url_path=key, title=key)
            await asyncio.sleep(3)

    async def save(socket, config: dict) -> list:
        await socket.call("lovelace/config/save", url_path=key, config=config)
        return await _wait_until_recorded(socket, key)

    recorded_state = {
        "views": [{"title": "Home", "cards": [{"type": "markdown", "content": "# recorded"}]}]
    }
    never_recorded = {
        "views": [{"title": "Home", "cards": [{"type": "markdown", "content": "# never recorded"}]}]
    }

    async with Socket(access) as socket:
        await ready(socket)
        changes = await save(socket, recorded_state)
        revision = changes[0]["revision"]

        _lock_repository(locked=True)
        try:
            # Bypasses nothing on the Home Assistant side - this is an
            # ordinary save. What is missing is the repository's ability
            # to hear it: `_keep_the_live_state`'s own attempt to record
            # this state, made fresh on the very next call below, fails
            # for as long as the lock stands.
            await socket.call("lovelace/config/save", url_path=key, config=never_recorded)

            refused = await socket.call(
                "dashboard_history/restore_state",
                dashboard=key,
                revision=revision,
                confirm=True,
            )
            check(
                "a restore that cannot record the live state first is refused",
                refused.get("applied") is False and refused.get("unrecorded_state") is True,
                str(refused),
            )
            live = await socket.call("lovelace/config", url_path=key)
            check(
                "and the dashboard is untouched by the refusal",
                live == never_recorded,
                str(live),
            )

            # A refused write must not have side effects either - a
            # version asked for in the same call must not appear, or
            # the escape hatch would need one of its own.
            refused_with_version = await socket.call(
                "dashboard_history/restore_state",
                dashboard=key,
                revision=revision,
                confirm=True,
                keep_as_version={"title": "should never exist"},
            )
            versions_after_refusal = await socket.call(
                "dashboard_history/versions", dashboard=key
            )
            check(
                "a refused restore marks no version either",
                refused_with_version.get("applied") is False
                and not any(
                    v.get("title") == "should never exist"
                    for v in versions_after_refusal.get("versions", [])
                ),
                str(versions_after_refusal),
            )

            overridden = await socket.call(
                "dashboard_history/restore_state",
                dashboard=key,
                revision=revision,
                confirm=True,
                override_unrecorded_state=True,
            )
            check(
                "the same call with the escape hatch writes anyway",
                overridden.get("applied") is True,
                str(overridden),
            )
        finally:
            _lock_repository(locked=False)

        live = await socket.call("lovelace/config", url_path=key)
        check(
            "and the dashboard now holds the restored state",
            live == recorded_state,
            str(live),
        )

        # The everyday case has to survive all of this: a restore with
        # nothing unrecorded in its way needs no override and is not
        # asked to refuse anything. Targets the *earlier* recorded_state
        # revision, not the state just saved - restoring to the state
        # already live answers "already identical" before confirm is
        # even reached (operations.py:628), which would prove nothing
        # about this decision either way.
        await save(socket, never_recorded)
        ordinary = await socket.call(
            "dashboard_history/restore_state",
            dashboard=key,
            revision=revision,
            confirm=True,
        )
        check(
            "an ordinary restore is unaffected and needs no override",
            ordinary.get("applied") is True and "unrecorded_state" not in ordinary,
            str(ordinary),
        )

        # Same field, the other door: services.py must accept it too,
        # not only websocket_api.py - nothing above this line has
        # called restore_state as a service at all. `headers` is not
        # inherited from anywhere else in this function - built the
        # same way `run_permissions` (line 3309) builds it, from the
        # same `access` token this function already received.
        headers = {"Authorization": f"Bearer {access}"}
        # The restore above is recorded in the background. Locked before
        # that commit lands, HEAD would still hold `never_recorded`, and
        # saving it again below would leave no gap at all.
        await _wait_until_recorded(socket, key)
        _lock_repository(locked=True)
        try:
            await socket.call("lovelace/config/save", url_path=key, config=never_recorded)
            raised = ""
            try:
                await socket.call(
                    "call_service", domain="dashboard_history", service="restore_state",
                    service_data={"dashboard": key, "revision": revision, "confirm": True},
                    return_response=True,
                )
            except RuntimeError as err:
                raised = str(err)
            check(
                "the service door raises when the live state cannot be recorded",
                "home_assistant_error" in raised and "could not be recorded" in raised,
                raised,
            )
            answer = requests.post(
                f"{BASE}/api/services/dashboard_history/restore_state?return_response",
                headers=headers,
                json={
                    "dashboard": key,
                    "revision": revision,
                    "confirm": True,
                    "override_unrecorded_state": True,
                },
                timeout=30,
            )
            body = answer.json().get("service_response", {})
            check(
                "the service door accepts override_unrecorded_state too",
                answer.status_code == 200 and body.get("applied") is True,
                f"HTTP {answer.status_code} {body}",
            )
        finally:
            _lock_repository(locked=False)


async def check_record_now_closes_an_unrecorded_gap(access):
    """`unrecorded` in `history` and `record_now`, against the real thing.

    The same lock as the check above, for the same reason: it is the one
    way to make a real recording fail. Proves that `history` says so
    while the gap stands, that `record_now` answers False for as long as
    the cause does - the panel's cue to point at the log - and that it
    closes the gap once the cause is gone, without waiting for a save,
    a restart or a reconcile.

    The repair issue is checked along the way, because it hangs on the
    same failure: it names the dashboard, survives another one being
    recorded, and goes once nothing is missing any more.
    """
    _clear_stale_lock()
    key = "dh-record-now"
    other = "dh-unrecorded-gap"

    def cfg(text: str) -> dict:
        return {"views": [{"title": "Home", "cards": [{"type": "markdown", "content": text}]}]}

    async with Socket(access) as socket:

        async def issue() -> dict | None:
            answer = await socket.call("repairs/list_issues")
            return next(
                (
                    found for found in answer["issues"]
                    if found["domain"] == "dashboard_history"
                    and found["issue_id"] == "recording_failed"
                ),
                None,
            )

        def named(found: dict | None) -> str:
            return ((found or {}).get("translation_placeholders") or {}).get("dashboards", "")

        listed = (await socket.call("lovelace/dashboards/list")) or []
        present = {entry.get("url_path") for entry in listed}
        missing = [name for name in (key, other) if name not in present]
        for name in missing:
            await socket.call("lovelace/dashboards/create", url_path=name, title=name)
        if missing:
            # Creating a dashboard runs a reconcile RECONCILE_DELAY later,
            # and one landing after the unlock below would close the gap
            # before `record_now` got the chance to.
            await asyncio.sleep(RECONCILE_WAIT)
        await socket.call("lovelace/config/save", url_path=key, config=cfg("# recorded"))
        before = await _wait_until_recorded(socket, key)
        history = await socket.call("dashboard_history/history", dashboard=key)
        check("a recorded dashboard reports no gap", history.get("unrecorded") is False,
              str(history.get("unrecorded")))
        idle = await socket.call("dashboard_history/record_now", dashboard=key)
        after_idle = await socket.call("dashboard_history/history", dashboard=key)
        check(
            "recording by hand with nothing missing writes nothing",
            idle == {"recorded": True}
            and after_idle["changes"][0]["revision"] == before[0]["revision"],
            str(idle),
        )

        _lock_repository(locked=True)
        try:
            await socket.call("lovelace/config/save", url_path=key, config=cfg("# missed"))
            await asyncio.sleep(3)
            gap = await socket.call("dashboard_history/history", dashboard=key)
            check("a failed recording is reported as a gap", gap.get("unrecorded") is True,
                  str(gap.get("unrecorded")))
            raised_issue = await issue()
            check("a failed recording raises a repair issue naming the dashboard",
                  key in named(raised_issue), str(raised_issue))
            stuck = await socket.call("dashboard_history/record_now", dashboard=key)
            check("recording by hand says so while the cause stands",
                  stuck == {"recorded": False}, str(stuck))

            # "The most recent one" would be the entry the dashboard has
            # left. Both doors refuse it, and nothing is tagged; an
            # explicit revision is not asked here, because every run
            # would leave one more version behind on this dashboard.
            versions_before = await socket.call("dashboard_history/versions", dashboard=key)
            refused = await socket.call(
                "dashboard_history/create_version", dashboard=key, title="should never exist"
            )
            raised = ""
            try:
                await socket.call(
                    "call_service", domain="dashboard_history", service="create_version",
                    service_data={"dashboard": key, "title": "should never exist"},
                    return_response=True,
                )
            except RuntimeError as err:
                raised = str(err)
            versions_after = await socket.call("dashboard_history/versions", dashboard=key)
            check(
                "a version without a revision is refused while the newest entry is not live",
                refused.get("created") is None
                and "not recorded yet" in (refused.get("error") or "")
                and "service_validation_error" in raised
                and "not recorded yet" in raised
                and len(versions_after["versions"]) == len(versions_before["versions"]),
                f"{refused} {raised}",
            )
        finally:
            _lock_repository(locked=False)

        await socket.call("lovelace/config/save", url_path=other, config=cfg("# another one"))
        await _wait_until_recorded(socket, other)
        still = await issue()
        check("recording another dashboard does not clear it", key in named(still), str(still))

        closed = await socket.call("dashboard_history/record_now", dashboard=key)
        after = await socket.call("dashboard_history/history", dashboard=key)
        check(
            "and closes the gap once the cause is gone",
            closed == {"recorded": True}
            and after.get("unrecorded") is False
            and after["changes"][0]["same_as_now"] is True,
            f"{closed} {after.get('unrecorded')}",
        )
        gone = await issue()
        check("and the repair issue goes with it", gone is None, str(gone))
        check(
            "and words the entry like a save, not as an outside change",
            after["changes"][0]["message"] == f"{key}: 1 removed, 1 added",
            after["changes"][0]["message"],
        )

        # No dashboard by that name at all - the same answer a deleted
        # one gets: there is no live state to record.
        absent = await socket.call(
            "dashboard_history/record_now", dashboard="dh-record-now-absent"
        )
        check("recording a dashboard that does not exist answers False",
              absent == {"recorded": False}, str(absent))


async def run_panel_fields(access: str) -> None:
    """The two things the panel must be told rather than work out.

    Both are the same kind of finding: the panel had grown a small piece
    of reasoning of its own, and reasoning in the panel is what the
    design record rules out. One read the generated message with a
    regular expression to learn whether a change also added something;
    the other named today's date in the browser's time zone while every
    automatic version names it in the installation's.

    pytest settles both calculations. What it cannot reach is the answer
    a person actually receives, and that answer is built in
    `operations.py`, which imports Home Assistant.
    """
    key = "dh-fields-check"
    one = {"type": "markdown", "content": "The card that stays"}
    two = {"type": "markdown", "content": "The card that comes and goes"}

    def state(cards):
        return {"views": [{"path": "a", "title": "A", "cards": list(cards)}]}

    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        # The exact key, never a prefix - the same rule the other
        # sections follow, and for the same reason.
        if not any(entry.get("url_path") == key for entry in listed):
            await socket.call(
                "lovelace/dashboards/create", url_path=key, title="DH Fields"
            )
            await asyncio.sleep(4)

        # The starting state, and then `_wait_for_new_state` for every
        # step - see its docstring for why neither half of that wait is
        # enough alone. Measured on 2026-09-05 with the weaker waits:
        # once, three saves left one row in the history; once, the row
        # this section checked belonged to the step before it.
        await socket.call("lovelace/config/save", url_path=key, config=state([one]))
        settled = await _wait_until_recorded(socket, key)
        seen = settled[0]["revision"] if settled else ""

        await socket.call(
            "lovelace/config/save", url_path=key, config=state([one, two])
        )
        changes = await _wait_for_new_state(socket, key, seen, RECORDING_WAIT)
        added_row = changes[0]
        check(
            "a change that added a card says so in the row itself",
            added_row.get("adds") is True,
            f"{added_row['message']!r} -> adds={added_row.get('adds')!r}",
        )

        await socket.call("lovelace/config/save", url_path=key, config=state([one]))
        changes = await _wait_for_new_state(
            socket, key, added_row["revision"], RECORDING_WAIT
        )
        removed_row = changes[0]
        # The control. Without it the field could be hard-wired to True
        # and this section would not notice.
        check(
            "and a change that only removed one says the opposite",
            removed_row.get("adds") is False,
            f"{removed_row['message']!r} -> adds={removed_row.get('adds')!r}",
        )
        check(
            "every row carries the field, not only the newest",
            all(isinstance(row.get("adds"), bool) for row in changes),
            f"{len(changes)} rows",
        )

        # The same row shape reaches the panel two ways, and a field
        # present in one answer and missing from the other is exactly
        # what a frontend renders as False without saying anything.
        found = await socket.call(
            "dashboard_history/search", dashboard=key, text="added"
        )
        check(
            "and so does every row a search hands back",
            bool(found["changes"])
            and all(isinstance(row.get("adds"), bool) for row in found["changes"]),
            f"{len(found['changes'])} rows",
        )

        # The whole reply this time: the waits above hand back the rows
        # alone, and `today` is a field of the reply beside them.
        answer = await socket.call("dashboard_history/history", dashboard=key)
        zone = (await socket.call("get_config"))["time_zone"]
        expected = _day_title_now(zone)
        check(
            "the history says what day it is where the installation is",
            answer.get("today") == expected,
            f"{answer.get('today')!r} against {expected!r} in {zone}",
        )
        # Spelled the way an automatic version spells it, because that
        # is the list the title lands in: a day written two ways in a
        # list that shows nothing but titles is the confusion the simple
        # mode cannot survive. Checked as a shape as well as against the
        # expected string, so an ISO date or a locale-formatted one
        # would be caught even on a bench where both agree.
        check(
            "and spells it the way the automatic versions do",
            bool(re.fullmatch(r"\d{1,2} [A-Z][a-z]+ \d{4}", answer.get("today") or "")),
            f"{answer.get('today')!r}; in UTC that day is {_day_title_now('UTC')!r}",
        )


def _day_title_now(zone_name: str) -> str:
    """Today, in that time zone, spelled by the integration's own code.

    Loaded from the file rather than copied here. `versions.py` is one of
    the four modules that import no Home Assistant, so it can be read on
    this side of the wire - and a second copy of the month names would
    be a second thing to forget. Loaded by path rather than by putting
    the package directory on `sys.path`, which would make `versions` a
    name any other import could collide with.
    """
    import importlib.util
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    source = (
        pathlib.Path(__file__).resolve().parents[2]
        / "custom_components"
        / "dashboard_history"
        / "versions.py"
    )
    spec = importlib.util.spec_from_file_location("dh_versions", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    now = int(datetime.now(timezone.utc).timestamp())
    return module.day_title(now, ZoneInfo(zone_name))


def _drop_first_card(config: dict) -> dict | None:
    """Remove the first card of the first list that has more than one."""
    for view in config.get("views") or []:
        for candidate in [view] + list(view.get("sections") or []):
            cards = candidate.get("cards")
            if isinstance(cards, list) and len(cards) > 1:
                return cards.pop(0)
    return None


async def wait_until_settled(access: str, key: str, quiet: int = 6,
                            seconds: int = 120) -> bool:
    """Wait until the recorder has stopped writing to this dashboard.

    The same lesson as `wait_for_integration`, one layer further down.
    Having the services registered is not what these checks depend on:
    they depend on the *history* standing still. On a cold start the
    recorder walks every dashboard and writes what it finds, and that
    pass runs for tens of seconds after setup reports done.

    A run that starts inside it does real damage rather than finding
    any. Measured, on a freshly recreated container: the drop-a-card
    check saved its edit, the recorder was still busy elsewhere and did
    not record it, so the check read the entry before its own save and
    failed - and then failed to put the card back, leaving the bench one
    card short for every run after it. Three runs and a hand repair.

    Settled means: the newest revision of the dashboard the checks work
    against has not moved for `quiet` seconds.
    """
    deadline = time.time() + seconds
    last, since = None, time.time()
    async with Socket(access) as socket:
        while time.time() < deadline:
            answer = await socket.call(
                "dashboard_history/history", dashboard=key, limit=1
            )
            changes = answer.get("changes") or []
            newest = changes[0]["revision"] if changes else ""
            if newest != last:
                last, since = newest, time.time()
            elif time.time() - since >= quiet:
                return True
            await asyncio.sleep(2)
    return False


def entity_registry_rows(access: str) -> dict[str, dict]:
    """This integration's registry rows, by the key in their unique id.

    Through the entity registry rather than by writing the ids out,
    because an entity_id is derived from the entity's *name* and not
    from its description key: the reading keyed `revisions` is called
    "Recorded states" and therefore lands at
    `sensor.dashboard_history_recorded_states`. Ids written by hand
    would break silently the first time a label is reworded.

    `config/entity_registry/list` does carry `unique_id`, although the
    websocket module never mentions the word - the field comes out of
    `RegistryEntry.as_partial_dict`, together with `entity_category`
    and `device_id`. Checked against 2026.8.3 rather than grepped for.
    """
    identifier = entry_id(access)

    async def ask() -> list:
        async with Socket(access) as socket:
            return await socket.call("config/entity_registry/list")

    prefix = f"{identifier}_"
    return {
        row["unique_id"][len(prefix):]: row
        for row in asyncio.run(ask())
        if row.get("config_entry_id") == identifier
        and str(row.get("unique_id", "")).startswith(prefix)
    }


def entity_ids(access: str) -> dict[str, str]:
    """This integration's readings, by the key in their unique id."""
    return {key: row["entity_id"] for key, row in entity_registry_rows(access).items()}


def _state(access: str, entity_id: str) -> dict:
    """One entity as Home Assistant reports it, or an empty dict."""
    answer = requests.get(
        f"{BASE}/api/states/{entity_id}",
        headers={"Authorization": f"Bearer {access}"},
        timeout=30,
    )
    return answer.json() if answer.ok else {}


def entity_state(access: str, entity_id: str) -> str | None:
    return _state(access, entity_id).get("state")


def entity_attributes(access: str, entity_id: str) -> dict:
    return _state(access, entity_id).get("attributes", {})


def _seconds(value) -> float | None:
    """A state or attribute as seconds, or None if it is not a number."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def check_startup_time(access: str, readings: dict[str, str], when: str) -> None:
    """The startup sensor holds seconds, and the index build fits inside them.

    `index_build` must be a number here, not `null`: the bench always
    has a history, so the survey that closes the start has built an
    index, and `null` would mean it did not run. It is part of the
    startup time, never more; both are rounded to a tenth, hence the
    slack of one.
    """
    entity = readings.get("startup")
    seconds = _seconds(entity_state(access, entity)) if entity else None
    index = (
        _seconds(entity_attributes(access, entity).get("index_build"))
        if entity
        else None
    )
    check(
        f"the startup time is a number of seconds ({when})",
        seconds is not None and seconds >= 0,
        f"state={seconds}",
    )
    check(
        f"the index build fits inside the startup time ({when})",
        seconds is not None and index is not None and 0 <= index <= seconds + 0.1,
        f"startup={seconds} index_build={index}",
    )


def count_entities(access: str, prefix: str) -> int:
    """How many entities carry this prefix."""
    answer = requests.get(
        f"{BASE}/api/states",
        headers={"Authorization": f"Bearer {access}"},
        timeout=60,
    )
    if not answer.ok:
        return 0
    return sum(1 for state in answer.json() if state["entity_id"].startswith(prefix))


def diagnostics(access: str) -> dict:
    """The file a tester would attach to an issue, as downloaded."""
    answer = requests.get(
        f"{BASE}/api/diagnostics/config_entry/{entry_id(access)}",
        headers={"Authorization": f"Bearer {access}"},
        timeout=120,
    )
    return answer.json() if answer.ok else {}


def _strings(value):
    """Every string anywhere in the structure, keys included.

    Deliberately a second copy: `tests/test_report.py` holds the same
    function as `_every_string`, and the two are kept identical by hand.
    Sharing it would mean a module that both a pytest file and this
    script can import, and this script may import nothing from the
    pytest suite - it has to run where pytest is not installed. A
    ten-line generator duplicated on purpose is cheaper than that
    machinery; **if you change one, change the other.**
    """
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


async def touch_probe(access: str) -> None:
    """Record one more change, on the probe dashboard this script owns.

    `dh-probe-check` and nothing else - by its exact name. A test that
    deletes or rewrites by prefix swept up somebody's real dashboard on
    2026-09-01, and the comment at that call site says why that stays
    remembered.
    """
    async with Socket(access) as socket:
        listed = (await socket.call("lovelace/dashboards/list")) or []
        if not any(entry.get("url_path") == "dh-probe-check" for entry in listed):
            # run_lifecycle deletes dh-probe-check at line 854 ("and it can
            # be deleted again", line 861), so recreate it if missing.
            await socket.call(
                "lovelace/dashboards/create",
                url_path="dh-probe-check",
                title="DH Probe",
            )
            await asyncio.sleep(2)
        await socket.call(
            "lovelace/config/save",
            url_path="dh-probe-check",
            config={
                "views": [
                    {
                        "path": "probe",
                        "title": "Probe",
                        "cards": [
                            {"type": "heading", "heading": f"Nach dem Reload {time.time()}"},
                            {"type": "tile", "entity": "sun.sun"},
                        ],
                    }
                ]
            },
        )
        await _wait_until_recorded(socket, "dh-probe-check")


if __name__ == "__main__":
    if not wait_for_api():
        raise SystemExit(f"No Home Assistant answering at {BASE}")
    access = token()
    if not ensure_integration(access):
        raise SystemExit("Could not set the integration up")
    if not wait_for_integration(access):
        raise SystemExit("The integration never finished setting up")
    if not TARGET:
        TARGET = asyncio.run(pick_target(access))
        if not TARGET:
            raise SystemExit("No live dashboard with a history to check against")
    print(f"Dashboard für die Prüfungen: {TARGET}")
    if not asyncio.run(wait_until_settled(access, TARGET)):
        raise SystemExit("The recorder never stopped writing; not starting")
    print(f"Prüfungen gegen {BASE}\n")
    asyncio.run(run(access))
    print("\n  -- Wer darf: nur Administratoren --")
    asyncio.run(run_permissions(access))
    print("\n  -- Dienste ohne geladene Integration --")
    asyncio.run(run_unloaded(access))
    print("\n  -- Ein Dienst, der scheitert, sagt es als Fehler --")
    asyncio.run(run_refusals(access))
    print("\n  -- Die Eignungspruefung --")
    asyncio.run(run_checkup(access))
    print("\n  -- Lebenszyklus eines Dashboards: anlegen, umbenennen, löschen, zurückholen --")
    asyncio.run(run_lifecycle(access))
    print("\n  -- Endgueltiges Loeschen --")
    asyncio.run(run_forget(access))
    print("\n  -- Wo bin ich? Der aktuelle Stand --")
    asyncio.run(run_current_marker(access))
    print("\n  -- Eigene Beschreibungen --")
    asyncio.run(run_descriptions(access))
    print("\n  -- Klartext statt Diff --")
    asyncio.run(run_explanation(access))
    print("\n  -- Die Vorschau vor dem Übernehmen --")
    asyncio.run(run_preview_explains(access))
    print("\n  -- Die Seite erfaehrt davon --")
    asyncio.run(run_live_updates(access))
    print("\n  -- Verschieben ist kein Verlust --")
    asyncio.run(run_moves(access))
    print("\n  -- Versionen je Dashboard --")
    asyncio.run(run_versions(access))
    print("\n  -- Versionen nachtraeglich umbenennen --")
    asyncio.run(run_retitle(access))
    print("\n  -- Eine Version wieder aufheben --")
    asyncio.run(run_remove_version(access))
    print("\n  -- Eine Aenderung gezielt zuruecknehmen --")
    asyncio.run(run_undo(access))
    print("\n  -- Zwei beliebige Staende vergleichen --")
    asyncio.run(run_compare(access))
    print("\n  -- Blaettern statt abschneiden --")
    asyncio.run(run_paging(access))
    print("\n  -- Position ist keine Identitaet --")
    asyncio.run(run_positions(access))
    print("\n  -- Ein ganzer Abschnitt, als eine Sache --")
    asyncio.run(run_sections(access))
    print("\n  -- Geparkt, wenn der Abschnitt sich nicht mehr beweisen laesst --")
    asyncio.run(run_parking(access))
    print("\n  -- Benannte Einstellungen zuruecknehmen --")
    asyncio.run(run_settings(access))
    print("\n  -- Badges einer Ansicht zuruecknehmen --")
    asyncio.run(run_badges(access))
    print("\n  -- Sections als Einheit bewegen und zuruecknehmen --")
    asyncio.run(run_section_moves(access))
    print("\n  -- Ganze Section parken statt verweigern --")
    asyncio.run(run_section_parking(access))
    print("\n  -- Gruppiert nach Views, nicht nach Pfaden --")
    asyncio.run(run_missing_grouped_by_view(access))
    print("\n  -- Versionen, die von selbst entstehen --")
    asyncio.run(run_milestones(access))
    print("\n  -- Der Schalter fuer die Tagesversionen --")
    asyncio.run(run_daily_switch(access))
    print("\n  -- Den Stand sichern, bevor er ersetzt wird --")
    asyncio.run(run_keep_as_version(access))
    print("\n  -- Ein nicht aufgezeichneter Stand wird verweigert --")
    asyncio.run(check_an_unrecorded_state_is_refused_and_can_be_overridden(access))
    print("\n  -- Ein nicht aufgezeichneter Stand laesst sich nachholen --")
    asyncio.run(check_record_now_closes_an_unrecorded_gap(access))
    print("\n  -- Was die Seite nicht selbst ausrechnen darf --")
    asyncio.run(run_panel_fields(access))
    print("\n  -- Das Beobachten: Sensoren und Bericht --")

    # -- the measuring ------------------------------------------------------

    # Resolved through the registry rather than spelled out. An entity_id is
    # derived from the entity's *name*, not from its description key - the
    # reading whose key is `revisions` is called "Recorded states" and
    # therefore lives at `sensor.dashboard_history_recorded_states`. Writing
    # the ids out by hand means renaming a label silently breaks the checks.
    rows = entity_registry_rows(access)
    readings = {key: row["entity_id"] for key, row in rows.items()}
    check(
        "all six readings are registered",
        set(readings)
        == {"last_capture", "size", "revisions", "dashboards", "versions", "startup"},
        f"got {sorted(readings)}",
    )
    # Its own class, not a `Reading`, so the category and the device are
    # set in a second place - checked against a reading that has them.
    startup_row = rows.get("startup", {})
    check(
        "the startup reading is diagnostic and on the readings' device",
        startup_row.get("entity_category") == "diagnostic"
        and startup_row.get("device_id") is not None
        and startup_row.get("device_id") == rows.get("versions", {}).get("device_id"),
        f'category={startup_row.get("entity_category")} '
        f'device={startup_row.get("device_id")}',
    )
    check_startup_time(access, readings, "after the start")

    # The secret is observed through its effect, not read out: no API hands
    # out `entry.data`. `stored_daily_versions` had to learn the same thing
    # on 2026-09-05 about `entry.options` - the entry endpoint returns
    # seventeen fields and neither of those two among them.
    #
    # Before the first download, and that is the point of asking here: the
    # id mapping needs the secret at the *first refresh*, long before
    # anybody asks for a file. Asked after the download it would prove
    # nothing, because the download makes one too.
    before_ids = entity_attributes(access, readings["dashboards"]).get("ids", {})
    check(
        "the ids exist before any report was downloaded",
        bool(before_ids)
        and all(
            len(i) == 8 and all(c in "0123456789abcdef" for c in i) for i in before_ids
        ),
        f"ids={sorted(before_ids)[:3]}",
    )

    names = list(before_ids.values())
    # The count, not the names. This check exists because the privacy
    # check below passes vacuously on an empty mapping - printing the very
    # names it guards would be a poor way to make that point, and a run of
    # this script is a thing people paste into issues.
    check(
        "there is at least one dashboard to be careless with",
        bool(names),
        f"{len(names)} dashboards",
    )

    downloaded = diagnostics(access)
    body = downloaded.get("data", {})

    # The exact set, not a subset: a missing block is what a subset
    # check lets through, and the schema has to move with the shape.
    check(
        "the report carries exactly its blocks, schema 2",
        set(body)
        == {
            "schema", "measured_at", "stale",
            "environment", "settings", "startup", "totals", "dashboards",
        }
        and body.get("schema") == 2,
        f"got {sorted(body)} schema={body.get('schema')}",
    )

    # Two checks, because the two halves of this file carry two different
    # promises (spec B6), and one check over both could only hold the
    # weaker of them.
    #
    # Ours is the `data` block, and there the promise is absolute.
    report_haystack = "\n".join(_strings(body))
    leaked = [name for name in names if name in report_haystack]
    check(
        "no dashboard name appears in the report itself",
        not leaked,
        f"leaked={leaked}",
    )

    # The envelope is Home Assistant's, and the pytest case cannot see it
    # at all - it does not exist there, and it is exactly what the first
    # draft of the spec overlooked. A test that checks only what you built
    # yourself would not have found that.
    #
    # `integration_manifest` comes out of the haystack rather than one
    # name coming out of the needles. It lists this integration's static
    # dependency "lovelace", and an installation may have a dashboard of
    # that url_path - so the earlier form excused the *name* everywhere
    # in the file, including places where it would have been a real leak.
    # Excusing the one block with fixed, known content excuses it only
    # where it is known to be harmless, and the next such constant needs
    # no new exception.
    envelope = {
        key: value
        for key, value in downloaded.items()
        if key not in ("data", "integration_manifest")
    }
    leaked = [name for name in names if name in "\n".join(_strings(envelope))]
    check(
        "no dashboard name appears in Home Assistant's envelope either",
        not leaked,
        f"leaked={leaked}",
    )

    states = {key: entity_state(access, entity) for key, entity in readings.items()}
    check(
        "the sensors show what the report says",
        str(body["totals"]["revisions"]) == states["revisions"]
        and str(body["totals"]["dashboards_live"]) == states["dashboards"],
        f'report={body["totals"]["revisions"]}/{body["totals"]["dashboards_live"]} '
        f'sensors={states["revisions"]}/{states["dashboards"]}',
    )

    startup_entity = readings.get("startup")
    startup_state = (
        _seconds(entity_state(access, startup_entity)) if startup_entity else None
    )
    startup_index = (
        _seconds(entity_attributes(access, startup_entity).get("index_build"))
        if startup_entity
        else None
    )
    check(
        "the report carries the startup time the sensor shows",
        startup_state is not None
        and body.get("startup") == {"seconds": startup_state, "index_build": startup_index},
        f'report={body.get("startup")} sensor={startup_state}/{startup_index}',
    )

    # -- and what a reload leaves behind ------------------------------------

    reload_entry(access)

    after = entity_ids(access)

    async def _reading(entity: str):
        return entity_state(access, entity)

    # Through `_wait_for`, the one loop behind every wait in this file -
    # it hands back the last answer, so a check that follows can say what
    # was there. The opening pass runs in a background task (B4) and takes
    # a few seconds on a grown bench.
    asyncio.run(
        _wait_for(
            lambda: _reading(after["revisions"]),
            lambda value: value not in (None, "unknown"),
            30,
        )
    )

    # Asked once. Two calls each pulled a full `/api/states` dump, and the
    # number in the failure message could differ from the one the check
    # failed on.
    standing = count_entities(access, "sensor.dashboard_history")
    check(
        "a reload leaves exactly the six readings, none orphaned",
        set(after) == set(readings) and standing == 6,
        f"{sorted(after)} / {standing}",
    )
    # After the wait above, and that is enough: `_async_open` sets the
    # startup time before the first measurement, so a `revisions` that
    # is no longer `unknown` means the startup time is in too.
    check_startup_time(access, after, "after a reload")
    check(
        "the ids survive a reload unchanged",
        entity_attributes(access, after["dashboards"]).get("ids", {}) == before_ids,
        "a changed id means a new secret was made where one existed",
    )

    # Counting entities is not enough: a listener left hanging on the old
    # store would still be subscribed, and a coordinator left behind would
    # still be running. What this can show is that a *new* change still
    # arrives after a reload - that the wiring is intact. It cannot show
    # that nothing is wired twice; see the note on the second check below.
    stamp_before = entity_state(access, after["last_capture"])
    revisions_before = int(entity_state(access, after["revisions"]))
    asyncio.run(touch_probe(access))
    asyncio.run(
        _wait_for(
            lambda: _reading(after["last_capture"]),
            lambda value: value != stamp_before,
            30,
        )
    )
    # A fixed grace period on top: the debouncer's cooldown is ten
    # seconds, and a second measurement arriving late must have landed
    # before the counts below are read.
    time.sleep(12)
    check(
        "after a reload a recorded change still moves the timestamp",
        entity_state(access, after["last_capture"]) != stamp_before,
        f"still {stamp_before}",
    )
    # Deliberately NOT called a proof that no second listener survived the
    # reload, which is what an earlier version of this comment claimed.
    # `revisions` counts commits in the repository, and a duplicated
    # listener would cause two *measurements* of the same history, not two
    # commits - this check could not go red for it. What it does prove is
    # that one save still makes exactly one revision after a reload, which
    # is worth having on its own. That no second listener exists rests on
    # `entry.async_on_unload` and the platform unload in
    # `async_unload_entry`, and is not observable from outside the process.
    check(
        "after a reload one save still makes exactly one revision",
        int(entity_state(access, after["revisions"])) == revisions_before + 1,
        f"{revisions_before} -> {entity_state(access, after['revisions'])}",
    )
    print(f"\n{len(_passed)} von {len(_passed) + len(_failed)} Prüfungen bestanden")
    if _failed:
        print("Fehlgeschlagen: " + ", ".join(_failed))
        sys.exit(1)
