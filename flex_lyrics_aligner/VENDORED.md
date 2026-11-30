# Herkunft des Aligner-Codes

`aligner/` und `requirements.txt` sind eine unveränderte Kopie aus `fab242/flex-lyrics-aligner`,
Commit `fec67bc4d1126d2341d650edf21430aff5716cae` (Version 1.5.1). Die Tests liegen in `tests_aligner/`.

Ziel ist, dass der Aligner ohne Unraid direkt als HA-App läuft und über den HA-Store aktualisiert wird.
Änderungen am Aligner-Code bis zur Entscheidung über das alte Repo hier und dort gleich halten.
