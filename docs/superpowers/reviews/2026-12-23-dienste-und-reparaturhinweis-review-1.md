# Review 1: Dienste und Reparaturhinweis

Geprüft: `plans/2026-12-23-dienste-und-reparaturhinweis.md` gegen den Code und die Quellen von Home Assistant 2026.12.2. Das Review stammt vom selben Verfasser wie der Plan, ist also kein unabhängiger Blick. Aufgenommen ist nur, was die Umsetzung stört oder unnötig aufbläht.

## Kritisch

Keine Befunde.

## Wichtig

### Die Bereitschaftsprüfung der Testbank verliert durch Task 1 ihre Aussage

`wait_for_integration` in `run_checks.py` wartet, bis unter `/api/services` die Domain `dashboard_history` auftaucht. Nach Task 1 stehen die Dienste schon da, bevor der Config Entry eingerichtet ist. Folgen:

- `run_checks.py` kann nach einem Neustart zu früh loslaufen. Genau dagegen wurde die Funktion laut ihrem Docstring geschrieben (zwei Fehlalarme und ein Absturz).
- Die neue Prüfung »the integration comes back« ist immer grün, auch wenn der Eintrag gar nicht zurückkommt.

**Korrektur:** In Task 1 einen Schritt ergänzen: `wait_for_integration` wartet darauf, dass der Eintrag unter `/api/config/config_entries/entry` den Zustand `loaded` hat. Den Docstring anpassen. `run_checks.py` in der Dateitabelle und in den Commit von Task 1 aufnehmen, dort steht es bereits.

## Hinweis: weglassen

- **Task 2, Schritt 2, zweiter Punkt** (`keep_as_version` scheitert bei gelungener Wiederherstellung): Der Fall braucht ein gesperrtes Repository, eine ausdrückliche Übersteuerung und einen Versionswunsch zugleich. Die Regel »nur oberste Ebene« steht in der Tabelle, eine eigene Prüfung lohnt nicht. Der erste Punkt bleibt.
- **Task 3, Schritt 8**: Der Abschnitt im User Guide wiederholt nur den Text des Hinweises. Die Zeile in `status.md` genügt.

## Bestätigt

- `config_entries/disable`, `get_services` und `repairs/list_issues` gibt es mit den verwendeten Feldern. `repairs` wird mit `frontend` geladen, ist in der Testinstanz also vorhanden.
- Die Fehlercodes `service_validation_error` und `home_assistant_error` stimmen.
- »Record it now« läuft über `async_capture(key=…)`, räumt den Hinweis also wie vorgesehen ab.
- Das Panel wertet keinen Fehlercode aus, der sich durch die frühere Registrierung der WebSocket-Befehle ändert.

## Urteil

**Umsetzbar nach einer Korrektur** (`wait_for_integration`). Die drei Aufgaben sind richtig zugeschnitten. Eine weitere Review-Runde ist nicht nötig; ob es stimmt, zeigt `run_checks.py`.
