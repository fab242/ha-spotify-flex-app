"""Deterministische PCM-Dynamiktests ohne ONNX-Modelle."""
import numpy as np
import pytest

from aligner import dynamics
from aligner.session import Session
from aligner.service import merge_dynamics, attach_dynamics, Service, Store, AlignError


def pcm(freq=80, amplitude=12000, seconds=1.0):
    t = np.arange(round(44100 * seconds)) / 44100
    x = (np.sin(2 * np.pi * freq * t) * amplitude).astype(np.int16)
    return np.column_stack((x, x))


def test_bass_and_energy_are_amplitude_sensitive():
    low = dynamics.measure(pcm(80, 3000, .1))
    high = dynamics.measure(pcm(80, 16000, .1))
    treble = dynamics.measure(pcm(1500, 16000, .1))
    assert high[0] > low[0] + 25
    assert high[1] > low[1] + 25
    assert high[0] > treble[0] + 50
    assert abs(high[1] - treble[1]) < 5


def test_silence_and_onsets():
    assert dynamics.measure(np.zeros((4410, 2), dtype=np.int16)) == (0, 0)
    assert dynamics.onset(180, 70) > dynamics.onset(80, 70)
    assert dynamics.onset(180, None) == 0
    assert dynamics.onset(20, 100) == 0


def test_100ms_chunk_boundary_is_not_a_hole():
    s = Session.create("TDabcdefgh", 10000, [], beats_only=True)
    audio = pcm(seconds=1.0).tobytes()
    cut = 44100 * 4 // 2 + 88  # bewusst innerhalb eines 100-ms-Fensters
    cut -= cut % 4
    s.add_audio(0, audio[:cut])
    s.add_audio(cut // 4 * 1000 // 44100, audio[cut:])  # Position auf ganze ms gerundet
    # Exakte Samplegrenzen in der realen API liegen in Millisekunden; teste zusätzlich rastergenau.
    assert s.dynamics_result()["covered_frames"] >= 8


def test_skipped_region_is_unknown_not_silence():
    s = Session.create("TDabcdefgh", 10000, [], beats_only=True)
    audio = pcm(seconds=1.0).tobytes()
    s.add_audio(0, audio)
    s.add_audio(3000, audio)
    r = s.dynamics_result()
    assert len(r["frames"]) == 20
    assert r["frames"][0][0] == 0
    assert r["frames"][10][0] == 3000
    assert not any(1000 <= f[0] < 3000 for f in r["frames"])


def test_partials_merge_without_erasing_coverage():
    a = {"version": 1, "mapping_revision": 1, "frames": [[0, 50, 60, 0]], "covered_frames": 1}
    b = {"version": 1, "mapping_revision": 1, "frames": [[200, 100, 110, 30]], "covered_frames": 1}
    result = merge_dynamics(a, b)
    assert [f[0] for f in result["frames"]] == [0, 200]
    assert merge_dynamics(a, {"version": 1, "mapping_revision": 0, "frames": [[0, 99, 99, 99]]}) == a


def test_payload_is_numeric_without_audio_or_lyrics():
    s = Session.create("TDabcdefgh", 10000, [], beats_only=True)
    s.add_audio(0, pcm(seconds=.3).tobytes())
    r = s.dynamics_result()
    assert r["timebase"] == "track_position_ms"
    assert r["encoding"] == "uint8"
    assert len(r["frames"]) == 3
    assert all(0 <= v <= 255 for f in r["frames"] for v in f[1:])
    assert "audio" not in str(r) and "lyrics" not in str(r)


def test_existing_lyrics_and_beats_survive_attachment():
    base = {"track_id": "TDabcdefgh", "lines": [{"text": "hello"}],
            "beats": {"bpm": 120}, "aligned": 1}
    out = attach_dynamics(base, dynamics.pack([(1, 2, 3)]))
    assert out["lines"] == base["lines"] and out["beats"] == base["beats"]


def test_overlap_recomputes_frame_and_neighbor_onset():
    sess = Session.create("TOverlap12", 10000, [], dynamics_only=True)
    sess.add_audio(0, pcm(80, 3000, .2).tobytes())
    old = sess.dynamics_result()["frames"]
    sess.add_audio(0, pcm(80, 16000, .1).tobytes())
    new = sess.dynamics_result()["frames"]
    assert new[0][1] > old[0][1]
    assert new[1][3] == 0


def test_dynamics_only_without_lyrics_or_beats(tmp_path):
    svc = Service(Store(tmp_path), None, object())
    assert svc.start("TSeparate1", 10000, [], dynamics_only=True)["state"] == "dynamics"
    svc.audio("TSeparate1", 0, pcm(seconds=.3).tobytes())
    assert svc.track_dynamics("TSeparate1")["covered_frames"] == 3
    assert not svc.sessions["TSeparate1"].beats_due()
    svc.finish("TSeparate1")
    svc.step()
    assert svc.store.get("TSeparate1")["dynamics"]["covered_frames"] == 3


def test_completion_requires_exact_coverage_revision_and_duration(tmp_path):
    svc = Service(Store(tmp_path), None, object())
    frames = [[i * 100, 10, 10, 0] for i in range(100)]
    item = {"track_id": "TFullCurve1", "lines": [], "complete": False, "beats_only": True,
            "beats": {"version": 1, "bpm": 120},
            "dynamics": {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
                         "covered_frames": 100, "frames": frames}}
    svc.store.put(item)
    assert svc.start("TFullCurve1", 10000, [], dynamics_only=True, mapping_revision=1)["state"] == "done"
    assert svc.start("TFullCurve1", 11000, [], dynamics_only=True, mapping_revision=1)["state"] == "dynamics"
    svc.sessions.pop("TFullCurve1")
    item["dynamics"]["frames"] = frames[:-2] + [frames[-1]]
    svc.store.put(item)
    assert svc.start("TFullCurve1", 10000, [], dynamics_only=True, mapping_revision=1)["state"] == "dynamics"
    svc.sessions.pop("TFullCurve1")
    item["dynamics"]["frames"] = frames
    svc.store.put(item)
    with pytest.raises(AlignError):
        svc.start("TFullCurve1", 10000, [], dynamics_only=True, mapping_revision=2)


def test_duration_change_does_not_replace_good_curve_with_partial():
    old = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
           "frames": [[i * 100, 10, 20, 0] for i in range(100)], "covered_frames": 100}
    new = {"version": 1, "mapping_revision": 1, "duration_ms": 11000,
           "frames": [[0, 50, 60, 1]], "covered_frames": 1}
    assert merge_dynamics(old, new) == old
    new["frames"] = [[i * 100, 50, 60, 1] for i in range(110)]
    new["covered_frames"] = 110
    assert merge_dynamics(old, new)["duration_ms"] == 11000


def test_unsupported_revision_rejected_before_session_creation(tmp_path):
    svc = Service(Store(tmp_path), None, object())
    for rev in (-1, 2, 99):
        with pytest.raises(AlignError):
            svc.start("TRevision1", 10000, [], dynamics_only=True, mapping_revision=rev)
        with pytest.raises(ValueError):
            Session.create("TRevision1", 10000, [], mapping_revision=rev, dynamics_only=True)


def test_windowed_query_uses_absolute_track_times(tmp_path):
    svc = Service(Store(tmp_path), None, object())
    svc.start("TWindow123", 10000, [], dynamics_only=True)
    svc.audio("TWindow123", 0, pcm(seconds=2).tobytes())
    result = svc.track_dynamics("TWindow123", 550, 950)
    assert [f[0] for f in result["frames"]] == [600, 700, 800, 900]
    assert result["covered_frames"] == 20
    assert len(svc.track_dynamics("TWindow123")["frames"]) == 20


def test_rounded_pcm_boundaries_do_not_invent_coverage():
    sess = Session.create("TBoundary1", 10000, [], dynamics_only=True)
    sound = pcm(seconds=1)
    sess.add_audio(0, sound[:20000].tobytes())
    # +2 ms intentional gap: frames touching the gap must be absent, not filled with zeros.
    sess.add_audio(456, sound[20000:].tobytes())
    result = sess.dynamics_result()
    assert all(f[0] != 400 for f in result["frames"])
    assert result["covered_frames"] < 10


def test_lyrics_result_does_not_serialize_dynamics():
    sess = Session.create("TResult123", 10000, [], dynamics_only=True)
    sess.add_audio(0, pcm(seconds=.1).tobytes())
    assert "dynamics" not in sess.result()
    assert sess.dynamics_result()["covered_frames"] == 1


def test_new_duration_accumulates_across_replays_and_protects_lyrics(tmp_path):
    old_curve = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
                 "frames": [[i * 100, 50, 50, 0] for i in range(100)],
                 "covered_frames": 100}
    base = {"track_id": "TNewDuration", "lines": [{"text": "stay"}],
            "beats": {"version": 1, "bpm": 120}, "dynamics": old_curve}
    left = {"version": 1, "mapping_revision": 1, "duration_ms": 11000,
            "frames": [[i * 100, 20, 20, 0] for i in range(55)],
            "covered_frames": 55}
    right = {"version": 1, "mapping_revision": 1, "duration_ms": 11000,
             "frames": [[i * 100, 70, 70, 0] for i in range(55, 110)],
             "covered_frames": 55}
    after_left = attach_dynamics(base, left)
    assert after_left["dynamics"] == old_curve
    assert len(after_left["dynamics_pending"]["frames"]) == 55
    svc = Service(Store(tmp_path), None, object())
    svc.store.put(after_left)
    assert svc.track_dynamics(base["track_id"])["duration_ms"] == 11000
    after_right = attach_dynamics(svc.store.get(base["track_id"]), right)
    assert "dynamics_pending" not in after_right
    assert after_right["dynamics"]["duration_ms"] == 11000
    assert after_right["dynamics"]["covered_frames"] == 110
    assert after_right["lines"] == base["lines"] and after_right["beats"] == base["beats"]


def test_new_revision_empty_window_does_not_use_old_capture_timebase(tmp_path):
    svc = Service(Store(tmp_path), None, object())
    old = {"version": 1, "mapping_revision": 0, "duration_ms": 10000,
           "frames": [[i * 100, 20, 20, 0] for i in range(100)],
           "covered_frames": 100}
    svc.store.put({"track_id": "TRevision2", "lines": [], "dynamics": old})
    assert svc.start("TRevision2", 10000, [], dynamics_only=True,
                     mapping_revision=1)["state"] == "dynamics"
    svc.audio("TRevision2", 0, pcm(seconds=.2).tobytes())
    result = svc.track_dynamics("TRevision2", 8000, 9000)
    assert result["mapping_revision"] == 1
    assert result["frames"] == []
    assert result["covered_frames"] == 2


def test_joined_onsets_recomputed_on_adjacent_partial_frames():
    left = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
            "frames": [[0, 10, 20, 0]], "covered_frames": 1}
    right = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
             "frames": [[100, 80, 90, 0]], "covered_frames": 1}
    combined = merge_dynamics(left, right)
    assert combined["frames"][1] == [100, 80, 90, 255]
    # The preceding bass frame is still considered when asking for a narrow window.
    cropped = merge_dynamics(left, right, 100, 200)
    assert cropped["frames"] == [[100, 80, 90, 255]]


def test_joined_onsets_do_not_bridge_missing_frames():
    left = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
            "frames": [[0, 10, 20, 0]], "covered_frames": 1}
    right = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
             "frames": [[200, 80, 90, 77]], "covered_frames": 1}
    result = merge_dynamics(left, right)
    assert result["frames"][1][3] == 0


def test_v10_incomplete_replay_preserves_complete_curve():
    from copy import deepcopy
    full = {"version": dynamics.VERSION, "mapping_revision": 0, "duration_ms": 10000,
            "frames": [[i * 100, 40, 40, 0] for i in range(100)]}
    partial = dict(full, frames=[[0, 200, 200, 0], [100, 210, 210, 255]])
    base = {"track_id": "TV10Replay", "dynamics": full}
    original, incoming = deepcopy(base), deepcopy(partial)
    result = attach_dynamics(base, partial)
    assert result == original
    assert "dynamics_pending" not in result
    assert base == original and partial == incoming


def test_v10_first_partial_legacy_and_extension():
    first = {"version": dynamics.VERSION, "mapping_revision": 0,
             "duration_ms": 10000, "frames": [[0, 40, 40, 0]]}
    state = attach_dynamics({"track_id": "TV10Legacy"}, first)
    assert state["dynamics"] == first
    assert "dynamics_pending" not in state
    additional = dict(first, frames=[[100, 60, 60, 0]])
    extended = attach_dynamics(state, additional)
    assert [f[0] for f in extended["dynamics"]["frames"]] == [0, 100]


def test_v10_pending_competitor_rejected():
    first = {"version": dynamics.VERSION, "mapping_revision": 0,
             "duration_ms": 10000, "frames": [[0, 40, 40, 0]]}
    state = attach_dynamics({}, first)
    next_capture = dict(first, mapping_revision=1, duration_ms=11000)
    pending = attach_dynamics(state, next_capture)
    assert pending["dynamics"] == first
    assert pending["dynamics_pending"] == next_capture
    competing = dict(next_capture, duration_ms=12000)
    assert attach_dynamics(pending, competing) == pending


def test_v10_complete_same_revision_new_duration():
    old = {"version": dynamics.VERSION, "mapping_revision": 0, "duration_ms": 10000,
           "frames": [[i * 100, 20, 20, 0] for i in range(100)]}
    partial = {"version": dynamics.VERSION, "mapping_revision": 0, "duration_ms": 11000,
               "frames": [[0, 50, 50, 0]]}
    state = attach_dynamics({"dynamics": old}, partial)
    assert state["dynamics"] == old
    assert state["dynamics_pending"] == partial
    remainder = dict(partial, frames=[[i * 100, 50, 50, 0] for i in range(1, 110)])
    completed = attach_dynamics(state, remainder)
    assert completed["dynamics"]["duration_ms"] == 11000
    assert len(completed["dynamics"]["frames"]) == 110
    assert "dynamics_pending" not in completed
