# Review: Dienste, die Fehler melden, und ein Hinweis bei misslungener Aufzeichnung

Geprüfter Plan: `docs/superpowers/plans/2026-12-23-dienste-und-reparaturhinweis.md` gegen den aktuellen Arbeitsbaum inklusive der noch nicht committeten Änderungen (`hacs.json` mit `2025.7.0`, bereinigtes `capture.py`, `validate.yml`).

## Befunde

Keine Befunde.

## Einordnung der drei Fragen

1. **Funktioniert der Plan mit dem vorhandenen Code?**
   Ja (am Repository-Code belegt; das Laufzeitverhalten von Home Assistant – u. a. `config_entries/disable`, `repairs/list_issues`, `ir.async_create_issue` und die Fehlercodes von `call_service` – ist hier nicht lokal installierbar und stützt sich auf HA-Konvention bzw. den im Plan genannten Prototyp):
   - **`__init__.py`, `services.py`, `panel.py` (Task 1):** `manifest.json` führt `"http"` in `dependencies`; `hacs.json` steht im Arbeitsbaum bereits auf `2025.7.0`, womit der Wegfall von `register_static_path` passt. `websocket_api.py` liest den Store bereits pro Aufruf über `hass.data.get(DOMAIN, {}).get("store")` (Zeilen 40–42). `tests/test_integration_files.py` (`test_every_registered_service_has_words_in_services_yaml`, Zeilen 72–86) liest die Tupel in `registrations` per Regex und bleibt intakt, wenn `_served` erst in der Schleife angewendet wird.
   - **`services.py` und `operations.py` (Task 2):** Alle Fehlerpfade in `operations.py` liefern auf oberster Ebene entweder `"error"` (bei verweigertem unaufgezeichneten Stand zusätzlich `"unrecorded_state": True`, auch bei `async_undo_change` durch `{**answer, **refusal}` in Zeile 1246) oder bei `async_undo_change` `{"available": False, "reason": ...}` (8 Rückgaben in Zeilen 1152–1211, jeweils mit nicht-leerem `reason`). `note: "already identical"` (Zeile 1029) und `kept_as_version["error"]` (Zeilen 986, 1069–1080) bleiben unberührt. Die bisherigen `call_service`- und REST-Prüfungen in `tests/integration/run_checks.py` erwarten außer der in Task 2 Schritt 3 umgestellten `create_version`-Prüfung (Zeile 4584) keine Fehlerantworten.
   - **`capture.py`, `__init__.py`, `tests/integration/run_checks.py` (Task 3):** `HistoryCapture.async_start` (Zeilen 70–91) abonniert nur `EVENT_LOVELACE_UPDATED`, und `HistoryStore.write_snapshot` ruft unter `self._lock` stets `self._ensure()` auf (`store.py`, Zeilen 1291–1292), sodass ein später repariertes Verzeichnis ohne Neuladen aufzeichnet. In `run_checks.py` hinterlässt `check_an_unrecorded_state_is_refused_and_can_be_overridden` `dh-unrecorded-gap` im Fehlerzustand (`save` bei gesperrtem Repo, Zeilen 4502–4519); das in Task 3 Schritt 2 geforderte Speichern von neuem Inhalt auf `dh-unrecorded-gap` nach dem Entsperren schließt diese Altlücke gezielt, ohne `dh-record-now` anzufassen.
2. **Geht etwas kaputt, das heute funktioniert?**
   Nein, abgesehen von dem beabsichtigten und für das Changelog vorgesehenen Verhalten (Aufrufer von Diensten, die bisher `service_response.error` statt einer Ausnahme ausgewertet haben).
3. **Fehlt ein Schritt?**
   Nein. Alle drei Ziele (W1, W2, W3) samt zugehörigen Tests, Übersetzungen und Doku-Anpassungen sind abgedeckt; überflüssige Schritte sind mir nicht aufgefallen. (`wait_for_integration` in `run_checks.py` ist als bekannt ausgeklammert.)

Urteil: umsetzbar.

ENDE DES REVIEWS
