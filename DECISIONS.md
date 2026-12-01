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

## 29.10.2026 – Takt als Player-Attribute
- Takt kommt aus flex-lyrics-aligner (dort ist die Titel-Zeitbasis), die App reicht nur Zahlen durch. Attribute ändern sich nur je Titel und werden nicht im Recorder gespeichert.
