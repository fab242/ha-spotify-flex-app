import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soloist_probe as sp  # noqa: E402

RATE = 44100


def _pcm(seconds: float, dbfs: float | None) -> bytes:
    n = int(seconds * RATE)
    if dbfs is None:
        return b"\x00\x00" * 2 * n
    amp = 32767 * 10 ** (dbfs / 20)
    out = bytearray()
    for i in range(n):
        v = int(amp * math.sin(2 * math.pi * 440 * i / RATE))
        out += struct.pack("<hh", v, v)
    return bytes(out)


def test_parse_fxt3_roundtrip():
    pcm = b"\x01\x00\x02\x00" * 512
    msg = b"FXT3" + struct.pack("<IQIQ", 512, 99, 4096, 123456789) + pcm
    frames, ts, body = sp.parse_fxt3(msg)
    assert (frames, ts, body) == (512, 123456789, pcm)


def test_silence_after_track_start_flagged():
    w = sp.SilenceWatch(threshold_dbfs=-60.0, hold_s=3.0)
    t0 = 1_000_000_000
    w.track_started(t0)
    w.feed(_pcm(4.0, None), t0 + 4_000_000_000)
    assert w.silent_after_start(t0 + 4_000_000_000) is True


def test_no_audio_at_all_is_flagged_by_time():
    w = sp.SilenceWatch(hold_s=3.0)
    w.track_started(0)
    assert w.silent_after_start(2_000_000_000) is False
    assert w.silent_after_start(3_500_000_000) is True


def test_tone_not_flagged():
    w = sp.SilenceWatch(threshold_dbfs=-60.0, hold_s=3.0)
    t0 = 5_000_000_000
    w.track_started(t0)
    w.feed(_pcm(4.0, -20.0), t0 + 1_000_000_000)
    assert w.silent_after_start(t0 + 4_000_000_000) is False


def test_wall_to_mono_ignores_wall_jump():
    ref1 = (1_700_000_000_000_000_000, 50_000_000_000)
    a = sp.wall_to_mono(1_700_000_000_500, ref1) - sp.wall_to_mono(1_700_000_000_000, ref1)
    ref2 = (1_700_000_100_000_000_000, 50_000_000_000)   # Wanduhr um 100 s gesprungen, monoton nicht
    b = sp.wall_to_mono(1_700_000_100_500, ref2) - sp.wall_to_mono(1_700_000_100_000, ref2)
    assert a == b == 500_000_000


def test_expected_event_matching():
    assert sp.confirms("pause", {"type": "playback_changed", "status": "paused"}, {})
    assert not sp.confirms("pause", {"type": "playback_changed", "status": "playing"}, {})
    assert sp.confirms("seek", {"type": "position_sync", "position": {"position_ms": 61200}}, {"position_ms": 60000})
    assert sp.confirms("set_volume", {"type": "volume_changed", "volume": 30}, {"volume": 30})
    q = {"type": "queue_changed", "upcoming": [{"source": "queue", "item": {"uri": "spotify:track:x"}}]}
    assert sp.confirms("add_to_queue", q, {"uri": "spotify:track:x"})


def test_read_exact_joins_short_reads():
    import os
    r, w = os.pipe()
    os.write(w, b"FX")
    os.write(w, b"T3abcd")
    os.close(w)
    assert sp.read_exact(r, 8) == b"FXT3abcd"
    assert sp.read_exact(r, 1) is None
