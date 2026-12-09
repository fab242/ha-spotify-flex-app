"""Soloist-Adapter: Statusabbildung, Ereignisnamen und Befehle gegen einen Fake-WebSocket-Server."""
import asyncio
import copy
import json
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

from flex import server
from flex.api import SpotifyError
from flex.soloist_client import SoloistClient, event_kinds, map_status

FIX = Path(__file__).parent / "fixtures"
TRACK_STATE = json.loads((FIX / "soloist_playback_state.json").read_text())
EPISODE_STATE = json.loads((FIX / "soloist_episode_state.json").read_text())
T0 = 1764590000000  # timestamp_ms der Fixtures


def state(**changes):
    out = copy.deepcopy(TRACK_STATE)
    out.update(changes)
    return out


# ------------------------------------------------------------------ reine Abbildung

def test_map_track():
    st = map_status(TRACK_STATE, "Home Flex", None, now_ms=T0)
    assert st["track"]["uri"] == "spotify:track:4uLU6hMCjMI75M1A2tKUQC"
    assert st["track"]["name"] == "Closer"
    assert st["track"]["artist_names"] == ["Nine Inch Nails", "Gastinterpret"]
    assert st["track"]["album_name"] == "The Downward Spiral"
    assert st["track"]["album_cover_url"] == "https://i.scdn.co/image/gross"  # größtes Bild
    assert st["track"]["duration"] == 373306
    assert st["track"]["position"] == 1000
    assert st["paused"] is False and st["stopped"] is False and st["buffering"] is False
    assert st["volume"] == 60 and st["volume_steps"] == 100
    assert st["shuffle_context"] is False and st["repeat_context"] is False and st["repeat_track"] is False
    assert st["context_uri"] == "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"
    assert st["device_id"] is None and st["username"] is None and st["device_name"] == "Home Flex"


def test_position_runs_with_speed_and_is_clamped():
    assert map_status(TRACK_STATE, "x", None, now_ms=T0 + 2500)["track"]["position"] == 3500
    assert map_status(TRACK_STATE, "x", None, now_ms=T0 + 10**9)["track"]["position"] == 373306  # nie über die Dauer
    half = state(position={"position_ms": 1000, "timestamp_ms": T0, "speed": 0.5})
    assert map_status(half, "x", None, now_ms=T0 + 2000)["track"]["position"] == 2000
    paused = state(status="paused")  # Geschwindigkeit im Zustand veraltet, Pause gilt
    st = map_status(paused, "x", None, now_ms=T0 + 5000)
    assert st["paused"] is True and st["track"]["position"] == 1000


def test_volume_argument_wins_over_state():
    assert map_status(TRACK_STATE, "x", 25, now_ms=T0)["volume"] == 25


def test_options_map_to_old_flags():
    st = map_status(state(options={"shuffle": True, "repeat": "track"}), "x", None, now_ms=T0)
    assert st["shuffle_context"] is True and st["repeat_track"] is True and st["repeat_context"] is False
    st = map_status(state(options={"repeat": "context"}), "x", None, now_ms=T0)
    assert st["repeat_context"] is True and st["repeat_track"] is False


def test_episode_maps_without_artists():
    st = map_status(EPISODE_STATE, "Home Flex", None, now_ms=T0)
    assert st["track"]["artist_names"] == []
    assert st["track"]["album_name"] in (None, "Der Beispiel-Podcast")
    assert st["track"]["name"] == "Folge 42: Das Gespräch"
    assert st["track"]["position"] == 754000 and st["paused"] is True


def test_missing_keys_do_not_raise():
    assert map_status({}, "x", None) is None
    assert map_status(None, "x", None) is None
    st = map_status({"status": "playing", "item": {"uri": "spotify:track:A"}}, "x", None, now_ms=T0)
    assert st["track"]["name"] is None and st["track"]["artist_names"] == [] and st["track"]["position"] is None
    st = map_status({"status": "idle", "is_active": True}, "x", None)
    assert st["track"] is None and st["stopped"] is True


def test_idle_and_inactive_are_stopped():
    assert map_status(state(status="idle"), "x", None, now_ms=T0)["stopped"] is True
    assert map_status(state(is_active=False), "x", None, now_ms=T0)["stopped"] is True
    assert map_status(state(status="buffering"), "x", None, now_ms=T0)["buffering"] is True


def test_event_kinds_mapping():
    assert event_kinds({"type": "track_changed", "item": {}}) == ["metadata"]
    assert event_kinds({"type": "playback_changed", "status": "playing"}) == ["playing"]
    assert event_kinds({"type": "playback_changed", "status": "paused"}) == ["paused"]
    assert event_kinds({"type": "playback_changed", "status": "idle"}) == ["stopped"]
    assert event_kinds({"type": "playback_changed", "status": "buffering"}) == ["will_play"]
    assert event_kinds({"type": "volume_changed", "volume": 5}) == ["volume"]
    assert event_kinds({"type": "options_changed", "options": {}}) == ["shuffle_context", "repeat_context"]
    assert event_kinds({"type": "device_changed", "is_active": True}) == ["active"]
    assert event_kinds({"type": "device_changed", "is_active": False}) == ["inactive"]
    assert event_kinds({"type": "auth_state", "logged_in": True, "is_active": True}) == ["active"]
    assert event_kinds({"type": "auth_state", "logged_in": True, "is_active": False}) == ["inactive"]
    assert event_kinds({"type": "auth_state", "logged_in": False, "is_active": False}) == ["inactive"]
    assert event_kinds({"type": "queue_changed"}) == [] and event_kinds({"type": "?"}) == [] and event_kinds(None) == []
    full = event_kinds(state(), None)  # erster Zustand: neuer Titel + laufend
    assert full == ["metadata", "playing"]
    assert event_kinds(state(), TRACK_STATE) == []  # gleicher Titel, gleicher Status: nichts Neues
    assert event_kinds(state(status="paused"), TRACK_STATE) == ["paused"]
    assert event_kinds(state(is_active=False), TRACK_STATE) == ["stopped"]


def test_position_sync_is_seek_only_beyond_tolerance():
    def sync(pos, ts):
        return {"type": "position_sync", "position": {"position_ms": pos, "timestamp_ms": ts, "speed": 1.0}}
    # Vorhersage nach 4 s: 1000 + 4000 = 5000
    assert event_kinds(sync(5000, T0 + 4000), TRACK_STATE) == []
    assert event_kinds(sync(6400, T0 + 4000), TRACK_STATE) == []      # +1400 ms: noch Drift
    assert event_kinds(sync(6600, T0 + 4000), TRACK_STATE) == ["seek"]  # +1600 ms
    assert event_kinds(sync(3000, T0 + 4000), TRACK_STATE) == ["seek"]  # Sprung zurück
    assert event_kinds(sync(5000, T0 + 4000), None) == []             # ohne Vorgänger kein Sprung
    paused = state(status="paused")  # stehende Wiedergabe sagt keine Bewegung voraus
    assert event_kinds(sync(1000, T0 + 4000), paused) == []


# ------------------------------------------------------------------ Fake-Server und Fakes

class FakeSoloist:
    """Minimaler Soloist: sendet Startereignisse, quittiert Befehle, merkt sie sich."""

    def __init__(self, hello=()):
        self.hello = list(hello)
        self.sent = []
        self.after = {}      # Befehl -> Nachrichten, die nach command_result folgen
        self.errors = {}     # Befehl -> Fehlertext statt command_result
        self.silent = set()  # Befehle ohne Antwort
        self.gate = asyncio.Event()
        self.gate.set()
        self.connections = 0
        self.ws = None
        self.runner = None
        self.port = None

    async def handler(self, request):
        await self.gate.wait()
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        self.connections += 1
        for msg in self.hello:
            await ws.send_json(msg)
        async for raw in ws:
            if raw.type != aiohttp.WSMsgType.TEXT:
                continue
            cmd = json.loads(raw.data)
            self.sent.append(cmd)
            name = cmd["command"]
            if name in ("get_state", "get_auth_state", "get_queue") or name in self.silent:
                continue
            if name in self.errors:
                await ws.send_json({"type": "error", "message": self.errors[name]})
                continue
            await ws.send_json({"type": "command_result", "command": name})
            for msg in self.after.get(name, []):
                await ws.send_json(msg)
        return ws

    def commands(self, name=None):
        return [c for c in self.sent if name is None or c["command"] == name]

    async def push(self, msg):
        await self.ws.send_json(msg)

    async def start(self):
        app = web.Application()
        app.router.add_get("/", self.handler)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return f"ws://127.0.0.1:{self.port}/"

    async def stop(self):
        await self.runner.cleanup()


class FakeOwnTone:
    def __init__(self):
        self.volumes = []
        self.player_volume = None  # Gesamtlautstärke laut OwnTone
        self.fail_set = False

    async def player(self):
        return {"state": "pause", "volume": self.player_volume} if self.player_volume is not None else {}

    async def master_volume(self, percent):
        if self.fail_set:
            raise SpotifyError("OwnTone: weg")
        self.volumes.append(percent)
        self.player_volume = percent  # OwnTone behält, was gesetzt wurde


class FakeApi:
    def __init__(self, devices=None):
        self.device_lists = list(devices or [])  # je Aufruf von devices() die nächste Liste, die letzte bleibt
        self.devices_calls = 0
        self.plays = []

    async def devices(self):
        self.devices_calls += 1
        i = min(self.devices_calls - 1, len(self.device_lists) - 1)
        return self.device_lists[i] if self.device_lists else []

    async def play(self, device_id=None, **kwargs):
        self.plays.append({"device_id": device_id, **kwargs})


DEVICE = {"id": "dev-1", "name": "Home Flex", "type": "Speaker", "is_active": True}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Rig:
    """Fake-Server + Client + Ereignisliste; die Zeit wird von außen gestellt."""

    def __init__(self, hello=(), api=None, name="Home Flex", **client_kwargs):
        self.fake = FakeSoloist(hello)
        self.owntone = FakeOwnTone()
        self.api = api
        self.clock = Clock()
        self.events = []
        self.sleeps = []
        self._kwargs = client_kwargs
        self.name = name

    async def __aenter__(self):
        url = await self.fake.start()
        self.session = aiohttp.ClientSession()

        async def sleep(seconds):
            self.sleeps.append(seconds)
            await asyncio.sleep(0)

        kwargs = {"now": self.clock, "sleep": sleep, "reconnect_delay": 0.05, "command_timeout": 2.0,
                  "activate_wait": 10.0, "activate_poll": 1.0,
                  "volume_file": None, "resync_delay": 0.0}
        kwargs.update(self._kwargs)
        self.client = SoloistClient(self.session, self.owntone, lambda: self.api, lambda: self.name,
                                    ws_url=url, **kwargs)
        self.stop = asyncio.Event()

        async def on_event(ev):
            self.events.append(ev["type"])

        self.task = asyncio.create_task(self.client.events(on_event, self.stop))
        return self

    async def __aexit__(self, *exc):
        self.stop.set()
        self.task.cancel()
        try:
            await self.task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        await self.session.close()
        await self.fake.stop()

    async def until(self, predicate, timeout=3.0):
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while not predicate():
            if loop.time() > end:
                raise AssertionError(f"Bedingung nicht erreicht; Ereignisse: {self.events}")
            await asyncio.sleep(0.01)

    async def ready(self):
        await self.until(lambda: self.client.connected and self.client.logged_in)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


AUTH_ACTIVE = {"type": "auth_state", "logged_in": True, "is_active": True, "device_name": "Home Flex"}


# ------------------------------------------------------------------ Client

def test_status_follows_events_and_fires_old_names():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            st = await rig.client.status()
            assert st["track"]["name"] == "Closer" and st["paused"] is False
            assert rig.events[0] == "receiver_connected"
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: "paused" in rig.events)
            assert (await rig.client.status())["paused"] is True
            await rig.fake.push({"type": "track_changed", "item": EPISODE_STATE["item"]})
            await rig.until(lambda: rig.events[-1] == "metadata")
            st = await rig.client.status()
            assert st["track"]["name"] == "Folge 42: Das Gespräch" and st["track"]["artist_names"] == []
            await rig.fake.push({"type": "options_changed", "options": {"shuffle": True, "repeat": "track"}})
            await rig.until(lambda: "repeat_context" in rig.events)
            st = await rig.client.status()
            assert st["shuffle_context"] is True and st["repeat_track"] is True
    run(go())


def test_inactive_device_reports_stopped():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            assert (await rig.client.status())["stopped"] is False
            await rig.fake.push({"type": "device_changed", "is_active": False, "device_name": "Home Flex"})
            await rig.until(lambda: rig.events[-1] == "inactive")
            assert (await rig.client.status())["stopped"] is True
    run(go())


def test_status_requests_state_when_missing():
    async def go():
        async with Rig([AUTH_ACTIVE]) as rig:
            await rig.ready()
            assert await rig.client.status() is None
            await rig.until(lambda: rig.fake.commands("get_state"))
            await rig.fake.push(TRACK_STATE)
            await rig.until(lambda: "playing" in rig.events)
            assert (await rig.client.status())["track"]["name"] == "Closer"
    run(go())


def test_play_with_context_uses_web_api():
    async def go():
        api = FakeApi([[DEVICE]])
        async with Rig([AUTH_ACTIVE], api=api) as rig:
            await rig.ready()
            await rig.client.play("spotify:playlist:X", skip_to_uri="spotify:track:Y", position=30000)
            assert api.plays == [{"device_id": "dev-1", "context_uri": "spotify:playlist:X",
                                  "offset_uri": "spotify:track:Y", "position_ms": 30000}]
            assert rig.fake.commands("play") == [] and rig.fake.commands("activate") == []
    run(go())


def test_play_context_without_skip_and_track_with_position():
    async def go():
        api = FakeApi([[DEVICE]])
        async with Rig([AUTH_ACTIVE], api=api) as rig:
            await rig.ready()
            await rig.client.play("spotify:playlist:X")
            await rig.client.play("spotify:episode:E1", position=754000)
            assert api.plays == [
                {"device_id": "dev-1", "context_uri": "spotify:playlist:X", "offset_uri": None, "position_ms": None},
                {"device_id": "dev-1", "uris": ["spotify:episode:E1"], "position_ms": 754000},
            ]
    run(go())


def test_play_activates_then_finds_device():
    async def go():
        api = FakeApi([[], [], [DEVICE]])  # erst nach activate und einem Warteschritt sichtbar
        async with Rig([AUTH_ACTIVE], api=api) as rig:
            await rig.ready()
            await rig.client.play("spotify:playlist:X", skip_to_uri="spotify:track:Y")
            assert len(rig.fake.commands("activate")) == 1
            assert api.plays[0]["device_id"] == "dev-1"
            assert api.devices_calls == 3
    run(go())


def test_play_device_never_appears_raises_not_active():
    async def go():
        api = FakeApi([[{"id": "other", "name": "Küche"}]])
        async with Rig([AUTH_ACTIVE], api=api) as rig:
            await rig.ready()
            with pytest.raises(SpotifyError) as exc:
                await rig.client.play("spotify:playlist:X", skip_to_uri="spotify:track:Y")
            assert "nicht aktiv" in str(exc.value)
            assert len(rig.fake.commands("activate")) == 1
            assert sum(rig.sleeps) == 10.0 and api.plays == []  # bis zu 10 s gewartet, nichts gestartet
    run(go())


def test_play_matches_the_configured_device_name():
    async def go():
        api = FakeApi([[{"id": "a", "name": "Küche"}, {"id": "b", "name": "Wohnzimmer"}]])
        async with Rig([AUTH_ACTIVE], api=api, name="Wohnzimmer") as rig:
            await rig.ready()
            await rig.client.play("spotify:album:A", skip_to_uri="spotify:track:Y")
            assert api.plays[0]["device_id"] == "b"
    run(go())


def test_play_context_without_library_login_explains():
    async def go():
        async with Rig([AUTH_ACTIVE], api=None) as rig:
            await rig.ready()
            with pytest.raises(SpotifyError) as exc:
                await rig.client.play("spotify:playlist:X", skip_to_uri="spotify:track:Y")
            assert "Bibliothek" in str(exc.value) and "Anmeldung" in str(exc.value)
            with pytest.raises(SpotifyError):
                await rig.client.play("spotify:track:Y", position=5000)
            assert rig.fake.commands("play") == []
    run(go())


def test_plain_play_uses_websocket():
    async def go():
        async with Rig([AUTH_ACTIVE]) as rig:
            await rig.ready()
            await rig.client.play("spotify:track:Y")
            assert rig.fake.sent[-1] == {"type": "command", "command": "play", "uri": "spotify:track:Y"}
            with pytest.raises(SpotifyError):
                await rig.client.play("javascript:alert(1)")
    run(go())


def test_resume_and_playpause_send_play_without_uri():
    async def go():
        async with Rig([AUTH_ACTIVE, state(status="paused")]) as rig:
            await rig.until(lambda: "paused" in rig.events)
            await rig.client.resume()
            assert rig.fake.sent[-1] == {"type": "command", "command": "play"}
            await rig.client.playpause()  # pausiert -> play ohne uri
            assert rig.fake.sent[-1] == {"type": "command", "command": "play"}
            await rig.fake.push({"type": "playback_changed", "status": "playing"})
            await rig.until(lambda: "playing" in rig.events)
            await rig.client.playpause()  # läuft -> pause
            assert rig.fake.sent[-1] == {"type": "command", "command": "pause"}
    run(go())


def test_transport_commands():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.ready()
            await rig.client.pause()
            await rig.client.next()
            await rig.client.prev()
            await rig.client.seek(-5)
            await rig.client.seek(12345)
            await rig.client.add_to_queue("spotify:track:Q")
            await rig.client.shuffle(True)
            assert rig.fake.sent == [
                {"type": "command", "command": "pause"},
                {"type": "command", "command": "skip_next"},
                {"type": "command", "command": "skip_prev"},
                {"type": "command", "command": "seek", "position_ms": 0},
                {"type": "command", "command": "seek", "position_ms": 12345},
                {"type": "command", "command": "add_to_queue", "uri": "spotify:track:Q"},
                {"type": "command", "command": "set_shuffle", "enabled": True},
            ]
    run(go())


def test_repeat_and_shuffle_commands():
    async def go():
        async with Rig([AUTH_ACTIVE]) as rig:
            await rig.ready()
            await rig.client.repeat("track")
            assert rig.fake.sent == [
                {"type": "command", "command": "set_repeat_track", "enabled": True},
                {"type": "command", "command": "set_repeat_context", "enabled": False},
            ]
            rig.fake.sent.clear()
            await rig.client.repeat("context")
            assert rig.fake.sent == [
                {"type": "command", "command": "set_repeat_track", "enabled": False},
                {"type": "command", "command": "set_repeat_context", "enabled": True},
            ]
            rig.fake.sent.clear()
            await rig.client.shuffle(True)
            assert rig.fake.sent == [{"type": "command", "command": "set_shuffle", "enabled": True}]
    run(go())


def test_volume_goes_to_owntone_once():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.ready()
            await rig.client.volume(40)
            assert rig.owntone.volumes == [40]
            assert (await rig.client.status())["volume"] == 40
            n = rig.events.count("volume")
            rig.clock.t += 1.0  # Echo innerhalb von 2 s
            await rig.fake.push({"type": "volume_changed", "volume": 40})
            await rig.until(lambda: rig.events.count("volume") > n)
            assert rig.owntone.volumes == [40]
            rig.clock.t += 6.0  # 7 s nach dem eigenen Aufruf und nach dem Verbinden: kommt aus der Spotify-App
            await rig.fake.push({"type": "volume_changed", "volume": 55})
            await rig.until(lambda: rig.owntone.volumes == [40, 55])
            assert (await rig.client.status())["volume"] == 55
            await rig.client.volume(150)
            assert rig.owntone.volumes[-1] == 100
    run(go())


def test_reconnect_marks_offline_then_activates():
    async def go():
        fake_hello = [{"type": "auth_state", "logged_in": True, "is_active": False, "device_name": "Home Flex"}]
        async with Rig(fake_hello) as rig:
            rig.fake.after["activate"] = [{"type": "device_changed", "is_active": True, "device_name": "Home Flex"}]
            await rig.until(lambda: rig.events == ["receiver_connected", "active"])
            assert len(rig.fake.commands("activate")) == 1
            # Verbindung kappen; der Server nimmt neue Verbindungen erst nach dem Öffnen des Tors an
            rig.fake.gate.clear()
            await rig.fake.ws.close()
            await rig.until(lambda: not rig.client.connected)
            assert rig.client.connected is False
            assert await rig.client.status() is None
            assert rig.client.logged_in is False
            rig.events.clear()
            rig.fake.gate.set()
            await rig.until(lambda: rig.events == ["receiver_connected", "active"])
            assert rig.fake.connections == 2
            assert len(rig.fake.commands("activate")) == 2  # je Verbindung genau einmal
            await asyncio.sleep(0.1)
            assert len(rig.fake.commands("activate")) == 2
            # Kein erneutes activate bei weiteren auth_state-Meldungen derselben Verbindung
            await rig.fake.push({"type": "auth_state", "logged_in": True, "is_active": False})
            await rig.until(lambda: rig.events[-1] == "inactive")
            assert len(rig.fake.commands("activate")) == 2
    run(go())


def test_logged_out_does_not_activate():
    async def go():
        async with Rig([{"type": "auth_state", "logged_in": False, "is_active": False}]) as rig:
            await rig.until(lambda: "inactive" in rig.events)
            assert rig.client.connected is True and rig.client.logged_in is False
            assert rig.fake.commands("activate") == []
            assert await rig.client.status() is None
    run(go())


def test_error_message_becomes_spotify_error():
    async def go():
        async with Rig([AUTH_ACTIVE]) as rig:
            await rig.ready()
            rig.fake.errors["pause"] = "x"
            with pytest.raises(SpotifyError) as exc:
                await rig.client.pause()
            assert str(exc.value) == "x"
            await rig.client.resume()  # die Verbindung bleibt benutzbar
    run(go())


def test_command_without_answer_times_out_clearly():
    async def go():
        async with Rig([AUTH_ACTIVE], command_timeout=0.2) as rig:
            await rig.ready()
            rig.fake.silent.add("pause")
            with pytest.raises(SpotifyError) as exc:
                await rig.client.pause()
            assert "antwortet nicht" in str(exc.value)
    run(go())


def test_commands_fail_clearly_when_not_connected():
    async def go():
        async with aiohttp.ClientSession() as session:
            client = SoloistClient(session, FakeOwnTone(), lambda: None, lambda: "Home Flex",
                                   ws_url="ws://127.0.0.1:9/", volume_file=None)
            assert client.connected is False and await client.status() is None and client.last_position() is None
            with pytest.raises(SpotifyError) as exc:
                await client.play("spotify:track:Y")
            assert "nicht verbunden" in str(exc.value)
    run(go())


def test_last_position_for_clock():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            assert rig.client.last_position() == ("spotify:track:4uLU6hMCjMI75M1A2tKUQC", 1000, T0, 1.0)
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: "paused" in rig.events)
            assert rig.client.last_position()[3] == 0.0
    run(go())


def test_track_change_starts_new_track_at_zero():
    """b10: Nach track_changed gilt nie „neuer Titel + Position des alten“ – auch nicht bis zur nächsten
    position_sync-Meldung (Uhr und Liedtext-Mitschnitt lesen last_position)."""
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            rig.clock.t += 300.0                          # alter Titel ist weit gelaufen
            await rig.fake.push({"type": "track_changed", "item": EPISODE_STATE["item"]})
            await rig.until(lambda: rig.events[-1] == "metadata")
            uri, pos, ts, speed = rig.client.last_position()
            assert uri == EPISODE_STATE["item"]["uri"]
            assert pos == 0 and ts == int(rig.clock.t * 1000) and speed == 1.0
    run(go())


def test_track_changed_for_same_track_keeps_position():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            before = rig.client.last_position()
            await rig.fake.push({"type": "track_changed", "item": TRACK_STATE["item"]})
            await rig.until(lambda: rig.events[-1] == "metadata")
            assert rig.client.last_position() == before
    run(go())


def test_announcement_pauses_soloist():
    """Eine Durchsage pausiert Spotify über pause_for_announcement (nur wenn es läuft)."""
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            app = server.App.__new__(server.App)
            app.receiver = rig.client
            await app.pause_for_announcement()
            assert rig.fake.commands("pause") == [{"type": "command", "command": "pause"}]
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: "paused" in rig.events)
            await app.pause_for_announcement()  # schon pausiert: kein zweiter Befehl
            assert len(rig.fake.commands("pause")) == 1
    run(go())


def test_status_volume_comes_from_owntone_not_soloist():
    async def go():
        rig = Rig([AUTH_ACTIVE, state(volume=100)])  # Soloist meldet seine eigene 100
        rig.owntone.player_volume = 35
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            assert (await rig.client.status())["volume"] == 35
            rig.clock.t += 6.0  # Ruhefenster nach dem Verbinden vorbei
            # Soloist wurde beim Aktivwerden auf 35 gestellt: 100 ist eine Eingabe in der Spotify-App
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.owntone.volumes == [100])
            assert (await rig.client.status())["volume"] == 100
    run(go())


def test_status_volume_is_none_while_owntone_unknown():
    async def go():
        async with Rig([AUTH_ACTIVE, state(volume=100)]) as rig:  # OwnTone ohne Lautstärke
            await rig.until(lambda: "playing" in rig.events)
            assert (await rig.client.status())["volume"] is None
    run(go())


def test_failed_owntone_set_keeps_previous_volume():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 35
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            await rig.client.volume(50)
            assert (await rig.client.status())["volume"] == 50
            rig.owntone.fail_set = True
            with pytest.raises(SpotifyError):
                await rig.client.volume(80)
            assert (await rig.client.status())["volume"] == 50
            rig.clock.t += 5  # Spotify-App-Änderung, OwnTone schlägt fehl: Anzeige bleibt
            await rig.fake.push({"type": "volume_changed", "volume": 70})
            await rig.until(lambda: rig.events.count("volume") >= 1)
            assert (await rig.client.status())["volume"] == 50
    run(go())


def test_resume_without_position_update_advances_position():
    async def go():
        async with Rig([AUTH_ACTIVE, state(position={"position_ms": 1000, "timestamp_ms": int(1000.0 * 1000), "speed": 1.0})]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: "paused" in rig.events)
            rig.clock.t += 10
            assert (await rig.client.status())["track"]["position"] == 1000  # steht
            await rig.fake.push({"type": "playback_changed", "status": "playing"})  # kein position_sync
            await rig.until(lambda: "playing" in rig.events[1:] and rig.events[-1] == "playing")
            rig.clock.t += 4
            assert (await rig.client.status())["track"]["position"] == 5000
            await rig.until(lambda: rig.fake.commands("get_state"))  # Zustand wird zusätzlich angefordert
    run(go())


def test_device_id_resolved_cached_and_reset():
    async def go():
        api = FakeApi([[{"id": "a", "name": "Küche"}, DEVICE]])
        async with Rig([AUTH_ACTIVE, TRACK_STATE], api=api) as rig:
            await rig.until(lambda: "playing" in rig.events)
            assert (await rig.client.status())["device_id"] is None  # noch nicht aufgelöst
            assert await rig.client.device_id() == "dev-1"
            assert await rig.client.device_id() == "dev-1" and api.devices_calls == 1  # zwischengespeichert
            assert (await rig.client.status())["device_id"] == "dev-1"
            rig.name = "Küche"  # Namenswechsel: Cache gilt nicht mehr
            assert (await rig.client.status())["device_id"] is None
            assert await rig.client.device_id() == "a" and api.devices_calls == 2
            rig.name = "Home Flex"
            await rig.fake.ws.close()  # Neuverbindung leert den Cache
            await rig.until(lambda: not rig.client.connected)
            await rig.until(lambda: rig.client.connected)
            assert await rig.client.device_id() == "dev-1" and api.devices_calls == 3
    run(go())


def test_device_id_none_without_library_login_or_device():
    async def go():
        async with Rig([AUTH_ACTIVE], api=None) as rig:
            await rig.ready()
            assert await rig.client.device_id() is None
        async with Rig([AUTH_ACTIVE], api=FakeApi([[{"id": "a", "name": "Küche"}]])) as rig:
            await rig.ready()
            assert await rig.client.device_id() is None
    run(go())


# ------------------------------------------------------------------ Schlussprüfung: Lautstärke und Statusereignisse

def test_volume_100_after_connect_is_not_mirrored():
    """Ein volume_changed direkt nach Verbinden/Koppeln darf OwnTone nicht aufdrehen; danach zählt nur die Änderung."""
    async def go():
        rig = Rig([AUTH_ACTIVE, state(volume=60)])
        rig.owntone.player_volume = 35
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            await rig.until(lambda: rig.fake.commands("set_volume"))   # Abgleich nach dem Aktivwerden
            n = rig.events.count("volume")
            rig.clock.t += 4.0  # noch innerhalb von 5 s nach dem Verbinden
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.events.count("volume") > n)
            assert rig.owntone.volumes == []
            rig.clock.t += 2.0  # 6 s nach dem Verbinden: aktive Eingabe aus der Spotify-App
            await rig.fake.push({"type": "volume_changed", "volume": 70})
            await rig.until(lambda: rig.owntone.volumes == [5])   # 35 + (70 - 100), nicht 70
    run(go())


def test_volume_ignored_after_auth_state_and_own_activate():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            rig.clock.t += 10.0
            await rig.fake.push({"type": "auth_state", "logged_in": True, "is_active": True, "device_name": "Home Flex"})
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.events.count("volume") >= 1)
            assert rig.owntone.volumes == []
            rig.clock.t += 10.0
            await rig.client.activate()
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.events.count("volume") >= 2)
            assert rig.owntone.volumes == []
    run(go())


def test_volume_ignored_while_inactive():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            rig.clock.t += 10.0
            await rig.fake.push({"type": "device_changed", "is_active": False, "device_name": "Home Flex"})
            await rig.until(lambda: "inactive" in rig.events)
            rig.clock.t += 10.0
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.events.count("volume") >= 1)
            assert rig.owntone.volumes == []
    run(go())


def test_status_volume_follows_owntone_after_refresh_interval():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 35
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            assert (await rig.client.status())["volume"] == 35
            rig.owntone.player_volume = 60  # OwnTone ändert sich hinterrücks (Gruppenwechsel, Ansage)
            rig.clock.t += 2.0
            assert (await rig.client.status())["volume"] == 35   # zu früh: Zwischenspeicher
            rig.clock.t += 4.0
            assert (await rig.client.status())["volume"] == 60
    run(go())


def test_playback_state_repeat_does_not_reemit_status_kind():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            n = rig.events.count("playing")
            await rig.fake.push({"type": "playback_state", **{k: v for k, v in TRACK_STATE.items() if k != "type"}})
            await rig.fake.push({"type": "options_changed", "options": {}})
            await rig.until(lambda: rig.events.count("shuffle_context") >= 1)
            assert rig.events.count("playing") == n
    run(go())


def test_recent_frames_keep_last_raw_messages():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:
            await rig.until(lambda: "playing" in rig.events)
            frames = rig.client.recent_frames()
            assert [f["msg"]["type"] for f in frames] == ["auth_state", "playback_state"]
            assert frames[1]["msg"]["item"]["uri"] == TRACK_STATE["item"]["uri"]
            assert all(isinstance(f["at"], float) for f in frames)
            for i in range(25):
                await rig.fake.push({"type": "position_sync",
                                     "position": {"position_ms": i, "timestamp_ms": 1, "speed": 1.0}})
            await rig.until(lambda: rig.client.recent_frames()[-1]["msg"].get("position", {}).get("position_ms") == 24)
            assert len(rig.client.recent_frames()) == 20
            big = {"type": "queue_changed", "upcoming": [{"uid": str(i), "item": {"uri": "x" * 200}} for i in range(200)]}
            await rig.fake.push(big)
            await rig.until(lambda: rig.client.recent_frames()[-1]["msg"]["type"] == "queue_changed")
            last = rig.client.recent_frames()[-1]["msg"]
            assert last["truncated"] is True and "upcoming" in last["keys"]
    run(go())


# ------------------------------------------------------------------ Lautstärke-Abgleich (2.0.0-b6)

SET_VOLUME = "set_volume"


def set_volumes(rig):
    return [c["volume"] for c in rig.fake.commands(SET_VOLUME)]


async def settled(rig, volume):
    """Verbunden, aktiv, Ruhefenster vorbei; OwnTone steht auf `volume`, Soloist darauf abgeglichen."""
    await rig.until(lambda: "playing" in rig.events)
    await rig.until(lambda: set_volumes(rig) == [volume])
    await rig.until(lambda: rig.client._soloist_volume == volume)
    rig.clock.t += 10.0   # Ruhe- und Echofenster vorbei


def test_out_of_sync_drag_applies_difference_and_resyncs():
    """Live-Fall: OwnTone 62, Soloist meldet 100, Nutzer zieht auf 94 → OwnTone 56 (nicht 94), Soloist auf 56."""
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await rig.until(lambda: "playing" in rig.events)
            await rig.until(lambda: set_volumes(rig) == [62])   # Abgleich nach dem Aktivwerden
            rig.clock.t += 3.0   # Echofenster vorbei, Ruhefenster noch nicht
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.client._soloist_volume == 100)
            assert rig.owntone.volumes == []
            rig.clock.t += 3.0   # Ruhefenster vorbei: der Nutzer zieht
            await rig.fake.push({"type": "volume_changed", "volume": 94})
            await rig.until(lambda: rig.owntone.volumes == [56])
            await rig.until(lambda: set_volumes(rig) == [62, 56])   # Regler nachziehen
            await rig.until(lambda: rig.client._soloist_volume == 56)
            assert (await rig.client.status())["volume"] == 56
            n = rig.events.count("volume")
            await rig.fake.push({"type": "volume_changed", "volume": 56})   # Echo des set_volume
            await rig.until(lambda: rig.events.count("volume") > n)
            assert rig.owntone.volumes == [56]
            rig.clock.t += 3.0   # jetzt abgeglichen: wieder absolut
            await rig.fake.push({"type": "volume_changed", "volume": 50})
            await rig.until(lambda: rig.owntone.volumes == [56, 50])
            assert set_volumes(rig) == [62, 56]
    run(go())


def test_stale_slider_after_resync_still_applies_difference():
    """Prüfbefund b6: Regler auf 52 nachgezogen, die Spotify-App meldet aus dem laufenden Ziehen noch 88
    (alter Reglerstand) → OwnTone 50 (Differenz −2), kein Sprung auf 88."""
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await rig.until(lambda: set_volumes(rig) == [62])
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 100})   # im Ruhefenster: nur merken
            await rig.until(lambda: rig.client._soloist_volume == 100)
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 90})    # Nutzer zieht: 62 − 10
            await rig.until(lambda: rig.owntone.volumes == [52])
            await rig.until(lambda: set_volumes(rig) == [62, 52])            # Regler nachgezogen
            n = rig.events.count("volume")
            await rig.fake.push({"type": "volume_changed", "volume": 52})    # Echo
            await rig.until(lambda: rig.events.count("volume") > n)
            rig.clock.t += 2.5   # Echofenster vorbei, Ziehen noch nicht lange her
            await rig.fake.push({"type": "volume_changed", "volume": 88})    # alter Reglerstand aus der App
            await rig.until(lambda: len(rig.owntone.volumes) == 2)
            assert rig.owntone.volumes == [52, 50]
    run(go())


async def resynced_after_drag(rig):
    """OwnTone 62, Spotify-Regler 100, Nutzer zieht auf 90 → OwnTone 52, Soloist auf 52 nachgezogen (mit Echo)."""
    await rig.until(lambda: set_volumes(rig) == [62])
    rig.clock.t += 3.0
    await rig.fake.push({"type": "volume_changed", "volume": 100})
    await rig.until(lambda: rig.client._soloist_volume == 100)
    rig.clock.t += 3.0
    await rig.fake.push({"type": "volume_changed", "volume": 90})
    await rig.until(lambda: set_volumes(rig) == [62, 52])
    n = rig.events.count("volume")
    await rig.fake.push({"type": "volume_changed", "volume": 52})
    await rig.until(lambda: rig.events.count("volume") > n)
    rig.clock.t += 2.5


@pytest.mark.parametrize("report,expected", [
    (72, 72),   # bewusst vom neuen Stand hochgezogen: absolut, nicht leiser (Prüfbefund b6)
    (50, 50),   # vom neuen Stand weitergezogen: absolut
    (92, 54),   # alter Reglerstand, kleiner Schritt nach oben: nur Differenz
])
def test_after_resync_new_input_vs_stale_slider(report, expected):
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await resynced_after_drag(rig)
            await rig.fake.push({"type": "volume_changed", "volume": report})
            await rig.until(lambda: len(rig.owntone.volumes) == 2)
            assert rig.owntone.volumes == [52, expected]
    run(go())


def test_volume_from_ha_after_drag_does_not_enable_stale_rule():
    """Nachprüfung b6: Nach einer alten App-Eingabe (90) setzt HA 40; zieht der Nutzer dann in der App auf 88,
    zählt das absolut (88), nicht als alter Reglerstand (38)."""
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await resynced_after_drag(rig)
            await rig.client.volume(40)
            await rig.until(lambda: set_volumes(rig) == [62, 52, 40])
            n = rig.events.count("volume")
            await rig.fake.push({"type": "volume_changed", "volume": 40})   # Echo
            await rig.until(lambda: rig.events.count("volume") > n)
            rig.clock.t += 2.5
            await rig.fake.push({"type": "volume_changed", "volume": 88})
            await rig.until(lambda: len(rig.owntone.volumes) == 3)
            assert rig.owntone.volumes == [52, 40, 88]
    run(go())


def test_stale_rule_ends_after_window():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await resynced_after_drag(rig)
            rig.clock.t += 1.0   # 3,5 s nach dem Nachziehen: der Regler zeigt längst 52
            await rig.fake.push({"type": "volume_changed", "volume": 88})
            await rig.until(lambda: len(rig.owntone.volumes) == 2)
            assert rig.owntone.volumes == [52, 88]
    run(go())


def test_difference_is_clamped():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 10
        async with rig:
            await rig.until(lambda: set_volumes(rig) == [10])
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 80})   # im Ruhefenster: nur merken
            await rig.until(lambda: rig.client._soloist_volume == 80)
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 50})   # −30 von 10
            await rig.until(lambda: rig.owntone.volumes == [0])
    run(go())


def test_in_sync_drag_applies_absolutely():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.fake.push({"type": "volume_changed", "volume": 63})   # Abweichung ≤ 2: absolut
            await rig.until(lambda: rig.owntone.volumes == [63])
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 40})
            await rig.until(lambda: rig.owntone.volumes == [63, 40])
            assert set_volumes(rig) == [62]   # kein Nachziehen nötig
    run(go())


def test_own_volume_sends_set_volume_and_echo_is_not_mirrored():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.client.volume(30)
            assert rig.owntone.volumes == [30]
            await rig.until(lambda: set_volumes(rig) == [62, 30])
            n = rig.events.count("volume")
            rig.clock.t += 1.0
            await rig.fake.push({"type": "volume_changed", "volume": 31})   # Echo mit Rundung
            await rig.until(lambda: rig.events.count("volume") > n)
            assert rig.owntone.volumes == [30]
            assert rig.client._soloist_volume == 31
    run(go())


def test_activation_syncs_once():
    async def go():
        rig = Rig([{"type": "auth_state", "logged_in": True, "is_active": False, "device_name": "Home Flex"}],
                  api=FakeApi([[DEVICE]]))
        rig.owntone.player_volume = 44
        rig.fake.after["activate"] = [{"type": "device_changed", "is_active": True, "device_name": "Home Flex"}]
        async with rig:
            await rig.until(lambda: rig.fake.commands("activate"))
            await rig.until(lambda: "active" in rig.events)
            await rig.until(lambda: set_volumes(rig) == [44])
            for _ in range(20):
                await asyncio.sleep(0.01)
            assert set_volumes(rig) == [44]   # activate und device_changed: nur ein set_volume
            assert rig.owntone.volumes == []   # OwnTone bleibt unberührt
    run(go())


def test_no_sync_without_known_owntone_volume():
    async def go():
        async with Rig([AUTH_ACTIVE, TRACK_STATE]) as rig:   # OwnTone meldet keine Lautstärke
            await rig.until(lambda: "playing" in rig.events)
            for _ in range(20):
                await asyncio.sleep(0.01)
            assert set_volumes(rig) == []
    run(go())


def test_playback_start_volume_report_is_not_mirrored_and_slider_resynced():
    """Live-Fall b9: Spotify meldet beim Wiedergabestart die gemerkte Lautstärke (100) → OwnTone bleibt,
    der Regler in der Spotify-App wird auf die echte Lautstärke (62) nachgezogen."""
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: rig.client._state.get("status") == "paused")
            rig.clock.t += 20.0
            await rig.fake.push({"type": "playback_changed", "status": "buffering"})
            await rig.fake.push({"type": "playback_changed", "status": "playing"})
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: set_volumes(rig) == [62, 62])   # Regler auf die echte Lautstärke
            assert rig.owntone.volumes == []
    run(go())


def test_slow_buffering_start_still_protected():
    """Prüfbefund b9: Puffern länger als das Fenster – beim folgenden playing gilt das Fenster erneut."""
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: rig.client._state.get("status") == "paused")
            rig.clock.t += 20.0
            await rig.fake.push({"type": "playback_changed", "status": "buffering"})
            await rig.until(lambda: rig.client._state.get("status") == "buffering")
            rig.clock.t += 4.0   # langes Puffern
            await rig.fake.push({"type": "playback_changed", "status": "playing"})
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: set_volumes(rig) == [62, 62])
            assert rig.owntone.volumes == []
    run(go())


def test_track_change_while_playing_opens_no_window():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.until(lambda: rig.client._state.get("status") == "playing")
            await rig.fake.push({"type": "playback_changed", "status": "buffering"})
            await rig.fake.push({"type": "playback_changed", "status": "playing"})
            await rig.fake.push({"type": "volume_changed", "volume": 50})   # Nutzer zieht direkt danach
            await rig.until(lambda: rig.owntone.volumes == [50])
    run(go())


def test_start_flag_cleared_by_playback_state():
    """Nachprüfung b9: Start mit buffering, dann ein playback_state „playing“ (get_state) – ein späterer
    Titelwechsel darf kein Startfenster öffnen."""
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: rig.client._state.get("status") == "paused")
            await rig.fake.push({"type": "playback_changed", "status": "buffering"})
            await rig.until(lambda: rig.client._state.get("status") == "buffering")
            await rig.fake.push(state())   # Zustand „playing“ als Antwort auf get_state
            await rig.until(lambda: rig.client._state.get("status") == "playing")
            rig.clock.t += 20.0
            await rig.fake.push({"type": "playback_changed", "status": "buffering"})   # Titelwechsel
            await rig.fake.push({"type": "playback_changed", "status": "playing"})
            await rig.fake.push({"type": "volume_changed", "volume": 50})
            await rig.until(lambda: rig.owntone.volumes == [50])
    run(go())


def test_drag_after_playback_start_window_is_applied():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.fake.push({"type": "playback_changed", "status": "paused"})
            await rig.until(lambda: rig.client._state.get("status") == "paused")
            rig.clock.t += 20.0
            await rig.fake.push({"type": "playback_changed", "status": "playing"})
            await rig.until(lambda: rig.client._state.get("status") == "playing")
            rig.clock.t += 4.0   # Startfenster (3 s) vorbei: der Nutzer zieht
            await rig.fake.push({"type": "volume_changed", "volume": 50})
            await rig.until(lambda: rig.owntone.volumes == [50])
    run(go())


def test_quiet_window_report_updates_soloist_volume_without_mirroring():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await rig.until(lambda: set_volumes(rig) == [62])
            rig.clock.t += 3.0   # Ruhefenster nach dem Verbinden (5 s)
            n = rig.events.count("volume")
            await rig.fake.push({"type": "volume_changed", "volume": 77})
            await rig.until(lambda: rig.events.count("volume") > n)
            assert rig.client._soloist_volume == 77
            assert rig.owntone.volumes == []
    run(go())


def test_playback_state_volume_is_recorded_but_not_stale_after_own_set():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            await rig.fake.push(state(volume=70))   # Soloist-Zustand ohne eigenes set_volume kurz davor
            await rig.until(lambda: rig.client._soloist_volume == 70)
            await rig.client.volume(30)
            await rig.until(lambda: rig.client._soloist_volume == 30)
            await rig.fake.push(state(volume=70))   # alter Stand direkt nach set_volume: verwerfen
            await rig.fake.push(state(volume=30))
            await rig.until(lambda: rig.client._state.get("volume") == 30)
            assert rig.client._soloist_volume == 30
    run(go())


def test_set_volume_failure_does_not_break_volume(caplog):
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE])
        rig.owntone.player_volume = 62
        rig.fake.errors[SET_VOLUME] = "kaputt"
        async with rig:
            await rig.until(lambda: rig.fake.commands(SET_VOLUME))
            rig.clock.t += 10.0
            with caplog.at_level("DEBUG", logger="flex.soloist_client"):
                await rig.client.volume(30)   # wirft nicht
                await rig.until(lambda: len(rig.fake.commands(SET_VOLUME)) == 2)
                await rig.until(lambda: "set_volume 30" in caplog.text)
            assert rig.owntone.volumes == [30]
            assert (await rig.client.status())["volume"] == 30
            assert rig.client._soloist_volume != 30   # fehlgeschlagen: der gesendete Wert gilt nicht
            await rig.client.pause()   # andere Befehle laufen weiter
            assert rig.fake.commands("pause")
    run(go())


def test_set_volume_silent_does_not_block_volume():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE], command_timeout=0.2)
        rig.owntone.player_volume = 62
        rig.fake.silent.add(SET_VOLUME)
        async with rig:
            await rig.ready()
            rig.clock.t += 10.0
            await asyncio.wait_for(rig.client.volume(30), 0.1)   # wartet nicht auf Soloist
            assert rig.owntone.volumes == [30]
    run(go())


def test_resync_waits_until_drag_rests():
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE], resync_delay=1.0)
        rig.owntone.player_volume = 62
        async with rig:
            await rig.until(lambda: set_volumes(rig) == [62])
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 100})
            await rig.until(lambda: rig.client._soloist_volume == 100)
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 94})
            await rig.until(lambda: rig.owntone.volumes == [56])
            await rig.fake.push({"type": "volume_changed", "volume": 90})   # weiter gezogen: weiter relativ
            await rig.until(lambda: rig.owntone.volumes == [56, 52])
            for _ in range(10):
                await asyncio.sleep(0.01)
            assert set_volumes(rig) == [62]   # während des Ziehens nicht nachziehen
            rig.clock.t += 1.5
            await rig.until(lambda: set_volumes(rig) == [62, 52])   # danach einmal mit dem letzten Wert
    run(go())


def test_volume_is_persisted_atomically(tmp_path):
    from flex.soloist_client import read_saved_volume, write_saved_volume

    path = tmp_path / "flex_volume"
    assert read_saved_volume(path) is None
    write_saved_volume(path, 62)
    assert path.read_text() == "62\n" and read_saved_volume(path) == 62
    assert not (tmp_path / "flex_volume.tmp").exists()
    write_saved_volume(path, 150)
    assert read_saved_volume(path) == 100
    for bad in ("", "abc", "101", "-1", "4.5", "1000"):
        path.write_text(bad)
        assert read_saved_volume(path) is None
    assert read_saved_volume(None) is None


def test_client_saves_owntone_volume(tmp_path):
    async def go():
        path = tmp_path / "flex_volume"
        rig = Rig([AUTH_ACTIVE, TRACK_STATE], volume_file=path)
        rig.owntone.player_volume = 62
        async with rig:
            await settled(rig, 62)
            assert path.read_text() == "62\n"   # frisch gelesen
            await rig.client.volume(30)
            assert path.read_text() == "30\n"   # eigener Aufruf
            rig.clock.t += 3.0
            await rig.fake.push({"type": "volume_changed", "volume": 45})
            await rig.until(lambda: path.read_text() == "45\n")   # gespiegelt
            rig.owntone.player_volume = 20   # hinter dem Rücken geändert
            rig.clock.t += 10.0
            await rig.client.status()
            assert path.read_text() == "20\n"
    run(go())


def test_unwritable_volume_file_is_ignored(tmp_path):
    async def go():
        rig = Rig([AUTH_ACTIVE, TRACK_STATE], volume_file=tmp_path / "fehlt" / "flex_volume")
        rig.owntone.player_volume = 62
        async with rig:
            await rig.ready()
            rig.clock.t += 10.0
            await rig.client.volume(30)
            assert rig.owntone.volumes == [30]
    run(go())
