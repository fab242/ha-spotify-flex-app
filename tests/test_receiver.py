"""Vorab-Check von Librespot.play(): nicht erreichbarer Receiver meldet sofort verständlich."""
import asyncio

import pytest

from flex import receiver
from flex.api import SpotifyError

TRACK = "spotify:track:4uLU6hMCjMI75M1A2tKUQC"


class _Resp:
    def __init__(self, status=200, text="{}"):
        self.status = status
        self._text = text

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    """Fake aiohttp-Session. root_down simuliert einen nicht antwortenden go-librespot."""

    def __init__(self, root_down=False, play=None):
        self.root_down = root_down
        self.play = play  # optionaler Fehler-Modus für /player/play: "timeout" oder "spclient"
        self.calls = []
        self.timeouts = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        if "timeout" in kwargs:
            self.timeouts.append((url, kwargs["timeout"].total))
        if url.endswith("/") and self.root_down:
            raise asyncio.TimeoutError()
        if url.endswith("/player/play"):
            if self.play == "timeout":
                raise asyncio.TimeoutError()
            if self.play == "spclient":
                return _Resp(500, '{"error":"failed resolving context: spclient request failed: context deadline exceeded"}')
        return _Resp()


def test_play_fails_fast_when_receiver_silent():
    session = _Session(root_down=True)
    lib = receiver.Librespot(session)
    with pytest.raises(SpotifyError) as exc:
        asyncio.run(lib.play(TRACK))
    msg = str(exc.value)
    assert "Spotify Connect antwortet nicht" in msg
    assert "Empfänger" not in msg and "TimeoutError" not in msg
    # Es wurde kein Play-Befehl gesendet, nur der Vorab-Check
    assert ("POST", receiver.LIBRESPOT_URL + "/player/play") not in session.calls


def test_play_uses_play_timeout_below_ha_limit():
    session = _Session()
    asyncio.run(receiver.Librespot(session).play(TRACK))
    play_timeouts = [t for url, t in session.timeouts if url.endswith("/player/play")]
    assert play_timeouts == [receiver.PLAY_TIMEOUT]
    assert receiver.PLAY_TIMEOUT < 20  # HA-Client-Limit für /api/play


def test_play_spclient_error_gets_clear_message():
    lib = receiver.Librespot(_Session(play="spclient"))
    with pytest.raises(SpotifyError) as exc:
        asyncio.run(lib.play(TRACK))
    assert "Kontext nicht geladen" in str(exc.value)
    assert "context deadline exceeded" not in str(exc.value)


def test_play_timeout_gets_clear_message():
    lib = receiver.Librespot(_Session(play="timeout"))
    with pytest.raises(SpotifyError) as exc:
        asyncio.run(lib.play(TRACK))
    assert "antwortet nicht rechtzeitig" in str(exc.value)
    assert "TimeoutError" not in str(exc.value)


def test_play_sends_command_when_receiver_ready():
    session = _Session(root_down=False)
    lib = receiver.Librespot(session)
    asyncio.run(lib.play(TRACK))
    assert session.calls[0] == ("GET", receiver.LIBRESPOT_URL + "/")
    assert session.calls[-1] == ("POST", receiver.LIBRESPOT_URL + "/player/play")
