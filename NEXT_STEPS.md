# Nächste Schritte – Spotify Flex App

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
