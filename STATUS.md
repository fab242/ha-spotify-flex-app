# Status – Spotify Flex App

**Stand: 2026-10-24**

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
