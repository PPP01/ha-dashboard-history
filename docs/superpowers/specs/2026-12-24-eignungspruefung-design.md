# Eignungsprüfung der Dashboards

Stand: 2026-12-24, Entwurf, mit dem Nutzer Frage für Frage abgestimmt, einmal gegen den Code gegengelesen, vom Nutzer freigegeben am 2026-12-24. Baut auf den Entscheidungen 4, 7, 15 und 16 der Haupt-Spec (`2026-08-30-dashboard-history-design.md`) und auf `docs/limitations.md` auf.

Mit *(Festlegung)* markierte Punkte hat der Verfasser entschieden, nicht der Nutzer.

## Ausgangslage

Undo und Put back erkennen eine Ansicht an ihrem URL-Pfad. Fehlt er, bleibt nur die Position, und verschiebt sich diese, verweigern beide. Tragen zwei Ansichten denselben Pfad, verweigern sie ebenfalls. Beides kann der Nutzer beheben, erfährt davon aber heute erst, wenn eine Rücknahme scheitert – also zu spät.

Gemessen am 2026-12-24 an der Installation des Autors (19 Dashboards, 104 Ansichten, 185 Sections, 1104 Karten; nur Karten direkt in Ansichten und Sections, keine verschachtelten):

| Kandidat | Häufigkeit | Entscheidung |
|---|---|---|
| Ansicht ohne URL-Pfad | 8 von 104, davon 5 in Dashboards mit mehreren Ansichten | **Regel 1** |
| Zwei Ansichten mit demselben Pfad | 0 | **Regel 2** – selten, aber eindeutig und behebbar |
| Gleich eingestellte Sections in einer Ansicht | 157 von 185 | keine Regel: träfe fast jede Section |
| Karten ohne Erkennungsmerkmal | 71 von 1104 | keine Regel: kaum änderbar, Undo arbeitet dort exakt |
| Byte-gleiche Karten | 74 von 1104 | keine Regel: dem Aufbau nach Absicht, etwa gleiche Vorlagen je Server |
| Nicht aufgezeichnetes Dashboard | 0 von 19 angelegten | **Info**, kein Hinweis |

Sechs der acht Ansichten ohne Pfad heißen »Home«. Das ist kein Zufall: Home Assistants Vorlage für ein leeres Dashboard ist `{views: [{title: "Home"}]}`, also eine Ansicht ohne Pfad (Frontend von 2026.11.0). Jedes neue Dashboard, das so beginnt, hat das Problem von Anfang an.

**Laufzeit:** Alle sechs Kandidaten zusammen, einschließlich eines Fingerabdrucks jeder Karte, brauchten auf der Entwicklungsmaschine rund 11 ms für alle 19 Dashboards und gut 3 ms für das größte (256 KB JSON). Die beiden gewählten Regeln sehen nur die Ansichtsliste an und liegen darunter.

## Ziel

Der Nutzer erfährt rechtzeitig, in welchen Dashboards Undo und Put back an Ansichten scheitern würden, versteht, was ihn das kostet, und behebt es mit wenigen Klicks: einzeln, alle auf einmal oder selbst im Editor.

## Nicht-Ziele

- **Keine Ampel und keine Note.** Bei zwei Regeln sagt eine Farbe nicht mehr als »2 Hinweise«, klänge aber nach einem Schaden an einem Dashboard, das einwandfrei funktioniert.
- **Keine Korrektur ohne Bestätigung**, auch nicht bei neuen Dashboards.
- **Keine Kennungen** in fremden Dashboards. Ein URL-Pfad ist eine normale Einstellung von Home Assistant, die auch der Editor setzt.
- **Der Undo-Kern bleibt unverändert** (siehe »Verworfene Wege«).
- **Keine Meldung über Links per Nummer** (etwa `/energie-2/0`). Sie zeigen nach einem Umsortieren auf die falsche Ansicht, berühren aber Undo und Put back nicht. Mögliche spätere Option.
- **Issues #16 und #45** bleiben eigene Vorhaben. An den dortigen Fällen kann der Nutzer durch Einstellungen nichts ändern.

## Was ein neuer Pfad kostet

Simuliert am 2026-12-24 gegen `plan_undo`, `apply_undo` und `find_removed`:

| Lage | Undo älterer Änderungen | Put back |
|---|---|---|
| Mehrere Ansichten, eine bekommt einen Pfad | verweigert, **auch für Änderungen an anderen Ansichten** | bietet die alte Ansicht an, das Einsetzen legt eine zweite Kopie an |
| Eine einzige Ansicht bekommt einen Pfad | weiterhin exakt; wird später eine zweite Ansicht angehängt, verweigert | wie oben |
| Doppelter Pfad wird aufgelöst | verweigert wie vorher, es geht nichts verloren | bot in der Simulation Karten der zweiten Ansicht an, obwohl sie nicht fehlen |

Änderungen **nach** der Korrektur sind besser geschützt: Sie blieben in der Simulation auch dann rücknehmbar, wenn danach eine Ansicht davor gelöscht oder eingefügt wurde. Ohne Pfad wurde das verweigert.

Die Korrektur selbst lässt sich bei mehreren Ansichten und bei doppelten Pfaden nicht per Undo zurücknehmen. Der Weg zurück ist das Zurücksetzen des ganzen Dashboards.

**Bestehende Links brechen durch einen ergänzten Pfad nicht:** Das Frontend wählt eine Ansicht, wenn der Adressteil ihrem Pfad *oder* ihrer Nummer entspricht (im Quelltext von 2026.11.0 gelesen). Bei doppelten Pfaden öffnet es die erste passende Ansicht. Deshalb behält diese ihren Pfad.

**Entscheidung des Nutzers:** Der Preis wird genannt und hingenommen. Wer ihn für ein Dashboard nicht zahlen will, blendet es aus.

## Entwurf

### 1. Die Regeln

Ein neues Modul ohne Home Assistant bekommt eine Dashboard-Konfiguration und liefert die Hinweise. Vorgeschlagener Name: `checkup.py` *(Festlegung)*. Es kommt in den `lint-imports`-Vertrag in `pyproject.toml` und in die Aufzählung der Home-Assistant-freien Module.

**Regel 1, `missing_path`:** Eine Ansicht hat keinen oder einen leeren `path`. Gemeldet wird auch die einzige Ansicht eines Dashboards, denn dann ist die Korrektur am billigsten.

**Regel 2, `duplicate_path`:** Eine Ansicht trägt einen Pfad, den eine frühere Ansicht desselben Dashboards schon hat. Gemeldet werden die zweite und jede weitere, nicht die erste.

Ein Hinweis trägt: Dashboard, Regel, Position der Ansicht in der Liste, Titel, heutigen Pfad, vorgeschlagenen Pfad. Einträge in `views`, die kein Dict sind, werden übersprungen, zählen aber bei der Position mit. Ein Dashboard ohne `views`, etwa eines mit `strategy`, hat keine Hinweise.

**Pfadvorschlag**, angelehnt an Home Assistants eigenen Editor:

- Aus dem Titel, klein geschrieben, Umlaute und Akzente umschrieben (ä → `ae`), alles andere als Buchstaben und Ziffern zu `-`, keine Bindestriche am Rand oder doppelt.
- Eine reine Zahl wird zu `view-<zahl>`, denn eine Zahl läse das Frontend auch als Position.
- Ohne brauchbaren Titel: `view-<position + 1>`.
- Ist der Pfad im Dashboard schon vergeben oder in derselben Korrektur schon vorgeschlagen, wird `-2`, `-3` … angehängt. Zwei Ansichten »Home« ergeben `home` und `home-2`.

**Gültig** ist ein Pfad, wenn er nur aus Buchstaben, Ziffern, `_` und `-` besteht, keine reine Zahl und nicht `hass-unused-entities` ist (diese Adresse belegt Home Assistant selbst) und im Dashboard nach der Korrektur genau einmal vorkommt. Das gilt für jeden **neu gesetzten** Pfad und wird vom Server geprüft, nicht nur vom Panel. Teilen sich drei Ansichten einen Pfad, lässt sich eine davon einzeln beheben; der Hinweis zur anderen bleibt dann stehen.

### 2. Wann geprüft wird

- **Beim Start** über alle Dashboards, im vorhandenen Hintergrund-Task nach dem Öffnungslauf. Der Start wartet nicht darauf.
- **Nach jedem Speichern** für das gespeicherte Dashboard. Damit sind neue Dashboards ab dem ersten Speichern erfasst.
- **Wenn ein Dashboard verschwindet**, damit sein Hinweis nicht stehen bleibt.
- **Beim Öffnen der Übersicht** im Panel, immer am heutigen Stand und nicht aus einem Zwischenspeicher.

Geprüft wird der Stand im Speicher von Home Assistant, unabhängig davon, ob die Aufzeichnung gelang. Fehler in der Prüfung werden geloggt und geschluckt. Sie dürfen weder Start noch Speichern noch Aufzeichnung stören.

### 3. Im Panel

Texte im Panel sind Englisch, wie der Rest der Oberfläche. Die folgenden sind Entwürfe, der Umsetzer darf sie glätten.

**Je Dashboard:** Hat das gewählte Dashboard Hinweise, steht über dem Verlauf eine Zeile mit der Zahl und einem Verweis auf die Übersicht. In der Seitenleiste bekommt es eine unauffällige Zahl. Beides entfällt bei ausgeblendeten Dashboards.

**Übersicht**, erreichbar aus der Seitenleiste, auch wenn es nichts zu tun gibt:

```
Dashboard check                              [Fix all (5)]

energie-2 · 1 hint                                  [Hide]
  "Home" (view 10) has no URL path
  If views are moved, added or deleted, changes to this
  dashboard can no longer be undone one by one.
  Suggested path: home            [Fix…]  [Open in editor]

Not recorded
  Overview has never been saved. Its history starts
  with your first edit.                             [Hide]

Hidden (1)                                            ▸
```

- **Open in editor** führt zu `/<dashboard>/<pfad oder nummer>?edit=1`, bei einem doppelten Pfad immer zur Nummer. Das Standard-Dashboard liegt unter `/lovelace`. Am 2026-12-24 im Testcontainer (2026.11.0) als Admin geprüft: Der Link öffnet die richtige Ansicht im Bearbeitungsmodus, auch per Nummer. Am selben Tag vom Nutzer auf seiner Installation (2026.12.3) mit `/energie-2/9?edit=1` bestätigt.
- **Hide** wirkt sofort und ohne Rückfrage, denn es ändert kein Dashboard und lässt sich unter »Hidden« zurücknehmen.
- Ohne Hinweise steht dort ein kurzer Satz, dass alles in Ordnung ist.

**Modus:** Übersicht, Zahl in der Seitenleiste und Zeile je Dashboard erscheinen im einfachen und im erweiterten Modus *(vom Nutzer entschieden)*. Der Reparatureintrag kennt den Modus nicht, denn der liegt im Browser, und schickt jeden ins Panel. Dort muss die Übersicht dann auch zu finden sein.

**Nicht aufgezeichnete Dashboards** erscheinen als Info mit Grund: YAML-Modus, nie gespeichert, unzulässiger Schlüssel. Sie zählen nicht als Hinweis und erscheinen nicht unter »Reparaturen«. Auf fehlende oder doppelte Pfade werden sie nicht geprüft *(Festlegung)*: Ohne Aufzeichnung gibt es dort weder Undo noch Put back. Ein Dashboard, das sich nicht laden ließ, ist keine solche Info, sondern ein Fehler. Es steht im Log, und die Übersicht sagt in einem Satz, dass es nicht geprüft werden konnte. »Alles in Ordnung« erscheint dann nicht.

**Das Standard-Dashboard (`_default`) wird nur genannt, wenn es kein Dashboard mit dem `url_path` `lovelace` gibt.** Home Assistant zieht eine gespeicherte Standard-Konfiguration in ein eigenes Dashboard `lovelace` um und liefert danach dieses aus (`_async_migrate_default_config` und `_handle_errors`, gelesen in 2026.11.0). `_default` bleibt dann für immer leer, und die Info wäre falsch, weil das Dashboard unter `lovelace` längst aufgezeichnet wird. Beim Autor ist das so.

### 4. Korrigieren

**Einzeln** (»Fix…«) und **alle** (»Fix all«) sind derselbe Vorgang mit einem oder mehreren Hinweisen. »Fix all« umfasst alle nicht ausgeblendeten Dashboards.

**Vorschau:** Je Dashboard eine Liste der Ansichten mit änderbarem Pfad und, beim Sammelknopf, einem Häkchen zum Abwählen. Dazu der Diff wie bei jeder anderen Schreibaktion. Wo ein Dashboard mehrere Ansichten hat, Regel 1 greift und nicht schon ein doppelter Pfad jedes Undo verhindert, steht dort die Warnung, sinngemäß: *»Older changes to this dashboard can then no longer be undone one by one. You can still set the whole dashboard back.«* Für Put back nennt die Vorschau, dass ältere Stände die Ansicht danach als fehlend anbieten können.

**Schreiben**, je Dashboard nacheinander:

1. Aktuellen Stand lesen und mit dem Stand der Vorschau vergleichen. Dafür liefert die Vorschau je Dashboard einen Prüfwert, den die Bestätigung zurückgibt. Weicht er ab, wird dieses Dashboard nicht geschrieben.
2. Alle Pfade noch einmal auf Gültigkeit prüfen.
3. Den aktuellen Stand aufzeichnen (`_keep_the_live_state`). Gelingt das nicht, wird dieses Dashboard nicht geschrieben. Ein »trotzdem schreiben« gibt es hier nicht *(Festlegung)*: Eine Korrektur ist nie so eilig wie eine Wiederherstellung.
4. Unmittelbar vor dem Speichern noch einmal vergleichen, weil Schritt 3 Zeit braucht. Gelesen wird dabei nur dieses eine Dashboard: Müsste Home Assistant dazwischen ein anderes laden, entstünde eine Pause, in der eine fremde Änderung unbemerkt überschrieben würde.
5. Einmal speichern, mit allen Korrekturen dieses Dashboards. Geändert wird nur `path` der gewählten Ansichten.

Scheitert ein Dashboard, laufen die übrigen weiter. Das Ergebnis nennt für jedes, ob es korrigiert wurde, und sonst den Grund. Je Dashboard gilt alles oder nichts.

**Zugang:** Eine Operation in `operations.py`, erreichbar über WebSocket und als Dienst, beide nur für Admins. Ohne `confirm: true` kommt nur die Vorschau zurück. Mit `confirm: true`, aber ohne Prüfwert wird abgelehnt *(Festlegung)*: Sonst könnte eine Automation neue Dashboards laufend ungesehen korrigieren.

### 5. Ausblenden

Ausgeblendet wird je Dashboard, dauerhaft und für alle Admins gemeinsam. Ein ausgeblendetes Dashboard zählt nicht mit, fehlt unter »Reparaturen« und wird von »Fix all« übersprungen. Auch neue Hinweise zu ihm bleiben stumm, das ist gewollt. Je Hinweis auszublenden wäre unzuverlässig, weil eine Ansicht ohne Pfad nur an ihrer Position erkennbar ist.

Die Info »nicht aufgezeichnet« wird mit demselben Knopf ausgeblendet, aber getrennt gemerkt *(Festlegung)*: Wird das Dashboard später doch gespeichert, erscheinen seine Hinweise.

Gemerkt wird beides in einem eigenen kleinen Speicher von Home Assistant (`helpers.storage.Store`), nicht im Repository der Historie *(Festlegung)*. Wird ein Dashboard gelöscht, entfällt der Eintrag. Kann Home Assistant die Liste der Dashboards gerade nicht liefern, wird nichts entfernt. Beim Entfernen der Integration verschwindet auch dieser Speicher.

### 6. Unter »Reparaturen«

Ein einziger Eintrag, Schweregrad `WARNING`, nicht `is_fixable`. Er nennt die Zahl der Hinweise und die betroffenen Dashboards und verweist auf das Panel. Er verschwindet, sobald nichts Sichtbares mehr offen ist.

**Ignorieren:** Home Assistant merkt sich das je Eintrag, würde also auch Hinweise zu künftigen Dashboards verschlucken. Kommen Hinweise hinzu, wird der Eintrag deshalb gelöscht und neu angelegt und ist wieder sichtbar. »Hinzugekommen« heißt: Ein Dashboard hat mehr Hinweise als beim letzten Mal. Die letzte Zahl je Dashboard liegt im selben Speicher wie das Ausblenden, sodass ein Neustart nichts wieder hervorholt. Einblenden eines Dashboards zählt nicht als neuer Hinweis *(Festlegung)*. Verglichen werden nur Anzahlen, weil eine Ansicht ohne Pfad keine verlässliche Kennung hat.

## Aufteilung

| Baustein | Aufgabe | Home-Assistant-frei |
|---|---|---|
| `checkup.py` | Regeln, Pfadvorschlag, Gültigkeit, Korrektur auf eine Kopie anwenden, »hinzugekommen?« entscheiden | **ja** |
| `snapshot.py` | Zusätzlich: Modus und Speicherzustand je Dashboard liefern; ob und mit welchem Grund es genannt wird, entscheidet `checkup.py` | nein |
| Anbindung an Start, Speichern und Reparaturen | Auslösen, Speicher, Reparatureintrag | nein |
| `operations.py` | Prüfergebnis, Korrektur, Ausblenden | nein |
| `websocket_api.py`, `services.py` | Dünne Häute | nein |
| Panel | Übersicht, Zeile je Dashboard, Dialog | – |

Jede Entscheidung liegt im freien Modul (Haupt-Spec, »Wo Entscheidungen liegen müssen«).

## Verworfene Wege

- **Nur im Panel prüfen.** »Reparaturen« erführe nichts, solange das Panel geschlossen ist.
- **Die Korrektur im Verlauf vermerken**, damit Undo ältere Änderungen über den neuen Pfad hinweg zuordnen kann. Hilft nur bei Korrekturen per Knopf, greift in Undo und Put back ein und müsste `forget` überstehen. Später möglich.
- **Eigene Kennungen im Verlauf (Entscheidung 16).** Entschieden, aber nie gebaut, deutlich größer als dieses Vorhaben und ohne Rückwirkung. Später möglich.
- **Nur Sprunglinks ohne Knopf.** Der Nutzer wollte beides.
- **Ein Reparatureintrag je Dashboard.** Beim Autor wären es sofort sechs.

## Bekannte Grenzen

- Ist dasselbe Dashboard in einem anderen Browser gerade in Bearbeitung, kann dessen nächstes Speichern die Korrektur überschreiben. Die folgende Prüfung meldet den Hinweis dann wieder.
- Der Verlauf beschreibt eine Korrektur als »1 view removed, 1 view added«, wie heute jede Pfadänderung.
- Das Ignorieren geht verloren, wenn der Reparatureintrag zwischendurch ganz verschwindet, etwa weil das letzte betroffene Dashboard aus- und wieder eingeblendet wird. Home Assistant speichert es am Eintrag selbst.
- Kommt in einem Speichervorgang ein Hinweis hinzu und fällt ein anderer weg, bleibt ein ignorierter Eintrag stumm. Sinkt die Zahl und steigt später wieder, erscheint er erneut.
- Der Bearbeitungslink ist kein zugesicherter Teil von Home Assistant. Fällt `?edit=1` weg, öffnet der Link nur noch die Ansicht, und der Korrekturknopf bleibt.

## Tests

**`pytest`:**

- Beide Regeln, auch mit leerem Pfad, `views: null`, Nicht-Dict-Einträgen, `strategy` und einer einzigen Ansicht.
- Pfadvorschlag: Umlaute, Emoji, reine Zahl, leerer Titel, zweimal »Home«, Zusammenstoß mit einem vorhandenen `home-2`.
- Gültigkeit: Zahl, Leerzeichen, Schrägstrich, `hass-unused-entities`, Dopplung innerhalb einer Korrektur.
- Die Korrektur ändert nichts außer `path`, und die übergebene Konfiguration bleibt unberührt.
- Die Tabelle »Was ein neuer Pfad kostet« als Tests, damit die Warnung wahr bleibt.
- »Hinzugekommen«: neues Dashboard, mehr Hinweise, gleich viele, weniger, eingeblendet.
- Das Standard-Dashboard mit und ohne vorhandenes `lovelace`.

**`run_checks.py` am Testcontainer:** Vorschau schreibt nichts. Bestätigung schreibt genau einmal je Dashboard. Bestätigung ohne Prüfwert wird abgelehnt. Ein zwischenzeitlich geändertes Dashboard wird verweigert, die anderen werden korrigiert. Ohne Admin-Rechte geht nichts. Der Reparatureintrag erscheint, verschwindet, bleibt nach einem Neustart ignoriert und kommt bei einem neuen Dashboard wieder. Eigene Testdashboards nur unter ihrem genauen Schlüssel löschen.

**Im Container ohne laufende Instanz:** Eine Änderung zwischen Aufzeichnen und Speichern wird nicht überschrieben. Gelingt die Aufzeichnung nicht, wird nichts geschrieben.

**Im Browser:** Übersicht, Dialog und schmale Ansicht ansehen, den Bearbeitungslink als Admin öffnen.

**Unverändert grün:** Komplexitätsprüfung und `lint-imports`.

## Dokumentation

`docs/limitations.md` (Zeile »View URL path changed« und der Abschnitt über Ansichten ohne Pfad), `docs/user-guide.md`, `docs/services.md`, `CHANGELOG.md`, `strings.json` und `translations/en.json`, die Liste der Home-Assistant-freien Module in `CLAUDE.md`, `status.md`.

## Dem Umsetzer überlassen

Namen von Operationen, Diensten und Befehlen, das Aussehen im Rahmen des vorhandenen Panels, die Art des Prüfwerts und an welcher Stelle genau die Prüfung eingehängt wird.

## Vor der Umsetzung geprüft

- Der Reparatureintrag kann auf das Panel verlinken, über `learn_more_url` mit `homeassistant://dashboard-history` (Frontend von 2026.11.0).

## Nachtrag 2026-12-25: Rückmeldungen aus dem ersten Gebrauch (Issues #53 bis #60)

Gilt vor den Abschnitten oben, wo beides sich widerspricht. Einzelheiten und Belege stehen in den Issues.

- **Übersicht von Home Assistant (#58):** Das Standard-Dashboard (`_default`) wird gar nicht mehr genannt, solange es keine gespeicherte Konfiguration hat. In der aktuellen Version ist die Startseite eine eigene Seite; ihr Stift öffnet Einstellungen und keinen Dashboard-Editor. Der bisherige Satz »Recording starts with the next edit« war dort falsch, und zu tun gibt es nichts.
- **Texte (#55, #58, #60):** immer Problem, Folge, Lösung. Ohne Pfad heißt es »may not … later«, bei geteiltem Pfad »cannot«. Gemessen: Ohne Pfad wird Undo erst verweigert, wenn sich die Position dieser Ansicht verschiebt, dann aber für das ganze Dashboard.
- **»Ignore« statt »Hide« (#57):** sichtbar überall wie in Home Assistant. Die internen Namen (`hidden`, `hide_hints`, Speicherformat) bleiben, denn `hidden` ist seit v0.13.0 Teil der Antwort von `checkup`. Ein ignoriertes Dashboard bleibt weiterhin auch bei neuen Hinweisen still.
- **Gruppen (#56):** Übersicht und Sammelkorrektur folgen der Liste links: Seitenleiste zuerst, dann »Not in the sidebar«. Je Karte Schlüssel, letzte Änderung und ein Link zum Ansehen. Weiß der Browser nichts über die Seitenleiste, bleibt es bei einer Liste.
- **Eigene Adresse (#54):** Die Übersicht liegt unter `/dashboard-history/check`. Home Assistant reicht den Rest der Adresse als `route` an das Panel weiter; in 2026.11.0 im Browser geprüft (Öffnen, Zurück, Vorwärts, Neuladen, dasselbe Element bleibt bestehen). Kein Browserverlauf beim Wechsel zwischen Dashboards.
- **Hinweise am Dashboard (#59):** Die Zeile über dem Verlauf lässt sich aufklappen und bietet dieselben Knöpfe wie die Übersicht.
- **Badges (#53):** Entwurf A *(vom Nutzer entschieden)*: Warnsymbol als Umriss mit Zahl, rechtsbündig. Die zuklappbaren Gruppen zeigen die Summe der Hinweise und die der ungespeicherten Änderungen, auch aufgeklappt.
- **Verworfen (#60):** den Dialog einer Ansicht in Home Assistant per Skript zu öffnen oder zu verändern. Das Frontend bietet dafür nichts an.
