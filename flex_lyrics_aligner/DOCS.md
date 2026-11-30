# Flex Lyrics Aligner

Berechnet für Spotify Flex wortgenaue Liedtextzeiten, Takt und Musikdynamik – direkt auf Home Assistant,
ohne Unraid. Gespeichert werden nur Zeitstempel und Zahlen, kein Audio.

## Einrichten
1. App installieren und starten. Der erste Bau dauert auf einem HA Yellow eine Weile (Textmodell wird geladen).
2. In der App **Spotify Flex** unter Konfiguration `lyrics_aligner_url` auf `http://127.0.0.1:8770` setzen
   und Spotify Flex neu starten.
3. Optional ein `token` hier und denselben Wert als `lyrics_aligner_token` in Spotify Flex eintragen.
   Der Port 8770 ist sonst im Heimnetz ohne Anmeldung erreichbar.

## Optionen
- `threads` (1–4, Standard 2): Rechenkerne für die Analyse. Die Analyse läuft mit niedriger Priorität,
  damit die Wiedergabe Vorrang hat.
- `token`: optionaler gemeinsamer Schlüssel mit Spotify Flex.

## Hinweise
- Status „experimentell“, bis Laufzeit und Speicherbedarf auf dem Yellow gemessen sind.
- Ausgewertet wird nach dem gehörten Titel (Weg A). Ohne Stimmfreistellung.
- Ergebnisse liegen unter `/data/tracks` der App und sind in HA-Sicherungen enthalten.
