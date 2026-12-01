import asyncio
import io
import json
import os
import shutil
import tarfile
import threading
import time
from datetime import datetime, timezone

import pytest

from flex import soloist
from flex.soloist import SoloistManager, expires_at, fetch

DAY = 86400


def _tarball(script: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = script.encode()
        info = tarfile.TarInfo("soloist_release/soloist")
        info.size, info.mode = len(data), 0o755
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _opener(payload: bytes):
    return lambda url, timeout=0: io.BytesIO(payload)


def _script(version: str) -> bytes:
    return _tarball(f"#!/bin/sh\necho soloist {version}\n")


# --- aus der Probe übernommen -------------------------------------------------------------------

def test_new_version_becomes_current(tmp_path):
    res = fetch(tmp_path, "https://example.invalid/s.tgz", opener=_opener(_tarball("#!/bin/sh\necho soloist 1.2.3\n")))
    assert res["error"] is None
    assert res["version"] == "1.2.3"
    assert os.readlink(tmp_path / "current") == "releases/1.2.3/soloist"
    assert (tmp_path / "releases/1.2.3/fetched_at").exists()


def test_broken_download_keeps_previous(tmp_path):
    fetch(tmp_path, "u", opener=_opener(_tarball("#!/bin/sh\necho soloist 1.2.3\n")))
    res = fetch(tmp_path, "u", opener=_opener(_tarball("#!/bin/sh\nexit 1\n")))
    assert res["error"]
    assert res["kept_previous"] is True
    assert os.readlink(tmp_path / "current") == "releases/1.2.3/soloist"


def test_no_secret_in_output(tmp_path, monkeypatch, capfd):
    monkeypatch.setenv("SOLOIST_KEY", "geheim123")
    res = fetch(tmp_path, "u", opener=_opener(_tarball('#!/bin/sh\necho "soloist 2.0.1 $SOLOIST_KEY"\n')))
    out, err = capfd.readouterr()
    assert "geheim123" not in repr(res) + out + err
    assert res["version"] == "2.0.1"


# --- Hilfen -------------------------------------------------------------------------------------

@pytest.fixture
def state(tmp_path, monkeypatch):
    """Zustandsdateien (EXIT/FAILS) in tmp_path umleiten; Meldungen und Neustarts mitschreiben."""
    monkeypatch.setattr(soloist, "EXIT_FILE", tmp_path / "run" / "soloist.exit")
    monkeypatch.setattr(soloist, "FAILS_FILE", tmp_path / "run" / "soloist.fails")
    (tmp_path / "run").mkdir()
    return {"playing": False, "notes": [], "restarts": []}


def _manager(tmp_path, state, opener=None, now=None):
    async def notify(title, message):
        state["notes"].append((title, message))

    return SoloistManager(
        tmp_path / "soloist",
        playing=lambda: state["playing"],
        notify=notify,
        now=now or time.time,
        opener=opener or _opener(_script("1.2.3")),
        restart=lambda: state["restarts"].append(1),
    )


def _install(base, version, age_days, now):
    """Version installieren und den Ladezeitpunkt künstlich altern lassen."""
    res = fetch(base, "u", opener=_opener(_script(version)))
    assert res["error"] is None
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now - age_days * DAY))
    (base / "releases" / version / "fetched_at").write_text(stamp)


# --- expires_at ---------------------------------------------------------------------------------

def test_expires_at_fallback_without_date():
    assert expires_at("soloist 1.4.0.30", 1000.0) == 1000.0 + 90 * DAY


def test_expires_at_uses_build_date_when_present():
    # 2026-09-01 plus 90 Tage = 2026-11-30 (Zeitzonenabweichung höchstens ein Tag)
    got = expires_at("soloist 1.4.0.30 (built 2026-09-01)", 0.0)
    ref = time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))
    assert abs(got - ref) <= DAY


# --- Verwaltung ---------------------------------------------------------------------------------

def test_update_waits_while_playing(tmp_path, state):
    now = time.time()
    base = tmp_path / "soloist"
    _install(base, "1.0.0", 80, now)
    mgr = _manager(tmp_path, state, now=lambda: now)
    assert mgr.status()["days_left"] == 10
    state["playing"] = True

    asyncio.run(mgr.check())
    assert os.readlink(base / "current") == "releases/1.0.0/soloist"
    assert mgr.status()["update_ready"] is True
    assert state["restarts"] == []

    state["playing"] = False
    asyncio.run(mgr.check())
    assert os.readlink(base / "current") == "releases/1.2.3/soloist"
    assert state["restarts"] == [1]
    assert mgr.status()["update_ready"] is False
    assert mgr.status()["version"] == "1.2.3"


def test_no_check_while_far_from_expiry(tmp_path, state):
    now = time.time()
    _install(tmp_path / "soloist", "1.0.0", 10, now)
    mgr = _manager(tmp_path, state, now=lambda: now)
    asyncio.run(mgr.check())
    assert os.readlink(tmp_path / "soloist" / "current") == "releases/1.0.0/soloist"
    asyncio.run(mgr.check(force=True))
    assert os.readlink(tmp_path / "soloist" / "current") == "releases/1.2.3/soloist"
    assert state["restarts"] == [1]


def test_failed_update_keeps_old_version(tmp_path, state):
    now = time.time()
    _install(tmp_path / "soloist", "1.0.0", 80, now)
    mgr = _manager(tmp_path, state, opener=_opener(_tarball("#!/bin/sh\nexit 1\n")), now=lambda: now)
    res = asyncio.run(mgr.check())
    assert res["error"]
    assert os.readlink(tmp_path / "soloist" / "current") == "releases/1.0.0/soloist"
    assert state["restarts"] == []


def test_ensure_downloads_when_missing(tmp_path, state):
    mgr = _manager(tmp_path, state)
    asyncio.run(mgr.ensure())
    assert mgr.status()["version"] == "1.2.3"
    assert mgr.status()["problem"] is None


def test_ensure_failure_is_download_problem(tmp_path, state):
    mgr = _manager(tmp_path, state, opener=_opener(b"kein archiv"))
    asyncio.run(mgr.ensure())
    assert mgr.status()["problem"] == "download"


def test_expired_exit_notifies(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = _manager(tmp_path, state)
    mgr.on_exit("10 1764600000")
    mgr.on_exit("10 1764600100")
    assert mgr.status()["problem"] == "expired"
    assert len(state["notes"]) == 1
    assert "abgelaufen" in " ".join(state["notes"][0])


def test_repeated_failures_back_off_and_notify_once(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = _manager(tmp_path, state)
    mgr.on_exit("1 1764600000")
    mgr.on_exit("1 1764600060")
    assert mgr.status()["problem"] is None
    assert state["notes"] == []
    mgr.on_exit("1 1764600120")
    assert mgr.status()["problem"] == "crashing"
    mgr.on_exit("1 1764600180")
    assert len(state["notes"]) == 1
    # die Shell besitzt den Zähler; der Verwalter schreibt ihn nicht
    assert not soloist.FAILS_FILE.exists()
    mgr.on_exit("0 1764600240")
    assert mgr.status()["problem"] is None


def test_failures_outside_window_do_not_add_up(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = _manager(tmp_path, state)
    for ts in (1764600000, 1764601000, 1764602000):
        mgr.on_exit(f"1 {ts}")
    assert mgr.status()["problem"] is None


def test_shell_counter_is_read_not_written(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    soloist.FAILS_FILE.write_text("3\n")
    mgr = _manager(tmp_path, state)
    mgr.on_exit(f"1 {int(time.time())}")
    assert mgr.status()["problem"] == "crashing"
    assert soloist.FAILS_FILE.read_text() == "3\n"


def test_stable_run_clears_problem(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = _manager(tmp_path, state)
    ts = int(time.time())
    mgr.on_exit(f"1 {ts - 20}")
    mgr.on_exit(f"1 {ts - 10}")
    mgr.on_exit(f"1 {ts - 5}")
    assert mgr.status()["problem"] == "crashing"
    # Lauf ≥120 s: die Shell hat den Zähler zurückgesetzt (frisch geschrieben)
    soloist.FAILS_FILE.write_text("0\n")
    mgr.on_exit(f"1 {ts}")
    assert mgr.status()["problem"] is None


def test_missing_binary_is_download_problem(tmp_path, state):
    mgr = _manager(tmp_path, state)  # /data/soloist/current fehlt
    for ts in (1764600000, 1764600015, 1764600030, 1764600045):
        mgr.on_exit(f"1 {ts}")
    assert mgr.status()["problem"] == "download"
    assert state["notes"] == []


def test_missing_key_is_reported(tmp_path, state):
    mgr = _manager(tmp_path, state)
    mgr.on_exit("nokey")
    assert mgr.status()["problem"] == "nokey"
    assert state["notes"] == []


def test_key_never_in_status(tmp_path, state, monkeypatch):
    monkeypatch.setenv("SOLOIST_API_KEY", "geheim123")
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = _manager(tmp_path, state)
    mgr.on_exit("1 1764600000")
    assert "geheim123" not in json.dumps(mgr.status())


def test_status_keys(tmp_path, state):
    mgr = _manager(tmp_path, state)
    assert set(mgr.status()) == {"version", "expires_at", "days_left", "update_ready", "last_exit", "problem"}


def test_loop_reads_exit_file_and_stops(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    soloist.EXIT_FILE.write_text("10 1764600000\n")
    mgr = _manager(tmp_path, state, opener=_opener(b"kein archiv"))

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(mgr.loop(stop, poll=0.01))
        await asyncio.sleep(0.1)
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(run())
    assert mgr.status()["problem"] == "expired"
    assert len(state["notes"]) == 1


# --- Korrekturrunde 1 ---------------------------------------------------------------------------

def test_fetch_without_activate_leaves_current(tmp_path):
    fetch(tmp_path, "u", opener=_opener(_script("1.0.0")))
    res = fetch(tmp_path, "u", opener=_opener(_script("1.2.3")), activate=False)
    assert res["version"] == "1.2.3"
    assert os.readlink(tmp_path / "current") == "releases/1.0.0/soloist"
    assert (tmp_path / "releases/1.2.3/soloist").exists()


def test_deferred_update_never_switches_current(tmp_path, state):
    now = time.time()
    base = tmp_path / "soloist"
    _install(base, "1.0.0", 80, now)
    seen = []

    def opener(url, timeout=0):
        seen.append(os.readlink(base / "current"))
        return io.BytesIO(_script("1.2.3"))

    mgr = _manager(tmp_path, state, opener=opener, now=lambda: now)

    def boom():
        raise RuntimeError("Wiedergabestatus nicht lesbar")

    mgr._playing = boom
    asyncio.run(mgr.check())
    assert seen == ["releases/1.0.0/soloist"]
    assert os.readlink(base / "current") == "releases/1.0.0/soloist"
    assert mgr.status()["update_ready"] is True
    assert state["restarts"] == []


def test_refetch_same_version_keeps_fetched_at(tmp_path):
    fetch(tmp_path, "u", opener=_opener(_script("1.0.0")))
    stamp = tmp_path / "releases/1.0.0/fetched_at"
    stamp.write_text("2026-01-01T00:00:00+0000")
    fetch(tmp_path, "u", opener=_opener(_script("1.0.0")))
    assert stamp.read_text() == "2026-01-01T00:00:00+0000"


def test_same_version_near_expiry_notifies_once(tmp_path, state):
    now = time.time()
    _install(tmp_path / "soloist", "1.0.0", 80, now)
    mgr = _manager(tmp_path, state, opener=_opener(_script("1.0.0")), now=lambda: now)
    asyncio.run(mgr.check())
    asyncio.run(mgr.check())
    assert mgr.status()["problem"] == "download"
    assert mgr.status()["days_left"] == 10
    assert len(state["notes"]) == 1


def test_failed_update_near_expiry_notifies_once(tmp_path, state):
    now = time.time()
    _install(tmp_path / "soloist", "1.0.0", 80, now)
    mgr = _manager(tmp_path, state, opener=_opener(b"kein archiv"), now=lambda: now)
    asyncio.run(mgr.check())
    asyncio.run(mgr.check())
    assert mgr.status()["problem"] == "download"
    assert len(state["notes"]) == 1
    assert os.readlink(tmp_path / "soloist" / "current") == "releases/1.0.0/soloist"


def test_failed_forced_update_far_from_expiry_is_silent(tmp_path, state):
    now = time.time()
    _install(tmp_path / "soloist", "1.0.0", 10, now)
    mgr = _manager(tmp_path, state, opener=_opener(b"kein archiv"), now=lambda: now)
    asyncio.run(mgr.check(force=True))
    assert mgr.status()["problem"] is None
    assert state["notes"] == []


def test_exit_10_requests_forced_download(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())   # Fallback-Ablauf liegt weit weg
    soloist.EXIT_FILE.write_text("10 1764600000\n")
    mgr = _manager(tmp_path, state)

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(mgr.loop(stop, poll=0.01))
        await asyncio.sleep(0.2)
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(run())
    assert os.readlink(tmp_path / "soloist" / "current") == "releases/1.2.3/soloist"
    assert state["restarts"] == [1]
    assert mgr.status()["problem"] is None
    assert len(state["notes"]) == 1   # nur die Meldung "abgelaufen"


def test_loop_survives_unreadable_exit_file(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    soloist.EXIT_FILE.write_bytes(b"\xff\xfe\x00")
    mgr = _manager(tmp_path, state)

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(mgr.loop(stop, poll=0.01))
        await asyncio.sleep(0.1)
        assert not task.done()
        soloist.EXIT_FILE.write_text("nokey\n")
        await asyncio.sleep(0.1)
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(run())
    assert mgr.status()["problem"] == "nokey"


# --- Schlussprüfung ------------------------------------------------------------------------------

class _Resp(io.BytesIO):
    """HTTP-Antwort mit Kopfzeilen für fetch()."""

    def __init__(self, data, headers):
        super().__init__(data)
        self.headers = headers


def _tarball_at(script: str, mtime: int) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = script.encode()
        info = tarfile.TarInfo("soloist_release/soloist")
        info.size, info.mode, info.mtime = len(data), 0o755, mtime
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _ts(year, month, day):
    return datetime(year, month, day, tzinfo=timezone.utc).timestamp()


def test_expiry_uses_last_modified_header(tmp_path, state):
    built = _ts(2026, 10, 1)
    payload = _tarball_at("#!/bin/sh\necho soloist 1.2.3\n", int(_ts(2026, 9, 1)))
    hdr = {"Last-Modified": "Thu, 01 Oct 2026 00:00:00 GMT"}
    res = fetch(tmp_path / "soloist", "u", opener=lambda url, timeout=0: _Resp(payload, hdr))
    assert res["error"] is None
    mgr = _manager(tmp_path, state, now=lambda: built + 10 * DAY)
    assert mgr.status()["expires_at"] == built + 90 * DAY   # Header gewinnt vor Archivdatum
    assert mgr.status()["days_left"] == 80


def test_expiry_uses_newest_tar_member_mtime_without_header(tmp_path, state):
    built = _ts(2026, 10, 1)
    payload = _tarball_at("#!/bin/sh\necho soloist 1.2.3\n", int(built))
    fetch(tmp_path / "soloist", "u", opener=lambda url, timeout=0: _Resp(payload, {}))
    mgr = _manager(tmp_path, state, now=lambda: built + 30 * DAY)
    assert mgr.status()["expires_at"] == built + 90 * DAY


def test_expiry_falls_back_to_fetch_time(tmp_path, state):
    now = time.time()
    fetch(tmp_path / "soloist", "u", opener=_opener(_script("1.2.3")))   # Archiv-mtime 0: unbrauchbar
    assert not (tmp_path / "soloist/releases/1.2.3/built_at").exists()
    mgr = _manager(tmp_path, state, now=lambda: now)
    assert abs(mgr.status()["expires_at"] - (now + 90 * DAY)) < 5


def test_implausible_dates_are_ignored(tmp_path, state):
    now = time.time()
    payload = _tarball_at("#!/bin/sh\necho soloist 1.2.3\n", int(now + 400 * DAY))   # Zukunft
    hdr = {"Last-Modified": "Mon, 01 Jan 1990 00:00:00 GMT"}
    fetch(tmp_path / "soloist", "u", opener=lambda url, timeout=0: _Resp(payload, hdr))
    assert not (tmp_path / "soloist/releases/1.2.3/built_at").exists()


def test_failed_first_download_retries_with_backoff(tmp_path, state):
    clock = {"t": 0.0}
    mgr = SoloistManager(tmp_path / "soloist", playing=lambda: False, notify=lambda *a: asyncio.sleep(0),
                         opener=_opener(b"kein archiv"), restart=lambda: None, monotonic=lambda: clock["t"])
    attempts = []
    orig = mgr._download

    async def counting():
        attempts.append(clock["t"])
        return await orig()

    mgr._download = counting

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(mgr.loop(stop, poll=0.005))
        for t in (0, 30, 61, 100, 361, 600, 961, 1500, 1561, 2200):   # 1 min, dann 5, 10, 10 min
            clock["t"] = float(t)
            await asyncio.sleep(0.03)
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(run())
    assert attempts == [0.0, 61.0, 361.0, 961.0, 1561.0, 2200.0]   # erster Versuch, +1, +5, +10, +10, +10 Minuten
    assert mgr.status()["problem"] == "download"


def test_binary_vanishing_triggers_short_retry(tmp_path, state):
    """on_exit mit fehlendem Programm: nach 1 Minute neu laden statt erst nach 6 Stunden."""
    clock = {"t": 0.0}
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = SoloistManager(tmp_path / "soloist", playing=lambda: False, notify=lambda *a: asyncio.sleep(0),
                         opener=_opener(_script("1.2.3")), restart=lambda: None, monotonic=lambda: clock["t"])
    (tmp_path / "soloist/releases/1.0.0/soloist").unlink()   # current zeigt ins Leere

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(mgr.loop(stop, poll=0.005))
        await asyncio.sleep(0.05)
        soloist.EXIT_FILE.write_text("1 1764600000\n")
        for t in (10, 70, 80):
            clock["t"] = float(t)
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(run())
    assert mgr.status()["version"] == "1.2.3"
    assert os.access(tmp_path / "soloist/current", os.X_OK)


def test_restart_uses_absolute_s6_path(monkeypatch):
    calls = []
    monkeypatch.setattr(soloist.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    soloist._restart_service()
    assert calls == [["/command/s6-svc", "-r", "/run/service/svc-soloist"]]


def test_signal_exit_is_not_a_crash(tmp_path, state):
    _install(tmp_path / "soloist", "1.0.0", 1, time.time())
    mgr = _manager(tmp_path, state)
    ts = int(time.time())
    for i in range(5):
        mgr.on_exit(f"256 {ts + i}")
    assert mgr.status()["problem"] is None
    assert mgr.status()["last_exit"]["code"] == 256
    assert state["notes"] == []


def test_activation_resets_shell_counter(tmp_path, state):
    now = time.time()
    base = tmp_path / "soloist"
    _install(base, "1.0.0", 80, now)
    soloist.FAILS_FILE.write_text("3\n")
    mgr = _manager(tmp_path, state, now=lambda: now)
    asyncio.run(mgr.check())
    assert state["restarts"] == [1]
    assert soloist.FAILS_FILE.read_text().strip() == "0"


def test_old_releases_are_pruned_to_current_and_previous(tmp_path, state):
    now = time.time()
    base = tmp_path / "soloist"
    _install(base, "0.9.0", 85, now)
    _install(base, "1.0.0", 80, now)
    (base / "current").unlink()
    soloist._point_current(base, "1.0.0")
    mgr = _manager(tmp_path, state, now=lambda: now)
    asyncio.run(mgr.check())   # wechselt auf 1.2.3
    assert sorted(p.name for p in (base / "releases").iterdir()) == ["1.0.0", "1.2.3"]


def test_dangling_current_after_restore_is_downloaded_again(tmp_path, state):
    base = tmp_path / "soloist"
    _install(base, "1.2.3", 1, time.time())
    shutil.rmtree(base / "releases")   # Sicherung ohne releases/ wiederhergestellt
    mgr = _manager(tmp_path, state)
    assert not mgr._binary_ok()
    asyncio.run(mgr.ensure())
    assert mgr._binary_ok() and mgr.status()["problem"] is None
    assert state["notes"] == []


def test_ensure_and_check_do_not_overlap(tmp_path, state):
    active, peak = [0], [0]
    lock = threading.Lock()
    payload = _script("1.2.3")

    def opener(url, timeout=0):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.1)
        with lock:
            active[0] -= 1
        return io.BytesIO(payload)

    mgr = _manager(tmp_path, state, opener=opener)

    async def run():
        await asyncio.gather(mgr.ensure(), mgr.check(force=True), mgr.check(force=True))

    asyncio.run(run())
    assert peak[0] == 1
