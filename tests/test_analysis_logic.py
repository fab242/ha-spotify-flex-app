"""Analysepaket ohne KI-Modell: ein Test-Aligner findet Tonimpulse, die als „Wörter“ an bekannten Stellen liegen.

Übernommen aus tests_aligner/test_logic.py (c2051ea) ohne Dynamik-, HTTP-, Service- und Freistell-Fälle;
dazu die Fälle für Ergebnisspeicher (Version 2) und analyze_track."""
import json

import numpy as np
import pytest

from flex.analysis import beats as B
from flex.analysis import session as S
from flex.analysis import store as ST
from flex.analysis.store import Store, better_beats, merge, public_track_result
from flex.analysis.text import language

SR_IN = S.SR_IN

# „Gesang“: jede Zeile hat Wörter an bekannten Zeiten (s) in der Aufnahme
TRUTH = [
    ("Ich geh nach Haus", [10.0, 10.6, 11.1, 11.7]),
    ("♪", []),
    ("und du bleibst hier", [16.0, 16.5, 17.2, 17.9]),
    ("Wir sehen uns wieder", [24.2, 24.8, 25.6, 26.1]),
    ("Ich geh nach Haus", [40.0, 40.6, 41.1, 41.7]),   # Wiederholung – darf nicht verwechselt werden
    ("Bis morgen früh", [47.5, 48.2, 49.0]),
]
LRC_SHIFT = -1.2   # lrclib-Zeiten 1,2 s zu früh
DUR = 60.0


def song() -> np.ndarray:
    n = int(DUR * SR_IN)
    t = np.arange(int(0.25 * SR_IN)) / SR_IN
    burst = (np.sin(2 * np.pi * 440 * t) * 12000).astype(np.int16)
    audio = np.zeros((n, 2), dtype=np.int16)
    for _, times in TRUTH:
        for w in times:
            a = int(w * SR_IN)
            audio[a:a + len(burst), 0] = burst
            audio[a:a + len(burst), 1] = burst
    return audio


def lrc():
    return [{"t": int((times[0] if times else 13.0) * 1000 + LRC_SHIFT * 1000), "text": text} for text, times in TRUTH]


class BurstAligner:
    """Ordnet die Wörter der Reihe nach den Impulsen im Fenster zu (wie ein perfektes Modell)."""

    def __init__(self, fail_on: str | None = None):
        self.calls = []
        self.fail_on = fail_on

    def align(self, wav16, text, lang):
        self.calls.append((len(wav16) / S.SR, text, lang))
        if self.fail_on and self.fail_on in text:
            return [("x", 0.0, 0.01, -9.0)] * len(text.split())
        frame = int(0.01 * S.SR)
        env = np.abs(wav16[: len(wav16) // frame * frame]).reshape(-1, frame).max(axis=1)
        on = np.flatnonzero((env[1:] > 0.1) & (env[:-1] <= 0.1)) + 1
        starts = on * 0.01
        words = text.split()
        if len(starts) < len(words):
            return None
        return [(w, float(s), float(s) + 0.25, -0.3) for w, s in zip(words, starts[: len(words)])]


class EmitAligner:
    """Wie MmsAligner mit Gesamtlauf: emit() einmal über den Titel, align_slice() schneidet Zeilen aus."""

    def __init__(self):
        self.emits = 0
        self.slices = 0
        self.aligns = 0
        self.emit_len = None

    def emit(self, wav16):
        self.emits += 1
        self.emit_len = len(wav16) / S.SR
        return np.zeros((int(DUR * 50), 4), dtype=np.float32), 20.0   # 20 ms je Schritt

    def align_slice(self, emissions, stride, a, e, text, language):
        self.slices += 1
        for t, times in TRUTH:
            if t == text and times and a - 0.5 <= times[0] <= e:
                return [(w, s - a, s - a + 0.25, -0.3) for w, s in zip(t.split(), times)]
        return None

    def align(self, wav16, text, language):
        self.aligns += 1
        return None


def run_session(sess: S.Session, aligner, max_steps=500, rough=True):
    for _ in range(max_steps):
        if rough and sess.needs_rough():
            sess.rough_align(aligner)
            continue
        i = sess.next_line()
        if i is not None:
            sess.align_line(i, aligner, -2.5)
            continue
        break


def feed(sess, audio, upto_s, chunk_s=10.0, start_s=0.0):
    pos = start_s
    while pos < upto_s:
        a, b = int(pos * SR_IN), int(min(upto_s, pos + chunk_s) * SR_IN)
        sess.add_audio(int(pos * 1000), audio[a:b].tobytes())
        pos += chunk_s


def pieces_of(audio: np.ndarray, seconds: float = 7.0) -> list[tuple[int, bytes]]:
    n = int(audio.shape[0] / SR_IN) + 1
    return [(p * 1000, audio[int(p * SR_IN):int((p + seconds) * SR_IN)].tobytes()) for p in range(0, n, int(seconds))
            if int(p * SR_IN) < audio.shape[0]]


def test_language_detection():
    assert language(["Ich geh nach Haus", "und du bleibst hier"]) == "deu"
    assert language(["I love you baby", "and you are mine"]) == "eng"


def test_words_exact_despite_wrong_lrc_times_and_repetition():
    sess = S.Session.create("T1abcdefgh", int(DUR * 1000), lrc())
    al = BurstAligner()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, al)
    res = sess.result()
    assert res["language"] == "deu" and res["complete"]
    assert res["aligned"] == 5 and res["total"] == 5
    assert abs(res["offset_ms"] - 1200) <= 30
    for line, (text, times) in zip(res["lines"], TRUTH):
        if not times:
            assert line["state"] == "skip" and line["words"] is None
            continue
        got = [w["s"] / 1000 for w in line["words"]]
        assert [w["w"] for w in line["words"]] == text.split()
        assert np.allclose(got, times, atol=0.03), (text, got, times)


def test_progressive_lines_ready_before_song_ends():
    sess = S.Session.create("T2abcdefgh", int(DUR * 1000), lrc())
    al = BurstAligner()
    audio = song()
    feed(sess, audio, 40.0)          # erst zwei Drittel gehört
    run_session(sess, al)
    done = [l.text for l in sess.lines if l.state == "done"]
    assert done[:3] == ["Ich geh nach Haus", "und du bleibst hier", "Wir sehen uns wieder"]
    assert sess.lines[4].state == "open"   # Rest folgt mit weiterem Audio
    feed(sess, audio, DUR, start_s=40.0)
    sess.finished = True
    run_session(sess, al)
    assert sess.result()["aligned"] == 5


def test_bad_line_is_left_without_words_others_fine():
    sess = S.Session.create("T3abcdefgh", int(DUR * 1000), lrc())
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner(fail_on="sehen"))
    states = [l.state for l in sess.lines]
    assert states == ["done", "skip", "done", "failed", "done", "done"]
    assert sess.lines[3].words is None and any("verworfen" in m for m in sess.log)


def test_skipped_part_of_song_and_merge_later():
    audio = song()
    s1 = S.Session.create("T4abcdefgh", int(DUR * 1000), lrc())
    feed(s1, audio, 36.0)            # Titel nach 36 s übersprungen
    s1.finished = True
    run_session(s1, BurstAligner())
    r1 = s1.result()
    assert not merge(None, r1)["complete"] and r1["aligned"] == 3
    s2 = S.Session.create("T4abcdefgh", int(DUR * 1000), lrc())
    feed(s2, audio, DUR, start_s=35.0)  # später ab 35 s gehört
    s2.finished = True
    run_session(s2, BurstAligner())
    m = merge(r1, s2.result())
    assert m["aligned"] == 5 and m["complete"]


def test_cap_ends_on_mix():
    res = [("a", 1.0, 1.3, -0.1), ("b", 1.4, 1.7, -0.1), ("c", 1.8, 7.5, -0.1)]
    capped = S.Session._cap_ends(res)
    assert capped[2][2] == 2.8 and capped[0][2] == 1.3


def test_chunk_boundaries_off_the_grid_leave_no_holes():
    """Wie in der App: Stücke von 10,023 s – jede Zeile muss trotzdem drankommen."""
    sess = S.Session.create("Tgridabcde", int(DUR * 1000), lrc())
    feed(sess, song(), DUR, chunk_s=10.023)
    sess.finished = True
    run_session(sess, BurstAligner())
    res = sess.result()
    assert res["aligned"] == 5 and res["complete"], [(l.text, l.state) for l in sess.lines]
    assert sess.raw_cov[: int(DUR / S.COV)].all()


def test_untimed_text_is_placed_after_the_song_was_heard():
    lines = [{"text": text} for text, _ in TRUTH]                 # eigener Text, keine Zeitstempel
    sess = S.Session.create("T7abcdefgh", int(DUR * 1000), lines)
    assert sess.untimed
    al = BurstAligner()
    audio = song()
    feed(sess, audio, 40.0)
    run_session(sess, al)
    assert not sess.needs_rough() and not al.calls                  # erst wenn (fast) alles gehört ist
    feed(sess, audio, DUR, start_s=40.0)
    assert sess.needs_rough()
    sess.rough_align(al)
    assert sess.rough == "done" and al.calls[0][0] > 55             # ein Durchgang über den ganzen Titel
    sess.finished = True
    run_session(sess, al)
    res = sess.result()
    assert res["complete"] and res["aligned"] == 5 and res["untimed"]
    for line, (text, times) in zip(res["lines"], TRUTH):
        if times:
            assert abs(line["t"] - times[0] * 1000) <= 30
            assert np.allclose([w["s"] / 1000 for w in line["words"]], times, atol=0.03)
        else:
            assert line["t"] is not None and line["state"] == "skip"


def test_untimed_not_heard_enough_stays_open_for_next_time():
    sess = S.Session.create("T8abcdefgh", int(DUR * 1000), [{"text": t} for t, _ in TRUTH])
    feed(sess, song(), 30.0)
    sess.finished = True
    assert not sess.has_work()                                      # Sitzung kann geschlossen werden
    assert not sess.result()["complete"]                            # nächstes Abspielen versucht es erneut


@pytest.mark.parametrize("span,expected", [(42.0, "failed"), (175.0, "done")])
def test_untimed_rough_rejects_compressed_but_accepts_spread_word_times(span, expected):
    """80 Zeilen dürfen nicht künstlich auf 42 s einer 231-s-Aufnahme gedrängt werden."""
    class WholeSongAligner:
        def align(self, wav16, text, lang):
            words = text.split()
            count = len(words)
            return [(w, 1.0 + span * i / (count - 1), 1.1 + span * i / (count - 1), -0.3)
                    for i, w in enumerate(words)]

    lines = [{"text": "Many short words in each line"} for _ in range(80)]
    sess = S.Session.create("Tcompressed", 231000, lines)
    assert sess.untimed and all(l.t is None for l in sess.lines)
    sess.rough_align(WholeSongAligner())
    assert sess.rough == expected
    if expected == "failed":
        assert all(l.t is None for l in sess.lines)
        assert any("Grobe Anlage unplausibel" in msg for msg in sess.log)
        assert not sess.result()["complete"]
    else:
        assert sess.lines[-1].t - sess.lines[0].t > 170000
        assert all(l.t is not None for l in sess.lines)


def test_untimed_rough_failure_is_reported():
    class Nope:
        def align(self, *a):
            return None
    sess = S.Session.create("T9abcdefgh", int(DUR * 1000), [{"text": t} for t, _ in TRUTH])
    feed(sess, song(), DUR)
    sess.finished = True
    sess.rough_align(Nope())
    assert sess.rough == "failed" and not sess.has_work() and not sess.result()["complete"]


class TextAligner:
    """Wie ein echtes Modell: findet eine Zeile nur, wenn ihr Gesang im Fenster liegt (Wiederholungen: die
    erste Fundstelle ab Fensteranfang); sonst schlechte Treffsicherheit."""

    def __init__(self):
        self.calls = []

    def align(self, wav16, text, lang):
        self.calls.append((len(wav16) / S.SR, text, lang))
        win = len(wav16) / S.SR
        if win > 45:                                   # ganzer Titel: alle Wörter an ihren echten Stellen
            out = []
            for t, times in TRUTH:
                out += [(w, s, s + 0.25, -0.3) for w, s in zip(t.split(), times)]
            return out if len(out) == len(text.split()) else None
        return None


def test_wrong_version_times_are_thrown_away_and_retimed(monkeypatch):
    monkeypatch.setattr(S, "CHECK_TIMED", True)
    # lrclib-Zeiten gehören zu einer anderen Fassung: Zeilenweise passt nichts (Fenster finden den Text nicht)
    sess = S.Session.create("TBabcdefgh", int(DUR * 1000), lrc())
    al = TextAligner()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, al, rough=False)
    assert sess.result()["aligned"] == 0
    al = BurstAligner()                                # nach der Neuanlage stimmen die Fenster
    assert sess.has_work() and sess.needs_rough()
    sess.rough_align(TextAligner())
    assert sess.retimed and sess.check["action"] == "redone"
    run_session(sess, al)
    res = sess.result()
    assert res["complete"] and res["aligned"] == 5 and res["retimed"]
    for line, (text, times) in zip(res["lines"], TRUTH):
        if times:
            assert abs(line["t"] - times[0] * 1000) <= 30, (text, line["t"])
            assert abs(line["words"][0]["s"] - times[0] * 1000) <= 30


def test_locked_in_wrong_offset_is_caught_by_whole_song_check(monkeypatch):
    """Zeilenweise hat sich ein falscher Versatz festgesetzt (alle Zeilen ~6 s zu spät angelegt):
    die Gegenprobe über den ganzen Titel erkennt das und legt alles neu an."""
    monkeypatch.setattr(S, "CHECK_TIMED", True)
    sess = S.Session.create("TEabcdefgh", int(DUR * 1000), lrc())
    feed(sess, song(), DUR)
    sess.finished = True
    for line, (text, times) in zip(sess.lines, TRUTH):
        if times:
            line.state, line.source = "done", "mix"
            line.words = [{"w": w, "s": int((s + 6.0) * 1000), "e": int((s + 6.25) * 1000)}
                          for w, s in zip(text.split(), times)]
    assert sess.needs_rough()
    sess.rough_align(TextAligner())
    assert sess.check["action"] == "redone" and abs(sess.check["lines_vs_rough_ms"] - 6000) <= 50
    assert abs(sess.check["rough_vs_lrclib_ms"] - 1200) <= 50       # lrclib in diesem Test 1,2 s zu früh
    run_session(sess, BurstAligner())
    res = sess.result()
    assert res["complete"] and res["aligned"] == 5 and res["retimed"]
    for line, (text, times) in zip(res["lines"], TRUTH):
        if times:
            assert np.allclose([w["s"] / 1000 for w in line["words"]], times, atol=0.03), (text, line["words"])


def test_good_result_is_confirmed_by_check(monkeypatch):
    monkeypatch.setattr(S, "CHECK_TIMED", True)
    sess = S.Session.create("TFabcdefgh", int(DUR * 1000), lrc())
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner(), rough=False)
    before = [l.words for l in sess.lines]
    assert sess.needs_rough()
    sess.rough_align(TextAligner())
    assert sess.check["action"] == "kept" and not sess.retimed and not sess.has_work()
    assert [l.words for l in sess.lines] == before


def test_merge_never_replaces_a_better_result_with_a_worse_check():
    old = {"lines": [{"t": 0, "text": "a", "state": "done", "words": [{"w": "a", "s": 9000, "e": 9200}]}],
           "aligned": 1, "total": 1, "complete": True}
    new = {"lines": [{"t": 3000, "text": "a", "state": "failed", "words": None}], "aligned": 0, "total": 1,
           "complete": True, "retimed": True, "check": {"action": "redone"}}
    assert merge(old, new)["lines"][0]["words"] == old["lines"][0]["words"]
    better = dict(new, aligned=1, lines=[{"t": 3000, "text": "a", "state": "done", "words": [{"w": "a", "s": 3000, "e": 3200}]}])
    assert merge(old, better)["lines"][0]["words"][0]["s"] == 3000


def test_worse_redo_is_thrown_away(monkeypatch):
    monkeypatch.setattr(S, "CHECK_TIMED", True)
    sess = S.Session.create("TGabcdefgh", int(DUR * 1000), lrc())
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner(), rough=False)
    before = [l.words for l in sess.lines]

    class Shifted(TextAligner):                        # Gegenprobe 3 s daneben (z. B. falsch erkannter Anfang)
        def align(self, wav16, text, lang):
            res = super().align(wav16, text, lang)
            return [(w, s + 3.0, e + 3.0, sc) for w, s, e, sc in res] if res else None

    class Nothing:
        def align(self, *a):
            return None

    sess.rough_align(Shifted())
    assert sess.check["action"] == "redone"
    run_session(sess, Nothing(), rough=False)
    res = sess.result()
    assert [l.words for l in sess.lines] == before and not res["retimed"]
    assert res["check"]["action"] == "kept" and "schlechter" in res["check"]["note"] and res["complete"]


def test_timed_lyrics_get_no_whole_song_check_by_default_and_keep_reasons():
    sess = S.Session.create("TIabcdefgh", int(DUR * 1000), lrc())
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner(fail_on="sehen"))
    res = sess.result()
    assert res["complete"] and res["check"] is None and not sess.needs_rough()
    assert res["lines"][3]["reason"] and any("verworfen" in m for m in res["log"])


def test_offset_needs_three_spaced_consistent_anchors():
    """Two incorrectly aligned rows must not lock the narrow search window."""
    sess = S.Session.create("Tanchor123", int(DUR * 1000), lrc())
    indices = (0, 2, 3)
    for i in indices[:2]:
        line = sess.lines[i]
        line.state = "done"
        line.words = [{"w": "test", "s": line.t + 6000, "e": line.t + 6200}]
        sess._update_offset()
    assert sess.offset is None, "two rows are not enough to lock an offset"
    line = sess.lines[indices[2]]
    line.state = "done"
    line.words = [{"w": "test", "s": line.t + 1200, "e": line.t + 1400}]
    sess._update_offset()
    assert sess.offset is None, "two false matches plus one real match are not consensus"
    # After enough stable, separated anchors a real drift can still be locked.
    for i in indices:
        line = sess.lines[i]
        line.words = [{"w": "test", "s": line.t + 1200, "e": line.t + 1400}]
    sess._update_offset()
    assert abs(sess.offset - 1.2) < 0.001


def test_mapping_revision_retries_completed_old_timebase():
    lines = lrc()
    old_lines = []
    for line in lines:
        old_lines.append(dict(line, state="skip" if line["text"] == "♪" else "done",
                              words=None if line["text"] == "♪" else
                              [{"w": "wrong", "s": line["t"] + 7000, "e": line["t"] + 7250}]))
    old = {"track_id": "Tmap123456", "duration_ms": int(DUR * 1000),
           "mapping_revision": 0, "complete": True, "aligned": 5, "total": 5, "lines": old_lines}
    sess = S.Session.create("Tmap123456", int(DUR * 1000), lines, mapping_revision=1)
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner())
    fresh = sess.result()
    assert fresh["complete"] and fresh["aligned"] == 5 and fresh["mapping_revision"] == 1
    assert merge(old, fresh)["mapping_revision"] == 1
    assert merge(old, fresh)["lines"][0]["words"][0]["s"] < 20000
    # Do not throw away an old result for a new run with too little coverage.
    incomplete = dict(fresh, aligned=1, complete=False)
    assert merge(old, incomplete) == old
    less = dict(fresh, aligned=2)
    assert merge(old, less) == old
    assert merge(fresh, old) == fresh


# ---------------------------------------------------------------- Takterkennung
def drum_song(bpm: float, dur: float = 60.0, first: float = 0.37, seed: int = 0) -> np.ndarray:
    """Bassdrum auf den Schlägen, Hi-Hat auf den Offbeats, leises Rauschen und ein Akkordteppich."""
    rng = np.random.default_rng(seed)
    n = int(dur * SR_IN)
    a = np.zeros(n, np.float32)
    t = np.arange(int(0.12 * SR_IN)) / SR_IN
    kick = (np.sin(2 * np.pi * 60 * t * (1 - t * 3)) * np.exp(-t * 30)).astype(np.float32)
    hl = int(0.03 * SR_IN)
    hat = (rng.standard_normal(hl) * np.exp(-np.arange(hl) / SR_IN * 120)).astype(np.float32) * 0.3
    period, k = 60.0 / bpm, first
    while k < dur - 1.0:
        i, j = int(k * SR_IN), int((k + period / 2) * SR_IN)
        a[i:i + len(kick)] += kick * 0.8
        a[j:j + hl] += hat
        k += period
    tt = np.arange(n) / SR_IN
    a += rng.standard_normal(n).astype(np.float32) * 0.02 + 0.1 * np.sin(2 * np.pi * 220 * tt)
    x = (np.clip(a, -1, 1) * 20000).astype(np.int16)
    return np.stack([x, x], 1)


@pytest.mark.parametrize("bpm", [85, 120, 128, 174])
def test_beats_tempo_and_phase(bpm):
    res = B.analyze(drum_song(bpm))
    assert abs(res["bpm"] - bpm) < 0.5, res
    period = 60000 / bpm
    err = (res["offset_ms"] - 370) % period
    assert min(err, period - err) < 40, res
    assert res["confidence"] >= 0.6


def test_beats_noise_has_low_confidence_and_gaps_are_ignored():
    noise = (np.random.default_rng(1).standard_normal((int(60 * SR_IN), 2)) * 3000).astype(np.int16)
    assert B.analyze(noise)["confidence"] < 0.3
    x = drum_song(120)
    cov = np.ones(601, bool)
    cov[200:300] = False
    x[200 * 4410:300 * 4410] = 0
    assert abs(B.analyze(x, cov, 0.1)["bpm"] - 120) < 0.5
    assert B.analyze(drum_song(120, dur=10)) is None          # zu wenig gehört


def test_new_beat_capture_stores_identity_after_detection():
    sess = S.Session.create("TBeatMeta01", 60000, [], beats_only=True, mapping_revision=1)
    feed(sess, drum_song(120), 60)
    sess.detect_beats()
    assert sess.beats["duration_ms"] == 60000
    assert sess.beats["mapping_revision"] == 1


def test_matching_beats_identity_and_newer_identity_beats_win():
    current = {"version": 1, "bpm": 122, "covered_ms": 1000, "duration_ms": 10000, "mapping_revision": 1}
    older = {"version": 1, "bpm": 90, "covered_ms": 60000, "duration_ms": 10000, "mapping_revision": 0}
    assert better_beats(older, current) == current
    assert better_beats(current, None) == current
    more = dict(current, covered_ms=5000)
    assert better_beats(current, more) == more


def test_beats_for_capture_never_publishes_another_identity():
    old = {"version": 1, "bpm": 110, "covered_ms": 50000, "duration_ms": 10000, "mapping_revision": 0}
    assert ST.beats_for_capture(old, None, 11000, 1) is None
    assert ST.beats_for_capture(old, None, 10000, 0) == old


# ---------------------------------------------------------------- Zusammenführen
@pytest.mark.parametrize("old_ms,new_ms", [(180000, 185000), (185000, 180000)])
@pytest.mark.parametrize("new_complete", [False, True])
def test_merge_different_durations_never_imports_old_lyrics(old_ms, new_ms, new_complete):
    tid = "TDurationMerge"
    old = {
        "track_id": tid, "duration_ms": old_ms, "mapping_revision": 1,
        "lines": [{"t": 1000, "text": "first", "state": "done",
                   "words": [{"w": "first", "s": 1234, "e": 1500}]},
                  {"t": 3000, "text": "second", "state": "done",
                   "words": [{"w": "second", "s": 3200, "e": 3500}]}],
        "aligned": 2, "complete": True,
        "beats": {"version": 1, "bpm": 123, "duration_ms": old_ms, "mapping_revision": 1},
    }
    new = {
        "track_id": tid, "duration_ms": new_ms, "mapping_revision": 1,
        "lines": [{"t": 2000, "text": "first", "state": "done" if new_complete else "open",
                   "words": [{"w": "first", "s": 2100, "e": 2400}] if new_complete else None},
                  {"t": 4000, "text": "second", "state": "open", "words": None}],
        "aligned": int(new_complete), "complete": False, "beats": None,
    }
    result = merge(old, new)
    assert result["duration_ms"] == new_ms
    assert result["mapping_revision"] == 1
    assert result["lines"] == new["lines"]
    assert result["aligned"] == int(new_complete)
    assert result["complete"] is False
    assert result["beats"] is None  # old-duration beat grid is never copied


def test_merge_same_duration_still_reuses_completed_lyrics():
    old = {
        "track_id": "TSameMerge1", "duration_ms": 10000, "mapping_revision": 1,
        "lines": [{"t": 1000, "text": "first", "state": "done",
                   "words": [{"w": "first", "s": 1200, "e": 1400}]},
                  {"t": 3000, "text": "second", "state": "open", "words": None}],
    }
    new = {
        "track_id": "TSameMerge1", "duration_ms": 10000, "mapping_revision": 1,
        "lines": [{"t": 1000, "text": "first", "state": "open", "words": None},
                  {"t": 3000, "text": "second", "state": "open", "words": None}],
    }
    result = merge(old, new)
    assert result["lines"][0]["state"] == "done"
    assert result["lines"][0]["words"] == old["lines"][0]["words"]


def test_merge_keeps_done_lines():
    """Bereits angelegte Zeilen bleiben; nur fehlende oder schlechtere Zeilen werden ergänzt."""
    w = lambda s: [{"w": "x", "s": s, "e": s + 200}]  # noqa: E731
    base = {"track_id": "TKeepDone12", "duration_ms": 60000, "mapping_revision": 1}
    old = dict(base, aligned=1, total=3, complete=False, lines=[
        {"t": 0, "text": "a", "state": "done", "words": w(100)},
        {"t": 5000, "text": "b", "state": "failed", "words": None},
        {"t": 9000, "text": "c", "state": "open", "words": None},
    ])
    new = dict(base, aligned=2, total=3, complete=False, lines=[
        {"t": 0, "text": "a", "state": "failed", "words": None},        # schlechter: darf Fertiges nicht ersetzen
        {"t": 5000, "text": "b", "state": "done", "words": w(5100)},    # besser: wird ergänzt
        {"t": 9000, "text": "c", "state": "open", "words": None},
    ])
    out = merge(old, new)
    assert [l["state"] for l in out["lines"]] == ["done", "done", "open"]
    assert out["lines"][0]["words"] == w(100) and out["lines"][1]["words"] == w(5100)
    assert out["aligned"] == 2 and out["complete"] is False
    assert merge(None, new) == new


def test_v10_lyrics_capture_replacement_never_reuses_old_word_times():
    old = {"track_id": "TV10Lyrics", "duration_ms": 10000, "mapping_revision": 0,
           "complete": True, "aligned": 1,
           "lines": [{"text": "A", "state": "done",
                      "words": [{"w": "A", "s": 100, "e": 200}]}]}
    partial = {"track_id": "TV10Lyrics", "duration_ms": 11000, "mapping_revision": 0,
               "complete": False, "aligned": 0,
               "lines": [{"text": "A", "state": "open", "words": None}]}
    result = merge(old, partial)
    assert result["duration_ms"] == 11000
    assert result["lines"] == partial["lines"]
    assert result["aligned"] == 0
    complete = dict(partial, complete=True, aligned=1,
                    lines=[{"text": "A", "state": "done",
                            "words": [{"w": "A", "s": 150, "e": 250}]}])
    assert merge(old, complete)["lines"] == complete["lines"]
    changed = dict(complete, lines=[{"text": "B", "state": "done",
                                     "words": [{"w": "B", "s": 150, "e": 250}]}])
    assert merge(old, changed)["lines"][0]["text"] == "B"


def test_public_track_result_hides_legacy_dynamics():
    assert public_track_result(None) is None
    data = {"track_id": "TPublic1234", "lines": [], "dynamics": {"frames": []}, "dynamics_pending": {}, "beats": None}
    assert public_track_result(data) == {"track_id": "TPublic1234", "lines": [], "beats": None}
    assert "dynamics" in data     # Eingabe bleibt unverändert


# ---------------------------------------------------------------- Ergebnisspeicher
def test_store_reads_v1(tmp_path):
    (tmp_path / "TOldFile123.json").write_text(json.dumps(
        {"version": 1, "track_id": "TOldFile123", "lines": [], "aligned": 0, "total": 0}))
    store = Store(tmp_path)
    got = store.get("TOldFile123")
    assert got["version"] == 1 and got["track_id"] == "TOldFile123"
    store.put(got)
    assert json.loads((tmp_path / "TOldFile123.json").read_text())["version"] == ST.RESULT_VERSION == 2
    assert store.get("TOldFile123")["version"] == 2
    assert got["version"] == 1      # put verändert das übergebene Dict nicht


def test_store_roundtrip_ids_delete_and_atomic_write(tmp_path):
    store = Store(tmp_path / "unterordner" / "tracks")      # wird erst beim Speichern angelegt
    assert not store.dir.exists()                           # App-Start legt nichts an (CI ohne /data)
    assert store.get("TNothing123") is None and store.ids() == set()
    assert store.delete("TNothing123") is False
    store.put({"track_id": "TStore12345", "lines": [{"text": "Zeile ♪ äöü"}]})
    store.put({"track_id": "TStore67890", "lines": []})
    assert store.ids() == {"TStore12345", "TStore67890"}
    assert store.get("TStore12345")["lines"][0]["text"] == "Zeile ♪ äöü"
    assert not list(store.dir.glob("*.tmp"))                # nichts Halbfertiges bleibt liegen
    assert store.delete("TStore12345") is True and store.delete("TStore12345") is False
    assert store.ids() == {"TStore67890"}


def test_store_rejects_bad_ids_and_ignores_broken_files(tmp_path):
    store = Store(tmp_path)
    for bad in ("../etc", "kurz", "", "a b c d e f g h"):
        with pytest.raises(ST.AlignError):
            store.get(bad)
    (tmp_path / "TBroken1234.json").write_text("{kaputt")
    assert store.get("TBroken1234") is None


def test_store_default_directory():
    import inspect
    from pathlib import Path
    assert inspect.signature(Store.__init__).parameters["directory"].default == Path("/data/tracks")


# ---------------------------------------------------------------- Ganzer Titel in einem Schritt
META = {"track_id": "TAnalyze12", "duration_ms": int(DUR * 1000), "lines": lrc(), "mapping_revision": 1}


def test_analyze_track_whole_song_is_complete_and_merge_ready():
    rec = S.analyze_track(dict(META), pieces_of(song()), BurstAligner())
    assert rec["track_id"] == "TAnalyze12" and rec["version"] == ST.RESULT_VERSION
    assert rec["complete"] and rec["aligned"] == 5 and rec["total"] == 5 and rec["mapping_revision"] == 1
    for line, (text, times) in zip(rec["lines"], TRUTH):
        if times:
            assert np.allclose([w["s"] / 1000 for w in line["words"]], times, atol=0.03)
    assert merge(None, rec) == rec
    again = merge(rec, S.analyze_track(dict(META), pieces_of(song()), BurstAligner()))
    assert again["aligned"] == 5 and again["complete"]


def test_no_dynamics_in_result():
    rec = S.analyze_track(dict(META, dynamics_only=True), pieces_of(song()), EmitAligner())
    assert "dynamics" not in rec and "dynamics_pending" not in rec
    assert rec["aligned"] == 5          # dynamics_only wird ignoriert: ganz normale Analyse
    only = S.analyze_track({"track_id": "TOnlyBeats1", "duration_ms": 60000, "lines": [], "beats_only": True,
                            "dynamics_only": True}, pieces_of(drum_song(110)), BurstAligner())
    assert "dynamics" not in only and "dynamics_pending" not in only


def test_analyze_track_runs_model_once_over_the_whole_track():
    al = EmitAligner()
    rec = S.analyze_track(dict(META), pieces_of(song()), al)
    assert al.emits == 1 and al.aligns == 0 and al.slices >= 5
    assert al.emit_len == pytest.approx(DUR, abs=0.1)
    assert rec["complete"] and rec["aligned"] == 5
    assert abs(rec["lines"][4]["words"][0]["s"] - 40000) <= 30      # Wiederholung nicht verwechselt


def test_analyze_track_order_beats_first_then_one_model_run_then_lines(monkeypatch):
    order = []
    orig = S.Session.detect_beats
    monkeypatch.setattr(S.Session, "detect_beats", lambda self: (order.append("beats"), orig(self))[1])
    orig_emit = EmitAligner.emit
    monkeypatch.setattr(EmitAligner, "emit", lambda self, w: (order.append("emit"), orig_emit(self, w))[1])
    orig_slice = EmitAligner.align_slice
    monkeypatch.setattr(EmitAligner, "align_slice",
                        lambda self, *a: (order.append("line"), orig_slice(self, *a))[1])
    S.analyze_track(dict(META), pieces_of(song()), EmitAligner())
    assert order[0] == "beats" and order[1] == "emit" and set(order[2:]) == {"line"}
    assert order.count("emit") == 1


def test_analyze_track_drops_stereo_before_the_model_run():
    seen = {}

    class Probe(EmitAligner):
        def emit(self, wav16):
            seen["dtype"], seen["ndim"] = wav16.dtype, wav16.ndim
            return super().emit(wav16)

    sessions = []
    orig = S.Session.create.__func__

    def spy(cls, *a, **k):
        s = orig(cls, *a, **k)
        sessions.append(s)
        return s

    import unittest.mock as mock
    with mock.patch.object(S.Session, "create", classmethod(spy)):
        S.analyze_track(dict(META), pieces_of(song()), Probe())
    assert seen == {"dtype": np.dtype("float32"), "ndim": 1}
    assert sessions[0].raw.shape[0] == 0 and sessions[0].wav16 is None     # Stereo-Original verworfen, danach auch 16 kHz


def test_analyze_track_falls_back_to_line_by_line_without_emit():
    al = BurstAligner()
    rec = S.analyze_track(dict(META), pieces_of(song()), al)
    assert rec["aligned"] == 5 and len(al.calls) == 5


def test_analyze_track_beats_only_keeps_no_lyrics():
    meta = {"track_id": "TBeatsOne1", "duration_ms": 60000, "lines": [], "beats_only": True, "mapping_revision": 1}
    rec = S.analyze_track(meta, pieces_of(drum_song(110)), BurstAligner())
    assert abs(rec["beats"]["bpm"] - 110) < 0.5 and rec["beats"]["mapping_revision"] == 1
    assert rec["beats_only"] and not rec["complete"] and rec["lines"] == [] and rec["total"] == 0
    # ohne Liedtext und ohne beats_only: ebenfalls nur Takt
    meta2 = {"track_id": "TBeatsTwo1", "duration_ms": 60000, "mapping_revision": 0}
    assert abs(S.analyze_track(meta2, pieces_of(drum_song(96)), BurstAligner())["beats"]["bpm"] - 96) < 0.5


def test_merge_record_keeps_lyrics_for_beats_only_and_beats_for_new_lyrics():
    lyrics = S.analyze_track(dict(META, mapping_revision=0), pieces_of(song()), BurstAligner())
    beats = S.analyze_track({"track_id": "TAnalyze12", "duration_ms": 60000, "lines": [], "beats_only": True},
                            pieces_of(drum_song(96)), BurstAligner())
    assert abs(beats["beats"]["bpm"] - 96) < 0.5
    # Takt-Ergebnis überschreibt keine Liedtextdaten, bringt aber den Takt mit
    out = ST.merge_record(lyrics, beats)
    assert out["lines"] == lyrics["lines"] and out["complete"] and out["aligned"] == 5
    assert abs(out["beats"]["bpm"] - 96) < 0.5
    # ein später gerechneter neuer Liedtext lässt den bekannten Takt (gleiche Aufnahme) nicht fallen
    neu = S.analyze_track(dict(META, mapping_revision=0, lines=[{"t": 0, "text": "neu da"}]),
                          pieces_of(song())[:1], BurstAligner())      # nur 7 s gehört: kein Takt
    assert neu["beats"] is None
    kept = ST.merge_record(out, neu)
    assert abs(kept["beats"]["bpm"] - 96) < 0.5 and kept["lines"][0]["text"] == "neu da"
    # andere Aufnahme (Länge): alter Takt wird nicht unter der neuen Zeitbasis veröffentlicht
    other = dict(neu, duration_ms=70000)
    assert ST.merge_record(out, other)["beats"] is None
    assert ST.merge_record(None, neu) == neu


@pytest.mark.parametrize("bad", [
    {"duration_ms": 5000, "lines": lrc()},                      # zu kurz
    {"duration_ms": 21 * 60_000, "lines": lrc()},               # zu lang
    {"duration_ms": 60000, "lines": lrc(), "mapping_revision": 2},
    {"duration_ms": 60000, "lines": lrc(), "track_id": "../x"},
])
def test_analyze_track_rejects_bad_meta(bad):
    meta = dict({"track_id": "TBadMeta123"}, **bad)
    with pytest.raises(ST.AlignError):
        S.analyze_track(meta, [], BurstAligner())


def test_analyze_track_without_audio_is_not_complete():
    rec = S.analyze_track(dict(META), [], BurstAligner())
    assert not rec["complete"] and rec["aligned"] == 0 and rec["beats"] is None


def test_analyze_track_never_writes_to_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    S.analyze_track(dict(META), pieces_of(song()), BurstAligner())
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------- Build-Dateien
def test_build_files_install_analysis_packages_and_model():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    req = (root / "spotify_flex/requirements-analysis.txt").read_text().split()
    names = {r.split("=")[0].split(">")[0].split("<")[0] for r in req}
    assert {"aiohttp", "numpy", "onnxruntime", "ctc-forced-aligner", "scipy"} <= names and "onnx" not in names
    docker = (root / "spotify_flex/Dockerfile").read_text()
    assert "libsndfile1 libsamplerate0 espeak-ng" in docker and "ffmpeg" in docker
    assert docker.index("requirements-analysis.txt") < docker.index("COPY rootfs /")
    assert "ENV ALIGNER_MODEL_DIR=/models" in docker
    assert docker.index("/models/align/mms-fa.onnx") < docker.index("COPY rootfs /")
    # Pfad im Code und im Dockerfile stimmen überein
    from flex.analysis import engines
    assert str(engines.MODEL_DIR / "align" / "mms-fa.onnx") == "/models/align/mms-fa.onnx"
    ci = (root / ".github/workflows/checks.yml").read_text()
    assert "name: release-tools" in ci and "spotify_flex/requirements-analysis.txt" in ci


def test_source_deviation_matched_missing_and_untimed():
    from flex.lyricsync import source_deviation
    ana = {"lines": [{"text": "eins", "words": [{"s": 1100}]}, {"text": "zwei", "words": [{"s": 1900}]},
                     {"text": "drei", "words": []}, {"text": "vier", "words": [{"s": 5000}]}]}
    src = {"lines": [{"t": 1000, "text": "eins"}, {"t": 2000, "text": "zwei"}, {"t": 3000, "text": "drei"},
                     {"t": 4000, "text": "anders"}]}
    r = source_deviation(src, ana)
    assert (r["src_dev_median_ms"], r["src_dev_max_abs_ms"], r["src_matched"], r["src_dev_why"]) == (0, 100, 2, None)
    assert source_deviation(None, ana)["src_dev_why"] == "no_source"
    assert source_deviation({"lines": []}, ana)["src_dev_median_ms"] is None
    assert source_deviation(src, None)["src_dev_why"] == "no_result"
    untimed = {"lines": [{"text": "eins"}, {"text": "zwei"}]}
    r = source_deviation(untimed, ana)
    assert r["src_dev_why"] == "untimed" and r["src_dev_median_ms"] is None and r["src_matched"] == 0


def test_analyze_track_empties_the_callers_piece_list():
    pieces = pieces_of(song())
    assert pieces
    rec = S.analyze_track(dict(META), pieces, EmitAligner())
    assert rec["aligned"] == 5
    assert pieces == []                  # Stereo-Audio gehört nach dem Einlesen nur noch der Sitzung


# ---------------------------------------------------------------- Lücken der Aufnahme (2.0.0-b3)
def test_result_reports_merged_gaps_within_duration():
    s = S.Session.create("TGaps12345", 20000, [{"t": 1000, "text": "Hallo Welt"}])
    audio = np.zeros((int(20 * SR_IN), 2), dtype=np.int16)
    feed(s, audio, 0.5)                          # 0 … 0,5 s
    feed(s, audio, 12.0, chunk_s=1.0, start_s=3.0)   # 3 … 12 s in Stücken: zusammenhängend
    feed(s, audio, 20.0, start_s=15.0)           # 15 … 20 s
    res = s.result()
    assert res["gaps_ms"] == [[500, 3000], [12000, 15000]]
    assert res["covered_ms"] == 500
    full = S.Session.create("TGaps12345", 20000, [{"t": 1000, "text": "Hallo Welt"}])
    feed(full, audio, 20.0)
    assert full.result()["gaps_ms"] == []
    empty = S.Session.create("TGaps12345", 20000, [{"t": 1000, "text": "Hallo Welt"}])
    assert empty.result()["gaps_ms"] == [[0, 20000]]


def test_analyze_track_records_gaps_also_for_beats_only():
    pieces = [p for p in pieces_of(drum_song(110)) if not 7000 <= p[0] < 21000]   # 7 … 21 s fehlen
    rec = S.analyze_track({"track_id": "TBeatsGap1", "duration_ms": 60000, "lines": [], "beats_only": True},
                          pieces, BurstAligner())
    assert rec["beats_only"] and rec["gaps_ms"] == [[7000, 21000]]
    lyr = S.analyze_track(dict(META), [p for p in pieces_of(song()) if p[0] != 0], BurstAligner())
    assert lyr["gaps_ms"] == [[0, 7000]]


def test_merge_keeps_the_newest_gaps_and_public_result_shows_them():
    old = S.analyze_track(dict(META), pieces_of(song()), BurstAligner())
    assert old["gaps_ms"] == []
    new = S.analyze_track(dict(META), [p for p in pieces_of(song()) if p[0] != 0], BurstAligner())
    assert merge(old, new)["gaps_ms"] == [[0, 7000]]
    assert ST.merge_record(old, new)["gaps_ms"] == [[0, 7000]]
    # andere Aufnahme, unvollständig: alter Liedtext bleibt, die Lücken sind trotzdem die neuesten
    newer_rev = dict(new, mapping_revision=2, complete=False)
    kept = ST.merge_record(old, newer_rev)
    assert kept["lines"] == old["lines"] and kept["gaps_ms"] == [[0, 7000]]
    # reines Takt-Ergebnis: Liedtext bleibt, Lücken kommen aus dem Takt-Mitschnitt
    beats = S.analyze_track({"track_id": "TAnalyze12", "duration_ms": 60000, "lines": [], "beats_only": True,
                             "mapping_revision": 1}, [p for p in pieces_of(drum_song(96)) if p[0] != 14000],
                            BurstAligner())
    out = ST.merge_record(old, beats)
    assert out["lines"] == old["lines"] and out["gaps_ms"] == [[14000, 21000]]
    assert public_track_result(out)["gaps_ms"] == [[14000, 21000]]
