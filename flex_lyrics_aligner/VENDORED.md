# Herkunft des Aligner-Codes

`aligner/` und `requirements.txt` stammen aus `fab242/flex-lyrics-aligner`,
Commit `fec67bc4d1126d2341d650edf21430aff5716cae` (Version 1.5.1). Die Tests liegen in `tests_aligner/`.

Ziel ist, dass der Aligner ohne Unraid direkt als HA-App läuft und über den HA-Store aktualisiert wird.

## Eigene Änderungen ab Version 1.5.2 (nur hier, nicht im alten Repo)

Ab 1.5.2 wird der Aligner-Code in diesem Repository weitergepflegt; das alte Repo bleibt unverändert,
weil dort jeder Push nach `main` einen GHCR-Build startet.

- Sitzungen mit offener Arbeit werden nicht mehr verdrängt: bis zu 8 gleichzeitige Titel
  (`ALIGNER_MAX_SESSIONS`), bei vollem Speicher geht zuerst ein Titel ohne offene Arbeit.
  Vorher (3 Titel) gingen bei langsamer Rechnung die ältesten, noch unfertigen Titel verloren.
- Das Modell läuft einmal pro Titel, alle Zeilen werden aus diesen Ergebnissen ausgeschnitten
  (`ALIGNER_EMISSIONS=0` schaltet auf das alte Verfahren je Zeile zurück).
- Protokoll je Zeile: Audio-Sekunden und Rechenzeit.

## Version 1.5.3

- Erneutes Hören desselben Mitschnitts (gleicher Text, gleiche Länge, gleiche Zeitbasis) übernimmt bereits
  fertige Zeilen aus dem gespeicherten Stand; gerechnet wird nur der Rest. Vorher wurden alle Zeilen neu berechnet.
- `/health` nennt je Sitzung `finished`, `heard_s` und `emissions` (Zustand des Gesamtlaufs: due, not_finished,
  no_line_ready, voc_line, done, failed, off, …). Das Log nennt einmal je Sitzung den Grund, wenn Zeile für Zeile
  gerechnet wird.

## Version 1.6.0

- `POST /reset` mit `{"ids": [...], "confirm": "RESET"}` löscht gespeicherte Ergebnisse und verwirft laufende Sitzungen
  (höchstens 500 Titel je Aufruf). Ohne genau diese Bestätigung antwortet der Aligner mit 400 und löscht nichts.
  Das Audio wird nicht aufbewahrt: Die neue Analyse entsteht erst beim nächsten vollständigen Hören.
