"""svc-soloist/run und finish mit echtem bash gegen ein Temp-Verzeichnis (Zähler, Wartezeiten, nokey)."""
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

S6 = Path(__file__).parent.parent / "spotify_flex/rootfs/etc/s6-overlay/s6-rc.d/svc-soloist"


@pytest.fixture
def env(tmp_path):
    """STATE_DIR/BIN umgeleitet, `sleep` als Stub (protokolliert nur), Soloist-Stub schreibt seine Argumente."""
    state = tmp_path / "state"
    state.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    sleeplog = tmp_path / "sleep.log"
    fake_sleep = bindir / "sleep"
    fake_sleep.write_text(f'#!/bin/sh\necho "$@" >> "{sleeplog}"\n')
    soloist = tmp_path / "soloist"
    started = tmp_path / "started.log"
    soloist.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{started}"\n')
    for f in (fake_sleep, soloist):
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
    volume = tmp_path / "flex_volume"   # zunächst nicht vorhanden
    e = dict(os.environ, FLEX_STATE_DIR=str(state), SOLOIST_BIN=str(soloist), FLEX_VOLUME_FILE=str(volume),
             PATH=f"{bindir}:{os.environ['PATH']}")
    return {"env": e, "state": state, "sleeplog": sleeplog, "started": started, "soloist": soloist,
            "volume": volume}


def finish(env, code, start_age=None):
    state = env["state"]
    if start_age is not None:
        (state / "soloist.start").write_text(f"{int(time.time()) - start_age}\n")
    subprocess.run(["bash", str(S6 / "finish"), str(code)], env=env["env"], check=True, timeout=10)


def fails(env):
    return int((env["state"] / "soloist.fails").read_text())


def run(env, key="testkey", name="Home Flex", fails_value=None):
    """`run` mit Optionsdatei im Temp-Verzeichnis ausführen (key=None: Datei fehlt)."""
    if fails_value is not None:
        (env["state"] / "soloist.fails").write_text(f"{fails_value}\n")
    options = env["state"].parent / "options.json"
    options.unlink(missing_ok=True)
    if key is not None:
        options.write_text(json.dumps({"soloist_api_key": key, "device_name": name} if name is not None
                                      else {"soloist_api_key": key}))
    e = dict(env["env"], FLEX_OPTIONS_FILE=str(options))
    return subprocess.run(["bash", str(S6 / "run")], env=e, capture_output=True, text=True, timeout=10)


def sleeps(env):
    p = env["sleeplog"]
    return p.read_text().split() if p.exists() else []


def test_fast_failures_count_up(env):
    for expected in (1, 2, 3):
        finish(env, 1, start_age=3)
        assert fails(env) == expected
    assert (env["state"] / "soloist.exit").read_text().split()[0] == "1"
    assert not (env["state"] / "soloist.start").exists()


def test_stable_run_resets_counter(env):
    finish(env, 1, start_age=3)
    finish(env, 1, start_age=3)
    assert fails(env) == 2
    finish(env, 1, start_age=120)
    assert fails(env) == 0


def test_signal_exit_is_not_a_crash(env):
    finish(env, 1, start_age=3)
    assert fails(env) == 1
    finish(env, 256, start_age=3)   # s6-svc -r (Neustart nach Update) beendet per Signal
    assert fails(env) == 1
    assert (env["state"] / "soloist.exit").read_text().split()[0] == "256"
    assert not (env["state"] / "soloist.start").exists()


def test_finish_without_start_marker_leaves_counter(env):
    finish(env, 1)
    assert not (env["state"] / "soloist.fails").exists()
    assert (env["state"] / "soloist.exit").exists()


@pytest.mark.parametrize("count,delay", [(0, None), (1, "5"), (2, "30"), (3, "60"), (9, "60")])
def test_run_delay_by_failure_count(env, count, delay):
    res = run(env, fails_value=count)
    assert res.returncode == 0, res.stderr
    assert sleeps(env) == ([delay] if delay else [])
    assert env["started"].read_text().splitlines() == ["-n", "Home Flex", "-k", "testkey", "-i", "50", "-D",
                                                  "/data/soloist/state", "-C", "/data/soloist/cache", "-z", "512",
                                                  "-w", "127.0.0.1:8771", "-d", "flex_pipe"]
    assert (env["state"] / "soloist.start").read_text().strip().isdigit()


def test_run_with_garbage_counter_starts_without_delay(env):
    res = run(env, fails_value="abc")
    assert res.returncode == 0 and sleeps(env) == []


def test_run_without_key_writes_nokey_and_idles(env):
    res = run(env, key="")
    assert res.returncode == 0
    assert (env["state"] / "soloist.exit").read_text().strip() == "nokey"
    assert sleeps(env) == ["infinity"]
    assert not env["started"].exists()
    assert "testkey" not in res.stdout + res.stderr


def test_run_with_null_key_is_nokey(env):
    run(env, key="null")
    assert (env["state"] / "soloist.exit").read_text().strip() == "nokey"


def test_run_without_binary_waits_and_does_not_count(env):
    env["soloist"].unlink()
    res = run(env)
    assert res.returncode == 1
    assert sleeps(env) == ["10"]
    assert not (env["state"] / "soloist.start").exists()
    finish(env, 1)   # kein Startvermerk: finish zählt nicht
    assert not (env["state"] / "soloist.fails").exists()


def test_key_never_printed(env):
    res = run(env, key="geheim-xyz", fails_value=1)
    assert "geheim-xyz" not in res.stdout + res.stderr + "".join(sleeps(env))


def test_run_without_options_file_is_nokey(env):
    res = run(env, key=None)
    assert res.returncode == 0
    assert (env["state"] / "soloist.exit").read_text().strip() == "nokey"
    assert not env["started"].exists()


def test_run_default_device_name_without_value(env):
    res = run(env, name=None)
    assert res.returncode == 0
    assert env["started"].read_text().splitlines()[:2] == ["-n", "Home Flex"]


def test_run_does_not_need_bashio():
    text = (S6 / "run").read_text()
    assert "bashio" not in text and text.startswith("#!/command/with-contenv bash\n")


def test_run_verbose_option_adds_v(env):
    options = env["state"].parent / "options.json"
    options.write_text(json.dumps({"soloist_api_key": "testkey", "device_name": "Home Flex",
                                   "soloist_verbose": True}))
    e = dict(env["env"], FLEX_OPTIONS_FILE=str(options))
    res = subprocess.run(["bash", str(S6 / "run")], env=e, capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, res.stderr
    args = env["started"].read_text().splitlines()
    assert args[-1] == "-v" and args[:4] == ["-n", "Home Flex", "-k", "testkey"]
    assert "testkey" not in res.stdout + res.stderr


def test_run_filters_soloist_mdns_flood(env):
    env["soloist"].write_text('#!/bin/sh\necho "Record [x._daap._tcp.local IN TXT \\"a=b\\" ; ttl=4500] not fitting in lega"\n'
                              'echo "08:41:47 I [f:248] became active device"\n')
    options = env["state"].parent / "options.json"
    options.write_text(json.dumps({"soloist_api_key": "testkey", "device_name": "Home Flex"}))
    e = dict(env["env"], FLEX_OPTIONS_FILE=str(options))
    res = subprocess.run(["bash", str(S6 / "run")], env=e, capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, res.stderr
    assert "became active device" in res.stdout
    assert "not fitting" not in res.stdout + res.stderr


def started_volume(env):
    args = env["started"].read_text().splitlines()
    return args[args.index("-i") + 1]


@pytest.mark.parametrize("content,expected", [
    ("62\n", "62"), ("0", "0"), ("100\n", "100"), ("007\n", "7"),     # gespeicherte Lautstärke
    (None, "50"), ("", "50"), ("101\n", "50"), ("-5\n", "50"),      # fehlt oder ungültig: 50
    ("abc\n", "50"), ("99999999999\n", "50"), ("4.5\n", "50"),
    ("000000062\n", "50"), ("0000000000100\n", "50"),   # mehr als 3 Ziffern: ungültig (wie read_saved_volume)
])
def test_run_initial_volume_from_saved_owntone_volume(env, content, expected):
    if content is not None:
        env["volume"].write_text(content)
    res = run(env)
    assert res.returncode == 0, res.stderr
    assert started_volume(env) == expected
