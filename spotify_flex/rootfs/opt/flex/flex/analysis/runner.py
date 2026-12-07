"""Warteschlange der Liedtext-Analyse in der App: höchstens ein laufender und ein wartender Auftrag.

Jeder Auftrag läuft als Kindprozess ``python -m flex.analysis.worker`` (niedrigste Priorität, bevorzugtes
OOM-Opfer). Das gehörte Audio bleibt im Speicher und geht nur über stdin an das Kind; es wird nie auf die
Platte geschrieben. Ein Absturz, eine Zeitüberschreitung oder Speichermangel beenden nur das Kind: der
Auftrag gilt dann als gescheitert, der wartende startet danach. Nach außen dringt keine Ausnahme.

Vor dem Start entscheidet ``plan`` wie früher ``Service.start`` des Analyse-Containers, ob ein Titel schon
fertig ist, nur noch den Takt braucht oder ganz ausgewertet wird."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import struct
import sys
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .versions import BEATS_VERSION
from .store import AlignError, Store, merge_record, public_track_result, valid_track

_LOGGER = logging.getLogger("flex.analysis")

MODEL_PATH = "/models/align/mms-fa.onnx"
WORKDIR = "/opt/flex"
MAX_BODY_BYTES = 192 * 1024 * 1024     # größerer Auftrag wird abgelehnt, bevor ein Kind startet
MIN_TIMEOUT_S = 300
TIMEOUT_PER_AUDIO_S = 6                 # Zeitgrenze = max(300 s, 6 × Audiosekunden × max(1, 3 / Threads))
AUDIO_BYTES_PER_S = 44100 * 4           # 44,1 kHz Stereo s16le
MAX_ERRORS = 5
RESET_MAX = 500
RESET_TOKEN_TTL_S = 60


def read_meminfo_mb(path: str = "/proc/meminfo") -> int:
    """MemAvailable in MB; -1, wenn nicht lesbar (dann wird nichts beendet)."""
    try:
        with open(path, encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return -1


def encode_fxa1(meta: dict, pieces: list[tuple[int, bytes]]) -> bytes:
    """FXA1 | uint32 Länge | JSON | wiederholt: int64 pos_ms, uint32 Länge, PCM."""
    m = json.dumps(meta, ensure_ascii=False).encode()
    out = [b"FXA1", struct.pack("<I", len(m)), m]
    for pos, pcm in pieces:
        out += [struct.pack("<qI", int(pos), len(pcm)), pcm]
    return b"".join(out)


def _worth_retry(stored: dict) -> bool:
    """Fertig, aber kaum eine Zeile getroffen: beim nächsten Durchlauf erneut versuchen."""
    total = stored.get("total") or 0
    return bool(total and (stored.get("aligned") or 0) < 0.5 * total)


def plan(stored: dict | None, meta: dict) -> dict | None:
    """Was ist mit diesem Mitschnitt noch zu tun? None = schon fertig; sonst die Metadaten für das Kind
    (mit ``beats_only``, wenn nur der Takt fehlt). Regeln aus ``Service._start_locked`` (c2051ea), ohne Dynamik."""
    meta = {k: v for k, v in meta.items() if k != "dynamics_only"}
    duration = int(meta.get("duration_ms") or 0)
    revision = int(meta.get("mapping_revision") or 0)
    lines = list(meta.get("lines") or [])
    saved_beats = (stored or {}).get("beats") or {}
    has_beats = bool((saved_beats.get("version") or 0) >= BEATS_VERSION
                     and saved_beats.get("duration_ms") == duration
                     and saved_beats.get("mapping_revision") == revision)
    beats_job = None if has_beats else dict(meta, beats_only=True)
    if meta.get("beats_only") or not lines:
        return beats_job
    # fertig gilt nur für denselben Text, dieselbe Länge und mindestens dieselbe Zeitbasis
    if (stored and stored.get("complete")
            and [l.get("text") for l in stored.get("lines") or []] == [l.get("text") for l in lines]
            and stored.get("duration_ms") == duration
            and int(stored.get("mapping_revision") or 0) >= revision
            and not _worth_retry(stored)):
        return beats_job
    return meta


COVER_TOLERANCE_MS = 100     # so große Lücken zwischen Stücken gelten noch als lückenlos
OPEN_LINE_MAX_MS = 4000      # Fenster einer offenen Zeile: bis zur nächsten Zeile, höchstens so lang


def covers_open_line(stored: dict, pieces: list[tuple[int, bytes]]) -> bool:
    """Deckt der neue Mitschnitt das Fenster mindestens einer offenen Zeile des gespeicherten Ergebnisses
    lückenlos ab? Nur dann lohnt eine neue Liedtext-Analyse desselben Titels.

    Fenster je offener Zeile: [t, min(nächste Zeile, t + 4 s)] plus gespeicherter Versatz, begrenzt auf die
    Titellänge. Zeilen ohne Zeit (Text ohne Zeitstempel) lassen sich nicht prüfen und zählen als abgedeckt."""
    off = stored.get("offset_ms") or 0
    duration = stored.get("duration_ms") or 0
    lines = stored.get("lines") or []
    spans = sorted((int(pos), int(pos) + len(pcm) / AUDIO_BYTES_PER_S * 1000) for pos, pcm in pieces if pcm)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + COVER_TOLERANCE_MS:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for i, line in enumerate(lines):
        if line.get("state") != "open":
            continue
        t = line.get("t")
        if t is None:
            return True
        nxt = next((l.get("t") for l in lines[i + 1:] if l.get("t") is not None), None)
        end = min(nxt, t + OPEN_LINE_MAX_MS) if nxt is not None else t + OPEN_LINE_MAX_MS
        a, b = max(0, t + off), min(duration, end + off)
        if b <= a:
            continue                     # Fenster liegt außerhalb des Titels: kein Audio kann es abdecken
        if any(lo <= a + COVER_TOLERANCE_MS and b - COVER_TOLERANCE_MS <= hi for lo, hi in merged):
            return True
    return False


def _nothing_new(stored: dict | None, meta: dict, pieces: list[tuple[int, bytes]] | None) -> bool:
    """Gespeichertes Ergebnis unvollständig, aber derselbe Titel (Text, Länge, Zeitbasis), kein neuer Versuch
    fällig und der neue Mitschnitt deckt keine offene Zeile ab: eine neue Liedtext-Analyse brächte nichts."""
    if not stored or stored.get("complete") or meta.get("beats_only"):
        return False
    if not any(l.get("state") == "open" for l in stored.get("lines") or []):
        return False        # unvollständig ohne offene Zeile (z. B. Gegenprobe offen): ein neuer Lauf kann es klären
    return ([l.get("text") for l in stored.get("lines") or []] == [l.get("text") for l in meta.get("lines") or []]
            and stored.get("duration_ms") == int(meta.get("duration_ms") or 0)
            and int(stored.get("mapping_revision") or 0) == int(meta.get("mapping_revision") or 0)
            and not _worth_retry(stored)
            and not covers_open_line(stored, pieces or []))


@dataclass(eq=False)
class _Job:
    track_id: str
    meta: dict
    pieces: list[tuple[int, bytes]] | None
    size: int                               # Länge des FXA1-Auftrags in Bytes
    audio_s: float
    discarded: bool = False                 # zurückgesetzt: Ergebnis nicht speichern


# Unter so viel freiem Arbeitsspeicher (MemAvailable) wird die Analyse beendet bzw. nicht gestartet.
# 1500 MB ließ auf dem Yellow (≈7,8 GB, HA Core + Whisper ≈ 2 GB) zu wenig Spielraum (b7). Wird es enger,
# beendet der Kernel zuerst den Kindprozess (oom_score_adj 1000), nicht die Wiedergabe.
MEM_FLOOR_MB = 1000


class AnalysisRunner:
    def __init__(self, store: Store, threads: int,
                 spawn: Callable[..., Awaitable[Any]] = asyncio.create_subprocess_exec,
                 mem_available: Callable[[], int] = read_meminfo_mb, floor_mb: int = MEM_FLOOR_MB, *,
                 model_path: str = MODEL_PATH, poll_s: float = 1.0, kill_grace_s: float = 3.0,
                 max_body_bytes: int = MAX_BODY_BYTES, now: Callable[[], float] = time.monotonic) -> None:
        self.store = store
        self.threads = max(1, min(4, int(threads or 3)))   # Option fehlt/leer: Standard 3
        self.model_path = model_path
        self.floor_mb = floor_mb
        self.poll_s = poll_s
        self.kill_grace_s = kill_grace_s
        self.max_body_bytes = max_body_bytes
        self._spawn = spawn
        self._mem = mem_available
        self._now = now
        self.running: _Job | None = None
        self.waiting: _Job | None = None
        self.done = self.dropped = self.failed = 0
        self.skipped = 0                                  # unveränderter Titel, Mitschnitt brachte nichts Neues
        self.last_errors: deque[dict] = deque(maxlen=MAX_ERRORS)   # neuester zuerst
        self.min_mem_available_mb: int | None = None
        self._task: asyncio.Task | None = None
        self._spawning: asyncio.Future | None = None   # Kind wird gerade gestartet
        self._proc: Any = None                          # laufendes Kind (für stop())
        self._comm: asyncio.Future | None = None        # stdin/stdout-Austausch mit dem Kind
        self._closed = False
        self._reset_tokens: dict[str, tuple[float, tuple[str, ...]]] = {}

    # ------------------------------------------------------------- Aufträge
    def submit(self, track_id: str, meta: dict, pieces: list[tuple[int, bytes]]) -> str:
        """Auftrag einreihen: ``running`` (startet), ``waiting``, ``replaced`` (ersetzt den Wartenden)
        oder ``dropped`` (Dienst beendet)."""
        meta = dict(meta, track_id=track_id)
        head = len(json.dumps(meta, ensure_ascii=False).encode())
        audio = sum(len(p) for _, p in pieces)
        job = _Job(track_id, meta, pieces, 8 + head + 12 * len(pieces) + audio, audio / AUDIO_BYTES_PER_S)
        if self._closed:
            self.dropped += 1
            return "dropped"
        if self.running is None:
            self.running = job
            self._task = asyncio.ensure_future(self._loop())
            return "running"
        state = "waiting"
        if self.waiting is not None:
            self.dropped += 1
            _LOGGER.info("Liedtext-Analyse: %s verworfen (ersetzt durch %s)", self.waiting.track_id, track_id)
            state = "replaced"
        self.waiting = job
        return state

    async def _loop(self) -> None:
        while self.running is not None:
            job = self.running
            try:
                await self._run(job)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - nichts darf die Wiedergabe stören
                self._fail(job, f"{type(err).__name__}: {err}")
            job.pieces = None
            self.running, self.waiting = self.waiting, None
        self._task = None

    def _fail(self, job: _Job, reason: str) -> None:
        self.failed += 1
        self.last_errors.appendleft({"track_id": job.track_id, "reason": reason, "at": int(time.time())})
        _LOGGER.warning("Liedtext-Analyse: %s gescheitert: %s", job.track_id, reason)

    async def _run(self, job: _Job) -> None:
        stored = self.store.get(job.track_id)
        meta = plan(stored, job.meta)
        if meta is None:
            _LOGGER.info("Liedtext-Analyse: %s ist schon fertig", job.track_id)
            return
        if _nothing_new(stored, meta, job.pieces):
            if plan(stored, dict(meta, beats_only=True)) is None:      # Takt schon bekannt: nichts zu tun
                self.skipped += 1
                _LOGGER.info("Liedtext-Analyse: %s übersprungen (Aufnahme deckt keine offene Zeile ab)",
                             job.track_id)
                return
            meta = dict(meta, beats_only=True)                         # nur der Takt fehlt noch
            _LOGGER.info("Liedtext-Analyse: %s nur Takt (Aufnahme deckt keine offene Zeile ab)", job.track_id)
        if job.size > self.max_body_bytes:
            self._fail(job, f"Auftrag zu groß ({job.size // 2**20} MiB, höchstens "
                            f"{self.max_body_bytes // 2**20} MiB)")
            return
        if not os.path.exists(self.model_path):
            self._fail(job, "Modell fehlt")     # sonst würde das Kind versuchen, das Modell zu laden
            return
        mem = self._mem()
        if 0 <= mem < self.floor_mb:             # gar nicht erst starten (und keinen Auftrag bauen)
            self._fail(job, f"Speicher: nur {mem} MB frei (Grenze {self.floor_mb} MB), nicht gestartet")
            return
        body = encode_fxa1(meta, job.pieces)
        job.pieces = None
        # Weniger Threads = langsamer: unter 3 Threads wächst die Grenze entsprechend
        timeout = max(MIN_TIMEOUT_S, TIMEOUT_PER_AUDIO_S * job.audio_s * max(1.0, 3 / max(1, self.threads)))
        spawning = self._spawning = asyncio.ensure_future(self._spawn(
            sys.executable, "-m", "flex.analysis.worker",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            cwd=WORKDIR, env={"ANALYSIS_THREADS": str(self.threads), "ANALYSIS_MODEL": self.model_path,
                              "PYTHONUNBUFFERED": "1", "PATH": os.environ.get("PATH", "")}))
        proc = await asyncio.shield(spawning)   # Abbruch hier: stop() wartet den Start ab und beendet das Kind
        self._spawning, self._proc = None, proc
        box = [body]
        del body
        comm = self._comm = asyncio.ensure_future(self._talk(proc, box))   # gibt das Audio nach dem Schreiben frei
        reason = None
        try:
            deadline = self._now() + timeout
            while not comm.done():
                mem = self._mem()
                if mem >= 0:
                    if self.min_mem_available_mb is None or mem < self.min_mem_available_mb:
                        self.min_mem_available_mb = mem
                    if mem < self.floor_mb:
                        reason = f"Speicher: nur {mem} MB frei (Grenze {self.floor_mb} MB)"
                        break
                if self._now() >= deadline:
                    reason = f"Zeitgrenze ({timeout:.0f} s) überschritten"
                    break
                await asyncio.wait({comm}, timeout=self.poll_s)
        finally:
            if not comm.done():
                comm.cancel()
            await asyncio.gather(comm, return_exceptions=True)
            if proc.returncode is None:         # auch nach einem unerwarteten Fehler im Austausch
                await self._kill(proc)
            self._proc = self._comm = None
        if reason:
            self._fail(job, reason)
            return
        out = comm.result()
        code = proc.returncode
        if code is not None and code < 0:
            self._fail(job, f"Analyse abgebrochen (Signal {-code})")
            return
        try:
            res = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
        except (ValueError, IndexError):
            res = None
        if not isinstance(res, dict) or code != 0 or "error" in res:
            err = res.get("error") if isinstance(res, dict) else None
            self._fail(job, str(err) if err else f"Analyse ohne Ergebnis (Exit {code})")
            return
        if res.get("track_id") != job.track_id:
            self._fail(job, "Ergebnis gehört zu einem anderen Titel")
            return
        if job.discarded:
            _LOGGER.info("Liedtext-Analyse: %s wurde zurückgesetzt, Ergebnis verworfen", job.track_id)
            return
        self.store.put(merge_record(self.store.get(job.track_id), res))
        self.done += 1
        _LOGGER.info("Liedtext-Analyse: %s fertig (%s von %s Zeilen)", job.track_id,
                     res.get("aligned"), res.get("total"))

    @staticmethod
    async def _talk(proc: Any, box: list[bytes]) -> bytes:
        """Auftrag auf stdin schreiben, danach keine Referenz mehr halten; stdout bis zum Ende lesen.
        (``communicate`` hielte das Audio bis zum Ende des Kindes fest.)"""
        reader = asyncio.ensure_future(proc.stdout.read())
        try:
            try:
                data = box.pop()
                proc.stdin.write(data)
                del data
                await proc.stdin.drain()
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass                            # Kind schon beendet: Grund steht im Exit-Code
            out = await reader
            await proc.wait()
            return out or b""
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def _kill(self, proc: Any) -> None:
        """Erst höflich beenden, nach kurzer Frist hart."""
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), self.kill_grace_s)
        except ProcessLookupError:
            pass
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()

    async def stop(self) -> None:
        """Beim Beenden: laufendes Kind beenden, Wartenden verwerfen, nichts speichern."""
        self._closed = True
        if self.waiting is not None:
            self.dropped += 1
            self.waiting = None
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._reap()
        if self.running is not None:
            self.running.pieces = None
            self.running = None

    async def _reap(self) -> None:
        """Nach dem Abbruch übrig Gebliebenes hart beenden: ein Kind, das gerade startete oder dessen
        höfliches Beenden unterbrochen wurde, und den Austausch mit ihm."""
        spawning, self._spawning = self._spawning, None
        if spawning is not None:
            try:
                self._proc = await spawning
            except Exception:  # noqa: BLE001 - Start gescheitert: kein Kind
                pass
        comm, self._comm = self._comm, None
        if comm is not None:
            comm.cancel()
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
        if comm is not None:
            await asyncio.gather(comm, return_exceptions=True)

    # ------------------------------------------------------------- Abfragen
    def track(self, track_id: str) -> dict | None:
        try:
            return public_track_result(self.store.get(track_id))
        except AlignError:
            return None

    async def lookup(self, ids: list[str]) -> dict[str, dict]:
        """Kurzstand vieler Titel; liest Dateien und gibt dabei alle 50 Titel die Ereignisschleife frei."""
        have = self.store.ids()
        out = {}
        for n, i in enumerate(ids, 1):
            if n % 50 == 0:
                await asyncio.sleep(0)
            if i in have:
                r = self.track(i) or {}
                out[i] = {"aligned": r.get("aligned", 0), "total": r.get("total", 0),
                          "complete": r.get("complete", False)}
        return out

    def reset(self, ids: list[str], confirm: str | None) -> dict:
        """Ergebnisse und Aufträge der Titel verwerfen. Ohne ``confirm`` gibt es nur ein einmaliges Token
        (60 s, nur für genau diese Titel); erst mit diesem Token wird gelöscht."""
        ids = [valid_track(str(i)) for i in ids or []]
        if not ids or len(ids) > RESET_MAX:
            raise AlignError(f"Zurücksetzen: 1 bis {RESET_MAX} Titel je Aufruf.")
        now = self._now()
        self._reset_tokens = {k: v for k, v in self._reset_tokens.items() if v[0] > now}
        if confirm is None:
            token = secrets.token_urlsafe(16)
            self._reset_tokens[token] = (now + RESET_TOKEN_TTL_S, tuple(ids))
            return {"confirm": token, "count": len(ids), "ttl_s": RESET_TOKEN_TTL_S}
        entry = self._reset_tokens.pop(str(confirm), None)
        if not entry or entry[1] != tuple(ids):
            raise AlignError("Zurücksetzen braucht die Bestätigung.")
        gone, dropped = set(ids), 0
        if self.waiting is not None and self.waiting.track_id in gone:
            self.waiting, dropped = None, dropped + 1
        if self.running is not None and self.running.track_id in gone and not self.running.discarded:
            self.running.discarded, dropped = True, dropped + 1
        deleted = sum(1 for tid in ids if self.store.delete(tid))
        _LOGGER.info("Zurückgesetzt: %d gelöscht, %d nicht vorhanden, %d Aufträge verworfen",
                     deleted, len(ids) - deleted, dropped)
        return {"deleted": deleted, "missing": len(ids) - deleted, "sessions": dropped}

    def state(self) -> dict:
        return {"running": self.running.track_id if self.running else None,
                "waiting": self.waiting.track_id if self.waiting else None,
                "done": self.done, "dropped": self.dropped, "failed": self.failed, "skipped": self.skipped,
                "last_errors": list(self.last_errors), "min_mem_available_mb": self.min_mem_available_mb}
