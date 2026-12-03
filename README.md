# Spotify Flex – Home-Assistant-App

> **Neubau läuft (seit 01.12.2026).** Spotify Flex wird zu **einer** privaten App: Wiedergabe über Spotify Soloist, eingebaute Liedtext-Analyse, die Karte wird mitgeliefert. Plan und Entwurf: [`docs/superpowers/`](docs/superpowers/). Der Code unter `spotify_flex/` ist noch der Stand 1.18.0 und dient als Grundlage. Die früheren Repos `spotify-flex`, `spotify-flex-flow-card` und `flex-lyrics-aligner` sind archiviert.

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

Die App berechnet die Dynamik selbst aus dem abgezweigten PCM (100-ms-Frames, ohne Analyse-Container) und gleicht die Frames mit der um die gemessene Audiolatenz korrigierten, **hörbaren** Titelposition ab. An Home Assistant geht höchstens alle 0,5 s eine Meldung. Die Werte nutzen dieselbe dB-Skala wie früher der Aligner; der Bass wird mit einem einfachen Tiefpass (~150 Hz) statt einer FFT bestimmt und kann daher leicht abweichen.

Die App sendet Dynamik nur, solange die HA-Integration sie mit `POST /api/dynamics {"on": true}` angefordert hat; nach dem App-Start ist sie aus. Dann liefern die WebSocket-Nachricht `{"type":"dynamics","data":{...}}` und das Feld `player.track.dynamics` lediglich `track_id`, `valid`, `frame_ms`, `bass_energy`, `energy`, `onset_strength` und `sampled_at_ms`, nicht die gesamte Kurve. Die drei Werte sind Integer zwischen 0 und 255. Fehlende Frames, Pause, Seek, Trackwechsel, und fehlende Latenzmessung erzeugen `valid=false`; die Messwerte sind dann `null` statt künstlicher Stille.

In Home Assistant gibt es keine `dynamics_*`-Attribute mehr (ab 2.0.0-b4); `beat_bpm`, `beat_offset_ms` und `beat_confidence` bleiben am Hauptplayer. Live-Dynamik bekommt nur, wer über den HA-WebSocket `{"type": "spotify_flex_app/subscribe", "dynamics": true}` abonniert: Dieses Abo liefert Ereignisse `{"anchor": …, "track_uri": …}` je Uhr-Anker und zusätzlich `{"dynamics": {...}}`. Solange mindestens ein solches Abo besteht, schaltet die Integration die Dynamik in der App ein, danach wieder aus. Die Frames werden unverändert weitergegeben; Empfänger prüfen `track_id` und `sampled_at_ms` selbst. Es gibt bewusst keine neuen Entitäten, keine automatische Ringsteuerung und keine garantierte akustische Millisekunden-Genauigkeit. Die Ringanbindung in `fab242/HomeAssistant` bleibt separat.

## Autoplay nach Playlist-Ende (ab 1.17.6)

Der Spotify-Connect-Empfänger (go-librespot v0.9.1) schreibt beim App-Start `disable_autoplay: true` in die Receiver-Konfiguration. Nach dem Ende einer Playlist ohne Wiederholung wird keine automatische Empfehlungsstation gestartet. Die separat eingestellten Wiederholungsmodi für Playlist und Titel bleiben erhalten. Das Verhalten gilt auch nach Album-/Einzeltitel-Ende und muss nach der Installation mit einem realen Spotify-Connect-Test bestätigt werden.

## Entwicklung

```bash
pip install pytest aiohttp numpy && python -m pytest -q tests
# Integrationstests: pytest-homeassistant-custom-component installieren und tests_ha/ ausführen
node --check spotify_flex/rootfs/opt/flex/static/app.js
# Ein automatisierter JavaScript-UI-Test ist derzeit nicht im Repository enthalten.
```
