# Prüfung vor der Veröffentlichung gegen die Integration Quality Scale

Stand: 2026-12-23, Code von `faa1652` (Inhalt von v0.11.3). Grundlage: <https://contributors.home-assistant.io/core/quality-scale/> mit allen 54 Regelseiten sowie die HACS-Seiten zur Aufnahme in die Standardliste.

Die Skala ist für eine Custom Integration keine Pflicht. Die Seite »Tiers« nennt sie dort »a good guide«; verbindlich wird sie erst bei einer Aufnahme in den Core. Für HACS zählen eigene Bedingungen (Abschnitt »HACS«).

## Vorgehen

- Code und Doku gegen jede Regelseite gelesen.
- Integration in Wegwerf-Containern mit leerer Konfiguration gestartet: Home Assistant 2026.12.2, 2025.7.0 und 2024.11.0. Einrichtung über den Config Flow, Dienste mit falschen Eingaben, Entladen, unbenutzbares Verzeichnis, Entfernen.
- `pytest` mit Abdeckung, Komplexitäts-Sperrklinke und Importverträge lokal ausgeführt.
- Nicht geprüft: das Panel im Browser, die älteren Versionen über die Startprobe hinaus, `run_checks.py`.

## Kritisch

### K1 – Die versprochene Mindestversion 2024.11 lässt sich nicht installieren

README, Badge und `hacs.json` nennen 2024.11. Unter 2024.11.0 bricht die Einrichtung mit `RequirementsNotFound: ['dulwich==1.2.14']` ab: dulwich verlangt `urllib3>=2.2.2`, Home Assistant sperrt dort auf `urllib3<2`. Laut `package_constraints.txt` gilt die Sperre auch noch in 2025.6.0 und ist in 2025.7.0 weg. Unter 2025.7.0 liefen Einrichtung, Aufzeichnung und Dienste.

Korrektur: Mindestversion in `hacs.json` und README auf 2025.7.0 anheben. HACS bietet die Integration älteren Installationen dann gar nicht erst an.

### K2 – Temporäre Diagnose-Warnungen sind im Release

`capture.py` enthält drei mit »TEMPORARY DIAGNOSIS (2026-09-18) - remove again« markierte `_LOGGER.warning`. `DIAG deletions-decided` erscheint bei jedem Start und bei jedem Abgleich, also auch bei fehlerfreiem Betrieb (im Container nachgestellt).

Sie waren eine Falle für Issue #20 (ein vergessenes Dashboard kam zurück) und sollten laut Commit `3f0bc58` nach dessen Klärung verschwinden.

Korrektur: entfernen oder auf `debug` setzen.

## Wichtig

### W1 – Dienste melden Fehler als Erfolg (`action-exceptions`, Silver)

`restore_state`, `describe`, `create_version` und `restore_deleted` antworten auf falsche Eingaben mit `{"applied": false, "error": …}`, statt eine Ausnahme zu werfen. Eine Automation läuft danach weiter, als wäre alles gelungen. Das ist gerade bei »erst Version anlegen, dann ändern« heikel.

Korrektur: nur in der Dienst-Schicht (`services.py`) eine Antwort mit `error` in `ServiceValidationError` bzw. `HomeAssistantError` übersetzen. `operations.py` und das Panel bleiben unverändert. Das ändert das Verhalten für bestehende Aufrufer, gehört also vor die breite Veröffentlichung und in den Changelog. Zu klären: `undo_change` meldet Verweigerungen über `available: false` mit `reason`, nicht über `error`.

### W2 – Dienste hängen am Config Entry (`action-setup`, Bronze)

Registriert wird in `async_setup_entry`. Folgen, beide nachgestellt: Ohne Eintrag gibt es die Dienste nicht. Nach dem Entladen und sogar nach dem Entfernen bleiben sie bestehen und arbeiten mit dem alten Store weiter; `create_version` legte bei entladener Integration eine Version an.

Korrektur: in `async_setup` registrieren, `CONFIG_SCHEMA` ergänzen und im Aufruf prüfen, ob der Eintrag geladen ist.

### W3 – Ein unbrauchbares Verzeichnis bleibt unsichtbar (`test-before-setup`, Bronze; `repair-issues`, Gold)

Ist `config/dashboard_history` nicht benutzbar, steht der Eintrag trotzdem auf »geladen«, ohne Begründung und ohne Reparaturhinweis. Nur das Log meldet den Fehler. Für ein Werkzeug, auf dessen Aufzeichnung man sich verlässt, ist das der schlechteste Fall.

Zwei Wege: `ConfigEntryNotReady` (erfüllt die Regel, Home Assistant wiederholt selbst und der Start wird nicht blockiert, aber das Panel fehlt solange) oder ein Reparaturhinweis bei weiterlaufendem Panel (passt zur bisherigen Entscheidung, die Oberfläche soll den Grund nennen können). Empfehlung: der Reparaturhinweis.

### W4 – Keine Anleitung zum Entfernen (`docs-removal-instructions`, Bronze)

Nirgends dokumentiert. Nach dem Entfernen bleibt `config/dashboard_history` mit der gesamten Historie liegen. Das ist sinnvoll, muss aber dastehen, auch weil dort alle Dashboard-Inhalte im Klartext liegen.

### W5 – `ignore: brands` in der HACS-Action

HACS verlangt für die Standardliste einen Lauf »without any errors or ignores«. Der Validator akzeptiert `custom_components/dashboard_history/brand/icon.png`, und die Datei ist da. Die Zeile in `validate.yml` ist überflüssig und kann weg.

## Hinweis

- **H1 – Tests der HA-nahen Module (`config-flow-test-coverage`, `test-coverage`).** In `pytest` haben 13 Module 0 %, darunter `config_flow.py` und `operations.py`; gesamt 67 %. Der Config Flow wird von `run_checks.py` durchlaufen, das läuft aber nicht in der CI. Der übliche Weg wäre `pytest-homeassistant-custom-component`. Von den HA-freien Modulen liegen `store` (92 %), `restore` (92 %), `yaml_io` (93 %) und `report` (90 %) unter den geforderten 95 %.
- **H2 – `runtime-data`.** Laufzeitdaten liegen in `hass.data[DOMAIN]` statt in `entry.runtime_data`. Ohne sichtbare Folge für Nutzer, lässt sich mit W2 zusammen umstellen.
- **H3 – `parallel-updates`.** In `sensor.py` fehlt die Zeile `PARALLEL_UPDATES = 0`.
- **H4 – `exception-translations`.** Drei `HomeAssistantError` in `snapshot.py` tragen festen englischen Text.
- **H5 – Doku-Regeln (Gold).** Es fehlen ein Abschnitt zur Fehlersuche, eine vollständige Beispiel-Automation (`docs/services.md` zeigt nur einzelne Aufrufe) und je ein Satz pro Sensor. Anwendungsfälle stehen verstreut im README.
- **H6 – Zwei Tests hängen an der Git-Konfiguration.** Mit `init.defaultBranch=main` in der globalen Git-Konfiguration scheitern `test_forgetting_reports_a_held_lock_plainly` und `test_repair_waits_for_forget`, mit leerem `HOME` sind beide grün. Betrifft jeden Mitwirkenden mit dieser verbreiteten Einstellung.

## Alle Regeln im Überblick

| Stufe | Erfüllt | Teilweise | Offen | Trifft nicht zu |
|---|---|---|---|---|
| Bronze (20) | 12: `appropriate-polling`, `brands` (lokaler Ordner; der Core verlangt das brands-Repository), `common-modules`, `config-flow`, `dependency-transparency`, `docs-actions`, `docs-high-level-description`, `docs-installation-instructions` (Version falsch, K1), `entity-event-setup`, `entity-unique-id`, `has-entity-name`, `unique-config-entry` | – | 5: `action-setup`, `config-flow-test-coverage`, `docs-removal-instructions`, `runtime-data`, `test-before-setup` | 3: `docs-conditions`, `docs-triggers`, `test-before-configure` |
| Silver (10) | 4: `docs-configuration-parameters`, `entity-unavailable`, `integration-owner`, `log-when-unavailable` | 1: `config-entry-unloading` (Dienste bleiben aktiv, W2) | 3: `action-exceptions`, `parallel-updates`, `test-coverage` | 2: `docs-installation-parameters`, `reauthentication-flow` |
| Gold (21) | 8: `devices`, `diagnostics`, `docs-data-update`, `docs-known-limitations`, `entity-category`, `entity-device-class`, `entity-disabled-by-default`, `entity-translations` | 3: `docs-examples`, `docs-supported-functions`, `docs-use-cases` | 3: `docs-troubleshooting`, `exception-translations`, `repair-issues` | 7: `discovery`, `discovery-update-info`, `docs-supported-devices`, `dynamic-devices`, `icon-translations`, `reconfiguration-flow`, `stale-devices` |
| Platinum (3) | – | – | 2: `async-dependency` (dulwich arbeitet blockierend, ohne Austausch nicht erreichbar), `strict-typing` | 1: `inject-websession` |

Ausnahmen sind nach den »Exceptions« der Regelseiten eingeordnet. Ob ein Core-Reviewer jede davon teilt, ist offen.

## HACS

| Bedingung | Stand |
|---|---|
| Öffentliches Repository, Beschreibung, Topics, Issues, README | erfüllt |
| Lizenz von GitHub erkannt (MIT) | erfüllt |
| `manifest.json` und `hacs.json` vollständig | erfüllt |
| `brand/icon.png` | erfüllt |
| Kein Konflikt mit einer Core-Domain | erfüllt (`dashboard_history` gibt es im Core nicht) |
| Hassfest grün | erfüllt |
| HACS-Action grün ohne Ignores | **offen** (W5) |
| Vollständiges GitHub-Release **nach** dem grünen Lauf | **offen**, folgt mit dem nächsten Release |

Danach folgt ein Pull Request gegen `hacs/default`, alphabetisch in `integration` eingetragen, aus einem eigenen Branch und einem persönlichen Konto. HACS nennt Monate bis zur Aufnahme; als Custom Repository ist die Integration schon heute installierbar.

## Urteil

**Veröffentlichbar nach Korrekturen.** Vor dem Antrag bei HACS: K1, K2, W4 und W5, alles kleine Änderungen. W1, W2 und W3 sollten in dasselbe Release, weil sie Verhalten ändern, auf das sich neue Nutzer sonst einstellen. H1 bis H6 können warten.

Bronze ist mit fünf Regeln erreichbar, von denen nur die Config-Flow-Tests neue Testinfrastruktur brauchen. Platinum ist mit dulwich nicht erreichbar.
