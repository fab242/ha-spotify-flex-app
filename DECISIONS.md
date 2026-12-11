# Entscheidungen – Spotify Flex App

| Datum | Entscheidung | Grund |
| --- | --- | --- |
| 2026-10-24 | Projektdokumentation im eigenen Repository pflegen | Keine doppelten, konkurrierenden Projektstände |
| 2026-10-24 | Codeänderungen per Branch/Pull Request vorschlagen | Änderungen vor Merge kontrollieren |
| 2026-10-26 (PR-Vorschlag) | Timings für eigenen Klartext erst nach abgeschlossener hinreichend sicherer Analyse anzeigen | Fehlgeschlagene frühe Grobausrichtungen dürfen den Mitsingpunkt nicht durch den Song jagen. |
| 2026-10-26 (PR #5) | Weitere Liedtextquellen nur als optionaler Fallback über Better Lyrics (TTML/QQ/KuGou) und SyncLRC integrieren | Vorhandene Suchpriorität und Analyse erhalten; bei Remix-Mismatch keine falschen Texte akzeptieren; kein Scraping oder API-Key-Zwang. |

## 01.12.2026 – Neubau als eine App
- Eine private App statt App, Integration, Karte und Aligner; alles in diesem Repo. Grund: weniger Teile, weniger Fehlerquellen, einfacher zu pflegen.
- Wiedergabe über Spotify Soloist (Fabs Entscheidung), go-librespot entfällt.
- Bereitstellung per Git als HA-App-Quelle statt lokaler App oder signiertem Release; das Repo bleibt öffentlich.
- Altbestand wird vor dem Neubau entfernt; Rückweg nur über das HA-Backup „Spotify Flex Altbestand 2026-12-01“.
- Nichts mehr auf Unraid.
- Details: `docs/superpowers/specs/2026-12-01-spotify-flex-eine-app-design.md`.

## 29.10.2026 – Takt als Player-Attribute (überholt seit 2.0.0: Takt wird in der App berechnet)
- Takt kam aus flex-lyrics-aligner (dort ist die Titel-Zeitbasis), die App reicht nur Zahlen durch. Attribute ändern sich nur je Titel und werden nicht im Recorder gespeichert.

## 10.12.2026 – Entscheidungen bis 2.0.0
- Keine Punkt-Betas mehr (z. B. „b1.3“): Home Assistant erkennt sie nicht als neuer. Die Endversion 2.0.0 gilt als neuer als jede 2.0.0-bN.
- Speichergrenze für die Analyse 1000 MB frei (vorher 1500): Auf dem Yellow brach die Analyse sonst oft ab. Wird der Speicher knapp, geht die Analyse zuerst, nicht die Wiedergabe.
- Karte verkleinert sich mit der eigenen Option `zoom`, nicht mehr über card_mod (ging beim Neuaufbau zeitweise verloren).
- Startfenster für die Lautstärke: In den ersten 3 Sekunden nach dem Start gilt die von Spotify gemeldete Lautstärke nicht (oft 100 %); der Regler wird auf die echte Lautstärke gestellt.
- Neuer Titel beginnt bei Position 0; Audio hinter dem Titelende wird verworfen, ein Titel gilt erst nach 30 s Mitschnitt als zu Ende gehört.
- Analyse nur für Titel aus eigenen Playlists und Lieblingssongs (Option an); kein Vorab-Mitschneiden, wegen der Spotify-Regeln.
- Morgenroutine: das Skript bleibt unverändert; `morgenroutine_bereit` wird erst nach bestandener Handprobe eingeschaltet.

## 11.12.2026 – 2.0.1 und Morgenroutine
- Durchsagen merken sich die gewählten Lautsprecher, wählen abgewählte beim Start und nach 3 s neu und stellen die Auswahl am Ende wieder her (nie zusätzliche Lautsprecher). Grund: OwnTone wählt ein Gerät ab, wenn AirPlay-Pairing scheitert; die Durchsage lief dann still auf einem Lautsprecher.
- Probelauf der Morgenroutine mit zurückgesetzter Tagessperre (`morgenroutine_letzter_start` auf gestern). Das Skript selbst blieb unverändert.
- `morgenroutine_bereit` bleibt an. Wer das Skript startet, ist offen und wird mit Fab geklärt, bevor etwas automatisiert wird.

