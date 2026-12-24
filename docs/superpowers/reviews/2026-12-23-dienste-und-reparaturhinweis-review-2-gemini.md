# Unabhängiges Review: Dienste, Ausnahmen und Reparaturhinweis (v0.12.0)

Gegenstand: Änderungen zwischen `faa1652` und `v0.12.0` (`b6e5579`), beurteilt am Stand von `v0.12.0` gegen `CLAUDE.md` (»Hard rules«), `docs/superpowers/specs/2026-08-30-dashboard-history-design.md`, `docs/superpowers/plans/2026-12-23-dienste-und-reparaturhinweis.md` sowie `README.md`, `CHANGELOG.md`, `docs/services.md` und `docs/ai-agents.md`.

## Befunde

Keine Befunde der Schweregrade **kritisch**, **hoch** oder **mittel**.

### Niedrig

#### 1. Reparaturhinweis verspricht »Record it now« im Panel auch dann, wenn noch kein Repository existiert

- **Fundstelle:**
  - `custom_components/dashboard_history/strings.json:28-31` (gleichlautend in `custom_components/dashboard_history/translations/en.json:28-31`)
  - `custom_components/dashboard_history/operations.py:418,605-610`
  - `custom_components/dashboard_history/store.py:3620-3622`
  - `custom_components/dashboard_history/panel.js:4005`, `custom_components/dashboard_history/panel/simple.js:268`
- **Beschreibung:**
  Der Text des Reparaturhinweises `issues.recording_failed.description` lautet am Ende: *»Once that is fixed, save the dashboard again or choose **Record it now** in the Dashboard History panel. This message then disappears by itself.«*
  Bestand die Schreibstörung jedoch bereits beim ersten Start, existiert noch kein Git-Repository (`_repo()` liefert `None`). Nach dem Reparieren des Ordners im laufenden Betrieb liefert `store.dashboard_listing()` deshalb weiterhin eine leere Dashboard-Liste (`Survey([], set(), {}), {}`). Selbst wenn ein Dashboard bereits bekannt wäre, liefert `operations.async_history` `unrecorded: False`, solange `rendered` leer ist (`before is None and live is not None and rendered and not rendered[0]["same_as_now"]`). Das Panel zeigt den Knopf **Record it now** nur bei `unrecorded: True`.
- **Konsequenz für den Nutzer:**
  1. Bei der Ersteinrichtung (oder einem Start ohne vorhandenes Repository) ist der Ablageordner `dashboard_history` unbrauchbar (z. B. fehlende Rechte oder eine gleichnamige Datei).
  2. Home Assistant startet regulär, der Reparaturhinweis erscheint unter *Einstellungen → System → Reparaturen* und nennt die betroffenen Dashboards.
  3. Der Nutzer behebt die Ursache im laufenden Betrieb und folgt der zweiten Handlungsanweisung des Hinweises: Er öffnet das Panel **Dashboard History**, um dort **Record it now** zu wählen.
  4. Das Panel zeigt jedoch kein Dashboard und keinen **Record it now**-Knopf. Es geht weder Historie verloren noch entsteht ein falscher Stand; die Verwirrung löst sich erst, sobald der Nutzer stattdessen ein Dashboard erneut speichert (der erste im Text genannte Weg) oder die Integration neu lädt.
- **Beleg:**
  Am Code gelesen (`strings.json`, `operations.py`, `store.py`, `panel.js`, `panel/simple.js`) und in einer isolierten Kopie außerhalb des Repositorys mit `HistoryStore` auf einem ungültigen Pfad (`_repo() is None`) sowie gemocktem `hass` für `operations.async_dashboards` und `operations.async_history` nachgestellt (`dashboards == []`, `unrecorded is False`).
- **Kleinstmöglicher Korrekturvorschlag:**
  Den letzten Absatz in `strings.json` und `translations/en.json` so formulieren, dass **Record it now** nur angeboten wird, wenn das Dashboard bereits im Panel erscheint, z. B.:
  `Once that is fixed, save the dashboard again — or, if it already has earlier entries, choose **Record it now** in the Dashboard History panel. This message then disappears by itself.`

## Geprüfte Punkte ohne Befund

- **Lebenszyklus & Entladen/Neuladen/Entfernen (`__init__.py`, `services.py`, `websocket_api.py`, `panel.py`):**
  Dienste (16), WebSocket-Befehle (18) und statische Pfade werden genau einmal in `async_setup` registriert. Alle Dienste und WebSocket-Befehle prüfen bei jedem Aufruf den aktuell geladenen Store (`_loaded_store` bzw. `hass.data.get(DOMAIN, {}).get("store")`) und verweigern im entladenen Zustand mit `ServiceValidationError` bzw. `not_ready`, statt in einen alten Store zu schreiben. `debug_snapshot` nutzt keinen Store und liest nur die Live-Konfiguration. `async_remove_entry` löscht den Reparaturhinweis; `async_unload_entry` lässt ihn stehen, damit ein »Ignorieren« beim Neuladen erhalten bleibt. `CONFIG_SCHEMA` verhindert ungültige YAML-Konfiguration, und `async_setup`/`async_setup_entry` blockieren den HA-Start nicht (Ausnahmen in `panel.async_serve`, `store.ensure` und `_async_open` werden gefangen und geloggt).
- **Ausnahmen an der Diensttür (`services.py`, `operations.py`):**
  `_served` und `_raise_on_failure` übersetzen Top-Level-`error` (`HomeAssistantError` bei `unrecorded_state`, sonst `ServiceValidationError`) sowie `confirm=True` mit `available is False` (`ServiceValidationError`), während `undo_change` ohne `confirm`, `note: "already identical"` und Fehler innerhalb `kept_as_version` bei geglückter Wiederherstellung als Daten zurückkommen. `operations.py`, `websocket_api.py` und das Panel bleiben unverändert und liefern dem Panel weiter Daten. (In isolierter Python-Kopie mit gemocktem Home Assistant nachgestellt.)
- **Admin-Rechte:**
  Jeder Dienst wird weiterhin mit `async_register_admin_service`, jeder WebSocket-Befehl mit `@websocket_api.require_admin` registriert.
- **Reparaturhinweis bei Teilerfolg und Laufzeit-Reparatur (`capture.py`, `__init__.py`):**
  `capture.async_start()` liegt vor `store.ensure()`, sodass spätere Speicherungen nach Behebung eines Startfehlers ohne Neuladen aufgezeichnet werden (`write_snapshot` ruft `_ensure()` auf). `_report_unrecorded` hält `_unrecorded` bei Einzelläufen (`(_unrecorded - looked_at) | failed`) und vollen Läufen (`set(failed)`) konsistent, sodass weder das Speichern eines anderen Dashboards den Hinweis vorzeitig löscht noch gelöschte Dashboards dauerhaft darin verbleiben. (In isolierter Python-Kopie mit gemocktem `hass` und `issue_registry` nachgestellt.)
- **Dokumentation & Metadaten:**
  `hacs.json` (`2025.7.0`), `manifest.json` (`0.12.0`), `README.md`, `CHANGELOG.md`, `docs/services.md` und `docs/ai-agents.md` stimmen mit dem tatsächlichen Verhalten überein; `strings.json` und `translations/en.json` sind deckungsgleich, alle 16 Dienste in `services.py` entsprechen `services.yaml`, und die sieben HA-freien Kernmodule bleiben frei von `homeassistant`-Importen.

## Urteil

**Korrektur im nächsten regulären Release** — technisch und architektonisch sauber ohne funktionale Mängel; lediglich die Formulierung im Reparaturhinweis verdient bei Gelegenheit eine kleine Präzisierung für den Erststart-Fehlerfall.

## Nicht geprüft

- Laufzeitausführung gegen einen realen Home-Assistant-Container (`tests/integration/run_checks.py`), da gemäß Vorgabe keine Container gestartet oder genutzt wurden.
- Kompletter `pytest`-Lauf, `tools/complexity_ratchet.py` und `lint-imports`, da `pytest`, `ruff`, `import-linter` und `dulwich` in der lokalen System-Python-Umgebung nicht installiert sind (die HA-freien Importe und die Integrationsdateien wurden stattdessen per eigenem Python-Skript geprüft).
ENDE DES REVIEWS
