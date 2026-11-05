"""Offline tests for the bounded D-Bus/Avahi startup readiness gate."""
import os
from pathlib import Path
import socket
import subprocess

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "spotify_flex/rootfs/opt/flex/wait-service-ready"
SERVICES = ROOT / "spotify_flex/rootfs/etc/s6-overlay/s6-rc.d"


def fake_bus(tmp_path, *, failures=0):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    dbus_send = bindir / "dbus-send"
    dbus_send.write_text(
        "#!/bin/sh\n"
        'n=0; [ ! -f "$FLEX_TEST_COUNTER" ] || n=$(cat "$FLEX_TEST_COUNTER")\n'
        'n=$((n + 1)); echo "$n" > "$FLEX_TEST_COUNTER"\n'
        'printf "%s\\n" "$*" >> "$FLEX_TEST_ARGS"\n'
        '[ "$n" -gt "$FLEX_TEST_FAIL_BEFORE" ] && printf "int32 %s\\n" "$FLEX_TEST_STATE"\n'
    )
    dbus_send.chmod(0o755)
    sleep = bindir / "sleep"
    sleep.write_text("#!/bin/sh\nexit 0\n")
    sleep.chmod(0o755)
    env = os.environ.copy()
    env.update(
        PATH=f"{bindir}:" + env.get("PATH", ""),
        FLEX_TEST_COUNTER=str(tmp_path / "counter"),
        FLEX_TEST_ARGS=str(tmp_path / "arguments"),
        FLEX_TEST_FAIL_BEFORE=str(failures),
        FLEX_TEST_STATE="2",
        FLEX_AVAHI_SOCKET=str(tmp_path / "avahi.sock"),
    )
    return env


def gate(mode, count, env):
    return subprocess.run(
        ["/bin/sh", str(GATE), mode, str(count)],
        env=env, capture_output=True, text=True, timeout=5, check=False,
    )


def test_dbus_gate_retries_until_method_call_succeeds(tmp_path):
    env = fake_bus(tmp_path, failures=2)
    result = gate("dbus", 4, env)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "counter").read_text().strip() == "3"
    assert "org.freedesktop.DBus.ListNames" in (tmp_path / "arguments").read_text()
    assert "D-Bus service ready" in result.stdout
    assert "--reply-timeout=500" in (tmp_path / "arguments").read_text()


def test_avahi_gate_requires_socket_and_registered_dbus_service(tmp_path):
    env = fake_bus(tmp_path)
    # A responding fake D-Bus service without an Avahi socket is not ready.
    result = gate("avahi", 2, env)
    assert result.returncode == 1
    assert not (tmp_path / "counter").exists()

    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(env["FLEX_AVAHI_SOCKET"])
        env["FLEX_TEST_FAIL_BEFORE"] = "2"
        result = gate("avahi", 2, env)
        assert result.returncode == 1
        assert (tmp_path / "counter").read_text().strip() == "2"
        (tmp_path / "counter").write_text("0")
        env["FLEX_TEST_FAIL_BEFORE"] = "0"
        result = gate("avahi", 2, env)
        assert result.returncode == 0, result.stderr
    assert "org.freedesktop.Avahi.Server.GetState" in (tmp_path / "arguments").read_text()


def test_avahi_gate_waits_for_running_state(tmp_path):
    env = fake_bus(tmp_path)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(env["FLEX_AVAHI_SOCKET"])
        env["FLEX_TEST_STATE"] = "1"  # REGISTERING is not ready.
        result = gate("avahi", 2, env)
        assert result.returncode == 1
        env["FLEX_TEST_STATE"] = "2"  # RUNNING
        result = gate("avahi", 1, env)
        assert result.returncode == 0, result.stderr


def test_gate_times_out_and_rejects_invalid_arguments(tmp_path):
    env = fake_bus(tmp_path, failures=100)
    result = gate("dbus", 2, env)
    assert result.returncode == 1
    assert "not ready after 2s" in result.stderr
    assert (tmp_path / "counter").read_text().strip() == "2"
    assert gate("dbus", 0, env).returncode == 2
    assert gate("unknown", 1, env).returncode == 2


def test_s6_services_use_bounded_readiness_checks():
    avahi = (SERVICES / "svc-avahi/run").read_text()
    owntone = (SERVICES / "svc-owntone/run").read_text()
    librespot = (SERVICES / "svc-golibrespot/run").read_text()
    assert "/opt/flex/wait-service-ready dbus 30" in avahi
    assert "/opt/flex/wait-service-ready avahi 30" in owntone
    assert "zeroconf_enabled" in librespot
    assert "/opt/flex/wait-service-ready avahi 30" in librespot
    assert "exec /usr/bin/go-librespot" in librespot
