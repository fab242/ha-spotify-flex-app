# Nächste Schritte – Spotify Flex App

## Aktuell offen (Stand 20.11.2026)
- [ ] `dynamics_valid` prüfen: liefert flex-lyrics-aligner ≥ 1.5.0 Dynamikdaten für geladene Titel? (Fachauftrag, Repos ha-spotify-flex-app/flex-lyrics-aligner.)
- [ ] HA-Hinweise `via_device`/`async_get_device` in `custom_components/spotify_flex_app/media_player.py` beheben (ab HA 2027.8 relevant; Fachauftrag).
- [ ] `spotify_flex/CHANGELOG.md`: Abschnitt 1.17.6 mit dem nächsten Release auf „veröffentlicht“ ändern.
- [ ] Nächste Version: Auslieferung über Auftrags-PR im MCP-Repo (`ops/jobs/ha-spotify-flex-app.json`) und HA-App-Ausführer; danach HA-Neustart.
- Alle folgenden Abschnitte sind **historisch** (Oktober 2026) und größtenteils erledigt oder durch 1.17.6 überholt.

- [ ] Diesen Einrichtungs-PR überprüfen und nach Freigabe mergen.
- [ ] Fachliche Ziele und aktuellen Arbeitsstand in `PROJECT.md` und `STATUS.md` ergänzen.
- [ ] Schreibtest mit ChatGPT/Codex durchführen und PR/Commit prüfen.
- [ ] Schreibtest mit Claude/Claude Code durchführen und PR/Commit prüfen.
- [ ] Nach dem Merge aktuelle GitHub-Dateien in beiden Systemen abrufen.

## Manuelle Liedtexte: Karaoke-Zeiten absichern
- [ ] PR `fix/untimed-lyrics-timing-guard-20261026` prüfen und Tests/CI bestätigen.
- [ ] Nach separater Merge-Freigabe Spotify Flex 1.17.2 in Home Assistant aktualisieren (Aligner 1.4.3 zuerst auf Unraid).
- [ ] Manuellen Text während Grobanalyse als Klartext und nach gutem Abschluss als getakteten Text prüfen.


## Zusätzliche Liedtextquellen – PR #5
- [ ] PR https://github.com/fab242/ha-spotify-flex-app/pull/5 reviewen (CI-Run 40329229386 erfolgreich).
- [ ] Optional manuell Titel aus EBM/Darkwave/Synthpop testen: korrekte Fassung, Herkunft, synchronisierte Zeilen und bei fehlendem Treffer Fallback.
- [ ] Erst nach gesonderter Merge-Freigabe Version 1.17.3 in Home Assistant bereitstellen.

## Taktdaten (1.17.4)
- [ ] PR prüfen und nach gesonderter Freigabe mergen.
- [ ] Erst flex-lyrics-aligner 1.5.0 auf Unraid, dann App-Update 1.17.4 in HA und HA-Neustart (jeweils gesonderte Freigabe).
- [ ] Prüfen: `beat_bpm`/`beat_offset_ms`/`beat_confidence` am `media_player.spotify_flex_player` bei mehreren Titeln.
