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

    def __init__(self, root_down=False):
        self.root_down = root_down
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        if url.endswith("/") and self.root_down:
            raise asyncio.TimeoutError()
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


def test_play_sends_command_when_receiver_ready():
    session = _Session(root_down=False)
    lib = receiver.Librespot(session)
    asyncio.run(lib.play(TRACK))
    assert session.calls[0] == ("GET", receiver.LIBRESPOT_URL + "/")
    assert session.calls[-1] == ("POST", receiver.LIBRESPOT_URL + "/player/play")
