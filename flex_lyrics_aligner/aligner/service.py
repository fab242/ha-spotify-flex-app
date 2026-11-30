"""Sitzungen verwalten, Ergebnisse speichern, im Hintergrund rechnen."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import beats as beat_detect
from . import dynamics
from .session import Aligner, Separator, Session

_LOGGER = logging.getLogger("aligner")
TRACK_ID = re.compile(r"^[A-Za-z0-9]{8,40}$")
MAX_SESSIONS = int(os.environ.get("ALIGNER_MAX_SESSIONS", "8"))   # gleichzeitig offene Titel (je ~10 MB Audio je Minute)
SESSION_IDLE = 15 * 60       # s ohne neues Audio -> Sitzung abschließen
RESULT_VERSION = 1


class AlignError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def valid_track(track_id: str) -> str:
    if not TRACK_ID.match(track_id or ""):
        raise AlignError("Ungültige Titel-ID.")
    return track_id


class Store:
    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, track_id: str) -> Path:
        return self.dir / f"{valid_track(track_id)}.json"

    def get(self, track_id: str) -> dict | None:
        p = self._path(track_id)
        try:
            return json.loads(p.read_text()) if p.exists() else None
        except ValueError:
            return None

    def put(self, data: dict) -> None:
        p = self._path(data["track_id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(p)

    def ids(self) -> set[str]:
        return {p.stem for p in self.dir.glob("*.json")}

    def delete(self, track_id: str) -> bool:
        """Gespeichertes Ergebnis löschen. True = es gab eines."""
        p = self._path(track_id)
        existed = p.exists()
        p.unlink(missing_ok=True)
        return existed


def better_beats(a: dict | None, b: dict | None) -> dict | None:
    """Das Taktergebnis mit mehr gehörtem Audio (bei Gleichstand das neuere) behalten."""
    if not a or (a.get("version") or 0) < beat_detect.VERSION:
        return b or a
    if not b:
        return a
    # An old beat curve from another capture identity must not win by coverage.
    if (b.get("duration_ms") is not None and
            b.get("mapping_revision") is not None and
            (a.get("duration_ms") != b["duration_ms"] or
             a.get("mapping_revision") != b["mapping_revision"])):
        return b
    return b if (b.get("covered_ms") or 0) >= (a.get("covered_ms") or 0) else a


def _dynamics_complete(value: dict | None) -> bool:
    """Only verified full 100-ms coverage can replace a different-duration analysis."""
    if not value or value.get("version") != dynamics.VERSION:
        return False
    duration = value.get("duration_ms")
    if not isinstance(duration, int) or duration < 0:
        return False
    frames = value.get("frames") or []
    expected = duration // dynamics.HOP_MS
    return (len(frames) == expected and
            all(f[0] == i * dynamics.HOP_MS for i, f in enumerate(frames)))


def _same_dynamics_identity(a: dict, b: dict) -> bool:
    return (a.get("duration_ms") == b.get("duration_ms") and
            int(a.get("mapping_revision") or 0) == int(b.get("mapping_revision") or 0))


def _reconcile_onsets(frames: list, start_ms: int | None = None,
                      end_ms: int | None = None) -> list:
    """Recalculate bass rises across newly joined boundaries, but never across holes."""
    by_time = {int(f[0]): f for f in frames}
    result = []
    for t in sorted(by_time):
        f = list(by_time[t])
        previous = by_time.get(t - dynamics.HOP_MS)
        f[3] = dynamics.onset(f[1], previous[1] if previous else None)
        if start_ms is None or start_ms <= t < end_ms:
            result.append(f)
    return result


def merge_dynamics(old: dict | None, new: dict | None,
                   from_ms: int | None = None, to_ms: int | None = None) -> dict | None:
    """Merge the same capture identity, or select the authoritative revision.

    A newer mapping revision wins even if the requested window contains no frames.
    Windowed joins retain one preceding frame for correct boundary onset.
    """
    if not old and not new:
        return None
    if not new or new.get("version") != dynamics.VERSION:
        selected = old
    elif not old or old.get("version") != dynamics.VERSION:
        selected = new
    else:
        old_rev = int(old.get("mapping_revision") or 0)
        new_rev = int(new.get("mapping_revision") or 0)
        if old.get("duration_ms") is not None and new.get("duration_ms") is not None \
                and old["duration_ms"] != new["duration_ms"]:
            selected = new if new_rev >= old_rev and _dynamics_complete(new) else old
        elif old_rev > new_rev:
            selected = old
        elif new_rev > old_rev:
            selected = new  # Even a blank window must not fall back to old timebase.
        else:
            selected = None
    if selected is not None:
        if from_ms is None:
            return selected
        result = dict(selected)
        result["frames"] = [f for f in selected.get("frames", [])
                            if from_ms <= f[0] < to_ms]
        return result

    # Two analyses share the same duration and capture mapping revision.
    lower = max(0, from_ms - dynamics.HOP_MS) if from_ms is not None else None
    def window_frames(value: dict) -> list:
        frames = value.get("frames", [])
        if lower is None:
            return frames
        return [f for f in frames if lower <= f[0] < to_ms]

    frames = {int(f[0]): f for f in window_frames(old)}
    frames.update((int(f[0]), f) for f in window_frames(new))
    out = dict(new)
    out["frames"] = _reconcile_onsets(list(frames.values()), from_ms, to_ms)
    if from_ms is None:
        out["covered_frames"] = len(frames)
    else:
        # Retain total coverage even for a narrow response.
        out["covered_frames"] = len({f[0] for f in old.get("frames", [])} |
                                    {f[0] for f in new.get("frames", [])})
    out["updated_at_ms"] = max(old.get("updated_at_ms") or 0,
                               new.get("updated_at_ms") or 0) or None
    return out


def attach_dynamics(base: dict | None, new: dict | None) -> dict:
    """Published capture plus at most one pending capture, with explicit precedence."""
    out = dict(base or {})
    if not new or new.get("version") != dynamics.VERSION:
        return out
    primary = out.get("dynamics")
    pending = out.get("dynamics_pending")
    rev = int(new.get("mapping_revision") or 0)
    primary_rev = int((primary or {}).get("mapping_revision") or 0)
    pending_rev = int((pending or {}).get("mapping_revision") or 0)
    if primary and rev < primary_rev:
        return out
    if pending and rev < pending_rev:
        return out
    # A new authoritative mapping for the same duration invalidates the
    # previous curve immediately, even before any PCM frames arrive.
    # Different-duration captures still require full coverage before promotion.
    if (primary and rev > primary_rev
            and primary.get("duration_ms") == new.get("duration_ms")
            and not new.get("frames")):
        out["dynamics"] = dict(new)
        out.pop("dynamics_pending", None)
        return out
    if (primary and _dynamics_complete(primary)
            and _same_dynamics_identity(primary, new)
            and not _dynamics_complete(new)):
        return out
    if primary and _same_dynamics_identity(primary, new):
        combined = merge_dynamics(primary, new)
        if not _dynamics_complete(primary) or _dynamics_complete(combined):
            out["dynamics"] = combined
        return out
    if pending and _same_dynamics_identity(pending, new):
        candidate = merge_dynamics(pending, new)
    elif pending:
        if not _dynamics_complete(new):
            _LOGGER.warning("Rejected competing incomplete dynamics capture: duration=%s revision=%s",
                            new.get("duration_ms"), rev)
            return out
        if rev <= pending_rev or (primary and rev <= primary_rev):
            _LOGGER.warning("Rejected competing dynamics capture with non-increasing revision")
            return out
        candidate = new
    else:
        candidate = new
    if _dynamics_complete(candidate):
        out["dynamics"] = candidate
        out.pop("dynamics_pending", None)
    else:
        if primary and not _dynamics_complete(primary) and _same_dynamics_identity(primary, candidate):
            out["dynamics"] = merge_dynamics(primary, candidate)
        elif not primary and not pending:
            out["dynamics"] = candidate
        else:
            out["dynamics_pending"] = candidate
    return out


def beats_for_capture(old: dict | None, new: dict | None,
                      duration_ms: int, mapping_revision: int) -> dict | None:
    """Never publish an old beat grid under another capture identity."""
    def compatible(value: dict | None) -> dict | None:
        if (value and value.get("duration_ms") == duration_ms
                and value.get("mapping_revision") == mapping_revision):
            return value
        return None

    return better_beats(compatible(old), compatible(new))


def with_beats(base: dict | None, beats: dict | None, track_id: str) -> dict:
    """Takt in einen gespeicherten Datensatz übernehmen, ohne Liedtextdaten anzutasten."""
    out = dict(base) if base else {"track_id": track_id, "lines": [], "aligned": 0, "total": 0, "complete": False,
                                   "beats_only": True}
    out["beats"] = better_beats(out.get("beats"), beats)
    return out


def _valid_done_words(line: dict, duration_ms: int) -> bool:
    """Check the stored word-time schema (s/e in milliseconds)."""
    if line.get("state") != "done":
        return False
    words = line.get("words")
    if not isinstance(words, list) or not words:
        return False
    last_end = -1
    for word in words:
        if not isinstance(word, dict):
            return False
        start, end = word.get("s"), word.get("e")
        if (type(start) is not int or type(end) is not int
                or not 0 <= start <= end <= duration_ms or start < last_end):
            return False
        last_end = end
    return True


def merge(old: dict | None, new: dict) -> dict:
    """Merge lyrics only within a capture; select complete new captures atomically."""
    if old is None:
        return new
    old_lines = old.get("lines") or []
    new_lines = new.get("lines") or []
    same_text = ([line.get("text") for line in old_lines] ==
                 [line.get("text") for line in new_lines])
    old_rev = int(old.get("mapping_revision") or 0)
    new_rev = int(new.get("mapping_revision") or 0)
    same_capture = (old.get("duration_ms") == new.get("duration_ms")
                    and old_rev == new_rev)
    if not same_capture or not same_text:
        # A changed duration or lyrics text defines a new capture. Never carry
        # old word timestamps or beats across its timebase.
        if new_rev < old_rev:
            base = dict(old)
        elif new_rev > old_rev:
            old_good = old.get("aligned") or 0
            new_good = new.get("aligned") or 0
            accepted = (bool(new.get("complete")) and not new.get("pending_check")
                        and new_good >= max(1, 0.8 * old_good))
            # A fresh capture with no previous lyrics may start incomplete.
            if not old_lines:
                accepted = True
            base = dict(new if accepted else old)
        else:
            # Equal mapping revision: a different duration or text must never
            # silently reuse the previous lyrics alignment.
            base = dict(new)
        if base.get("duration_ms") != old.get("duration_ms") or \
                int(base.get("mapping_revision") or 0) != old_rev:
            base["beats"] = new.get("beats")
        for key in ("dynamics", "dynamics_pending"):
            if key in old:
                base[key] = old[key]
            else:
                base.pop(key, None)
        for candidate in (new.get("dynamics_pending"), new.get("dynamics")):
            if candidate:
                base = attach_dynamics(base, candidate)
        return base
    if new.get("check") and (new.get("retimed") or not old.get("check")) \
            and (new.get("aligned") or 0) >= (old.get("aligned") or 0):
        result = dict(new)
        for key in ("dynamics", "dynamics_pending"):
            if key in old:
                result[key] = old[key]
        return attach_dynamics(result, new.get("dynamics"))
    retimed = new if new.get("retimed") else old if old.get("retimed") else None
    lines = []
    for k, (o, n) in enumerate(zip(old_lines, new_lines)):
        line = dict(n if n.get("state") == "done" or o.get("state") != "done" else o)
        if retimed is not None:
            line["t"] = retimed["lines"][k].get("t")
        if line.get("t") is None:
            line["t"] = n.get("t") if n.get("t") is not None else o.get("t")
        lines.append(line)
    out = dict(new, lines=lines, retimed=bool(new.get("retimed") or old.get("retimed")))
    sung = [l for l in lines if l.get("state") != "skip"]
    out["aligned"] = sum(l.get("state") == "done" for l in sung)
    out["complete"] = all(l.get("state") in ("done", "failed") for l in sung) and not new.get("pending_check")
    if out.get("check") is None:
        out["check"] = old.get("check")
    if out.get("offset_ms") is None:
        out["offset_ms"] = old.get("offset_ms")
    for key in ("dynamics", "dynamics_pending"):
        if key in old:
            out[key] = old[key]
    return attach_dynamics(out, new.get("dynamics"))


def public_track_result(data: dict | None) -> dict | None:
    """Keep internal dynamics storage out of the legacy lyrics/beat API."""
    if data is None:
        return None
    return {k: v for k, v in data.items()
            if k not in ("dynamics", "dynamics_pending")}


class Service:
    def __init__(self, store: Store, separator: Separator | None, aligner: Aligner, min_score: float = -2.5,
                 mode: str = "auto") -> None:
        self.store = store
        self.separator = separator
        self.mode = mode if separator is not None else "never"
        self.aligner = aligner
        self.min_score = min_score
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()
        # Sperren (Reihenfolge: start_lock -> work_lock -> persist_lock -> lock)
        #   start_lock   Startentscheidungen nacheinander
        #   work_lock    ein Rechenschritt; ``start`` wartet NIE darauf (ein Schritt dauert auf dem NUC Minuten)
        #   persist_lock jedes Lesen-Zusammenführen-Schreiben im Speicher
        #   lock         nur kurz: Sitzungsliste und Audio-Annahme
        self.start_lock = threading.Lock()
        self.work_lock = threading.RLock()
        self.persist_lock = threading.Lock()
        self.retired: list[Session] = []   # ersetzt/beendet, noch nicht gespeichert (bleiben sichtbar)
        self.working: Session | None = None
        self._save_failures: dict[int, int] = {}
        self.wake = threading.Event()
        self.stats = {"blocks": 0, "lines": 0, "block_seconds": 0.0, "line_seconds": 0.0, "mix_lines": 0, "voc_lines": 0}
        self._stop = False
        self.thread: threading.Thread | None = None

    # ---------------------------------------------------------------- API
    def lookup(self, ids: list[str]) -> dict[str, Any]:
        have = self.store.ids()
        out = {}
        for i in ids:
            if i in have:
                r = self.store.get(i) or {}
                out[i] = {"aligned": r.get("aligned", 0), "total": r.get("total", 0), "complete": r.get("complete", False)}
        return out

    def track(self, track_id: str) -> dict | None:
        valid_track(track_id)
        with self.lock:
            s = self.sessions.get(track_id)
        stored = self._stored(track_id)
        if s and (s.beats_only or s.dynamics_only):
            if s.dynamics_only:
                return public_track_result(with_beats(stored, s.beats, track_id))
            view = with_beats(stored, s.beats, track_id)
            view["beats"] = beats_for_capture((stored or {}).get("beats"), s.beats,
                                               s.duration_ms, s.mapping_revision)
            return public_track_result(view)
        if s:
            merged = merge(stored, s.result())
            merged["beats"] = beats_for_capture((stored or {}).get("beats"), s.beats,
                                               s.duration_ms, s.mapping_revision)
            return public_track_result(merged)
        return public_track_result(stored)

    def track_dynamics(self, track_id: str, from_ms: int | None = None,
                       to_ms: int | None = None) -> dict | None:
        valid_track(track_id)
        with self.lock:
            s = self.sessions.get(track_id)
        stored = self._stored(track_id)
        current = s.dynamics_result(max(0, from_ms - dynamics.HOP_MS)
                                    if from_ms is not None else None, to_ms) if s else None
        saved = (stored or {}).get("dynamics")
        pending = (stored or {}).get("dynamics_pending")
        if pending and (not saved or
                        int(pending.get("mapping_revision") or 0) >=
                        int(saved.get("mapping_revision") or 0)):
            saved = pending  # Preview newer-duration partial capture, preserve old on disk.
        if current and saved and current.get("duration_ms") != saved.get("duration_ms") and \
                int(current.get("mapping_revision") or 0) >= int(saved.get("mapping_revision") or 0):
            saved = (pending if pending and _same_dynamics_identity(pending, current)
                     else current)
        result = merge_dynamics(saved, current, from_ms, to_ms)
        if (result is not None and from_ms is not None and s is not None
                and saved and current and
                saved.get("version") == current.get("version") and
                saved.get("duration_ms") == current.get("duration_ms") and
                int(saved.get("mapping_revision") or 0) ==
                int(current.get("mapping_revision") or 0)):
            # Exact total coverage, without serializing all live frame values.
            result["covered_frames"] = len(
                {frame[0] for frame in saved.get("frames", [])} | s.dynamic_covered_times())
        return result

    def start(self, track_id: str, duration_ms: int, lines: list[dict], language: str | None = None,
              mapping_revision: int = 0, beats_only: bool = False, dynamics_only: bool = False) -> dict:
        with self.start_lock:
            # Rechnet der Worker gerade, wird nicht gewartet: die alte Sitzung wird nur vorgemerkt
            # und nach dem Rechenschritt gespeichert. Sonst wird sofort gespeichert.
            idle = self.work_lock.acquire(blocking=False)
            try:
                if idle:
                    self._flush_retired()
                result = self._start_locked(track_id, duration_ms, lines, language,
                                            mapping_revision, beats_only, dynamics_only)
                if idle:
                    self._flush_retired()
            finally:
                if idle:
                    self.work_lock.release()
            if not idle:
                self._limit_retired()
        self.wake.set()
        return result

    def _start_locked(self, track_id: str, duration_ms: int, lines: list[dict],
                      language: str | None, mapping_revision: int,
                      beats_only: bool, dynamics_only: bool) -> dict:
        valid_track(track_id)
        if not lines and not beats_only and not dynamics_only:
            raise AlignError("Kein Liedtext.")
        if not 10_000 <= int(duration_ms) <= 20 * 60_000:
            raise AlignError("Unplausible Titellänge.")
        if not isinstance(mapping_revision, int) or mapping_revision not in (0, 1):
            raise AlignError("Nicht unterstützte Mapping-Revision (erlaubt: 0, 1).")
        # A new request may not reuse a session with another capture identity.
        # Close it before reading stored results or applying any done shortcut.
        is_beats = not dynamics_only and (beats_only or not lines)
        is_lyrics = not dynamics_only and not is_beats
        new = (Session.create(track_id, duration_ms, lines, language, self.mode,
                              mapping_revision) if is_lyrics else None)
        # Compatibility: when lyrics are already complete but beats are missing,
        # a lyrics start effectively requests a beats-only continuation.
        before = self._stored(track_id)
        if is_lyrics and before and before.get("complete") and \
                [l.get("text") for l in before.get("lines", [])] == [l.text for l in new.lines] and \
                before.get("duration_ms") == int(duration_ms) and \
                int(before.get("mapping_revision") or 0) >= mapping_revision and \
                not self._worth_retry(before) and \
                not (((before.get("beats") or {}).get("version") or 0) >= beat_detect.VERSION):
            is_beats, is_lyrics = True, False
        with self.lock:
            running = self.sessions.get(track_id)
            if running:
                same = (running.duration_ms == int(duration_ms)
                        and running.mapping_revision == mapping_revision
                        and running.dynamics_only == bool(dynamics_only)
                        and running.beats_only == bool(is_beats)
                        and (not is_lyrics or
                             [l.text for l in running.lines] == [l.text for l in new.lines]))
                if same:
                    return {"state": "running"}
                self._retire(running)
        stored = self._stored(track_id)
        saved_beats = ((stored or {}).get("beats") or {})
        has_beats = bool(saved_beats.get("version", 0) >= beat_detect.VERSION
                         and saved_beats.get("duration_ms") == int(duration_ms)
                         and saved_beats.get("mapping_revision") == mapping_revision)
        old_dyn = (stored or {}).get("dynamics") or {}
        expected_frames = int(duration_ms) // dynamics.HOP_MS
        times = {f[0] for f in old_dyn.get("frames", [])} if dynamics_only else set()
        has_dynamics = (old_dyn.get("version") == dynamics.VERSION
                        and int(old_dyn.get("mapping_revision") or 0) >= mapping_revision
                        and old_dyn.get("duration_ms") == int(duration_ms)
                        and len(times) == expected_frames
                        and all(i * dynamics.HOP_MS in times for i in range(expected_frames)))
        if dynamics_only:
            if has_dynamics:
                return {"state": "done", "result": public_track_result(stored)}
            return self._start_beats(track_id, duration_ms, mapping_revision, dynamics_only=True)
        if beats_only or not lines:
            if has_beats:
                return {"state": "done", "result": public_track_result(stored)}
            return self._start_beats(track_id, duration_ms, mapping_revision)
        texts = [l.text for l in new.lines]
        # fertig gilt nur für denselben Text – ein neu hinterlegter eigener Liedtext wird neu angelegt
        if stored and stored.get("complete") and [l.get("text") for l in stored.get("lines", [])] == texts \
                and stored.get("duration_ms") == int(duration_ms) \
                and int(stored.get("mapping_revision") or 0) >= new.mapping_revision \
                and not self._worth_retry(stored):
            if has_beats:
                return {"state": "done", "result": public_track_result(stored)}
            # Wortzeiten fertig, aber noch kein Takt: nur Audio für die Takterkennung annehmen.
            # (Ältere Apps behandeln jeden Zustand außer „done“ wie eine laufende Analyse und schicken Audio.)
            return self._start_beats(track_id, duration_ms, mapping_revision)
        with self.lock:
            running = self.sessions.get(track_id)
            if running and [l.text for l in running.lines] == texts:
                return {"state": "running"}
            if running:
                # Bereits angenommenes PCM und Dynamik der alten Sitzung werden noch gespeichert.
                # Die neue Sitzung verwendet weiterhin ausschließlich den neuen Text.
                self._retire(running)
            self._make_room()
            self._adopt_done(new, stored)
            self.sessions[track_id] = new
        return {"state": "started", "language": new.language}

    @staticmethod
    def _adopt_done(new: Session, stored: dict | None) -> None:
        """Schon fertige Zeilen desselben Mitschnitts übernehmen: erneutes Hören rechnet nur den Rest.

        Gleiche Regel wie merge(): nur bei gleichem Text, gleicher Länge und gleicher Zeitbasis."""
        if not stored or stored.get("retimed") or stored.get("duration_ms") != new.duration_ms \
                or int(stored.get("mapping_revision") or 0) != new.mapping_revision:
            return
        old = stored.get("lines") or []
        if [l.get("text") for l in old] != [l.text for l in new.lines]:
            return
        for line, o in zip(new.lines, old):
            if line.state == "open" and o.get("state") == "done" and o.get("words"):
                line.words, line.state, line.source = o["words"], "done", o.get("source")
        if new.offset is None and stored.get("offset_ms") is not None:
            new.offset = stored["offset_ms"] / 1000

    def _make_room(self) -> None:
        """Platz für einen neuen Titel schaffen (nur unter self.lock). Verdrängt wird bevorzugt ein Titel ohne
        offene Arbeit; ein Titel, dessen Zeilen noch berechnet werden, geht erst als letzter – sonst
        gingen bei langsamer Rechnung ausgerechnet die ältesten, noch unfertigen Titel verloren."""
        while len(self.sessions) >= MAX_SESSIONS:
            idle = [x for x in self.sessions.values() if not x.has_work()]
            self._retire(min(idle or self.sessions.values(), key=lambda x: x.touched))

    def _start_beats(self, track_id: str, duration_ms: int, mapping_revision: int,
                     dynamics_only: bool = False) -> dict:
        with self.lock:
            running = self.sessions.get(track_id)
            if running:
                return {"state": "running"}
            self._make_room()
            self.sessions[track_id] = Session.create(track_id, duration_ms, [], None, "never", mapping_revision,
                                                     beats_only=not dynamics_only, dynamics_only=dynamics_only)
        return {"state": "dynamics" if dynamics_only else "beats"}

    @staticmethod
    def _worth_retry(stored: dict) -> bool:
        """Fertig, aber kaum eine Zeile getroffen: beim nächsten Durchlauf erneut versuchen."""
        total = stored.get("total") or 0
        return bool(total and (stored.get("aligned") or 0) < 0.5 * total)

    def analyze(self, track_id: str, meta: dict, pieces: list[tuple[int, bytes]]) -> dict:
        """Ganzen gehörten Titel auf einmal übernehmen (Start + Audio + Ende in einem Schritt).

        Kein Live-Strom: die App schickt nach dem Titel alles Gehörte. Was schon fertig ist, wird nicht
        neu angelegt; die Arbeit erledigt danach der Worker wie bisher.
        """
        res = self.start(track_id, int(meta["duration_ms"]), list(meta.get("lines") or []), meta.get("language"),
                         int(meta.get("mapping_revision") or 0), bool(meta.get("beats_only")),
                         bool(meta.get("dynamics_only")))
        if res.get("state") == "done":
            return res
        with self.lock:
            s = self.sessions.get(valid_track(track_id))
            if s is None:
                return res
            for pos_ms, pcm in pieces:
                s.add_audio(int(pos_ms), pcm)
            s.touched = time.time()
            s.finished = True
        self.wake.set()
        return res

    def audio(self, track_id: str, pos_ms: int, pcm: bytes) -> dict:
        # Lock bis nach add_audio halten: _retire() läuft nur unter self.lock,
        # gespeichert wird erst danach – angenommenes PCM geht so nicht verloren.
        with self.lock:
            s = self.sessions.get(valid_track(track_id))
            if not s:
                raise AlignError("Keine laufende Analyse für diesen Titel.", 404)
            s.add_audio(int(pos_ms), pcm)
        self.wake.set()
        return {"ok": True}

    def finish(self, track_id: str) -> dict:
        # The reference and finished flag must be updated under the same lock.
        # Otherwise a concurrent start() can replace the session between them.
        with self.lock:
            s = self.sessions.get(valid_track(track_id))
            if s:
                s.finished = True
        if s:
            self.wake.set()
        return {"ok": True}

    RESET_MAX = 500

    def reset(self, ids: list[str], confirm: str | None) -> dict:
        """Gespeicherte Ergebnisse und laufende Sitzungen der Titel verwerfen (nur mit confirm == "RESET")."""
        if confirm != "RESET":
            raise AlignError("Zurücksetzen braucht die Bestätigung.")
        ids = [valid_track(str(i)) for i in ids or []]
        if not ids or len(ids) > self.RESET_MAX:
            raise AlignError(f"Zurücksetzen: 1 bis {self.RESET_MAX} Titel je Aufruf.")
        deleted = missing = dropped = 0
        with self.persist_lock:                # kein Speichern parallel zum Löschen
            with self.lock:
                for tid in ids:
                    for s in [self.sessions.pop(tid, None), *[r for r in self.retired if r.track_id == tid]]:
                        if s is not None:
                            s.discarded = True
                            dropped += 1
                            if s in self.retired:
                                self.retired.remove(s)
            for tid in ids:
                if self.store.delete(tid):
                    deleted += 1
                else:
                    missing += 1
        _LOGGER.info("Zurückgesetzt: %d gelöscht, %d nicht vorhanden, %d Sitzungen verworfen", deleted, missing, dropped)
        return {"deleted": deleted, "missing": missing, "sessions": dropped}

    def health(self) -> dict:
        with self.lock:
            running = {k: {"aligned": v.result()["aligned"], "total": v.result()["total"], "finished": v.finished,
                           "heard_s": round(v.heard_seconds(), 1),
                           "emissions": v.emissions_state(self.aligner, probe=False)}
                       for k, v in self.sessions.items()}
        return {"ok": True, "separation": self.separator is not None, "mode": self.mode, "sessions": running,
                "stored": len(self.store.ids()), "stats": dict(self.stats)}

    # ------------------------------------------------------------- Worker
    def _retire(self, s: Session) -> None:
        """Sitzung aus dem Betrieb nehmen (nur unter self.lock). Gespeichert wird später, ohne diese Sperre."""
        if self.sessions.get(s.track_id) is s:
            del self.sessions[s.track_id]
            self.retired.append(s)

    @staticmethod
    def _record(stored: dict | None, s: Session) -> dict:
        """Gespeicherter Stand nach Übernahme der Sitzung ``s``."""
        if s.beats_only or s.dynamics_only:
            base = dict(stored) if s.dynamics_only and stored else with_beats(stored, s.beats, s.track_id)
            if not base:
                base = with_beats(None, None, s.track_id)
            if s.beats_only:
                base["beats"] = beats_for_capture((stored or {}).get("beats"), s.beats,
                                                  s.duration_ms, s.mapping_revision)
            return attach_dynamics(base, s.dynamics_result())
        merged = merge(stored, s.result())
        if stored and stored.get("dynamics_pending"):
            merged["dynamics_pending"] = stored["dynamics_pending"]
        merged["beats"] = beats_for_capture((stored or {}).get("beats"), s.beats,
                                            s.duration_ms, s.mapping_revision)
        return attach_dynamics(merged, s.dynamics_result())

    def _stored(self, track_id: str) -> dict | None:
        """Gespeicherter Stand einschließlich vorgemerkter, noch nicht geschriebener Sitzungen."""
        with self.lock:
            pending = [r for r in self.retired if r.track_id == track_id]
        data = self.store.get(track_id)
        for r in pending:
            data = self._record(data, r)
        return data

    def _persist(self, s: Session, beats: bool = True) -> None:
        if beats and s.beats_due():
            s.detect_beats()            # teuer – bewusst ohne self.lock und ohne persist_lock
        with self.persist_lock:
            if s not in self.retired:
                return
            self.store.put(self._record(self.store.get(s.track_id), s))
            with self.lock:
                self.retired.remove(s)
        self._save_failures.pop(id(s), None)
        result = s.result()
        _LOGGER.info("%s: %d/%d Zeilen exakt, Takt %s", s.track_id, result["aligned"], result["total"],
                     (s.beats or {}).get("bpm"))

    def _flush_retired(self) -> None:
        """Vorgemerkte Sitzungen speichern, älteste zuerst (nur mit work_lock aufrufen)."""
        with self.lock:
            pending = list(self.retired)
        for s in pending:
            try:
                self._persist(s)
            except Exception:  # noqa: BLE001 – ein Speicherfehler darf die Analyse nicht anhalten
                failures = self._save_failures.get(id(s), 0) + 1
                self._save_failures[id(s)] = failures
                _LOGGER.exception("%s: Speichern fehlgeschlagen (Versuch %d)", s.track_id, failures)
                if failures >= 3:
                    with self.lock:
                        if s in self.retired:
                            self.retired.remove(s)
                    self._save_failures.pop(id(s), None)
                break

    def _limit_retired(self) -> None:
        """Speicherbedarf begrenzen, wenn während eines langen Schritts viele Titel wechseln: die älteste
        nicht gerade bearbeitete Sitzung sofort speichern (ohne neue Takterkennung). Je Titel kommt nur die
        älteste in Frage, sonst würde ein neuerer Stand später vom älteren überschrieben."""
        with self.lock:
            first: dict[str, Session] = {}
            for r in self.retired:
                first.setdefault(r.track_id, r)
            extra = [r for r in first.values() if r is not self.working][:max(0, len(self.retired) - MAX_SESSIONS)]
        for s in extra:
            self._persist(s, beats=False)

    def step(self) -> bool:
        """Ein Arbeitsschritt; ersetzte Sitzungen werden davor und danach gespeichert."""
        with self.work_lock:
            self._flush_retired()
            try:
                return self._step_locked()
            finally:
                self.working = None
                self._flush_retired()

    def _step_locked(self) -> bool:
        """Ein Arbeitsschritt (ein Block freistellen oder eine Zeile anlegen). True = es gab Arbeit."""
        with self.lock:
            sessions = sorted(self.sessions.values(), key=lambda s: s.created)
        for s in sessions:
            self.working = s
            if s.beats_due():
                s.detect_beats()
                self.stats["beats"] = self.stats.get("beats", 0) + 1
                return True
            if s.needs_rough():
                t0 = time.monotonic()
                s.rough_align(self.aligner)
                _LOGGER.info("%s: Anlage über den ganzen Titel (%s, %s, %.0f s)", s.track_id, s.rough,
                             s.check, time.monotonic() - t0)
                self.stats["rough"] = self.stats.get("rough", 0) + 1
                return True
            b = s.next_block()
            if b is not None:
                t0 = time.monotonic()
                s.separate_block(b, self.separator)
                self.stats["blocks"] += 1
                self.stats["block_seconds"] += time.monotonic() - t0
                return True
            if s.emissions_due(self.aligner):
                t0 = time.monotonic()
                s.compute_emissions(self.aligner)
                took = time.monotonic() - t0
                self.stats["emissions"] = self.stats.get("emissions", 0) + 1
                _LOGGER.info("%s: Modell über den ganzen Titel – %.1f s Audio in %.1f s gerechnet%s", s.track_id,
                             s.dur, took, "" if s.emis else " (fehlgeschlagen, weiter Zeile für Zeile)")
                return True
            i = s.next_line()
            if i is not None:
                if not s.emis_noted and s.emis is None:
                    s.emis_noted = True
                    _LOGGER.info("%s: Zeile für Zeile, Gesamtlauf nicht gestartet (%s, %.0f s gehört)", s.track_id,
                                 s.emissions_state(self.aligner), s.heard_seconds())
                t0 = time.monotonic()
                s.align_line(i, self.aligner, self.min_score)
                took = time.monotonic() - t0
                self.stats["lines"] += 1
                self.stats["line_seconds"] += took
                _LOGGER.info("%s: Zeile %d %s – %.1f s Audio in %.1f s gerechnet", s.track_id, i,
                             "fertig" if s.lines[i].state == "done" else "verworfen",
                             getattr(s, "last_audio_s", 0.0), took)
                if s.lines[i].state == "done" and s.lines[i].source:
                    self.stats[f"{s.lines[i].source}_lines"] += 1
                if s.lines[i].state == "done" and sum(l.state == "done" for l in s.lines) % 5 == 0:
                    with self.persist_lock:
                        if s.discarded:
                            return True
                        self.store.put(self._record(self.store.get(s.track_id), s))
                return True
        now = time.time()
        with self.lock:
            for s in list(self.sessions.values()):
                if s.complete() or now - s.touched > SESSION_IDLE:
                    self._retire(s)
        return False

    def run(self) -> None:
        try:
            os.nice(int(os.environ.get("ALIGNER_NICE", "10")))
        except OSError:
            pass
        while not self._stop:
            try:
                busy = self.step()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Analyse-Schritt fehlgeschlagen")
                busy = False
            if not busy:
                self.wake.wait(1.0)
                self.wake.clear()

    def start_worker(self) -> None:
        self.thread = threading.Thread(target=self.run, name="aligner", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop = True
        self.wake.set()
