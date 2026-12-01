# Status – Spotify Flex App

**Stand: 01.12.2026**

## Neubau „eine App“
- Entwurf und Umsetzungsplan freigegeben (Projekt „Spotify Flex App“ in Claude, Kopien unter `docs/superpowers/`).
- Ziel: eine private App im Repo `fab242/ha-spotify-flex-app` – Wiedergabe über Spotify Soloist statt go-librespot, Analyse eingebaut, Karte mitgeliefert, nichts mehr auf Unraid.
- Bereitstellung künftig per Git: HA lädt die App aus diesem Repo als App-Quelle. Das Repo bleibt dafür öffentlich. Keine signierten Releases mehr.
- Nächster Schritt: Phase 0 (Wegwerf-Probe auf Debian 13: Build, Soloist, Analysezeit).

## Aufräumen am 01.12.2026
- Release-Werkzeuge, Signaturablauf, Aligner-App und Einzel-Workflows entfernt; ein Workflow `checks.yml` (Pflichtcheck-Name `release-tools` bleibt wegen des Rulesets).
- Altbestand in Home Assistant (App 1.18.0, Aligner-App 1.6.0, Integrationen `spotify_flex` und `spotify_flex_app`, Kartenressourcen) wird nach Backup entfernt; Unraid-Aligner wird abgeschaltet.
- Repos `spotify-flex`, `spotify-flex-flow-card`, `flex-lyrics-aligner` archiviert. Code von Aligner und Karte wird im Neubau aus der Historie übernommen (`c2051ea`, Karte `5eb8929`).
- Bis der Neubau läuft: keine Flex-Wiedergabe, Morgenansage pausiert.

## Letzter Stand vor dem Neubau
- 1.18.0 („Liedtext-Analyse zurücksetzen“) war lokal auf dem Yellow installiert, zusammen mit flex-lyrics-aligner 1.6.0.
- Offener Fehler aus dieser Zeit: Der Punkt hing auf manchen Titeln den Zeilen hinterher. Der Neubau bekommt dafür eine Diagnose je Titel.

Diese Datei ist keine Live-Statusanzeige.
