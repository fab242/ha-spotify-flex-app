# Status – Spotify Flex App

**Stand: 11.12.2026 – Version 2.0.1**

## Neubau „eine App“ (abgenommen und installiert)
- Eine private App im Repo `fab242/ha-spotify-flex-app`: Wiedergabe über Spotify Soloist, eingebaute Liedtext-Analyse, Karte in der Integration, nichts mehr auf Unraid.
- Bereitstellung per Git als HA-App-Quelle; das Repo bleibt öffentlich, keine signierten Releases.
- In HA installiert: 2.0.1 (seit 10.12.2026). Abnahme (Phase 4) bestanden: Leerlauf-RAM unter 100 MB, über 60 Minuten Wiedergabe mit Analyse, fünf Referenztitel exakt (Playlist „Sport“), Punkt und Zeilenwechsel, Durchsagen und Stopp, Soloist „Jetzt prüfen“, Protokoll ohne Avahi-Flut.

## Morgenroutine
- Zwei Probeläufe am 10.12.2026 mit `script.morgenroutine_fabian` (Skript unverändert). Beim ersten (2.0.0) fiel HomePod Rechts nach einem AirPlay-Pairing-Fehler aus der Auswahl, die Durchsage lief nur auf Links. Daraus entstand 2.0.1 (Auswahl der Lautsprecher wird bei Durchsagen geprüft und wiederhergestellt). Der zweite Lauf (2.0.1) war sauber, beide HomePods durchgehend gewählt.
- `input_boolean.morgenroutine_bereit` ist seit 10.12.2026 an. Die Routine läuft nur einmal pro Tag (Sperre über `input_datetime.morgenroutine_letzter_start`).
- Offen: In HA startet nur die Abwesenheits-Stopp-Automation das Skript mit, aber keine Automation startet es. Am 11.12. früh ist es nicht gelaufen. Der gewünschte Auslöser ist zu klären.

## Bekannte Punkte
- OwnTone startet am Ende einer Durchsage neu (Wiedergabe nicht gestört; Ursache offen).
- Einzelne Titel ohne gefundenen Liedtext werden nicht analysiert (eigener Liedtext möglich).
- Veraltete HA-Aufrufe in `media_player.py` (vor HA 2027.8 beheben).

Diese Datei ist keine Live-Statusanzeige.
