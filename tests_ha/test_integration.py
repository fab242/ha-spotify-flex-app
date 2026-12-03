"""Integration test for custom_components/spotify_flex_app against a faked app API.

Run: pytest tests_ha  (needs pytest-homeassistant-custom-component)
"""
from __future__ import annotations

import asyncio
import copy
import time
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, UrlManager
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import mock_component

import custom_components.spotify_flex_app.client  # noqa: E402,F401  (patch target)
from custom_components.spotify_flex_app.client import FlexError
from custom_components.spotify_flex_app.const import VERSION

DOMAIN = "spotify_flex_app"

STATE = {
    "version": "1.1.0",
    "receiver": {"running": True, "logged_in": True, "auth_code": None},
    "web": {"configured": True, "connected": True},
    "player": {"online": True, "playing": True, "paused": False, "stopped": False, "volume": 60,
               "shuffle": False, "repeat": "off",
               "track": {"uri": "spotify:track:T1", "name": "Closer", "artists": "NIN", "album": "Downward",
                         "image": "https://i.scdn.co/x", "position_ms": 1000, "duration_ms": 300000}},
    "speakers": [
        {"id": "111", "name": "Badezimmer", "selected": True, "volume": 40, "needs_pin": False},
        {"id": "222", "name": "Kinderzimmer", "selected": False, "volume": 50, "needs_pin": False},
    ],
    "groups": [{"id": "abcdef123456", "name": "Oben", "speakers": ["111", "222"]}],
    "active_group": None,
}


class FakeApp:
    def __init__(self) -> None:
        self.state = copy.deepcopy(STATE)
        self.calls: list[tuple] = []
        self.fail_dynamics = 0          # so viele POST /api/dynamics scheitern (App nicht erreichbar)

    def _spk(self):
        st = self.state
        sel = {s["id"] for s in st["speakers"] if s["selected"]}
        st["active_group"] = next((g["id"] for g in st["groups"] if set(g["speakers"]) == sel), None)
        return {"speakers": st["speakers"], "groups": st["groups"], "active_group": st["active_group"]}

    async def request(self, method, path, body=None, params=None, timeout=20):
        self.calls.append((method, path, body, params))
        if path == "/api/state":
            self._spk()
            return copy.deepcopy(self.state)
        if path == "/api/speakers" and method == "POST":
            ids = set(body["speakers"])
            for s in self.state["speakers"]:
                s["selected"] = s["id"] in ids
            return self._spk()
        if path.startswith("/api/speakers/"):
            sid = path.rsplit("/", 1)[1]
            for s in self.state["speakers"]:
                if s["id"] == sid:
                    if "selected" in body:
                        s["selected"] = body["selected"]
                    if "volume" in body:
                        s["volume"] = body["volume"]
            return self._spk()
        if path.endswith("/activate"):
            gid = path.split("/")[3]
            g = next(g for g in self.state["groups"] if g["id"] == gid)
            for s in self.state["speakers"]:
                s["selected"] = s["id"] in g["speakers"]
            return self._spk()
        if path.startswith("/api/player/"):
            return {"player": self.state["player"]}
        if path == "/api/play":
            return {"ok": True, "warning": None}
        if path == "/api/lyrics":
            return {"uri": params.get("uri"), "source": "lrclib", "lines": [{"t": 1000, "text": "Hallo Welt",
                    "words": [{"w": "Hallo", "s": 1210, "e": 1500}, {"w": "Welt", "s": 1600, "e": 2100}]}],
                    "text": "", "analysis": "done", "aligned": 1, "total": 1, "exact": True}
        if path == "/api/dynamics" and method == "POST":
            if self.fail_dynamics:
                self.fail_dynamics -= 1
                raise FlexError("Spotify-Flex-App nicht erreichbar (ClientConnectorError).")
            return {"on": bool(body["on"])}
        if path == "/api/lyrics/coverage":
            return {"available": True, "exact": 1, "total": len(body["uris"])}
        if path == "/api/lyrics/play_pending":
            return {"count": 3, "pending": 3, "total": 10, "started": not body.get("dry_run")}
        if path == "/api/browse" and params["node"] == "show:S1":
            return {"node": "show:S1", "title": "Lage der Nation", "context_uri": "spotify:show:S1", "total": 2, "items": [
                {"id": "E1", "uri": "spotify:episode:E1", "type": "episode", "name": "Folge 1", "subtitle": "12. Okt. 2026 · 80 Min. · noch 67 Min.",
                 "playable": True, "expandable": False, "context_uri": "spotify:show:S1", "duration_ms": 4800000,
                 "release_date": "2026-10-12", "resume_ms": 754000, "progress": 0.157, "fully_played": False},
            ], "next_offset": None}
        if path == "/api/browse":
            return {"node": params["node"], "title": "Spotify-Bibliothek", "items": [
                {"id": "playlists", "node": "playlists", "uri": None, "type": "category", "name": "Playlists",
                 "playable": False, "expandable": True},
                {"id": "P1", "node": "playlist:P1", "uri": "spotify:playlist:P1", "type": "playlist",
                 "name": "Fabian", "playable": True, "expandable": True},
                {"id": "T2", "uri": "spotify:track:T2", "type": "track", "name": "Euphoria", "playable": True,
                 "expandable": False, "context_uri": "spotify:playlist:P1"},
            ], "next_offset": 50}
        raise AssertionError(f"unexpected {method} {path}")

    async def state_(self):
        return await self.request("GET", "/api/state")

    async def events(self, on_message, stop, on_connect=None):
        self.on_connect = on_connect
        await stop.wait()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def frontend_stub(hass: HomeAssistant):
    """Manifest hängt von frontend ab (Karte, B3.2); das Paket hass_frontend fehlt in der Testumgebung.

    Der Stub legt die Liste der Zusatzmodule an, die das echte frontend beim Setup anlegt – damit läuft
    frontend.add_extra_js_url unverändert, und die Tests können die eingetragene URL prüfen."""
    mock_component(hass, "frontend")
    hass.data[DATA_EXTRA_MODULE_URL] = UrlManager(lambda *_: None, [])


@pytest.fixture
def fake():
    app = FakeApp()
    with patch(f"custom_components.{DOMAIN}.client.FlexClient.request", side_effect=app.request), \
         patch(f"custom_components.{DOMAIN}.client.FlexClient.state", side_effect=app.state_), \
         patch(f"custom_components.{DOMAIN}.client.FlexClient.events", side_effect=app.events):
        yield app


async def _setup_via_discovery(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HASSIO},
        data=HassioServiceInfo(config={"host": "127.0.0.1", "port": 8099, "token": "x" * 43},
                               name="Spotify Flex", slug="f97c5b11_spotify_flex", uuid="1234"))
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "hassio_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    await hass.async_block_till_done()
    return result["result"]


async def test_discovery_entities_and_grouping(hass: HomeAssistant, fake: FakeApp) -> None:
    entry = await _setup_via_discovery(hass)
    assert entry.state is config_entries.ConfigEntryState.LOADED

    main = hass.states.get("media_player.spotify_flex_player")
    bad = hass.states.get("media_player.badezimmer_spotify_flex")
    kid = hass.states.get("media_player.kinderzimmer_spotify_flex")
    sel = hass.states.get("select.spotify_flex_speaker_group")
    assert main and bad and kid and sel, hass.states.async_entity_ids()
    assert main.state == "playing" and main.attributes["media_title"] == "Closer"
    assert main.attributes["group_members"] == ["media_player.spotify_flex_player",
                                                "media_player.badezimmer_spotify_flex"]
    assert bad.state == "playing" and kid.state == "off"
    assert main.attributes["source_list"] == ["Oben", "Badezimmer", "Kinderzimmer"]
    assert sel.attributes["options"] == ["Aus", "Oben"]
    assert main.attributes["speaker_entities"] == ["media_player.badezimmer_spotify_flex",
                                                   "media_player.kinderzimmer_spotify_flex"]
    assert main.attributes["group_entity"] == "select.spotify_flex_speaker_group"

    # standard HA grouping dialog: join Kinderzimmer to the player
    await hass.services.async_call("media_player", "join", {
        "entity_id": "media_player.spotify_flex_player",
        "group_members": ["media_player.kinderzimmer_spotify_flex"]}, blocking=True)
    assert ("POST", "/api/speakers", {"speakers": ["111", "222"]}, None) in fake.calls
    await hass.async_block_till_done()
    assert hass.states.get("media_player.kinderzimmer_spotify_flex").state == "playing"
    assert hass.states.get("select.spotify_flex_speaker_group").state == "Oben"
    assert hass.states.get("media_player.spotify_flex_player").attributes["source"] == "Oben"

    # unjoin one speaker
    await hass.services.async_call("media_player", "unjoin",
                                   {"entity_id": "media_player.badezimmer_spotify_flex"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("media_player.badezimmer_spotify_flex").state == "off"

    # source = single speaker, then group via select
    await hass.services.async_call("media_player", "select_source", {
        "entity_id": "media_player.spotify_flex_player", "source": "Badezimmer"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("media_player.kinderzimmer_spotify_flex").state == "off"
    await hass.services.async_call("select", "select_option", {
        "entity_id": "select.spotify_flex_speaker_group", "option": "Oben"}, blocking=True)
    assert ("POST", "/api/groups/abcdef123456/activate", {}, None) in fake.calls
    await hass.services.async_call("select", "select_option", {
        "entity_id": "select.spotify_flex_speaker_group", "option": "Aus"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("select.spotify_flex_speaker_group").state == "Aus"

    # transport + speaker volume
    await hass.services.async_call("media_player", "media_pause",
                                   {"entity_id": "media_player.spotify_flex_player"}, blocking=True)
    assert ("POST", "/api/player/pause", {}, None) in fake.calls
    await hass.services.async_call("media_player", "turn_on",
                                   {"entity_id": "media_player.kinderzimmer_spotify_flex"}, blocking=True)
    await hass.services.async_call("media_player", "volume_set", {
        "entity_id": "media_player.kinderzimmer_spotify_flex", "volume_level": 0.3}, blocking=True)
    assert ("POST", "/api/speakers/222", {"volume": 30}, None) in fake.calls

    # play media from browse ids
    await hass.services.async_call("media_player", "play_media", {
        "entity_id": "media_player.spotify_flex_player", "media_content_type": "music",
        "media_content_id": "spotify:track:T2|spotify:playlist:P1"}, blocking=True)
    assert ("POST", "/api/play", {"uri": "spotify:track:T2", "context_uri": "spotify:playlist:P1", "position_ms": None},
            None) in fake.calls
    # Podcast weiterhören: Startposition ";t=<ms>"
    await hass.services.async_call("media_player", "play_media", {
        "entity_id": "media_player.spotify_flex_player", "media_content_type": "music",
        "media_content_id": "spotify:episode:E1|spotify:show:S1;t=754000"}, blocking=True)
    assert ("POST", "/api/play", {"uri": "spotify:episode:E1", "context_uri": "spotify:show:S1", "position_ms": 754000},
            None) in fake.calls


async def test_browse(hass: HomeAssistant, fake: FakeApp) -> None:
    await _setup_via_discovery(hass)
    ent = hass.data["media_player"].get_entity("media_player.spotify_flex_player")
    root = await ent.async_browse_media()
    titles = [c.title for c in root.children]
    assert titles == ["Playlists", "Fabian", "Euphoria", "Mehr …"]
    fabian = root.children[1]
    assert fabian.can_play and fabian.can_expand and fabian.media_content_id.endswith("#spotify:playlist:P1")
    await ent.async_play_media("playlist", fabian.media_content_id)
    assert fake.calls[-1][1:3] == ("/api/play", {"uri": "spotify:playlist:P1", "context_uri": None, "position_ms": None})
    more = await ent.async_browse_media("directory", root.children[-1].media_content_id)
    assert fake.calls[-1][3] == {"node": "root", "offset": 50}
    assert more.title


async def test_rediscovery_updates_token(hass: HomeAssistant, fake: FakeApp) -> None:
    entry = await _setup_via_discovery(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_HASSIO},
        data=HassioServiceInfo(config={"host": "127.0.0.1", "port": 8099, "token": "y" * 43},
                               name="Spotify Flex", slug="f97c5b11_spotify_flex", uuid="1234"))
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"
    assert entry.data["token"] == "y" * 43
    await asyncio.sleep(0)


async def test_card_services(hass: HomeAssistant, fake: FakeApp) -> None:
    """Services the player card uses: search, queue, like, add_to_queue, sleep timer."""
    orig = fake.request

    async def extra(method, path, body=None, params=None, timeout=20):
        if path == "/api/search":
            fake.calls.append((method, path, body, params))
            return {"tracks": {"items": [{"id": "T9", "uri": "spotify:track:T9", "type": "track", "name": "Silence",
                                          "subtitle": "Delerium", "image": None, "playable": True, "expandable": False}]},
                    "albums": {"items": [{"id": "AL1", "uri": "spotify:album:AL1", "type": "album", "name": "Karma",
                                          "subtitle": "Delerium", "playable": True, "expandable": True}]}}
        if path == "/api/queue":
            return {"currently_playing": {"id": "T1", "uri": "spotify:track:T1", "type": "track", "name": "Closer"},
                    "queue": [{"id": "T2", "uri": "spotify:track:T2", "type": "track", "name": "Next one", "image": "x"}]}
        if path == "/api/now/liked":
            return {"uri": "spotify:track:T1", "liked": False}
        if path == "/api/library":
            fake.calls.append((method, path, body, params))
            return {"contains": [True]} if body["action"] == "contains" else {"ok": True}
        if path == "/api/config/eq":
            fake.calls.append((method, path, body, params))
            return {"enabled": bool(body and body.get("enabled", True)), "preset": "rock", "gains": [4.5, 3, -1, -0.5, 2, 4]}
        if path == "/api/player/queue":
            fake.calls.append((method, path, body, params))
            return {"player": fake.state["player"]}
        return await orig(method, path, body, params, timeout)

    with patch(f"custom_components.{DOMAIN}.client.FlexClient.request", side_effect=extra):
        await _setup_via_discovery(hass)
        res = await hass.services.async_call(DOMAIN, "search", {"query": "Delerium", "types": ["track", "album"]},
                                             blocking=True, return_response=True)
        assert [g["type"] for g in res["groups"]] == ["track", "album"]
        assert res["groups"][0]["items"][0]["play_id"] == "spotify:track:T9"
        album = res["groups"][1]["items"][0]
        assert album["browse_id"] == "flex:node:album:AL1@0"
        assert album["play_id"] == "flex:node:album:AL1@0#spotify:album:AL1"

        q = await hass.services.async_call(DOMAIN, "queue", {}, blocking=True, return_response=True)
        assert q["current"]["title"] == "Closer" and q["items"][0]["image"] == "x"

        r = await hass.services.async_call(DOMAIN, "like", {"action": "toggle"}, blocking=True, return_response=True)
        assert r == {"uri": "spotify:track:T1", "liked": True}
        assert ("POST", "/api/library", {"action": "save", "uris": ["spotify:track:T1"]}, None) in fake.calls
        r = await hass.services.async_call(DOMAIN, "like", {"action": "status", "uri": "spotify:track:T5"},
                                           blocking=True, return_response=True)
        assert r["liked"] is True

        await hass.services.async_call(DOMAIN, "add_to_queue", {"uri": "spotify:track:T2"}, blocking=True)
        assert ("POST", "/api/player/queue", {"uri": "spotify:track:T2"}, None) in fake.calls

        r = await hass.services.async_call(DOMAIN, "sleep_timer", {"minutes": 30}, blocking=True, return_response=True)
        assert r["ends_at"]
        await hass.async_block_till_done()
        assert hass.states.get("media_player.spotify_flex_player").attributes["sleep_timer_ends"] == r["ends_at"]
        r = await hass.services.async_call(DOMAIN, "sleep_timer", {"minutes": 0}, blocking=True, return_response=True)
        assert r["ends_at"] is None

        r = await hass.services.async_call(DOMAIN, "equalizer", {}, blocking=True, return_response=True)
        assert r["preset"] == "rock" and ("GET", "/api/config/eq", None, None) in fake.calls
        await hass.services.async_call(DOMAIN, "equalizer", {"preset": "rock"}, blocking=True, return_response=True)
        assert ("PUT", "/api/config/eq", {"preset": "rock"}, None) in fake.calls
        await hass.services.async_call(DOMAIN, "equalizer", {"enabled": False, "gains": [1, 2, 3, 4, 5, 6]},
                                       blocking=True, return_response=True)
        assert ("PUT", "/api/config/eq", {"enabled": False, "gains": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}, None) in fake.calls
        with pytest.raises(Exception):
            await hass.services.async_call(DOMAIN, "equalizer", {"gains": [1, 2]}, blocking=True, return_response=True)


async def test_announce_service(hass: HomeAssistant, fake: FakeApp) -> None:
    """Durchsagen: Links werden absolut gemacht und mit Lautstärke/Gruppe an die App gegeben."""
    orig = fake.request

    async def extra(method, path, body=None, params=None, timeout=20):
        if path.startswith("/api/announce"):
            fake.calls.append((method, path, body, timeout))
            return {"played": len((body or {}).get("items", []))} if path == "/api/announce" else {"stopped": True}
        return await orig(method, path, body, params, timeout)

    await hass.config.async_update(internal_url="http://192.168.0.2:8123")
    with patch(f"custom_components.{DOMAIN}.client.FlexClient.request", side_effect=extra):
        await _setup_via_discovery(hass)
        r = await hass.services.async_call(DOMAIN, "announce", {
            "group": "Wohnzimmer",
            "media": [{"media_content_id": "/local/news/tagesschau.mp3", "volume": 50}, "https://example.org/a.mp3"],
        }, blocking=True, return_response=True)
        assert r == {"played": 2}
        method, path, body, timeout = next(c for c in fake.calls if c[1] == "/api/announce")
        assert body == {"items": [{"url": "http://192.168.0.2:8123/local/news/tagesschau.mp3", "volume": 50},
                                  {"url": "https://example.org/a.mp3", "volume": None}],
                        "group": "Wohnzimmer", "wait": True, "timeout": 900}
        assert timeout == 960
        await hass.services.async_call(DOMAIN, "stop_announcement", {}, blocking=True)
        assert any(c[1] == "/api/announce/stop" for c in fake.calls)
        with pytest.raises(Exception):
            await hass.services.async_call(DOMAIN, "announce", {"media": ["ftp://x/y.mp3"]}, blocking=True, return_response=True)


async def test_audible_position_uses_app_timestamp(hass: HomeAssistant, fake: FakeApp) -> None:
    """The app sends the audible position plus when it measured it; negative = starts later."""
    from homeassistant.util import dt as dt_util

    at = dt_util.utcnow().timestamp() * 1000 - 2000
    fake.state["player"]["track"].update(position_ms=61500, position_at=at, latency_ms=4800)
    await _setup_via_discovery(hass)
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.attributes["media_position"] == 61.5
    assert abs(st.attributes["media_position_updated_at"].timestamp() * 1000 - at) < 5
    assert st.attributes["audio_latency_ms"] == 4800
    assert st.attributes["beat_bpm"] is None                 # noch kein Takt bekannt

    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    new = copy.deepcopy(coordinator.data)
    new["player"]["track"].update(uri="spotify:track:T9", position_ms=-3000, position_at=at)
    coordinator.async_set_updated_data(new)
    await hass.async_block_till_done()
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.attributes["media_position"] == 0
    assert abs(st.attributes["media_position_updated_at"].timestamp() * 1000 - (at + 3000)) < 5


async def test_speaker_rename_updates_device(hass: HomeAssistant, fake: FakeApp) -> None:
    from homeassistant.helpers import device_registry as dr

    await _setup_via_discovery(hass)
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    new = copy.deepcopy(coordinator.data)
    new["speakers"][0]["name"] = "Bad unten"
    coordinator.async_set_updated_data(new)
    await hass.async_block_till_done()
    dev = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "speaker_111")})
    assert dev.name == "Bad unten"


async def test_browse_service_for_card(hass: HomeAssistant, fake: FakeApp) -> None:
    await _setup_via_discovery(hass)
    root = await hass.services.async_call(DOMAIN, "browse", {}, blocking=True, return_response=True)
    assert root["items"][0]["browse_id"] == "flex:node:playlists@0" and root["items"][0]["play_id"] is None
    assert root["items"][1]["play_id"] == "flex:node:playlist:P1@0#spotify:playlist:P1"
    assert root["items"][2]["play_id"] == "spotify:track:T2|spotify:playlist:P1"
    assert root["next"] == "flex:node:root@50"
    show = await hass.services.async_call(DOMAIN, "browse", {"node": "flex:node:show:S1@0#spotify:show:S1"},
                                          blocking=True, return_response=True)
    ep = show["items"][0]
    assert show["context_uri"] == "spotify:show:S1" and show["next"] is None
    assert ep["subtitle"].startswith("12. Okt. 2026") and ep["resume_ms"] == 754000 and ep["progress"] == 0.157
    assert ep["play_id"] == "spotify:episode:E1|spotify:show:S1"


async def test_lyrics_services(hass: HomeAssistant, fake: FakeApp) -> None:
    await _setup_via_discovery(hass)
    r = await hass.services.async_call(DOMAIN, "lyrics", {"uri": "spotify:track:T1", "title": "Lied", "duration_ms": 200000},
                                       blocking=True, return_response=True)
    assert r["exact"] and r["lines"][0]["words"][1]["s"] == 1600
    assert fake.calls[-1][1] == "/api/lyrics" and fake.calls[-1][3]["duration_ms"] == "200000"
    r = await hass.services.async_call(DOMAIN, "lyrics_coverage", {"uris": ["spotify:track:T1", "spotify:track:T2"]},
                                       blocking=True, return_response=True)
    assert r == {"available": True, "exact": 1, "total": 2}


async def test_lyrics_play_pending_service(hass: HomeAssistant, fake: FakeApp) -> None:
    await _setup_via_discovery(hass)
    r = await hass.services.async_call(DOMAIN, "lyrics_play_pending", {"context_uri": "spotify:playlist:P1abcdefgh"},
                                       blocking=True, return_response=True)
    assert r == {"count": 3, "pending": 3, "total": 10, "started": True}
    assert ("POST", "/api/lyrics/play_pending", {"context_uri": "spotify:playlist:P1abcdefgh", "dry_run": False}, None) in fake.calls


async def test_beat_attributes_from_app(hass: HomeAssistant, fake: FakeApp) -> None:
    """Takt aus der App-Analyse wird als Attribut durchgereicht (ohne Recorder)."""
    fake.state["player"]["track"].update(beats={"bpm": 123.4, "offset_ms": 210, "confidence": 0.8,
                                                "covered_ms": 45000})
    await _setup_via_discovery(hass)
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.attributes["beat_bpm"] == 123.4
    assert st.attributes["beat_offset_ms"] == 210
    assert st.attributes["beat_confidence"] == 0.8


# ---------------------------------------------------------------- B3.1: Anker-Abo und Uhrabgleich

SERVICES = ("announce", "stop_announcement", "search", "queue", "lyrics", "lyrics_coverage", "lyrics_play_pending",
            "set_lyrics", "browse", "add_to_queue", "like", "sleep_timer", "equalizer")


def _anchor(seq: int, uri: str = "spotify:track:T1", heard_ms: int = 30000, wall_ms: int | None = None,
            playing: bool = True) -> dict:
    """So sieht Anchor.as_dict() der App aus."""
    return {"track_uri": uri, "heard_ms": heard_ms, "mono_ns": 123_000_000 + seq, "playing": playing, "seq": seq,
            "wall_ms": int(time.time() * 1000) if wall_ms is None else wall_ms, "offset_ms": 0}


def _coord(hass: HomeAssistant):
    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data


def _dynamics_calls(fake: FakeApp) -> list:
    return [c[2] for c in fake.calls if c[1] == "/api/dynamics"]


async def test_entities_and_services_unchanged(hass: HomeAssistant, fake: FakeApp) -> None:
    await _setup_via_discovery(hass)
    assert hass.states.get("media_player.spotify_flex_player")
    for service in SERVICES:
        assert hass.services.has_service(DOMAIN, service), service


async def test_announce_schema_unchanged(hass: HomeAssistant, fake: FakeApp) -> None:
    orig = fake.request

    async def extra(method, path, body=None, params=None, timeout=20):
        if path == "/api/announce":
            fake.calls.append((method, path, body, timeout))
            return {"played": len(body["items"])}
        return await orig(method, path, body, params, timeout)

    with patch(f"custom_components.{DOMAIN}.client.FlexClient.request", side_effect=extra):
        await _setup_via_discovery(hass)
        r = await hass.services.async_call(DOMAIN, "announce", {
            "media": ["https://example.org/a.mp3"], "group": "Wohnzimmer", "wait": True, "timeout": 60,
        }, blocking=True, return_response=True)
    assert r == {"played": 1}
    body = next(c[2] for c in fake.calls if c[1] == "/api/announce")
    assert (body["group"], body["wait"], body["timeout"]) == ("Wohnzimmer", True, 60)


async def test_position_from_anchor(hass: HomeAssistant, fake: FakeApp) -> None:
    await _setup_via_discovery(hass)
    t = int(time.time() * 1000) - 1500
    await _coord(hass)._on_message({"type": "anchor", "data": _anchor(7, heard_ms=30000, wall_ms=t)})
    await hass.async_block_till_done()
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.attributes["media_position"] == 30
    assert abs(st.attributes["media_position_updated_at"].timestamp() * 1000 - t) < 1


async def test_subscribe_gets_current_anchor_then_updates(hass: HomeAssistant, fake: FakeApp, hass_ws_client) -> None:
    fake.state["player"].update(playing=False, paused=True)
    await _setup_via_discovery(hass)
    coordinator = _coord(hass)
    await coordinator._on_message({"type": "anchor", "data": _anchor(5, heard_ms=42000, playing=False)})
    client = await hass_ws_client(hass)

    await client.send_json({"id": 1, "type": f"{DOMAIN}/ping"})
    msg = await client.receive_json()
    assert msg["success"] and abs(msg["result"]["server_ms"] - time.time() * 1000) < 2000

    await client.send_json({"id": 2, "type": f"{DOMAIN}/subscribe"})
    msg = await client.receive_json()
    assert msg["id"] == 2 and msg["success"]
    first = await client.receive_json()
    assert first["type"] == "event" and first["id"] == 2
    assert first["event"]["anchor"]["playing"] is False
    assert first["event"]["anchor"]["heard_ms"] == 42000
    assert first["event"]["track_uri"] == "spotify:track:T1"

    await coordinator._on_message({"type": "anchor", "data": _anchor(6, uri="spotify:track:T2", heard_ms=0)})
    nxt = await client.receive_json()
    assert nxt["event"]["track_uri"] == "spotify:track:T2"
    assert nxt["event"]["anchor"]["seq"] > first["event"]["anchor"]["seq"]
    # ohne Wunsch keine Dynamik
    assert _dynamics_calls(fake) == []


async def test_dynamics_toggled_by_subscribers(hass: HomeAssistant, fake: FakeApp, hass_ws_client) -> None:
    await _setup_via_discovery(hass)
    coordinator = _coord(hass)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/subscribe", "dynamics": True})
    assert (await client.receive_json())["success"]
    first = await client.receive_json()
    assert "anchor" in first["event"]
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}]

    frame = {"track_id": "T1", "valid": True, "frame_ms": 1000, "bass_energy": 184, "energy": 151,
             "onset_strength": 208, "sampled_at_ms": int(time.time() * 1000)}
    await coordinator._on_message({"type": "dynamics", "data": frame})
    ev = await client.receive_json()
    assert ev["id"] == 1 and ev["event"] == {"dynamics": frame}

    # App neu verbunden (nach Neustart ist Dynamik aus): Wunsch erneut senden
    await fake.on_connect()
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}, {"on": True}]

    await client.send_json({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}, {"on": True}, {"on": False}]


async def test_no_dynamics_attributes(hass: HomeAssistant, fake: FakeApp) -> None:
    fake.state["player"]["track"].update(
        beats={"bpm": 123.4, "offset_ms": 210, "confidence": 0.8},
        dynamics={"track_id": "T1", "valid": True, "frame_ms": 1000, "bass_energy": 184,
                  "sampled_at_ms": int(time.time() * 1000)})
    await _setup_via_discovery(hass)
    await _coord(hass)._on_message({"type": "dynamics", "data": {"track_id": "T1", "valid": True, "bass_energy": 9}})
    await hass.async_block_till_done()
    st = hass.states.get("media_player.spotify_flex_player")
    assert not [k for k in st.attributes if k.startswith("dynamics_")]
    assert st.attributes["beat_bpm"] == 123.4


async def test_dynamics_off_only_after_last_subscriber(hass: HomeAssistant, fake: FakeApp, hass_ws_client) -> None:
    await _setup_via_discovery(hass)
    client = await hass_ws_client(hass)
    for sub_id in (1, 2):
        await client.send_json({"id": sub_id, "type": f"{DOMAIN}/subscribe", "dynamics": True})
        assert (await client.receive_json())["success"]
        await client.receive_json()                       # erstes Anker-Ereignis
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}]

    await client.send_json({"id": 3, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}]       # Abo 2 will noch Dynamik

    await client.send_json({"id": 4, "type": "unsubscribe_events", "subscription": 2})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}, {"on": False}]


async def test_dynamics_off_when_connection_closes(hass: HomeAssistant, fake: FakeApp, hass_ws_client) -> None:
    await _setup_via_discovery(hass)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/subscribe", "dynamics": True})
    assert (await client.receive_json())["success"]
    await client.receive_json()
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}]

    await client.close()                                  # ohne unsubscribe_events
    for _ in range(20):
        await hass.async_block_till_done()
        if len(_dynamics_calls(fake)) == 2:
            break
        await asyncio.sleep(0.01)
    assert _dynamics_calls(fake) == [{"on": True}, {"on": False}]


async def test_dynamics_failure_healed_on_next_update(hass: HomeAssistant, fake: FakeApp, hass_ws_client,
                                                      caplog) -> None:
    await _setup_via_discovery(hass)
    coordinator = _coord(hass)
    fake.fail_dynamics = 1
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/subscribe", "dynamics": True})
    assert (await client.receive_json())["success"]
    await client.receive_json()
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}]       # gescheitert
    warnings = [r for r in caplog.records if r.levelname == "WARNING" and "Live-Dynamik" in r.getMessage()]
    assert len(warnings) == 1

    await coordinator.async_refresh()                     # reguläre Aktualisierung heilt
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}, {"on": True}]
    await coordinator.async_refresh()                     # danach nichts Doppeltes
    await hass.async_block_till_done()
    assert _dynamics_calls(fake) == [{"on": True}, {"on": True}]


async def test_paused_anchor_does_not_advance(hass: HomeAssistant, fake: FakeApp) -> None:
    fake.state["player"].update(playing=False, paused=True)
    await _setup_via_discovery(hass)
    coordinator = _coord(hass)
    t = int(time.time() * 1000)
    await coordinator._on_message({"type": "anchor", "data": _anchor(3, heard_ms=42000, wall_ms=t - 5000,
                                                                     playing=False)})
    await hass.async_block_till_done()
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.state == "paused" and st.attributes["media_position"] == 42
    # später neuer Anker in der Pause: gleiche Position, nur neuer Zeitstempel
    await coordinator._on_message({"type": "anchor", "data": _anchor(4, heard_ms=42000, wall_ms=t, playing=False)})
    await hass.async_block_till_done()
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.state == "paused" and st.attributes["media_position"] == 42


async def test_periodic_anchor_keeps_position_stamp(hass: HomeAssistant, fake: FakeApp) -> None:
    """Ein Anker, der die laufende Position nur bestätigt, stempelt nicht neu und schreibt keinen Zustand;
    Sprung (Seek) und Pause schon."""
    await _setup_via_discovery(hass)
    coordinator, eid = _coord(hass), "media_player.spotify_flex_player"
    t = int(time.time() * 1000) - 2000
    await coordinator._on_message({"type": "anchor", "data": _anchor(7, heard_ms=30000, wall_ms=t)})
    await hass.async_block_till_done()
    stamp = hass.states.get(eid).attributes["media_position_updated_at"]
    events = []
    unsub = hass.bus.async_listen("state_changed", lambda e: events.append(e) if e.data["entity_id"] == eid else None)

    # periodischer Anker 2 s später, gleiche Bahn (+40 ms Abweichung, unter 250 ms)
    t2 = t + 2000
    await coordinator._on_message({"type": "anchor", "data": _anchor(8, heard_ms=32040, wall_ms=t2)})
    await hass.async_block_till_done()
    st = hass.states.get(eid)
    assert st.attributes["media_position_updated_at"] == stamp
    assert st.attributes["media_position"] == 30
    assert events == []

    # Seek: neuer Stempel, neue Position
    await coordinator._on_message({"type": "anchor", "data": _anchor(9, heard_ms=90000, wall_ms=t2 + 100)})
    await hass.async_block_till_done()
    st = hass.states.get(eid)
    assert st.attributes["media_position"] == 90
    assert st.attributes["media_position_updated_at"] != stamp
    assert len(events) == 1
    stamp = st.attributes["media_position_updated_at"]

    # Pause an derselben Stelle: neuer Stempel (Position steht jetzt)
    await coordinator._on_message({"type": "anchor", "data": _anchor(10, heard_ms=90200, wall_ms=t2 + 300,
                                                                     playing=False)})
    await hass.async_block_till_done()
    st = hass.states.get(eid)
    assert st.attributes["media_position"] == 90.2
    assert st.attributes["media_position_updated_at"] != stamp
    assert len(events) == 2
    unsub()


async def test_anchor_without_position_falls_back_to_status(hass: HomeAssistant, fake: FakeApp) -> None:
    at = int(time.time() * 1000) - 1000
    fake.state["player"]["track"].update(position_ms=12000, position_at=at)
    await _setup_via_discovery(hass)
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.attributes["media_position"] == 12          # noch kein Anker
    await _coord(hass)._on_message({"type": "anchor", "data": _anchor(1, heard_ms=None)})
    await hass.async_block_till_done()
    st = hass.states.get("media_player.spotify_flex_player")
    assert st.attributes["media_position"] == 12
    assert abs(st.attributes["media_position_updated_at"].timestamp() * 1000 - at) < 1


async def test_card_served(hass: HomeAssistant, fake: FakeApp, hass_client) -> None:
    """B3.2: Die mitgelieferte Karte liegt unter dem versionierten Pfad und ist als Frontend-Modul eingetragen."""
    await _setup_via_discovery(hass)
    url = f"/spotify_flex_app/card/{VERSION}/spotify-flex-flow-card.js"
    assert url in hass.data[DATA_EXTRA_MODULE_URL].urls
    client = await hass_client()
    resp = await client.get(url)
    assert resp.status == 200
    assert "javascript" in resp.headers["Content-Type"]
    assert resp.headers.get("Cache-Control")  # cache_headers=True: versionierter Pfad darf lange gecacht werden
    body = await resp.text()
    assert 'customElements.define("spotify-flex-flow-card", SpotifyFlexFlowCard)' in body
    # die Teilmodule liegen relativ daneben
    for name in ("card.js", "player.js", "lyrics.js", "library.js", "speakers.js", "editor.js", "sync.js"):
        part = await client.get(f"/spotify_flex_app/card/{VERSION}/{name}")
        assert part.status == 200 and "javascript" in part.headers["Content-Type"], name
