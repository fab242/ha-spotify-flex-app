# Nächste Schritte – Spotify Flex App

Stand 01.12.2026. Maßgeblich ist der Umsetzungsplan unter `docs/superpowers/plans/`.

- [ ] Phase 0 Teil 1: Probe-App (Zweig `spike/phase0-soloist`) über die App-Quelle installieren, Debian-13-Build messen, Analyse mit Testaudio messen.
- [ ] Phase 0 Teil 2: Soloist-Test (Kopplung, 20 Titelwechsel, Steuerung, gezielter Start) – Fab legt vorher den Soloist-API-Schlüssel an.
- [ ] Nach Tor 0: Detailplan für Phase 1–5 schreiben.
- [ ] Ruleset `main-protection`: Pflichtcheck `release-tools` später in einen sprechenden Namen umbenennen (Fab, Einstellung im Repo) und `checks.yml` anpassen.
- [ ] Karte (`www/card.js`, übernommen aus 2.8.8): Die Farbübergangs-Properties `--sf-bg`/`--sf-hi`/`--sf-lo`/`--sf-lo2` werden nie registriert (`CSS.registerProperty` greift auf die spätere Konstante `CSS` zu, TDZ-Fehler wird verschluckt); später mit `window.CSS.registerProperty` beheben.
- [ ] Fachlich offen aus 1.18.0: HA-Hinweise `via_device`/`async_get_device` (im Neubau beheben).
