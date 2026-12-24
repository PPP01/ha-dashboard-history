# Eignungsprüfung der Dashboards – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Das Panel und ein Sammeleintrag unter »Reparaturen« zeigen, in welchen Dashboards Undo und Put back an Ansichten ohne eindeutigen URL-Pfad scheitern würden, und beheben es einzeln oder gesammelt.

**Architecture:** Ein neues Modul ohne Home Assistant (`checkup.py`) enthält alle Entscheidungen. `monitor.py` ruft es beim Start und nach Änderungen auf, merkt sich Ausgeblendetes und pflegt den Reparatureintrag. `operations.py` bietet Prüfen, Korrigieren und Ausblenden an, WebSocket, Dienste und Panel sind dünne Häute darüber.

**Tech Stack:** Python, Home Assistant ab 2025.7, JavaScript ohne Framework, `pytest`, Node für die Panel-Tests, `tests/integration/run_checks.py` gegen den Testcontainer.

**Spec:** `docs/superpowers/specs/2026-12-24-eignungspruefung-design.md`, freigegeben am 2026-12-24.

**Voraussetzung:** Spec und Plan sind committet.

**Erprobt:** Am 2026-12-24 liefen die Tests aus Task 1 in einer Wegwerf-Kopie gegen einen Prototyp von `checkup.py`: 52 bestanden, Komplexitätsprüfung und `lint-imports` grün. Alles ab Task 2 ist noch nicht ausgeführt.

**Reviews:** Runde 1 vom 2026-12-24 (`…-review-1-terra.md`, `-gemini.md`, `-astra.md`, `-gemini-risiko.md`) ist eingearbeitet. Nicht übernommen: Pfade nicht aufgezeichneter Dashboards prüfen (dort gibt es kein Undo) und eine eigene Wiederholung nach einem Fehler beim Start (das nächste Speichern oder Öffnen der Übersicht prüft neu).

## Umfang

Minimal nötig:

- Zwei Regeln, Pfadvorschlag, Korrektur mit Vorschau.
- Übersicht im Panel, Zahl in der Seitenleiste, Zeile über dem Verlauf.
- Ein Reparatureintrag und Ausblenden je Dashboard.

Bewusst nicht enthalten: Ampel, Korrektur ohne Bestätigung, Meldung von Links per Nummer, Änderungen am Undo-Kern, Ausblenden je Hinweis, ein Dienst zum Ausblenden (nur im Panel).

**Zwei Präzisierungen gegenüber der Spec:**

- Nach jedem Speichern werden alle Dashboards geprüft, nicht nur das gespeicherte. Das kostete für 19 Dashboards zusammen höchstens 11 ms und erspart einen zweiten Weg für neue und gelöschte Dashboards.
- Der Reparatureintrag verlinkt das Panel über `learn_more_url="homeassistant://dashboard-history"`. Das Frontend von 2026.11.0 kennt diese Form, damit ist der offene Punkt der Spec beantwortet.

## Global Constraints

- Code, Kommentare, Oberflächentexte und Commit-Nachrichten Englisch. Subject im Imperativ, höchstens 50 Zeichen, Body mit höchstens 72 Zeichen je Zeile.
- `checkup.py` importiert weder Home Assistant noch ein anderes Modul des Pakets.
- Nichts blockiert den Start. Fehler der Prüfung werden geloggt und geschluckt und stören weder Speichern noch Aufzeichnung.
- Jeder Dienst ist ein Admin-Dienst, jeder WebSocket-Befehl läuft durch `_command` und verlangt damit Admin-Rechte.
- Geschrieben wird nur mit `confirm: true` **und** passendem Prüfwert je Dashboard.
- `analyze/` und `restore.py` werden nicht geändert.
- `tools/complexity-baseline.json` wird nicht geändert, `services.async_register` nicht erweitert.
- Uncommittete Änderungen des Autors (`CLAUDE.md`, `docker/compose.yaml`, `docker/compose.demo.yaml`, die Pläne vom 2026-10-16) nicht anfassen und nicht mitcommitten. Nur die im Task genannten Dateien stagen.
- Commits nur auf einem eigenen Branch und erst, wenn der Autor die Umsetzung freigegeben hat. Kein Push, kein Tag, kein Release.
- Testdashboards nur unter ihrem genauen Schlüssel anlegen, ändern und löschen.

## Review Focus

1. Jemand speichert das Dashboard nach der Vorschau, auch noch während der Aufzeichnung kurz vor dem Schreiben: Es wird nichts überschrieben, und die übrigen Dashboards werden trotzdem korrigiert (Task 3, `run_checks.py` und `run_save_guard.py`).
2. Ein Dashboard lässt sich vorübergehend nicht laden: Der ignorierte Reparatureintrag darf danach nicht wieder auftauchen (Task 1, `test_a_dashboard_that_could_not_be_read_keeps_its_count`).
3. Ein Titel enthält HTML oder Anführungszeichen: Übersicht und Dialog zeigen ihn als Text (Task 4 und 5).
4. Der Pfad wird im Dialog geändert und sofort bestätigt: Geschrieben wird nur, was in der Vorschau stand (Task 3 über den Prüfwert, Task 5 über den gesperrten Knopf).
5. Die Integration wird während einer Prüfung entfernt: Der Reparatureintrag kommt nicht zurück (Task 2, `run_unload.py`).

## Dateien

| Datei | Änderung |
|---|---|
| `custom_components/dashboard_history/checkup.py` | **neu:** Regeln, Vorschlag, Korrektur, Zählung |
| `custom_components/dashboard_history/monitor.py` | **neu:** Auslöser, Speicher, Reparatureintrag |
| `custom_components/dashboard_history/snapshot.py` | `async_survey`, `async_save_if_unchanged` |
| `custom_components/dashboard_history/const.py` | `ISSUE_CHECKUP`, `CHECKUP_DELAY`, `FIXES` |
| `custom_components/dashboard_history/__init__.py` | Monitor anlegen, starten, stoppen, aufräumen |
| `custom_components/dashboard_history/operations.py` | `async_checkup`, `async_fix_paths`, `async_hide_hints` |
| `custom_components/dashboard_history/websocket_api.py`, `services.py`, `services.yaml` | Häute |
| `custom_components/dashboard_history/strings.json`, `translations/en.json` | Text des Eintrags, beide gleich |
| `custom_components/dashboard_history/panel/checkup.js` | **neu:** Markup der Übersicht und der Vorschau |
| `custom_components/dashboard_history/panel.js`, `panel/dialogs.js`, `panel/style.js` | Einbau |
| `tests/test_checkup.py`, `tests/integration/run_save_guard.py` | **neu** |
| `tests/test_integration_files.py`, `test_panel_assets.py`, `test_panel_behaviour.py`, `tests/integration/run_checks.py`, `run_unload.py` | ergänzt |
| `pyproject.toml`, `docs/*`, `CHANGELOG.md` | nachgezogen |

---

### Task 1: Die Regeln

**Files:**
- Create: `custom_components/dashboard_history/checkup.py`
- Create: `tests/test_checkup.py`
- Modify: `pyproject.toml` (Vertrag »The core modules stay free of Home Assistant«)

**Interfaces:**
- Produces, alles in `checkup.py`:
  - `MISSING_PATH = "missing_path"`, `DUPLICATE_PATH = "duplicate_path"`
  - `Hint` (frozen dataclass): `rule: str`, `view: int` (Position ab 0), `title: str`, `path: str | None`, `suggestion: str`
  - `find_hints(config: dict) -> list[Hint]`
  - `suggest_path(title, view: int, taken: set[str]) -> str`
  - `path_error(path) -> str | None`
  - `apply_paths(config: dict, paths: dict[int, str]) -> dict`, wirft `ValueError` mit einem Satz für Menschen
  - `costs_undo(config: dict, paths: dict[int, str]) -> bool`
  - `stamp(config: dict, paths: dict[int, str]) -> str`
  - `edit_url(key: str, hint: Hint) -> str`
  - `unrecorded(states: list[tuple[str, str, bool]]) -> dict[str, str]`: Eingabe je Dashboard Schlüssel, Status (`ok`, `yaml`, `never_saved`, `failed`) und ob der Schlüssel zulässig ist. Ausgabe Schlüssel → `yaml`, `never_saved` oder `unsafe_key`
  - `Standing` (frozen dataclass): `counts: dict[str, int]`, `visible: dict[str, int]`, `raise_again: bool`
  - `settle(before: dict[str, int], seen: dict[str, int | None], hidden: set[str]) -> Standing`

- [ ] **Step 1: Test schreiben** – `tests/test_checkup.py`:

```python
"""The dashboard check: what it reports, what it suggests, what a fix changes."""

import copy

import pytest

import checkup
import restore
from analyze import find_removed, plan_undo


def view(title=None, path=None, cards=()):
    made = {"cards": [{"type": "tile", "entity": entity} for entity in cards]}
    if title is not None:
        made["title"] = title
    if path is not None:
        made["path"] = path
    return made


def board(*views):
    return {"views": list(views)}


def found(config):
    return [(hint.rule, hint.view, hint.suggestion) for hint in checkup.find_hints(config)]


def test_a_view_without_a_path_is_reported_even_when_it_is_the_only_one():
    assert found(board(view("Home"))) == [("missing_path", 0, "home")]
    assert found(board(view("Home", ""))) == [("missing_path", 0, "home")]


def test_only_the_later_view_of_a_shared_path_is_reported():
    assert found(board(view("A", "x"), view("B", "x"), view("C", "x"))) == [
        ("duplicate_path", 1, "b"), ("duplicate_path", 2, "c"),
    ]


@pytest.mark.parametrize("config", [
    {}, {"views": None}, {"views": []}, {"views": "odd"}, {"strategy": {"type": "map"}},
    board(view("A", "a")), board(view("A", 12)), board(view("A", ["odd"])),
])
def test_nothing_to_report(config):
    assert found(config) == []


def test_no_path_is_what_the_undo_core_takes_for_none():
    # analyze/model.py names a view by `view.get("path") or its position`.
    for path in (None, 0):
        assert found({"views": [{"title": "Home", "path": path}]}) == [("missing_path", 0, "home")]


def test_a_view_of_sections_is_a_view_like_any_other():
    sections = {"type": "sections", "title": "Home", "sections": [{"cards": []}], "badges": []}
    assert found({"views": [sections]}) == [("missing_path", 0, "home")]


def test_an_entry_that_is_no_view_is_skipped_but_counted():
    assert found({"views": ["odd", view("Home")]}) == [("missing_path", 1, "home")]


@pytest.mark.parametrize(("title", "expected"), [
    ("Küche & Bad", "kueche-bad"), ("Straße", "strasse"), ("Café", "cafe"),
    ("  -- Büro --  ", "buero"), ("2026", "view-2026"), (2026, "view-2026"),
    ("🏠", "view-4"), ("", "view-4"), (None, "view-4"), ("---", "view-4"),
    ("Übersicht", "uebersicht"), ("α", "view-4"),
    ("hass unused entities", "hass-unused-entities-2"),
])
def test_the_suggestion_comes_from_the_title(title, expected):
    assert checkup.suggest_path(title, 3, set()) == expected
    assert checkup.path_error(expected) is None


def test_two_views_of_one_name_get_two_paths():
    assert [h[2] for h in found(board(view("Home"), view("Home")))] == ["home", "home-2"]
    assert [h[2] for h in found(board(view("Home"), view("X", "home"), view("Y", "home-2")))] == ["home-3"]
    assert [h[2] for h in found(board(view("X", "x"), view("X", "x")))] == ["x-2"]


@pytest.mark.parametrize("path", ["", "a b", "a/b", "ä", "12", "hass-unused-entities", "a\n", 12, None])
def test_a_path_home_assistant_would_not_take_is_refused(path):
    assert checkup.path_error(path)
    with pytest.raises(ValueError):
        checkup.apply_paths(board(view("Home")), {0: path})


def test_a_fix_changes_the_path_and_nothing_else():
    config = board(view("A", "a", ["a.1"]), view("Home", None, ["b.1"]))
    kept = copy.deepcopy(config)
    fixed = checkup.apply_paths(config, {1: "home"})
    assert config == kept
    assert fixed["views"][1].pop("path") == "home"
    assert fixed == kept


def test_an_underscore_is_fine():
    assert checkup.path_error("my_view") is None


def test_a_fix_never_makes_a_shared_path():
    with pytest.raises(ValueError):
        checkup.apply_paths(board(view("A", "a"), view("B")), {1: "a"})
    with pytest.raises(ValueError):
        checkup.apply_paths(board(view("A"), view("B")), {0: "x", 1: "x"})


def test_one_of_three_shared_paths_can_be_fixed_alone():
    config = board(view("A", "x"), view("B", "x"), view("C", "x"))
    fixed = checkup.apply_paths(config, {1: "b"})
    assert [v["path"] for v in fixed["views"]] == ["x", "b", "x"]
    assert found(fixed) == [("duplicate_path", 2, "c")]


def test_a_view_nothing_is_wrong_with_cannot_be_renamed():
    for index in (0, 5):
        with pytest.raises(ValueError):
            checkup.apply_paths(board(view("A", "a"), view("B")), {index: "new"})


def test_the_stamp_covers_the_dashboard_and_the_chosen_paths():
    config = board(view("Home"))
    mine = checkup.stamp(config, {0: "home"})
    assert mine == checkup.stamp(copy.deepcopy(config), {0: "home"})
    assert mine != checkup.stamp(config, {0: "start"})
    assert mine != checkup.stamp(board(view("Home", None, ["a.1"])), {0: "home"})


def test_the_editor_is_reached_by_number():
    hint = checkup.find_hints(board(view("A", "x"), view("B", "x")))[0]
    assert checkup.edit_url("energie-2", hint) == "/energie-2/1?edit=1"
    assert checkup.edit_url("_default", hint) == "/lovelace/1?edit=1"


def test_what_is_not_recorded_and_why():
    states = [("_default", "never_saved", True), ("y", "yaml", True), ("a/b", "ok", False),
              ("fine", "ok", True), ("broken", "failed", True)]
    assert checkup.unrecorded(states) == {
        "_default": "never_saved", "y": "yaml", "a/b": "unsafe_key",
    }
    # Home Assistant moved the default dashboard there; `_default` stays empty.
    assert "_default" not in checkup.unrecorded([*states, ("lovelace", "ok", True)])
    assert checkup.unrecorded([("a/b", "yaml", False)]) == {"a/b": "yaml"}


def test_an_ignored_notice_returns_only_for_something_new():
    def again(before, seen, hidden=()):
        return checkup.settle(before, seen, set(hidden)).raise_again

    assert again({}, {"new": 1})
    assert again({"a": 1}, {"a": 2})
    assert not again({"a": 2}, {"a": 2})
    assert not again({"a": 2}, {"a": 1})
    assert not again({"a": 2}, {"a": 0})
    assert not again({"a": 1}, {"a": 2}, hidden=["a"])
    # Shown again after being hidden: its count was kept all along.
    assert not again(checkup.settle({}, {"a": 1}, {"a"}).counts, {"a": 1})


def test_a_dashboard_that_could_not_be_read_keeps_its_count():
    standing = checkup.settle({"a": 2, "gone": 1}, {"a": None, "b": 0}, set())
    assert standing.counts == {"a": 2, "b": 0}
    assert standing.visible == {"a": 2}
    assert not standing.raise_again


# What a new path costs. The dialog warns about exactly this, so the day one
# of these goes red the warning has to change too.


def test_a_new_path_blocks_older_undos_on_every_view():
    before = board(view("A", "a", ["a.1", "a.2"]), view("B", None, ["b.1"]))
    after = checkup.apply_paths(before, {})
    after["views"][0]["cards"].pop()
    fixed = checkup.apply_paths(after, {1: "b"})
    assert plan_undo(before, after, after).blocked is None
    assert plan_undo(before, after, fixed).blocked
    assert plan_undo(after, fixed, fixed).blocked
    assert checkup.costs_undo(after, {1: "b"})


def test_on_a_single_view_older_undos_survive():
    before = board(view("Home", None, ["a.1", "a.2"]))
    after = board(view("Home", None, ["a.1"]))
    fixed = checkup.apply_paths(after, {0: "home"})
    plan = plan_undo(before, after, fixed)
    assert plan.blocked is None
    assert restore.apply_undo(fixed, plan)["views"][0]["cards"] == before["views"][0]["cards"]
    assert not checkup.costs_undo(after, {0: "home"})


def test_put_back_offers_the_view_as_it_was_before_the_path():
    before = board(view("A", "a"), view("B", None, ["b.1"]))
    fixed = checkup.apply_paths(before, {1: "b"})
    offered = find_removed(before, fixed)
    assert [item.kind for item in offered] == ["view"]
    again = restore.reinsert(fixed, offered[0])
    assert sorted(v["title"] for v in again["views"]) == ["A", "B", "B"]


def test_a_change_after_the_fix_survives_a_view_moving():
    base = board(view("A", "a"), view("B", None, ["b.1"]))
    for fix, blocked in (({}, True), ({1: "b"}, False)):
        before = checkup.apply_paths(base, fix)
        after = copy.deepcopy(before)
        after["views"][1]["cards"].append({"type": "tile", "entity": "b.2"})
        today = copy.deepcopy(after)
        today["views"].insert(0, view("New", "new"))
        plan = plan_undo(before, after, today)
        assert bool(plan.blocked) is blocked
        if not blocked:
            assert restore.apply_undo(today, plan)["views"][2] == before["views"][1]


def test_a_shared_path_already_blocked_undo_before_the_fix():
    before = board(view("A", "x", ["a.1", "a.2"]), view("B", "x"))
    after = board(view("A", "x", ["a.1"]), view("B", "x"))
    assert plan_undo(before, after, after).blocked
    assert not checkup.costs_undo(after, {1: "b"})
    # Nor is there anything left to lose for a view without a path beside it.
    mixed = board(view("A", "x"), view("B", "x"), view("C"))
    assert not checkup.costs_undo(mixed, {1: "b", 2: "c"})


def test_what_costs_undo_counts_entries_the_way_the_core_does():
    before = {"views": ["odd", view("Home", None, ["a.1", "a.2"])]}
    after = {"views": ["odd", view("Home", None, ["a.1"])]}
    assert plan_undo(before, after, after).blocked is None
    assert plan_undo(before, after, checkup.apply_paths(after, {1: "home"})).blocked
    assert checkup.costs_undo(after, {1: "home"})
```

- [ ] **Step 2: Fehlschlag prüfen**

Run: `python3 -m pytest tests/test_checkup.py -q`
Expected: Abbruch beim Sammeln mit `ModuleNotFoundError: No module named 'checkup'`

- [ ] **Step 3: `checkup.py` schreiben**, mit den Signaturen oben. Festgelegt ist, was die Tests nicht erzwingen:
  - Gültig ist `[a-zA-Z0-9_-]+` über den **ganzen** Text (`fullmatch`, sonst rutscht `"a\n"` durch). Das ist die Regel aus Home Assistants eigenem Ansichtseditor.
  - Umlaute vor der Unicode-Zerlegung umschreiben (`ä` → `ae`), danach Akzente entfernen.
  - `find_hints` sammelt zuerst alle vorhandenen Pfade und nimmt jeden eigenen Vorschlag dazu, damit kein Vorschlag mit einem späteren zusammenstößt.
  - `apply_paths` arbeitet auf einer tiefen Kopie und nimmt nur Ansichten an, die `find_hints` meldet. Der Dienst soll kein allgemeines Umbenennen sein.
  - `stamp` ist ein SHA-256 über Konfiguration **und** gewählte Pfade. Dadurch lässt sich nur bestätigen, was die Vorschau gezeigt hat.
  - `costs_undo` ist genau dann wahr, wenn alle drei Punkte gelten: kein Hinweis `duplicate_path` in der Konfiguration (dann ist Undo schon heute blockiert), mehr als ein Eintrag in `views` (auch Einträge, die keine Ansicht sind, zählt der Kern mit) und mindestens eine gewählte Ansicht mit `missing_path`.
  - Ein `path`, der im Sinne von Python falsch ist (`None`, `""`, `0`), gilt als fehlend, wie in `analyze/model.py`. Andere Werte als Text werden beim Vergleich als `str(...)` behandelt und dürfen nicht abstürzen.
  - `settle` behält bei `None` (nicht lesbar) die alte Zahl und zählt Ausgeblendete in `counts` weiter mit.

- [ ] **Step 4: Vertrag ergänzen** – in `pyproject.toml` hinter `"custom_components.dashboard_history.keys",` die Zeile `"custom_components.dashboard_history.checkup",`

- [ ] **Step 5: Prüfen** (unabhängig voneinander, gleichzeitig startbar)

Run: `python3 -m pytest tests/test_checkup.py -q` · Expected: `52 passed`
Run: `python3 tools/complexity_ratchet.py` · Expected: `none grew`
Run: `lint-imports` · Expected: `2 kept, 0 broken`

- [ ] **Step 6: Commit** – `Add the rules of the dashboard check`

---

### Task 2: Prüfen, merken, melden

**Files:**
- Create: `custom_components/dashboard_history/monitor.py`
- Modify: `snapshot.py`, `const.py`, `__init__.py`, `strings.json`, `translations/en.json` (alle unter `custom_components/dashboard_history/`)
- Test: `tests/test_integration_files.py`, `tests/integration/run_checks.py`, `tests/integration/run_unload.py`

**Interfaces:**
- Consumes: `checkup.find_hints`, `edit_url`, `unrecorded`, `settle`; `keys.is_safe_key`
- Produces:
  - `snapshot.DashboardState` (frozen dataclass): `key: str`, `title: str`, `status: str`, `config: dict | None`
  - `snapshot.async_survey(hass) -> list[DashboardState] | None`
  - `const.ISSUE_CHECKUP = "dashboard_hints"`, `const.CHECKUP_DELAY = 2`
  - `monitor.CheckupMonitor(hass)` mit `async_start()`, `async_stop()`, `async_check() -> dict`, `async_hide(key: str, what: str, hidden: bool) -> None`, dazu `monitor.async_forget(hass)`
  - `hass.data[DOMAIN]["monitor"]`
- Antwort von `async_check()`, zugleich die Antwort von `async_checkup` in Task 3 und Eingabe des Panels:

```python
{
    "checked": True,  # False: Home Assistant could not be asked; all lists empty
    "failed": [],  # titles of dashboards that could not be read
    "dashboards": [  # only those with hints or hidden ones
        {"key": "energie-2", "title": "Energie", "hidden": False,
         "hints": [{"rule": "missing_path", "view": 9, "title": "Home", "path": None,
                    "suggestion": "home", "edit_url": "/energie-2/9?edit=1"}]},
    ],
    "unrecorded": [
        {"key": "_default", "title": "Overview", "reason": "never_saved", "hidden": False},
    ],
}
```

- [ ] **Step 1: Test für die Texte** in `tests/test_integration_files.py`:

```python
def test_the_checkup_issue_has_words():
    issue = _strings()["issues"]["dashboard_hints"]
    assert issue["title"]
    assert "{count}" in issue["description"]
    assert "{dashboards}" in issue["description"]
```

- [ ] **Step 2: Fehlschlag prüfen** – `python3 -m pytest tests/test_integration_files.py -q` · Expected: `KeyError: 'dashboard_hints'`

- [ ] **Step 3: Texte** in `strings.json` und gleichlautend in `translations/en.json` unter `issues`:

```json
"dashboard_hints": {
  "title": "Some dashboards can be set up better for undo",
  "description": "Hints found: {count}, in these dashboards: {dashboards}.\n\nViews without a URL path of their own are only known by their position. Once views are moved, added or deleted, Dashboard History can no longer take back single changes there.\n\nOpen the Dashboard History panel and choose **Dashboard check** to fix this or to hide a dashboard. Your dashboards themselves work fine, and this message disappears once nothing is left."
}
```

- [ ] **Step 4: `snapshot.async_survey`** – ein Eintrag je Dashboard aus `_lovelace_dashboards`. `None`, wenn die Lovelace-Daten nicht in erwarteter Form vorliegen. Status `yaml`, wenn `mode` nicht `MODE_STORAGE` ist, `never_saved` bei `ConfigNotFound`, `failed` bei jeder anderen Ausnahme (geloggt), sonst `ok` mit `config`. `failed` auch, wenn `async_load(False)` kein Dict liefert. Titel aus `dashboard.config["title"]`, ersatzweise der Schlüssel, für `DEFAULT_DASHBOARD_KEY` ohne Titel `"Overview"`. Beim Standard-Dashboard ist `dashboard.config` `None`, deshalb vorher auf Dict prüfen wie in `async_get_all_meta`.

- [ ] **Step 5: `CheckupMonitor`**
  - Speicher: `helpers.storage.Store(hass, 1, f"{DOMAIN}.checkup")` mit `{"hidden": [], "hidden_unrecorded": [], "counts": {}}`. Beim ersten Bedarf laden, nur bei Änderung speichern.
  - `async_check` läuft vollständig unter einem `asyncio.Lock`: `async_survey`, dann `find_hints` je Dashboard mit Status `ok` und zulässigem Schlüssel. `seen[key]` ist die Zahl der Hinweise, `None` bei `failed`, sonst `0`. Danach `settle`. Bei `None` aus `async_survey` wird nichts verändert und `checked: False` geantwortet. Dasselbe gilt, wenn nach `async_survey` `_stopped` gesetzt ist, sonst legte eine auslaufende Prüfung die gerade gelöschte Speicherdatei neu an. Titel mit Status `failed` kommen nach `failed`. Scheitert das Speichern des `Store`, wird das geloggt und die Antwort trotzdem gegeben.
  - Schlüssel, die nicht mehr in der Aufnahme stehen, fallen aus `hidden` und `hidden_unrecorded` heraus.
  - Reparatureintrag, im `try` mit Log wie in `capture._report_unrecorded`: Ist `visible` leer, löschen. Sonst bei `raise_again` erst löschen, dann `ir.async_create_issue` mit `is_fixable=False`, `is_persistent=False`, `severity=ir.IssueSeverity.WARNING`, `learn_more_url="homeassistant://dashboard-history"` und den Platzhaltern `count` (Summe von `visible`) und `dashboards` (Titel, mit Komma getrennt). Das Löschen macht einen ignorierten Eintrag wieder sichtbar, weil Home Assistant das Ignorieren am Eintrag speichert.
  - `async_start`: `EVENT_LOVELACE_UPDATED` und `EVENT_PANELS_UPDATED` abonnieren, danach einmal prüfen. Die Ereignisse stoßen über `async_call_later` eine Prüfung nach `CHECKUP_DELAY` Sekunden an, ein neues Ereignis stellt den Timer zurück. Ausnahmen darin werden geloggt und geschluckt. `EVENT_PANELS_UPDATED` wie in `capture.py` mit Rückfall importieren.
  - `async_stop`: `_stopped` setzen, Abos und Timer lösen, dann einmal auf den Lock warten. Nach `_stopped` tun `async_start` und jede Prüfung nichts mehr am Reparatureintrag.
  - `async_hide(key, what, hidden)`: `what` ist `"hints"` oder `"unrecorded"`, alles andere ein `ValueError`. Laden, Ändern und Speichern laufen unter demselben Lock wie `async_check`, sonst überschreibt eine laufende Prüfung das Ausblenden. Danach prüft der Aufrufer neu, außerhalb des Locks, denn `asyncio.Lock` lässt sich nicht zweimal nehmen.
  - `async_forget(hass)`: Eintrag und Speicherdatei löschen (`Store.async_remove`).

- [ ] **Step 6: Einhängen in `__init__.py`** – in `async_setup_entry` anlegen und unter `"monitor"` in `hass.data[DOMAIN]` ablegen. In `_async_open` nach dem Öffnungslauf und vor `milestones.async_lay_the_floor` mit eigenem `try/except` starten. In `async_unload_entry` stoppen, in `async_remove_entry` `async_forget` aufrufen. Beim Entladen bleibt der Eintrag stehen, aus dem Grund, der dort für `recording_failed` schon steht.

- [ ] **Step 7: Prüfung am Container** – in `run_checks.py` `run_checkup(access)` anlegen und nach `run_refusals` aufrufen, Überschrift `-- Die Eignungspruefung --`. Eigene Dashboards genau `dh-checkup`, `dh-checkup-two` und `dh-checkup-gone`. Fehlende zuerst mit `lovelace/dashboards/create` anlegen wie in `run_refusals`, dann die ersten beiden mit gültigen Pfaden speichern und eine Prüfung abwarten. Der Eintrag kann schon bestehen, weil andere Testdashboards Ansichten ohne Pfad haben. Geprüft wird deshalb immer der eigene Titel, nie die Gesamtzahl. In dieser Task prüft die Funktion über `repairs/list_issues`:
  - `"a view without a path raises the checkup issue"`: `dh-checkup` mit einer Ansicht `Home` ohne Pfad speichern, `CHECKUP_DELAY + 2` Sekunden warten. `issue_id == "dashboard_hints"` ist da, der Titel des Dashboards steht in `translation_placeholders["dashboards"]`.
  - `"an ignored notice stays ignored on an unrelated save"`: `repairs/ignore_issue` mit `ignore=True`, dasselbe Dashboard mit einer weiteren Karte speichern. `ignored` ist weiterhin `True`.
  - `"and returns for a new dashboard"`: `dh-checkup-two` ohne Pfad speichern. `ignored` ist `False`. Damit das bei jedem Lauf gilt, speichert die Funktion beide Dashboards am Ende wieder mit gültigen Pfaden.
  - `"a deleted dashboard leaves the notice"`: `dh-checkup-gone` ohne Pfad speichern, sein Titel erscheint. Genau dieses Dashboard mit `lovelace/dashboards/delete` löschen, der Titel verschwindet.
  - In `tests/integration/run_unload.py`, das ohne laufende Instanz im Container arbeitet: `async_survey` durch eine Fassung ersetzen, die auf ein `asyncio.Event` wartet, `async_check` starten, `async_stop` aufrufen, das Event setzen. `async_stop` endet erst nach der Prüfung, und danach gibt es keinen Eintrag `dashboard_hints` und keinen Schreibzugriff auf den `Store`. Mit derselben angehaltenen Aufnahme: `async_hide` während einer laufenden Prüfung aufrufen, beide zu Ende laufen lassen, das Dashboard ist ausgeblendet.

- [ ] **Step 8: Prüfen**

Run: `python3 -m pytest tests/ -q` · Expected: `0 failed`
Run: `docker restart dashboard-history-test`, danach `DASHBOARD_HISTORY_CHECK_DASHBOARD=dh-undo-check python3 tests/integration/run_checks.py` · Expected: alle neuen Prüfungen `ok`. »the missing card is found and named« war schon vorher rot, sonst nichts.
Run: `docker exec -i dashboard-history-test python3 - < tests/integration/run_unload.py` · Expected: alle Prüfungen `ok`

- [ ] **Step 9: Commit** – `Report dashboards that undo cannot rely on`

---

### Task 3: Korrigieren und ausblenden

**Files:**
- Modify: `custom_components/dashboard_history/operations.py`, `snapshot.py`, `const.py`, `websocket_api.py`, `services.py`, `services.yaml`, `__init__.py`
- Create: `tests/integration/run_save_guard.py`
- Test: `tests/integration/run_checks.py`

**Interfaces:**
- Consumes: `checkup.*` aus Task 1, `CheckupMonitor` aus Task 2, `operations._preview`, `_keep_the_live_state`, `snapshot.async_get_config`
- Produces:
  - `snapshot.async_save_if_unchanged(hass, key: str, expected: dict, config: dict) -> bool`: `False`, wenn inzwischen etwas anderes gespeichert wurde
  - `const.FIXES`: Liste aus `{"dashboard": str, "views": [{"view": int, "path": str}], "stamp": str (optional)}`, einmal definiert und von beiden Türen benutzt wie `KEEP_AS_VERSION`, auch mit `vol.Any(None, …)`, denn das Panel schickt für »alle« `null`
  - `async_checkup(hass, store) -> dict`: die Antwort von `async_check()`
  - `async_hide_hints(hass, store, key: str, what: str, hidden: bool) -> dict`: danach die frische Antwort von `async_check()`
  - `async_fix_paths(hass, store, fixes: list[dict] | None = None, confirm: bool = False) -> dict`
  - WebSocket `dashboard_history/checkup`, `/hide_hints` (`dashboard`, `what`, `hidden`), `/fix_paths` (`fixes`, `confirm`)
  - Dienste `checkup` und `fix_paths`
- Antwort der Vorschau. `error` je Dashboard, dann ist `stamp` `None`, `diff` leer und `costs_undo` `False`:

```python
{"applied": False, "dashboards": [
    {"key": "energie-2", "title": "Energie", "stamp": "3f…", "costs_undo": True,
     "views": [{"rule": "missing_path", "view": 9, "title": "Home", "path": None,
                "suggestion": "home", "edit_url": "…", "chosen": "home"}],
     "diff": "--- live/energie-2\n…", "error": None}]}
```

- Antwort nach dem Schreiben. `applied` oben ist wahr, sobald ein Dashboard geschrieben wurde:

```python
{"applied": True, "dashboards": [
    {"key": "energie-2", "title": "Energie", "applied": True, "error": None}]}
```

- [ ] **Step 1: Prüfungen** in `run_checkup`, alle über den WebSocket, soweit nicht anders genannt. `dh-checkup` hat zwei Ansichten `Home` ohne Pfad, `dh-checkup-two` eine:
  - `"the check names view, suggestion and editor link"`: Hinweise `home` und `home-2`, `edit_url` `/dh-checkup/0?edit=1`
  - `"a preview writes nothing"`: `fix_paths` ohne `confirm`, danach ist `lovelace/config` unverändert und `diff` nicht leer
  - `"the preview warns only where undo is lost"`: `costs_undo` ist bei `dh-checkup` `True`, bei `dh-checkup-two` `False`
  - `"a confirmation without a stamp is refused"`: `applied` falsch, `error` gesetzt, Konfiguration unverändert
  - `"a stamp does not cover other paths"`: Prüfwert der Vorschau mit anderem Pfad bestätigt, verweigert
  - `"a dashboard changed meanwhile is left alone, the other is fixed"`: beide in der Vorschau, dann `dh-checkup` speichern, dann beide bestätigen. `dh-checkup` meldet `error` und behält seine Karten, `dh-checkup-two` hat `path: home`
  - `"one fix is one save"`: `lovelace_updated` abonnieren und die Ereignisse für `dh-checkup-two` zählen: genau eines. Zusätzlich warten, bis die Aufzeichnung da ist (`_wait_for_newest`)
  - `"an invalid path is refused by the server"`: Vorschau mit `path: "a b"` liefert `error` am Dashboard und keinen Prüfwert
  - `"a hidden dashboard is skipped by fix all"`: nach `hide_hints` fehlt es in `fix_paths` ohne `fixes`, steht in `checkup` mit `hidden: True` und fehlt im Reparatureintrag. Danach wieder einblenden
  - `"the notice goes when nothing visible is left"`: alle übrigen Dashboards mit Hinweisen ausblenden, beide eigenen beheben, Eintrag ist weg. Im `finally` nur die Dashboards einblenden, die diese Prüfung ausgeblendet hat
  - `"the service raises where nothing was fixed"`: Dienst `fix_paths` mit `confirm` und ohne Prüfwert wirft `service_validation_error`
  - in `run_permissions` die Liste um `("checkup", {})` und `("fix_paths", {})` sowie `("hide_hints", …)` mit gültigen Feldern ergänzen, dazu beide Dienste als Nicht-Admin aufrufen: `unauthorized`
  - **`tests/integration/run_save_guard.py`**, neu, Aufbau und Aufruf wie `run_unload.py` (im Container, ohne laufende Instanz, über `stdin`). Es ruft die echten Funktionen mit nachgebauten Dashboard-Objekten auf, deren `async_load(False)` dasselbe Objekt liefert und deren `async_save` mitzählt:
    - `"an unchanged dashboard is saved once"`: `async_save_if_unchanged` liefert `True`, genau ein `async_save`
    - `"a save in between is not overwritten"`: Vor dem Aufruf wird ein anderer Stand gespeichert. `False`, kein weiteres `async_save`
    - `"true and 1 are not the same state"`: wie oben, der fremde Stand unterscheidet sich nur in `True` statt `1`
    - `"no other dashboard is loaded on the way"`: Ein zweites Dashboard wirft in `async_load`. Das erste wird trotzdem gespeichert
    - `"a save during the recording wins"`: `operations._keep_the_live_state` durch eine Fassung ersetzen, die währenddessen einen fremden Stand speichert. `async_fix_paths` meldet `error`, der fremde Stand bleibt
    - `"nothing is written when the state could not be kept"`: `_keep_the_live_state` liefert eine Notiz. `error`, kein `async_save`
    - `"one broken dashboard does not stop the others"`: `async_save` des ersten wirft `OSError`. Das zweite wird korrigiert, das erste trägt `error`
    - `"a failed last check does not hide what was written"`: `async_check` wirft am Ende, die Antwort meldet trotzdem `applied: True`

- [ ] **Step 2: Fehlschlag prüfen** – `run_checks.py` wie in Task 2, Step 8 · Expected: die neuen Prüfungen scheitern mit `unknown_command`. `run_save_guard.py` scheitert mit `AttributeError`

- [ ] **Step 3a: `snapshot.async_save_if_unchanged`** – das ist der Schutz vor dem Überschreiben, deshalb hier ausgeschrieben:

```python
async def async_save_if_unchanged(
    hass: HomeAssistant, key: str, expected: dict, config: dict
) -> bool:
    """Save, but only over the very state `expected` was read as.

    `expected` has to be the object `async_get_config` handed out: Home
    Assistant replaces it on every save, so identity answers what `==`
    cannot (`True == 1`). Only this one dashboard is read, because loading
    another one could pause here, and a save heard in that pause would be
    overwritten unseen. There is no pause between the comparison and the
    moment `async_save` puts the new state in place.
    """
    for url_path, dashboard in (_lovelace_dashboards(hass) or {}).items():
        if dashboard_key(url_path) == key:
            if await dashboard.async_load(False) is not expected:
                return False
            await dashboard.async_save(config)
            return True
    raise HomeAssistantError(f"unknown dashboard: {key}")
```

  In `LovelaceStorage` (2026.11.0) wartet `async_load(False)` nur, solange das Dashboard noch nie geladen wurde, und `async_save` ersetzt den Stand, bevor es auf die Datei wartet. `async_get_config`, `async_save_config` und ihre übrigen Aufrufer bleiben unverändert.

- [ ] **Step 3b: `async_fix_paths`**, auf kleine Hilfsfunktionen verteilt, damit die Komplexitätsprüfung grün bleibt:
  - `fixes is None`: alle nicht ausgeblendeten Dashboards aus `async_check()` mit ihren Vorschlägen. Leere Liste, leere `views` an einem Dashboard, doppelt genanntes Dashboard oder doppelt genannte Ansicht: `{"applied": False, "error": …}`. Bei `confirm` ohne `fixes` oder mit fehlendem `stamp` ebenso, es wird dann gar nichts geschrieben.
  - Eine synchrone Hilfsfunktion rechnet je Dashboard Prüfwert, korrigierte Kopie, Diff und den Text des alten Stands (`stamp`, `apply_paths`, `_preview`). Vorschau **und** Schreiben rufen sie im Executor auf, nichts davon läuft im Event-Loop. `ValueError` wird zu `error` an diesem Dashboard, ebenso ein Dashboard ohne gespeicherte Konfiguration.
  - Schreiben je Dashboard nacheinander: Stand mit `async_get_config` lesen und **dieses Objekt behalten**, Hilfsfunktion im Executor, `stamp` vergleichen, `_keep_the_live_state` mit dem alten Text. Kommt daraus eine Notiz, wird verweigert, ein Übergehen gibt es nicht. Dann `async_save_if_unchanged(hass, key, live, fixed)`; `False` ist »verändert«.
  - Jede Ausnahme an einem Dashboard (`except Exception`, geloggt) wird zu `error` an diesem Dashboard, die übrigen laufen weiter.
  - Text bei verändertem Stand: `"the dashboard changed since the preview, so nothing was written"`.
  - Zum Schluss `async_check()`, damit der Reparatureintrag nicht erst nach der Verzögerung stimmt. Scheitert das, wird es geloggt und ändert die Antwort nicht.
  - Wurde kein einziges Dashboard geschrieben, steht zusätzlich oben `error` mit den gesammelten Gründen. Daran wirft die vorhandene Hülle der Dienste.

- [ ] **Step 4: Häute** – WebSocket über `_command`, `what` als `vol.In(["hints", "unrecorded"])`. Dienste in einer eigenen Tabelle in der neuen Funktion `services.async_register_checkup(hass)`, aufgerufen aus `async_setup` direkt nach `services.async_register(hass)`, mit `_served`, `async_register_admin_service` und `SupportsResponse.ONLY` wie die übrigen. Jede Zeile beginnt mit `("name", `, denn `test_every_registered_service_has_words_in_services_yaml` liest dieses Muster. In `services.yaml` beide beschreiben, `fixes` mit `selector: object:`. Die Beschreibung von `fix_paths` sagt, dass `stamp` aus der Vorschau stammt und danach nur genau dieselben Pfade geschrieben werden.

- [ ] **Step 5: Prüfen** – `python3 -m pytest tests/ -q`, `python3 tools/complexity_ratchet.py`, `lint-imports` gleichzeitig, danach Container neu starten, `run_checks.py` und `docker exec -i dashboard-history-test python3 - < tests/integration/run_save_guard.py` · Expected: wie in Task 2, der neue Lauf vollständig `ok`

- [ ] **Step 6: Commit** – `Fix missing view paths after a preview`

---

### Task 4: Die Übersicht im Panel

**Files:**
- Create: `custom_components/dashboard_history/panel/checkup.js`
- Modify: `custom_components/dashboard_history/panel.js`, `panel/style.js`
- Test: `tests/test_panel_assets.py`, `tests/test_panel_behaviour.py`

**Interfaces:**
- Consumes: WebSocket `checkup` und `hide_hints` aus Task 3
- Produces, in `panel/checkup.js` als reine Funktionen (importiert `escape` aus `./render.js` so, wie `rows.js` es tut):
  - `hintCount(data, key = null) -> number`: sichtbare Hinweise insgesamt oder eines Dashboards, `0` bei `data === null`
  - `renderCheckupButton(count, active) -> string`: Knopf mit `data-checkup`
  - `renderHintLine(count) -> string`: Zeile über dem Verlauf mit `data-checkup`, leer bei `0`
  - `renderCheckup(data) -> string`
- Produces in `panel.js`: `_checkup` (Antwort oder `null`), `_view` (`"history"` oder `"checkup"`), `_loadCheckup()`, `_openCheckup()`, `_hideHints(key, what, hidden)`
- Attribute für Klicks: `data-checkup`, `data-hide="<key>"` und `data-show="<key>"` jeweils mit `data-what`, `data-fix="<key>"` mit `data-view="<nummer>"`, `data-fix-all`

- [ ] **Step 1: Tests**
  - `test_panel_assets.py`: `"checkup.js"` an den Anfang der erwarteten Liste.
  - `test_panel_behaviour.py`, Markup in Node mit importiertem `checkup.js`. Daten: ein Dashboard `a` mit zwei Hinweisen, ein ausgeblendetes `b` mit einem, eine Info `_default`.

```python
def test_the_check_counts_only_what_is_not_hidden(checkup_markup):
    assert checkup_markup["total"] == 2
    assert checkup_markup["ofHidden"] == 0
    assert checkup_markup["beforeLoading"] == 0


def test_the_overview_offers_a_fix_a_link_and_a_way_to_hide(checkup_markup):
    html = checkup_markup["overview"]
    assert 'data-fix="a" data-view="0"' in html
    assert 'href="/a/0?edit=1"' in html
    assert 'data-hide="a" data-what="hints"' in html
    assert 'data-hide="_default" data-what="unrecorded"' in html
    assert 'data-show="b" data-what="hints"' in html
    assert "Fix all (2)" in html


def test_the_overview_counts_views_from_one(checkup_markup):
    assert "view 1" in checkup_markup["overview"]


def test_a_title_is_text_and_never_markup(checkup_markup):
    # The title of the first view is `<img src=x onerror=alert(1)>`.
    assert "<img" not in checkup_markup["overview"]


def test_nothing_to_do_is_said_and_offers_no_button(checkup_markup):
    assert "data-fix-all" not in checkup_markup["clean"]
    assert "Nothing to fix" in checkup_markup["clean"]


def test_all_clear_is_never_said_about_what_was_not_read(checkup_markup):
    # `partly`: no hints, but `failed: ["Kitchen"]`. `unchecked`: `checked: false`.
    for name in ("partly", "unchecked"):
        assert "Nothing to fix" not in checkup_markup[name]
    assert "Kitchen" in checkup_markup["partly"]


def test_a_hidden_dashboard_without_hints_can_still_be_shown_again(checkup_markup):
    assert 'data-show="fixed-elsewhere"' in checkup_markup["hiddenWithoutHints"]


def test_the_line_above_the_history_only_stands_where_there_is_something(checkup_markup):
    assert checkup_markup["noLine"] == ""
    assert "1 hint for" in checkup_markup["oneHint"]
    assert "2 hints for" in checkup_markup["twoHints"]
```

    Dazu je ein Fall für die drei Gründe unter »Not recorded«.

  - Verhalten in Node mit von Hand beantwortetem `_call`:
    - `test_a_failed_check_does_not_cost_the_dashboard_list`: `checkup` wird abgelehnt, `_dashboards` ist geladen, `_error` ist `null`, `_checkup` ist `null`.
    - `test_opening_the_overview_always_asks_again`: Auch mit gefülltem `_checkup` geht eine neue Anfrage hinaus.
    - `test_the_check_is_reachable_without_any_recorded_dashboard`: `_dashboards` ist `[]`, `_renderSide()` enthält `data-checkup`.
    - `test_a_late_answer_does_not_bring_the_overview_back`: Übersicht öffnen, vor der Antwort ein Dashboard wählen. `_view` bleibt `"history"`.
    - `test_picking_a_dashboard_leaves_the_overview`: `_view` ist nach `_pick` `"history"`, auch wenn dasselbe Dashboard schon gewählt war.
    - `test_hiding_takes_over_the_fresh_answer`: nach `_hideHints` ist `_checkup` die Antwort des Servers, ohne weiteren Aufruf von `checkup`.

- [ ] **Step 2: Fehlschlag prüfen** – `python3 -m pytest tests/test_panel_assets.py tests/test_panel_behaviour.py -q`

- [ ] **Step 3: Markup und Einbau**
  - `checkup.js` in `partsReady` laden wie die übrigen Teile.
  - `_loadCheckup()` neben `_loadSidebar()` in `_loadDashboards`, `_refresh` und `_loadDashboardsQuietly`. Es schluckt Fehler wie dieses. `_openCheckup()` setzt zuerst `_view = "checkup"` und `_pane = "detail"` und lädt dann über `_guard`, damit ein Fehler dort sichtbar wird. Die Antwort ersetzt nur `_checkup`, sie schaltet die Ansicht nicht um.
  - Der Knopf steht in `_renderSide` über der Liste, in beiden Modi, auch bei `0` und auch **vor** dem frühen Rücksprung für eine leere Liste (»Nothing recorded yet.«). Die Zahl je Dashboard steht in `_renderDashboard`, als eigene Marke neben `.pending`, mit Text für Screenreader.
  - `_renderMain` gibt bei `_view === "checkup"` die Übersicht zurück, noch vor der Frage nach `_selected`. `_renderSearch` entfällt dann. Zurück-Pfeil und `data-pane` müssen dafür auch ohne gewähltes Dashboard gelten, sonst ist die Übersicht auf dem Handy nicht zu sehen. `_selectedTitle()` antwortet dann `Dashboard check`, denn dort steht der Titel in der Kopfzeile.
  - `_pick` und `_select` setzen `_view = "history"`.
  - Die Zeile über dem Verlauf steht in `_renderMain` hinter `banner`, in beiden Modi.
  - Der Editorlink ist ein gewöhnliches `<a href>`.

- [ ] **Step 4: Texte**

| Stelle | Text |
|---|---|
| Knopf, Überschrift | `Dashboard check` |
| Einleitung | `These settings decide whether single changes can be undone later. Your dashboards work either way.` |
| `missing_path` | `"Home" (view 10) has no URL path. Once views are moved, added or deleted, single changes to this dashboard can no longer be undone.` |
| `duplicate_path` | `"Home" (view 10) shares the URL path "x" with an earlier view. Single changes to this dashboard cannot be undone.` |
| Vorschlag | `Suggested path: home` |
| Knöpfe | `Fix…`, `Open in editor`, `Hide`, `Show again`, `Fix all (5)` |
| Zeile über dem Verlauf | `2 hints for this dashboard` mit `Open the dashboard check` |
| `never_saved` | `Not recorded: it has never been saved. Its history starts with your first edit.` |
| `yaml` | `Not recorded: it is kept in a YAML file, which Dashboard History cannot write back.` |
| `unsafe_key` | `Not recorded: its URL holds characters that cannot be used as a file name.` |
| alles gut | `Nothing to fix. Every view has a URL path of its own.` |
| `checked: false` | `The dashboards could not be checked right now.` |
| `failed` nicht leer | `Could not be read, so not checked: Kitchen. The log says why.` |

  Einzahl und Mehrzahl unterscheiden. Ansichten ohne Titel heißen `View 10`.

- [ ] **Step 5: Prüfen** – `python3 -m pytest tests/ -q` · Expected: `0 failed`

- [ ] **Step 6: Commit** – `Show the dashboard check in the panel`

---

### Task 5: Der Korrekturdialog

**Files:**
- Modify: `custom_components/dashboard_history/panel.js`, `panel/checkup.js`, `panel/dialogs.js`, `panel/style.js`
- Test: `tests/test_panel_behaviour.py`

**Interfaces:**
- Consumes: WebSocket `fix_paths` aus Task 3, `_checkup` und die Attribute aus Task 4, vorhandene `_guard`, `_claim("write")`, `_answerFrom`, `_recorded`, `_reloadAfterWrite`
- Produces: `dialog.fix` in `DIALOGS` (Aktionen `cancel` und `apply`), `renderFixPreview(answer, many) -> string` in `checkup.js`, `_openFix(wanted)` in `panel.js`. `wanted` ist `null` für alle, sonst `[{dashboard, views: [{view, path}]}]`

- [ ] **Step 1: Tests**
  - `test_the_warning_stands_only_where_undo_is_lost`: `renderFixPreview` enthält `can then no longer be undone` genau so oft, wie Dashboards `costs_undo` tragen.
  - `test_an_error_of_one_dashboard_is_shown_beside_it`
  - `test_the_fix_preview_escapes_titles`
  - `test_a_fix_confirms_exactly_what_was_previewed`: Die bestätigende Anfrage enthält `confirm: true` und je Dashboard Ansichten, Pfade und `stamp` der letzten Vorschau.
  - `test_an_edited_path_waits_for_its_own_preview`: Nach einer Eingabe ist `apply` gesperrt, bis die Vorschau dazu da ist. Kommt eine ältere Antwort später an, wird sie verworfen.
  - `test_a_failed_preview_is_said_inside_the_dialog`: Die neue Vorschau scheitert, der Grund steht im Dialog, `apply` bleibt gesperrt, der Dialog bleibt offen.
  - `test_unticking_a_whole_dashboard_clears_its_preview`: Diff, Warnung, Fehler und `stamp` dieses Dashboards sind weg, und es fehlt in der Bestätigung.
  - `test_a_save_announced_before_the_answer_is_not_missed`: Das Ereignis der Aufzeichnung kommt vor der Antwort auf `fix_paths`. Es wird nicht auf den Zeitablauf gewartet.
  - `test_cancelling_a_fix_writes_nothing`: auch nicht über den noch laufenden Timer der Vorschau
  - `test_a_partly_failed_fix_names_the_dashboard_and_the_reason`: Antwort mit einem `applied: true` und einem `error`, `_error` nennt Titel und Grund des gescheiterten.

- [ ] **Step 2: Fehlschlag prüfen** – `python3 -m pytest tests/test_panel_behaviour.py -q -k fix`

- [ ] **Step 3: Umsetzen**
  - Ablauf: Vorschau holen, Dialog zeigen, bei `apply` die Bestätigung schicken, auf die Aufzeichnung warten, mit `_reloadAfterWrite` neu laden. `const recorded = this._recorded()` steht wie in `_confirm` **vor** dem Aufruf, sonst geht ein frühes Ereignis verloren. Gewartet wird nur bei `applied: true`. Bei mehreren Dashboards löst schon das erste Ereignis das Warten; die weiteren laden über das vorhandene `_onRecorded` von selbst nach.
  - Je Ansicht ein Textfeld mit `chosen`. Stehen im Dialog insgesamt mehrere Ansichten, bekommt jede ein Häkchen davor, am Anfang gesetzt, auch wenn ein Dashboard nur eine beiträgt.
  - Jede Eingabe sperrt `apply` und fordert nach 400 ms eine neue Vorschau an. Nur Diff, Warnung, Fehler und Prüfwert werden ersetzt, nicht die Eingabefelder, sonst springt die Schreibmarke. Ist nichts angehakt, bleibt `apply` gesperrt und es geht keine Anfrage hinaus.
  - Die neue Vorschau läuft **nicht** über `_guard`, denn der zeichnet die Seite neu und schließt damit den Dialog. Ihr Fehler erscheint im Dialog. Der Timer wird beim Schließen und in `disconnectedCallback` gelöscht.
  - Bei `error` an einem Dashboard steht dort nur der Grund, kein Diff, sonst zeigt `renderDiff("")` »No difference«.
  - Dashboards mit `error` werden nicht bestätigt. Haben alle einen, bleibt `apply` gesperrt.
  - Texte: Überschrift `Add URL paths`, Knopf `Save` mit `value="apply"`. Warnung: `Older changes to this dashboard can then no longer be undone one by one. You can still set the whole dashboard back.` Hinweis unter allen: `When comparing with older states, a view may be listed as missing although it is still there. Putting it back would add a second copy.`
  - Diff mit `renderDiff`, zugeklappt wie in den anderen Dialogen.

- [ ] **Step 4: Prüfen** – `python3 -m pytest tests/ -q` · Expected: `0 failed`

- [ ] **Step 5: Im Browser ansehen**, headless am Testcontainer nach dem Skill `browser-kontrolle`, danach Browser schließen und Screenshots löschen:
  - Übersicht im einfachen und im erweiterten Modus, breit und bei 390 px Breite
  - `Open in editor` öffnet die richtige Ansicht im Bearbeitungsmodus, auch per Klick aus dem Panel
  - Dialog für eine Ansicht und für alle, Pfad ändern, ungültigen Pfad eingeben, speichern
  - »Mehr erfahren« am Reparatureintrag öffnet das Panel

- [ ] **Step 6: Commit** – `Let the panel fix view paths`

---

### Task 6: Dokumentation und Abschluss

**Files:**
- Modify: `docs/limitations.md`, `docs/user-guide.md`, `docs/services.md`, `docs/ai-agents.md`, `docs/development.md`, `CHANGELOG.md`, `docs/superpowers/status.md`

- [ ] **Step 1: Texte nachziehen**
  - `limitations.md`: in der Tabelle eine Zeile für »URL path added to a view that had none«: Undo älterer Änderungen verweigert, bei einer einzigen Ansicht weiter möglich, Put back fügt eine ältere Kopie hinzu, ganzes Dashboard funktioniert. Im Abschnitt »Views without a URL path« auf die Prüfung verweisen.
  - `user-guide.md`: Abschnitt »Dashboard check« nach »Sidebar arrangement and hidden dashboards«: was gemeldet wird, was ein Pfad kostet, Beheben, Ausblenden.
  - `services.md`: beide Dienste in Katalog und Feldtabelle, `fix_paths` in »Safety & Previews« samt `stamp`. `ai-agents.md` entsprechend.
  - `development.md`: `checkup.py` in die Liste, aus »seven« wird »eight«. Im Diagramm oben `monitor.py` und `checkup.py` ergänzen und aus »16 Admin Actions« 18 machen. `run_save_guard.py` neben `run_unload.py` nennen.
  - `CHANGELOG.md`: Eintrag über `v0.12.0` unter `## Unreleased`. Keine Versionsnummer erfinden.
  - `status.md`: Vorhaben und Modulübersicht.
- [ ] **Step 2: `CLAUDE.md` nicht ändern**, dort liegen uncommittete Änderungen des Autors. Im Abschlussbericht nennen, was fehlt: `checkup.py` in der Liste der Home-Assistant-freien Module und »eight« statt »seven«.
- [ ] **Step 3: Alles prüfen** – `python3 -m pytest tests/ -q`, `python3 tools/complexity_ratchet.py` und `lint-imports` gleichzeitig, danach `run_checks.py`, `run_unload.py` und `run_save_guard.py`
- [ ] **Step 4: Neustart von Hand** – im Testcontainer ein Dashboard ausblenden und den Eintrag ignorieren, `docker restart dashboard-history-test`. Nach dem Öffnungslauf gilt beides weiterhin. Nur am Testcontainer, nie an einer benutzten Installation.
- [ ] **Step 5: Laufzeit messen** – `find_hints` über ein erzeugtes Dashboard mit 100 Ansichten und 1200 Karten, im Container dazu ein vollständiges `dashboard_history/checkup` über alle Testdashboards. Erwartet werden unter 10 ms für `find_hints`. Bei mehr anhalten und melden. Den zweiten Wert nur im Bericht nennen.
- [ ] **Step 6: Commit** – `Document the dashboard check`
