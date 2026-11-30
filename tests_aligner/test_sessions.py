"""Sitzungsverwaltung: Titel mit offener Arbeit dürfen nicht von neuen Titeln verdrängt werden."""
import re

import pytest

from aligner import service as SV
from aligner import session as S
from aligner.service import Service, Store
from test_logic import DUR, SR_IN, BurstAligner, lrc, song


def listen(svc: Service, track_id: str, audio) -> None:
    """Titel anmelden, komplett anhören lassen und abschließen – der Worker läuft nicht (Arbeit bleibt offen)."""
    assert svc.start(track_id, int(DUR * 1000), lrc())["state"] == "started"
    svc.audio(track_id, 0, audio.tobytes())
    svc.finish(track_id)


def test_five_listened_titles_all_keep_their_pending_work(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    audio = song()
    ids = [f"TLISTEN{i:02d}" for i in range(5)]       # 5 Titel nacheinander, Worker ist (noch) zu langsam
    for tid in ids:
        listen(svc, tid, audio)
    assert set(svc.sessions) == set(ids)                # früher: nur die letzten 3, die ältesten gingen verloren
    assert all(svc.sessions[t].has_work() for t in ids)


def test_full_service_evicts_a_session_without_work_before_one_with_work(tmp_path, monkeypatch):
    monkeypatch.setattr(SV, "MAX_SESSIONS", 2)
    svc = Service(Store(tmp_path), None, BurstAligner())
    listen(svc, "TWITHWORK1", song())                    # ältester Titel, Arbeit offen
    assert svc.start("TNOWORK001", int(DUR * 1000), [{"t": 1000, "text": "♪"}])["state"] == "started"
    assert not svc.sessions["TNOWORK001"].has_work()     # nur Instrumental-Zeile: nichts zu tun
    svc.sessions["TNOWORK001"].touched += 100            # neuer als der Titel mit Arbeit
    svc.start("TNEWCOMER1", int(DUR * 1000), lrc())
    assert set(svc.sessions) == {"TWITHWORK1", "TNEWCOMER1"}


def test_full_service_with_only_busy_sessions_still_evicts_the_oldest(tmp_path, monkeypatch):
    monkeypatch.setattr(SV, "MAX_SESSIONS", 2)
    svc = Service(Store(tmp_path), None, BurstAligner())
    audio = song()
    listen(svc, "TBUSYOLD01", audio)
    listen(svc, "TBUSYNEW01", audio)
    svc.sessions["TBUSYNEW01"].touched += 100
    svc.start("TNEWCOMER1", int(DUR * 1000), lrc())
    assert len(svc.sessions) == 2 and "TBUSYOLD01" not in svc.sessions   # Speicher bleibt begrenzt


def test_evicted_busy_session_keeps_its_finished_lines_and_the_rest_is_continued(tmp_path, monkeypatch):
    monkeypatch.setattr(SV, "MAX_SESSIONS", 1)
    svc = Service(Store(tmp_path), None, BurstAligner())
    audio = song()
    listen(svc, "TPARTIAL01", audio)
    for _ in range(2):                                   # zwei Zeilen werden noch fertig
        svc.step()
    svc.start("TNEWCOMER1", int(DUR * 1000), lrc())      # verdrängt den Titel mit Rest-Arbeit
    svc.step()
    stored = svc.store.get("TPARTIAL01")
    assert stored and 0 < stored["aligned"] < stored["total"]
    assert not stored["complete"]


def test_each_aligned_line_logs_audio_seconds_and_compute_seconds(tmp_path, caplog):
    svc = Service(Store(tmp_path), None, BurstAligner())
    listen(svc, "TMEASURE01", song())
    with caplog.at_level("INFO", logger="aligner"):
        while svc.step():
            pass
    msgs = [r.getMessage() for r in caplog.records
            if re.search(r"TMEASURE01: Zeile \d+ ", r.getMessage())]
    assert len(msgs) >= 5
    assert all("s Audio" in m and "s gerechnet" in m for m in msgs), msgs


class SliceAligner(BurstAligner):
    """Wie ein Modell mit Emissions-Cache: „Emissionen“ sind hier einfach das Audio des ganzen Titels."""

    def __init__(self, fail_emit: bool = False):
        super().__init__()
        self.emit_calls = 0
        self.slice_calls = 0
        self.fail_emit = fail_emit

    def emit(self, wav16):
        self.emit_calls += 1
        if self.fail_emit:
            raise RuntimeError("Modellfehler")
        return wav16.copy(), 20.0

    def align_slice(self, emissions, stride, a, e, text, lang):
        self.slice_calls += 1
        seen = len(self.calls)
        res = self.align(emissions[int(a * S.SR): int(e * S.SR)], text, lang)
        del self.calls[seen:]                       # interner Aufruf zählt nicht als Modelllauf je Zeile
        return res


def work_off(svc: Service) -> None:
    while svc.step():
        pass
    svc.step()           # fertige Sitzung abschließen


def check_words_exact(result: dict) -> None:
    from test_logic import TRUTH
    import numpy as np
    assert result["aligned"] == 5 and result["total"] == 5
    for line, (text, times) in zip(result["lines"], TRUTH):
        if times:
            got = [w["s"] / 1000 for w in line["words"]]
            assert np.allclose(got, times, atol=0.03), (text, got, times)


def test_model_runs_once_per_title_and_every_line_is_cut_from_it(tmp_path):
    svc = Service(Store(tmp_path), None, SliceAligner())
    al = svc.aligner
    listen(svc, "TSLICE0001", song())
    work_off(svc)
    assert al.emit_calls == 1                       # das schwere Modell einmal über den ganzen Titel
    assert al.slice_calls == 5 and len(al.calls) == 0   # jede Zeile aus dem Ergebnis geschnitten, kein neuer Modelllauf
    check_words_exact(svc.track("TSLICE0001"))


def test_switch_off_keeps_the_old_line_by_line_way(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "USE_EMISSIONS", False)
    svc = Service(Store(tmp_path), None, SliceAligner())
    al = svc.aligner
    listen(svc, "TSLICE0002", song())
    work_off(svc)
    assert al.emit_calls == 0 and al.slice_calls == 0 and len(al.calls) >= 5
    check_words_exact(svc.track("TSLICE0002"))


def test_failing_model_run_falls_back_to_the_line_by_line_way(tmp_path):
    svc = Service(Store(tmp_path), None, SliceAligner(fail_emit=True))
    al = svc.aligner
    listen(svc, "TSLICE0003", song())
    work_off(svc)
    assert al.emit_calls == 1                       # nur ein Versuch, keine Endlosschleife
    assert al.slice_calls == 0 and len(al.calls) >= 5
    check_words_exact(svc.track("TSLICE0003"))


def test_title_still_being_heard_uses_the_line_by_line_way(tmp_path):
    svc = Service(Store(tmp_path), None, SliceAligner())
    al = svc.aligner
    assert svc.start("TSLICE0004", int(DUR * 1000), lrc())["state"] == "started"
    svc.audio("TSLICE0004", 0, song()[: SR_IN * 30].tobytes())    # erst 30 s gehört, nicht fertig
    work_off(svc)
    assert al.emit_calls == 0 and len(al.calls) >= 1


def _partial_store(tmp_path, tid: str, steps: int = 3):
    """Titel einmal gehört, nur ein Teil der Zeilen ist fertig, Sitzung beendet (wie nach einem Neustart)."""
    svc = Service(Store(tmp_path), None, SliceAligner())
    listen(svc, tid, song())
    for _ in range(steps):
        svc.step()
    with svc.lock:
        for s in list(svc.sessions.values()):
            svc._retire(s)
    svc.step()
    stored = svc.store.get(tid)
    assert stored and 0 < stored["aligned"] < stored["total"] and not stored["complete"]
    return stored


def test_listening_again_does_not_recompute_lines_that_are_already_done(tmp_path):
    stored = _partial_store(tmp_path, "TAGAIN0001")
    done_before = stored["aligned"]
    svc = Service(Store(tmp_path), None, SliceAligner())
    meta = {"duration_ms": int(DUR * 1000), "lines": lrc(), "mapping_revision": 0}
    svc.analyze("TAGAIN0001", meta, [(0, song().tobytes())])
    s = svc.sessions["TAGAIN0001"]
    assert sum(l.state == "done" for l in s.lines) == done_before        # schon fertige Zeilen übernommen
    work_off(svc)
    assert svc.aligner.slice_calls == stored["total"] - done_before      # nur der Rest wird gerechnet
    check_words_exact(svc.track("TAGAIN0001"))


def test_stored_lines_of_another_capture_are_not_taken_over(tmp_path):
    _partial_store(tmp_path, "TAGAIN0002")
    svc = Service(Store(tmp_path), None, SliceAligner())
    meta = {"duration_ms": int(DUR * 1000) + 5000, "lines": lrc(), "mapping_revision": 0}   # andere Zeitbasis
    svc.analyze("TAGAIN0002", meta, [(0, song().tobytes())])
    assert all(l.state != "done" for l in svc.sessions["TAGAIN0002"].lines)


def test_health_names_why_the_whole_title_model_run_is_not_started(tmp_path):
    svc = Service(Store(tmp_path), None, SliceAligner())
    assert svc.start("THEALTH001", int(DUR * 1000), lrc())["state"] == "started"
    svc.audio("THEALTH001", 0, song().tobytes())                  # gehört, aber noch nicht abgeschlossen
    info = svc.health()["sessions"]["THEALTH001"]
    assert info["finished"] is False and info["emissions"] == "not_finished"
    svc.finish("THEALTH001")
    assert svc.health()["sessions"]["THEALTH001"]["emissions"] == "due"
    work_off(svc)
    assert svc.health()["sessions"].get("THEALTH001", {}).get("emissions", "done") in ("done",)
