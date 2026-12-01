import asyncio
import json
import os
from pathlib import Path
import subprocess

import pytest

from flex import appopts


def test_validate():
    assert appopts.validate({"device_name": "  Wohn   zimmer ", "sync_offset_ms": "150"}) == {
        "device_name": "Wohn zimmer", "sync_offset_ms": 150}
    for bad in ({"device_name": " "}, {"device_name": 'a"b'}, {"device_name": "x" * 61},
                {"sync_offset_ms": "viel"}, {"sync_offset_ms": True}):
        with pytest.raises(appopts.OptionsError):
            appopts.validate(bad)
    assert appopts.validate({"client_id": "x", "soloist_api_key": "geheim"}) == {}  # hier nicht änderbar
    assert appopts.validate({"bitrate": 160, "normalisation": False}) == {}  # entfallene Optionen werden ignoriert


def test_old_options_ignored():
    """Reste alter Konfigurationen (bitrate, lyrics_aligner_url) stören nicht."""
    old = {"device_name": "Küche", "bitrate": "160", "normalisation": True, "lyrics_aligner_url": "http://x:1"}
    assert appopts.receiver_settings(old) == {"device_name": "Küche"}
    assert appopts.receiver_settings({}) == {"device_name": "Home Flex"}


def test_sync_offset_bounds():
    for bad in (2500, -2001):
        with pytest.raises(appopts.OptionsError):
            appopts.validate({"sync_offset_ms": bad})
    assert appopts.validate({"sync_offset_ms": 150}) == {"sync_offset_ms": 150}
    assert appopts.validate({"sync_offset_ms": -2000}) == {"sync_offset_ms": -2000}


def _patched(tmp_path, monkeypatch):
    monkeypatch.setattr(appopts, "OPTIONS_FILE", str(tmp_path / "options.json"))
    pushed, restarts = [], []

    async def push(_session, options):
        pushed.append(options)

    async def restart():
        restarts.append(1)
        return True

    monkeypatch.setattr(appopts, "push_supervisor", push)
    monkeypatch.setattr(appopts, "restart_receiver", restart)
    return pushed, restarts


def test_apply(tmp_path, monkeypatch):
    pushed, restarts = _patched(tmp_path, monkeypatch)
    current = {"device_name": "Home Flex", "client_id": "", "soloist_api_key": "k", "sync_offset_ms": 0,
               "bitrate": "320", "zeroconf": False}  # alte Reste bleiben nicht im Satz

    # unveränderter Wert: nichts wird geschrieben, Soloist läuft weiter
    new, restarted = asyncio.run(appopts.apply(None, current, {"device_name": "Home Flex", "sync_offset_ms": 0}))
    assert new == current and not restarted and not pushed and not restarts

    new, restarted = asyncio.run(appopts.apply(None, current, {"device_name": "Küche"}))
    assert restarted and restarts == [1]
    expected = {"device_name": "Küche", "client_id": "", "soloist_api_key": "k", "sync_offset_ms": 0}
    assert pushed == [expected]  # ganzer Satz, ohne entfallene Optionen
    assert json.loads((tmp_path / "options.json").read_text()) == expected
    assert new == expected


def test_name_change_restarts_soloist(tmp_path, monkeypatch):
    pushed, restarts = _patched(tmp_path, monkeypatch)
    new, restarted = asyncio.run(appopts.apply(None, {"device_name": "Alt"}, {"device_name": "Neu"}))
    assert restarted is True and restarts == [1] and new["device_name"] == "Neu"


def test_offset_change_needs_no_restart(tmp_path, monkeypatch):
    pushed, restarts = _patched(tmp_path, monkeypatch)
    new, restarted = asyncio.run(appopts.apply(None, {"device_name": "Alt", "sync_offset_ms": 0},
                                               {"sync_offset_ms": 150}))
    assert restarted is False and not restarts and new["sync_offset_ms"] == 150 and len(pushed) == 1


def test_state_has_soloist_block(monkeypatch):
    """/api/state: Soloist-Block und receiver.paired, aber nie der API-Schlüssel."""
    from types import SimpleNamespace
    from flex import server

    flex = server.App.__new__(server.App)
    flex.options = {"device_name": "Home Flex", "soloist_api_key": "GEHEIMER-SCHLUESSEL"}
    flex.status = None
    flex.integration = "disabled"
    flex.announcer = None
    flex.receiver = SimpleNamespace(connected=True, logged_in=False)
    flex.auth = SimpleNamespace(configured=True, connected=False)
    flex.soloist = SimpleNamespace(status=lambda: {"version": "1.2.3", "expires_at": 1.0, "days_left": 42,
                                                   "update_ready": False, "last_exit": None, "problem": None})
    flex.groups = SimpleNamespace(all=lambda: [])

    async def refresh():
        return None

    async def speakers():
        return []

    flex.refresh_status, flex.speakers = refresh, speakers
    st = asyncio.run(flex.state())
    assert st["soloist"]["version"] == "1.2.3" and st["soloist"]["days_left"] == 42
    assert st["soloist"]["problem"] is None
    assert st["receiver"] == {"running": True, "logged_in": False, "paired": False}
    assert "soloist_api_key" not in json.dumps(st) and "GEHEIMER" not in json.dumps(st)


def test_apply_refused_by_supervisor(tmp_path, monkeypatch):
    monkeypatch.setattr(appopts, "OPTIONS_FILE", str(tmp_path / "options.json"))

    async def push(_session, _options):
        raise appopts.OptionsError("abgelehnt")

    monkeypatch.setattr(appopts, "push_supervisor", push)
    with pytest.raises(appopts.OptionsError):
        asyncio.run(appopts.apply(None, {"device_name": "A"}, {"device_name": "B"}))
    assert not (tmp_path / "options.json").exists()  # nothing changed locally


def test_restart_receiver_restarts_soloist_service(monkeypatch):
    calls = []

    class Proc:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        calls.append(args)
        return Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    assert asyncio.run(appopts.restart_receiver()) is True
    assert calls == [("/command/s6-svc", "-r", "/run/service/svc-soloist")]
