# Review zu Diensten und Reparaturhinweis

**Hoch · W3 bleibt beim Erststart ohne gespeichertes Dashboard stumm**  
Plan Z. 189, 212–215 · `__init__.py:73–82` · `snapshot.py:79–83` · `capture.py:225–239`

Am Code belegt. Ist `dashboard_history` eine Datei, scheitert `store.ensure()`. Hat der Nutzer bisher nur das automatisch erzeugte Standarddashboard, liefert der Eröffnungslauf keine Konfiguration. Kein Aufruf von `_write_one` scheitert, und der volle Lauf löscht den Hinweis. Im temporären Repository ergab dieser Pfad `FileExistsError` und eine leere Dashboardliste. Den Fehler von `ensure` direkt melden und den Hinweis erst nach erfolgreicher Repository-Prüfung oder Aufzeichnung löschen. Für diesen Fall braucht der Text keinen Dashboardnamen.

**Mittel · Die neuen Sperrprüfungen können sporadisch scheitern**  
Plan Z. 154–156 · `tests/integration/run_checks.py:4482–4504` · `capture.py:129` · `operations.py:305–306`

Ablauf am Code belegt, Zeitpunkt im Testlauf offen. Der Test zeichnet B auf und stellt A wieder her. Greift die Sperre vor dem asynchronen Commit von A, bleibt B an HEAD. Beim erneuten Speichern von B fehlt dann die erwartete Lücke. Der Dienst darf ohne Übersteuerung schreiben. Im temporären Repository bestätigt, dass der gesperrte Commit von A scheitert und B anschließend als unverändert gilt. Vor der Sperre in Zeile 4502 `await _wait_until_recorded(socket, key)` einfügen.

**Mittel · Eine gescheiterte Löschaufzeichnung bleibt unsichtbar**  
Plan Z. 212–215 · `capture.py:225–239,305–316`

Am Code belegt. Löscht der Nutzer bei gesperrtem Repository ein Dashboard, fängt `_async_record_deletions` den Fehler intern ab. Die übrigen Dashboards sind unverändert. Der volle Lauf meldet damit keine Fehler und entfernt sogar einen vorhandenen Hinweis. Im temporären Repository scheiterte `mark_deleted` mit `FileLocked`, der alte Stand blieb an HEAD. Fehlgeschlagene Löschungen in dieselbe Fehlermenge aufnehmen und im Hinweis für gelöschte Dashboards auf den nächsten Abgleich verweisen.

Für die Dienstregistrierung und die Fehlerübersetzung sehe ich keine weitere Regression. Einen Live-Lauf mit Home Assistant habe ich nicht durchgeführt.

Der Plan ist nach Korrekturen umsetzbar.

ENDE DES REVIEWS