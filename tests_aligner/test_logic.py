"""Logik ohne KI-Modelle: ein Test-Aligner findet Tonimpulse, die als „Wörter“ an bekannten Stellen liegen."""
import asyncio
import json
import threading
import time

import numpy as np
import pytest

from aligner import service as SV
from aligner import session as S
from aligner.service import Service, Store, merge
from aligner.text import language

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
BEATS_OK = {"version": 1, "bpm": 120.0, "offset_ms": 0, "confidence": 1.0, "covered_ms": 60000,
            "duration_ms": 60000, "mapping_revision": 0}  # Takt schon bekannt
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


def run_session(sess: S.Session, aligner, sep=None, max_steps=500, rough=True):
    for _ in range(max_steps):
        if rough and sess.needs_rough():
            sess.rough_align(aligner)
            continue
        b = sess.next_block()
        if b is not None:
            sess.separate_block(b, sep)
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


def test_service_end_to_end_with_http(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from aligner.server import build_app

    async def run():
        svc = Service(Store(tmp_path), None, BurstAligner())
        client = TestClient(TestServer(build_app(svc, token="geheim")))
        await client.start_server()
        h = {"Authorization": "Bearer geheim"}
        r = await client.post("/tracks/T5abcdefgh/start", json={"duration_ms": int(DUR * 1000), "lines": lrc()})
        assert r.status == 401
        r = await client.post("/tracks/T5abcdefgh/start", json={"duration_ms": int(DUR * 1000), "lines": lrc(),
                                                                "mapping_revision": 1}, headers=h)
        assert (await r.json())["state"] == "started"
        audio = song()
        for pos in range(0, int(DUR), 15):
            chunk = audio[pos * SR_IN:(pos + 15) * SR_IN].tobytes()
            r = await client.post(f"/tracks/T5abcdefgh/audio?pos_ms={pos * 1000}", data=chunk, headers=h)
            assert r.status == 200
        await client.post("/tracks/T5abcdefgh/finish", headers=h)
        for _ in range(500):
            if not svc.step():
                break
        r = await client.get("/tracks/T5abcdefgh", headers=h)
        res = await r.json()
        assert res["complete"] and res["aligned"] == 5 and res["mapping_revision"] == 1
        assert json.loads((tmp_path / "T5abcdefgh.json").read_text())["aligned"] == 5
        r = await client.post("/lookup", json={"ids": ["T5abcdefgh", "Tnichtdaxx"]}, headers=h)
        assert (await r.json())["tracks"] == {"T5abcdefgh": {"aligned": 5, "total": 5, "complete": True}}
        r = await client.post("/tracks/T5abcdefgh/start", json={"duration_ms": int(DUR * 1000), "lines": lrc(),
                                                                "mapping_revision": 1}, headers=h)
        assert (await r.json())["state"] == "done"
        r = await client.get("/tracks/..%2Fetc", headers=h)
        assert r.status in (400, 404)
        await client.close()
    asyncio.run(run())


class HalfSeparator:
    """„Freistellen“ halbiert nur die Lautstärke – so sieht der Test-Aligner, worauf er arbeitet."""

    def __init__(self):
        self.calls = []

    def vocals(self, stereo44):
        self.calls.append(len(stereo44) / SR_IN)
        return S.to16k_mono(stereo44) * 0.5


class MixFailAligner(BurstAligner):
    """Scheitert auf der lauten, ungetrennten Aufnahme; auf der freigestellten klappt es."""

    def align(self, wav16, text, lang):
        self.calls.append((len(wav16) / S.SR, text, float(np.abs(wav16).max())))
        if np.abs(wav16).max() > 0.3:
            return None
        return BurstAligner.align(self, wav16 * 2, text, lang)


def test_auto_mode_aligns_on_mix_without_separating():
    sess = S.Session.create("T6abcdefgh", int(DUR * 1000), lrc(), mode="auto")
    sep = HalfSeparator()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner(), sep)
    res = sess.result()
    assert res["aligned"] == 5 and sep.calls == []          # nichts freigestellt
    assert {l["source"] for l in res["lines"] if l["state"] == "done"} == {"mix"}


def test_auto_mode_separates_only_where_needed():
    sess = S.Session.create("T7abcdefgh", int(DUR * 1000), lrc(), mode="auto")
    sep = HalfSeparator()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, MixFailAligner(), sep)
    res = sess.result()
    assert res["aligned"] == 5, sess.log
    assert {l["source"] for l in res["lines"] if l["state"] == "done"} == {"voc"}
    for line, (text, times) in zip(res["lines"], TRUTH):
        if times:
            assert np.allclose([w["s"] / 1000 for w in line["words"]], times, atol=0.03), text
    # Lied mit langem Instrumental-Ende (nur die ersten drei Zeilen gesungen): die Blöcke ab 36 s
    # werden nie freigestellt
    sess = S.Session.create("T7bbcdefgh", int(DUR * 1000), lrc()[:3], mode="auto")
    sep = HalfSeparator()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, MixFailAligner(), sep)
    assert sess.result()["aligned"] == 2 and len(sep.calls) == 3, sep.calls


def test_always_mode_separates_every_sung_block_and_never_mode_none():
    sess = S.Session.create("T8abcdefgh", int(DUR * 1000), lrc(), mode="always")
    sep = HalfSeparator()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, BurstAligner(), sep)
    assert sess.result()["aligned"] == 5 and sep.calls
    sess = S.Session.create("T9abcdefgh", int(DUR * 1000), lrc(), mode="never")
    sep = HalfSeparator()
    feed(sess, song(), DUR)
    sess.finished = True
    run_session(sess, MixFailAligner(), sep)
    assert sess.result()["aligned"] == 0 and sep.calls == []


def test_cap_ends_on_mix():
    res = [("a", 1.0, 1.3, -0.1), ("b", 1.4, 1.7, -0.1), ("c", 1.8, 7.5, -0.1)]
    capped = S.Session._cap_ends(res)
    assert capped[2][2] == 2.8 and capped[0][2] == 1.3


def test_chunk_boundaries_off_the_grid_leave_no_holes():
    """Wie in der App: Stücke von 10,023 s – jede Zeile muss trotzdem drankommen (auch mit Freistellen)."""
    audio = song()
    for mode, aligner in (("auto", BurstAligner()), ("auto", MixFailAligner()), ("always", BurstAligner())):
        sess = S.Session.create("Tgridabcde", int(DUR * 1000), lrc(), mode=mode)
        sep = HalfSeparator()
        feed(sess, audio, DUR, chunk_s=10.023)
        sess.finished = True
        run_session(sess, aligner, sep)
        res = sess.result()
        assert res["aligned"] == 5 and res["complete"], (mode, [(l.text, l.state) for l in sess.lines])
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
    assert not sess.needs_rough() and sess.next_block() == 0        # erst überall den Gesang freistellen
    while (b := sess.next_block()) is not None:
        sess.separate_block(b, None)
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
    sess = S.Session.create("Tcompressed", 231000, lines, mode="never")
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


def test_new_text_for_finished_track_starts_again(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    svc.store.put({"track_id": "TAabcdefgh", "duration_ms": 60000,
                   "lines": [{"t": 0, "text": "alt", "state": "done"}], "complete": True,
                   "check": {"action": "kept"}, "beats": BEATS_OK})
    assert svc.start("TAabcdefgh", 60000, [{"t": 0, "text": "alt"}])["state"] == "done"
    assert svc.start("TAabcdefgh", 60000, [{"text": "neu"}])["state"] == "started"
    assert svc.start("TAabcdefgh", 60000, [{"text": "neu"}])["state"] == "running"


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


def test_old_poor_result_is_tried_again(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    texts = [{"t": l["t"], "text": l["text"]} for l in lrc()]
    svc.store.put({"track_id": "TCabcdefgh", "complete": True, "aligned": 0, "total": 5,
                   "lines": [dict(l, state="failed") for l in texts]})
    assert svc.start("TCabcdefgh", int(DUR * 1000), texts)["state"] == "started"
    svc.store.put({"track_id": "TDabcdefgh", "duration_ms": int(DUR * 1000),
                   "complete": True, "aligned": 4, "total": 5, "check": {"action": "kept"},
                   "lines": [dict(l, state="done") for l in texts], "beats": BEATS_OK})
    assert svc.start("TDabcdefgh", int(DUR * 1000), texts)["state"] == "done"


def test_locked_in_wrong_offset_is_caught_by_whole_song_check(monkeypatch):
    monkeypatch.setattr(S, "CHECK_TIMED", True)
    """Zeilenweise hat sich ein falscher Versatz festgesetzt (alle Zeilen ~6 s zu spät angelegt):
    die Gegenprobe über den ganzen Titel erkennt das und legt alles neu an."""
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


def test_service_reports_complete_only_after_check(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "CHECK_TIMED", True)
    svc = Service(Store(tmp_path), None, BurstAligner())
    svc.start("THabcdefgh", int(DUR * 1000), lrc())
    feed_svc = song()
    step = int(10.023 * SR_IN)
    for p in range(0, len(feed_svc), step):
        svc.audio("THabcdefgh", round(p / SR_IN * 1000), feed_svc[p:p + step].tobytes())
    svc.finish("THabcdefgh")
    for _ in range(200):
        r = svc.track("THabcdefgh")
        if r.get("complete"):
            break
        svc.step()
    assert r["complete"] and r["check"] and r["check"]["action"] == "kept", r.get("check")
    for _ in range(5):
        svc.step()
    stored = svc.store.get("THabcdefgh")
    assert stored["complete"] and stored["check"]["action"] == "kept"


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


def test_mapping_revision_retries_completed_old_timebase(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    lines = lrc()
    old_lines = []
    for line in lines:
        old_lines.append(dict(line, state="skip" if line["text"] == "♪" else "done",
                              words=None if line["text"] == "♪" else
                              [{"w": "wrong", "s": line["t"] + 7000, "e": line["t"] + 7250}]))
    old = {"track_id": "Tmap123456", "duration_ms": int(DUR * 1000),
           "mapping_revision": 0, "complete": True, "aligned": 5, "total": 5, "lines": old_lines, "beats": BEATS_OK}
    svc.store.put(old)
    assert svc.start("Tmap123456", int(DUR * 1000), lines)["state"] == "done"
    assert svc.start("Tmap123456", int(DUR * 1000), lines, mapping_revision=1)["state"] == "started"
    sess = svc.sessions["Tmap123456"]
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
    from aligner import beats as B
    res = B.analyze(drum_song(bpm))
    assert abs(res["bpm"] - bpm) < 0.5, res
    period = 60000 / bpm
    err = (res["offset_ms"] - 370) % period
    assert min(err, period - err) < 40, res
    assert res["confidence"] >= 0.6


def test_beats_noise_has_low_confidence_and_gaps_are_ignored():
    from aligner import beats as B
    noise = (np.random.default_rng(1).standard_normal((int(60 * SR_IN), 2)) * 3000).astype(np.int16)
    assert B.analyze(noise)["confidence"] < 0.3
    x = drum_song(120)
    cov = np.ones(601, bool)
    cov[200:300] = False
    x[200 * 4410:300 * 4410] = 0
    assert abs(B.analyze(x, cov, 0.1)["bpm"] - 120) < 0.5
    assert B.analyze(drum_song(120, dur=10)) is None          # zu wenig gehört


def test_beats_only_session_for_finished_lyrics_keeps_word_times(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    lines = [{"t": 0, "text": "alt", "state": "done", "words": [{"w": "alt", "s": 10, "e": 20}]}]
    svc.store.put({"track_id": "TBeats1234", "duration_ms": 60000,
                   "lines": lines, "complete": True, "aligned": 1, "total": 1,
                   "check": {"action": "kept"}})
    assert svc.start("TBeats1234", 60000, [{"t": 0, "text": "alt"}])["state"] == "beats"
    assert svc.start("TBeats1234", 60000, [{"t": 0, "text": "alt"}])["state"] == "running"
    audio = drum_song(128)
    for pos in range(0, 60, 10):
        svc.audio("TBeats1234", pos * 1000, audio[pos * SR_IN:(pos + 10) * SR_IN].tobytes())
    live = svc.track("TBeats1234")
    assert live["lines"] == lines and live["complete"]
    svc.finish("TBeats1234")
    for _ in range(50):
        if not svc.step():
            break
    stored = json.loads((tmp_path / "TBeats1234.json").read_text())
    assert stored["lines"] == lines and stored["complete"] and stored["aligned"] == 1
    assert abs(stored["beats"]["bpm"] - 128) < 0.5
    assert svc.start("TBeats1234", 60000, [{"t": 0, "text": "alt"}])["state"] == "done"


def test_beats_without_lyrics_and_beats_kept_on_new_analysis(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    assert svc.start("TNoLyric12", 60000, [], beats_only=True)["state"] == "beats"
    audio = drum_song(96)
    for pos in range(0, 60, 10):
        svc.audio("TNoLyric12", pos * 1000, audio[pos * SR_IN:(pos + 10) * SR_IN].tobytes())
    svc.finish("TNoLyric12")
    for _ in range(50):
        if not svc.step():
            break
    rec = svc.track("TNoLyric12")
    assert abs(rec["beats"]["bpm"] - 96) < 0.5 and rec["beats_only"] and not rec["complete"]
    assert svc.lookup(["TNoLyric12"])["TNoLyric12"]["total"] == 0
    # später doch ein Liedtext: neue Analyse, der bekannte Takt bleibt erhalten
    assert svc.start("TNoLyric12", 60000, [{"t": 0, "text": "neu da"}])["state"] == "started"
    assert abs(svc.track("TNoLyric12")["beats"]["bpm"] - 96) < 0.5

# Die bestehende PR-CI führt test_logic.py aus. Die Dynamikfälle hier mit erfassen,
# ohne den vorhandenen CI-Workflow/Release-Pfad anzufassen.
from test_dynamics import (  # noqa: E402,F401
    test_bass_and_energy_are_amplitude_sensitive,
    test_silence_and_onsets,
    test_100ms_chunk_boundary_is_not_a_hole,
    test_skipped_region_is_unknown_not_silence,
    test_partials_merge_without_erasing_coverage,
    test_payload_is_numeric_without_audio_or_lyrics,
    test_existing_lyrics_and_beats_survive_attachment,
    test_overlap_recomputes_frame_and_neighbor_onset,
    test_dynamics_only_without_lyrics_or_beats,
    test_completion_requires_exact_coverage_revision_and_duration,
    test_duration_change_does_not_replace_good_curve_with_partial,
    test_unsupported_revision_rejected_before_session_creation,
    test_windowed_query_uses_absolute_track_times,
    test_rounded_pcm_boundaries_do_not_invent_coverage,
    test_lyrics_result_does_not_serialize_dynamics,
    test_new_duration_accumulates_across_replays_and_protects_lyrics,
    test_new_revision_empty_window_does_not_use_old_capture_timebase,
    test_joined_onsets_recomputed_on_adjacent_partial_frames,
    test_joined_onsets_do_not_bridge_missing_frames,
)


def test_pending_dynamics_never_leak_from_legacy_http_endpoints(tmp_path):
    """Stored and live legacy responses stay small; dedicated dynamics API stays usable."""
    from aiohttp.test_utils import TestClient, TestServer
    from aligner.server import build_app

    async def check():
        track_id = "TPending12"
        svc = Service(Store(tmp_path), None, BurstAligner())
        lines = [{"t": 0, "text": "hello", "state": "done",
                  "words": [{"w": "hello", "s": 50, "e": 200}]}]
        current = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
                   "frames": [[0, 10, 20, 0]], "covered_frames": 1}
        pending = {"version": 1, "mapping_revision": 1, "duration_ms": 11000,
                   "frames": [[100, 50, 60, 30]], "covered_frames": 1}
        svc.store.put({"track_id": track_id, "lines": lines, "complete": True,
                       "aligned": 1, "total": 1, "mapping_revision": 1, "duration_ms": 10000,
                       "beats": {"version": 1, "bpm": 120, "duration_ms": 10000, "mapping_revision": 1},
                       "dynamics": current, "dynamics_pending": pending})
        client = TestClient(TestServer(build_app(svc, token="secret")))
        await client.start_server()
        headers = {"Authorization": "Bearer secret"}
        try:
            async def legacy_track():
                response = await client.get(f"/tracks/{track_id}", headers=headers)
                assert response.status == 200
                body = await response.json()
                assert "dynamics" not in body and "dynamics_pending" not in body
                assert body["lines"] == lines and body["beats"]["bpm"] == 120
                return body

            await legacy_track()
            response = await client.post(
                f"/tracks/{track_id}/start",
                json={"duration_ms": 10000, "lines": [{"t": 0, "text": "hello"}],
                      "mapping_revision": 1}, headers=headers)
            assert response.status == 200
            start = await response.json()
            assert start["state"] == "done"
            assert "dynamics" not in start["result"]
            assert "dynamics_pending" not in start["result"]

            # Verify pending preview before a new capture session takes precedence.
            response = await client.get(f"/tracks/{track_id}/dynamics", headers=headers)
            assert response.status == 200
            payload = await response.json()
            assert payload["duration_ms"] == 11000
            assert payload["frames"] == pending["frames"]

            # Both opt-in and beats-only done paths need the same API filtering.
            for request in ({"duration_ms": 10000, "lines": [], "beats_only": True, "mapping_revision": 1},
                            {"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 1}):
                # Incomplete dynamics should start a live session, not report done.
                response = await client.post(
                    f"/tracks/{track_id}/start", json=request, headers=headers)
                assert response.status == 200
                result = await response.json()
                assert result["state"] in ("done", "dynamics")
                if result["state"] == "done":
                    assert "dynamics" not in result["result"]
                    assert "dynamics_pending" not in result["result"]
            await legacy_track()

            assert svc.store.get(track_id)["dynamics_pending"] == pending
        finally:
            await client.close()

    asyncio.run(check())


def test_lyrics_change_preserves_received_dynamics_before_replacing_session(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TSwitch123"
    first = [{"t": 0, "text": "old words"}]
    second = [{"t": 0, "text": "new words"}]
    assert svc.start(tid, 10000, first)["state"] == "started"
    audio = np.full((4410, 2), 8000, dtype=np.int16).tobytes()
    assert svc.audio(tid, 0, audio) == {"ok": True}
    assert svc.start(tid, 10000, second)["state"] == "started"
    assert [line.text for line in svc.sessions[tid].lines] == ["new words"]
    stored = svc.store.get(tid)
    assert stored["dynamics"]["covered_frames"] == 1
    assert [line["text"] for line in stored["lines"]] == ["old words"]
    assert svc.track_dynamics(tid)["covered_frames"] == 1


def test_audio_and_session_replacement_are_serialized(tmp_path):
    import threading

    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TRaceAudio1"
    svc.start(tid, 10000, [{"t": 0, "text": "earlier"}])
    session = svc.sessions[tid]
    entered = threading.Event()
    release = threading.Event()
    switched = threading.Event()
    failures = []
    original_add = session.add_audio

    def blocked_add(pos_ms, pcm):
        entered.set()
        if not release.wait(timeout=5):
            raise AssertionError("Audio delivery timed out")
        original_add(pos_ms, pcm)

    session.add_audio = blocked_add
    payload = np.full((4410, 2), 14000, dtype=np.int16).tobytes()

    def submit_audio():
        try:
            svc.audio(tid, 0, payload)
        except Exception as exc:
            failures.append(exc)

    def replace_session():
        try:
            svc.start(tid, 10000, [{"t": 0, "text": "later"}])
        except Exception as exc:
            failures.append(exc)
        finally:
            switched.set()

    audio_thread = threading.Thread(target=submit_audio)
    switch_thread = threading.Thread(target=replace_session)
    audio_thread.start()
    try:
        assert entered.wait(timeout=5)
        switch_thread.start()
        # While the old audio handler owns the service lock, replacement cannot finish.
        assert not switched.wait(timeout=0.1)
    finally:
        release.set()
        audio_thread.join(timeout=5)
        if switch_thread.ident is not None:
            switch_thread.join(timeout=5)
    assert not audio_thread.is_alive() and not switch_thread.is_alive()
    assert not failures
    assert switched.is_set()
    assert svc.store.get(tid)["dynamics"]["covered_frames"] == 1
    assert [line.text for line in svc.sessions[tid].lines] == ["later"]


def test_replacement_during_worker_step_is_saved_only_after_the_step(tmp_path):
    """start() does not wait for the worker; the old session is persisted after its step, never during it."""
    import threading

    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TWorkerGate1"
    svc.start(tid, 10000, [{"t": 0, "text": "old words"}])
    old = svc.sessions[tid]
    entered = threading.Event()
    release = threading.Event()
    replaced = threading.Event()
    errors = []

    old.beats_due = lambda: False
    old.needs_rough = lambda: False
    old.next_block = lambda: None
    old.next_line = lambda: 0

    def blocked_align(index, aligner, score):
        entered.set()
        if not release.wait(timeout=5):
            raise AssertionError("worker release timeout")
        old.lines[index].state = "done"
        old.lines[index].words = [{"w": "old", "s": 0, "e": 100}]

    old.align_line = blocked_align

    def worker():
        try:
            assert svc.step()
        except Exception as exc:
            errors.append(exc)

    def replace():
        try:
            assert svc.start(tid, 10000, [{"t": 0, "text": "new words"}])["state"] == "started"
        except Exception as exc:
            errors.append(exc)
        finally:
            replaced.set()

    worker_thread = threading.Thread(target=worker)
    replacement_thread = threading.Thread(target=replace)
    worker_thread.start()
    try:
        assert entered.wait(timeout=5)
        replacement_thread.start()
        # The replacement answers at once, but must not persist a session the worker is still changing.
        assert replaced.wait(timeout=2)
        assert svc.store.get(tid) is None
    finally:
        release.set()
        worker_thread.join(timeout=5)
        if replacement_thread.ident is not None:
            replacement_thread.join(timeout=5)

    assert not worker_thread.is_alive() and not replacement_thread.is_alive()
    assert not errors
    assert replaced.is_set()
    assert [line.text for line in svc.sessions[tid].lines] == ["new words"]
    saved = svc.store.get(tid)
    assert [line["text"] for line in saved["lines"]] == ["old words"]
    assert saved["lines"][0]["state"] == "done"


def test_eviction_during_worker_step_is_saved_only_after_the_step(tmp_path, monkeypatch):
    """An unrelated start may evict the in-flight session, which is persisted only after its step."""
    import threading

    monkeypatch.setattr(SV, "MAX_SESSIONS", 3)
    svc = Service(Store(tmp_path), None, BurstAligner())
    ids = ["TWorkerCap1", "TWorkerCap2", "TWorkerCap3"]
    for tid in ids:
        svc.start(tid, 10000, [{"t": 0, "text": "old words"}])
        svc.sessions[tid].next_line = lambda: 0              # alle haben offene Arbeit: der älteste weicht
    active = svc.sessions[ids[0]]
    entered = threading.Event()
    release = threading.Event()
    started = threading.Event()
    errors = []
    active.beats_due = lambda: False
    active.needs_rough = lambda: False
    active.next_block = lambda: None
    active.next_line = lambda: 0

    def blocked_align(index, aligner, score):
        entered.set()
        if not release.wait(timeout=5):
            raise AssertionError("worker release timeout")
        active.lines[index].state = "done"

    active.align_line = blocked_align

    def worker():
        try:
            assert svc.step()
        except Exception as exc:
            errors.append(exc)

    def start_fourth():
        try:
            assert svc.start("TWorkerCap4", 10000, [{"t": 0, "text": "different"}])["state"] == "started"
        except Exception as exc:
            errors.append(exc)
        finally:
            started.set()

    wt = threading.Thread(target=worker)
    st = threading.Thread(target=start_fourth)
    wt.start()
    try:
        assert entered.wait(timeout=5)
        st.start()
        assert started.wait(timeout=2)
        assert svc.store.get(ids[0]) is None
    finally:
        release.set()
        wt.join(timeout=5)
        if st.ident is not None:
            st.join(timeout=5)
    assert not wt.is_alive() and not st.is_alive() and not errors
    assert started.is_set()
    assert svc.store.get(ids[0])["lines"][0]["state"] == "done"


def test_finish_marks_session_before_concurrent_lyrics_replacement(tmp_path):
    """Force a replacement immediately after finish releases the service lock."""
    import threading

    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TFinishRace1"
    first = [{"t": 0, "text": "first lyric"}]
    second = [{"t": 0, "text": "second lyric"}]
    assert svc.start(tid, 10000, first)["state"] == "started"
    old = svc.sessions[tid]
    original_lock = svc.lock
    close_states = []
    failures = []
    real_persist = svc._persist

    def capture_persist(session, *args, **kwargs):
        close_states.append(session.finished)
        return real_persist(session, *args, **kwargs)

    svc._persist = capture_persist

    class InterleavedLock:
        """Inject a concurrent start exactly at finish's lock-release boundary."""
        def __enter__(self):
            original_lock.acquire()
            return self

        def __exit__(self, exc_type, exc, tb):
            original_lock.release()
            if threading.current_thread().name == "finish-race-test":
                replacement = threading.Thread(target=replace, name="start-race-test")
                replacement.start()
                replacement.join(timeout=5)
                assert not replacement.is_alive(), "replacement stalled"

    def replace():
        try:
            assert svc.start(tid, 10000, second)["state"] == "started"
        except Exception as exc:
            failures.append(exc)

    svc.lock = InterleavedLock()
    def finish():
        try:
            assert svc.finish(tid) == {"ok": True}
        except Exception as exc:
            failures.append(exc)

    finisher = threading.Thread(target=finish, name="finish-race-test")
    finisher.start()
    finisher.join(timeout=5)
    assert not finisher.is_alive() and not failures
    assert close_states == [True]  # old implementation closed an unfinished session
    assert old.finished is True
    assert svc.sessions[tid] is not old
    assert svc.sessions[tid].finished is False
    assert [line.text for line in svc.sessions[tid].lines] == ["second lyric"]


@pytest.mark.parametrize("initial,next_request,expected_mode", [
    ({"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 0},
     {"duration_ms": 11000, "lines": [], "dynamics_only": True, "mapping_revision": 0}, "dynamics"),
    ({"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 0},
     {"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 1}, "dynamics"),
    ({"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 0},
     {"duration_ms": 10000, "lines": [], "beats_only": True, "mapping_revision": 0}, "beats"),
    ({"duration_ms": 10000, "lines": [], "beats_only": True, "mapping_revision": 0},
     {"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 0}, "dynamics"),
    ({"duration_ms": 10000, "lines": [{"t": 0, "text": "words"}], "mapping_revision": 0},
     {"duration_ms": 10000, "lines": [{"t": 0, "text": "words"}], "mapping_revision": 1}, "lyrics"),
    ({"duration_ms": 10000, "lines": [{"t": 0, "text": "words"}], "mapping_revision": 0},
     {"duration_ms": 11000, "lines": [{"t": 0, "text": "words"}], "mapping_revision": 0}, "lyrics"),
    ({"duration_ms": 10000, "lines": [{"t": 0, "text": "words"}], "mapping_revision": 0},
     {"duration_ms": 10000, "lines": [], "beats_only": True, "mapping_revision": 0}, "beats"),
])
def test_active_session_identity_changes_recreate_without_losing_dynamics(
        tmp_path, initial, next_request, expected_mode):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TIdentity123"
    first = svc.start(tid, **initial)
    assert first["state"] in ("started", "beats", "dynamics")
    old = svc.sessions[tid]
    sound = np.full((4410, 2), 9000, dtype=np.int16).tobytes()
    svc.audio(tid, 0, sound)
    expected_frames = old.dynamics_result()["covered_frames"]
    assert expected_frames == 1

    changed = svc.start(tid, **next_request)
    assert changed["state"] == ("started" if expected_mode == "lyrics" else expected_mode)
    new = svc.sessions[tid]
    assert new is not old
    assert new.duration_ms == next_request["duration_ms"]
    assert new.mapping_revision == next_request["mapping_revision"]
    assert new.dynamics_only == (expected_mode == "dynamics")
    assert new.beats_only == (expected_mode == "beats")
    assert svc.store.get(tid)["dynamics"]["covered_frames"] == 1
    # No stale PCM is copied from the previous session.
    assert new.dynamics_result()["covered_frames"] == 0


@pytest.mark.parametrize("start_args", [
    {"duration_ms": 10000, "lines": [], "dynamics_only": True, "mapping_revision": 1},
    {"duration_ms": 10000, "lines": [], "beats_only": True, "mapping_revision": 1},
    {"duration_ms": 10000, "lines": [{"t": 0, "text": "same"}], "mapping_revision": 1},
])
def test_matching_active_session_identity_is_reused(tmp_path, start_args):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TSameIdentity"
    svc.start(tid, **start_args)
    old = svc.sessions[tid]
    assert svc.start(tid, **start_args)["state"] == "running"
    assert svc.sessions[tid] is old


def test_new_capture_revision_is_not_short_circuited_by_old_complete_curve(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TComplete01"
    old = {"version": 1, "mapping_revision": 1, "duration_ms": 10000,
           "frames": [[i * 100, 70, 80, 0] for i in range(100)],
           "covered_frames": 100}
    svc.store.put({"track_id": tid, "lines": [], "dynamics": old})
    # A stored done response is valid only when there is no incompatible active session.
    svc.start(tid, 11000, [], dynamics_only=True, mapping_revision=1)
    first = svc.sessions[tid]
    res = svc.start(tid, 10000, [], dynamics_only=True, mapping_revision=1)
    assert res["state"] == "done"
    assert tid not in svc.sessions
    assert first is not svc.sessions.get(tid)


@pytest.mark.parametrize("stored_ms,requested_ms", [(180000, 185000), (185000, 180000)])
def test_completed_lyrics_reanalyzed_on_duration_change(tmp_path, stored_ms, requested_ms):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TDuration01"
    lines = [{"t": 0, "text": "same words", "state": "done",
              "words": [{"w": "same", "s": 10, "e": 50}]}]
    svc.store.put({"track_id": tid, "duration_ms": stored_ms, "mapping_revision": 1,
                   "complete": True, "aligned": 1, "total": 1, "lines": lines,
                   "beats": {"version": 1, "bpm": 120, "covered_ms": 50000,
                             "duration_ms": stored_ms, "mapping_revision": 1}})
    result = svc.start(tid, requested_ms, [{"t": 0, "text": "same words"}], mapping_revision=1)
    assert result["state"] == "started"
    assert svc.sessions[tid].duration_ms == requested_ms
    assert svc.store.get(tid)["duration_ms"] == stored_ms


@pytest.mark.parametrize("old_duration,new_duration,old_revision,new_revision", [
    (10000, 11000, 1, 1), (11000, 10000, 1, 1),
    (10000, 10000, 0, 1), (10000, 10000, 1, 0),
])
def test_beats_only_rejects_incompatible_stored_capture(
        tmp_path, old_duration, new_duration, old_revision, new_revision):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TBeatIdentity"
    svc.store.put({"track_id": tid, "lines": [],
                   "beats": {"version": 1, "bpm": 100, "covered_ms": 60000,
                             "duration_ms": old_duration, "mapping_revision": old_revision}})
    result = svc.start(tid, new_duration, [], mapping_revision=new_revision, beats_only=True)
    assert result["state"] == "beats"
    assert svc.sessions[tid].duration_ms == new_duration
    assert svc.sessions[tid].mapping_revision == new_revision


def test_old_beats_without_identity_are_not_reused_as_done(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TLegacyBeat1"
    svc.store.put({"track_id": tid, "duration_ms": 10000, "mapping_revision": 1,
                   "lines": [], "beats": {"version": 1, "bpm": 105, "covered_ms": 60000}})
    assert svc.start(tid, 10000, [], mapping_revision=1, beats_only=True)["state"] == "beats"


def test_matching_beats_identity_short_circuits_and_newer_identity_beats_win(tmp_path):
    from aligner.service import better_beats

    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TMatchingBeat"
    current = {"version": 1, "bpm": 122, "covered_ms": 1000,
               "duration_ms": 10000, "mapping_revision": 1}
    older = {"version": 1, "bpm": 90, "covered_ms": 60000,
             "duration_ms": 10000, "mapping_revision": 0}
    assert better_beats(older, current) == current
    svc.store.put({"track_id": tid, "lines": [], "beats": current})
    assert svc.start(tid, 10000, [], mapping_revision=1, beats_only=True)["state"] == "done"


def test_new_beat_capture_stores_identity_after_detection():
    sess = S.Session.create("TBeatMeta01", 60000, [], beats_only=True, mapping_revision=1)
    audio = drum_song(120)
    feed(sess, audio, 60)
    sess.detect_beats()
    assert sess.beats["duration_ms"] == 60000
    assert sess.beats["mapping_revision"] == 1


@pytest.mark.parametrize("old_ms,new_ms", [(180000, 185000), (185000, 180000)])
@pytest.mark.parametrize("new_complete", [False, True])
def test_merge_different_durations_never_imports_old_lyrics(tmp_path, old_ms, new_ms, new_complete):
    tid = "TDurationMerge"
    old = {
        "track_id": tid, "duration_ms": old_ms, "mapping_revision": 1,
        "lines": [{"t": 1000, "text": "first", "state": "done",
                   "words": [{"w": "first", "s": 1234, "e": 1500}]},
                  {"t": 3000, "text": "second", "state": "done",
                   "words": [{"w": "second", "s": 3200, "e": 3500}]}],
        "aligned": 2, "complete": True,
        "beats": {"version": 1, "bpm": 123, "duration_ms": old_ms, "mapping_revision": 1},
        "dynamics": {"version": 1, "duration_ms": old_ms, "mapping_revision": 1,
                     "frames": [[0, 70, 75, 0]], "covered_frames": 1},
        "dynamics_pending": {"version": 1, "duration_ms": new_ms, "mapping_revision": 1,
                             "frames": [[100, 60, 65, 0]], "covered_frames": 1},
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
    assert result["dynamics"] == old["dynamics"]
    assert result["dynamics_pending"] == old["dynamics_pending"]


def test_merge_same_duration_still_reuses_completed_lyrics_and_dynamics():
    tid = "TSameMerge1"
    old = {
        "track_id": tid, "duration_ms": 10000, "mapping_revision": 1,
        "lines": [{"t": 1000, "text": "first", "state": "done",
                   "words": [{"w": "first", "s": 1200, "e": 1400}]},
                  {"t": 3000, "text": "second", "state": "open", "words": None}],
        "dynamics": {"version": 1, "duration_ms": 10000, "mapping_revision": 1,
                     "frames": [[0, 70, 70, 0]], "covered_frames": 1},
    }
    new = {
        "track_id": tid, "duration_ms": 10000, "mapping_revision": 1,
        "lines": [{"t": 1000, "text": "first", "state": "open", "words": None},
                  {"t": 3000, "text": "second", "state": "open", "words": None}],
        "dynamics": None,
    }
    result = merge(old, new)
    assert result["lines"][0]["state"] == "done"
    assert result["lines"][0]["words"] == old["lines"][0]["words"]
    assert result["dynamics"] == old["dynamics"]


@pytest.mark.parametrize("old_duration,new_duration,old_revision,new_revision", [
    (180000, 185000, 1, 1),
    (185000, 180000, 1, 1),
    (10000, 10000, 0, 1),
])
def test_lyrics_close_drops_stale_beats_but_retains_dynamics(
        tmp_path, old_duration, new_duration, old_revision, new_revision):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TBeatClose01"
    old_beats = {"version": 1, "bpm": 120, "covered_ms": 50000,
                 "duration_ms": old_duration, "mapping_revision": old_revision}
    old_dynamics = {"version": 1, "duration_ms": old_duration,
                    "mapping_revision": old_revision, "frames": [[0, 50, 60, 0]],
                    "covered_frames": 1}
    svc.store.put({"track_id": tid, "duration_ms": old_duration,
                   "mapping_revision": old_revision, "lines": [],
                   "beats": old_beats, "dynamics": old_dynamics})
    assert svc.start(tid, new_duration, [{"t": 0, "text": "new lyric"}],
                     mapping_revision=new_revision)["state"] == "started"
    assert svc.track(tid)["beats"] is None
    close_now(svc, tid)
    stored = svc.store.get(tid)
    assert stored["duration_ms"] == new_duration
    assert stored["beats"] is None
    if old_revision == new_revision:
        assert stored["dynamics"] == old_dynamics
    else:
        # An authoritative new capture mapping replaces the old timebase,
        # even when the new session has not received audio yet.
        assert stored["dynamics"]["mapping_revision"] == new_revision
        assert stored["dynamics"]["frames"] == []


def test_lyrics_checkpoint_drops_beats_from_old_capture(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TBeatCheck01"
    old_beat = {"version": 1, "bpm": 110, "covered_ms": 50000,
                "duration_ms": 10000, "mapping_revision": 0}
    svc.store.put({"track_id": tid, "duration_ms": 10000,
                   "mapping_revision": 0, "lines": [],
                   "beats": old_beat})
    assert svc.start(tid, 11000, [{"t": 0, "text": "one"}],
                     mapping_revision=1)["state"] == "started"
    session = svc.sessions[tid]
    session.beats_due = lambda: False
    session.needs_rough = lambda: False
    session.next_block = lambda: None
    session.next_line = lambda: 0

    def align_line(index, aligner, score):
        session.lines[index].state = "done"
        session.lines[index].source = "mix"

    session.align_line = align_line
    assert svc.step()
    assert svc.store.get(tid)["beats"] == old_beat  # no checkpoint until 5 lines
    # Trigger the 5-line persistence path without any new beat result.
    session.lines = session.lines * 5
    session.next_line = lambda: 0
    assert svc.step()
    stored = svc.store.get(tid)
    assert stored["duration_ms"] == 11000
    assert stored["beats"] is None


def test_beats_only_close_drops_stale_beats_but_keeps_stored_lyrics(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TBeatOnly01"
    original_lines = [{"t": 0, "text": "already aligned", "state": "done",
                       "words": [{"w": "already", "s": 100, "e": 300}]}]
    svc.store.put({"track_id": tid, "duration_ms": 10000,
                   "mapping_revision": 0, "lines": original_lines, "aligned": 1,
                   "complete": True,
                   "beats": {"version": 1, "bpm": 95, "covered_ms": 50000,
                             "duration_ms": 10000, "mapping_revision": 0}})
    assert svc.start(tid, 11000, [], beats_only=True, mapping_revision=1)["state"] == "beats"
    assert svc.track(tid)["beats"] is None
    close_now(svc, tid)
    saved = svc.store.get(tid)
    assert saved["lines"] == original_lines
    assert saved["beats"] is None


def test_same_capture_beats_survive_lyrics_close_without_new_beats(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    tid = "TBeatSame01"
    beats = {"version": 1, "bpm": 122, "covered_ms": 20000,
             "duration_ms": 10000, "mapping_revision": 1}
    svc.store.put({"track_id": tid, "lines": [], "duration_ms": 10000,
                   "mapping_revision": 1, "beats": beats})
    svc.start(tid, 10000, [{"t": 0, "text": "fresh"}], mapping_revision=1)
    close_now(svc, tid)
    assert svc.store.get(tid)["beats"] == beats


def test_v10_lyrics_capture_replacement_never_reuses_old_word_times():
    from aligner.service import merge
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


# ------------------------------------------------------------ Der Server bleibt während eines Rechenschritts bedienbar
class BlockingAligner(BurstAligner):
    """Bleibt im ersten Rechenschritt stehen, bis der Test ihn freigibt (wie ein langer Schritt auf dem NUC)."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def align(self, wav16, text, lang):
        self.entered.set()
        assert self.release.wait(20)
        return super().align(wav16, text, lang)


def close_now(svc, tid):
    """Sitzung sofort beenden und speichern (wie der Worker nach einem Rechenschritt)."""
    with svc.lock:
        svc._retire(svc.sessions[tid])
    with svc.work_lock:
        svc._flush_retired()


def busy_service(tmp_path, tid="Tbusy12345"):
    """Dienst, dessen Worker gerade mitten in einer Zeile des Titels ``tid`` rechnet."""
    aligner = BlockingAligner()
    svc = Service(Store(tmp_path), None, aligner)
    svc.start(tid, int(DUR * 1000), lrc())
    svc.audio(tid, 0, song().tobytes())
    svc.start_worker()
    assert aligner.entered.wait(10)
    return svc, aligner


def finish_worker(svc, aligner):
    aligner.release.set()
    svc.stop()
    svc.thread.join(10)


def test_start_and_health_answer_while_worker_is_in_a_long_step(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from aligner.server import build_app

    svc, aligner = busy_service(tmp_path)
    safety = threading.Timer(6.0, aligner.release.set)      # heutiger Fehler: Test endet statt zu hängen
    safety.start()

    async def run():
        client = TestClient(TestServer(build_app(svc)))
        await client.start_server()
        t0 = time.monotonic()
        start = asyncio.ensure_future(client.post("/tracks/Tnext123456/start",
                                                  json={"duration_ms": int(DUR * 1000), "lines": lrc()}))
        await asyncio.sleep(0.1)
        r = await client.get("/health")
        health_s = time.monotonic() - t0
        state = (await (await start).json())["state"]
        start_s = time.monotonic() - t0
        r2 = await client.post("/tracks/Tnext123456/audio?pos_ms=0", data=song()[: SR_IN].tobytes())
        await client.close()
        return r.status, health_s, state, start_s, r2.status

    try:
        status, health_s, state, start_s, audio_status = asyncio.run(run())
    finally:
        safety.cancel()
        finish_worker(svc, aligner)
    assert (status, state, audio_status) == (200, "started", 200)
    assert health_s < 1.0 and start_s < 1.0, (health_s, start_s)


def test_new_text_during_a_step_wins_and_old_work_is_not_lost(tmp_path):
    svc, aligner = busy_service(tmp_path)
    safety = threading.Timer(6.0, aligner.release.set)
    safety.start()
    try:
        new = [{"t": 9000, "text": "ganz neuer Text"}, {"t": 15000, "text": "zweite neue Zeile"}]
        t0 = time.monotonic()
        assert svc.start("Tbusy12345", int(DUR * 1000), new)["state"] == "started"
        assert time.monotonic() - t0 < 1.0
        assert [l["text"] for l in svc.track("Tbusy12345")["lines"]] == [l["text"] for l in new]
    finally:
        safety.cancel()
        finish_worker(svc, aligner)
    svc.audio("Tbusy12345", 0, song().tobytes())
    svc.finish("Tbusy12345")
    for _ in range(500):
        if not svc.step() and not svc.sessions:
            break
    stored = svc.store.get("Tbusy12345")
    assert [l["text"] for l in stored["lines"]] == [l["text"] for l in new]


def test_evicted_session_stays_visible_and_is_saved_after_the_step(tmp_path, monkeypatch):
    monkeypatch.setattr(SV, "MAX_SESSIONS", 3)
    svc, aligner = busy_service(tmp_path)
    safety = threading.Timer(6.0, aligner.release.set)
    safety.start()
    try:
        t0 = time.monotonic()
        for k in range(3):                                   # MAX_SESSIONS erreicht -> älteste muss weichen
            svc.start(f"Tmore{k}12345", int(DUR * 1000), lrc())
            svc.audio(f"Tmore{k}12345", 0, song()[:SR_IN * 20].tobytes())   # mit offener Arbeit
        assert time.monotonic() - t0 < 1.0
        assert "Tbusy12345" not in svc.sessions
        shown = svc.track("Tbusy12345")
        assert shown is not None and shown["total"] == 5      # noch nicht gespeichert, aber sichtbar
    finally:
        safety.cancel()
        finish_worker(svc, aligner)
    svc.step()
    assert svc.store.get("Tbusy12345")["total"] == 5


def test_audio_is_accepted_while_a_replaced_session_detects_beats(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def slow_beats(sess):
        entered.set()
        release.wait(6)
        sess.beats_heard = DUR

    monkeypatch.setattr(S.Session, "detect_beats", slow_beats)
    svc = Service(Store(tmp_path), None, BurstAligner())
    svc.start("Tslow123456", int(DUR * 1000), lrc())
    svc.audio("Tslow123456", 0, song().tobytes())
    svc.start("Tother12345", int(DUR * 1000), lrc())
    replace = threading.Thread(target=svc.start,
                               args=("Tslow123456", int(DUR * 1000), [{"t": 9000, "text": "neu"}]))
    replace.start()
    try:
        assert entered.wait(5)
        t0 = time.monotonic()
        svc.audio("Tother12345", 0, song()[: SR_IN].tobytes())
        waited = time.monotonic() - t0
    finally:
        release.set()
        replace.join(10)
    assert waited < 1.0


def test_limit_never_saves_a_newer_session_before_an_older_one_of_the_same_track(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    old, new = lrc(), [dict(l, text="neu " + l["text"]) for l in lrc()]

    def retire(tid, lines):
        svc.start(tid, int(DUR * 1000), lines)
        with svc.lock:
            s = svc.sessions[tid]
            svc._retire(s)
        return s

    first = retire("Tsame123456", old)
    svc.retired.remove(first)                 # beim nächsten Start nicht sofort mitspeichern
    second = retire("Tsame123456", new)
    svc.retired[:] = [first, second]
    for k in range(2):
        with svc.lock:
            s = S.Session.create(f"Tfill{k}12345", int(DUR * 1000), lrc(), None, "never", 0)
            svc.retired.append(s)
    svc.working = first                       # an der älteren Sitzung rechnet der Worker noch
    svc._limit_retired()
    svc.working = None
    svc._flush_retired()
    assert [l["text"] for l in svc.store.get("Tsame123456")["lines"]] == [l["text"] for l in new]


# ---------------------------------------------------------------- Auswerten nach dem Titel (Weg A)
def analyze_body(meta: dict, pieces: list[tuple[int, bytes]]) -> bytes:
    import struct
    m = json.dumps(meta).encode()
    out = [b"FXA1", struct.pack("<I", len(m)), m]
    for pos, pcm in pieces:
        out += [struct.pack("<qI", pos, len(pcm)), pcm]
    return b"".join(out)


def test_whole_track_is_analysed_from_one_request(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from aligner.server import build_app

    async def run():
        svc = Service(Store(tmp_path), None, BurstAligner())
        client = TestClient(TestServer(build_app(svc)))
        await client.start_server()
        audio = song()
        pieces = [(p * 1000, audio[p * SR_IN:(p + 7) * SR_IN].tobytes()) for p in range(0, int(DUR), 7)]
        body = analyze_body({"duration_ms": int(DUR * 1000), "lines": lrc(), "mapping_revision": 1}, pieces)
        r = await client.post("/tracks/TAnalyze12/analyze", data=body)
        assert r.status == 200 and (await r.json())["state"] == "started"
        assert svc.sessions["TAnalyze12"].finished                     # kein /finish mehr nötig
        for _ in range(500):
            if not svc.step():
                break
        res = await (await client.get("/tracks/TAnalyze12")).json()
        assert res["complete"] and res["aligned"] == 5 and res["mapping_revision"] == 1
        # schon fertig: nichts wird neu angelegt
        r = await client.post("/tracks/TAnalyze12/analyze", data=body)
        assert (await r.json())["state"] == "done" and "TAnalyze12" not in svc.sessions
        # kaputte Rahmen werden abgelehnt, ohne eine Sitzung anzulegen
        r = await client.post("/tracks/TBroken123/analyze", data=body[:-10])
        assert r.status == 400 and "TBroken123" not in svc.sessions
        r = await client.post("/tracks/TBroken123/analyze", data=b"XXXX" + body[4:])
        assert r.status == 400
        await client.close()
    asyncio.run(run())


def test_track_without_lyrics_gets_beats_from_one_request(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    audio = drum_song(110)
    res = svc.analyze("TBeatsOne1", {"duration_ms": 60000, "lines": [], "beats_only": True},
                      [(0, audio.tobytes())])
    assert res["state"] == "beats"
    for _ in range(50):
        if not svc.step():
            break
    assert abs(svc.track("TBeatsOne1")["beats"]["bpm"] - 110) < 0.5


def test_separation_is_off_unless_asked_for(monkeypatch):
    from aligner import engines
    monkeypatch.delenv("ALIGNER_SEPARATION", raising=False)
    assert engines.separation_mode() == "never"
    monkeypatch.setenv("ALIGNER_SEPARATION", "auto")
    assert engines.separation_mode() == "auto"


def test_requested_separation_without_package_falls_back_instead_of_crashing(monkeypatch):
    from aligner import engines

    class Missing:
        def __init__(self, *a, **k):
            raise ImportError("audio_separator fehlt")

    monkeypatch.setenv("ALIGNER_SEPARATION", "auto")
    monkeypatch.setattr(engines, "MdxSeparator", Missing)
    monkeypatch.setattr(engines, "MmsAligner", lambda: "aligner")
    assert engines.build() == (None, "aligner")
