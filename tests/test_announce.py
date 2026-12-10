import asyncio

import pytest

from flex import announce
from flex.announce import AnnounceError, Announcer


class FakeOwnTone:
    def __init__(self, play_for=0.3):
        self.outs = [{"id": "1", "name": "L", "selected": True, "volume": 60},
                     {"id": "2", "name": "R", "selected": True, "volume": 55},
                     {"id": "3", "name": "Bad", "selected": False, "volume": 40}]
        self.log, self.play_for, self.until = [], play_for, 0.0

    async def outputs(self):
        return [dict(o) for o in self.outs]

    async def set_output(self, oid, volume=None, selected=None, **_):
        playing = asyncio.get_running_loop().time() < self.until
        self.log.append(("vol", oid, volume) if selected is None else ("sel", oid, selected, volume, playing))
        for o in self.outs:
            if o["id"] == oid and volume is not None:
                o["volume"] = volume
            if o["id"] == oid and selected is not None:
                o["selected"] = selected

    async def play_url(self, url):
        self.log.append(("play", url, {o["id"]: o["volume"] for o in self.outs if o["selected"]}))
        self.until = asyncio.get_running_loop().time() + self.play_for

    async def append_url(self, url):
        self.log.append(("append", url, {o["id"]: o["volume"] for o in self.outs if o["selected"]}))
        self.until = max(self.until, asyncio.get_running_loop().time()) + self.play_for

    async def player(self):
        return {"state": "play" if asyncio.get_running_loop().time() < self.until else "stop"}

    async def stop(self):
        self.log.append(("stop",)); self.until = 0

    async def clear_queue(self):
        self.log.append(("clear",))


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(announce, "POLL", 0.05)
    monkeypatch.setattr(announce, "START_TIMEOUT", 0.5)


def make(ot):
    calls = []

    async def pause():
        calls.append("pause")

    async def group(name):
        calls.append(("group", name))

    return Announcer(ot, pause, group), calls


def test_items_validation():
    assert announce._items("http://x/a.mp3") == [{"url": "http://x/a.mp3", "volume": None}]
    assert announce._items([{"url": "https://x/b", "volume": "35"}])[0]["volume"] == 35
    for bad in ([], "media-source://tts/x", [{"url": "ftp://x"}], [{"url": "http://x", "volume": "laut"}]):
        with pytest.raises(AnnounceError):
            announce._items(bad)


def test_plays_in_order_with_volume_and_restores():
    async def run():
        ot = FakeOwnTone()
        an, calls = make(ot)
        res = await an.play([{"url": "http://h/tts.wav", "volume": 35}, {"url": "http://h/news.mp3", "volume": 50}], group="Wohnzimmer")
        assert res == {"played": 2}
        plays = [x for x in ot.log if x[0] == "play"]
        assert [p[1] for p in plays] == ["http://h/tts.wav", "http://h/news.mp3"]
        assert plays[0][2] == {"1": 35, "2": 35} and plays[1][2] == {"1": 50, "2": 50}
        assert {o["id"]: o["volume"] for o in ot.outs} == {"1": 60, "2": 55, "3": 40}  # restored
        assert calls == [("group", "Wohnzimmer"), "pause"] and not an.active
    asyncio.run(run())


def test_unreachable_url_errors_and_restores():
    async def run():
        ot = FakeOwnTone(play_for=0)  # never starts
        an, _ = make(ot)
        with pytest.raises(AnnounceError):
            await an.play([{"url": "http://h/missing.mp3", "volume": 20}])
        assert {o["id"]: o["volume"] for o in ot.outs}["1"] == 60 and not an.active
    asyncio.run(run())


def test_stop_cancels_and_restores():
    async def run():
        ot = FakeOwnTone(play_for=5)
        an, _ = make(ot)
        await an.play([{"url": "http://h/news.mp3", "volume": 50}], wait=False)
        await asyncio.sleep(0.2)
        assert an.active and an.state()["current"]["url"] == "http://h/news.mp3"
        await an.stop()
        assert ("stop",) in ot.log and ("clear",) in ot.log
        assert not an.active and {o["id"]: o["volume"] for o in ot.outs}["1"] == 60
    asyncio.run(run())


class CrashingOwnTone(FakeOwnTone):
    """OwnTone stürzt beim ersten Abspielen ab und ist kurz nicht erreichbar."""

    def __init__(self):
        super().__init__(play_for=0.2)
        self.down_until = 0.0
        self.crashed = False

    def _check(self):
        if asyncio.get_running_loop().time() < self.down_until:
            raise announce.SpotifyError("OwnTone nicht erreichbar (ClientConnectorError).")

    async def outputs(self):
        self._check()
        return await super().outputs()

    async def play_url(self, url):
        self._check()
        if not self.crashed:
            self.crashed = True
            self.down_until = asyncio.get_running_loop().time() + 0.3
            raise announce.SpotifyError("OwnTone nicht erreichbar (ServerDisconnectedError).")
        await super().play_url(url)

    async def set_output(self, oid, volume=None, **kw):
        self._check()
        await super().set_output(oid, volume=volume, **kw)


def test_owntone_crash_is_retried_once(monkeypatch):
    monkeypatch.setattr(announce, "OWNTONE_RESTART", 3.0)

    async def run():
        ot = CrashingOwnTone()
        an, calls = make(ot)
        res = await an.play([{"url": "http://h/news.wav", "volume": 40}], group="Wohnzimmer")
        assert res == {"played": 1}
        assert [x[1] for x in ot.log if x[0] == "play"] == ["http://h/news.wav"]
        assert calls.count(("group", "Wohnzimmer")) == 2  # Gruppe nach dem Neustart wieder eingeschaltet
        assert {o["id"]: o["volume"] for o in ot.outs} == {"1": 60, "2": 55, "3": 40}
    asyncio.run(run())


def test_media_prep_converts_streamed_wav_and_serves_clean_mp3(tmp_path):
    import io
    import shutil
    import wave

    from aiohttp import web
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg fehlt")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:  # 1 s Stille
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(b"\0\0" * 22050)
    data = bytearray(buf.getvalue())
    data[40:44] = b"\xff\xff\xff\xff"  # wie ein TTS-Stream: Länge unbekannt

    async def run():
        async def tts(_req):  # chunked, ohne Content-Length – wie /api/tts_proxy
            resp = web.StreamResponse(headers={"Content-Type": "audio/x-wav"})
            await resp.prepare(_req)
            await resp.write(bytes(data))
            await resp.write_eof()
            return resp

        async def mp3(_req):
            return web.Response(body=b"ID3fake-mp3", content_type="audio/mpeg")

        app = web.Application()
        app.router.add_get("/tts.wav", tts)
        app.router.add_get("/news.mp3", mp3)
        app.router.add_get("/gone", lambda r: web.Response(status=404))
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as s:
            prep = announce.MediaPrep(s, "http://127.0.0.1:8099", tmp_path)
            local = await prep(f"http://127.0.0.1:{port}/tts.wav")
            name = local.rsplit("/", 1)[1]
            assert local.startswith("http://127.0.0.1:8099/announce-media/") and name.endswith(".mp3")
            path = prep.path(name)
            assert path and path.stat().st_size > 1000
            assert sorted(p.suffix for p in tmp_path.iterdir()) == [".mp3"]  # Rohdatei entfernt
            same = await prep(f"http://127.0.0.1:{port}/news.mp3")  # fertige MP3: unverändert
            assert prep.path(same.rsplit("/", 1)[1]).read_bytes() == b"ID3fake-mp3"
            with pytest.raises(AnnounceError):
                await prep(f"http://127.0.0.1:{port}/gone")
            prep.cleanup(local)
            assert prep.path(name) is None and prep.path("../etc/passwd") is None
        await runner.cleanup()
    import aiohttp
    asyncio.run(run())


def test_same_volume_items_are_queued_gapless_and_prepared_in_parallel():
    async def run():
        ot = FakeOwnTone(play_for=0.4)
        started = []

        class Prep:
            async def __call__(self, url):
                started.append((url, asyncio.get_running_loop().time()))
                await asyncio.sleep(0.15 if "news" in url else 0.05)
                return "http://127.0.0.1:8099/announce-media/" + ("b" if "news" in url else "a") * 32 + ".mp3"

            def cleanup(self, local):
                started.append(("cleanup", local[-36:]))

        an = Announcer(ot, lambda: asyncio.sleep(0), lambda g: asyncio.sleep(0), Prep())
        res = await an.play([{"url": "http://h/tts", "volume": 40}, {"url": "http://h/news.wav", "volume": 40}])
        assert res == {"played": 2}
        kinds = [x[0] for x in ot.log if x[0] in ("play", "append")]
        assert kinds == ["play", "append"], ot.log           # Tagesschau hängt ohne Neustart an
        t = [ts for u, ts in started if u.startswith("http://h/")]
        assert abs(t[1] - t[0]) < 0.05                          # beide sofort vorbereitet
        assert sum(1 for x in started if x[0] == "cleanup") == 2
    asyncio.run(run())


class DropsRightSpeaker(FakeOwnTone):
    """OwnTone wählt „R“ `delay` s nach dem Start ab (AirPlay-Pairing-Fehler), beim ersten oder bei jedem Start."""
    def __init__(self, delay=0.0, every_time=False, **kw):
        super().__init__(**kw)
        self.delay, self.every_time, self.drops = delay, every_time, 0

    def _drop(self):
        for o in self.outs:
            if o["id"] == "2":
                o["selected"] = False

    async def play_url(self, url):
        await super().play_url(url)
        if self.every_time or self.drops == 0:
            self.drops += 1
            asyncio.get_running_loop().call_later(self.delay, self._drop)


def selected(ot):
    return {o["id"] for o in ot.outs if o["selected"]}


def test_speaker_dropped_at_start_is_reselected_while_playing(monkeypatch):
    monkeypatch.setattr(announce, "RECHECK_AFTER", 10.0)       # nur die Startprüfung kann es richten
    async def run():
        ot = DropsRightSpeaker(delay=0.0, play_for=0.6)
        an, _ = make(ot)
        res = await an.play([{"url": "http://h/a.mp3", "volume": 30}], group="Wohnzimmer")
        assert res == {"played": 1}
        sels = [x for x in ot.log if x[0] == "sel"]
        assert sels[0][:4] == ("sel", "2", True, 30) and sels[0][4] is True     # mit Durchsage-Lautstärke, während der Wiedergabe
        assert selected(ot) == {"1", "2"}                                       # „Bad“ bleibt aus
        assert {o["id"]: o["volume"] for o in ot.outs} == {"1": 60, "2": 55, "3": 40}
    asyncio.run(run())


def test_speaker_dropped_shortly_after_start_is_reselected_by_recheck(monkeypatch):
    monkeypatch.setattr(announce, "RECHECK_AFTER", 0.4)
    async def run():
        ot = DropsRightSpeaker(delay=0.2, play_for=1.0)         # nach der Startprüfung, vor der Zweitprüfung
        an, _ = make(ot)
        await an.play([{"url": "http://h/a.mp3", "volume": 30}])
        sels = [x for x in ot.log if x[0] == "sel"]
        assert sels and sels[0][:4] == ("sel", "2", True, 30) and sels[0][4] is True   # noch während der Wiedergabe
        assert selected(ot) == {"1", "2"}
    asyncio.run(run())


def test_selection_is_restored_after_announcement_if_dropped_late(monkeypatch):
    monkeypatch.setattr(announce, "RECHECK_AFTER", 10.0)       # keine Zweitprüfung
    async def run():
        ot = DropsRightSpeaker(delay=0.3, play_for=0.5)         # nach der Startprüfung, kurz vor Ende
        an, _ = make(ot)
        await an.play([{"url": "http://h/a.mp3", "volume": 30}])
        sels = [x for x in ot.log if x[0] == "sel"]
        assert sels and sels[-1][4] is False                    # erst nach der Durchsage wieder gewählt
        assert sels[-1][:4] == ("sel", "2", True, 55)           # mit der gemerkten Lautstärke
        assert selected(ot) == {"1", "2"}
    asyncio.run(run())


def test_unselected_speakers_are_never_added():
    async def run():
        ot = FakeOwnTone()
        an, _ = make(ot)
        await an.play([{"url": "http://h/a.mp3", "volume": 30}])
        assert selected(ot) == {"1", "2"} and not [x for x in ot.log if x[0] == "sel"]
    asyncio.run(run())
