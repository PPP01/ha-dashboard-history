# Dienste, die Fehler melden, und ein Hinweis bei misslungener Aufzeichnung – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dienste existieren unabhängig vom Config Entry, werfen bei Misserfolg eine Ausnahme, und eine misslungene Aufzeichnung erscheint unter Einstellungen > System > Reparaturen.

**Architecture:** Dienste, WebSocket-Befehle und statische Pfade werden einmal in `async_setup` registriert und holen sich den Store bei jedem Aufruf. Eine Hülle in `services.py` übersetzt Fehlerantworten in Ausnahmen; `operations.py` und das Panel bleiben unverändert. Der Recorder führt Buch darüber, welche Dashboards nicht aufgezeichnet werden konnten, und legt daraus einen Reparaturhinweis an oder nimmt ihn zurück.

**Tech Stack:** Python, Home Assistant ab 2025.7.0, `pytest`, `tests/integration/run_checks.py` gegen den Testcontainer.

**Spec:** `docs/superpowers/reviews/2026-12-23-quality-scale.md` (W1, W2, W3) und `docs/superpowers/reviews/2026-12-23-marketplace.md` (M6, M10). Bei Widerspruch gilt die Hauptspec `docs/superpowers/specs/2026-08-30-dashboard-history-design.md`.

**Voraussetzung:** Die beiden Reviews, dieser Plan und die Korrekturen K1, K2, W4, W5 und M1 sind committet. Ohne K1 (Mindestversion 2025.7.0) darf der Rückfall in Task 1, Schritt 4 nicht entfallen.

**Erprobt:** Der Kern aller drei Tasks lief am 2026-12-23 als Prototyp in einem Wegwerf-Container mit Home Assistant 2026.12.2. Die neuen Prüfungen in `run_checks.py` und die Texte sind noch nicht ausgeführt.

## Umfang

Minimal nötig:

- Registrierung nach `async_setup` verschieben.
- Fehlerantworten an der Diensttür in Ausnahmen übersetzen.
- Reparaturhinweis, solange ein Stand nicht aufgezeichnet ist.

Bewusst nicht enthalten: Umstellung auf `entry.runtime_data`, übersetzte Ausnahmetexte, Tests mit `pytest-homeassistant`, `PARALLEL_UPDATES`, ein `ConfigEntryNotReady`. Letzteres würde das Panel gerade dann wegnehmen, wenn es den Grund zeigen kann.

## Global Constraints

- Code, Kommentare, Texte und Commit-Nachrichten Englisch; Subject im Imperativ, höchstens 50 Zeichen, Body mit höchstens 72 Zeichen je Zeile.
- Nichts blockiert den Start von Home Assistant: `async_setup` und `async_setup_entry` werfen nie.
- Jeder Dienst bleibt ein Admin-Dienst (`async_register_admin_service`), jeder WebSocket-Befehl behält `require_admin`.
- `operations.py`, `store.py` und alle Panel-Dateien (`panel.js`, `panel/*.js`) werden nicht geändert.
- Die HA-freien Module bleiben frei von Home Assistant (`lint-imports`).
- `python3 tools/complexity_ratchet.py` bleibt ohne Änderung an `complexity-baseline.json` grün. Deshalb behält `services.async_register` seinen Namen, und neue Hilfsfunktionen liegen auf Modulebene statt darin. Im Prototyp schlug die Sperrklinke bei beidem an.
- Kein Push, kein Tag, kein Release ohne ausdrückliches Go.

## Review Focus

1. Dienst nach dem Entladen oder Entfernen der Integration aufgerufen: klare Ausnahme, kein Schreiben in den alten Store (Task 1).
2. `undo_change` ohne `confirm` auf eine nicht zurücknehmbare Änderung: weiterhin eine Antwort mit `reason`, denn das ist eine Frage und kein Fehlschlag (Task 2).
3. `restore_state` mit gescheitertem `keep_as_version`, aber geglückter Wiederherstellung: keine Ausnahme, das Dashboard wurde ja geschrieben (Task 2).
4. Ein Dashboard ist nicht aufgezeichnet, danach wird ein anderes erfolgreich gespeichert: Der Hinweis bleibt und nennt das erste (Task 3).
5. Verzeichnis beim Start unbrauchbar, später repariert: Das nächste Speichern zeichnet ohne Neuladen auf (Task 3).

## Dateien

| Datei | Änderung |
|---|---|
| `custom_components/dashboard_history/__init__.py` | `CONFIG_SCHEMA`, `async_setup`, `async_remove_entry`; `capture.async_start()` vor `store.ensure` |
| `custom_components/dashboard_history/services.py` | Store je Aufruf, Übersetzung in Ausnahmen |
| `custom_components/dashboard_history/panel.py` | statische Pfade von der Panel-Registrierung getrennt |
| `custom_components/dashboard_history/capture.py` | Buch über nicht aufgezeichnete Dashboards, Reparaturhinweis |
| `custom_components/dashboard_history/const.py` | `ISSUE_RECORDING_FAILED` |
| `custom_components/dashboard_history/strings.json`, `translations/en.json` | Text des Hinweises, beide Dateien gleich |
| `tests/integration/run_checks.py` | neue Prüfungen, eine angepasste |
| `tests/test_integration_files.py` | Hinweis hat Worte |
| `docs/services.md`, `docs/ai-agents.md`, `docs/superpowers/status.md` | Verhalten nachziehen |

---

### Task 1: Dienste unabhängig vom Config Entry

**Files:**
- Modify: `custom_components/dashboard_history/__init__.py`, `services.py`, `panel.py`
- Test: `tests/integration/run_checks.py`

**Interfaces:**
- Produces: `services.async_register(hass: HomeAssistant) -> None`, jetzt synchron mit `@callback`; `services._loaded_store(hass: HomeAssistant) -> HistoryStore`; `panel.async_serve(hass: HomeAssistant) -> None` (Coroutine); `__init__.async_setup(hass: HomeAssistant, config: ConfigType) -> bool`.

- [ ] **Step 1: Prüfung schreiben.** Neue Funktion in `run_checks.py`, aufgerufen im Hauptblock direkt nach `run_permissions`. Der Eintrag wird im `finally` wieder eingeschaltet, auch wenn eine Prüfung wirft:

```python
async def run_unloaded(access: str) -> None:
    """The actions outlive the entry, and say so instead of working on."""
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
```

Dazu `wait_for_integration` anpassen: Die Dienste sind nach diesem Task auch bei entladenem Eintrag registriert und sagen nichts mehr über die Bereitschaft. Die Funktion wartet stattdessen, bis `/api/config/config_entries/entry` den Eintrag mit `state == "loaded"` nennt.

- [ ] **Step 2: Fehlschlag bestätigen.** `docker compose -f docker/compose.yaml up -d`, dann `python3 tests/integration/run_checks.py`. Erwartet: `FAIL and refuse with a reason`, weil der Dienst mit dem alten Store antwortet.

- [ ] **Step 3: `services.py`.** `async_register` wird `@callback def`. Die Zeile `store = hass.data[DOMAIN]["store"]` entfällt; jeder Handler, der den Store braucht, beginnt mit `store = _loaded_store(hass)`. `debug_snapshot` braucht keinen und bleibt. `_loaded_store` liest `hass.data.get(DOMAIN, {}).get("store")` und wirft bei `None`:

```python
raise ServiceValidationError("Dashboard History is not set up or not loaded")
```

- [ ] **Step 4: `panel.py`.** `_async_serve_module` wird zu `async_serve`. Der Rückfall auf das synchrone `register_static_path` samt `getattr` und lokalem Import entfällt, `StaticPathConfig` wird oben importiert. `async_serve` fängt und loggt eigene Fehler, wie es bisher `async_register` für sie tat. `async_register` ruft es nicht mehr auf.

- [ ] **Step 5: `__init__.py`.** `CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)`. `async_setup` ruft `services.async_register`, `websocket_api.async_register` und `await panel.async_serve(hass)` auf und gibt `True` zurück. In `async_setup_entry` bleibt davon nur `await panel.async_register(hass)`; der Kommentar darüber nennt weiterhin, warum das Panel vor der Aufzeichnung kommt.

- [ ] **Step 6: Prüfen.** Container neu starten, `run_checks.py` erneut. Erwartet: die drei neuen Prüfungen `ok`, `panel.js is served` weiterhin `ok`. Dazu `python3 -m pytest tests/ -q` ohne Fehler, Sperrklinke und `lint-imports` grün.

- [ ] **Step 7: Commit.** `Register the actions once, not per entry`

---

### Task 2: Misserfolg ist eine Ausnahme

**Files:**
- Modify: `custom_components/dashboard_history/services.py`, `docs/services.md`, `docs/ai-agents.md`
- Test: `tests/integration/run_checks.py`

**Interfaces:**
- Consumes: `services.async_register`, `services._loaded_store` aus Task 1.
- Produces: `services._raise_on_failure(answer: dict, confirm: bool) -> dict` gibt die Antwort zurück oder wirft; `services._served(handler)` umhüllt einen Handler der Registrierungstabelle und reicht `bool(call.data.get("confirm"))` weiter.

Regeln, in dieser Reihenfolge und nur für die oberste Ebene der Antwort:

| Antwort | Ergebnis |
|---|---|
| `error` gesetzt und `unrecorded_state` wahr | `HomeAssistantError(error)` – die Aufzeichnung ist gescheitert, nicht die Eingabe |
| `error` gesetzt | `ServiceValidationError(error)` |
| `confirm: true` und `available` ist `False` | `ServiceValidationError(reason)` |
| alles andere, auch `note: already identical` und ein `error` innerhalb von `kept_as_version` | Antwort unverändert |

- [ ] **Step 1: Prüfungen schreiben.** `async def run_refusals(access: str)` in `run_checks.py`, aufgerufen nach `run_unloaded`. Eine lokale Hilfsfunktion `asked(service, **data) -> tuple[dict | None, str]` gibt `(Antwort, "")` oder `(None, Fehlertext)` zurück. `first` ist die älteste Revision eines eigenen Dashboards `dh-refusals`, das die Prüfung mit zwei verschiedenen Speicherungen anlegt und danach stehen lässt, wie es `dh-unrecorded-gap` schon tut.

```python
answer, refused = await asked("restore_state", dashboard=key, revision="deadbeef")
check("an unknown revision raises", "service_validation_error" in refused
      and "unknown revision" in refused, refused)
answer, refused = await asked("create_version", dashboard=key, title="")
check("a version without a title raises", "a version needs a title" in refused, refused)
answer, refused = await asked("undo_change", dashboard=key, revision=first)
check("asking about an undo still answers", bool(answer)
      and answer["available"] is False and bool(answer["reason"]), refused)
answer, refused = await asked("undo_change", dashboard=key, revision=first, confirm=True)
check("a confirmed undo that cannot be done raises", "first recorded state" in refused, refused)
```

- [ ] **Step 2: Eine Lock-Prüfung ergänzen.** In `check_an_unrecorded_state_is_refused_and_can_be_overridden`, im letzten Block mit gesperrtem Repository, **vor** dem vorhandenen Aufruf mit `override_unrecorded_state` (danach gäbe es die Lücke nicht mehr): derselbe Dienst ohne die Übersteuerung über `call_service`. Erwartet: `home_assistant_error` und `could not be recorded`. Unmittelbar vor dem Sperren `await _wait_until_recorded(socket, key)`: Sonst kann die Sperre die noch laufende Aufzeichnung der Wiederherstellung treffen, und die Lücke entsteht nicht.

- [ ] **Step 3: Bestehende Prüfung anpassen.** In `check_record_now_closes_an_unrecorded_gap` liest der REST-Aufruf an `create_version` heute `service_response.error`. Er wird auf `call_service` umgestellt und erwartet `service_validation_error` und `not recorded yet`; der Vergleich der Versionszahl bleibt.

- [ ] **Step 4: Fehlschlag bestätigen.** `run_checks.py`. Erwartet: `FAIL` bei den Prüfungen, die eine Ausnahme verlangen. »asking about an undo still answers« ist schon grün und muss es bleiben.

- [ ] **Step 5: Umsetzen** nach der Tabelle oben. `_served` steht auf Modulebene und wird nur in der Schleife über `registrations` angewendet, nicht in jedem Handler. Der Modul-Docstring bekommt einen Absatz, warum die Übersetzung hier sitzt: Das Panel braucht die Antworten als Daten.

- [ ] **Step 6: Doku.** `docs/services.md` bekommt nach »Safety & Previews« diesen Abschnitt:

```markdown
## When an Action Fails

An action that cannot do what was asked raises an error, so a script or automation stops there instead of carrying on. The message says why. Asking `undo_change` without `confirm: true` is a question, not an attempt: it answers with `available: false` and a `reason`. To let a script continue anyway, set `continue_on_error: true` on that step.
```

In `docs/ai-agents.md` beim Punkt zu `create_version` ohne `revision` heißt es danach, dass die Aktion einen Fehler mit dem Text »not recorded yet« auslöst.

- [ ] **Step 7: Prüfen.** Container neu starten, `run_checks.py`, `pytest`, Sperrklinke, `lint-imports`: alles grün.

- [ ] **Step 8: Commit.** `Raise when an action fails`. Der Body nennt den Bruch für Aufrufer, die bisher `error` ausgewertet haben.

---

### Task 3: Reparaturhinweis bei misslungener Aufzeichnung

**Files:**
- Modify: `custom_components/dashboard_history/capture.py`, `const.py`, `__init__.py`, `strings.json`, `translations/en.json`, `docs/superpowers/status.md`
- Test: `tests/test_integration_files.py`, `tests/integration/run_checks.py`

**Interfaces:**
- Produces: `const.ISSUE_RECORDING_FAILED = "recording_failed"`; `HistoryCapture._unrecorded: set[str]`; `HistoryCapture._report_unrecorded(failed: set[str], looked_at: set[str] | None) -> None`.

Abweichung vom Review: W3 dachte nur an den Start. `store.ensure()` prüft bei einem vorhandenen Repository aber nicht, ob es beschreibbar ist, und eine volle Platte fällt erst beim Speichern auf. Der Hinweis hängt deshalb am Schreiben selbst und deckt den Start mit ab, weil auch der Eröffnungslauf schreibt.

- [ ] **Step 1: Test für den Text.** In `tests/test_integration_files.py`:

```python
def test_the_repair_issue_has_words():
    issue = _strings()["issues"]["recording_failed"]
    assert issue["title"]
    assert "{dashboards}" in issue["description"]
    assert "{path}" in issue["description"]
```

Mit `python3 -m pytest tests/test_integration_files.py -q` ausführen. Erwartet: `KeyError: 'issues'`.

- [ ] **Step 2: Prüfung gegen Home Assistant.** In `check_record_now_closes_an_unrecorded_gap`. Eine Hilfsfunktion `issue(socket) -> dict | None` sucht in der Antwort von `repairs/list_issues` nach `domain == "dashboard_history"` und `issue_id == "recording_failed"`. Erwartungen:
  - Bei gesperrtem Repository, nach dem Warten auf `gap`: Der Hinweis ist da, `translation_placeholders["dashboards"]` enthält `dh-record-now`.
  - Nach dem Entsperren und noch vor `record_now` ein **anderes** Dashboard (`dh-unrecorded-gap`) mit neuem Inhalt speichern und `_wait_until_recorded` abwarten: Der Hinweis nennt `dh-record-now` weiterhin.
  - Nach dem geglückten `record_now`: kein Hinweis mehr.

Ein Abgleich-Lauf würde die Lücke vorzeitig schließen. Fehlt `dh-unrecorded-gap`, wird es deshalb zusammen mit `dh-record-now` vor der vorhandenen Wartezeit `RECONCILE_WAIT` angelegt.

- [ ] **Step 3: Fehlschlag bestätigen** mit `run_checks.py`. Erwartet: die erste und die zweite Erwartung `FAIL`.

- [ ] **Step 4: `capture.py`.** `_async_write` sammelt die Namen, deren `_write_one` geworfen hat, und ruft nach der Schleife `_report_unrecorded` auf: mit `looked_at=None` bei einem vollen Lauf (`key is None`), sonst mit den gerade betrachteten Namen.
  - Voller Lauf: `_unrecorded` wird durch `failed` ersetzt. So verschwinden auch gelöschte Dashboards aus der Liste.
  - Einzelnes Speichern: `(_unrecorded - looked_at) | failed`. Kein Fehler heißt aufgezeichnet, auch wenn nichts geschrieben wurde, denn `write_snapshot` vergleicht mit HEAD.
  - Leere Menge: `ir.async_delete_issue`. Sonst `ir.async_create_issue` mit `is_fixable=False`, `is_persistent=False`, `severity=ir.IssueSeverity.ERROR` und den Platzhaltern `dashboards` (sortiert, mit Komma getrennt) und `path` (`hass.config.path(REPO_DIRNAME)`).
  - Die Methode fängt und loggt eigene Fehler wie `_announce`: Ein Hinweis darf keine Aufzeichnung kosten.

- [ ] **Step 5: `__init__.py`.** `capture.async_start()` wandert aus dem `try` um `store.ensure` direkt hinter `milestones.async_arm()`. Es abonniert nur, und `write_snapshot` legt das Repository bei Bedarf selbst an. So zeichnet ein später repariertes Verzeichnis ohne Neuladen wieder auf. Den Kommentar an die neue Stelle anpassen. Dazu `async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None`, das den Hinweis löscht. Beim Entladen bleibt er, sonst ginge ein »Ignorieren« des Nutzers verloren.

- [ ] **Step 6: Texte** in `strings.json` und gleichlautend in `translations/en.json`:

```json
"issues": {
  "recording_failed": {
    "title": "Dashboard changes are not being recorded",
    "description": "The current state of these dashboards could not be written to the history: {dashboards}.\n\nCheck that the disk is not full and that Home Assistant may write to {path}. The Home Assistant log names the exact reason (\"Could not record dashboard\").\n\nOnce that is fixed, save the dashboard again or choose **Record it now** in the Dashboard History panel. This message then disappears by itself."
  }
}
```

- [ ] **Step 7: Unbrauchbares Verzeichnis von Hand prüfen.** Nur in der Testinstanz: Container stoppen, den Ordner `dashboard_history` in deren Konfiguration umbenennen, eine leere Datei gleichen Namens anlegen, starten. Erwartet: Der Hinweis erscheint, der Eintrag ist geladen, das Panel ist da. Danach **im laufenden Betrieb** die leere Datei löschen, den Ordner zurückbenennen und ein Dashboard speichern. Erwartet: Der Stand steht in der Historie, und dieses Dashboard fehlt im Hinweis. Ganz verschwindet er, sobald jedes genannte Dashboard gespeichert wurde oder der nächste Abgleich lief.

- [ ] **Step 8: Doku.** `status.md` bekommt eine Zeile in der Vorhaben-Tabelle.

- [ ] **Step 9: Alles prüfen.** Container neu starten, `run_checks.py`, `pytest`, Sperrklinke, `lint-imports`: grün.

- [ ] **Step 10: Commit.** `Tell the user when recording fails`

---

## Nach der Umsetzung

- Jeden Commit einzeln ansehen und gegen seinen eigenen Baum testen.
- Changelog und Release erst auf Zuruf. Der Eintrag muss nennen: Dienste werfen jetzt Ausnahmen (bricht Skripte, die `error` auswerten), die neue Mindestversion 2025.7 und dass ältere Releases auf Home Assistant 2024.11 bis 2025.6 nicht installierbar waren.
- Empfehlung aus M10: zuerst als Pre-Release veröffentlichen.
- Danach der Antrag bei `hacs/default` (Schritte in `2026-12-23-marketplace.md`, M3).
