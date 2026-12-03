"""Smoke test of the app backend against fake Soloist / OwnTone services."""
import asyncio
import json
import time

from pathlib import Path

import aiohttp
import pytest
from aiohttp import web


from flex import const, groups, hassbridge, oauth, server, speakercfg  # noqa: E402

CALLS = []
STATE = {"outputs": [{"id": "111", "name": "HomePod Links", "type": "AirPlay", "selected": False, "volume": 40,
                      "needs_auth_key": False, "requires_auth": False, "has_password": False},
                     {"id": "222", "name": "Badezimmer", "type": "AirPlay 2", "selected": False, "volume": 50},
                     {"id": "100", "name": "fifo", "type": "fifo", "selected": False}]}


async def fake_soloist():
    """Fake-Soloist: WebSocket auf 8771, merkt sich Befehle in CALLS und quittiert sie."""
    app = web.Application()

    async def ws_handler(r):
        ws = web.WebSocketResponse()
        await ws.prepare(r)
        await ws.send_json({"type": "auth_state", "logged_in": True, "is_active": True, "device_name": "Home Flex"})
        await ws.send_json({"type": "playback_state", "status": "playing", "volume": 60, "is_active": True,
                            "options": {"shuffle": False, "repeat": "off"},
                            "position": {"position_ms": 1000, "timestamp_ms": int(time.time() * 1000), "speed": 1.0},
                            "item": {"uri": "spotify:track:T1", "entity_type": "track", "decorations": {
                                "identity": {"name": "Closer"},
                                "creators": [{"entity": {"decorations": {"identity": {"name": "Nine Inch Nails"}}}}],
                                "parent": {"entity": {"decorations": {"identity": {"name": "The Downward Spiral"}}}},
                                "visual_identity": {"cover": [{"url": "https://i/x.jpg", "size": 640}]},
                                "playback": {"duration_ms": 373306}}}})
        async for raw in ws:
            if raw.type == aiohttp.WSMsgType.TEXT:
                cmd = json.loads(raw.data)
                CALLS.append((cmd["command"], {k: v for k, v in cmd.items() if k not in ("type", "command")}))
                await ws.send_json({"type": "command_result", "command": cmd["command"]})
        return ws

    app.router.add_get("/", ws_handler)
    return app


async def fake_owntone():
    app = web.Application()

    async def outputs(_r):
        return web.json_response({"outputs": STATE["outputs"]})

    async def put_output(r):
        data = await r.json()
        for o in STATE["outputs"]:
            if o["id"] == r.match_info["oid"]:
                o.update({k: v for k, v in data.items() if k in ("selected", "volume")})
        return web.Response(status=204)

    async def set_outputs(r):
        ids = (await r.json())["outputs"]
        for o in STATE["outputs"]:
            o["selected"] = o["id"] in ids
        return web.Response(status=204)

    async def master_volume(r):
        CALLS.append(("owntone_volume", int(r.query["volume"])))
        return web.Response(status=204)

    async def player(_r):
        return web.json_response({"state": "pause", "volume": 35})

    app.router.add_get("/api/player", player)
    app.router.add_put("/api/player/volume", master_volume)
    app.router.add_get("/api/outputs", outputs)
    app.router.add_put("/api/outputs/set", set_outputs)
    app.router.add_put("/api/outputs/{oid}", put_output)
    return app


async def _idle_loop(_self, stop):
    await stop.wait()


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_backend_flow(tmp_path, monkeypatch):
    async def run():
        monkeypatch.setattr(const, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(oauth, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(server, "OPTIONS_FILE", str(tmp_path / "opt.json"))
        monkeypatch.setattr(groups, "GROUPS_FILE", str(tmp_path / "groups.json"))
        monkeypatch.setattr(hassbridge, "API_TOKEN_FILE", str(tmp_path / "api_token"))
        monkeypatch.setattr(speakercfg, "SPEAKERS_FILE", str(tmp_path / "speakers.json"))
        (tmp_path / "opt.json").write_text(json.dumps({"client_id": "abc123", "device_name": "Home Flex"}))
        monkeypatch.setattr(server.SoloistManager, "loop", _idle_loop)  # kein Soloist-Download im Test
        monkeypatch.setattr(hassbridge, "install_integration", lambda: "current")
        runners = []
        for factory, port in ((fake_soloist, 8771), (fake_owntone, 3689)):
            runner = web.AppRunner(await factory())
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            runners.append(runner)
        app = server.build_app()
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 8099).start()
        base = "http://127.0.0.1:8099/"
        try:
            async with aiohttp.ClientSession() as anon:
                async with anon.get(base + "api/state") as r:
                    assert r.status == 401  # localhost (= HA core) needs the API token
                async with anon.get(base + "announce-media/" + "0" * 32 + ".mp3") as r:
                    assert r.status == 404  # vorbereitete Durchsagen: ohne Token, aber nur vorhandene Dateien
                async with anon.get(base + "announce-media/../api/state") as r:
                    assert r.status in (401, 404)
            token = (tmp_path / "api_token").read_text()
            async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as s:
                async with s.get(base) as r:
                    html = await r.text()
                    assert r.status == 200 and "Spotify Flex" in html
                    assert f"static/app.js?v={const.VERSION}" in html and f"static/style.css?v={const.VERSION}" in html
                async with s.get(base + "static/../flex/server.py") as r:
                    assert r.status == 404
                async with s.get(base + "static/app.js") as r:
                    assert r.status == 200
                for _ in range(50):  # die WebSocket-Verbindung zu Soloist baut sich asynchron auf
                    async with s.get(base + "api/state") as r:
                        st = await r.json()
                    if st["receiver"]["logged_in"] and st["player"]["track"]:
                        break
                    await asyncio.sleep(0.1)
                assert st["receiver"] == {"running": True, "logged_in": True, "paired": True}
                assert st["receiver_diagnostics"] == {
                    "local_api_reachable": True,
                    "status_available": True,
                    "login_state": "authenticated",
                    "dealer_connection": "unverified",
                }
                assert st["web"] == {"configured": True, "connected": False, "redirect_uri": "http://127.0.0.1:8765/callback"}
                assert st["player"]["track"]["name"] == "Closer" and st["player"]["playing"] is True
                assert [o["name"] for o in st["speakers"]] == ["Badezimmer", "HomePod Links"]  # fifo hidden
                assert st["groups"] == [] and st["active_group"] is None
                # groups: create from two speakers, activate, detect, then switch all off
                async with s.post(base + "api/groups", json={"name": "Überall", "speakers": ["111", "222"]}) as r:
                    res = await r.json()
                gid = res["group"]["id"]
                async with s.post(base + "api/groups", json={"name": "überall", "speakers": ["111"]}) as r:
                    assert r.status == 409
                async with s.post(base + f"api/groups/{gid}/activate", json={}) as r:
                    res = await r.json()
                assert {o["id"] for o in res["speakers"] if o["selected"]} == {"111", "222"}
                assert res["active_group"] == gid
                async with s.post(base + "api/speakers", json={"speakers": ["222"]}) as r:
                    res = await r.json()
                assert [o["id"] for o in res["speakers"] if o["selected"]] == ["222"] and res["active_group"] is None
                async with s.put(base + f"api/groups/{gid}", json={"name": "Bad"}) as r:
                    assert (await r.json())["groups"][0]["name"] == "Bad"
                async with s.delete(base + f"api/groups/{gid}") as r:
                    assert (await r.json())["groups"] == []
                # speaker settings: rename, cap volume, start volume, hide
                async with s.put(base + "api/config/speakers/111",
                                 json={"alias": "Wohnzimmer links", "max_volume": 60, "start_volume": 70}) as r:
                    res = await r.json()
                cfg = next(x for x in res["all"] if x["id"] == "111")
                assert cfg["name"] == "Wohnzimmer links" and cfg["device_name"] == "HomePod Links"
                assert cfg["max_volume"] == 60 and cfg["start_volume"] == 60  # start never above max
                async with s.post(base + "api/speakers/111", json={"volume": 95}) as r:
                    assert r.status == 200
                assert next(o for o in STATE["outputs"] if o["id"] == "111")["volume"] == 60
                async with s.post(base + "api/speakers", json={"speakers": []}) as r:
                    pass
                async with s.post(base + "api/speakers", json={"speakers": ["111"]}) as r:
                    pass
                assert next(o for o in STATE["outputs"] if o["id"] == "111")["volume"] == 60
                async with s.put(base + "api/config/speakers/222", json={"hidden": True}) as r:
                    assert r.status == 200
                async with s.get(base + "api/state") as r:
                    assert [o["name"] for o in (await r.json())["speakers"]] == ["Wohnzimmer links"]
                async with s.get(base + "api/config/speakers") as r:
                    assert {o["id"] for o in (await r.json())["speakers"]} == {"111", "222"}
                async with s.put(base + "api/config/speakers/999", json={"hidden": True}) as r:
                    assert r.status == 404
                async with s.put(base + "api/config/speakers/222", json={"hidden": False}) as r:
                    assert r.status == 200
                async with s.get(base + "api/ha/token") as r:
                    assert r.status == 403  # token only visible through ingress
                async with s.get(base + "api/debug/soloist") as r:
                    assert r.status == 403  # raw Soloist frames only through ingress
                async with s.post(base + "api/speakers", json={"speakers": []}) as r:
                    assert r.status == 200
                async with s.post(base + "api/web/authorize") as r:
                    url = (await r.json())["url"]
                assert "code_challenge_method=S256" in url and "client_id=abc123" in url
                async with s.post(base + "api/speakers/111", json={"selected": True, "volume": 55}) as r:
                    spk = next(o for o in (await r.json())["speakers"] if o["id"] == "111")
                assert spk["selected"] is True and spk["volume"] == 55
                async with s.post(base + "api/play", json={"uri": "spotify:track:T2"}) as r:
                    res = await r.json()
                assert res["warning"] is None
                assert ("play", {"uri": "spotify:track:T2"}) in CALLS
                # Playlist/Podcast mit Startposition laufen über die Web API: ohne Bibliotheks-Login klare Meldung
                async with s.post(base + "api/play", json={"uri": "spotify:track:T2", "context_uri": "spotify:playlist:P1"}) as r:
                    assert r.status == 409 and "Bibliothek" in (await r.json())["error"]
                async with s.post(base + "api/play", json={"uri": "spotify:episode:E1", "context_uri": "spotify:show:S1", "position_ms": 754000}) as r:
                    assert r.status == 409
                async with s.post(base + "api/player/volume", json={"percent": 30}) as r:
                    assert r.status == 200
                assert ("owntone_volume", 30) in CALLS
                async with s.post(base + "api/player/repeat", json={"mode": "track"}) as r:
                    assert r.status == 200
                assert ("set_repeat_track", {"enabled": True}) in CALLS
                async with s.post(base + "api/receiver/logout") as r:
                    assert r.status == 404  # Geräte-Code-Anmeldung gibt es nicht mehr
                async with s.post(base + "api/play", json={"uri": "javascript:alert(1)"}) as r:
                    assert r.status == 400
                async with s.get(base + "api/browse?node=playlists") as r:
                    assert r.status == 401 and "nicht verbunden" in (await r.json())["error"]
                async with s.ws_connect(base + "ws?token=" + token) as ws:
                    msg = await ws.receive_json(timeout=5)
                    assert msg["type"] == "status"
        finally:
            await runner.cleanup()
            for rn in runners:
                await rn.cleanup()

    asyncio.run(run())


def test_device_id_endpoints_use_own_device(tmp_path, monkeypatch):
    """lyrics/play_pending, devices und devices/transfer finden das eigene Gerät über die Web-API-Liste."""
    from flex import api as api_mod, lyricsync

    async def run():
        monkeypatch.setattr(const, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(oauth, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(server, "OPTIONS_FILE", str(tmp_path / "opt.json"))
        monkeypatch.setattr(groups, "GROUPS_FILE", str(tmp_path / "groups.json"))
        monkeypatch.setattr(hassbridge, "API_TOKEN_FILE", str(tmp_path / "api_token"))
        monkeypatch.setattr(speakercfg, "SPEAKERS_FILE", str(tmp_path / "speakers.json"))
        monkeypatch.setattr(hassbridge, "install_integration", lambda: "current")
        monkeypatch.setattr(server.SoloistManager, "loop", _idle_loop)
        monkeypatch.setattr(oauth.WebAuth, "connected", property(lambda _self: True))
        sent = {"transfer": [], "play": []}

        async def devices(_self):
            return [{"id": "other", "name": "Küche"}, {"id": "dev-1", "name": "Home Flex"}]

        async def transfer(_self, device_id, play=False):
            sent["transfer"].append((device_id, play))

        async def play(_self, device_id=None, **kwargs):
            sent["play"].append((device_id, kwargs))

        async def playlist_items(_self, cid, offset=0):
            return {"items": [{"type": "track", "playable": True, "uri": "spotify:track:T9"}], "next_offset": None}

        async def pending(_self, uris):
            return {"available": True, "pending": list(uris), "exact": 0}

        monkeypatch.setattr(api_mod.SpotifyClient, "devices", devices)
        monkeypatch.setattr(api_mod.SpotifyClient, "transfer", transfer)
        monkeypatch.setattr(api_mod.SpotifyClient, "play", play)
        monkeypatch.setattr(api_mod.SpotifyClient, "playlist_items", playlist_items)
        monkeypatch.setattr(lyricsync.LyricSync, "pending", pending)
        (tmp_path / "opt.json").write_text(json.dumps({"client_id": "abc123", "device_name": "Home Flex"}))
        runners = []
        for factory, port in ((fake_soloist, 8771), (fake_owntone, 3689)):
            runner = web.AppRunner(await factory())
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            runners.append(runner)
        runner = web.AppRunner(server.build_app())
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 8099).start()
        base = "http://127.0.0.1:8099/"
        try:
            token = (tmp_path / "api_token").read_text()
            async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as s:
                for _ in range(50):
                    async with s.get(base + "api/state") as r:
                        st = await r.json()
                    if st["receiver"]["logged_in"]:
                        break
                    await asyncio.sleep(0.1)
                async with s.get(base + "api/devices") as r:
                    assert (await r.json())["self"] == "dev-1"
                async with s.post(base + "api/devices/transfer", json={}) as r:
                    assert r.status == 200
                assert sent["transfer"] == [("dev-1", True)]
                async with s.post(base + "api/lyrics/play_pending",
                                  json={"context_uri": "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"}) as r:
                    res = await r.json()
                assert r.status == 200 and res["started"] is True
                assert sent["play"] == [("dev-1", {"uris": ["spotify:track:T9"]})]
                async with s.get(base + "api/state") as r:
                    assert (await r.json())["player"]["device_id"] == "dev-1"
        finally:
            await runner.cleanup()
            for rn in runners:
                await rn.cleanup()

    asyncio.run(run())


def test_soloist_check_endpoint(tmp_path, monkeypatch):
    """„Jetzt prüfen“: während der Wiedergabe 409 mit Hinweis, sonst erzwungene Prüfung und Status."""
    async def run():
        monkeypatch.setattr(const, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(oauth, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(server, "OPTIONS_FILE", str(tmp_path / "opt.json"))
        monkeypatch.setattr(groups, "GROUPS_FILE", str(tmp_path / "groups.json"))
        monkeypatch.setattr(hassbridge, "API_TOKEN_FILE", str(tmp_path / "api_token"))
        monkeypatch.setattr(speakercfg, "SPEAKERS_FILE", str(tmp_path / "speakers.json"))
        (tmp_path / "opt.json").write_text(json.dumps({"device_name": "Home Flex"}))
        monkeypatch.setattr(server.SoloistManager, "loop", _idle_loop)
        monkeypatch.setattr(hassbridge, "install_integration", lambda: "current")
        forced = []

        async def check(_self, force=False):
            forced.append(force)
            return {}

        monkeypatch.setattr(server.SoloistManager, "check", check)
        playing = {"value": True}
        monkeypatch.setattr(server.App, "is_playing", lambda _self: playing["value"])
        runners = []
        for factory, port in ((fake_soloist, 8771), (fake_owntone, 3689)):
            runner = web.AppRunner(await factory())
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            runners.append(runner)
        runner = web.AppRunner(server.build_app())
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 8099).start()
        base = "http://127.0.0.1:8099/"
        try:
            async with aiohttp.ClientSession() as anon:
                async with anon.post(base + "api/soloist/check") as r:
                    assert r.status == 401  # gleiche Schutzschicht wie alle /api/-Routen
            token = (tmp_path / "api_token").read_text()
            async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as s:
                async with s.post(base + "api/soloist/check") as r:
                    res = await r.json()
                    assert r.status == 409 and "Wiedergabe" in res["error"] and forced == []
                playing["value"] = False
                async with s.post(base + "api/soloist/check") as r:
                    res = await r.json()
                    assert r.status == 200 and forced == [True] and res["error"] is None
                    assert set(res) >= {"version", "days_left", "update_ready", "problem"}
        finally:
            await runner.cleanup()
            for rn in runners:
                await rn.cleanup()

    asyncio.run(run())


class _FakeRunner:
    """Ersatz für AnalysisRunner: nur state() und stop()."""

    def __init__(self, *_a, **_k):
        pass

    def state(self):
        return {"running": "R" * 22, "waiting": "W" * 22, "done": 3, "dropped": 1, "failed": 2,
                "last_errors": [{"track_id": "E" * 22, "reason": "Zeitüberschreitung " + "x" * 400, "at": 1}],
                "min_mem_available_mb": 900}

    def track(self, _tid):
        return None

    async def stop(self):
        pass


def _get_analysis(tmp_path, monkeypatch, options, fake_runner):
    async def run():
        monkeypatch.setattr(const, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(oauth, "TOKEN_FILE", str(tmp_path / "tok.json"))
        monkeypatch.setattr(server, "OPTIONS_FILE", str(tmp_path / "opt.json"))
        monkeypatch.setattr(groups, "GROUPS_FILE", str(tmp_path / "groups.json"))
        monkeypatch.setattr(hassbridge, "API_TOKEN_FILE", str(tmp_path / "api_token"))
        monkeypatch.setattr(speakercfg, "SPEAKERS_FILE", str(tmp_path / "speakers.json"))
        monkeypatch.setattr(hassbridge, "install_integration", lambda: "current")
        monkeypatch.setattr(server.SoloistManager, "loop", _idle_loop)
        if fake_runner:
            monkeypatch.setattr(server, "AnalysisRunner", _FakeRunner)
        (tmp_path / "opt.json").write_text(json.dumps({"client_id": "abc123", **options}))
        runners = []
        for factory, port in ((fake_soloist, 8771), (fake_owntone, 3689)):
            runner = web.AppRunner(await factory())
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            runners.append(runner)
        runner = web.AppRunner(server.build_app())
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 8099).start()
        try:
            token = (tmp_path / "api_token").read_text()
            async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as s:
                async with s.get("http://127.0.0.1:8099/api/analysis") as r:
                    return r.status, await r.json()
        finally:
            await runner.cleanup()
            for rn in runners:
                await rn.cleanup()

    return asyncio.run(run())


def test_api_analysis_with_runner(tmp_path, monkeypatch):
    status, data = _get_analysis(tmp_path, monkeypatch, {}, fake_runner=True)
    assert status == 200 and data["enabled"] is True
    assert data["running"] == "R" * 22 and data["waiting"] == "W" * 22
    assert (data["done"], data["dropped"], data["failed"]) == (3, 1, 2)
    assert data["last_errors"][0]["reason"].startswith("Zeitüberschreitung") \
        and len(data["last_errors"][0]["reason"]) == 200 and data["min_mem_available_mb"] == 900
    assert data["tap_messages"] == 0 and data["diag"] == []


def test_api_analysis_disabled_answers_200(tmp_path, monkeypatch):
    status, data = _get_analysis(tmp_path, monkeypatch, {"lyrics_analysis": False}, fake_runner=False)
    assert status == 200 and data["enabled"] is False
    assert data["diag"] == [] and data["last_errors"] == []


def test_analysis_payload_shapes():
    from collections import OrderedDict

    class Runner(_FakeRunner):
        def track(self, tid):
            return {"lines": [{"text": "a", "words": [{"s": 1100}]}]} if tid == "T24" else None

    class Lyr:
        cache = {"spotify:track:T24": {"lines": [{"t": 1000, "text": "a"}]}}

    class Sync:
        tap_messages = 7
        lyrics = Lyr()
        diag = OrderedDict((f"T{i:02d}", {"label_vs_spotify_ms": i, "latency_ms": 100, "samples": 4}) for i in range(25))

    data = asyncio.run(server.analysis_payload(Runner(), Sync()))
    assert data["tap_messages"] == 7 and len(data["diag"]) == 20
    assert data["diag"][0]["track_id"] == "T24" and data["diag"][-1]["track_id"] == "T05"   # neueste zuerst
    assert data["diag"][0]["label_vs_spotify_ms"] == 24
    assert data["diag"][0]["src_dev_median_ms"] == 100 and data["diag"][0]["src_matched"] == 1
    assert data["diag"][1]["src_dev_median_ms"] is None and data["diag"][1]["src_dev_why"] == "no_result"
    off = asyncio.run(server.analysis_payload(None, None))     # Dienst ohne Analyse und ohne LyricSync
    assert off["enabled"] is False and off["diag"] == [] and off["tap_messages"] == 0
    assert set(data["memory"]) == {"rss_mb", "anon_mb", "file_mb", "active_file_mb", "inactive_file_mb"}


MEM = Path(__file__).parent / "fixtures" / "memory"


def test_memory_breakdown_cgroup_v2():
    m = server.memory_breakdown(str(MEM / "status"), (str(MEM / "memory.stat.v2"), str(MEM / "missing")))
    assert m == {"rss_mb": 90.0, "anon_mb": 100.0, "file_mb": 70.0, "active_file_mb": 20.0, "inactive_file_mb": 50.0}


def test_memory_breakdown_falls_back_to_cgroup_v1():
    m = server.memory_breakdown(str(MEM / "status"), (str(MEM / "missing"), str(MEM / "memory.stat.v1")))
    assert m == {"rss_mb": 90.0, "anon_mb": 100.0, "file_mb": 70.0, "active_file_mb": 20.0, "inactive_file_mb": 50.0}


def test_memory_breakdown_unreadable_values_are_none():
    nothing = server.memory_breakdown(str(MEM / "missing"), (str(MEM / "missing"), str(MEM / "missing")))
    assert nothing == dict.fromkeys(["rss_mb", "anon_mb", "file_mb", "active_file_mb", "inactive_file_mb"])
    broken = server.memory_breakdown(str(MEM / "memory.stat.v2"), (str(MEM / "memory.stat.broken"),))
    assert broken["rss_mb"] is None and broken["anon_mb"] is None and broken["file_mb"] == 70.0
    assert broken["active_file_mb"] is None
