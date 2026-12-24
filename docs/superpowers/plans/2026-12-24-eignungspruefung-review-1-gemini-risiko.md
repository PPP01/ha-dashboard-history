**Trifft zu**

## Begründung

Laut Plan (`docs/superpowers/plans/2026-12-24-eignungspruefung.md`, Task 3, Schritt 3, Z. 381–383) nutzt `async_fix_paths` für das erneute Lesen des Dashboard-Stands vor `async_save_config` die Funktion `snapshot.async_get_config` (Task 3, »Interfaces«, Z. 332). In `Task 3` ist keine Änderung an `snapshot.py` vorgesehen (Z. 327–329).

`async_get_config` (`custom_components/dashboard_history/snapshot.py`, Z. 113–115) liest jedoch nicht nur das eine Dashboard `key`, sondern ruft `async_get_all_configs(hass)` (Z. 64–90) auf. Diese Funktion iteriert über **alle** Einträge in `_lovelace_dashboards(hass)` und führt für jedes Storage-Dashboard `await dashboard.async_load(False)` aus (Z. 72–77; im Fallback `_async_get_all_configs_from_storage`, Z. 118–137, entsprechend `await Store(...).async_load()` für jedes Dashboard).

Liegt in `dashboards.items()` hinter dem gerade geprüften Dashboard `A` ein weiteres Storage-Dashboard `B`, dessen `self._data` in `LovelaceStorage` noch `None` ist (etwa ein seit dem Start von Home Assistant noch nicht geöffnetes Dashboard oder ein noch nie gespeichertes Dashboard wie `_default`, bei dem `async_load(False)` erst nach dem Laden des Stores `ConfigNotFound` wirft), entsteht in Schritt 5 **innerhalb** von `async_get_config` ein `await`-Punkt, nachdem `A` bereits in `result["A"]` zwischengespeichert wurde.

## Genaue Abfolge der Ereignisse

Ausgangslage: Dashboard `A` (Stand `S1`, bereits geladen) steht in `dashboards` vor Dashboard `B` (`self._data` ist `None`).

1. **Vorschau (Plan Schritt 1):** Die Vorschau für `A` liefert den Prüfwert über `S1` und die gewählten Pfade.
2. **Prüfung und Sicherung (Plan Schritte 2–4):** `async_fix_paths` liest in Schritt 2 `S1`, bestätigt den Prüfwert, wendet die Pfade in Schritt 3 auf eine tiefe Kopie (`fixed`) an und sichert `S1` in Schritt 4 über `_keep_the_live_state` (`custom_components/dashboard_history/operations.py`, Z. 206–271) in der Historie.
3. **Erneutes Lesen bis zur Pause auf `B` (Plan Schritt 5):** `async_fix_paths` ruft `await async_get_config(hass, "A")` → `async_get_all_configs(hass)` auf (`snapshot.py`, Z. 115, 72–77).
   - Für `A` liefert `await dashboard_A.async_load(False)` sofort `S1` ohne Unterbrechung; `result["A"] = S1` wird gespeichert.
   - Anschließend erreicht die Schleife `B` und suspendiert an `await dashboard_B.async_load(False)`, weil `B._data` noch `None` ist.
4. **Fremde Speicherung auf `A` während des `await`:** Ein anderer Vorgang (Nutzer im Editor, `async_restore_state`, `async_undo_change` oder eine zweite Bestätigung von `async_fix_paths`) speichert einen neuen Stand `S2 != S1` über `dashboard_A.async_save(S2)` (`snapshot.py`, Z. 269).
   - Da `dashboard_A._data` nicht `None` ist, setzt `LovelaceStorage.async_save` sofort (vor jedem eigenen `await`) `self._data["config"] = S2` und feuert `lovelace_updated`.
   - `HistoryCapture._handle_event` (`custom_components/dashboard_history/capture.py`, Z. 142–145) reiht `self.async_capture(key="A", reason="save")` per `hass.async_create_task(...)` neu in die Event-Loop-Warteschlange ein — `async_capture` hat zu diesem Zeitpunkt noch nichts gelesen.
   - Danach wartet `async_save(S2)` auf das Schreiben der Datei.
5. **Veralteter Vergleich (Plan Schritt 5):** `async_get_all_configs` setzt fort und liefert `result["A"]` = `S1` zurück, bevor der Capture-Task von `S2` in `_async_read("A")` (`capture.py`, Z. 182, 189–197) `dashboard_A.async_load(False)` erreicht (entweder weil die Fortsetzung von `B` in der Event-Loop vor dem neu eingereihten Capture-Task an der Reihe ist, oder weil der Capture-Task seinerseits am Lock `self._reading` bzw. in seinem eigenen `async_get_all_configs`-Lauf an einem ungeladenen Dashboard vor `A` – wie `_default` – suspendiert). Der Vergleich `S1 == S1` in Schritt 5 gelingt.
6. **Überschreiben ohne Verlustprüfung (Plan Schritt 6):** `async_fix_paths` ruft ohne weiteres `await` `async_save_config(hass, "A", fixed)` auf (`snapshot.py`, Z. 258–271). Darin gibt es vor `await dashboard_A.async_save(fixed)` kein `await`, und `LovelaceStorage.async_save` setzt vor dem Dateischreiben sofort `self._data["config"] = fixed`. Damit ist `S2` im Speicher (und anschließend auf Platte) durch `fixed` überschrieben.
7. **Verlust in der Historie:** Kommt danach der Capture-Task für `S2` in `_async_read("A")` zu `dashboard_A.async_load(False)`, gibt diese `self._data["config"]` zurück – also bereits `fixed` statt `S2`. `S2` existiert weder im Dashboard noch in der Historie.

## Kleinste Änderung am Plan

In Task 3 `custom_components/dashboard_history/snapshot.py` in die zu ändernden Dateien aufnehmen und `async_get_config(hass, key)` (Z. 113–115) so anpassen, dass es bei vorhandenem `_lovelace_dashboards(hass)` – analog zu `async_save_config` (Z. 264–270) – **nur** das zu `key` gehörende Dashboard nachschlägt und `await dashboard.async_load(False)` ausschließlich für dieses eine Dashboard aufruft (nur wenn `_lovelace_dashboards(hass)` `None` liefert, bleibt der Fallback über `_async_get_all_configs_from_storage` erhalten; in diesem Fall schlägt `async_save_config` ohnehin fehl).

Damit existiert für ein in Schritt 2 bereits geladenes Dashboard in Schritt 5 kein `await` auf fremde Dashboards und somit kein Unterbrechungspunkt zwischen dem erneuten Lesen von `key` in Schritt 5 und dem Setzen von `self._data["config"] = fixed` in Schritt 6.

ENDE DES REVIEWS
