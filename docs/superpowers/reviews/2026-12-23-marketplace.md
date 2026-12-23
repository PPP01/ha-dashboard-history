# Prüfung vor der Veröffentlichung gegen die Marketplace-Seiten

Stand: 2026-12-23, Code von `faa1652`. Ergänzt `2026-12-23-quality-scale.md`. Grundlage: <https://contributors.home-assistant.io/marketplace/guides/> mit den Seiten zu Integrationen, Tests, Releases, Katalog, `hacs.json`, Repository-Struktur und Validierung sowie die verlinkten Seiten zu Kategorien, Konnektivität und Übersetzungen. Seiten zu Karten, Themes, Templates und Blueprints betreffen dieses Projekt nicht.

Nur gelesen und mit dem Repository abgeglichen. Die Installation über den Marketplace selbst wurde nicht ausprobiert.

## Was sich geändert hat

Seit Home Assistant 2026.11 ist der Marketplace eingebaut (Einstellungen > Marketplace). Er übernimmt eine vorhandene HACS-Installation; HACS selbst wird ab 2026.11 blockiert. Der Katalog ist derselbe (`hacs/default`), ebenso `hacs.json` und die HACS-Action. Der Weg über einen Pull Request bei `hacs/default` bleibt also richtig und bringt die Integration in beide.

## Korrekturen am ersten Review

- **Tests (H1):** Dort steht `pytest-homeassistant-custom-component`. Empfohlen wird jetzt `pytest-homeassistant`, das der Core selbst veröffentlicht. Beide zusammen dürfen nicht installiert sein. Die aktuelle Fassung verlangt Python 3.14.2, die CI fährt 3.12 und 3.13; dafür braucht es einen eigenen CI-Job.
- **Quality Scale:** Für Custom Integrations gibt es ausdrücklich keine Stufen, die Regeln sind nur ein Leitfaden.

## Wichtig

### M1 – Das README beschreibt einen Weg, den es auf aktuellen Versionen nicht mehr gibt

Badge, »Option A: HACS« und »Open **HACS** in your Home Assistant sidebar« passen nur bis 2026.10. Korrektur: Marketplace als ersten Weg beschreiben, HACS für ältere Versionen daneben. Der vorhandene Link `hacs_repository` funktioniert auf beiden und kann bleiben; `marketplace_repository` gibt es erst ab 2026.11. Auch `CONTRIBUTING.md` und die Auswahl in `bug_report.yml` nennen nur HACS.

### M2 – Die Mindestversion wirkt jetzt als Schranke (verschärft K1)

Der Marketplace und HACS lesen `homeassistant` aus `hacs.json` je Release. Mit 2025.7.0 bekommen ältere Installationen das neue Release nicht angeboten. Ihnen werden aber ältere Releases angeboten, und die tragen weiter 2024.11, obwohl sie dort nicht installierbar sind, soweit sie dieselbe dulwich-Version verlangen. Das gehört in die Release Notes.

### M3 – Vor dem Katalog-Antrag

- HACS-Action ohne `ignore` (W5), dazu ein grüner Hassfest-Lauf, danach ein vollständiges GitHub-Release.
- Die Vorlage des Pull Requests verlangt Links auf Release, HACS-Lauf und Hassfest-Lauf. Unvollständige Anträge werden kommentarlos geschlossen, ebenso solche, in denen man Personen um ein Review bittet.
- Das Repository nach der Aufnahme nicht löschen: Wer das tut, kann nie wieder eines eintragen lassen.

## Hinweis

- **M4 – README-Abschnitt ausblenden.** Der Marketplace zeigt das README unter einem Installationsknopf. Die Installationsanleitung lässt sich dort mit `<!-- ha-marketplace:exclude-start -->` und `<!-- ha-marketplace:exclude-end -->` weglassen (ab 2026.12, ältere zeigen alles).
- **M5 – Direkter Einrichtungslink.** Ein Badge auf `config_flow_start` mit `domain=dashboard_history` startet die Einrichtung.
- **M6 – Statische Pfade.** Sie lassen sich nicht wieder entfernen und gehören nach `async_setup`; `panel.py` registriert sie beim Einrichten des Eintrags. Beim erneuten Einrichten in der Probe unter 2026.12.2 gab es keinen Fehler. Lässt sich mit W2 zusammen erledigen.
- **M7 – `strings.json`.** Custom Integrations verwenden die Datei nicht, nur `translations/en.json`. Sie schadet nicht, ist aber doppelt gepflegt; ein Test hält beide gleich. Eine deutsche Übersetzung wäre einfach eine `translations/de.json`.
- **M8 – `categories` und `connectivity`.** Beide freiwillig. Ohne `categories` gibt es nur eine Warnung, und keine der Kategorien passt wirklich auf einen Verlauf für Dashboards. Weglassen ist vertretbar, ein falscher Wert lässt die Action dagegen scheitern.
- **M9 – Nächtlicher Lauf.** Das Beispiel führt die Validierung zusätzlich jede Nacht aus. So fallen neue Prüfregeln auf, bevor der nächste Push rot wird. `validate.yml` hat das nicht.
- **M10 – Beta-Tests.** Als Pre-Release markierte Releases bekommen nur Nutzer, die das eingeschaltet haben. Das eignet sich für die Verhaltensänderungen aus W1 bis W3.

## Bereits erfüllt

Repository-Struktur mit einer Integration, `version` und `issue_tracker` im Manifest, Version gleich dem Release-Tag, eigener Icon-Ordner, Release Notes im GitHub-Release, Beschreibung, Topics und Issues. Die Historie liegt in `config/dashboard_history` und damit außerhalb des Integrationsordners, den jedes Update komplett ersetzt; `persistent_directory` ist nicht nötig.

## Urteil

**Veröffentlichbar nach Korrekturen**, unverändert. Zu den nötigen Punkten K1, K2, W4 und W5 kommt M1 hinzu.
