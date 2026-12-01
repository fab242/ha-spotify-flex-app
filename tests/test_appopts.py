import asyncio
import json
import os
from pathlib import Path
import subprocess

import pytest

from flex import appopts


def test_validate():
    assert appopts.validate({"device_name": "  Wohn   zimmer ", "bitrate": "160", "normalisation": False}) == {
        "device_name": "Wohn zimmer", "bitrate": 160, "normalisation": False}
    for bad in ({"device_name": " "}, {"device_name": 'a"b'}, {"device_name": "x" * 61},
                {"bitrate": 128}, {"bitrate": "viel"}, {"normalisation": "ja"}):
        with pytest.raises(appopts.OptionsError):
            appopts.validate(bad)
    assert appopts.validate({"zeroconf": True, "client_id": "x"}) == {}  # not editable here


def test_apply(tmp_path, monkeypatch):
    opts = tmp_path / "options.json"
    monkeypatch.setattr(appopts, "OPTIONS_FILE", str(opts))
    pushed, restarts = [], []

    async def push(_session, options):
        pushed.append(options)

    async def restart():
        restarts.append(1)
        return True

    monkeypatch.setattr(appopts, "push_supervisor", push)
    monkeypatch.setattr(appopts, "restart_receiver", restart)
    current = {"device_name": "Home Flex", "bitrate": "320", "normalisation": True, "zeroconf": False,
               "client_id": "", "log_level": "info", "ha_integration": True}

    # unchanged value: nothing is written, receiver keeps running
    new, restarted = asyncio.run(appopts.apply(None, current, {"bitrate": 320}))
    assert appopts.receiver_settings(current)["bitrate"] == 320
    assert new == current and not restarted and not pushed and not restarts

    new, restarted = asyncio.run(appopts.apply(None, current, {"bitrate": 160, "device_name": "Küche"}))
    assert restarted and restarts == [1]
    assert pushed == [{**current, "bitrate": "160", "device_name": "Küche"}]  # full option set
    assert json.loads(opts.read_text())["device_name"] == "Küche"
    assert new["zeroconf"] is False and new["ha_integration"] is True


def test_apply_refused_by_supervisor(tmp_path, monkeypatch):
    monkeypatch.setattr(appopts, "OPTIONS_FILE", str(tmp_path / "options.json"))

    async def push(_session, _options):
        raise appopts.OptionsError("abgelehnt")

    monkeypatch.setattr(appopts, "push_supervisor", push)
    with pytest.raises(appopts.OptionsError):
        asyncio.run(appopts.apply(None, {"bitrate": 320}, {"bitrate": 96}))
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
