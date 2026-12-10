# Status – Spotify Flex App

**Stand: 10.12.2026 – Version 2.0.0**

## Neubau „eine App“ (abgenommen)
- Eine private App im Repo `fab242/ha-spotify-flex-app`: Wiedergabe über Spotify Soloist, eingebaute Liedtext-Analyse, Karte in der Integration, nichts mehr auf Unraid.
- Bereitstellung per Git als HA-App-Quelle; das Repo bleibt öffentlich, keine signierten Releases.
- Abnahme (Phase 4) auf dem HA Yellow bestanden: Leerlauf-RAM unter 100 MB, über 60 Minuten Wiedergabe mit Analyse, fünf Referenztitel exakt (Playlist „Sport“), Punkt und Zeilenwechsel, Durchsagen und Stopp, Soloist „Jetzt prüfen“, Protokoll ohne Avahi-Flut.
- Offen aus der Abnahme: Morgenroutine einmal von Hand laufen lassen (`input_boolean.morgenroutine_bereit` bleibt bis dahin aus).

## Bekannte Punkte
- OwnTone startet am natürlichen Ende einer Durchsage neu.
- Einzelne Titel ohne gefundenen Liedtext werden nicht analysiert (eigener Liedtext möglich).
- Veraltete HA-Aufrufe in `media_player.py` (vor HA 2027.8 beheben).

Diese Datei ist keine Live-Statusanzeige.
