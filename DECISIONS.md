# Entscheidungen – Spotify Flex App

| Datum | Entscheidung | Grund |
| --- | --- | --- |
| 2026-10-24 | Projektdokumentation im eigenen Repository pflegen | Keine doppelten, konkurrierenden Projektstände |
| 2026-10-24 | Codeänderungen per Branch/Pull Request vorschlagen | Änderungen vor Merge kontrollieren |
| 2026-10-26 (PR-Vorschlag) | Timings für eigenen Klartext erst nach abgeschlossener hinreichend sicherer Analyse anzeigen | Fehlgeschlagene frühe Grobausrichtungen dürfen den Mitsingpunkt nicht durch den Song jagen. |
| 2026-10-26 (PR #5) | Weitere Liedtextquellen nur als optionaler Fallback über Better Lyrics (TTML/QQ/KuGou) und SyncLRC integrieren | Vorhandene Suchpriorität und Analyse erhalten; bei Remix-Mismatch keine falschen Texte akzeptieren; kein Scraping oder API-Key-Zwang. |

## 29.10.2026 – Takt als Player-Attribute
- Takt kommt aus flex-lyrics-aligner (dort ist die Titel-Zeitbasis), die App reicht nur Zahlen durch. Attribute ändern sich nur je Titel und werden nicht im Recorder gespeichert.
