import asyncio
import os
import struct
import time

import pytest

from flex import lyricsync as L

RATE = L.RATE


class Clock:
    """Empfänger-Status wie go-librespot: Position läuft mit der Wanduhr."""

    def __init__(self, uri="spotify:track:AAAAAAAAAAAAAAAAAAAAAA", pos=0.0):
        self.uri, self.pos0, self.t0 = uri, pos, time.time()
        self.paused = False

    def seek(self, pos):
        self.pos0, self.t0 = pos, time.time()

    def __call__(self):
        pos = self.pos0 + (time.time() - self.t0) * 1000
        st = {"paused": self.paused, "stopped": False,
              "track": {"uri": self.uri, "position": int(pos), "name": "Lied", "artist_names": ["Band"],
                        "album_name": "Album", "duration": 200000}}
        return st, time.time()


class FakeAligner:
    url = "http://nuc:8770"
    available = True
    last_error = None

    def __init__(self, done=False, result=None):
        self.calls, self.done, self.result = [], done, result

    async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20, missing=None):
        self.calls.append((method, path, json_body, len(data) if data else None, params))
        if path.endswith("/start"):
            return {"state": "done"} if self.done else {"state": "started"}
        if method == "GET":
            return self.result
        if path == "/lookup":
            return {"tracks": {"AAAAAAAAAAAAAAAAAAAAAA": {"complete": True, "aligned": 5, "total": 5}}}
        return {"ok": True}


class FakeLyrics:
    def __init__(self, lines):
        self.lines = lines

    async def fetch(self, uri, title, artist, album, duration_ms):
        await asyncio.sleep(0.05)
        return {"lines": self.lines, "text": "", "source": "lrclib"}


LINES = [{"t": 1000, "text": "Ich geh nach Haus"}, {"t": 4000, "text": "und du bleibst hier"}]


def test_parse_lrc():
    raw = "[00:01.50]Ich geh <00:02.00>nach Haus\n[00:04.00][01:04.00]Refrain\n[00:05.00]\nkein Zeitstempel"
    assert L.parse_lrc(raw) == [{"t": 1500, "text": "Ich geh nach Haus"}, {"t": 4000, "text": "Refrain"},
                                {"t": 64000, "text": "Refrain"}]


async def _wait(clock, seconds):
    """Echte Wartezeit, ohne dass die simulierte Wiedergabe weiterläuft (dort fließt Audio ja durchgehend)."""
    t = time.time()
    await asyncio.sleep(seconds)
    clock.t0 += time.time() - t


def _pump(sync, clock, seconds, start_index, frames=1020, queued=0, capture_age_ms=None):
    """Abzweig-Nachrichten im Takt der Echtzeit (beschleunigt: Uhr wird mitgeschoben)."""
    idx = start_index
    n = int(seconds * RATE / frames)
    for _ in range(n):
        clock.t0 -= frames / RATE      # Wanduhr „läuft“ um die Nachrichtendauer weiter
        captured = time.monotonic_ns() - round(capture_age_ms * 1_000_000) if capture_age_ms is not None else None
        sync.on_audio(idx, b"\0" * frames * 4, queued, captured)
        idx += frames
    return idx


def test_positions_mapped_exactly_and_seek_starts_new_section():
    async def run():
        clock = Clock(pos=0.0)
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        idx = _pump(sync, clock, 0.5, start_index=5_000_000)     # Titel startet, Start läuft noch
        await _wait(clock, 0.15)                                  # Liedtext + Start fertig
        assert sync.feed.state == "active"
        idx = _pump(sync, clock, 25.0, start_index=idx)
        audio = [i for i in sent if i[0] == "audio"]
        assert len(audio) >= 2
        # erstes Stück beginnt bei Titelposition ~0 (nicht beim Probenzähler 5 Mio.)
        # ... plus Limiter-Verzögerung und Blocklänge, bis OwnTone den Block liest
        assert abs(audio[0][2][0] - (L.LA_FRAMES + 1020) * 1000 / RATE) <= 15, audio[0][2][0]
        ahead = (L.LA_FRAMES + 1020) * 1000 / RATE
        assert abs(audio[1][2][0] - 500 - ahead) <= 45, audio[1][2][0]   # Wanduhr: Spielraum für langsame Testläufe
        clock.seek(120000)                                        # gespult auf 2:00
        sent.clear()
        _pump(sync, clock, 12.0, start_index=idx)
        pos = [i[2][0] for i in sent if i[0] == "audio"]
        assert any(abs(p - 120000 - ahead) <= 60 for p in pos), pos  # nach Seek exakt bei 2:00
    asyncio.run(run())


def test_audio_before_start_is_held_and_delivered():
    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, clock, 10.5, start_index=0)                  # 10 s kommen, bevor Liedtext da ist
        assert not [s for s in sent if s[0] == "audio"] and sync.feed.held
        await asyncio.sleep(0.15)
        assert [s for s in sent if s[0] == "audio"] and not sync.feed.held
    asyncio.run(run())


def test_no_lyrics_or_already_done_means_nothing_is_sent():
    async def run():
        for lyr, al in ((FakeLyrics([]), FakeAligner()), (FakeLyrics(LINES), FakeAligner(done=True))):
            clock = Clock()
            sync = L.LyricSync(None, lyr, al, clock)
            sent = []
            sync._post = lambda item: sent.append(item)
            _pump(sync, clock, 0.3, 0)
            await asyncio.sleep(0.15)
            _pump(sync, clock, 12, 20000)
            assert not [s for s in sent if s[0] == "audio"]
            assert "AAAAAAAAAAAAAAAAAAAAAA" in sync.skip
    asyncio.run(run())


def test_track_change_finishes_previous():
    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        idx = _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        idx = _pump(sync, clock, 5, idx)
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, idx)
        assert ("finish", "AAAAAAAAAAAAAAAAAAAAAA", None) in sent
        assert sync.feed.track_id == "BBBBBBBBBBBBBBBBBBBBBB"
    asyncio.run(run())


def test_for_track_merges_exact_words_only_for_same_text():
    async def run():
        res = {"lines": [{"text": "Ich geh nach Haus", "words": [{"w": "Ich", "s": 1210, "e": 1400}]},
                         {"text": "und du bleibst hier", "words": None}],
               "aligned": 1, "total": 2, "complete": False}
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(result=res), Clock())
        out = await sync.for_track("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "Lied", "Band", None, 200000)
        assert out["lines"][0]["words"][0]["s"] == 1210 and "words" not in out["lines"][1]
        assert out["analysis"] == "running" and out["aligned"] == 1
        res["lines"][0]["text"] = "anderer Text"
        out = await sync.for_track("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "Lied", "Band", None, 200000)
        assert "words" not in out["lines"][0]
        cov = await sync.coverage(["spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "spotify:episode:X"])
        assert cov["exact"] == 1 and cov["total"] == 1
    asyncio.run(run())


def test_reads_real_fifo_messages(tmp_path):
    async def run():
        path = str(tmp_path / "tap.raw")
        got = []
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), Clock(), tap_path=path)
        sync.on_audio = lambda idx, pcm, queued=0: got.append((idx, len(pcm)))
        task = asyncio.ensure_future(sync._read_tap())
        await asyncio.sleep(0.2)
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)          # wie flex-eq
        for i in range(3):
            os.write(fd, struct.pack("<4sIQI", b"FXT2", 1019, i * 1019, 0) + b"\1" * 4076)
        os.close(fd)
        await asyncio.sleep(0.3)
        task.cancel()
        assert got == [(0, 4076), (1019, 4076), (2038, 4076)]
    asyncio.run(run())


def test_pipe_to_owntone_is_accounted_for():
    """Ein Block, der beim Abgreifen noch hinter 64 KB in der Pipe zu OwnTone steht, wird erst ~0,37 s
    später gehört – genau so viel später muss seine Titelposition liegen (Uhr der Kachel = OwnTone)."""
    async def run():
        res = {}
        for queued in (0, 65536):
            clock = Clock(pos=0.0)
            sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock)
            sent = []
            sync._post = lambda item, sent=sent: sent.append(item)
            idx = _pump(sync, clock, 0.5, start_index=0, queued=queued)
            await _wait(clock, 0.15)
            _pump(sync, clock, 12.0, start_index=idx, queued=queued)
            res[queued] = [i for i in sent if i[0] == "audio"][0][2][0]
        assert abs((res[65536] - res[0]) - 65536 / 4 / L.RATE * 1000) <= 2, res
    asyncio.run(run())


def test_coverage_unavailable_when_container_down():
    class Down(FakeAligner):
        async def call(self, *a, **k):
            return None
    async def run():
        sync = L.LyricSync(None, FakeLyrics(LINES), Down(), Clock())
        r = await sync.coverage(["spotify:track:4uLU6hMCjMI75M1A2tKUQC"])
        assert r["available"] is False
    asyncio.run(run())


def test_pending_skips_exact_and_tracks_without_lyrics(tmp_path):
    class Cov(FakeAligner):
        async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
            if path == "/lookup":
                return {"tracks": {"AAAAAAAAAA": {"complete": True, "aligned": 4, "total": 5}, "BBBBBBBBBB": {"complete": False}}}
            return await FakeAligner.call(self, method, path, json_body=json_body, data=data, params=params, timeout=timeout)
    async def run():
        f = tmp_path / "none.json"
        sync = L.LyricSync(None, FakeLyrics(LINES), Cov(), Clock(), no_lyrics_file=str(f))
        sync._remember_no_lyrics("CCCCCCCCCC")                       # Instrumental: nie analysierbar
        uris = [f"spotify:track:{x * 10}" for x in "ABCD"] + ["spotify:track:DDDDDDDDDD", "spotify:episode:EEEEEEEEEE"]
        r = await sync.pending(uris)
        assert r["available"] and r["pending"] == ["spotify:track:BBBBBBBBBB", "spotify:track:DDDDDDDDDD"]
        again = L.LyricSync(None, FakeLyrics(LINES), Cov(), Clock(), no_lyrics_file=str(f))
        assert "CCCCCCCCCC" in again.no_lyrics                       # bleibt über Neustarts erhalten
    asyncio.run(run())


def test_only_tracks_from_own_playlists_are_analysed(tmp_path):
    calls = {"lists": 0, "tracks": []}
    lists = [("PL1", "s1"), ("PL2", "s1"), ("FOREIGN", "x")]
    content = {"PL1": ["AAAAAAAAAAAAAAAAAAAAAA"], "PL2": []}

    class Forbidden(Exception):
        status = 403

    async def list_playlists():
        calls["lists"] += 1
        return list(lists)

    async def list_tracks(pid):
        calls["tracks"].append(pid)
        if pid == "FOREIGN":
            raise Forbidden()
        return list(content[pid])

    async def run():
        path = str(tmp_path / "pl.json")
        idx = L.PlaylistIndex(list_playlists, list_tracks, path)
        clock = Clock(uri="spotify:track:BBBBBBBBBBBBBBBBBBBBBB")
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock, playlists=idx)
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        _pump(sync, clock, 12, 20000)
        assert sync.feed.state == "off" and not [s for s in sent if s[0] == "audio"]
        assert not [c for c in al.calls if c[1].endswith("/start")]           # Container nicht bemüht
        assert "BBBBBBBBBBBBBBBBBBBBBB" not in sync.skip                        # später neu prüfbar
        assert idx.playlists.keys() == {"PL1", "PL2"}                           # fremde Playlist zählt nicht
        # Titel aus einer Playlist wird analysiert
        clock.uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"
        clock.seek(0)
        _pump(sync, clock, 0.3, 40000)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "active"
        # Titel wird zu PL2 hinzugefügt: neuer Snapshot -> beim nächsten Abspielen dabei (Drossel abgelaufen)
        content["PL2"] = ["BBBBBBBBBBBBBBBBBBBBBB"]
        lists[1] = ("PL2", "s2")
        idx.refreshed_at -= idx.MISS_REFRESH_S + 1
        calls["tracks"].clear()
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, 80000)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "active"
        assert "PL1" not in calls["tracks"]                                     # unveränderte nicht neu gelesen
        again = L.PlaylistIndex(list_playlists, list_tracks, path)               # bleibt über Neustarts
        assert "BBBBBBBBBBBBBBBBBBBBBB" in again.ids and again.loaded
        # pending: Titel außerhalb der Playlists erscheinen nicht
        r = await sync.pending(["spotify:track:CCCCCCCCCCCCCCCCCCCCCC", "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"])
        assert r["pending"] == ["spotify:track:BBBBBBBBBBBBBBBBBBBBBB"]
    asyncio.run(run())


def test_liked_songs_count_as_a_list():
    from flex import api as A

    class Api(A.SpotifyClient):
        def __init__(self):
            self.total = 2

        async def request(self, method, path, *, params=None, body=None, cache_ttl=0):
            if path == "/me/playlists":
                return {"items": [{"id": "PL1", "snapshot_id": "s1"}], "next": None}
            if path == "/me/tracks":
                items = [{"added_at": "2026-10-21T08:00:00Z",
                          "track": {"type": "track", "id": f"T{i}AAAAAAAA", "uri": f"spotify:track:T{i}AAAAAAAA",
                                    "name": "x"}} for i in range(self.total)]
                return {"items": items[params["offset"]:params["offset"] + params["limit"]], "total": self.total,
                        "next": None}
            raise AssertionError(path)

    async def run():
        api = Api()
        lists = await api.playlist_snapshots()
        assert lists[0] == ("PL1", "s1") and lists[1][0] == A.LIKED_SONGS
        assert await api.playlist_track_ids(A.LIKED_SONGS) == ["T0AAAAAAAA", "T1AAAAAAAA"]
        api.total = 3                                            # neuer Lieblingssong -> anderer Stand
        assert (await api.playlist_snapshots())[1] != lists[1]
    asyncio.run(run())


def test_custom_lyrics_without_timestamps(tmp_path):
    uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"

    class Al(FakeAligner):
        async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
            if method == "GET" and path.startswith("/tracks/"):
                return self.result
            return await FakeAligner.call(self, method, path, json_body=json_body, data=data, params=params,
                                          timeout=timeout)

    async def run():
        lyr = L.Lyrics(None, "t", custom_dir=str(tmp_path / "own"))

        async def none(*a):                     # lrclib kennt den Titel nicht
            return {"lines": [], "text": "", "source": None}
        lyr._fetch = none
        al = Al()
        sync = L.LyricSync(None, lyr, al, Clock(), no_lyrics_file=str(tmp_path / "none.json"))
        sync._remember_no_lyrics("AAAAAAAAAAAAAAAAAAAAAA")
        sync.skip.add("AAAAAAAAAAAAAAAAAAAAAA")
        r = sync.set_custom(uri, "Erste Zeile\r\n\r\nzweite Zeile\n")
        assert r == {"uri": uri, "custom": True, "lines": 2, "timed": False}
        assert "AAAAAAAAAAAAAAAAAAAAAA" not in sync.no_lyrics | sync.skip       # wird wieder analysiert
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, Clock(), 0.3, 0)
        await asyncio.sleep(0.15)
        start = [c for c in al.calls if c[1].endswith("/start")][0]
        assert start[2]["lines"] == [{"text": "Erste Zeile"}, {"text": "zweite Zeile"}]   # ohne Zeiten
        # vor der Analyse: nur Text; danach: Zeilen mit Zeiten und Wörtern aus dem Container
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["custom"] and out["text"] == "Erste Zeile\nzweite Zeile" and not out["lines"]
        al.result = {"lines": [{"t": None, "text": "Erste Zeile"}, {"t": None, "text": "zweite Zeile"}]}
        assert (await sync.for_track(uri, "Lied", "Band", None, 200000))["analysis"] == "running"
        al.result = {"complete": True, "aligned": 2, "total": 2,
                     "lines": [{"t": 9100, "text": "Erste Zeile", "words": [{"w": "Erste", "s": 9100, "e": 9400},
                                                                            {"w": "Zeile", "s": 9500, "e": 9900}]},
                               {"t": 15000, "text": "zweite Zeile", "words": None}]}
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["exact"] and out["text"] == "" and [l["t"] for l in out["lines"]] == [9100, 15000]
        assert out["lines"][0]["words"][1]["s"] == 9500 and "words" not in out["lines"][1]
        # mit LRC-Zeiten wie lrclib; leer = löschen
        assert sync.set_custom(uri, "[00:09.00]Erste Zeile")["timed"]
        assert sync.set_custom(uri, "  ")["custom"] is False and lyr.custom(uri) is None
    asyncio.run(run())



def test_custom_lyrics_do_not_expose_rough_times_before_success(tmp_path):
    """Auch nach der groben Anlage bleiben manuelle Lyrics bis zur sicheren Fertigstellung Klartext."""
    async def run():
        uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"
        lyr = L.Lyrics(None, "t", custom_dir=str(tmp_path / "own"))
        lyr.set_custom(uri, "First little line\nAnother little line")
        al = FakeAligner()
        sync = L.LyricSync(None, lyr, al, Clock())
        al.result = {"untimed": True, "rough": "done", "complete": False, "aligned": 0, "total": 2,
                     "lines": [{"t": 1000, "text": "First little line", "state": "open"},
                               {"t": 1500, "text": "Another little line", "state": "open"}]}

        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["custom"] and out["analysis"] == "running"
        assert out["text"] == "First little line\nAnother little line" and out["lines"] == []
        al.result["aligned"] = 2                 # selbst Teilerfolg reicht vor Abschluss nicht
        assert not (await sync.for_track(uri, "Lied", "Band", None, 200000))["lines"]
        al.result["complete"] = True
        al.result["aligned"] = 0                 # fertiger, aber unzuverlässiger Durchlauf
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["analysis"] == "unsure" and not out["lines"]
        al.result["aligned"] = 2
        al.result["lines"][0]["words"] = [{"w": "First", "s": 9000, "e": 9300}]
        al.result["lines"][1]["words"] = [{"w": "Another", "s": 15000, "e": 15400}]
        al.result["lines"][0]["t"] = 9000
        al.result["lines"][1]["t"] = 15000
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["analysis"] == "done" and out["exact"]
        assert [line["t"] for line in out["lines"]] == [9000, 15000]

    asyncio.run(run())


def test_finished_but_hardly_matched_is_not_exact_and_retimed_times_win():
    uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"

    async def run():
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, Clock())
        al.result = {"complete": True, "aligned": 0, "total": 2,
                     "lines": [{"t": 1000, "text": LINES[0]["text"]}, {"t": 4000, "text": LINES[1]["text"]}]}
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert not out["exact"] and out["analysis"] == "unsure"          # kein „✓ exakt“ bei 0 Treffern
        al.result = {"complete": True, "aligned": 2, "total": 2, "retimed": True,
                     "lines": [{"t": 61000, "text": LINES[0]["text"], "words": [{"w": "Ich", "s": 61000, "e": 61200}]},
                               {"t": 64500, "text": LINES[1]["text"], "words": [{"w": "und", "s": 64500, "e": 64700}]}]}
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["exact"] and out["retimed"] and [l["t"] for l in out["lines"]] == [61000, 64500]
    asyncio.run(run())


def test_editing_custom_lyrics_stops_analysis_with_old_text(tmp_path):
    async def run():
        lyr = L.Lyrics(None, "t", custom_dir=str(tmp_path / "own"))
        sync = L.LyricSync(None, lyr, FakeAligner(), Clock())
        sync.set_custom("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "alt\nText")
        sent = []
        sync._post = lambda item: sent.append(item)
        clock = Clock()
        sync.status = clock
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "active"
        sync.set_custom("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "neu\nText")
        n = len(sent)
        _pump(sync, clock, 12, 20000)
        assert sync.feed.state == "off" and len(sent) == n      # nichts mehr mit altem Text
        assert lyr.custom("spotify:track:AAAAAAAAAAAAAAAAAAAAAA")["plain_lines"] == ["neu", "Text"]
    asyncio.run(run())


def test_mapping_diagnostics_are_recorded():
    async def run():
        clock = Clock(pos=0.0)
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock, latency=lambda: 4500.0)
        sync._post = lambda item: None
        idx = _pump(sync, clock, 0.5, start_index=0)
        await _wait(clock, 0.15)
        _pump(sync, clock, 25.0, start_index=idx, queued=4 * 16000)
        d = sync.diag["AAAAAAAAAAAAAAAAAAAAAA"]
        assert d["latency_ms"] == 4500 and d["samples"] >= 2
        assert abs(d["label_vs_spotify_ms"] - d["ahead_ms"]) <= 40        # Etikett = Spotify-Position + Vorlauf
        assert d["label_vs_heard_ms"] == d["label_vs_spotify_ms"] + 4500
        detail = await sync.track_detail("AAAAAAAAAAAAAAAAAAAAAA")
        assert detail["app_mapping"] == d
    asyncio.run(run())



def test_fxt3_capture_time_removes_five_second_fifo_delay():
    """Old PCM must not inherit the Spotify position at the much later FIFO read."""
    async def run():
        clock = Clock(pos=5000.0)  # Spotify has advanced while 5s of PCM waited
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock, latency=lambda: 4500.0)
        sent = []
        sync._post = lambda item: sent.append(item)
        idx = _pump(sync, clock, 0.5, 0, capture_age_ms=5000)
        await _wait(clock, 0.15)
        _pump(sync, clock, 22, idx, capture_age_ms=5000)
        audio = [item for item in sent if item[0] == "audio"]
        assert len(audio) >= 2
        ahead = (L.LA_FRAMES + 1020) * 1000 / RATE
        assert abs(audio[0][2][0] - ahead) < 70, audio[0][2][0]
        assert abs(audio[1][2][0] - 500 - ahead) < 100, audio[1][2][0]
        assert sync.diag[clock.uri.removeprefix("spotify:track:")]["mapping_revision"] == 1
        assert 4950 <= sync.diag["AAAAAAAAAAAAAAAAAAAAAA"]["tap_age_ms"] <= 5150
        assert abs(sync.diag["AAAAAAAAAAAAAAAAAAAAAA"]["label_vs_spotify_ms"] - ahead) < 120
    asyncio.run(run())


def test_fxt3_time_boundary_drops_old_buffered_samples():
    """After a seek or track switch, blocks captured before the event are ignored."""
    async def run():
        clock = Clock(pos=5000.0)
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock)
        sync.mark_transport_change()
        sync.on_audio(0, b"\0" * 4000, captured_ns=time.monotonic_ns() - 5_000_000_000)
        assert sync.feed is None
        sync.on_audio(0, b"\0" * 4000, captured_ns=time.monotonic_ns())
        assert sync.feed is not None and sync.feed.mapping_revision == 1
        await asyncio.sleep(0.1)
    asyncio.run(run())


def test_reads_fxt3_fifo_messages_with_capture_timestamp(tmp_path):
    async def run():
        path = str(tmp_path / "tap3.raw")
        got = []
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), Clock(), tap_path=path)
        sync.on_audio = lambda idx, pcm, queued=0, captured_ns=None: got.append((idx, len(pcm), captured_ns))
        task = asyncio.ensure_future(sync._read_tap())
        await asyncio.sleep(0.2)
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        stamp = time.monotonic_ns()
        packet = struct.pack("<4sIQIQ", b"FXT3", 500, 12345, 0, stamp) + b"\1" * 2000
        os.write(fd, packet)
        os.close(fd)
        await asyncio.sleep(0.15)
        task.cancel()
        assert got == [(12345, 2000, stamp)], got
    asyncio.run(run())


# ------------------------------------------------------------------ Takt
class BeatAligner(FakeAligner):
    """Container 1.5.0: Titel ohne Liedtext bekommen eine reine Takt-Sitzung, GET liefert den Takt."""

    def __init__(self):
        super().__init__(result={"beats": {"version": 1, "bpm": 123.4, "offset_ms": 210, "confidence": 0.8,
                                           "covered_ms": 45000}})

    async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
        if path.endswith("/start") and json_body and json_body.get("beats_only"):
            self.calls.append((method, path, json_body, None, params))
            return {"state": "beats"}
        return await super().call(method, path, json_body=json_body, data=data, params=params, timeout=timeout)


def test_track_without_lyrics_feeds_only_beat_detection_and_beats_are_cached(monkeypatch):
    monkeypatch.setattr(L, "BEATS_POLL_SECONDS", 0.05)

    async def run():
        clock = Clock()
        al = BeatAligner()
        sync = L.LyricSync(None, FakeLyrics([]), al, clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.2)
        _pump(sync, clock, 12, 20000)
        starts = [c for c in al.calls if c[1].endswith("/start")]
        assert starts and starts[0][2]["beats_only"] is True and starts[0][2]["lines"] == []
        assert [s for s in sent if s[0] == "audio"], "Audio für die Takterkennung"
        assert "AAAAAAAAAAAAAAAAAAAAAA" in sync.no_lyrics
        b = sync.beats_for("AAAAAAAAAAAAAAAAAAAAAA")
        assert b == {"bpm": 123.4, "offset_ms": 210, "confidence": 0.8, "covered_ms": 45000}
        assert sync.beats_for(None) is None and sync.beats_for("BBBBBBBBBBBBBBBBBBBBBB") is None
        sync._beats_task.cancel()
    asyncio.run(run())


def test_old_container_without_beat_support_turns_feed_off():
    async def run():
        clock = Clock()

        class Old(FakeAligner):
            async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
                if path.endswith("/start") and json_body and json_body.get("beats_only"):
                    self.last_status = 400
                    return None                          # 1.4.x: „Kein Liedtext.“ -> Ablehnung
                return await super().call(method, path, json_body=json_body, data=data, params=params,
                                          timeout=timeout)
        sync = L.LyricSync(None, FakeLyrics([]), Old(), clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.2)
        _pump(sync, clock, 12, 20000)
        assert not [s for s in sent if s[0] == "audio"] and "AAAAAAAAAAAAAAAAAAAAAA" in sync.skip
        assert sync.beats_for("AAAAAAAAAAAAAAAAAAAAAA") is None
        sync._beats_task.cancel()
    asyncio.run(run())

# ------------------------------------------------------------------ Echtzeit-Dynamik
def test_short_pcm_chunks_overlap_without_fake_gaps():
    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock)
        sent = []
        sync._post = sent.append
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)  # gepausierte Testuhr: kein PCM = kein zusätzlich verstrichener Song
        _pump(sync, clock, 3, idx)
        audio = [p[2] for p in sent if p[0] == "audio"]
        assert len(audio) >= 4
        first, second = audio[:2]
        overlap = first[0] + len(first[1]) / (RATE * 4) * 1000 - second[0]
        assert 5 <= overlap <= 15, overlap
        assert all(len(p[1]) <= RATE * 4 * 2 for p in audio), "kleine PCM-Stücke"
    asyncio.run(run())


def test_finished_lyrics_start_dynamics_only_instead_of_realigning():
    class DoneLyrics(FakeAligner):
        async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
            if path.endswith("/start") and json_body and json_body.get("dynamics_only"):
                self.calls.append((method, path, json_body, None, params))
                return {"state": "dynamics"}
            return await super().call(method, path, json_body=json_body, data=data,
                                      params=params, timeout=timeout)

    async def run():
        clock = Clock()
        al = DoneLyrics(done=True)
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sent = []
        sync._post = sent.append
        idx = _pump(sync, clock, 0.5, 0)
        await asyncio.sleep(0.15)
        assert sync.feed.active
        _pump(sync, clock, 2, idx)
        starts = [c[2] for c in al.calls if c[1].endswith("/start")]
        assert len(starts) == 2
        assert starts[1]["dynamics_only"] is True and starts[1]["lines"] == []
        assert [p for p in sent if p[0] == "audio"]
    asyncio.run(run())


def test_dynamics_match_heard_position_and_reject_missing_or_wrong_revision():
    async def run():
        track_id = "AAAAAAAAAAAAAAAAAAAAAA"
        clock = Clock(pos=4500)
        dyn = {"version": 1, "hop_ms": 100, "timebase": "track_position_ms",
               "encoding": "uint8", "channels": ["bass_energy", "energy", "onset_strength"],
               "mapping_revision": 1, "duration_ms": 200000,
               "frames": [[500, 184, 151, 208]]}
        al = FakeAligner(result=dyn)
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock, latency=lambda: 4000)
        sync.feed = L.TrackFeed(track_id)
        sync.feed.mapping_revision = 1
        valid = await sync._current_dynamics(track_id)
        assert valid["valid"] and valid["frame_ms"] == 500
        assert (valid["bass_energy"], valid["energy"], valid["onset_strength"]) == (184, 151, 208)
        assert al.calls[-1][4]["to_ms"] - al.calls[-1][4]["from_ms"] <= 1400
        dyn["frames"] = []
        assert not (await sync._current_dynamics(track_id))["valid"]
        dyn["frames"] = [[500, 184, 151, 208]]
        dyn["mapping_revision"] = 0
        assert not (await sync._current_dynamics(track_id))["valid"]
        dyn["mapping_revision"] = 1
        clock.paused = True
        assert not (await sync._current_dynamics(track_id))["valid"]
    asyncio.run(run())

def test_seek_immediately_invalidates_existing_dynamics():
    clock = Clock(pos=4500)
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock, latency=lambda: 4000)
    track_id = "AAAAAAAAAAAAAAAAAAAAAA"
    sync._dynamics_state = {"track_id": track_id, "valid": True, "frame_ms": 500,
                            "bass_energy": 200, "energy": 100, "onset_strength": 255,
                            "sampled_at_ms": int(time.time() * 1000)}
    assert sync.dynamics_for(track_id)["valid"]
    sync.mark_transport_change()
    assert sync.dynamics_for(track_id)["valid"] is False


def test_pcm_backpressure_prefers_fresh_audio_and_keeps_finish():
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), Clock())
    sync.outbox = asyncio.Queue(maxsize=3)
    sync._post(("audio", "A", (0, b"old")))
    sync._post(("finish", "A", None))
    sync._post(("audio", "B", (100, b"middle")))
    sync._post(("audio", "B", (200, b"new")))
    pending = list(sync.outbox._queue)
    assert [x[0] for x in pending] == ["finish", "audio", "audio"]
    assert pending[1][2][0] == 100
    assert pending[2][2][0] == 200


def test_dynamics_http_delay_still_finds_current_frame():
    class SlowDynamics(FakeAligner):
        async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
            if path.endswith("/dynamics"):
                self.calls.append((method, path, json_body, None, params))
                clock.seek(6100)  # Antwort trifft 1,1 s später ein
                return {"version": 1, "hop_ms": 100, "timebase": "track_position_ms",
                        "encoding": "uint8",
                        "channels": ["bass_energy", "energy", "onset_strength"],
                        "mapping_revision": 1, "duration_ms": 200000,
                        "frames": [[6100, 184, 151, 208]]}
            return await super().call(method, path, json_body=json_body, data=data,
                                      params=params, timeout=timeout)

    async def run():
        nonlocal clock
        clock = Clock(pos=5000)
        al = SlowDynamics()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock, latency=lambda: 0)
        sync.feed = L.TrackFeed("AAAAAAAAAAAAAAAAAAAAAA")
        sync.feed.mapping_revision = 1
        result = await sync._current_dynamics(sync.feed.track_id)
        assert result["valid"] is True
        assert result["frame_ms"] == 6100
        assert al.calls[0][4]["to_ms"] >= 6200
    clock = None
    asyncio.run(run())


def test_seek_during_inflight_dynamics_invalidates_result():
    class SeekingDynamics(FakeAligner):
        async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
            sync.mark_transport_change()
            return {"version": 1, "hop_ms": 100, "timebase": "track_position_ms",
                    "encoding": "uint8", "channels": ["bass_energy", "energy", "onset_strength"],
                    "mapping_revision": 1, "duration_ms": 200000,
                    "frames": [[5000, 200, 200, 200]]}

    async def run():
        nonlocal sync
        clock = Clock(pos=5000)
        sync = L.LyricSync(None, FakeLyrics(LINES), SeekingDynamics(), clock, latency=lambda: 0)
        sync.feed = L.TrackFeed("AAAAAAAAAAAAAAAAAAAAAA")
        sync.feed.mapping_revision = 1
        assert (await sync._current_dynamics(sync.feed.track_id))["valid"] is False
    sync = None
    asyncio.run(run())


# ------------------------------------------------------------------ Ausfälle: nichts darf dauerhaft abschalten
import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer


async def _real_client(handler):
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    server = TestServer(app)
    await server.start_server()
    session = aiohttp.ClientSession()
    client = L.AlignerClient(session, str(server.make_url("")))

    async def close():
        await session.close()
        await server.close()
    return client, close


def test_slow_dynamics_never_marks_aligner_down():
    async def handler(request):
        await asyncio.sleep(0.4)
        return web.json_response({})

    async def run():
        client, close = await _real_client(handler)
        assert await client.call("GET", "/tracks/T/dynamics", timeout=0.05) is None
        available, error = client.available, client.last_error
        await close()
        assert available and error
    asyncio.run(run())


def test_rejected_request_does_not_block_but_server_error_backs_off_shortly():
    async def handler(request):
        status = 400 if request.path.endswith("/start") else 500
        return web.json_response({"error": "nein"}, status=status)

    async def run():
        client, close = await _real_client(handler)
        assert await client.call("POST", "/tracks/T/start", json_body={}) is None
        after_400 = (client.available, client.last_status)
        assert await client.call("POST", "/tracks/T/audio", data=b"x") is None
        first = client.down_until - time.monotonic()
        for _ in range(10):
            await client.call("POST", "/tracks/T/audio", data=b"x")
        longest = client.down_until - time.monotonic()
        await close()
        assert after_400 == (True, 400)
        assert 0 < first <= 2.1 and longest <= 30.1
    asyncio.run(run())


def test_missing_session_is_distinguishable_from_failure():
    async def handler(request):
        return web.json_response({"error": "Keine laufende Analyse"}, status=404)

    async def run():
        client, close = await _real_client(handler)
        gone = object()
        assert await client.call("POST", "/tracks/T/audio", data=b"x", missing=gone) is gone
        assert client.available and client.last_error is None
        await close()
    asyncio.run(run())


class FlakyAligner(FakeAligner):
    """Fällt bei den ersten ``fail_starts`` Startversuchen aus; Audio-Antworten sind vorgebbar."""

    def __init__(self, fail_starts=0, audio_results=()):
        super().__init__()
        self.fail_starts, self.audio_results = fail_starts, list(audio_results)

    async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20, missing=None):
        res = await super().call(method, path, json_body=json_body, data=data, params=params, timeout=timeout)
        if path.endswith("/start") and self.fail_starts:
            self.fail_starts -= 1
            return None
        if path.endswith("/audio") and self.audio_results:
            result = self.audio_results.pop(0)
            return missing if result == "missing" else result
        return res

    def count(self, suffix):
        return sum(c[1].endswith(suffix) for c in self.calls)


def _fast_retries(monkeypatch):
    monkeypatch.setattr(L, "START_RETRY_DELAYS", (0.05,), raising=False)
    monkeypatch.setattr(L, "SEND_RETRY_DELAYS", (0.05, 0.05), raising=False)


def test_failed_start_is_retried_and_held_audio_delivered(monkeypatch):
    _fast_retries(monkeypatch)

    async def run():
        al = FlakyAligner(fail_starts=2)
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, clock, 3.0, 0)
        await asyncio.sleep(0.6)
        assert al.count("/start") == 3 and sync.feed.state == "active"
        assert [s for s in sent if s[0] == "audio"] and sent[0][2][0] < 100   # Anfang nicht verloren
    asyncio.run(run())


def test_aligner_down_at_track_change_is_started_later(monkeypatch):
    _fast_retries(monkeypatch)

    async def run():
        al = FlakyAligner()
        al.available = False
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sent = []
        sync._post = lambda item: sent.append(item)
        _pump(sync, clock, 3.0, 0)
        await asyncio.sleep(0.2)
        assert al.count("/start") == 0 and sync.feed.state == "pending"
        al.available = True
        await asyncio.sleep(0.4)
        assert sync.feed.state == "active" and [s for s in sent if s[0] == "audio"]
        if sync._beats_task:
            sync._beats_task.cancel()
    asyncio.run(run())


def _run_sender(monkeypatch, al, seconds=8.0):
    """Echte Sende-Warteschlange: Titel starten, Audio einspeisen, Ergebnis abwarten."""
    _fast_retries(monkeypatch)

    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sender = asyncio.ensure_future(sync._send_loop())
        idx = _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        _pump(sync, clock, seconds, idx)
        await asyncio.sleep(0.8)
        state = sync.feed.state
        sender.cancel()
        if sync._beats_task:
            sync._beats_task.cancel()
        return state
    return asyncio.run(run())


def test_lost_session_is_started_again_and_the_chunk_resent(monkeypatch):
    al = FlakyAligner(audio_results=["missing"])
    assert _run_sender(monkeypatch, al) == "active"
    positions = [c[4]["pos_ms"] for c in al.calls if c[1].endswith("/audio")]
    assert al.count("/start") == 2
    assert positions.count(positions[0]) == 2, positions


def test_failed_audio_chunk_is_sent_again(monkeypatch):
    al = FlakyAligner(audio_results=[None])
    assert _run_sender(monkeypatch, al) == "active"
    positions = [c[4]["pos_ms"] for c in al.calls if c[1].endswith("/audio")]
    assert al.count("/start") == 1
    assert positions[0] == positions[1], positions


def test_failing_dynamics_are_not_hammered():
    class Down(FakeAligner):
        async def call(self, method, path, **kw):
            self.calls.append((method, path, None, None, kw.get("params")))
            self.last_error = "TimeoutError: "
            return None

    async def run():
        al = Down()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, Clock(pos=5000), latency=lambda: 0)
        sync.feed = L.TrackFeed("AAAAAAAAAAAAAAAAAAAAAA")
        for _ in range(10):
            await sync._current_dynamics(sync.feed.track_id)
        assert len(al.calls) == 1
    asyncio.run(run())


# --------------------------------------------------------------- Zeilenzeiten ohne Wortzeiten

def _timed_lines(*times):
    return [{"t": t, "text": f"Zeile {i}"} for i, t in enumerate(times)]


def _line_times(lrclib_times, exact, **extra):
    """for_track mit Wortzeiten für die in `exact` genannten Zeilen {index: Startzeit}."""
    lines = _timed_lines(*lrclib_times)
    res = {"lines": [{"t": l["t"], "text": l["text"],
                      "words": [{"w": "Zeile", "s": exact[i], "e": exact[i] + 400}] if i in exact else None}
                     for i, l in enumerate(lines)],
           "aligned": len(exact), "total": len(lines), "complete": False, **extra}

    async def run():
        sync = L.LyricSync(None, FakeLyrics(lines), FakeAligner(result=res), Clock())
        out = await sync.for_track("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "Lied", "Band", None, 200000)
        return [l["t"] for l in out["lines"]]
    return asyncio.run(run())


def test_lines_without_words_follow_the_offset_of_neighbouring_exact_lines():
    # Aufnahme liegt 6,2 s bzw. 6,6 s hinter lrclib
    times = _line_times([10000, 15000, 20000, 25000], {0: 16200, 2: 26600}, offset_ms=6400)
    assert times == [16200, 21400, 26600, 31600]


def test_lines_without_words_use_track_offset_when_no_line_is_exact():
    assert _line_times([10000, 15000], {}, offset_ms=6200) == [16200, 21200]
    assert _line_times([10000, 15000], {}, offset_ms=None) == [10000, 15000]


def test_line_times_keep_text_order_even_with_an_outlier():
    times = _line_times([10000, 15000, 20000, 25000], {0: 19000, 2: 20500})
    assert times == sorted(times) and len(set(times)) == 4
    assert times[0] == 19000 and times[2] == 20500


def test_early_unshifted_lines_never_become_negative():
    assert min(_line_times([1000, 3000, 8000], {2: 3000})) >= 0


def test_retimed_lines_are_not_shifted_again():
    times = _line_times([16000, 21000, 26000], {0: 16200}, retimed=True, offset_ms=0)
    assert times == [16200, 21000, 26000]


def test_long_held_audio_fits_into_the_real_send_queue(monkeypatch):
    _fast_retries(monkeypatch)

    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), FlakyAligner(), clock)
        _pump(sync, clock, 80.0, 0)                  # Start steht noch aus, alles wird gepuffert
        assert sync.feed.state == "pending" and len(sync.feed.held) > 120
        await asyncio.sleep(0.2)
        assert sync.feed.state == "active"
        queued = [sync.outbox.get_nowait() for _ in range(sync.outbox.qsize())]
        assert [q for q in queued if q[0] == "audio"][0][2][0] < 100     # Songanfang nicht verdrängt
    asyncio.run(run())
