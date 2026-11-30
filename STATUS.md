# Status – Spotify Flex App

**Stand: 2026-11-20**

## Vorbereitung 1.18.0 (30.11.2026)
- Version 1.18.0 im PR vorbereitet: „Liedtext-Analyse zurücksetzen“ (Einstellungsseite, Reiter System; Titel oder Playlist, zweistufig bestätigt). Voraussetzung flex-lyrics-aligner ≥ 1.6.0 (auf dem Yellow installiert).
- **Nicht** getaggt, nicht veröffentlicht, nicht installiert. Tag, signierter Release-Lauf (externe Ed25519-Freigabe) und Installation über den App-Ausführer sind eigene Schritte mit eigener Freigabe.

## Aktueller Stand (20.11.2026)
- `main` = Release **1.17.6** (Quellcommit `eb7f7cb`): signiert über den Release-Workflow (`release.yml`, Release Contract v1), Tag `v1.17.6` per Deploy-Key; Rulesets `release-tags` und `main-protection` aktiv. Enthält Musikdynamik (`dynamics_*`-Attribute), Taktdaten und deaktiviertes Autoplay (`disable_autoplay: true`).
- **Live in Home Assistant:** 1.17.6 per Bridge und HA-App-Ausführer installiert (Rollback-Probe auf 1.17.4 und erneute Installation belegt); Wiedergabe, HomePods und Liedtext bestätigt. Die HA-Integration lädt nach Install/Rollback erst nach einem HA-Neustart.
- Die früheren Arbeitsbranches PR #12 (Dynamik), #7 (Autoplay) und #3 (Anzeigeabsicherung) sind überholt und geschlossen (nichts davon fehlt in `main`).
- **Offen:** `dynamics_valid` blieb bisher `false` (Voraussetzung flex-lyrics-aligner ≥ 1.5.0 prüfen); HA-Hinweise `via_device`/`async_get_device` in `custom_components/spotify_flex_app/media_player.py` (ab HA 2027.8 relevant); im `CHANGELOG.md` steht 1.17.6 noch als „vorbereitet, nicht veröffentlicht“ (mit dem nächsten Release korrigieren).
- Diese Datei ist keine Live-Statusanzeige. Die folgenden Abschnitte sind **historische** Stände (Oktober 2026).

## Bestätigt
- Projekt-Repository: `fab242/ha-spotify-flex-app`.
- Projektgedächtnis und KI-Anweisungen werden in einem separaten Onboarding-PR vorgeschlagen.

## Noch zu prüfen
- Aktueller fachlicher Stand aus der vorhandenen Projektdokumentation und Issues.
- Schreibtest von ChatGPT/Codex und Claude/Claude Code mit diesem Repository.

Nur bestätigte Informationen als erledigt markieren. Diese Datei ist keine Live-Statusanzeige.

## Manueller Liedtext: Anzeigeabsicherung – zur Prüfung (26.10.2026)
- Branch `fix/untimed-lyrics-timing-guard-20261026` (noch nicht in `main`): ungeprüfte Grobzeiten aus dem Aligner werden bei eigenem Klartext nicht mehr an die Karte ausgegeben.
- Erst `complete` und die vorhandene Mindestabdeckung `exact_enough` geben Karaoke-Zeilen frei. Gute fertige Ergebnisse wie 76/80 bleiben nutzbar.
- Regressionstest für vorläufige und unzuverlässige Fertigergebnisse ergänzt; Version 1.17.2 vorgeschlagen.


## Zusätzliche Liedtextanbieter – PR #5 (26.10.2026)
- Branch `feat/lyrics-fallback-providers-20261026`, PR https://github.com/fab242/ha-spotify-flex-app/pull/5 (nicht in `main`).
- Anbieter-Fallbacks Better Lyrics (TTML, QQ, KuGou) und SyncLRC in `lyrics_providers.py`; an bestehendes `lyricsync.py` angebunden.
- Quelle LRCLIB, Netease und eigene Texte bleiben vorrangig; Version 1.17.3 im PR vorbereitet.
- 6 isolierte Offline-Provider-Tests lokal erfolgreich; GitHub Actions „Lyrics sync regression tests“ für PR #5 erfolgreich (Run 40329229386, 26.10.2026). Live-API-Erfolg nicht bestätigt.

## Taktdaten für Visualisierungen – zur Prüfung (29.10.2026)
- Arbeitsbranch `feature/taktdaten` (noch nicht in `main`), Version 1.17.4.
- `lyricsync` fragt beim Titelwechsel den Takt beim Container ab (alle 15 s, solange er sich verbessern kann) und hält ihn je Titel vor; `player_view` liefert `track.beats`; die Integration zeigt `beat_bpm`, `beat_offset_ms`, `beat_confidence` am Spotify-Flex-Player (`_unrecorded_attributes`).
- Titel ohne Liedtext: `/start` mit `beats_only: true` (nur Takterkennung). Playlist-Beschränkung unverändert.
- Tests: `tests/` 91 grün bis auf den schon vorher fehlschlagenden `test_flexeq.py::test_tap_copies_raw_pcm…` (Umgebung); `tests_ha/` 11 grün (neu: Taktattribute). Ein Zeit-Test in `test_lyricsync.py` war einmal knapp (Wanduhr-Toleranz), danach 4× grün.
- Benötigt flex-lyrics-aligner 1.5.0; mit älterem Container keine Taktdaten, sonst unverändert.
