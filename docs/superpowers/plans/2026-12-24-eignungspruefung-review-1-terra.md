# Unabhängiges Review: Eignungsprüfung

Bezug: HEAD `84f44e3ad2c5c608c8914185009ec9c269a83c41`; Spec und Plan als uncommittete Dateien. `CLAUDE.md` ist ebenfalls lokal geändert; geprüft wurde die Arbeitsbaumfassung. Dies ist ein Entwurfsreview, keine Begutachtung einer Umsetzung.

## Kritisch

Kein belegter kritischer Befund.

## Hoch

### 1. Versprochener Schutz vor Überschreiben ist nicht atomar

**Fundstelle:** Spec Zeilen 127–135; Plan Task 3, Schritt 3, Zeilen 441–445; `snapshot.py` Zeilen 111–113, 257–270.

**Beschreibung:** Nach dem zweiten Lesen folgt zwar unmittelbar der Aufruf von `async_save_config`, dieser ruft aber `await dashboard.async_save(config)` auf. Der Plan belegt weder, dass Home Assistant zwischen Prüfung und tatsächlicher Übernahme keine andere Speicherung ausführen kann, noch dass die gelesenen Konfigurationen unabhängige Kopien sind. Ein `await` im Speicherpfad kann die vermeintlich geschlossene Lücke wieder öffnen; bei gemeinsam genutzten veränderlichen Objekten kann auch der Gleichheitsvergleich Veränderungen übersehen. Das ist ein Risiko, keine nachgewiesene Race Condition im Home-Assistant-Code.

**Konsequenz:** Die in der Spec zugesagte Verweigerung bei zwischenzeitlicher Änderung und das Ziel, fremde Bearbeitungen nicht zu überschreiben, sind nicht ausreichend abgesichert.

**Vorschlag:** Eigentums- und Nebenläufigkeitsverhalten der unterstützten HA-Versionen prüfen; eine tatsächlich atomare bedingte Speicherung verwenden, falls vorhanden. Andernfalls die Garantie und die verbleibende Race Condition ausdrücklich einschränken und mit gezielt pausiertem Save sowie unabhängigen Kopien testen.

### 2. Einzeln beheben kollidiert mit globaler Eindeutigkeit

**Fundstelle:** Spec Zeilen 65, 76 und 121–125; Plan Task 1 Zeilen 180–184 und 291–295, Task 3 Zeile 443, Task 5 Zeilen 572–574.

**Beschreibung:** Bei drei Ansichten mit `path: x` werden die zweite und dritte gemeldet. Die Einzelaktion für nur eine davon lässt weiterhin zwei `x` zurück. Einerseits muss laut Spec jeder Pfad nach der Korrektur genau einmal vorkommen; andererseits soll sich jeder Hinweis einzeln beheben lassen. Die Tests prüfen nur neue Kollisionen, nicht eine verbleibende alte Dopplung. Auch die Auswahl einzelner Häkchen hat denselben Konflikt.

**Konsequenz:** Entweder werden angebotene Einzelkorrekturen unerklärlich verweigert oder das globale Gültigkeitsversprechen wird verletzt. Implementierende müssen eine Produktentscheidung erraten.

**Vorschlag:** Explizit festlegen, ob nur geänderte Pfade eindeutig sein müssen oder alle Duplikate einer Gruppe gemeinsam behoben werden. Vorschau, Auswahl und Fehlertext daran ausrichten und drei gleiche Pfade sowie Teilselektion testen.

### 3. Prüfung erfasst nicht alle laut Spec geforderten Dashboards

**Fundstelle:** Spec Zeilen 80–85 und 117; Plan Task 2, Schritte 4–5, Zeilen 363–367; `snapshot.py` Zeilen 71–88; `capture.py` Zeilen 230–236.

**Beschreibung:** Die Spec verlangt Prüfung unabhängig vom Aufzeichnungserfolg und nennt YAML sowie unzulässige Schlüssel als nicht aufgezeichnet. Der Plan prüft Hinweise ausdrücklich nur bei Status `ok` und zulässigem Schlüssel; YAML wird schon als eigener Status behandelt. Damit werden unsichere Schlüssel selbst bei lesbarer Konfiguration und nach naheliegender Lesart YAML-Konfigurationen nicht auf fehlende oder doppelte Pfade geprüft. Die bestehende Aufzeichnung filtert diese tatsächlich heraus; daraus folgt aber nicht, dass die Prüfung sie herausfiltern darf.

**Konsequenz:** Die Übersicht und Reparaturen können Fehler verschweigen, obwohl die Spec den aktuellen HA-Stand unabhängig von der Aufzeichnung prüfen will. Bei YAML ist die automatische Korrektur zusätzlich nicht schreibbar.

**Vorschlag:** Lesbarkeit, Aufzeichenbarkeit und Schreibbarkeit als getrennte Eigenschaften modellieren. Hinweise auch bei lesbaren nicht aufzeichenbaren Dashboards ermitteln und Fix für nicht schreibbare Fälle ausdrücklich sperren; alternativ die Spec bewusst einschränken. Tests für YAML und unsicheren Schlüssel ergänzen.

### 4. Teilfehler und Ausnahmen verletzen die zugesagte Fortsetzung

**Fundstelle:** Spec Zeile 135; Plan Task 3, Schritt 3, Zeilen 443–447; `snapshot.py` Zeilen 77–88 und 257–270; `websocket_api.py` Zeilen 47–53.

**Beschreibung:** Der Plan fängt pro Dashboard nur `HomeAssistantError` und in der Vorschau `ValueError` ab. `dashboard.async_save`, Serialisierung, Executor, Aufzeichnung oder Monitor können auch andere Ausnahmen auslösen. Außerdem wird nach allen Schreibvorgängen `async_check()` aufgerufen, ohne einen Fehlerschutz für dessen Antwort festzulegen. Ein Fehler dort kann nach erfolgreichen Writes die gesamte WS-Anfrage in einen Fehler verwandeln.

**Konsequenz:** Weitere Dashboards werden möglicherweise nicht bearbeitet; bereits erfolgte Änderungen werden dem Aufrufer nicht als solche mitgeteilt. Wiederholen kann einen anderen Stand betreffen.

**Vorschlag:** Jede Dashboard-Operation mit geeigneter Fehlergrenze abschließen, erfolgreiche Writes festhalten und Fehler der abschließenden Prüfung separat melden. Tests für unerwarteten Save-Fehler, fehlgeschlagene Aufzeichnung und fehlgeschlagene Nachprüfung nach einem erfolgreichen Write ergänzen.

### 5. Ausblenden und Prüfen sind nicht konsistent synchronisiert

**Fundstelle:** Plan Task 2, Schritt 5, Zeilen 365–372; Spec Zeilen 141–151.

**Beschreibung:** Nur `async_check` läuft ausdrücklich vollständig unter dem Lock. `async_hide` lädt und speichert dieselben Daten, ohne dass derselbe Lock dafür vorgeschrieben ist. Es ist auch nicht spezifiziert, wie Ausblenden plus anschließende Prüfung gegen parallel eintreffende Prüfungen und andere Admin-Aufrufe atomar zusammenspielen.

**Konsequenz:** Abhängig von der Implementierung können Listen oder Zählstände überschrieben werden; ein neu eingeblendetes Dashboard kann als neuer Hinweis behandelt oder ein verstecktes noch gemeldet werden. Das ist eine konkrete Entwurfslücke, kein Nachweis eines vorhandenen Bugs.

**Vorschlag:** Alle Lese-/Änderungs-/Speichervorgänge desselben Monitorzustands unter demselben Lock serialisieren; intern eine nicht erneut lockende Prüffunktion vorsehen. Gleichzeitiges Hide/Show und Save mit kontrollierten Events testen.

## Mittel

### 6. Fehlerhafte oder partielle Erhebung kann als vollständiges Ergebnis erscheinen

**Fundstelle:** Plan Task 2 Zeilen 328–339, 363–369; Task 4 Zeilen 535–540; `snapshot.py` Zeilen 84–88.

**Beschreibung:** Bei `failed` bleibt die alte Zahl für den Reparatureintrag erhalten, aber die Antwort enthält kein Fehlerfeld pro Dashboard und kann `checked: true` tragen. Für einen ersten Fehlschlag existiert keine alte Zahl. Die UI kann dann „Nothing to fix. Every view has a URL path of its own.“ ausgeben, obwohl ein Dashboard nicht lesbar war. Der Test in Task 1 Zeilen 230–234 belegt nur das Behalten einer bereits bekannten Zahl.

**Konsequenz:** Die Oberfläche behauptet eine erfolgreiche vollständige Prüfung ohne Beleg; bei teilweise fehlgeschlagenem Survey sind sichtbare Zahlen und Reparatureintrag nicht notwendig konsistent.

**Vorschlag:** Vollständigkeit bzw. fehlgeschlagene Dashboard-Schlüssel gesondert ausweisen und den Alles-gut-Text nur bei vollständiger Prüfung zeigen. Erstfehler, Folgefehler und Wiederherstellung testen.

### 7. Startfenster für Save-Ereignisse bleibt offen

**Fundstelle:** Spec Zeilen 80–82; Plan Task 2 Schritte 5–6, Zeilen 370–375; `__init__.py` Zeilen 159–165; `capture.py` Zeilen 85–119.

**Beschreibung:** Der Monitor abonniert Ereignisse erst nach dem Öffnungslauf. Während eines lang laufenden Öffnungslaufs erfolgen weder Monitorprüfung noch Monitor-Event-Erfassung. Die anschließende Gesamtprüfung holt den dann sichtbaren Stand zwar normalerweise nach; schlägt das erste `async_start` oder sein Survey fehl, ist kein späterer Wiederholungsversuch bis zum nächsten Ereignis festgelegt.

**Konsequenz:** Neue Hinweise können nach transientem Startfehler unbestimmt lange fehlen, obwohl die Integration weiterläuft.

**Vorschlag:** Ereignisabos früh und nicht blockierend anlegen und die erste Prüfung weiterhin im Hintergrund ausführen; Wiederholungsstrategie bei fehlgeschlagenem Start definieren und testen.

### 8. Warnungen und Tests belegen die Tabelle der Folgekosten nur teilweise

**Fundstelle:** Spec Zeilen 41–51 und 190; Plan Task 1 Tests Zeilen 241–283, Task 3 Zeile 428, Task 5 Zeilen 561 und 576; `analyze/removed.py` Zeilen 29–54.

**Beschreibung:** `test_put_back_offers_the_view_as_it_was_before_the_path` prüft nur den Typ `view`, weder Identität noch tatsächliches Einsetzen einer zweiten Kopie. Der Duplikat-Test prüft ausschließlich die Blockade vor der Korrektur; das in der Tabelle genannte fälschliche Angebot von Karten fehlt. Für eine Einzelansicht mit nachträglich hinzugefügter zweiter Ansicht fehlt der Fall ebenfalls. Der Test für spätere Änderungen prüft nur `blocked`, nicht die korrekte Rücknahme per `restore.apply_undo`.

**Konsequenz:** Die Tests können grün bleiben, obwohl die Erklärung im Dialog oder die Aussagen über Put back und ältere Rücknahmen falsch geworden sind.

**Vorschlag:** Tabellenzeilen einzeln mit konkreten Ergebnissen, Identitäten und tatsächlicher Anwendung prüfen, einschließlich Duplikatfall, späterer zweiter Ansicht und korrektem Ergebnis nach einer Verschiebung.

### 9. `costs_undo` und Put-back-Warnung sind semantisch unzureichend festgelegt

**Fundstelle:** Spec Zeilen 45–51 und 125; Plan Task 1 Zeilen 88, 252–259 und 279–283, Task 3 Zeilen 412–415, Task 5 Zeile 576.

**Beschreibung:** `costs_undo` wird bei doppelten Pfaden als `False` erwartet, weil Undo vorher bereits blockiert; nach der Korrektur sind aber ältere Änderungen laut Spec weiterhin blockiert. Der Feldname und „warns only where undo is lost“ lassen offen, ob neue Kosten oder die tatsächliche Verfügbarkeit historischer Rücknahmen gemeint sind. Gleichzeitig behauptet der immer angezeigte Put-back-Text, das Einsetzen einer als fehlend gemeldeten Ansicht erzeuge eine zweite Kopie, obwohl die Spec beim Duplikatfall konkret von falsch angebotenen Karten spricht.

**Konsequenz:** Nutzende können das Risiko älterer Stände missverstehen; Implementierende müssen den Geltungsbereich der Aussagen selbst bestimmen.

**Vorschlag:** Neue Verschlechterung und historische Einschränkung getrennt benennen; Warnung pro Regel und Fall durch die in Finding 8 ergänzten Verhaltenstests absichern.

### 10. Unvollständige Tests und Eingabedefinitionen für echte Konfigurationen

**Fundstelle:** Spec Zeilen 63–76 und 184–189; Plan Task 1 Zeilen 126–168 und 291–295.

**Beschreibung:** Getestet werden nur fehlender und leerer String als Pfad; `path: null`, numerische, boolesche, Listen- oder Objektwerte und `views` mit anderem Typ als Liste oder null fehlen. Die Spec definiert für nicht-stringartige Pfade und Titel kein Verhalten; ein Set vorhandener Pfade kann bei Liste/Dict scheitern. Ungetestet sind ferner mehrfach vorhandene Reservierungen (`home`, `home-2`, `home-3`), ungewöhnliche Unicode-Schreibweisen und vorhandene rein numerische Pfade. Solche Werte können z. B. aus handbearbeitetem YAML oder Custom-Integrationen stammen; ihre Häufigkeit auf gültigen HA-Installationen ist nicht belegt.

**Konsequenz:** Ein einzelner ungewöhnlicher Eintrag kann je nach Implementierung die gesamte Prüfung abbrechen oder Vorschläge/Links falsch machen.

**Vorschlag:** Typvertrag und Fehlerpolitik für fremde Konfigurationen festlegen und parametrisierte Robustheitstests ergänzen; insbesondere vorhandene numerische Pfade und Unicode-Normalisierung prüfen.

### 11. Test „one fix is one save“ misst keine Saves

**Fundstelle:** Plan Task 3 Zeilen 431–432; `capture.py` Zeilen 179–207 und 247 ff.; `operations.py` Zeilen 264–268.

**Beschreibung:** Der Test zählt einen zusätzlichen History-Eintrag, nicht die Aufrufe von `dashboard.async_save`. Der Recorder verarbeitet Ereignisse asynchron und identische Stände müssen keinen zusätzlichen Eintrag erzeugen. Zwei Saves können deshalb denselben beobachteten Verlauf ergeben; asynchrone Erfassung kann den Test auch zeitabhängig machen.

**Konsequenz:** Die Spec-Forderung genau eines Speichervorgangs pro Dashboard wird nicht belegt.

**Vorschlag:** Save-Aufrufe am Dashboard-Injektionspunkt zählen und separat mit geeigneter Wartebedingung die resultierende Historie prüfen.

### 12. Fehlende Tests für Schutz vor Datenverlust und Berechtigungen

**Fundstelle:** Spec Zeilen 129–135 und 194; Plan Task 3 Zeilen 425–437, 441–446; `services.py` Zeilen 50–60, 84–92; `websocket_api.py` Zeilen 39–53; `tests/integration/run_checks.py` Zeile 3957.

**Beschreibung:** Vorgesehen sind weder ein Test für gescheiterte `_keep_the_live_state`-Aufzeichnung noch ein gezielt zwischen erstem und zweitem Vergleich veränderter Stand. Der Berechtigungstest ergänzt nur `checkup` und `fix_paths`, nicht `hide_hints`; die Admin-Dienste werden ebenfalls nicht ausdrücklich als Nicht-Admin getestet. Die genannten Wrapper existieren und setzen Admin-Prüfung grundsätzlich um; ihr Einsatz für jede neue Tür muss aber getestet werden.

**Konsequenz:** Zentrale Schutzversprechen könnten unbemerkt fehlen, obwohl alle vorgesehenen Tests grün sind.

**Vorschlag:** Aufzeichnungsfehler injizieren, Änderung während der Aufzeichnung deterministisch auslösen und alle drei WS-Kommandos sowie beide Dienste mit einem Nicht-Admin prüfen.

### 13. Der Panel-Ablauf wartet zu spät auf das Recorder-Ereignis

**Fundstelle:** Plan Task 5, Schritt 3, Zeile 572; `panel.js` Zeilen 1098–1107, 2152 und 2437.

**Beschreibung:** Der Plan ordnet Bestätigung, danach `_recorded()` und Reload an. `_recorded()` installiert den Listener erst beim Aufruf; vorhandene Schreibabläufe legen das Promise vor dem Schreibaufruf an. Bei mehreren Dashboards löst zudem schon das erste Ereignis das eine Promise aus.

**Konsequenz:** Ein bereits eingetroffenes Ereignis geht verloren und verursacht den Timeout; bei Sammelkorrektur kann der Reload vor Abschluss aller Aufzeichnungen erfolgen.

**Vorschlag:** Vor dem Bestätigungsaufruf abonnieren und für Sammelaktionen eine geeignete dashboardbezogene Abschlussbedingung mit Timeout definieren; frühe und verzögerte Ereignisse testen.

### 14. Performance-Annahme misst nicht den geplanten Ablauf

**Fundstelle:** Spec Zeile 24; Plan Zeilen 27–29 und Task 2 Zeilen 363–370; `snapshot.py` Zeilen 61–88, 111–113.

**Beschreibung:** Die 11 ms beziehen sich auf lokale Regelberechnung, nicht auf `async_survey`, alle HA-Ladevorgänge, Sperrzeiten, Store-Speicherung und Issue-Aktualisierung. Der Plan prüft nach jedem Speichern alle Dashboards und zusätzlich bei Übersicht sowie jedem Fix-Abschluss; `async_get_config` lädt selbst alle Konfigurationen. Wiederholte Reads je Dashboard können bei Sammelkorrektur quadratisch viele Ladevorgänge verursachen.

**Konsequenz:** Latenz und Last sind für größere Installationen nicht durch die zitierte Messung gedeckt; konkurrierende Panel-Aufrufe warten auf denselben Lock.

**Vorschlag:** Gesamten HA-Pfad einschließlich IO, Event-Bursts und Sammelkorrektur messen; Einzeldashboard-Lesen und Entprellung bzw. Bündelung vorsehen. Zeitintensive CPU-Arbeit in Executor ausführen (`CLAUDE.md` Zeile 34).

### 15. Plan setzt nicht verfügbare Außenbedingungen voraus

**Fundstelle:** Plan Zeile 3, Task 5 Zeile 581, Task 6 Zeile 606; Spec Zeilen 194–198.

**Beschreibung:** Der Plan verlangt zwei namentlich genannte Superpowers-Subskills sowie `browser-kontrolle`, beschreibt aber deren Inhalt oder Fundort nicht. Die Liste der verfügbaren Skills dieses Reviews enthält diese Namen nicht; ob sie später anderswo verfügbar sind, ist offen. Die Messung „echte Dashboards des Autors“ ist ausdrücklich nur möglich, sofern erreichbar, ohne Ersatzverfahren oder Abschlusskriterium. Dies widerspricht der Vorgabe, dass der Plan aus Repository, Spec und Plan allein umsetzbar sein soll.

**Konsequenz:** Ausführende müssen Ablauf und Akzeptanzkriterien erraten oder bleiben an nicht verfügbaren Hilfsmitteln hängen.

**Vorschlag:** Nötige Browser- und Umsetzungsschritte im Plan selbst beschreiben, konkrete Voraussetzungen und reproduzierbare Ersatzdaten/Messverfahren angeben; nicht verfügbare Skills optional machen.

## Niedrig

### 16. Dokumentationsauftrag wird bewusst nicht vollständig erfüllt

**Fundstelle:** Spec Zeilen 61 und 200–202; Plan Task 6 Zeilen 594–603; `CLAUDE.md` Zeilen 33 und 54.

**Beschreibung:** Die Spec verlangt die Ergänzung der Liste in `CLAUDE.md`; der Plan verbietet die Änderung wegen bestehender uncommitteter Arbeit und verschiebt sie in den Abschlussbericht. Der Schutz fremder Änderungen ist richtig, aber das ist eine offene Abweichung von der Spec. Die Änderung der Zahl „seven“ ist außerdem nur sinnvoll, wenn der übrige lokale Text und seine Zählweise dazu passen.

**Konsequenz:** Der abgeschlossene Plan ließe die geforderte Dokumentation unvollständig.

**Vorschlag:** Abweichung explizit als offene Voraussetzung dokumentieren und eine konfliktfreie spätere Ergänzung mit dem Autor vereinbaren; den vorhandenen Arbeitsbaum nicht überschreiben.

### 17. Fehlende Abdeckung von Lebenszyklus und Persistenz

**Fundstelle:** Spec Zeilen 141–151 und 194; Plan Task 2 Zeilen 365–381 und Task 6 Zeile 605.

**Beschreibung:** Der Plan beschreibt Löschung von Hide-Einträgen bei verschwundenen Dashboards, Erhalt bei nicht verfügbarer Gesamtliste, getrennte Hide-Arten und Entfernen des Stores. Die vorgesehenen Tests belegen diese Fälle nicht. Der manuelle Neustart prüft nur ein ignoriertes Issue; eine persistierte Trennung und Löschbereinigung werden nicht geprüft.

**Konsequenz:** Veraltete oder verlorene Einstellungen und falsch zurückkehrende Issues können unbemerkt bleiben.

**Vorschlag:** Automatisierte Tests für Neustart, Löschen, Survey `None`, Entfernen der Integration und getrenntes Ausblenden von Info und Hinweisen ergänzen.

### 18. UI-Anforderung zur Auswahl ist uneindeutig

**Fundstelle:** Spec Zeile 125; Plan Task 5 Zeile 573.

**Beschreibung:** Die Spec spricht beim Sammelknopf von einem Häkchen je Dashboard, der Plan von einem Häkchen je Ansicht bei mehreren Ansichten. Ein Dashboard mit genau einem Hinweis kann danach nicht zwingend abgewählt werden, obwohl es Teil einer Sammelvorschau ist.

**Konsequenz:** Sammelkorrekturen lassen sich möglicherweise nicht wie gefordert pro Dashboard begrenzen.

**Vorschlag:** Dashboard-Auswahl auch bei nur einem Hinweis definieren und einen UI-Test für mehrere Dashboards mit je einer Ansicht ergänzen.

## Abgleich und Prüfungsumfang

Die genannten Einhängepunkte existieren: `_lovelace_dashboards` und `async_get_config` in `snapshot.py` Zeilen 50 und 111, `_preview` und `_keep_the_live_state` in `operations.py` Zeilen 59 und 252, der Hintergrund-Öffnungslauf in `__init__.py` Zeilen 119 und 129, der Admin-Wrapper `_command` in `websocket_api.py` Zeilen 34–53, `_served` und Admin-Registrierung in `services.py` Zeilen 38 und 84–96. `_preview` liefert ein Tupel aus Diff, Erklärung und altem YAML-Text, nicht nur den Diff; `_keep_the_live_state` erwartet diesen Text als viertes Argument. `panel.py` Zeilen 60–65 berücksichtigt neue JS-Dateien bereits automatisch beim Fingerabdruck; die Liste in `tests/test_panel_assets.py` Zeilen 20–35 muss wie geplant ergänzt werden. Der Plan benennt diese vorhandenen Helfer grundsätzlich zutreffend. Eine vollständige Verifikation jeder über den Plan verteilten Tatsachenbehauptung und sämtlicher unterstützter HA-Versionen war anhand des Repository-Codes allein nicht möglich.

Zu den harten Regeln: Ein ausdrücklicher Entwurf zum Umgehen von Admin-Rechten, zur Änderung des Undo-Kerns, zum Shell-Aufruf von Git oder zum Abfangen von HA-internen Befehlen ist nicht erkennbar. Die Vorschau- und Executor-Anforderungen werden grundsätzlich benannt; ihre praktische Absicherung ist in den Findings 1, 12 und 14 behandelt. Die von Entscheidung 4/15 geforderte eindeutige Rücknahme wird nicht bewusst verändert. Über die Kompatibilität der neuen automatischen Pfadänderung mit allen HA-Versionen lässt sich ohne deren Quelltext und Laufzeittest kein abschließendes Urteil ableiten.

Ausgeführt: `git status --short`, `git rev-parse HEAD`, Datei- und Textsuche sowie lesende Shell-Kommandos; die Review-Datei wurde neu angelegt. Kein Test, kein Container, keine Umsetzung und keine Simulation wurden ausgeführt. Die im Plan behaupteten 39 bestandenen Tests und Messungen sind Angaben des Plans, nicht von mir bestätigt. Gelesen: vollständige Spec und Plan, `CLAUDE.md`, `docs/limitations.md`, Haupt-Spec und die angeforderten Code- und Testdateien; gezielt ausgewertete Stellen sind oben genannt. Keine bestehende Repository-Datei wurde von mir geändert.

**Urteil: umsetzbar nach Korrekturen.** Insbesondere müssen Schreibkonkurrenz, Umfang der Prüfung, Teilfehler und die widersprüchliche Einzelkorrektur vor Umsetzung entschieden und die sicherheitsrelevanten Tests ergänzt werden.
ENDE DES REVIEWS