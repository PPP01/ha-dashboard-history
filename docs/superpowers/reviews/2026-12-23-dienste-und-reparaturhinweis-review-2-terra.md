# Review zu Dashboard History v0.12.0

Geprüft wurde `faa1652..b6e5579`. Die Fundstellen im Python-Code und in den Panel-Dateien beziehen sich auf `custom_components/dashboard_history/` im Release-Tag. Für die Ablaufprüfungen liefen die Originalfunktionen in einer separaten Kopie mit simulierten Home-Assistant-Schnittstellen und einem vereinfachten Store im Arbeitsspeicher. Die Tests protokollierten die Aufrufe der Issue Registry.

## Hoch · Bei einem Lesefehler kann ein Restore den ungesicherten Stand überschreiben

**Fundstelle** — `snapshot.py:77–89,111–113,264–270`, `operations.py:287–294,920–925,960–965,980–983`, `README.md:20`.

**Beschreibung** — Bei einem Fehler in `async_load` lässt die Sammelabfrage das Dashboard aus. Für `restore_state` sieht das genauso aus wie ein noch nie gespeichertes Dashboard. Die Vorschau vergleicht mit einer leeren Konfiguration. Die Sicherung vor dem Überschreiben erhält `None` und meldet keinen Fehlbetrag. Damit entfällt der Schutz aus Entscheidung 23 der Spec. Dieser Pfad bestand schon vor v0.12.0.

**Folge** — Die Historie enthält A, das Dashboard inzwischen B. Beim bestätigten Restore von C schlägt das Lesen von B vorübergehend fehl. Gelingt anschließend das Speichern, ersetzt C den Stand B auch ohne `override_unrecorded_state`. Der Dienst meldet `applied: true`. B lässt sich aus der Historie nicht wiederherstellen.

**Beleg** — Über den registrierten Dienst mit simuliertem `OSError` beim Laden und erfolgreichem Speichern nachgestellt. Der Dienst schrieb das Ziel, im Speicher blieb A als einziger vorheriger Stand. Ob eine konkrete Lovelace-Version nach dem jeweiligen Lesefehler noch schreiben kann, ist offen. Der Datenverlust ist an diese Bedingung geknüpft.

**Kleinste Korrektur** — Beim Lesen des Ziel-Dashboards für eine Wiederherstellung nur `ConfigNotFound` als fehlenden Stand behandeln. Andere Ladefehler vor der Vorschau und vor dem Schreiben als Fehler zurückgeben. Die bestehende Diensthülle kann diesen Fehler übersetzen.

## Mittel · Ein laufender Abgleich schreibt nach dem Entladen weiter

**Fundstelle** — `capture.py:127–159,179–184,244–256,285–303`, `__init__.py:274–289`, `store.py:1291–1325`.

**Beschreibung** — Sobald der verzögerte Abgleich läuft, ist `_pending` bereits leer. `async_stop` entfernt die Listener und storniert einen ausstehenden Timer. Der laufende Abgleich und die per `hass.async_create_task` gestarteten Speicherungen können weiterlaufen. Die gemeinsame Store-Sperre serialisiert einzelne Schreibzugriffe. Sie ordnet die zuvor gelesenen Stände verschiedener Recorder zeitlich nicht ein.

**Folge** — Ein Abgleich liest mehrere Dashboards und wartet beim ersten auf den Executor. Währenddessen wird die Integration entfernt. Schlägt das Schreiben anschließend fehl, legt der alte Recorder den gerade entfernten Reparaturhinweis erneut an. Nach einem Neuladen kann er auch einen inzwischen aufgezeichneten neuen Stand durch einen älteren an der Spitze der Historie ablösen. Das Live-Dashboard bleibt dabei unverändert. Das Rennen beim Schreiben bestand schon zuvor, die Wirkung auf Reparaturen ist neu.

**Beleg** — Beide Abläufe mit einer gezielten Pause beim ersten Dashboard nachgestellt. Nach dem Entfernen folgte auf das Löschen des Hinweises erneut ein Aufruf von `async_create_issue`. Im zweiten Lauf hielt der neue Recorder für das letzte Dashboard zuerst den neuen Stand fest. Nach Freigabe des alten Abgleichs war dessen älterer Stand wieder der neueste.

**Kleinste Korrektur** — Beim Stoppen den Recorder als beendet markieren, weitere Aufträge abweisen und schon angenommene Aufzeichnungen vor Abschluss des Entladens auslaufen lassen. Dabei auch wartende Speicherungen berücksichtigen. Erst danach darf ein neuer Recorder übernehmen oder die Entfernung den Hinweis endgültig löschen.

## Mittel · Ein unvollständiger Abgleich löscht eine berechtigte Warnung

**Fundstelle** — `snapshot.py:77–89,92–108`, `capture.py:221–222,244–256,285–292`.

**Beschreibung** — Der volle Abgleich ersetzt wie im Plan vorgesehen die gesamte Fehlerliste. Seine Eingabe kann aber unvollständig sein. Schlägt das Laden eines einzelnen Dashboards fehl, bleibt dessen Schlüssel in `known`, fehlt jedoch in `configs`. Es gibt für dieses Dashboard weder einen Schreibversuch noch einen Eintrag in `failed`.

**Folge** — Das Speichern von B scheitert, die Historie enthält noch A und der Hinweis erscheint. Beim nächsten Abgleich kann Home Assistant dieses Dashboard nicht laden. Alle übrigen Schreibvorgänge gelingen. Der Hinweis verschwindet, obwohl B weiterhin fehlt. Ein späterer erfolgreicher Lesezugriff allein holt B nicht nach.

**Beleg** — Mit einem Schreibfehler und anschließend einem Ladefehler für dasselbe Dashboard nachgestellt. Die Registry erhielt zuerst den Namen und dann den Löschaufruf. Der gespeicherte Stand blieb A.

**Kleinste Korrektur** — Beim vollständigen Abgleich die bisherigen Fehler nur für erfolgreich geprüfte oder nachweislich entfallene Dashboards entfernen. Ladefehler getrennt von `ConfigNotFound` weiterreichen, damit der Recorder die betroffenen Namen behalten kann.

## Mittel · Eine gescheiterte Löschaufzeichnung bleibt ohne Hinweis

**Fundstelle** — `capture.py:236–256,353–372`, `store.py:1344–1377`, `CHANGELOG.md:28–35`.

**Beschreibung** — Scheitert `mark_deleted`, protokolliert der Recorder den Fehler und fährt fort. In die neue Fehlerliste gelangen nur Fehler aus `_write_one`. Die Spec verlangt für ein gelöschtes Dashboard einen eigenen Eintrag im Verlauf.

**Folge** — Ein Nutzer löscht ein aufgezeichnetes Dashboard, während das Repository schreibgeschützt ist. Die übrigen Dashboards sind unverändert. Unter Reparaturen erscheint kein Hinweis auf den fehlenden Löschvermerk. Wird dieselbe URL vor dem nächsten erfolgreichen Abgleich wiederverwendet, fehlt die Trennung zwischen altem und neuem Dashboard dauerhaft.

**Beleg** — Den fehlenden Hinweis mit einem Fehler in `mark_deleted` nachgestellt. Der Schlüssel blieb im simulierten HEAD und der Recorder rief `async_delete_issue` auf. Die Folge bei Wiederverwendung ergibt sich aus dem Vergleich mit HEAD in `capture.py:374–392` und `store.py:1303–1325`.

**Kleinste Korrektur** — Fehlgeschlagene Löschungen aus `_async_record_deletions` an die Fehlerliste des Abgleichs weitergeben. Für diesen Fall im Hinweis zum erneuten Abgleich nach Behebung der Ursache anleiten. Ein gelöschtes Dashboard kann der Nutzer nicht erneut speichern.

## Niedrig · Der Reparaturtext verweist bei der ersten Aufnahme auf einen unerreichbaren Knopf

**Fundstelle** — `strings.json:30`, `translations/en.json:30`, `operations.py:418–424,605–610`, `panel.js:4005`, `panel/simple.js:268`.

**Beschreibung und Folge** — Scheitert die allererste Aufnahme, etwa wegen eines unbrauchbaren Historienverzeichnisses beim Start, empfiehlt der Hinweis „Record it now“. Ohne erste Revision fehlt das Dashboard in der aus der Historie aufgebauten Liste. Auch `unrecorded` setzt mindestens eine Verlaufszeile voraus. Der Nutzer kann die genannte Schaltfläche daher selbst nach Reparatur des Verzeichnisses nicht finden.

**Beleg** — Am Code bis zur Anzeige in beiden Panel-Modi verfolgt. `store.py:3435–3441,3620–3626` liefert ohne Repository oder HEAD eine leere Übersicht.

**Kleinste Korrektur** — In beiden Textdateien die Schaltfläche nur für bereits im Panel sichtbare Dashboards mit diesem Angebot empfehlen. Für die erste Aufnahme das erneute Speichern oder Neuladen nennen.

## Urteil

**Korrektur im nächsten regulären Release.** Die neuen Fehler bei den Reparaturhinweisen sind reproduzierbar. Den älteren Restore-Pfad würde ich wegen des möglichen Datenverlusts zuerst korrigieren. Für einen durch v0.12.0 neu eingeführten Verlust von Live-Daten habe ich keinen Beleg.

Nicht geprüft wurden das Verhalten in einer laufenden Home-Assistant-Instanz, die Installation ab 2025.7.0, die Ausführung der YAML-Beispiele einschließlich `continue_on_error`, die Oberfläche im Browser und echte Dulwich-Schreibfehler. Die vollständige Testsuite und Containerprüfungen liefen nicht.

ENDE DES REVIEWS