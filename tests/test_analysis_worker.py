"""Analyse-Kindprozess: FXA1-Decoder und echter Subprozess (ohne KI-Modell, ANALYSIS_FAKE=1 nur für Tests)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from flex.analysis.worker import parse_fxa1
from flex.lyricsync import LyricSync

FLEX_DIR = Path(__file__).resolve().parents[1] / "spotify_flex" / "rootfs" / "opt" / "flex"
META = {"track_id": "abc123", "duration_ms": 200_000, "lines": [{"t": 1000, "text": "Grüße 🎵"}], "language": "de"}
PIECES = [(0, b"\x01\x00\x02\x00" * 8), (5000, b"\x03\x00\x04\x00" * 4)]


def run_worker(stdin: bytes, **env):
    full = {**os.environ, "PYTHONUNBUFFERED": "1", **env}
    return subprocess.run([sys.executable, "-m", "flex.analysis.worker"], input=stdin, capture_output=True,
                          cwd=FLEX_DIR, env=full, timeout=60)


def test_parse_fxa1_roundtrip():
    meta, pieces = parse_fxa1(LyricSync._body(META, PIECES))
    assert meta == META
    assert pieces == PIECES


def test_parse_fxa1_without_audio():
    assert parse_fxa1(LyricSync._body(META, [])) == (META, [])


@pytest.mark.parametrize("data", [
    b"", b"XXXX\x00\x00\x00\x00", b"FXA1\xff\x00\x00\x00{}",
    LyricSync._body({"track_id": "x"}, []),                  # duration_ms fehlt
    LyricSync._body(META, PIECES)[:-1],                       # Audio abgeschnitten
    LyricSync._body(META, [(0, b"\x00\x00\x00")]),            # Länge nicht durch 4 teilbar
    LyricSync._body(META, [(-1, b"\x00\x00\x00\x00")]),       # negative Position
])
def test_parse_fxa1_rejects_broken_input(data):
    with pytest.raises(ValueError):
        parse_fxa1(data)


def test_worker_reports_error_as_json():
    res = run_worker(b"FXA1 kaputt", ANALYSIS_FAKE="1")
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["error"]
    assert res.stdout.count(b"\n") == 1


def test_worker_reports_unexpected_exception_as_json():
    bad = LyricSync._body({"track_id": None, "duration_ms": "x", "lines": 5}, [])
    res = run_worker(bad)   # echter Pfad: Modell wird nicht erreicht, Fehler kommt aus der Analyse
    assert res.returncode == 1
    assert "error" in json.loads(res.stdout)


def test_worker_sets_low_priority_and_prints_single_json_line():
    res = run_worker(LyricSync._body(META, PIECES), ANALYSIS_FAKE="1")
    assert res.returncode == 0, res.stderr
    assert res.stdout.count(b"\n") == 1
    out = json.loads(res.stdout)
    assert out["priority"] >= 19
    assert out["track_id"] == "abc123"


def test_worker_fails_fast_when_model_file_is_missing(tmp_path):
    missing = tmp_path / "align" / "mms-fa.onnx"
    res = run_worker(LyricSync._body(META, PIECES), ANALYSIS_MODEL=str(missing))
    assert res.returncode == 1
    assert json.loads(res.stdout) == {"error": "Modell fehlt"}
    assert not missing.exists()
