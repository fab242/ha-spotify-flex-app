# Spotify Flex – eine App mit Soloist: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Spotify Flex wird eine private App auf dem HA Yellow: Soloist statt go-librespot, die Analyse ist eingebaut, die Karte wird mitgeliefert.

**Aufbau:** Das Projekt läuft in zwei Stufen. **Stufe A** ist eine Wegwerf-Probe (Phase 0) mit drei Toren: Build, Soloist, Analyse. Sie ist unten vollständig ausgearbeitet. **Stufe B** umfasst die Phasen 1 bis 5 und steht hier nur als Fahrplan auf Aufgabenebene. Ihr Detailplan wird erst nach Tor 0 geschrieben, weil wichtige Schnittstellen von den Messwerten abhängen: PipeWire oder PulseAudio, der Weg für den gezielten Start, die Anzahl der Threads und int8 oder nicht.

**Technik:** Debian 13 (aarch64), Python 3.12, OwnTone 29.3 (Quellbuild mit gepinntem SHA), `flex-eq` (C), PipeWire/WirePlumber oder PulseAudio, Spotify Soloist (Laufzeit-Download), onnxruntime und ctc-forced-aligner 1.0.2 (MMS), Home-Assistant-Integration `spotify_flex_app`.

**Spezifikation:** Projektdokument `claude/2026-12-01-spotify-flex-eine-app-design.md` (2. Fassung mit Soloist; freigegeben am 01.12.2026 über Option 1, nur für das Schreiben dieses Plans). Abschnittsnummern wie „8.4“ verweisen darauf.

**Stand des Codes:** ha-spotify-flex-app `c2051ea`. Pfade relativ zum Repo. Seit dem Aufräumen am 01.12. fehlen `flex_lyrics_aligner/` und `tests_aligner/` auf `main`; die Probe holt ihre Kopien mit `git show c2051ea:<pfad>`. Die Karte kommt aus dem archivierten Repo spotify-flex-flow-card (`5eb8929`).

## Global Constraints
- Jeder Live-Schritt und jeder Repo-Schreibschritt braucht eine eigene Freigabe im Wortlaut „Freigeben: <genauer Umfang>“. Die Probe-Branch wird nie gemergt.
- Keine Secrets in Dateien, Commits, Logs oder Chat. Das gilt für den Soloist-API-Schlüssel und die Spotify-Tokens. Fab trägt den Schlüssel selbst als Passwort-Option ein.
- Keine automatische oder stumme Hintergrundwiedergabe zum Analysieren oder Testen. In der Probe läuft Spotify-Ton nur hörbar über die HomePods, solange Fab zuhört. Aufgenommen wird kein Spotify-Audio; die Probe misst nur Pegel und Zeiten.
- Die Analyse-Messung (0c) nutzt nur selbst erzeugtes Testaudio (`tests_aligner/make_song.py`).
- Soloist wird nur von der offiziellen Adresse geladen und weder ins Repo noch in ein weitergegebenes Image gelegt: `https://soloist-builds.spotifycdn.com/soloist_release_arm64.tar.gz`.
- Der WebSocket von Soloist ist nur an `127.0.0.1` gebunden. Port der Probe: `8771`, weil 8770 noch vom Aligner belegt ist.
- Speichergrenze: Das System behält mindestens 1,5 GB verfügbar (`MemAvailable`). Fällt der Wert darunter, bricht die Messung ab.
- Build-Grenze: höchstens 60 min auf dem Yellow.
- Slug, Domain, Entitäts-IDs, Dienstnamen und Kartenname der echten App bleiben unverändert (8.2). Die Probe hat einen eigenen Slug (`spotify_flex_probe`) und berührt `/data` der echten App nicht.
- `.storage` in HA wird nicht direkt bearbeitet. Das Morgenroutine-Skript wird ohne eigenen Auftrag nicht geändert.
- Commits enden mit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` und
  `Claude-Session: https://claude.ai/code/session_018Y4zhJxZWknpyVXh8PSuxx`.

## Review Focus
1. **Soloist läuft während der Wiedergabe ab oder soll aktualisiert werden:** Die Wiedergabe darf nicht abbrechen. Aktualisiert wird nur ohne laufende Wiedergabe, die alte Version bleibt erhalten. Tests in Task A2 und B1.3.
2. **Ohne Schlüssel, mit falschem Schlüssel oder ohne Kopplung:** Die App-Seite zeigt den Grund. Durchsagen über OwnTone gehen trotzdem, denn die Morgenroutine braucht sie. Tests in B1.2 und B1.3.
3. **Zeitsprung auf dem Yellow (NTP) während der Wiedergabe:** Die hörbare Position springt nicht. Die Uhr rechnet monoton, die Wanduhr dient nur zur Umrechnung von Soloist-Zeitstempeln. Tests in A3 (Umrechnung) und B1.4.
4. **Neustart oder Absturz der App während einer Analyse, oder volle Warteschlange:** Die Wiedergabe läuft weiter. Der Auftrag verfällt sichtbar und wird beim nächsten Abspielen neu aufgenommen. Test in B2.2.
5. **Karte wird bei Pause geöffnet, Titelwechsel während des Abos, WebSocket-Neuverbindung:** Die Karte rastet auf den neuen Anker ein, der Punkt bleibt sichtbar und springt nicht rückwärts. Test in B3.1.

---

## Vor Beginn (keine Aufgabe, nur Prüfung)
- [ ] Aktuellen `main` von ai-project-sync lesen. Falls sich Regeln seit `825f3ac` geändert haben, gelten die neuen.
- [ ] Soloist-Doku, Download-Seite und Issue spotify/soloist#15 neu lesen und Änderungen notieren, etwa neue Startoptionen oder eine Lösung für #15.
- [ ] Klären, wie eine lokale App auf den Yellow kommt. Laut `STATUS.md` ging das zuletzt „per Bridge und HA-App-Ausführer“ (MCP-Projekt). Ziel ist `/addons/spotify_flex_probe/`. Ist der Weg unklar: **Blockiert** melden und nicht raten.
- [ ] Freigabe für Stufe A1, A2-Code und A4 einholen. A3 live braucht eine zweite Freigabe, wenn Fab zuhören kann.

## Stufe A – Phase 0, Wegwerf-Probe
Branch: `spike/phase0-soloist` (vom Stand `c2051ea`). Alles liegt unter `probe/`, also außerhalb von `spotify_flex/` und `flex_lyrics_aligner/`. Für die Probe sind nur wenige Tests vorgesehen: nur Logik, die nach Stufe B wandert, bekommt welche.

**Dateien der Probe:**
| Datei | Zweck |
|---|---|
| `probe/config.yaml` | lokale App `spotify_flex_probe`, `host_network: true`, Optionen siehe A1 |
| `probe/Dockerfile` | Debian-13-Build: OwnTone, flex-eq, Audio-Server, Analysepakete, Modell |
| `probe/run.sh` | startet je nach Option `stage` nur das Nötige |
| `probe/vendor/` | Kopien von `spotify_flex/eq/flexeq.c`, `flex_lyrics_aligner/aligner/{engines,beats,text}.py`, `tests_aligner/make_song.py`, `spotify_flex/rootfs/opt/flex/flex/{oauth,api,const}.py` |
| `probe/soloist_fetch.py` | Soloist laden, prüfen, alte Version behalten |
| `probe/soloist_probe.py` | WebSocket-Protokoll, Steuerprüfung, Stille-Erkennung, Zeitmessung, Web-API-Start |
| `probe/analysis_bench.py` | Analyse-Messung mit Testaudio |
| `probe/tests/` | Tests für Fetch, Stille-Erkennung, FXT3, Uhrumrechnung |
| Berichte | `/data/report/*.json` der Probe-App; eine Zusammenfassung zusätzlich im Log |

### Task A1: Probe-Gerüst und Build auf Debian 13 (Tor 0a)

**Dateien:** Create `probe/config.yaml`, `probe/Dockerfile`, `probe/run.sh`, `probe/vendor/*`

**Schnittstellen:**
- Liefert: das Image `spotify_flex_probe` mit `/usr/sbin/owntone`, `/usr/bin/flex-eq`, `pipewire`, `wireplumber`, `pipewire-pulse`, `pulseaudio`, `python3.12` mit `onnxruntime` und `ctc_forced_aligner`, sowie das Modell unter `/models/align/mms-fa.onnx`.
- Optionen: `stage: list(build|soloist|analysis)` (Standard `build`), `audio_backend: list(pipewire|pulse)` (Standard `pipewire`), `soloist_api_key: password?`, `client_id: str?`, `oauth_redirect: str?`, `analysis_threads: str` (Standard `"2,3,4"`).

- [ ] **Schritt 1: `probe/config.yaml` anlegen.** Slug `spotify_flex_probe`, `arch: [aarch64]`, `host_network: true`, `init: false`, ohne Ingress, Optionen und Schema wie oben, `boot: manual`.
- [ ] **Schritt 2: `probe/Dockerfile` anlegen.**
  - Build-Stufe auf `debian:trixie-slim` (per Digest gepinnt, beim Umsetzen ermittelt). Darin OwnTone 29.3 bauen, mit gleicher URL, gleichem SHA256 und gleichen `configure`-Schaltern wie in `spotify_flex/Dockerfile`; die Build-Abhängigkeiten sind die Debian-Entsprechungen der dortigen apk-Liste. Außerdem `flex-eq` mit `gcc -O2 -Wall -Werror … -lm`.
  - Laufzeit auf `python:3.12-slim-trixie` (gepinnt), mit `ffmpeg libsndfile1 libsamplerate0 avahi-daemon dbus pipewire wireplumber pipewire-pulse pulseaudio espeak-ng` und den OwnTone-Laufzeitbibliotheken.
  - `pip install` mit `flex_lyrics_aligner/requirements.txt` (unverändert kopiert) plus `onnx`.
  - Das Modell früh im Build laden, wie im Aligner-Dockerfile (`MmsAligner()` mit `ALIGNER_MODEL_DIR=/models`).
- [ ] **Schritt 3: `probe/run.sh` anlegen.** Optionen aus `/data/options.json` lesen. Bei `stage=build` Versionen ausgeben: `ldd --version | head -1`, `owntone -v`, `pipewire --version`, `pulseaudio --version`, `python3 -c "import onnxruntime, ctc_forced_aligner; print(onnxruntime.__version__)"`, `ls -la /models/align`, `df -h /`. Danach schlafen, ohne Ton- oder Netzwerkdienste zu starten. Die Stufen `soloist` und `analysis` folgen in A3 und A4.
- [ ] **Schritt 4: Commit** auf `spike/phase0-soloist`: `chore(probe): Debian-13-Probe-Gerüst für Phase 0`. Push nur mit Freigabe.
- [ ] **Schritt 5 (live, freigegeben): Probe nach `/addons/spotify_flex_probe/` bringen, App neu einlesen, installieren** (HA baut auf dem Gerät). Build-Dauer stoppen.
- [ ] **Schritt 6: Prüfen.** Starten mit `stage=build` und das Log lesen.
  Bestanden, wenn der Build höchstens 60 min dauert, glibc mindestens 2.38 hat, alle Versionen ausgegeben werden und der Import gelingt. Imagegröße und freien Speicherplatz notieren.
  **Scheitert das Tor:** A2 bis A4 entfallen, weiter mit A5 (neue Entscheidung).

### Task A2: Soloist laden und Version prüfen

**Dateien:** Create `probe/soloist_fetch.py`, `probe/tests/test_soloist_fetch.py`

**Schnittstellen:**
- Liefert `fetch(base: Path, url: str, opener=urllib.request.urlopen) -> dict`. Rückgabe: `{"version": str, "path": str, "kept_previous": bool, "error": str|None}`.
- Ablage: `base/releases/<version>/soloist`, Verweis `base/current`.
- Liefert `run_version(binary: Path) -> str|None` (`<binary> --version`, Zeitgrenze 10 s).
- Diese Logik wandert später nach B1.3.

- [ ] **Schritt 1: Tests schreiben.** Sie nutzen ein Fake-Tarball mit einem Shell-Skript als Binary.
  - `test_new_version_becomes_current`: Das Skript gibt `soloist 1.2.3` aus. Erwartet wird `version == "1.2.3"` und dass `base/current` auf `releases/1.2.3/soloist` zeigt.
  - `test_broken_download_keeps_previous`: `current` zeigt auf 1.2.3, das neue Skript endet mit Code 1. Erwartet werden `error` gesetzt, `current` unverändert und `kept_previous is True`.
  - `test_no_secret_in_output`: Die Umgebung enthält `SOLOIST_KEY=geheim123`. Erwartet wird, dass `"geheim123"` weder in der Rückgabe noch im erfassten stdout/stderr steht.
- [ ] **Schritt 2:** `python -m pytest -q probe/tests/test_soloist_fetch.py` ausführen. Erwartet: FAIL (Modul fehlt).
- [ ] **Schritt 3: `fetch` und `run_version` umsetzen.** Erst nach `base/incoming` laden und entpacken, dann prüfen, danach atomar umhängen (`os.replace` auf einen temporären Verweis). Nichts außerhalb von `base` schreiben. Den Tar-Inhalt auf Pfade prüfen, `..` und absolute Pfade ablehnen. Zusätzlich das Datum des Downloads in `base/releases/<version>/fetched_at` speichern, weil sich das Ablaufdatum vielleicht nicht anders ablesen lässt.
- [ ] **Schritt 4:** Tests ausführen. Erwartet: 3 passed.
- [ ] **Schritt 5: Commit** `feat(probe): Soloist laden, prüfen, alte Version behalten`.

### Task A3: Tonkette und Soloist-Probe (Tor 0b)

**Dateien:** Create `probe/soloist_probe.py`, `probe/tests/test_probe_logic.py`; Modify `probe/run.sh` (Stufe `soloist`)

**Schnittstellen:**
- Verbraucht `soloist_fetch.fetch` und `run_version` aus A2.
- Liefert, als Vorlage für B1:
  - `parse_fxt3(msg: bytes) -> tuple[int, int, bytes]`, also Frames, Zeitstempel in ns (CLOCK_MONOTONIC) und PCM, im Header-Layout von `flexeq.c`.
  - `class SilenceWatch(threshold_dbfs: float = -60.0, hold_s: float = 3.0)` mit `feed(pcm: bytes, mono_ns: int) -> None`, `track_started(mono_ns: int) -> None` und `silent_after_start() -> bool`.
  - `wall_to_mono(wall_ms: int, ref: tuple[int, int]) -> int`, wobei `ref = (time_ns(), monotonic_ns())` gleichzeitig gelesen wird.

- [ ] **Schritt 1: Tests schreiben.**
  - `test_parse_fxt3_roundtrip`: Header wie `flexeq.c` bauen ("FXT3", uint32 Frames, Zeitstempel) und `(512, ts, pcm)` erwarten.
  - `test_silence_after_track_start_flagged`: `track_started(t0)`, dann 4 s Nullen. Erwartet `silent_after_start() is True`.
  - `test_tone_not_flagged`: 4 s Sinus bei −20 dBFS. Erwartet `False`.
  - `test_wall_to_mono_ignores_wall_jump`: Gleiche Wanduhr-Differenz ergibt gleiche monotone Differenz, auch wenn `ref` nach einem simulierten Sprung neu gesetzt wird.
- [ ] **Schritt 2:** Tests ausführen. Erwartet: FAIL.
- [ ] **Schritt 3: Funktionen umsetzen.** Dann Ablauf und `run.sh` für `stage=soloist`:
  1. Audio-Server nach `audio_backend` starten.
     - PipeWire mit WirePlumber und einer Pipe-Senke (`libpipewire-module-pipe-tunnel`, `tunnel.mode=sink`, `pipe.filename=/run/flex/spotify.raw`, s16le, 44100 Hz, 2 Kanäle).
     - PulseAudio mit `module-pipe-sink` und denselben Werten.
  2. `flex-eq /run/flex/spotify.raw /music/spotify /run/flex/eq.conf /run/flex/tap.raw` starten, danach OwnTone (Konfiguration wie in der echten App) und Avahi.
  3. `fetch`, dann Soloist starten: `-n "Home Flex Probe" -k "$KEY" -D /data/soloist/state -C /data/soloist/cache -z 512 -w 127.0.0.1:8771`. Ausgabegerät laut aktueller Doku. Den Schlüssel nur aus der Option lesen und nie ausgeben.
  4. `soloist_probe.py` verbindet sich mit dem WebSocket.
     - Es schreibt alle Ereignisse nach `/data/report/soloist-events.jsonl`, liest den Abgriff, meldet `STUMM: <track>`, wenn `SilenceWatch` anschlägt, und schreibt den Abstand zwischen `position_sync` und Abgriff als Pufferzeit.
     - Befehl `controls`: nacheinander `pause`, `play`, `seek(60000)`, `skip_next`, `skip_prev`, `set_volume(30)`, `add_to_queue` (eine Titel-URI aus der Option). Je Befehl wird innerhalb von 3 s das passende Ereignis erwartet, das Ergebnis landet in `/data/report/controls.json`.
     - Befehl `webapi`: Paste-Anmeldung mit den kopierten `oauth.py`, `api.py` und `const.py` (gleiche `REDIRECT_URI`, Fabs `client_id`). Das Token liegt nur in `/data/probe_token.json`. Dann `api.play(device_id=<Probe>, context_uri=<Playlist>, offset_uri=<3. Titel>, position_ms=30000)`. Erwartet wird ein `track_changed` mit dem 3. Titel und eine Position ab etwa 30 s.
- [ ] **Schritt 4:** Tests ausführen. Erwartet: 4 passed.
- [ ] **Schritt 5: Commit** `feat(probe): Soloist-Tonkette, Steuer- und Stilleprüfung`.
- [ ] **Schritt 6 (live, eigene Freigabe, Fab hört zu, nicht vor oder während der Morgenroutine):**
  1. Alte App stoppen.
  2. Fab trägt den Schlüssel ein und koppelt „Home Flex Probe“ über die Spotify-App.
  3. Probe neu starten. Prüfen, dass sie gekoppelt bleibt.
  4. Mit PipeWire eine Playlist mit mindestens 20 Titeln normal durchlaufen lassen, hörbar.
  5. `controls` und `webapi` ausführen. In der Spotify-App einen Titel mitten in einer Playlist antippen.
  6. Album bis zum Ende laufen lassen und Autoplay beobachten (Ereignis `queue_changed` mit Quelle `autoplay`).
  7. Mit PulseAudio fünf Titelwechsel als Gegenprobe zu #15.
  8. Probe stoppen und die alte App starten. Prüfen, dass `media_player.spotify_flex_player` verfügbar ist.
- [ ] **Schritt 7: Prüfen.** Bestanden, wenn alle folgenden Punkte zutreffen:
  - 20 von 20 Wechseln sind ohne `STUMM`.
  - Die Kopplung übersteht den Neustart.
  - Alle `controls` sind bestätigt.
  - `webapi` startet den richtigen Titel ab etwa 30 s.
  - Die Pufferzeit ist notiert.

  Autoplay, Bitrate und Lautstärkeangleichung werden nur festgehalten. **Scheitert das Tor** (stumm, keine Kopplung, kein gezielter Start), weiter mit A5.

### Task A4: Analyse-Messung (Tor 0c, Speicher)

**Dateien:** Create `probe/analysis_bench.py`, `probe/tests/test_bench.py`; Modify `probe/run.sh` (Stufe `analysis`), `probe/vendor/make_song.py` (zusätzlicher Parameter `--seconds`)

**Schnittstellen:**
- Verbraucht `vendor/engines.MmsAligner` (`emit`, `align_slice`) und `make_song`.
- Liefert `bench(threads: int, model: Path, wav16: np.ndarray, lines: list[dict]) -> dict` in einem eigenen Kindprozess. Rückgabe: `{"threads", "model", "seconds", "peak_rss_mb", "min_mem_available_mb", "mem_available_after_exit_mb", "line_err_ms_mean", "line_err_ms_max"}`.

- [ ] **Schritt 1: Test schreiben.** `test_bench_aborts_below_floor`: Der Speicher-Sampler bekommt `MemAvailable` = 1400 MB. Erwartet wird, dass der Kindprozess beendet wird und `{"aborted": "mem_floor"}` zurückkommt.
- [ ] **Schritt 2:** Test ausführen. Erwartet: FAIL.
- [ ] **Schritt 3: Umsetzen.**
  - `make_song --seconds 240` wiederholt die Zeilenliste bis 240 s und schreibt `truth.json` fortlaufend.
  - Je Lauf ein Kindprozess (`multiprocessing`, `spawn`) mit `ALIGNER_THREADS=<n>`. Im Elternprozess liest ein Sampler alle 0,5 s `/proc/meminfo`. Unter 1500 MB wird der Kindprozess beendet.
  - Gemessen werden die Wanduhrzeit von `emit` plus `align_slice` für alle Zeilen, `ru_maxrss` des Kindes und `MemAvailable` 10 s nach Prozessende. Der Zeilenfehler ergibt sich aus Anfangszeiten gegen `truth.json`.
  - Läufe: fp32 mit 2, 3 und 4 Threads, danach int8 (`onnxruntime.quantization.quantize_dynamic`, Gewichte `QInt8`, Datei `/data/models/mms-fa-int8.onnx`) mit der schnellsten Threadzahl.
- [ ] **Schritt 4:** Test ausführen. Erwartet: 1 passed.
- [ ] **Schritt 5: Commit** `feat(probe): Analyse-Messung mit Testaudio`.
- [ ] **Schritt 6 (live, freigegeben, die alte App läuft weiter):** `stage=analysis` außerhalb von Hörzeiten und Morgenroutine starten. Danach `/data/report/bench.json` lesen.
- [ ] **Schritt 7: Prüfen.** Bestanden, wenn kein Lauf mit `mem_floor` abgebrochen wurde und `mem_available_after_exit_mb` höchstens 100 MB unter dem Wert vor dem Lauf liegt. Das Tempo und den int8-Zeilenfehler gegenüber fp32 nur berichten. int8 kommt nur infrage, wenn der Fehler im Mittel höchstens 50 ms schlechter ist.

### Task A5: Auswertung, Tor-Entscheidung und Aufräumen

**Dateien:** Create im Projekt `claude/<Datum>-phase0-ergebnis.md`

- [ ] **Schritt 1:** Ergebnisdokument schreiben. Darin eine Tabelle je Tor (0a, 0b, 0c) mit Messwert, Grenze und bestanden ja/nein. Dazu PipeWire gegen PulseAudio, Pufferzeit, Autoplay-Verhalten, Analysezeit je Thread-Zahl, int8 gegen fp32 und Imagegröße. Am Ende eine Empfehlung für die offenen Punkte aus 8.4.
- [ ] **Schritt 2:** Fab entscheidet, ob es mit Stufe B weitergeht, oder bei einem gescheiterten Tor, welcher Weg gewählt wird.
- [ ] **Schritt 3 (live, eigene Freigabe):** Probe-App deinstallieren und `/addons/spotify_flex_probe/` entfernen. Die Branch bleibt als Beleg, bis Fab ihre Löschung freigibt.

## Stufe B – Phasen 1 bis 5 (Fahrplan; Detailplan erst nach Tor 0)
Arbeit im App-Repo auf Arbeitsbranches, ein PR je Phase, Merge nur nach Freigabe. Die Spalte „Prüfung“ nennt die Tests, die der Detailplan ausformuliert.

| Aufgabe | Ergebnis | Prüfung |
|---|---|---|
| **B1.1** Basis-Image | `spotify_flex/Dockerfile` und `build.yaml` auf Debian 13 (aus A1); go-librespot, `svc-golibrespot` und `LIBRESPOT_*` in `const.py` entfernen; neue Dienste `svc-audio` und `svc-soloist` | Container-Smoke (`tests/container_smoke`) angepasst |
| **B1.2** Empfänger | `flex/receiver.py`: `Soloist` mit derselben Schnittstelle wie `Librespot` (`status`, `play(uri, skip_to_uri, position)`, `pause`, `playpause`, `next`, `prev`, `seek`, `volume`, `shuffle`, `repeat`, `add_to_queue`, `events`). Mit Kontext oder Position geht `play` über `api.play(device_id, context_uri, offset_uri, position_ms)`, sonst über den WebSocket | `tests/test_receiver.py` mit Fake-WebSocket-Server; Review Focus 2: Durchsage (`announce.py` über OwnTone) geht bei gestopptem Soloist |
| **B1.3** Soloist-Verwaltung | `flex/soloist.py` aus A2: täglich prüfen, nur ohne Wiedergabe aktualisieren, Exit-Code 10 erkennen, HA-Benachrichtigung; Status für die App-Seite (Version, Restlaufzeit, Kopplung) | Tests aus A2 plus: Update während der Wiedergabe wird aufgeschoben (Review Focus 1); fehlender Schlüssel ergibt eine klare Meldung |
| **B1.4** Uhr | `flex/clock.py`: `Anchor(track_id, heard_ms, mono_ns, playing, seq)`; Latenzmessung über OwnTone bleibt; Umrechnung mit `wall_to_mono` aus A3 | Anker bei Pause, Spulen und Titelwechsel; Zeitsprung (Review Focus 3) |
| **B1.5** Optionen | `config.yaml` und `appopts.py` laut 8.8; alte Optionen ohne Fehler übernehmen | `tests/test_appopts.py` |
| **B1.6** Avahi-Flut | Meldung abstellen oder filtern | Log-Probe 10 min ohne Flut |
| **B2.1** Analyse-Kindprozess | `flex/analysis/worker.py`: Kerne aus `flex_lyrics_aligner/aligner/{engines,beats,text}.py` übernehmen, Ablauf nach 8.6, Threads und Modell nach A4 | übernommene Tests aus `tests_aligner/test_logic.py` |
| **B2.2** Warteschlange | `flex/lyricsync.py`: HTTP-Weg entfernen, 1 laufender und 1 wartender Auftrag, niedrige Priorität, Zeitgrenze, OOM-Vorrang | voll, Absturz, Neustart (Review Focus 4) |
| **B2.3** Ergebnisspeicher | `/data/tracks/<id>.json` versioniert, nur fehlende Zeilen ergänzen, lokal zurücksetzen nach Spezifikation vom 30.11. | `tests/test_lyrics_reset.py` angepasst |
| **B2.4** Reiter „Analyse“ | `static/app.js` und API: Zustand, Auftrag, Zähler, Fehler, Diagnose je Titel | `tests/test_static_reset.py` erweitert |
| **B2.5** Import | Einmal-Import aus dem laufenden Aligner (`/lookup`, `/tracks/<id>`) | Test mit Fake-Aligner |
| **B3.1** Integration | WebSocket-Abo für Anker und Dynamik, `media_position` aus dem Anker, `dynamics_*` entfernen, `beat_*` bleibt | Test für Neuverbindung, Pause und Titelwechsel (Review Focus 5); Entitäten und Dienste unverändert |
| **B3.2** Karte | Karte aus `spotify-flex-flow-card` (`dist/…js`, 2161 Zeilen) in die Integration übernehmen und aufteilen; Uhrabweichung per Anfrage/Antwort; ein Feinregler; die Integration lädt die Karte selbst | Browser und Mobil-App; alle heutigen Funktionen laut Checkliste |
| **B4** Umzug | Schritte laut Spezifikation Abschnitt 10, jeder mit Freigabe | Abnahme laut Spezifikation Abschnitt 9 |
| **B5** Aufräumen | Vollständige Ablösung: Aligner-App entfernen, Unraid-Container `flex-lyrics-aligner` stoppen und entfernen, alte Integration `spotify_flex` entfernen (vorher Dashboards und Automationen auf ihre Entitäten prüfen), alte Kartenressource entfernen, Repos archivieren; Ballast laut 8.9; Aligner-Ordner und `repository.yaml` erst nach dem Entfernen der Aligner-App; ai-project-sync-Register | Freigaben je Schritt |

## Selbstprüfung (durchgeführt)
- **Abdeckung:**
  - 0a/0b/0c → A1, A3, A4.
  - 8.4 Soloist → A2, A3, B1.1–B1.3; 8.5 Uhr → A3, B1.4, B3.1.
  - 8.6 Analyse → A4, B2.x; 8.7 Karte → B3.2; 8.8 Optionen → B1.5, B2.4; 8.9 → B1.6, B5.
  - Abschnitt 10 → B4; Übergang und Morgenroutine → Global Constraints und A3 Schritt 6.
- **Bewusst offen bis Tor 0:** genaue Signaturen in Stufe B, die Wahl des Audio-Servers, die Threadzahl und int8.
