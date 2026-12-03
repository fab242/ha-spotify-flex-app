"""Live-Dynamik nur auf Wunsch der HA-Integration: POST /api/dynamics und das Sende-Gate der App."""
import asyncio

from aiohttp.test_utils import TestClient, TestServer

from flex import groups, hassbridge, server, speakercfg

FRAME = {"track_id": "T1", "valid": True, "frame_ms": 1000, "bass_energy": 184, "energy": 151,
         "onset_strength": 208, "sampled_at_ms": 1}


def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "OPTIONS_FILE", str(tmp_path / "opt.json"))
    monkeypatch.setattr(server, "LATENCY_FILE", tmp_path / "latency.json")
    monkeypatch.setattr(groups, "GROUPS_FILE", str(tmp_path / "groups.json"))
    monkeypatch.setattr(hassbridge, "API_TOKEN_FILE", str(tmp_path / "api_token"))
    monkeypatch.setattr(speakercfg, "SPEAKERS_FILE", str(tmp_path / "speakers.json"))


class FakeLyricSync:
    def beats_for(self, _tid):
        return None

    def dynamics_for(self, tid):
        return dict(FRAME, track_id=tid)


def _app_with_capture():
    app = server.App()
    sent = []

    async def capture(message):
        sent.append(message)

    app.broadcast = capture
    app.lyricsync = FakeLyricSync()
    app.status = {"track": {"uri": "spotify:track:T1"}, "stopped": False, "paused": False}
    return app, sent


def test_dynamics_default_off(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    app, _ = _app_with_capture()
    assert app.dynamics_on is False
    assert app.player_view()["track"]["dynamics"] is None


def test_dynamics_broadcast_only_while_on(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    app, sent = _app_with_capture()
    asyncio.run(app.notify_dynamics(FRAME))
    assert sent == []

    app.dynamics_on = True
    asyncio.run(app.notify_dynamics(FRAME))
    assert sent == [{"type": "dynamics", "data": FRAME}]
    assert app.player_view()["track"]["dynamics"]["track_id"] == "T1"

    app.dynamics_on = False
    asyncio.run(app.notify_dynamics(FRAME))
    assert len(sent) == 1
    assert app.player_view()["track"]["dynamics"] is None


def test_dynamics_route(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)

    async def run():
        web_app = server.build_app()
        # das App-Objekt hinter build_app(): an App.start gebunden
        flex = next(cb.__self__ for cb in web_app.on_startup if isinstance(getattr(cb, "__self__", None), server.App))
        web_app.on_startup.clear()                   # keine Dienste (Soloist, OwnTone …) starten
        web_app.on_cleanup.clear()
        token = (tmp_path / "api_token").read_text()
        auth = {"Authorization": f"Bearer {token}"}
        async with TestClient(TestServer(web_app)) as c:
            r = await c.post("/api/dynamics", json={"on": True}, headers=auth)
            assert r.status == 200 and await r.json() == {"on": True}
            assert flex.dynamics_on is True
            r = await c.post("/api/dynamics", json={"on": False}, headers=auth)
            assert r.status == 200 and await r.json() == {"on": False}
            assert flex.dynamics_on is False

            for bad in ({"on": "yes"}, {"on": 1}, {}):
                r = await c.post("/api/dynamics", json=bad, headers=auth)
                assert r.status == 400, bad
            assert flex.dynamics_on is False

            r = await c.post("/api/dynamics", json={"on": True})
            assert r.status == 401
            assert flex.dynamics_on is False

    asyncio.run(run())
