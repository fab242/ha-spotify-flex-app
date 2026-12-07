"""Warteschlange der Analyse (B2.3): ein laufender, ein wartender Auftrag; Kindprozess mit Grenzen."""
import asyncio
import inspect
import json
import sys

import pytest

from flex.analysis import runner as R
from flex.analysis.store import AlignError, Store
from flex.analysis.worker import parse_fxa1

A, B, C = "A" * 22, "B" * 22, "C" * 22
LINES = [{"t": 1000, "text": "Ich geh nach Haus"}, {"t": 4000, "text": "und du bleibst hier"}]
META = {"duration_ms": 200000, "lines": LINES, "mapping_revision": 1}
SECOND = 44100 * 4


def pieces(seconds=1):
    return [(0, b"\0" * int(SECOND * seconds))]


class _Stdin:
    def __init__(self):
        self.data, self.closed = b"", False

    def write(self, data):
        self.data += data

    async def drain(self):
        pass

    def close(self):
        self.closed = True


class _Stdout:
    def __init__(self, proc):
        self.proc = proc

    async def read(self):
        await self.proc._done.wait()
        return self.proc.out


class FakeProc:
    """Kindprozess mit steuerbarem Ende."""

    def __init__(self, stubborn=False):
        self.returncode = None
        self.stdin, self.stdout = _Stdin(), _Stdout(self)
        self.out = b""
        self.stubborn = stubborn            # reagiert nicht auf terminate()
        self.terminated = self.killed = False
        self._done = asyncio.Event()

    async def wait(self):
        await self._done.wait()
        return self.returncode

    def finish(self, code, out=b""):
        if self.returncode is None:
            self.returncode, self.out = code, out
            self._done.set()

    def terminate(self):
        self.terminated = True
        if not self.stubborn:
            self.finish(-15)

    def kill(self):
        self.killed = True
        self.finish(-9)


class FakeSpawn:
    def __init__(self, stubborn=False):
        self.procs, self.calls, self.stubborn = [], [], stubborn

    async def __call__(self, *args, **kw):
        self.calls.append((args, kw))
        proc = FakeProc(self.stubborn)
        self.procs.append(proc)
        return proc


def make(tmp_path, **kw):
    model = tmp_path / "models" / "align" / "mms-fa.onnx"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"onnx")
    spawn = kw.pop("spawn", None) or FakeSpawn()
    kw.setdefault("mem_available", lambda: 4000)
    run = R.AnalysisRunner(Store(tmp_path / "tracks"), threads=kw.pop("threads", 3), spawn=spawn,
                           model_path=str(model), poll_s=0.01, kill_grace_s=0.05, **kw)
    return run, spawn


async def settle(n=10):
    for _ in range(n):
        await asyncio.sleep(0.01)


def result(track_id, aligned=2):
    return {"track_id": track_id, "duration_ms": 200000, "mapping_revision": 1, "complete": True,
            "aligned": aligned, "total": 2, "version": 2,
            "lines": [dict(l, state="done", words=[{"w": "x", "s": l["t"], "e": l["t"] + 100}]) for l in LINES],
            "beats": {"version": 1, "bpm": 120.0, "offset_ms": 10, "confidence": 0.9, "covered_ms": 40000,
                      "duration_ms": 200000, "mapping_revision": 1}}


def test_one_running_one_waiting(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        assert r.submit(A, META, pieces()) == "running"
        assert r.submit(B, META, pieces()) == "waiting"
        assert r.submit(C, META, pieces()) == "replaced"
        st = r.state()
        assert st["running"] == A and st["waiting"] == C and st["dropped"] == 1
        await settle()
        assert len(spawn.procs) == 1                                   # nur ein Kindprozess zugleich
        await r.stop()
    asyncio.run(run())


def test_worker_is_started_like_b22_and_result_is_merged_into_the_store(tmp_path):
    async def run():
        r, spawn = make(tmp_path, threads=2)
        r.submit(A, META, pieces(2))
        await settle()
        (args, kw), = spawn.calls
        assert list(args) == [sys.executable, "-m", "flex.analysis.worker"]
        assert kw["cwd"] == "/opt/flex"
        env = kw["env"]
        assert env["ANALYSIS_THREADS"] == "2" and env["ANALYSIS_MODEL"] == r.model_path
        assert env["PYTHONUNBUFFERED"] == "1" and "PATH" in env
        assert set(env) == {"ANALYSIS_THREADS", "ANALYSIS_MODEL", "PYTHONUNBUFFERED", "PATH"}
        meta, got = parse_fxa1(spawn.procs[0].stdin.data)                    # FXA1 auf stdin
        assert meta["track_id"] == A and meta["lines"] == LINES and meta["mapping_revision"] == 1
        assert got == pieces(2)
        spawn.procs[0].finish(0, (json.dumps(result(A)) + "\n").encode())
        await settle()
        stored = r.store.get(A)
        assert stored["complete"] and stored["aligned"] == 2 and stored["beats"]["bpm"] == 120.0
        assert r.track(A)["aligned"] == 2 and await r.lookup([A, B, "kaputt!"]) == {
            A: {"aligned": 2, "total": 2, "complete": True}}
        st = r.state()
        assert st["done"] == 1 and st["failed"] == 0 and st["running"] is None
    asyncio.run(run())


def test_beats_only_result_keeps_stored_lyrics(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        old = result(A)
        old["beats"] = None
        r.store.put(old)
        assert r.submit(A, META, pieces()) == "running"
        await settle()
        meta, _ = parse_fxa1(spawn.procs[0].stdin.data)
        assert meta["beats_only"] is True                               # Text fertig, nur der Takt fehlt
        beats_only = {"track_id": A, "lines": [], "aligned": 0, "total": 0, "complete": False,
                      "beats_only": True, "duration_ms": 200000, "mapping_revision": 1,
                      "beats": result(A)["beats"]}
        spawn.procs[0].finish(0, json.dumps(beats_only).encode())
        await settle()
        stored = r.store.get(A)
        assert stored["complete"] and len(stored["lines"]) == 2 and stored["beats"]["bpm"] == 120.0
    asyncio.run(run())


def test_child_crash_marks_failed_playback_unaffected(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.submit(A, META, pieces())
        r.submit(B, META, pieces())
        await settle()
        spawn.procs[0].finish(-9)                                       # z. B. OOM-Killer
        await settle()
        st = r.state()
        assert st["failed"] == 1 and st["last_errors"][0]["track_id"] == A
        assert "abgebrochen" in st["last_errors"][0]["reason"] and st["last_errors"][0]["at"]
        assert len(spawn.procs) == 2 and st["running"] == B and st["waiting"] is None   # Wartender startet
        assert r.store.get(A) is None
        await r.stop()
    asyncio.run(run())


def test_error_line_and_garbage_output_mark_failed(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.submit(A, META, pieces())
        await settle()
        spawn.procs[0].finish(1, b'{"error": "Unplausible Titell\xc3\xa4nge."}\n')
        await settle()
        r.submit(B, META, pieces())
        await settle()
        spawn.procs[1].finish(0, b"kein json")
        await settle()
        st = r.state()
        assert st["failed"] == 2 and st["done"] == 0
        assert "Unplausible" in st["last_errors"][1]["reason"]
        assert r.store.ids() == set()
    asyncio.run(run())


def test_spawn_failure_never_raises(tmp_path):
    async def boom(*a, **k):
        raise OSError("kein python")

    async def run():
        r, _ = make(tmp_path, spawn=boom)
        assert r.submit(A, META, pieces()) == "running"
        await settle()
        st = r.state()
        assert st["failed"] == 1 and "kein python" in st["last_errors"][0]["reason"] and st["running"] is None
    asyncio.run(run())


def test_memory_floor_kills_child(tmp_path):
    async def run():
        mem = [3000]
        r, spawn = make(tmp_path, mem_available=lambda: mem[0])
        r.submit(A, META, pieces())
        await settle()
        assert not spawn.procs[0].terminated
        mem[0] = 1400                                                   # über 1000 MB: läuft weiter (b7)
        await settle()
        assert not spawn.procs[0].terminated
        mem[0] = 950                                                    # unter 1000 MB
        await settle()
        assert spawn.procs[0].terminated
        st = r.state()
        assert st["failed"] == 1 and "Grenze 1000 MB" in st["last_errors"][0]["reason"]
        assert st["min_mem_available_mb"] == 950 and st["running"] is None
    asyncio.run(run())


def test_default_memory_floor_is_1000_mb():
    """b7: Auf dem Yellow (≈7,8 GB) blieb mit 1500 MB zu wenig Spielraum; der Kindprozess hat oom_score_adj 1000."""
    assert R.MEM_FLOOR_MB == 1000
    assert inspect.signature(R.AnalysisRunner).parameters["floor_mb"].default == R.MEM_FLOOR_MB


def test_timeout_kills_child(tmp_path):
    async def run():
        now = [1000.0]
        r, spawn = make(tmp_path, now=lambda: now[0])
        r.submit(A, META, pieces(40))                                   # 6 × 40 s < 300 s
        await settle()
        now[0] += 299
        await settle()
        assert not spawn.procs[0].terminated
        now[0] += 2
        await settle()
        assert spawn.procs[0].terminated
        reason = r.state()["last_errors"][0]["reason"]
        assert "Zeitgrenze" in reason and "300 s" in reason
    asyncio.run(run())


def test_timeout_grows_with_audio_length(tmp_path):
    async def run():
        now = [0.0]
        r, spawn = make(tmp_path, now=lambda: now[0])
        r.submit(A, META, pieces(60))                                   # 6 × 60 s = 360 s
        await settle()
        now[0] = 350
        await settle()
        assert not spawn.procs[0].terminated
        now[0] = 361
        await settle()
        assert "360 s" in r.state()["last_errors"][0]["reason"]
    asyncio.run(run())


def test_stubborn_child_is_killed_after_grace(tmp_path):
    async def run():
        mem = [4000]
        r, spawn = make(tmp_path, spawn=FakeSpawn(stubborn=True), mem_available=lambda: mem[0])
        r.submit(A, META, pieces())
        await settle()
        mem[0] = 100
        await settle(20)
        assert spawn.procs[0].terminated and spawn.procs[0].killed
        assert r.state()["failed"] == 1
    asyncio.run(run())


def test_stop_drops_jobs_on_restart(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.submit(A, META, pieces())
        r.submit(B, META, pieces())
        await settle()
        await r.stop()
        assert spawn.procs[0].terminated and len(spawn.procs) == 1
        st = r.state()
        assert st["running"] is None and st["waiting"] is None
        assert r.store.ids() == set()                                   # nichts gespeichert
        assert r.submit(C, META, pieces()) == "dropped"                 # nach dem Beenden nichts mehr
        await settle()
        assert len(spawn.procs) == 1
    asyncio.run(run())


def test_missing_model_fails_without_spawn(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.model_path = str(tmp_path / "nichts" / "align" / "mms-fa.onnx")
        r.submit(A, META, pieces())
        await settle()
        assert not spawn.calls
        assert r.state()["failed"] == 1 and r.state()["last_errors"][0]["reason"] == "Modell fehlt"
    asyncio.run(run())


def test_oversized_job_fails_without_spawn(tmp_path):
    assert R.MAX_BODY_BYTES == 192 * 1024 * 1024

    async def run():
        r, spawn = make(tmp_path, max_body_bytes=SECOND)
        r.submit(A, META, pieces(2))
        await settle()
        assert not spawn.calls
        reason = r.state()["last_errors"][0]["reason"]
        assert r.state()["failed"] == 1 and "zu groß" in reason
    asyncio.run(run())


def test_last_errors_keeps_five_newest_first(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        ids = [chr(ord("D") + i) * 22 for i in range(7)]
        for i, tid in enumerate(ids):
            r.submit(tid, META, pieces())
            await settle()
            spawn.procs[i].finish(-11)
            await settle()
        errs = r.state()["last_errors"]
        assert r.state()["failed"] == 7 and [e["track_id"] for e in errs] == ids[::-1][:5]
    asyncio.run(run())


def test_complete_track_is_not_analysed_again(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.store.put(result(A))
        r.submit(A, META, pieces())
        await settle()
        assert not spawn.calls and r.state()["running"] is None and r.state()["failed"] == 0
    asyncio.run(run())


def test_reset_requires_confirm(tmp_path):
    async def run():
        r, _ = make(tmp_path)
        r.store.put(result(A))
        first = r.reset([A, B], None)
        assert first["confirm"] and first["count"] == 2 and r.store.get(A)   # noch nichts gelöscht
        with pytest.raises(AlignError):
            r.reset([A, B], "falsch")
        with pytest.raises(AlignError):
            r.reset([A], first["confirm"])                               # Token gilt nur für dieselben Titel
        tok = r.reset([A, B], None)["confirm"]
        assert r.reset([A, B], tok) == {"deleted": 1, "missing": 1, "sessions": 0}
        assert r.store.get(A) is None
        with pytest.raises(AlignError):
            r.reset([A, B], tok)                                         # einmalig
        with pytest.raises(AlignError):
            r.reset([], None)
        with pytest.raises(AlignError):
            r.reset(["ungültig!"], None)
        with pytest.raises(AlignError):
            r.reset([A] * 501, None)
    asyncio.run(run())


def test_expired_reset_token_is_rejected(tmp_path):
    async def run():
        now = [0.0]
        r, _ = make(tmp_path, now=lambda: now[0])
        tok = r.reset([A], None)["confirm"]
        now[0] += 61
        with pytest.raises(AlignError):
            r.reset([A], tok)
    asyncio.run(run())


def test_reset_drops_waiting_job_and_discards_running_result(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.submit(A, META, pieces())
        r.submit(B, META, pieces())
        await settle()
        tok = r.reset([A, B], None)["confirm"]
        assert r.reset([A, B], tok)["sessions"] == 2
        assert r.state()["waiting"] is None
        spawn.procs[0].finish(0, json.dumps(result(A)).encode())         # läuft zu Ende ...
        await settle()
        assert r.store.ids() == set() and len(spawn.procs) == 1          # ... wird aber nicht gespeichert
    asyncio.run(run())


def test_read_meminfo_mb(tmp_path):
    p = tmp_path / "meminfo"
    p.write_text("MemTotal:        8000000 kB\nMemFree:  100 kB\nMemAvailable:    2048000 kB\n")
    assert R.read_meminfo_mb(str(p)) == 2000
    assert R.read_meminfo_mb(str(tmp_path / "fehlt")) == -1


# ------------------------------------------------------------- Entscheidung vor dem Start (alter Service.start)
BEATS = result(A)["beats"]


@pytest.mark.parametrize("stored, meta, want", [
    (None, META, "full"),
    (dict(result(A)), META, None),                                          # fertig mit Takt
    (dict(result(A), beats=None), META, "beats"),                           # fertig ohne Takt
    (dict(result(A), aligned=0), META, "full"),                             # fertig, kaum getroffen
    (dict(result(A), complete=False), META, "full"),
    (dict(result(A), mapping_revision=0), META, "full"),                    # ältere Zeitbasis
    (dict(result(A), duration_ms=1), META, "full"),
    (result(A), dict(META, lines=[{"t": 1, "text": "anders"}]), "full"),
    (None, dict(META, lines=[]), "beats"),
    ({"beats": BEATS}, dict(META, lines=[]), None),
    ({"beats": dict(BEATS, mapping_revision=0)}, dict(META, beats_only=True), "beats"),
    ({"beats": dict(BEATS, version=0)}, dict(META, beats_only=True), "beats"),
])
def test_plan_ports_the_old_start_decision(stored, meta, want):
    got = R.plan(stored, dict(meta, dynamics_only=True))
    if want is None:
        assert got is None
    else:
        assert "dynamics_only" not in got
        assert bool(got.get("beats_only")) == (want == "beats")


# ------------------------------------------------------------- echte Kindprozesse
FLEX_DIR = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "spotify_flex" / "rootfs" / "opt" / "flex")


def test_real_worker_process_round_trip(tmp_path):
    """Echter ``python -m flex.analysis.worker`` (ANALYSIS_FAKE, ohne Modell): stdin/stdout-Protokoll und Speichern."""
    async def spawn(*args, **kw):
        kw = dict(kw, cwd=FLEX_DIR, env=dict(kw["env"], ANALYSIS_FAKE="1"))   # Testpfad statt /opt/flex
        return await asyncio.create_subprocess_exec(*args, **kw)

    async def run():
        r, _ = make(tmp_path, spawn=spawn, mem_available=R.read_meminfo_mb, floor_mb=1)
        r.submit(A, META, pieces(3))
        for _ in range(500):
            await asyncio.sleep(0.02)
            if r.state()["running"] is None:
                break
        st = r.state()
        assert st["done"] == 1 and st["failed"] == 0, st
        stored = r.store.get(A)
        assert stored["fake"] is True and stored["pieces"] == 1 and stored["priority"] == 19
        assert st["min_mem_available_mb"] > 0
    asyncio.run(run())


def test_real_hanging_child_is_terminated_on_stop(tmp_path):
    async def spawn(*args, **kw):
        kw = dict(kw, cwd=str(tmp_path))
        return await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)", **kw)

    async def run():
        r, _ = make(tmp_path, spawn=spawn)
        procs = []
        real_spawn = r._spawn

        async def keep(*a, **k):
            p = await real_spawn(*a, **k)
            procs.append(p)
            return p
        r._spawn = keep
        r.submit(A, META, pieces())
        await settle(20)
        assert procs and procs[0].returncode is None
        await asyncio.wait_for(r.stop(), 5)
        assert procs[0].returncode is not None and procs[0].returncode < 0
        assert r.state()["running"] is None and r.store.ids() == set()
    asyncio.run(run())


# ------------------------------------------------------------- Nachbesserung: Speicher, Abbruch, Aufräumen
def _pending_tasks():
    return [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]


def test_low_memory_before_start_fails_without_spawn(tmp_path):
    async def run():
        r, spawn = make(tmp_path, mem_available=lambda: 950)   # unter MEM_FLOOR_MB
        r.submit(A, META, pieces())
        await settle()
        assert not spawn.calls
        st = r.state()
        assert st["failed"] == 1 and "Speicher" in st["last_errors"][0]["reason"] and st["running"] is None
    asyncio.run(run())


def test_stop_during_grace_period_kills_stubborn_child_and_leaves_no_tasks(tmp_path):
    async def run():
        mem = [4000]
        r, spawn = make(tmp_path, spawn=FakeSpawn(stubborn=True), mem_available=lambda: mem[0])
        r.kill_grace_s = 30                                             # Frist läuft noch, wenn stop() kommt
        r.submit(A, META, pieces())
        await settle()
        mem[0] = 100                                                    # Speicher-Grenze: terminate()
        await settle()
        proc = spawn.procs[0]
        assert proc.terminated and not proc.killed and proc.returncode is None
        await asyncio.wait_for(r.stop(), 2)
        assert proc.killed and proc.returncode == -9
        await asyncio.sleep(0)
        assert _pending_tasks() == []
        assert r.state()["running"] is None and r.store.ids() == set()
    asyncio.run(run())


def test_stop_while_child_is_starting_kills_it(tmp_path):
    async def run():
        gate = asyncio.Event()

        class SlowSpawn(FakeSpawn):
            async def __call__(self, *a, **k):
                await gate.wait()
                return await super().__call__(*a, **k)
        spawn = SlowSpawn()
        r, _ = make(tmp_path, spawn=spawn)
        r.submit(A, META, pieces())
        await settle()
        stopper = asyncio.ensure_future(r.stop())
        await settle()
        assert not stopper.done()                                       # wartet auf das entstehende Kind
        gate.set()
        await asyncio.wait_for(stopper, 2)
        assert spawn.procs[0].killed and spawn.procs[0].returncode == -9
        await asyncio.sleep(0)
        assert _pending_tasks() == []
    asyncio.run(run())


def test_unexpected_pipe_error_kills_child_before_next_job(tmp_path):
    class BadStdin(FakeSpawn):
        async def __call__(self, *a, **k):
            proc = await super().__call__(*a, **k)
            if len(self.procs) == 1:
                def boom(data):
                    raise RuntimeError("Pipe kaputt")
                proc.stdin.write = boom
            return proc

    async def run():
        spawn = BadStdin()
        r, _ = make(tmp_path, spawn=spawn)
        r.submit(A, META, pieces())
        r.submit(B, META, pieces())
        await settle()
        assert spawn.procs[0].terminated and spawn.procs[0].returncode is not None
        assert len(spawn.procs) == 2                                    # erst danach startet der Wartende
        st = r.state()
        assert st["failed"] == 1 and "Pipe kaputt" in st["last_errors"][0]["reason"]
        await r.stop()
    asyncio.run(run())


def test_lookup_yields_to_the_event_loop(tmp_path):
    async def run():
        r, _ = make(tmp_path)
        ids = [f"T{i:021d}" for i in range(400)]
        for tid in ids[:200]:
            r.store.put(dict(result(A), track_id=tid))
        ticks = [0]

        async def ticker():
            while True:
                ticks[0] += 1
                await asyncio.sleep(0)
        t = asyncio.ensure_future(ticker())
        await asyncio.sleep(0)
        start = ticks[0]
        got = await r.lookup(ids)
        t.cancel()
        assert len(got) == 200 and got[ids[0]] == {"aligned": 2, "total": 2, "complete": True}
        assert ticks[0] - start >= 7                                     # 400 Titel: mindestens 8 Pausen
    asyncio.run(run())


def test_main_process_imports_neither_numpy_nor_scipy():
    import subprocess
    code = ("import sys; import flex.lyricsync, flex.analysis.runner, flex.analysis.store; "
            "print(sorted(m for m in ('numpy', 'scipy') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], cwd=FLEX_DIR, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_timeout_with_one_thread_is_three_times_longer(tmp_path):
    async def run():
        now = [0.0]
        r, spawn = make(tmp_path, threads=1, now=lambda: now[0])
        r.submit(A, META, pieces(60))                                   # 6 × 60 s × 3 = 1080 s
        await settle()
        now[0] = 1070
        await settle()
        assert not spawn.procs[0].terminated
        now[0] = 1081
        await settle()
        assert "1080 s" in r.state()["last_errors"][0]["reason"]
    asyncio.run(run())


def test_timeout_with_three_threads_is_unchanged_and_short_track_keeps_floor(tmp_path):
    async def run():
        now = [0.0]
        r, spawn = make(tmp_path, threads=3, now=lambda: now[0])
        r.submit(A, META, pieces(60))                                   # 6 × 60 s = 360 s
        await settle()
        now[0] = 361
        await settle()
        assert "360 s" in r.state()["last_errors"][0]["reason"]
        now2 = [0.0]
        r2, spawn2 = make(tmp_path / "b", threads=1, now=lambda: now2[0])
        r2.submit(A, META, pieces(10))                                  # 6 × 10 s × 3 = 180 s < 300 s
        await settle()
        now2[0] = 301
        await settle()
        assert "300 s" in r2.state()["last_errors"][0]["reason"]
    asyncio.run(run())


# ------------------------------------------------------------- keine erneute Analyse ohne Neues (2.0.0-b3)
LINES3 = [{"t": 1000, "text": "Ich geh nach Haus"}, {"t": 4600, "text": "und du bleibst hier"},
          {"t": 7000, "text": "bis morgen früh"}]
META3 = {"duration_ms": 200000, "lines": LINES3, "mapping_revision": 1}


def partial(open_idx=(1,), offset_ms=None, **extra):
    """Gespeichertes, unvollständiges Ergebnis: Zeilen in ``open_idx`` noch offen, die anderen fertig."""
    lines = [dict(l, state="open", words=None) if k in open_idx
             else dict(l, state="done", words=[{"w": "x", "s": l["t"], "e": l["t"] + 100}])
             for k, l in enumerate(LINES3)]
    return dict({"track_id": A, "duration_ms": 200000, "mapping_revision": 1, "complete": False,
                 "aligned": len(LINES3) - len(open_idx), "total": len(LINES3), "version": 2, "lines": lines,
                 "offset_ms": offset_ms, "beats": dict(result(A)["beats"])}, **extra)


def span(a_ms, b_ms):
    """Ein Stück Audio von a bis b (ms)."""
    return (a_ms, b"\0" * (int((b_ms - a_ms) * SECOND / 1000) // 4 * 4))


def test_covers_open_line_whole_window_needed():
    stored = partial()                                       # offene Zeile: Fenster 4,6 … 7,0 s
    assert R.covers_open_line(stored, [span(0, 10000)])
    assert R.covers_open_line(stored, [span(4000, 5000), span(5000, 7500)])
    assert not R.covers_open_line(stored, [span(0, 500), span(3500, 6000)])     # endet vor 7,0 s
    assert not R.covers_open_line(stored, [span(5000, 9000)])                    # beginnt nach 4,6 s
    assert not R.covers_open_line(stored, [])


def test_covers_open_line_tolerates_small_gaps_only():
    stored = partial()
    assert R.covers_open_line(stored, [span(4000, 5500), span(5580, 8000)])     # 80 ms Lücke
    assert not R.covers_open_line(stored, [span(4000, 5500), span(5700, 8000)])  # 200 ms Lücke


def test_covers_open_line_applies_stored_offset():
    stored = partial(offset_ms=3000)                         # Fenster 7,6 … 10,0 s
    assert not R.covers_open_line(stored, [span(4000, 8000)])
    assert R.covers_open_line(stored, [span(7000, 11000)])
    assert R.covers_open_line(dict(stored, offset_ms=None), [span(4000, 8000)])   # ohne Versatz: 4,6 … 7,0 s


def test_covers_open_line_without_open_lines_and_at_track_end():
    assert not R.covers_open_line(partial(open_idx=()), [span(0, 200000)])
    # unvollständig, aber ohne offene Zeile (z. B. Gegenprobe offen): nicht überspringen
    none_open = partial(open_idx=(), pending_check=True)
    assert not R._nothing_new(none_open, {"lines": LINES3, "duration_ms": 200000, "mapping_revision": 1},
                              [span(0, 200000)])
    last = partial(open_idx=(2,), duration_ms=9000)          # Fenster 7,0 … 11,0 s, begrenzt auf 9,0 s
    assert R.covers_open_line(last, [span(6500, 9000)])
    untimed = partial()
    untimed["lines"][1]["t"] = None                         # ohne Zeit: nicht prüfbar, lieber analysieren
    assert R.covers_open_line(untimed, [])


def test_unchanged_incomplete_track_is_skipped_without_spawn(tmp_path, caplog):
    async def run():
        r, spawn = make(tmp_path)
        r.store.put(partial())
        before = r.store.get(A)
        with caplog.at_level("INFO", logger="flex.analysis"):
            r.submit(A, META3, [span(0, 500), span(3500, 6000), span(9000, 200000)])
            await settle()
        assert not spawn.calls and r.store.get(A) == before
        st = r.state()
        assert st["skipped"] == 1 and st["done"] == 0 and st["failed"] == 0 and st["running"] is None
        assert f"Liedtext-Analyse: {A} übersprungen (Aufnahme deckt keine offene Zeile ab)" in caplog.text
    asyncio.run(run())


def test_capture_covering_an_open_line_is_analysed(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.store.put(partial())
        r.submit(A, META3, [span(0, 200000)])
        await settle()
        meta, _ = parse_fxa1(spawn.procs[0].stdin.data)
        assert not meta.get("beats_only") and r.state()["skipped"] == 0
        await r.stop()
    asyncio.run(run())


def test_skip_still_runs_missing_beats(tmp_path):
    async def run():
        r, spawn = make(tmp_path)
        r.store.put(partial(beats=None))
        r.submit(A, META3, [span(0, 500), span(9000, 200000)])
        await settle()
        meta, _ = parse_fxa1(spawn.procs[0].stdin.data)
        assert meta["beats_only"] is True and r.state()["skipped"] == 0
        await r.stop()
    asyncio.run(run())


@pytest.mark.parametrize("stored, meta", [
    (partial(open_idx=(0, 1)), META3),                                     # kaum getroffen: erneut versuchen
    (partial(mapping_revision=0), META3),                                  # andere Zeitbasis
    (partial(duration_ms=210000), META3),                                  # andere Länge
    (partial(), dict(META3, lines=LINES3[:2] + [{"t": 7000, "text": "anders"}])),   # anderer Text
])
def test_changed_or_weak_results_are_still_analysed(tmp_path, stored, meta):
    async def run():
        r, spawn = make(tmp_path)
        r.store.put(stored)
        r.submit(A, meta, [span(0, 500)])
        await settle()
        assert len(spawn.calls) == 1 and r.state()["skipped"] == 0
        await r.stop()
    asyncio.run(run())
