# Rückmeldungen zur Eignungsprüfung – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die Issues #53 bis #60 umsetzen: verständliche Hinweise, »Ignore«, Gruppen, ein Weg zurück, Hinweise direkt am Dashboard, bessere Badges.

**Architecture:** Fast alles liegt im Panel. `panel/checkup.js` bleibt rein (Daten hinein, Markup heraus), `panel.js` hält Zustand und Navigation. Am Server ändern sich nur `checkup.unrecorded`, zwei Felder in der Liste der Dashboards und zwei Texte bzw. Links des Reparatureintrags.

**Tech Stack:** Python 3.12+, dulwich, JavaScript ohne Build, pytest (führt das Panel in Node aus), Home Assistant im Testcontainer.

**Spec:** `docs/superpowers/specs/2026-12-24-eignungspruefung-design.md`, vor allem der Nachtrag vom 2026-12-25. Die Issues #53–#60 (`gh issue view <n>`) enthalten Begründung und Textentwürfe.

## Global Constraints

- Code, Kommentare, Texte, Doku und Commits englisch; `docs/superpowers/` deutsch.
- Commit: Imperativ, höchstens 50 Zeichen, Leerzeile, Body mit dem Warum, höchstens 72 Zeichen je Zeile, darin `Fixes #<n>` für die abgeschlossenen Issues, am Ende die Zeile `Co-Authored-By:` mit dem tatsächlich verwendeten Modell. Ein Commit je Task. Kein Push.
- Nur namentlich stagen. `CLAUDE.md`, `docker/compose.yaml`, `docker/compose.demo.yaml` und die beiden Pläne vom 2026-10-16 gehören dem Nutzer: nicht ändern, stagen oder stashen.
- Nichts wird ohne Vorschau geschrieben. Undo-Kern, `fix_paths` und das Speicherformat bleiben unverändert. Die Namen `hidden`, `hide_hints`, `hidden_unrecorded` bleiben.
- Titel, Schlüssel, Pfade und Fehlertexte immer durch `escape`.
- `python3 tools/complexity_ratchet.py` und `lint-imports` grün; kein Import von Home Assistant im Kern.
- Farben über Theme-Variablen, lesbar hell und dunkel; Bedeutung nie nur über Farbe. Schmale Ansicht (bis 560 px) mitbedenken.
- Kein Overengineering: nichts bauen, was hier nicht steht.
- Öffentliches Repository: keine lokalen Pfade, Installationsdetails oder Zugangsdaten.

## Review Focus

1. Eine späte Antwort (Prüfung, Vorschau) kommt an, nachdem jemand das Dashboard oder die Seite gewechselt hat: Sie darf weder die Ansicht umschalten noch einen Dialog für das alte Dashboard öffnen. (Task 4, 5)
2. Jemand lädt `/dashboard-history/check` direkt: Die Übersicht bleibt stehen, obwohl die Liste danach automatisch ein Dashboard auswählt. (Task 4)
3. Der Browser weiß nichts über die Seitenleiste: eine Liste ohne Überschriften, nichts fehlt. (Task 3)
4. Alles ist ignoriert: Die Seite ist nicht leer, behauptet aber auch nicht »Nothing to fix«. (Task 2)
5. Zurück, während ein Dialog offen ist: Der Dialog schließt ohne zu schreiben, und die Seite passt zur Adresse. (Task 4)

---

### Task 1: Texte (#55, #58, #60)

**Files:** Modify `custom_components/dashboard_history/checkup.py`, `panel/checkup.js`, `panel/dialogs.js`, `panel/style.js`, `strings.json`, `translations/en.json`; Test `tests/test_checkup.py`, `tests/test_panel_behaviour.py`, `tests/integration/run_checks.py`

**Interfaces:** Produces `renderHints(dashboard)` in `panel/checkup.js` → Markup der Hinweisliste eines Dashboards samt Editorhinweis; Task 5 nutzt es. `unrecorded()` behält seine Signatur.

- [ ] **Tests zuerst.** `test_checkup.py`: `unrecorded([("_default","never_saved",True)]) == {}`, mit und ohne `lovelace`; `("_default","yaml",True)` ohne `lovelace` bleibt `"yaml"`; andere nie gespeicherte Dashboards bleiben `"never_saved"`. `test_panel_behaviour.py`: je Regel stehen die drei Teile in der Reihenfolge Problem, Folge, `Solution:`; der fehlende Pfad sagt `may not be able to undo`, der geteilte `cannot undo`; geteilter Pfad und Titel sind maskiert.
- [ ] **Rot sehen**, dann umsetzen. Texte wörtlich:

| Fall | Titel (fett) | Text | Solution |
|---|---|---|---|
| `missing_path` | `<name> has no URL path.` | Without one, you may not be able to undo single changes later, such as an edited or deleted card. | Give this view a URL path. Suggestion: `<suggestion>` |
| `duplicate_path` | `<name> has the same URL path as an earlier view: <path>.` | Because of this, you cannot undo single changes to this dashboard, such as an edited or deleted card. | Give this view a URL path of its own. Suggestion: `<suggestion>` |
| `never_saved` | It has no saved configuration. | It is not recorded. Recording starts with the next edit. | – |
| `yaml` | It is kept in a YAML file. | Dashboard History cannot write to that file, so it is not recorded. Nothing to do. | – |
| `unsafe_key` | Home Assistant cannot open this dashboard. | Its URL contains characters that are not allowed, such as `/`. It is not recorded. | The URL cannot be changed afterwards. Delete the dashboard if you do not need it, or create it again with a valid URL. |

- [ ] Knopf `Fix…` heißt `Set URL path…` (auch im `aria-label`), Dialogüberschrift `Set URL paths`. »Open in editor« wird ein einfacher Link. Unter den Hinweisen eines Dashboards steht **einmal** gedämpft: `In the editor, click the pencil next to the view's name and fill in URL.` »Fix all (n)« bleibt.
- [ ] Reparatureintrag in `strings.json` und wortgleich in `translations/en.json`: dieselbe Aussage (»may not be able to undo single changes later«), der Weg »open the **Dashboard check**«, »ignore a dashboard there«.
- [ ] `run_checks.py`: Erwartungen anpassen, falls sie `_default` oder Texte nennen. Das Löschen eines Dashboards mit unzulässiger URL (`dh-checkup-bad/url` anlegen, über `lovelace/dashboards/delete` mit genau dieser Kennung löschen) als Prüfung ergänzen, damit der Lösungstext wahr bleibt.
- [ ] Grün, dann Commit `Say what a hint means and how to solve it` (Fixes #55, #58, #60).

### Task 2: Ignorieren (#57)

**Files:** Modify `panel/checkup.js`, `panel.js`, `panel/style.js`; Test `tests/test_panel_behaviour.py`

**Interfaces:** Produces `renderCheckup(data, { showIgnored = false, latest = "answered" } = {})` (Optionen statt Positionsargumente; Task 3 ergänzt `group`). Zustand `this._showIgnored` in `panel.js`, Knopf `data-ignored`.

- [ ] **Tests zuerst:** Ist etwas ignoriert, steht oben neben »Fix all« `1 dashboard ignored` / `3 dashboards ignored` mit Knopf `Show`, gezeigt `Hide`; gezählt werden Dashboards beider Listen. Ohne Ignorierte kein Hinweis. Gezeigt folgt die Überschrift `Ignored`, der Satz `Ignored for all admins, and quiet about new hints until you unignore them.` und je Dashboard eine gedämpfte Karte mit seinen Hinweisen (ohne `Set URL path…`-Knopf) und `Unignore`; ohne Hinweise `No hints right now.` Nie »Nothing to fix«, solange ignorierte Hinweise da sind. »Hide« und »Show again« kommen als Knopf einer Karte nicht mehr vor. Der Zustand übersteht `_render()`.
- [ ] Umsetzen; die Klappe `.hiddenchecks` samt Stil und `checkup-hidden` entfällt. Gedämpft über Farbe des Textes, nicht über `opacity` auf Knöpfen. Schmal umbrechend.
- [ ] Commit `Ignore dashboards the way Home Assistant does` (Fixes #57).

### Task 3: Gruppen und Wiedererkennen (#56)

**Files:** Modify `store.py`, `operations.py`, `panel/checkup.js`, `panel.js`, `panel/style.js`; Test `tests/test_store.py`, `tests/test_panel_behaviour.py`, `tests/integration/run_checks.py`

**Interfaces:** `HistoryStore.dashboard_listing() -> tuple[Survey, dict[str, int], dict[str, LastChange]]` mit `LastChange(time: int, first: bool)` (NamedTuple; `first` = einzige Aufzeichnung). `async_dashboards` liefert je Eintrag zusätzlich `last_change: int | None` (Unix-Sekunden) und `never_changed: bool`. In `panel.js`: `_grouped(entries) -> { sidebar, apart } | null` auf Basis von `splitBySidebar` und `_sidebarView()`.

- [ ] **Tests zuerst (Store):** zwei Änderungen → Zeit der neueren, `first` falsch; eine → `first` wahr; leeres Repository → leer; während eines unterbrochenen `forget` weiter Namen ohne Zusätze. Gelesen wird je Dashboard genau ein Commit (`by_key[key][0]`), innerhalb desselben `_retrying_a_forget_race`.
- [ ] **Tests zuerst (Panel):** Reihenfolge wie Seitenleiste, darunter Überschrift `Not in the sidebar` mit `These dashboards still exist, but your sidebar does not show them.`; je Gruppe erst Hinweise, dann nicht aufgezeichnete; ohne Seitenleistenwissen keine Überschrift und alle Einträge; ohne Einträge in einer Gruppe keine Überschrift. Karte: Schlüssel unter dem Titel; `Last changed <when>` bzw. `No change since recording began on <when>`, nichts, wo die Liste das Dashboard nicht kennt; Link `Open dashboard` auf `/<key>` ohne `edit`, nicht bei `unsafe_key`.
- [ ] Sammelkorrektur: `_openFix` ordnet `first.dashboards` **vor** `_runFixDialog` und dem Zeichnen um, denn beide zählen nach Position. Dashboards außerhalb der Seitenleiste tragen in der Überschrift `not in the sidebar`. Test: Ein getippter Pfad landet nach dem Umordnen beim richtigen Dashboard.
- [ ] `run_checks.py`: `dashboard_history/dashboards` enthält beide Felder mit plausiblen Werten.
- [ ] Commit `Group the check like the dashboard list` (Fixes #56).

### Task 4: Der Weg zurück (#54)

**Files:** Modify `panel.js`, `panel/checkup.js`, `panel/style.js`, `monitor.py`; Test `tests/test_panel_behaviour.py`, `tests/integration/run_checks.py`

**Interfaces:** `set route(route)` / `get route()`; `_openCheckup()`, `_leaveCheckup()`. Adresse `/dashboard-history/check` = Übersicht, alles andere = Verlauf. Home Assistant weist `route = { prefix, path }` zu und tut das nach jedem `location-changed` und `popstate`.

- [ ] **Tests zuerst** mit gestelltem `history`, `location` und `dispatchEvent`:
  - Öffnen: genau ein `pushState` auf `<prefix>/check` mit `{ from: <alter Pfad>, dashboardHistory: true }`, danach `location-changed` am `window` mit `detail: { replace: false }`. Ist die Übersicht schon offen, kein weiterer Eintrag.
  - `route` mit `/check` zeigt die Übersicht und fragt die Prüfung einmal ab; `route` ohne zeigt das vorher gewählte Dashboard ohne neues Laden, mit Suchwort, offener Zeile und Auswahl. Dieselbe `route` erneut: nichts.
  - Verlassen (Knopf, Pfeil, Klick in der Liste): `history.back()`, wenn der Eintrag von hier stammt (`history.state?.dashboardHistory`), sonst `replaceState` auf `<prefix>` und `location-changed`.
  - Direkt geladen: Die automatische Auswahl der Liste lässt die Übersicht stehen. `_select` setzt `_view` deshalb nicht mehr selbst; das tut, wer bewusst wechselt.
  - Offener Dialog beim Wechsel der `route`: Er schließt wie bei »Cancel«, es wird nichts geschrieben.
  - Ohne `route` oder `history` (Tests, altes Frontend) wechselt die Ansicht trotzdem.
- [ ] Oben in der Übersicht steht `Back to <Titel>`, sobald ein Dashboard gewählt ist; der Knopf zeigt dieses Dashboard. Der Pfeil der schmalen Ansicht und Browser-Zurück führen dorthin, wo die Übersicht geöffnet wurde (Liste oder Dashboard).
- [ ] Scrollposition des Fensters beim Öffnen merken, nach der Rückkehr zum selben Dashboard nach dem Zeichnen wiederherstellen; bei einem anderen Dashboard wie bisher nach oben.
- [ ] `monitor.py`: `learn_more_url` auf `homeassistant://dashboard-history/check`; `run_checks.py` prüft den Wert.
- [ ] Commit `Give the dashboard check a way back` (Fixes #54).

### Task 5: Hinweise am Dashboard (#59)

**Files:** Modify `panel/checkup.js`, `panel.js`, `panel/style.js`; Test `tests/test_panel_behaviour.py`

**Interfaces:** Consumes `renderHints(dashboard)` aus Task 1. `renderHintLine(dashboard, open)` ersetzt `renderHintLine(count)`; `dashboard` ist der Eintrag der Prüfung oder `undefined`.

- [ ] **Tests zuerst:** Keine Hinweise oder ignoriert → nichts. Sonst ein zugeklapptes `<details>` mit `1 hint for this dashboard`; darin die Hinweise wie in der Übersicht, ab zwei Hinweisen `Set all paths of this dashboard…` (`data-fix-dashboard`), `Ignore` und `Show all dashboards` (öffnet die Übersicht). Der offene Zustand übersteht `_render()`, gilt je Dashboard und in beiden Modi.
- [ ] **Tests zuerst (Verhalten):** `_openFix` und `_guardCheckup` merken sich den Ort beim Start (Übersicht oder dieses Dashboard) und verfallen, sobald er sich ändert: Vorschau für A trifft nach Wechsel zu B ein → kein Dialog, kein Fehler auf B. Speichern vom Dashboard aus lässt Ansicht und Auswahl stehen. Der Sammelknopf schickt nur Ansichten dieses Dashboards. Ein Fehler ist vom Dashboard aus sichtbar (`_showBanner`).
- [ ] Commit `Show and fix hints above the history` (Fixes #59).

### Task 6: Badges und Summen (#53)

**Files:** Modify `panel/checkup.js`, `panel.js`, `panel/style.js`; Test `tests/test_panel_behaviour.py`

**Interfaces:** `renderHintBadge(count)` in `panel/checkup.js` → `""` bei 0, sonst Symbol und Zahl (`aria-hidden`) und für Screenreader `<n> hint(s) in the dashboard check`; genutzt vom Knopf »Dashboard check«, von Zeilen, Gruppen und der Zeile über dem Verlauf.

- [ ] **Tests zuerst:** gleiche Form an allen vier Stellen, kein Text `! 2` mehr; Gruppe zeigt die Summe der Hinweise ihrer Dashboards, ignorierte zählen nicht; Gruppe zeigt die Summe ungespeicherter Änderungen (`unversioned` lebender Dashboards) im vorhandenen gefüllten Stil; Summen auch bei offener Gruppe; ohne Hinweise keine; bei `Deleted` weder noch.
- [ ] Entwurf A: SVG-Umriss »Kreis mit Ausrufezeichen«, 17 px, daneben die Zahl, rechtsbündig in einer Spalte; lange Titel und Schlüssel brechen um, ohne den Badge zu verdrängen. Farbe `color-mix(in srgb, var(--accent-color, #ff9800) 55%, var(--primary-text-color, #212121))`; Kontrast gegen Weiß und `#1c1c1c` mindestens 4,5:1, nachgerechnet im Bericht. Der gefüllte Zähler am Titel bleibt.
- [ ] Commit `Make the hint badges readable and add up` (Fixes #53).

### Task 7: Dokumentation

**Files:** Modify `CHANGELOG.md`, `docs/user-guide.md`, `docs/limitations.md`, `docs/ai-agents.md`, `docs/services.md`, `docs/superpowers/status.md`

- [ ] `CHANGELOG.md`: Abschnitt `## Unreleased` mit dem, was Nutzer merken. Kein Bruch.
- [ ] Anleitung: »Ignore«, Gruppen, Rückweg, Hinweise am Dashboard, neue Knopfnamen. Übersicht von Home Assistant: wird nicht aufgezeichnet und nicht mehr in der Prüfung genannt; »until you edit it once« gilt in der aktuellen Version nicht (`user-guide.md`, `limitations.md`). `hidden` in `services.md` und `ai-agents.md`: im Panel »ignored«.
- [ ] Jede Aussage gegen den Code prüfen. Alle Suchen nach `Hide`, `Show again`, `Hidden`, `Fix…` doppelt (Text und Markup).
- [ ] Commit `Document the changes to the dashboard check`.

### Abschluss (Controller)

- [ ] pytest, Ratchet, `lint-imports`, `run_checks.py`, `run_unload.py`, `run_save_guard.py`.
- [ ] Browser am Testcontainer, 1300 und 390 px, hell und dunkel: Übersicht, Ignorieren, Gruppen, Zurück/Vorwärts/Neuladen, Hinweise am Dashboard, Speichern, Badges.
- [ ] Dieselben Wege kurz gegen Home Assistant 2025.7 in einem eigenen Wegwerf-Container.
- [ ] Abschluss-Review, dann den Nutzer um das Go für Merge und Release bitten.
