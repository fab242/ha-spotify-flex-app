"""Analyse als Kindprozess: ein Auftrag (FXA1) auf stdin, ein Ergebnis als JSON-Zeile auf stdout.

Aufruf: ``python -m flex.analysis.worker`` mit ``ANALYSIS_THREADS`` (Standard 3) und ``ANALYSIS_MODEL``
(Standard /models/align/mms-fa.onnx). Läuft mit niedrigster Priorität und als bevorzugtes OOM-Opfer.
Das Audio kommt nur über stdin in den Speicher; es wird nichts auf die Platte geschrieben.
Exit 0 bei Erfolg, sonst ``{"error": "<Text>"}`` und Exit 1. Logs gehen nach stderr."""
from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path

MAGIC = b"FXA1"
DEFAULT_MODEL = "/models/align/mms-fa.onnx"


def parse_fxa1(data: bytes) -> tuple[dict, list[tuple[int, bytes]]]:
    """FXA1 | uint32 Länge | JSON-Metadaten | wiederholt: int64 pos_ms, uint32 Länge, PCM (s16le, Stereo)."""
    if len(data) < 8 or data[:4] != MAGIC:
        raise ValueError("Kein FXA1-Auftrag")
    (meta_len,) = struct.unpack_from("<I", data, 4)
    end = 8 + meta_len
    if end > len(data):
        raise ValueError("Metadaten abgeschnitten")
    meta = json.loads(data[8:end])
    if not isinstance(meta, dict) or "duration_ms" not in meta:
        raise ValueError("Metadaten unvollständig")
    pieces, i = [], end
    while i < len(data):
        if i + 12 > len(data):
            raise ValueError("Audiokopf abgeschnitten")
        pos, n = struct.unpack_from("<qI", data, i)
        i += 12
        if i + n > len(data) or n % 4 or pos < 0:
            raise ValueError("Audiostück ungültig")
        pieces.append((pos, data[i:i + n]))
        i += n
    return meta, pieces


def _lower_priority() -> None:
    os.nice(19)
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


class _LazyAligner:
    """Lädt das Modell erst beim ersten Gebrauch: kaputte Aufträge scheitern vorher und billig."""

    def __init__(self) -> None:
        self._engine = None

    def _get(self):
        if self._engine is None:
            model = Path(os.environ.get("ANALYSIS_MODEL", DEFAULT_MODEL))
            if model.parent.name != "align" or model.name != "mms-fa.onnx":
                raise ValueError(f"ANALYSIS_MODEL muss auf <Ordner>/align/mms-fa.onnx zeigen: {model}")
            os.environ["ALIGNER_THREADS"] = os.environ.get("ANALYSIS_THREADS", "3")
            from .engines import MmsAligner
            self._engine = MmsAligner(model.parent.parent)
        return self._engine

    def __getattr__(self, name: str):
        return getattr(self._get(), name)


def _analyze(meta: dict, pieces: list[tuple[int, bytes]]) -> dict:
    if os.environ.get("ANALYSIS_FAKE") == "1":   # NUR FÜR TESTS: kein Modell, kein onnxruntime
        return {"fake": True, "track_id": meta.get("track_id"), "pieces": len(pieces),
                "priority": os.getpriority(os.PRIO_PROCESS, 0)}
    model = Path(os.environ.get("ANALYSIS_MODEL", DEFAULT_MODEL))
    if not model.is_file():                      # sonst würde der Aligner versuchen, das Modell herunterzuladen
        raise ValueError("Modell fehlt")
    from .session import analyze_track
    return analyze_track(meta, pieces, _LazyAligner())


def main() -> int:
    # stdout gehört dem Protokoll: Dateideskriptor 1 sichern und auf stderr umlenken, damit auch
    # Bibliotheken (print, C-Code) die Ergebniszeile nicht stören.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    try:
        _lower_priority()
        raw = sys.stdin.buffer.read()
        meta, pieces = parse_fxa1(raw)
        del raw                                  # Rohbytes freigeben, sobald sie zerlegt sind
        result, code = _analyze(meta, pieces), 0
    except BaseException as err:  # noqa: BLE001 - jeder Fehler wird gemeldet, nie ein Traceback auf stdout
        result, code = {"error": f"{type(err).__name__}: {err}" if not isinstance(err, ValueError) else str(err)}, 1
    out.write(json.dumps(result, ensure_ascii=False) + "\n")
    out.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
