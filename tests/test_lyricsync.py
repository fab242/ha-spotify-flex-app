import asyncio
import os
import struct
import time

import pytest

from flex import lyricsync as L

RATE = L.RATE


class Clock:
    """Empfänger-Status wie von Soloist: Position läuft mit der Wanduhr."""

    def __init__(self, uri="spotify:track:AAAAAAAAAAAAAAAAAAAAAA", pos=0.0, duration=200000):
        self.uri, self.pos0, self.t0 = uri, pos, time.time()
        self.paused = False
        self.duration = duration

    def seek(self, pos):
        self.pos0, self.t0 = pos, time.time()

    def __call__(self):
        pos = self.pos0 + (time.time() - self.t0) * 1000
        st = {"paused": self.paused, "stopped": False,
              "track": {"uri": self.uri, "position": int(pos), "name": "Lied", "artist_names": ["Band"],
                        "album_name": "Album", "duration": self.duration}}
        return st, time.time()


def parse_job(body):
    """FXA1-Auftrag wie der Container ihn liest: Metadaten und Audiostücke."""
    import json
    assert body[:4] == b"FXA1"
    (n,) = struct.unpack_from("<I", body, 4)
    meta, i, pieces = json.loads(body[8:8 + n]), 8 + n, []
    while i < len(body):
        pos, size = struct.unpack_from("<qI", body, i)
        pieces.append((pos, body[i + 12:i + 12 + size]))
        i += 12 + size
    return meta, pieces


class FakeAligner:
    url = "http://nuc:8770"
    available = True
    last_error = None
    last_status = None

    def __init__(self, done=False, result=None):
        self.calls, self.done, self.result, self.jobs = [], done, result, []

    async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20, missing=None):
        self.calls.append((method, path, json_body, len(data) if data else None, params))
        if path.endswith("/analyze"):
            self.jobs.append((path.split("/")[2], *parse_job(data)))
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
        idx = _pump(sync, clock, 0.5, start_index=5_000_000)     # Titel startet, Liedtext wird geholt
        await _wait(clock, 0.15)
        assert sync.feed.state == "record"
        idx = _pump(sync, clock, 25.0, start_index=idx)
        audio = sync.feed.pieces
        assert len(audio) >= 2
        # erstes Stück beginnt bei Titelposition ~0 (nicht beim Probenzähler 5 Mio.)
        # ... plus Limiter-Verzögerung und Blocklänge, bis OwnTone den Block liest
        assert abs(audio[0][0] - (L.LA_FRAMES + 1020) * 1000 / RATE) <= 15, audio[0][0]
        ahead = (L.LA_FRAMES + 1020) * 1000 / RATE
        assert abs(audio[1][0] - 500 - ahead) <= 45, audio[1][0]   # Wanduhr: Spielraum für langsame Testläufe
        clock.seek(120000)                                        # gespult auf 2:00
        before = len(sync.feed.pieces)
        _pump(sync, clock, 12.0, start_index=idx)
        pos = [p for p, _ in sync.feed.pieces[before:]]
        assert any(abs(p - 120000 - ahead) <= 60 for p in pos), pos  # nach Seek exakt bei 2:00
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
            idx = _pump(sync, clock, 0.5, start_index=0, queued=queued)
            await _wait(clock, 0.15)
            _pump(sync, clock, 12.0, start_index=idx, queued=queued)
            res[queued] = sync.feed.pieces[0][0]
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
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        _pump(sync, clock, 12, 20000)
        assert sync.feed.state == "off" and not sync.feed.pieces
        assert not al.calls                                                      # Container nicht bemüht
        assert idx.playlists.keys() == {"PL1", "PL2"}                           # fremde Playlist zählt nicht
        # Titel aus einer Playlist wird analysiert
        clock.uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"
        clock.seek(0)
        _pump(sync, clock, 0.3, 40000)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "record"
        # Titel wird zu PL2 hinzugefügt: neuer Snapshot -> beim nächsten Abspielen dabei (Drossel abgelaufen)
        content["PL2"] = ["BBBBBBBBBBBBBBBBBBBBBB"]
        lists[1] = ("PL2", "s2")
        idx.refreshed_at -= idx.MISS_REFRESH_S + 1
        calls["tracks"].clear()
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, 80000)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "record"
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
        r = sync.set_custom(uri, "Erste Zeile\r\n\r\nzweite Zeile\n")
        assert r == {"uri": uri, "custom": True, "lines": 2, "timed": False}
        assert "AAAAAAAAAAAAAAAAAAAAAA" not in sync.no_lyrics                  # wird wieder analysiert
        _pump(sync, Clock(), 0.3, 0)
        await asyncio.sleep(0.15)
        assert sync.feed.meta["lines"] == [{"text": "Erste Zeile"}, {"text": "zweite Zeile"}]   # ohne Zeiten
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
        clock = Clock()
        sync.status = clock
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "record"
        sync.set_custom("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "neu\nText")
        _pump(sync, clock, 40, 20000)
        assert sync.feed.state == "off" and not sync.feed.pieces   # nichts mehr mit altem Text
        sync._submit(sync.feed)
        assert sync.jobs.empty()
        assert lyr.custom("spotify:track:AAAAAAAAAAAAAAAAAAAAAA")["plain_lines"] == ["neu", "Text"]
    asyncio.run(run())


def test_mapping_diagnostics_are_recorded():
    async def run():
        clock = Clock(pos=0.0)
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock, latency=lambda: 4500.0)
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
        idx = _pump(sync, clock, 0.5, 0, capture_age_ms=5000)
        await _wait(clock, 0.15)
        _pump(sync, clock, 22, idx, capture_age_ms=5000)
        audio = sync.feed.pieces
        assert len(audio) >= 2
        ahead = (L.LA_FRAMES + 1020) * 1000 / RATE
        assert abs(audio[0][0] - ahead) < 70, audio[0][0]
        assert abs(audio[1][0] - 500 - ahead) < 100, audio[1][0]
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
# ------------------------------------------------------------------ Echtzeit-Dynamik
def test_short_pcm_chunks_overlap_without_fake_gaps():
    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)  # gepausierte Testuhr: kein PCM = kein zusätzlich verstrichener Song
        _pump(sync, clock, 3, idx)
        audio = sync.feed.pieces
        assert len(audio) >= 4
        first, second = audio[:2]
        overlap = first[0] + len(first[1]) / (RATE * 4) * 1000 - second[0]
        assert 5 <= overlap <= 15, overlap
        assert all(len(p[1]) <= RATE * 4 * 2 for p in audio), "kleine PCM-Stücke"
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




# --------------------------------------------------------------- Weg A: auswerten nach dem Titel
def _sender(sync):
    return asyncio.ensure_future(sync._send_loop())


def test_heard_track_is_sent_in_one_request_after_the_track_change():
    async def run():
        clock = Clock()
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sender = _sender(sync)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 40, idx)
        assert not al.jobs                                     # während des Titels nichts senden
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, idx)
        await asyncio.sleep(0.1)
        sender.cancel()
        [(tid, meta, pieces)] = al.jobs
        assert tid == "AAAAAAAAAAAAAAAAAAAAAA" and meta["duration_ms"] == 200000
        assert meta["lines"] == LINES and not meta.get("beats_only")
        heard = sum(len(p) for _, p in pieces) / 4 / RATE
        assert 39 <= heard <= 42 and pieces[0][0] < 100
        assert not [c for c in al.calls if c[1].endswith(("/start", "/audio", "/finish", "/dynamics"))]
    asyncio.run(run())


def test_track_that_ends_is_sent_without_a_next_track():
    async def run():
        clock = Clock(duration=45000)
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        sender = _sender(sync)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        _pump(sync, clock, 45, idx)
        await asyncio.sleep(0.1)
        sender.cancel()
        assert len(al.jobs) == 1 and sync.feed.state == "sent"
    asyncio.run(run())


def test_too_short_listening_is_not_sent():
    async def run():
        clock = Clock()
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 10, idx)
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        _pump(sync, clock, 0.3, idx)
        assert sync.jobs.empty()
    asyncio.run(run())


def test_finished_track_is_neither_recorded_nor_sent_and_its_beats_are_known():
    beats = {"version": 2, "bpm": 123.4, "offset_ms": 210, "confidence": 0.8, "covered_ms": 45000}
    stored = {"complete": True, "duration_ms": 200000, "mapping_revision": 1, "beats": beats,
              "lines": [dict(l, state="done") for l in LINES]}

    async def run():
        clock = Clock()
        al = FakeAligner(result=stored)
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        _pump(sync, clock, 40, idx)
        assert sync.feed.state == "skip" and not sync.feed.pieces
        assert sync.beats_for("AAAAAAAAAAAAAAAAAAAAAA") == {"bpm": 123.4, "offset_ms": 210, "confidence": 0.8,
                                                           "covered_ms": 45000}
        assert sync.beats_for(None) is None and sync.beats_for("BBBBBBBBBBBBBBBBBBBBBB") is None
        # anderer Liedtext als gespeichert: neu auswerten
        stored["lines"][0]["text"] = "anders"
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        _pump(sync, clock, 0.3, 900000)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "record"
    asyncio.run(run())


def test_track_without_lyrics_is_sent_for_beats_only():
    async def run():
        clock = Clock()
        al = FakeAligner()
        sync = L.LyricSync(None, FakeLyrics([]), al, clock)
        sender = _sender(sync)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 35, idx)
        assert "AAAAAAAAAAAAAAAAAAAAAA" in sync.no_lyrics
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        _pump(sync, clock, 0.3, idx)
        await asyncio.sleep(0.1)
        sender.cancel()
        [(_, meta, _)] = al.jobs
        assert meta["beats_only"] is True and meta["lines"] == []
        # Takt schon bekannt: nicht noch einmal
        al2 = FakeAligner(result={"duration_ms": 200000, "beats": {"bpm": 90, "offset_ms": 1, "confidence": 0.7,
                                                                    "covered_ms": 1}})
        sync2 = L.LyricSync(None, FakeLyrics([]), al2, Clock())
        sync2.status = clock2 = Clock()
        _pump(sync2, clock2, 0.3, 0)
        await asyncio.sleep(0.15)
        assert sync2.feed.state == "skip" and sync2.beats_for("AAAAAAAAAAAAAAAAAAAAAA")["bpm"] == 90
    asyncio.run(run())


def _job(n=1):
    return ("AAAAAAAAAAAAAAAAAAAAAA", {"duration_ms": 200000, "lines": LINES, "mapping_revision": 1},
            [(0, b"\0" * 4 * n)])


def test_delivery_is_retried_after_an_outage_but_not_after_a_rejection(monkeypatch):
    monkeypatch.setattr(L, "ANALYZE_RETRY_DELAYS", (0.01, 0.01))

    class Outage(FakeAligner):
        def __init__(self, answers):
            super().__init__()
            self.answers = list(answers)

        async def call(self, method, path, **kw):
            self.calls.append((method, path))
            status = self.answers.pop(0)
            self.last_status = status
            return {"state": "started"} if status == 200 else None

    async def run():
        for answers, tries in (([None, 503, 200], 3), ([400], 1), ([None, None, None], 3)):
            al = Outage(answers)
            sync = L.LyricSync(None, FakeLyrics(LINES), al, Clock())
            await sync._deliver(_job())
            assert len(al.calls) == tries, answers
        al = Outage([404])                                       # Container ohne /analyze (zu alt)
        sync = L.LyricSync(None, FakeLyrics(LINES), al, Clock())
        await sync._deliver(_job())
        assert sync.state()["error"] and "zu alt" in sync.state()["error"]
    asyncio.run(run())


def test_only_the_newest_jobs_wait_while_the_container_is_slow():
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), Clock())
    for n in range(1, 5):
        sync._enqueue(_job(n))
    waiting = [len(j[2][0][1]) // 4 for j in sync.jobs._queue]
    assert waiting == [3, 4]


# --------------------------------------------------------------- Live-Dynamik direkt in der App
def _tone(freq, amp, frames):
    import math
    out = bytearray()
    for i in range(frames):
        v = int(amp * 32767 * math.sin(2 * math.pi * freq * i / RATE))
        out += struct.pack("<hh", v, v)
    return bytes(out)


def test_measure_separates_bass_from_treble_and_silence():
    bass, energy = L.measure(_tone(60, 0.5, 4410))
    hi_bass, hi_energy = L.measure(_tone(4000, 0.5, 4410))
    assert bass > 180 and energy > 180
    assert hi_energy > 180 and hi_bass < bass - 80
    assert L.measure(b"\0" * 4410 * 4) == (0, 0)


def test_live_dynamics_follow_the_heard_position_without_the_container():
    async def run():
        clock = Clock(pos=0.0)
        sync = L.LyricSync(None, FakeLyrics(LINES), None, clock, latency=lambda: 1000.0)
        idx = 0
        for k in range(30):                                      # 3 s: leise, dann laut
            amp = 0.02 if k < 15 else 0.6
            pcm = _tone(60, amp, 4410)
            clock.t0 -= 0.1
            sync.on_audio(idx, pcm, 0, None)
            idx += 4410
        tid = "AAAAAAAAAAAAAAAAAAAAAA"
        state = sync._dynamics_at(tid)                           # gehört: 3 s - 1 s Latenz = ~2 s -> laut
        assert state["valid"] and state["energy"] > 150 and state["bass_energy"] > 150
        clock.seek(1500)                                          # gehört ~0,5 s: leise
        clock.t0 = time.time()
        quiet = sync._dynamics_at(tid)
        assert quiet["valid"] and quiet["energy"] < state["energy"] - 60
        clock.paused = True
        assert not sync._dynamics_at(tid)["valid"]
        assert sync.jobs.empty()                                  # ohne Container keine Aufträge
    asyncio.run(run())


def test_seek_immediately_invalidates_live_dynamics():
    clock = Clock(pos=4500)
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), clock, latency=lambda: 4000)
    track_id = "AAAAAAAAAAAAAAAAAAAAAA"
    sync._dynamics_state = {"track_id": track_id, "valid": True, "frame_ms": 500,
                            "bass_energy": 200, "energy": 100, "onset_strength": 255,
                            "sampled_at_ms": int(time.time() * 1000)}
    assert sync.dynamics_for(track_id)["valid"]
    sync.mark_transport_change()
    assert sync.dynamics_for(track_id)["valid"] is False


def test_dynamics_reach_home_assistant_at_most_twice_a_second(monkeypatch):
    monkeypatch.setattr(L, "DYNAMICS_TICK_SECONDS", 0.01)
    got = []

    async def notify(state):
        got.append(time.monotonic())

    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), None, clock, latency=lambda: 0.0, dynamics_notify=notify)
        frame = [0]

        def changing(tid):
            frame[0] += 100
            return {"track_id": tid, "valid": True, "frame_ms": frame[0], "bass_energy": 1, "energy": 1,
                    "onset_strength": 0, "sampled_at_ms": int(time.time() * 1000)}
        sync._dynamics_at = changing
        sync.feed = L.TrackFeed("AAAAAAAAAAAAAAAAAAAAAA")
        task = asyncio.ensure_future(sync._poll_dynamics("AAAAAAAAAAAAAAAAAAAAAA"))
        await asyncio.sleep(1.2)
        task.cancel()
        assert 2 <= len(got) <= 3, len(got)
    asyncio.run(run())


def test_clock_maps_tap_audio_with_source_timeline_and_heard_without_offset():
    """R6: _now_position nutzt die Quellzeitachse, _heard_ms = Quelle − Latenz (ohne Nutzerversatz)."""
    from flex.clock import Clock as UhrClock

    uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"
    uhr = UhrClock(lambda: 1000.0, lambda: 300)
    uhr.update(uri, 20000, time.time_ns() // 1_000_000, 1.0)
    st = Clock(uri=uri, pos=20000)
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeAligner(), st, latency=lambda: 1000.0, clock=uhr)
    got_uri, pos = sync._now_position(time.monotonic_ns() - 500_000_000)
    assert got_uri == uri and abs(pos - 19500) <= 30           # Quelle, weder Latenz noch Versatz
    heard, _ = sync._heard_ms("AAAAAAAAAAAAAAAAAAAAAA")
    assert abs(heard - 19000) <= 30                            # Quelle − Latenz, ohne Versatz
