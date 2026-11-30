# Analyse zurücksetzen (Titel und Playlist) – Design

Stand: 2026-11-30. Freigabe des Entwurfs durch den Nutzer: „ja, passt so".

## Absicht
Ein Titel oder eine ganze Playlist soll von null neu analysiert werden können, wenn eine Auswertung schlecht ist
(zum Beispiel falsche Wortzeiten). Ein versehentliches Zurücksetzen muss durch eine zweite Nachfrage abgefangen werden.

## Rahmen
- Der Aligner behält kein Audio. Zurücksetzen löscht nur das gespeicherte Ergebnis (Wortzeiten, Takt, Dynamik).
  Die neue Analyse entsteht erst, wenn der Titel wieder ganz gehört wird. Bei einer Playlist heißt das:
  jeder ihrer Titel muss neu durchlaufen. Das wird in der Oberfläche vor der Bestätigung gesagt.
- Nicht-Ziele: sofortiges Neurechnen, Änderungen an der Lovelace-Karte (`spotify-flex-flow-card`, eigenes Repo,
  eigene Freigabe), Löschen von Liedtexten selbst (nur Analyse).
- Anti-Ziel: ein einziger Fehlklick oder fehlerhafter Aufruf löscht Ergebnisse.

## Ansätze
1. Löschfunktion im Aligner plus Bedienung in der Einstellungsseite der Spotify-Flex-App (gewählt).
2. Nur Lovelace-Karte: bequemer, aber anderes Repo und die Einstellungsseite bliebe ohne Zugriff. Später möglich,
   weil die neue Schnittstelle der App wiederverwendbar ist.
3. Dateien von Hand in `/data/tracks` löschen: kein Schutz, kein Playlist-Weg. Verworfen.

## Entwurf
**Aligner (`flex_lyrics_aligner`, Version 1.6.0):** neue Schnittstelle `POST /reset` mit
`{"ids": [...], "confirm": "RESET"}`. Ohne genau diesen Bestätigungswert gibt der Aligner 400 zurück und löscht nichts.
Je Titel wird die gespeicherte Datei gelöscht und eine laufende Sitzung verworfen (ohne sie zu speichern).
Antwort: Anzahl gelöscht, nicht vorhanden, Sitzungen verworfen. Höchstens 500 Titel pro Aufruf.

**Spotify-Flex-App:**
- `LyricSync.reset(track_ids)` ruft den Aligner auf und leert die zugehörigen Zwischenspeicher
  (Takt-Cache, „noch nicht exakt"-Merker, Zeitzuordnung).
- Die Playlist-Liste speichert zusätzlich die Namen (aus der vorhandenen Abfrage der Playlists) und bietet
  `playlist_options()` für die Auswahl.
- Schnittstellen: `GET /api/lyrics/reset/targets` (aktueller Titel mit Name, Playlists mit Name und Titelzahl),
  `POST /api/lyrics/reset` mit Ziel und `confirm`. Zwei Schritte: der erste Aufruf ohne `confirm` liefert eine
  Vorschau (Name, Anzahl) und ein einmaliges Token (60 s gültig), der zweite mit diesem Token führt aus.
- Einstellungsseite: neuer Bereich „Liedtext-Analyse" mit „Aktuellen Titel zurücksetzen" und einer Playlist-Auswahl
  mit „Playlist zurücksetzen". Beide öffnen eine Nachfrage mit Namen und Anzahl und dem Hinweis, dass die Titel neu
  gehört werden müssen; erst „Ja, zurücksetzen" führt aus.

## Dem Bauenden überlassen
Texte und Aussehen im Stil der bestehenden Seite, Fehlermeldungen, Tests (Aligner: Bestätigung fehlt, unbekannte
Titel, laufende Sitzung; App: Token abgelaufen, Playlist unbekannt).

## Rollout
Ein Branch und ein PR in `ha-spotify-flex-app`, danach getrennt: Merge, Aligner-Update,
Spotify-Flex-Update (Live-Eingriffe, jeweils eigene Freigabe).
