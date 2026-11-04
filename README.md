# Spotify Flex – Home-Assistant-App

Eigenständiger Spotify-Player für Home Assistant: eigener Spotify-Connect-Empfänger (go-librespot), AirPlay-2-Ausgabe an HomePods (OwnTone) und eine Bedienoberfläche in der Seitenleiste mit dem vollen Umfang der Spotify-Web-API.

## Installation

1. Home Assistant → **Einstellungen → Apps → App-Store → ⋮ → Repositorys**
2. `https://github.com/fab242/ha-spotify-flex-app` hinzufügen
3. **Spotify Flex** installieren, Client-ID eintragen, starten – Details in [DOCS.md](spotify_flex/DOCS.md).

## Aufbau

```
Spotify ──► go-librespot (Connect-Empfänger, Geräte-Code-Login)
                │  PCM-Pipe
                ▼
             OwnTone ──AirPlay 2──► HomePods
                ▲
Oberfläche ─────┘ (aiohttp-Backend: Web-API, Empfänger, Lautsprecher)
```


## Musikdynamik für Home Flex (ab 1.17.6)

Während normaler Spotify-Wiedergabe sendet die App 44,1-kHz-Stereo-PCM in ca. 500-ms-Stücken an den konfigurierten flex-lyrics-aligner (Version 1.5.0 oder neuer). Der Aligner liefert Zeitfenster von maximal 1,4 s via `GET /tracks/{id}/dynamics?from_ms=...&to_ms=...`; die App gleicht die Frames mit der um die gemessene Audiolatenz korrigierten, **hörbaren** Titelposition ab. Nur vollständige 100-ms-Frames mit `version=1`, `hop_ms=100`, `timebase=track_position_ms`, `encoding=uint8`, passenden Kanälen, Titeldauer und `mapping_revision` gelten. Frühere fertig analysierte Titel erfassen fehlende Dynamik mit `dynamics_only: true` beim nächsten regulären Abspielen, ohne Lyrics oder Takt neu zu berechnen. Der bestehende Playlist-Filter bleibt aktiv.

Die WebSocket-Nachricht `{"type":"dynamics","data":{...}}` und das Feld `player.track.dynamics` liefern lediglich `track_id`, `valid`, `frame_ms`, `bass_energy`, `energy`, `onset_strength` und `sampled_at_ms`, nicht die gesamte Kurve. Die drei Werte sind Integer zwischen 0 und 255. Fehlende Frames, Pause, Seek, Trackwechsel, falsche Zeitbasis und Aligner-Ausfall erzeugen `valid=false`; die Messwerte sind dann `null` statt künstlicher Stille. Nach etwa einer Sekunde ohne gültigen Push verwirft auch die HA-Integration die Messwerte.

Am Hauptplayer `media_player.spotify_flex_player` sind die Recorder-ausgenommenen Attribute `dynamics_valid`, `dynamics_track_id`, `dynamics_frame_ms`, `dynamics_bass_energy`, `dynamics_energy` und `dynamics_onset_strength` verfügbar. Es gibt bewusst keine neuen Entitäten, keine automatische Ringsteuerung und keine garantierte akustische Millisekunden-Genauigkeit. Die Ringanbindung in `fab242/HomeAssistant` bleibt separat.

## Autoplay nach Playlist-Ende (ab 1.17.6)

Der Spotify-Connect-Empfänger (go-librespot v0.9.1) schreibt beim App-Start `disable_autoplay: true` in die Receiver-Konfiguration. Nach dem Ende einer Playlist ohne Wiederholung wird keine automatische Empfehlungsstation gestartet. Die separat eingestellten Wiederholungsmodi für Playlist und Titel bleiben erhalten. Das Verhalten gilt auch nach Album-/Einzeltitel-Ende und muss nach der Installation mit einem realen Spotify-Connect-Test bestätigt werden.

## Entwicklung

```bash
pip install pytest aiohttp numpy && python -m pytest -q tests
# Integrationstests: pytest-homeassistant-custom-component installieren und tests_ha/ ausführen
node --check spotify_flex/rootfs/opt/flex/static/app.js
# Ein automatisierter JavaScript-UI-Test ist derzeit nicht im Repository enthalten.
```
