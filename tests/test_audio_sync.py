"""Audible-position sync: metadata pipe framing and latency measurement."""
import asyncio
import base64
import re
import time

from flex import server
from flex.clock import Clock
from flex.receiver import MetaPipe


def test_progress_item_is_shairport_xml():
    raw = MetaPipe.progress_item(61234, 300000).decode()
    assert "<type>73736e63</type>" in raw and "<code>70726772</code>" in raw  # ssnc / prgr
    data = base64.b64decode(re.search(r'base64">\n(.*)</data>', raw).group(1))
    start, pos, end = (int(x) for x in data.rstrip(b"\0").split(b"/"))
    assert abs((pos - start) * 1000 // 44100 - 61234) <= 1
    assert (end - start) * 1000 // 44100 == 300000


class FakeReceiver:
    def __init__(self, pos):
        self.pos = pos

    async def status(self):
        return {"stopped": False, "paused": False,
                "track": {"uri": "spotify:track:A", "position": self.pos, "duration": 300000}}

    def last_position(self):
        return ("spotify:track:A", self.pos, time.time_ns() // 1_000_000, 1.0)


class FakeOwnTone:
    def __init__(self, prog):
        self.prog = prog

    async def player(self):
        return {"state": "play", "item_progress_ms": self.prog}


class FakeMeta:
    def __init__(self):
        self.sent = []

    def send(self, payload):
        self.sent.append(payload)
        return True


def test_latency_measured_and_applied(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "LATENCY_FILE", tmp_path / "lat.json")
    app = server.App.__new__(server.App)
    app.status, app.status_at = None, 0.0
    app.sync_track, app.sync_since = None, 0.0
    app.latency = server.deque(maxlen=15)
    app.meta = FakeMeta()
    app.sockets = set()
    app.clock = Clock(app.latency_ms, lambda: 0)
    app.receiver = FakeReceiver(60000)
    app.owntone = FakeOwnTone(55000)

    asyncio.run(app.audio_sync())
    assert app.meta.sent, "position must be sent to OwnTone"
    assert not app.latency, "no measurement before our marks are audible"

    app.sync_since = time.time() - 20
    for _ in range(5):
        asyncio.run(app.audio_sync())
    assert 4990 <= app.latency_ms() <= 5100
    asyncio.run(app.tick_clock())
    app.clock.update("spotify:track:A", 60000, time.time_ns() // 1_000_000, 1.0)
    assert 54900 <= app.clock.now_heard_ms() <= 55010
    app.clock.update("spotify:track:B", 1000, time.time_ns() // 1_000_000, 1.0)
    assert app.clock.now_heard_ms() < 0  # right after a track change: old track still audible
    assert (tmp_path / "lat.json").exists()

    # stale progress of the previous track (larger than the new position) is ignored
    app.owntone = FakeOwnTone(250000)
    before = list(app.latency)
    asyncio.run(app.audio_sync())
    assert list(app.latency) == before


def test_artist_albums_use_max_10():
    from flex.api import SpotifyClient

    seen = {}

    class C(SpotifyClient):
        def __init__(self):
            pass

        async def request(self, method, path, params=None, **kw):
            seen.update(path=path, params=params)
            return {"items": [], "total": 0, "next": None}

    asyncio.run(C().artist_albums("3DtegdVfSLGImx6c8qvgsK"))
    assert seen["path"].endswith("/albums") and seen["params"]["limit"] == 10


def test_new_anchor_is_broadcast_over_ws():
    app = server.App.__new__(server.App)
    app.clock = Clock(lambda: 0.0, lambda: 0)
    app.receiver = FakeReceiver(5000)
    sent = []

    async def broadcast(msg):
        sent.append(msg)

    app.broadcast = broadcast
    asyncio.run(app.tick_clock())
    asyncio.run(app.tick_clock())  # unverändert: kein zweiter Anker
    assert [m["type"] for m in sent] == ["anchor"]
    assert sent[0]["data"]["track_uri"] == "spotify:track:A" and sent[0]["data"]["playing"] is True
