"""Ergebnisspeicher der Analyse: Dateien je Titel, Zusammenführen von Ergebnissen, Taktdaten.

Aus dem früheren Analyse-Container (service.py, c2051ea) übernommen: ``Store``, ``merge``,
``public_track_result``, ``better_beats``, ``with_beats``. Die Dynamik ist entfallen; ältere
Dateien (Version 1) mit ``dynamics``-Schlüsseln bleiben lesbar, die Schlüssel werden nur nicht
mehr weitergegeben (``public_track_result``)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .versions import BEATS_VERSION

TRACK_ID = re.compile(r"^[A-Za-z0-9]{8,40}$")
RESULT_VERSION = 2   # 1 = Analyse-Container (mit Dynamik); 2 = App. ``Store.get`` liest beide, ``put`` schreibt 2.


class AlignError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def valid_track(track_id: str) -> str:
    if not TRACK_ID.match(track_id or ""):
        raise AlignError("Ungültige Titel-ID.")
    return track_id


class Store:
    def __init__(self, directory: Path = Path("/data/tracks")) -> None:
        self.dir = Path(directory)  # wird erst beim ersten Speichern angelegt

    def _path(self, track_id: str) -> Path:
        return self.dir / f"{valid_track(track_id)}.json"

    def get(self, track_id: str) -> dict | None:
        """Gespeichertes Ergebnis (Version 1 oder 2); None, wenn es keines gibt oder die Datei unlesbar ist."""
        p = self._path(track_id)
        try:
            data = json.loads(p.read_text()) if p.exists() else None
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def put(self, data: dict) -> None:
        """Ergebnis atomar schreiben (Version 2). Das übergebene Dict bleibt unverändert."""
        p = self._path(data["track_id"])
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(data, version=RESULT_VERSION), ensure_ascii=False))
        os.replace(tmp, p)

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
    if not a or (a.get("version") or 0) < BEATS_VERSION:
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
        return base
    if new.get("check") and (new.get("retimed") or not old.get("check")) \
            and (new.get("aligned") or 0) >= (old.get("aligned") or 0):
        return dict(new)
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
    return out


def merge_record(old: dict | None, new: dict) -> dict:
    """Ergebnis einer Analyse in den gespeicherten Stand übernehmen – wie ``Service._record`` des alten Dienstes.

    Ein reines Takt-Ergebnis (``beats_only``) lässt gespeicherte Liedtextdaten unberührt; sonst wird mit
    ``merge`` zusammengeführt. Der Takt gilt in beiden Fällen nur innerhalb derselben Aufnahme
    (Länge und Mapping-Revision), ein bekannter Takt bleibt erhalten."""
    if old is None:
        return new
    beats = beats_for_capture(old.get("beats"), new.get("beats"),
                              new.get("duration_ms"), int(new.get("mapping_revision") or 0))
    out = dict(old) if new.get("beats_only") else dict(merge(old, new))
    out["beats"] = beats
    # Lücken stammen immer aus der neuesten Aufnahme – auch wenn ``merge`` den alten Liedtext behält
    if "gaps_ms" in new:
        out["gaps_ms"] = new["gaps_ms"]
    return out


def public_track_result(data: dict | None) -> dict | None:
    """Ergebnis ohne die nur im Altformat (Version 1) vorhandene Dynamik-Ablage herausgeben."""
    if data is None:
        return None
    return {k: v for k, v in data.items()
            if k not in ("dynamics", "dynamics_pending")}
