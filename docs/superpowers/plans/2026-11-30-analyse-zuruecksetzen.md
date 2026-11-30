# Analyse zurücksetzen Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Einzelne Titel oder ganze Playlists lassen sich über die Einstellungsseite von Spotify Flex mit zweistufiger Bestätigung aus der Liedtext-Analyse zurücksetzen.

**Architecture:** Der Aligner bekommt `POST /reset` (löscht gespeicherte Ergebnisse, verwirft laufende Sitzungen, verlangt `confirm`). Spotify Flex bekommt eine Vorschau-/Ausführen-Schnittstelle mit einmaligem Token und einen Bereich auf der Einstellungsseite.

**Tech Stack:** Python 3.12, aiohttp, pytest (`tests_aligner/`, `tests/`), Vanilla-JS (`static/app.js`).

**Spec:** `docs/superpowers/specs/2026-11-30-analyse-zuruecksetzen-design.md`

## Global Constraints

- Aligner-Version 1.6.0 in `flex_lyrics_aligner/config.yaml` und `aligner/__init__.py`; Hinweis in `VENDORED.md`.
- `confirm`-Wert des Aligners genau `"RESET"`; höchstens 500 Titel je Aufruf; Titel-IDs über `valid_track`.
- Token der App: einmalig, 60 s gültig.
- Texte deutsch; Namen und Anzahl stehen in der Nachfrage; Hinweis „Titel müssen neu gehört werden".
- Ein Branch `claude/analyse-zuruecksetzen`, ein PR; Merge und Updates getrennt freigeben.

## Review Focus

- Aufruf ohne oder mit falschem `confirm`: 400, nichts gelöscht.
- Titel ohne gespeicherte Datei: zählt als „nicht vorhanden", kein Fehler.
- Titel mit laufender Sitzung: Sitzung wird verworfen und nicht danach wieder gespeichert.
- Token abgelaufen oder zweimal benutzt: abgelehnt, nichts gelöscht.
- Playlist leer oder unbekannt: klare Meldung, kein Aufruf an den Aligner.

---

### Task 1: Aligner `POST /reset`

**Files:**
- Modify: `flex_lyrics_aligner/aligner/service.py` (Store.delete, Service.reset), `server.py` (Route), `__init__.py`, `config.yaml`, `VENDORED.md`
- Test: `tests_aligner/test_reset.py`

**Interfaces:**
- Produces: `Store.delete(track_id: str) -> bool`; `Service.reset(ids: list[str], confirm: str) -> dict` mit `{"deleted": int, "missing": int, "sessions": int}`, wirft `AlignError(..., 400)` bei falschem `confirm`, mehr als 500 oder leerer Liste.

- [ ] **Step 1: Tests** `test_reset_needs_exact_confirmation`, `test_reset_deletes_stored_result_and_counts_missing`, `test_reset_discards_running_session_without_saving_it` (nach `svc.step()`/`work_off` ist die Datei weiterhin weg), `test_reset_rejects_more_than_500_ids`.
- [ ] **Step 2: Fehlschlag prüfen:** `PYTHONPATH=flex_lyrics_aligner python3 -m pytest tests_aligner/test_reset.py -q` → FAIL.
- [ ] **Step 3: Implementieren.** `Store.delete` löscht die Datei (`missing_ok`). `Service.reset` prüft zuerst alles, nimmt dann unter `self.lock` die Sitzung aus `self.sessions` und aus `self.retired` und löscht erst danach; der Worker darf eine verworfene Sitzung nicht mehr speichern (nicht in `retired` ablegen). Route `@r.post("/reset")` ruft `service.reset` in `asyncio.to_thread`.
- [ ] **Step 4: Bestehen prüfen:** `PYTHONPATH=flex_lyrics_aligner python3 -m pytest tests_aligner -q` → alle grün.
- [ ] **Step 5: Commit** „Aligner 1.6.0: POST /reset".

### Task 2: App – Zurücksetzen und Zwischenspeicher

**Files:**
- Modify: `spotify_flex/rootfs/opt/flex/flex/lyricsync.py` (PlaylistIndex Namen, `LyricSync.reset_preview`, `reset_apply`), `api.py` (Namen der Playlists), `server.py` (zwei Routen)
- Test: `tests/test_lyrics_reset.py`

**Interfaces:**
- Consumes: Aligner `POST /reset` (Task 1) über `AlignerClient.call("POST", "/reset", json_body=…)`.
- Produces: `PlaylistIndex.options() -> list[dict]` (`{"id","name","tracks"}`), `LyricSync.reset_targets() -> dict` (`{"current": {id,name}|None, "playlists": [...]}`), `LyricSync.reset_preview(kind: str, target: str) -> dict` (`{"label","count","token","ttl_s":60}`), `async LyricSync.reset_apply(token: str) -> dict` (`{"deleted","missing","sessions"}`); Routen `GET /api/lyrics/reset/targets`, `POST /api/lyrics/reset` (`{"kind","target"}` → Vorschau; `{"token"}` → ausführen).

- [ ] **Step 1: Tests** `test_preview_gives_label_count_and_token_and_deletes_nothing`, `test_apply_calls_aligner_with_confirm_reset_and_clears_caches`, `test_token_works_once`, `test_expired_token_is_rejected` (Zeit per monkeypatch), `test_unknown_or_empty_playlist_is_rejected_without_aligner_call`, `test_aligner_error_leaves_caches_untouched`.
- [ ] **Step 2: Fehlschlag prüfen:** `python3 -m pytest tests/test_lyrics_reset.py -q` → FAIL.
- [ ] **Step 3: Implementieren.** Playlist-Namen beim Auffrischen mit speichern (Feld `name` je Playlist, bei fehlendem Namen die ID anzeigen). Token als `secrets.token_urlsafe` im Speicher mit Ablaufzeit `time.monotonic()+60`. Beim Ausführen den Aligner mit `{"ids": …, "confirm": "RESET"}` aufrufen, bei Erfolg Takt-Cache, `no_lyrics`-Eintrag und `diag` der Titel leeren; bei Fehler nichts leeren.
- [ ] **Step 4: Bestehen prüfen:** `python3 -m pytest tests -q` → alle grün.
- [ ] **Step 5: Commit** „Spotify Flex: Analyse zurücksetzen (Vorschau, Token, Ausführen)".

### Task 3: Einstellungsseite

**Files:**
- Modify: `spotify_flex/rootfs/opt/flex/static/app.js`, `style.css`
- Test: `tests/test_static_reset.py` (prüft, dass die Seite die Routen und die Texte „Ja, zurücksetzen" und „neu gehört" enthält)

**Interfaces:**
- Consumes: Routen aus Task 2.

- [ ] **Step 1: Test** `test_settings_page_has_reset_section_with_confirmation`.
- [ ] **Step 2: Fehlschlag prüfen** → FAIL.
- [ ] **Step 3: Implementieren.** Bereich „Liedtext-Analyse": Knopf „Aktuellen Titel zurücksetzen" (deaktiviert ohne laufenden Titel), Auswahl der Playlist mit „Playlist zurücksetzen". Beide holen zuerst die Vorschau und zeigen eine Nachfrage mit Name, Anzahl und Hinweis; „Ja, zurücksetzen" sendet das Token, „Abbrechen" verwirft. Danach Meldung mit den Zahlen.
- [ ] **Step 4: Gesamtlauf:** beide Testordner und die Skripte der CI (`.github/workflows`) lokal ausführen → grün.
- [ ] **Step 5: Commit** „Einstellungsseite: Bereich Liedtext-Analyse", PR öffnen.

## Selbstprüfung
Spec-Abdeckung: Aligner-Schnittstelle (T1), App-Schnittstelle mit Token und Namen (T2), Oberfläche mit zweiter Nachfrage (T3), Rollout getrennt freigegeben. Typen und Namen stimmen zwischen den Aufgaben überein.
