# Nächste Schritte – Spotify Flex App

Stand 10.12.2026 (2.0.0).

- [ ] 2.0.0 in Home Assistant installieren (App-Backup vorher), Fab startet danach die Morgenroutine einmal von Hand.
- [ ] Nach bestandener Probe `input_boolean.morgenroutine_bereit` einschalten (eigene Freigabe; das Skript bleibt unverändert).
- [ ] OwnTone-Neustart am Ende einer Durchsage untersuchen (zuerst nur lesend).
- [ ] Veraltete HA-Aufrufe in `media_player.py` beheben (vor HA 2027.8).
- [ ] Phase 5: Branch `spike/phase0-soloist` löschen, Doku kürzen, `netheal` entfernen, `build.yaml` aufräumen, Unraid-Container `flex-lyrics-aligner` prüfen, `ai-project-sync` aktualisieren.
- [ ] Ruleset `main-protection`: Pflichtcheck `release-tools` später in einen sprechenden Namen umbenennen (Fab, Einstellung im Repo) und `checks.yml` anpassen.
- [ ] Titel mit fehlgeschlagenen Zeilen beobachten (z. B. „Shake It Out“, 15 von 58 Zeilen).
