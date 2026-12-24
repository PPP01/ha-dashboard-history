# Review: Eignungsprüfung der Dashboards (Spec & Umsetzungsplan)

Geprüfter Codestand: `84f44e3` (mit den beiden uncommitteten Dateien `docs/superpowers/specs/2026-12-24-eignungspruefung-design.md` und `docs/superpowers/plans/2026-12-24-eignungspruefung.md`).

## Arbeitsweise und Prüfgrundlage

- **Nur gelesen:** Spec, Plan, `CLAUDE.md`, `docs/limitations.md`, `docs/superpowers/specs/2026-08-30-dashboard-history-design.md`, `docs/superpowers/status.md`, `docs/development.md`, `docs/services.md`, `docs/user-guide.md`, `docs/ai-agents.md`, `CHANGELOG.md`, `pyproject.toml`, `tools/complexity_ratchet.py`, `tools/complexity-baseline.json`, `custom_components/dashboard_history/` (`__init__.py`, `const.py`, `capture.py`, `snapshot.py`, `operations.py`, `websocket_api.py`, `services.py`, `services.yaml`, `restore.py`, `keys.py`, `milestones.py`, `coordinator.py`, `panel.py`, `store.py`, `strings.json`, `translations/en.json`, `analyze/__init__.py`, `analyze/model.py`, `analyze/matching.py`, `analyze/removed.py`, `analyze/explain.py`, `analyze/undo.py`, `panel.js`, `panel/dialogs.js`, `panel/render.js`, `panel/rows.js`, `panel/sidebar.js`, `panel/simple.js`, `panel/style.js`) sowie `tests/conftest.py`, `tests/test_integration_files.py`, `tests/test_panel_assets.py`, `tests/test_panel_behaviour.py`, `tests/integration/run_checks.py`, `tests/integration/run_unload.py`.
- **Ausgeführt (rein lesend):** `git status -sb`, `git rev-parse HEAD`, `git diff CLAUDE.md`, `find`, `grep`, `which node`. Der Versuch, `pytest`, `tools/complexity_ratchet.py` (`ruff`) und `lint-imports` auszuführen, schlug mangels installierter Pakete im System-Python (`No module named pytest` / `ruff` / `lint-imports`) fehl. Container wurden auftragsgemäß nicht gestartet; daher wurden weder `test_checkup.py` noch Laufzeitmessungen oder Browser-Tests ausgeführt.

---

## Findings

### Kritisch

Keine kritischen Befunde gefunden.

---

### Hoch

#### H1: `Fix…`-Knopf bei drei oder mehr Ansichten mit demselben Pfad kollidiert mit »never leaves a shared path«
- **Fundstelle:** Spec Abschnitt 1 (»Gültig«) & Abschnitt 4 (»Einzeln«); Plan Task 1 Step 1 (`test_a_fix_never_makes_or_leaves_a_shared_path`), Task 4 Interfaces (`data-fix="<key>" data-view="<nummer>"`), Task 5 Interfaces (`_openFix(wanted)`).
- **Beschreibung:** Laut Spec gilt ein Pfad erst als gültig, wenn er *»im Dashboard nach der Korrektur genau einmal vorkommt«*; entsprechend heißt der Test in Task 1 `test_a_fix_never_makes_or_leaves_a_shared_path`. Teilen sich drei Ansichten eines Dashboards denselben Pfad (z. B. `A`, `B`, `C` mit `"x"`), meldet `find_hints` zwei Hinweise (`B` und `C`). In der Übersicht (Task 4) bekommt jeder Hinweis einen eigenen Knopf `Fix…` (`data-fix="dash" data-view="1"` bzw. `data-view="2"`), der `_openFix` mit genau dieser einen Ansicht öffnet. Da `apply_paths` die zweite geteilte Ansicht nicht mitändern darf und kein gemeinsamer Pfad stehen bleiben darf, muss die Vorschau mit `ValueError` scheitern – und im Dialog fehlen die Felder für die andere geteilte Ansicht, um den Fehler dort aufzulösen.
- **Konsequenz:** Bei drei oder mehr Ansichten mit demselben Pfad führt der einzelne `Fix…`-Knopf unweigerlich zu einer Fehlermeldung mit gesperrtem `Save`-Knopf; dem Nutzer bleibt nur `Fix all`.
- **Vorschlag:** Entweder öffnet `Fix…` bei `duplicate_path` alle Ansichten desselben Dashboards, die denselben Pfad teilen (oder alle offenen Hinweise dieses Dashboards), oder die Spec entscheidet ausdrücklich, dass eine Einzelkorrektur von `B` das noch bestehende Duplikat `C` stehen lassen darf (dann müsste `test_a_fix_never_makes_or_leaves_a_shared_path` entsprechend angepasst werden).

#### H2: Fehlendes `async_add_executor_job` im Schreibzweig von `async_fix_paths` (Harte Regel)
- **Fundstelle:** `CLAUDE.md` (»Hard rules«, Z. 36); Plan Task 3 Step 3 (`async_fix_paths`); `custom_components/dashboard_history/operations.py:60-86, 249-313`.
- **Beschreibung:** Die harte Regel fordert, blockierende/CPU-intensive Arbeit in den Executor auszulagern (`operations.py:80-86` begründet dies ausdrücklich für `yaml_io.dump` und das Kopieren großer Dashboards). Plan Task 3 Step 3 nennt den Executor nur für die Vorschau (*»Vorschau je Dashboard: `apply_paths` und `_preview` im Executor«*), nicht aber für den Schreibzweig (*»Schreiben je Dashboard nacheinander: Stand lesen, `stamp` vergleichen, `apply_paths`, `_keep_the_live_state`«*). Auch beim Schreiben werden `stamp` (SHA-256 über serialisiertes JSON der Gesamtkonfiguration), `apply_paths` (`copy.deepcopy`) und `yaml_io.dump` (als `current`-Text für `_keep_the_live_state`) benötigt.
- **Konsequenz:** Bei großen Dashboards (Spec: bis 256 KB JSON / über 1000 Karten) oder `Fix all` über viele Dashboards blockieren `stamp`, `apply_paths` und `dump` den Event-Loop von Home Assistant.
- **Vorschlag:** Für den Schreibzweig (Schritte 1–3 vor dem zweiten `async_get_config`) eine kleine synchrone Hilfsfunktion im Executor ausführen, die `stamp` prüft, `apply_paths` anwendet und `dump(live_1)` für `_keep_the_live_state` zurückgibt (analog zu `_preview` in `operations.py:60`).

#### H3: Race Condition in `CheckupMonitor` zwischen `async_check`, `async_hide` und `async_stop`
- **Fundstelle:** Plan Task 2 Step 5 (`CheckupMonitor`).
- **Beschreibung:** Laut Plan läuft `async_check` unter einem `asyncio.Lock`, `async_hide` hingegen nicht. Während `async_check` an `await async_survey(hass)` pausiert, könnte `async_hide` den Store ändern und speichern; `async_check` arbeitet danach mit seinem älteren Stand weiter und überschreibt beim Speichern (einschließlich des Herausfilterns verschwundener Schlüssel) die Änderung aus `async_hide`. Zudem steht in Task 2 Step 5 nur, dass nach `_stopped` nichts mehr am *Reparatureintrag* geschieht – läuft `async_check` während `async_stop` (wie in `run_unload.py` simuliert), darf es nach `async_survey` auch nichts mehr in den `Store` schreiben, sonst könnte es die von `async_remove_entry` (`async_forget`) gelöschte Datei neu anlegen. Auch der Timer-Callback `_async_delayed_check` muss vor dem Eintritt in `async_check` auf `_stopped` prüfen.
- **Konsequenz:** Ein Klick auf `Hide` während einer laufenden Prüfung kann still verloren gehen; beim Entfernen der Integration während einer laufenden Prüfung kann die Store-Datei zurückbleiben.
- **Vorschlag:** `async_hide` ebenfalls unter `self._lock` ausführen; nach `await async_survey` in `async_check` bei `self._stopped` sofort abbrechen, bevor `Store` oder `ir` berührt werden.

#### H4: Tests in Task 1 — `test_a_fix_never_makes_or_leaves_a_shared_path` prüft kein »leaves«, fehlende Real-Dashboard-Eingaben
- **Fundstelle:** Plan Task 1 Step 1 (`tests/test_checkup.py`).
- **Beschreibung:**
  1. `test_a_fix_never_makes_or_leaves_a_shared_path` prüft zweimal das *Erzeugen* eines doppelten Pfads (`{1: "a"}` bei `["a", None]` und `{0: "x", 1: "x"}`), aber kein einziges Mal das *Stehenlassen* eines bereits vorhandenen doppelten Pfads (z. B. `board(view("A", "x"), view("B", "x"), view("C", "x"))` mit `{1: "b"}` oder `board(view("A", "x"), view("B", "x"), view("C"))` mit `{2: "c"}`).
  2. Folgende reale Dashboard-Eingaben fehlen in Task 1:
     - `sections`-Ansichten (`type: sections`, `sections: [...]` ohne `cards`), Ansichten mit `badges` oder `subview: true` sowie `{"views": []}` und fehlerhafte Nicht-Listen wie `{"views": "x"}`.
     - Explizites `path: None` (`{"title": "Home", "path": None}` aus `path: null` in YAML), reine Leerzeichen (`path: "   "`), sowie Nicht-String-Werte aus YAML wie `path: 0` oder `path: 12` (`int`) oder `title: True` (`bool`). (In `analyze/model.py:483` gilt `path: 0` wegen `or` als pfadlos, `path: 12` aber nicht.)
     - Großgeschriebene Umlaute (`"Übersicht"`, `"Öl"`, `"Äpfel"` – nur Kleinbuchstaben sind getestet; Umschreibung nach `.lower()` würde diese übersehen), nicht zerlegbare Unicode-Buchstaben (`"ø"`, `"ł"`, `"α"` – `suggest_path` darf diese nicht stehen lassen, da `path_error` sie abweist) und Titel nur aus Satzzeichen (`"---"`).
     - `edit_url` für `missing_path` (insbesondere mit `path=""`), sowie `duplicate_path`, wenn der Titel der zweiten Ansicht genauso heißt wie der geteilte Pfad (`view("X", "x"), view("X", "x")` → `"x-2"`).
     - `path_error` für gültige Pfade mit Unterstrich (`"my_view"`) und für Nicht-Strings (`0`, `12`).
     - `unrecorded` für `_default`, wenn `lovelace` einen anderen Status als `"ok"` hat (z. B. `"yaml"`/`"never_saved"`), und die Priorität bei Kombinationen aus `status != "ok"` und `is_safe_key == False` (z. B. `("a/b", "yaml", False)`).
     - `settle` bei ausgeblendetem Dashboard mit gestiegener Anzahl (`raise_again == False`) und bei komplett gelöschten Hinweisen (`visible == {}`).
- **Konsequenz:** Ein Umsetzer könnte `apply_paths` so schreiben, dass bestehende Duplikate ignoriert werden, Großbuchstaben-Umlaute fehlen oder Nicht-Strings/`ø` zu `TypeError` bzw. ungültigen Vorschlägen führen, ohne dass ein Test aus Task 1 fehlschlägt.
- **Vorschlag:** Die genannten Testfälle in `tests/test_checkup.py` vor der Umsetzung ergänzen.

---

### Mittel

#### M1: Implementierungsregel für `costs_undo` bei Mischfällen und Nicht-Dict-Views unterbestimmt
- **Fundstelle:** Spec Abschnitt 4 (»Vorschau«); Plan Task 1 Step 1 (`test_a_new_path_blocks_older_undos_on_every_view`, `test_on_a_single_view_older_undos_survive`, `test_a_shared_path_already_blocked_undo_before_the_fix`) & Step 3.
- **Beschreibung:** Task 1 Step 3 erklärt die nicht durch Tests erzwungenen Details der Funktionen in `checkup.py`, lässt `costs_undo(config, paths)` jedoch aus. Ein Umsetzer muss raten:
  1. Was gilt bei einem Dashboard mit sowohl einem doppelten Pfad als auch einer Ansicht ohne Pfad, wenn beides zusammen behoben wird? (Vorher blockierte `_paths_collide` in `analyze/undo.py` bereits alle älteren Undos; die Simulationstabelle in der Spec trennt beide Lagen nicht kombiniert.)
  2. Was gilt bei `views = ["odd", view("Home")]`? `analyze/matching.py:536` prüft `len(one.get("views") or []) == len(other.get("views") or []) == 1`; mit `"odd"` ist `len == 2`, sodass `plan_undo` dort tatsächlich blockiert. Prüft `costs_undo` nur auf mehr als eine *Dict*-Ansicht, widerspricht die Warnung `plan_undo`.
  3. Was gilt bei leerem `paths` (`{}`)?
- **Konsequenz:** Bei Mischfällen oder abgewählten Ansichten droht eine falsche oder fehlende Warnung im Dialog.
- **Vorschlag:** Die genaue Entscheidungsregel in Task 1 Step 3 festlegen (keine alten doppelten Pfade in `config`, `len(config.get("views") or []) > 1`, und mindestens ein Index in `paths` adressiert eine Ansicht mit `missing_path`) und durch Tests absichern.

#### M2: `const.FIXES`-Schema bei `fixes: null` und leere `views`-Liste je Dashboard
- **Fundstelle:** Plan Task 3 Interfaces (`const.FIXES`) & Step 3 (`async_fix_paths`); Task 5 Interfaces (`_openFix(wanted)`); `custom_components/dashboard_history/const.py:27-35`.
- **Beschreibung:**
  1. In Task 5 ist `wanted` für „Fix all“ `null`. Übergibt `panel.js` `{fixes: wanted, confirm: ...}` mit `fixes: null`, lehnt Voluptuous das ab, sofern `const.FIXES` analog zu `KEEP_AS_VERSION` (`const.py:27`) nicht `vol.Any(None, ...)` erlaubt.
  2. Task 3 Step 3 weist eine leere äußere Liste, doppelte Dashboards und doppelte Ansichten ab, erwähnt aber nicht explizit `views: []` innerhalb eines Dashboard-Eintrags. Ohne diese Prüfung würde `apply_paths(config, {})` eine unveränderte Konfiguration speichern und ein unnötiges `lovelace_updated` auslösen.
- **Konsequenz:** „Fix all“ im Panel könnte an der Schema-Prüfung scheitern, oder ein Dienstaufruf mit `views: []` löst ein unnötiges Speichern aus.
- **Vorschlag:** `const.FIXES` mit `vol.Any(None, [...])` definieren (oder `fixes` bei `null` im Panel weglassen) und in `async_fix_paths` auch leere `views`-Listen je Dashboard mit `error` abweisen.

#### M3: Leere Dashboard-Liste (`!this._dashboards.length`) im Panel sperrt den Checkup-Zugang aus
- **Fundstelle:** Plan Task 4 Step 3 (`_renderSide`); `custom_components/dashboard_history/panel.js:3541-3557`.
- **Beschreibung:** In `panel.js:3547-3548` verlässt `_renderSide()` die Methode bei `!this._dashboards.length` sofort mit `'Nothing recorded yet.'`. Auf einer neuen Home-Assistant-Instanz, auf der z. B. nur `_default` (`never_saved`) oder nur YAML-Dashboards vorhanden sind, ist `this._dashboards` leer (`[]`). Wird `renderCheckupButton` erst hinter diesem `return` gerendert, erscheint der Knopf dort nie.
- **Konsequenz:** Gerade Nutzer ohne bisher aufgezeichnete Dashboards sehen die Info-Hinweise unter „Dashboard check“ im Panel nicht.
- **Vorschlag:** In Task 4 Step 3 festhalten, dass `renderCheckupButton` in `_renderSide` nach `if (this._dashboards === null)` und **vor** `if (!this._dashboards.length)` steht.

#### M4: Mobile Kopfleiste (`.bar .which`) und `data-pane` bei geöffneter Übersicht
- **Fundstelle:** Plan Task 4 Step 3; `custom_components/dashboard_history/panel.js:3833-3837, 4333, 4349-4361`; `custom_components/dashboard_history/panel/style.js:158-159`.
- **Beschreibung:** Im schmalen Layout (`<= 560px`) blendet `style.js:158` bei `data-pane="detail"` die feste Beschriftung `.bar .app` („Dashboard History“) aus und zeigt `.bar .which` (`this._selectedTitle()`). Bei `_view === "checkup"` liefert `_selectedTitle()` (`panel.js:3833`) aber weiterhin den Titel des zuvor gewählten Dashboards (oder `""`, wenn `_selected === null` ist). Zudem muss `_openCheckup()` vor dem Request `this._pane = "detail"` setzen und gegen ein gleichzeitiges `_select()` schützen, damit eine verspätete Antwort nicht nach einem Dashboard-Wechsel die Ansicht zurückschaltet.
- **Konsequenz:** Auf Mobilgeräten zeigt die Kopfzeile der Übersicht den Titel eines fremden Dashboards (oder nichts) bzw. öffnet die Übersicht nicht im sichtbaren Bereich.
- **Vorschlag:** `_selectedTitle()` liefert bei `this._view === "checkup"` `"Dashboard check"`; `_openCheckup()` setzt vor dem Aufruf `_view = "checkup"` und `_pane = "detail"` und verwirft die Antwort bei zwischenzeitlichem Ansichts-/Dashboard-Wechsel (analog `_claim`).

#### M5: Lücken im Ablauf von `dialog.fix` und bei ausgeblendeten Dashboards ohne offene Hinweise
- **Fundstelle:** Plan Task 2 Interfaces; Task 3 Interfaces; Task 4 Step 3; Task 5 Step 3; `custom_components/dashboard_history/panel.js:903-926, 4305-4313`.
- **Beschreibung:**
  1. Der 400-ms-Timer bei Pfad-Eingaben in `dialog.fix` muss beim Schließen des Dialogs und in `disconnectedCallback` (`panel.js:903`) abgebrochen werden, sonst läuft ein `fix_paths`-Aufruf nach Abbruch ins Leere.
  2. Die Re-Preview während eines offenen Dialogs darf nicht durch `_guard` laufen (da `_guard` `_render()` aufruft, `_renderOwed` setzt und Fehler in den globalen Banner statt in den Dialog schreibt). Fehler der Re-Preview müssen im Dialog angezeigt werden, sonst bleibt `Save` ohne Erklärung gesperrt.
  3. Task 3 benennt für ein Dashboard mit `error` nur `stamp: None`, nicht `diff` und `costs_undo`. Bleibt ein `<details class="raw">` im Dialog bei `error != null` stehen, zeigt `renderDiff("")` irreführend „No difference.“ an.
  4. Wenn ein Nutzer in „Fix all“ alle Ansichten eines Dashboards abhakt, fehlt dieses Dashboard in der nächsten Preview-Antwort; beim Teil-Update des DOM müssen Diff, Warnung, Fehler und `stamp` dieses Dashboards aktiv geleert werden.
  5. Task 2 legt fest, dass `dashboards` *»only those with hints or hidden ones«* enthält. Wird ein ausgeblendetes Dashboard extern im HA-Editor korrigiert, steht es weiter mit `hidden: True, hints: []` in `dashboards`; Task 4 beschreibt nicht, wie `renderCheckup` diesen Fall unter `Hidden (N)` darstellt (Titel + `Show again` ohne Hinweiszeile).
- **Konsequenz:** Hängende `Save`-Knöpfe ohne Fehlermeldung, veraltete Diffs/Warnungen bei abgewählten Dashboards oder unklare Darstellung unter `Hidden`.
- **Vorschlag:** Alle fünf Punkte in Task 3–5 festlegen.

#### M6: Testlücken in `run_checks.py` und `test_panel_behaviour.py`
- **Fundstelle:** Plan Task 2 Step 7, Task 3 Step 1, Task 4 Step 1; `tests/integration/run_checks.py:592, 4082-4099`.
- **Beschreibung:**
  1. `run_refusals` (`run_checks.py:4082-4099`) läuft vor `run_checkup` und legt `dh-refusals` **ohne Pfad** an. Dadurch existiert `dashboard_hints` schon vor Beginn von `run_checkup`, und für `dh-checkup` / `dh-checkup-two` fehlt im Plan das Anlegen über `lovelace/dashboards/create`, falls sie beim ersten Lauf noch nicht existieren.
  2. Bei `"one fix is one save"` (Task 3 Step 1) erfolgt die Aufzeichnung von `async_save_config` asynchron durch `HistoryCapture`. Unmittelbar nach `fix_paths` ist der Commit noch nicht garantiert in `dashboard_history/history` sichtbar (erfordert `_wait_until_recorded`, vgl. `run_checks.py:592`); ebenso muss der Stand *vor* `fix_paths` bereits aufgezeichnet sein, sonst schreibt `_keep_the_live_state` einen zusätzlichen Commit davor.
  3. Die Spec-Anforderung *»Wenn ein Dashboard verschwindet, damit sein Hinweis nicht stehen bleibt«* (Spec Abschnitt 2) hat in `run_checkup` keinen Container-Test (Dashboard mit Hinweis löschen → Eintrag/Checkup aktualisiert sich).
  4. In `test_panel_behaviour.py` (Task 4 Step 1) fehlt ein Test dafür, dass `_openCheckup()` beim Öffnen der Übersicht immer frisch `checkup` anfragt (Spec Abschnitt 2: *»nicht aus einem Zwischenspeicher«*), sowie Tests für `renderHintLine`, `renderCheckupButton`, `checked: false` und die `unrecorded`-Texte `yaml`/`unsafe_key`.
- **Konsequenz:** Flaky Integrationslauf beim ersten/wiederholten Lauf von `run_checks.py`; zwei explizite Spec-Anforderungen bleiben ungetestet.
- **Vorschlag:** Testdashboards in `run_checkup` sauber anlegen/zurücksetzen, vor und nach `"one fix is one save"` auf die Aufzeichnung warten, das Löschen eines Dashboards mit Hinweis prüfen und die genannten Panel-Tests in Task 4 ergänzen.

---

### Niedrig

#### N1: `snapshot.async_survey` — Defensive Zugriffe auf `dashboard.config` und `async_load`
- **Fundstelle:** Plan Task 2 Step 4; `custom_components/dashboard_history/snapshot.py:84, 134-136`.
- **Beschreibung:** Task 2 Step 4 nennt *»Titel aus `dashboard.config["title"]`, ersatzweise der Schlüssel, für `DEFAULT_DASHBOARD_KEY` ohne Titel `"Overview"`«*. Für `_default` ist `dashboard.config` laut `snapshot.py:134-136` jedoch `None` (kein Dict), sodass ein direkter Indexzugriff dort sofort mit `TypeError` scheitert. Ebenso sollte wie in `snapshot.py:84` geprüft werden, ob `await dashboard.async_load(False)` tatsächlich ein `dict` zurückgibt (sonst `failed`).
- **Konsequenz:** Vermeidbarer Laufzeitfehler bei `_default`, falls der Umsetzer nicht in `snapshot.py:134` nachschlägt.
- **Vorschlag:** In Task 2 Step 4 auf `getattr(dashboard, "config", None)` + `isinstance(..., dict)` hinweisen.

#### N2: `CheckupMonitor` — `Store`-Ausnahmen beim Abschließen von `async_fix_paths`
- **Fundstelle:** Spec Abschnitt 2; Plan Task 2 Step 5 & Task 3 Step 3.
- **Beschreibung:** Task 2 Step 5 schützt das Erzeugen/Löschen des Reparatureintrags mit `try/except`, erwähnt aber keinen Schutz für `Store.async_load`/`Store.async_save` in `async_check`. Da `async_fix_paths` am Ende `async_check()` aufruft, würde ein I/O-Fehler beim Schreiben von `.storage/dashboard_history.checkup` die bereits abgeschlossene Pfadkorrektur als Ausnahme abbrechen lassen.
- **Konsequenz:** Bei defektem/nicht schreibbarem Storage meldet `fix_paths` einen Fehler, obwohl die Dashboards bereits gespeichert wurden.
- **Vorschlag:** `Store`-Operationen in `async_check` (oder den abschließenden `async_check()`-Aufruf in `async_fix_paths`) mit `try/except` und Log absichern.

#### N3: Veraltete Zahl im Mermaid-Diagramm von `docs/development.md`
- **Fundstelle:** Plan Task 6 Step 1; `docs/development.md:17`.
- **Beschreibung:** Task 6 Step 1 zieht in `docs/development.md` den Text von „seven“ auf „eight“ nach, nennt aber nicht das Architektur-Diagramm in `docs/development.md:17` (`Services["services.py (16 Admin Actions)"]`, künftig 18, sowie fehlendes `monitor.py`).
- **Konsequenz:** Kleinere Doku-Abweichung.
- **Vorschlag:** Diagramm in `docs/development.md:17` mit aktualisieren.

#### N4: Eindeutigkeit von `value="apply"` vs. Beschriftung `Save` in `dialog.fix`
- **Fundstelle:** Plan Task 5 Interfaces (`cancel` und `apply`) & Step 3 (Knopf `Save`); `custom_components/dashboard_history/panel.js:4480-4484`.
- **Beschreibung:** `panel.js:4483` schließt Dialoge über `element.close(button.value)`. In Task 5 heißt die Aktion `apply` und der Text `Save` – wählt ein Umsetzer versehentlich `value="save"` statt `value="apply"`, schlägt der Bestätigungszweig fehl.
- **Konsequenz:** Leichte Verwechslungsgefahr beim Aufbau des Markups in `dialogs.js`.
- **Vorschlag:** In Task 5 Step 3 explizit `value="apply"` mit Beschriftung `Save` notieren (analog zu `dialog.confirm` und `dialog.replace`).

---

## Prüfung der Leitfragen (Kurzübersicht)

1. **Korrektheit und innere Konsistenz:** Bis auf H1, M1, M2, M5 und N4 sind Spec und Plan in sich stimmig; Namen (`ISSUE_CHECKUP`, `CHECKUP_DELAY`, `FIXES`, `checkup.*`, `async_survey`, `CheckupMonitor`, `async_checkup`/`async_fix_paths`/`async_hide_hints`, `panel/checkup.js`) greifen über alle sechs Tasks hinweg sauber ineinander.
2. **Vollständigkeit:** Fast vollständig; die Lücken liegen im Container-Test für ein verschwindendes Dashboard, im Live-Abruf-Test von `_openCheckup`, in den Teiltests von `test_checkup.py` (H4) und den Markup-/Zustands-Tests in Task 4 (M6).
3. **Plan gegen Code:** Alle geprüften Einhängepunkte und Helfer im Commit-Stand `84f44e3` stimmen mit den Aussagen des Plans überein:
   - `pyproject.toml:25-33` (`keys`-Eintrag auf Z. 32, Vertrag `lint-imports`)
   - `tests/conftest.py:16-21` (flache Importe in `pytest`)
   - `snapshot.py:18, 21, 40, 44-56, 59-86, 109-111, 134-136, 258-271` (`_lovelace_dashboards`, `MODE_STORAGE`, `ConfigNotFound`, `Store`, `async_get_config`, `async_save_config`, `dashboard.config`-Guard)
   - `capture.py:31-34, 109, 160-175, 322-353` (`EVENT_PANELS_UPDATED`-Fallback, `async_call_later`-Debounce, `_report_unrecorded`)
   - `__init__.py:33-40, 58-63, 108, 117-205, 249-289` (`async_setup`, `hass.data[DOMAIN]`, `_async_open`, `async_unload_entry`, `async_remove_entry`)
   - `operations.py:60-86, 249-313` (`_preview`, `_keep_the_live_state`, Executor-Begründung)
   - `services.py:50-58, 62-90, 233` (`_loaded_store`, `_raise_on_failure`, `_served`, Tupel-Muster) & `tools/complexity-baseline.json:42-45` (`services.async_register` bei `C901: 18` → eigene Funktion `async_register_checkup` ist nötig)
   - `websocket_api.py:38-54` (`_command` mit `@websocket_api.require_admin`)
   - `tests/test_integration_files.py:76-94` (Regex `^\s*\("([a-z_]+)",\s`) & `tests/test_panel_assets.py:21-36` (alphabetische `PARTS`-Liste)
   - `panel.py:61` (automatisches Fingerprinting unter `panel/*.js`)
   - `panel.js:75-90, 903, 972-1091, 1192-1219, 1286-1293, 2218, 2257-2276, 2747-2755, 3062, 3541-3557, 3833-3863, 4305-4370, 4480-4484` & `style.js:158-159, 559`
   - `tests/integration/run_checks.py:592, 3957-4012, 4082-4099, 4951`
4. **Harte Regeln:** Bis auf H2 (Executor-Auslagerung im Schreibzweig von `async_fix_paths`) sind alle harten Regeln aus `CLAUDE.md` eingehalten (inkl. `CLAUDE.md` wegen uncommitteter Änderungen des Autors unberührt lassen und im Abschlussbericht benennen).
5. **Tests in Task 1:** Siehe H4.
6. **Umsetzbarkeit:** Mit Klärung von H1, H3, M1, M2, M4 und M5 ohne Kontextverlust umsetzbar.
7. **Lücken und Risiken:** Siehe H1, H3, M3, M6, N1, N2.

---

## Urteil

**umsetzbar nach Korrekturen**

Vor dem Start der Umsetzung sollten H1 (`Fix…` bei 3+ Ansichten mit gleichem Pfad), H2 (Executor im Schreibzweig), H3 (`self._lock` in `async_hide` + `_stopped`-Guard vor Store-Schreiben), H4 (fehlende Testfälle in `test_checkup.py`) sowie M1–M6 im Plan nachgezogen werden. Danach ist der Entwurf sauber und widerspruchsfrei auf Basis von Commit `84f44e3` umsetzbar.

ENDE DES REVIEWS
