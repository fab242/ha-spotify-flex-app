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

    async def call(self, method, path, *, json_body=None, data=None, params=None, timeout=20):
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
        assert abs(audio[1][2][0] - 10000 - ahead) <= 45, audio[1][2][0]   # Wanduhr: Spielraum für langsame Testläufe
        clock.seek(120000)                                        # gespult auf 2:00
        sent.clear()
        _pump(sync, clock, 12.0, start_index=idx)
        pos = [i[2][0] for i in sent if i[0] == "audio"]
        assert abs(pos[0] - 20000 - ahead) <= 60          # Rest vor dem Spulen behält seine Position
        assert abs(pos[1] - 120000 - ahead) <= 60, pos    # danach geht es exakt bei 2:00 weiter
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
        al.result = {"complete": True, "aligned": 1, "total": 2, "rough": "done", "untimed": True,
                     "lines": [{"t": 9100, "text": "Erste Zeile", "state": "done",
                                "words": [{"w": "Erste", "s": 9100, "e": 9400},
                                          {"w": "Zeile", "s": 9500, "e": 9900}]},
                               {"t": 15000, "text": "zweite Zeile", "state": "failed", "words": None}]}
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert not out["exact"] and out["analysis"] == "unsure"
        assert out["text"] == "Erste Zeile\\nzweite Zeile" and out["lines"] == []
        al.result["aligned"] = 2
        al.result["lines"][1]["state"] = "done"
        al.result["lines"][1]["words"] = [{"w": "zweite", "s": 15000, "e": 15200},
                                            {"w": "Zeile", "s": 15300, "e": 15700}]
        out = await sync.for_track(uri, "Lied", "Band", None, 200000)
        assert out["exact"] and out["text"] == "" and [l["t"] for l in out["lines"]] == [9100, 15000]
        assert out["lines"][0]["words"][1]["s"] == 9500 and out["lines"][1]["words"][0]["s"] == 15000
        # mit LRC-Zeiten wie lrclib; leer = löschen
        assert sync.set_custom(uri, "[00:09.00]Erste Zeile")["timed"]
        assert sync.set_custom(uri, "  ")["custom"] is False and lyr.custom(uri) is None
    asyncio.run(run())


def test_custom_unfinished_compressed_rough_times_do_not_animate(tmp_path):
    """80 Zeilen mit falschen 0..42-s-Grobzeiten bleiben ungetaktet, bis geprüft."""
    uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"

    async def run():
        lyr = L.Lyrics(None, "t", custom_dir=str(tmp_path / "own"))
        sync = L.LyricSync(None, lyr, FakeAligner(), Clock())
        sync.set_custom(uri, "\\n".join(f"Line {i} with words" for i in range(80)))
        plain = lyr.custom(uri)["plain_lines"]
        sync.aligner.result = {
            "untimed": True, "rough": "done", "complete": False, "aligned": 0, "total": 80,
            "lines": [{"t": i * 530, "text": line, "state": "failed" if i >= 25 else "open",
                       "words": None} for i, line in enumerate(plain)],
        }
        out = await sync.for_track(uri, "Test", "Band", None, 231000)
        assert out["analysis"] == "running" and not out["exact"]
        assert out["text"] == "\\n".join(plain) and not out["lines"]
        sync.aligner.result["complete"] = True
        out = await sync.for_track(uri, "Test", "Band", None, 231000)
        assert out["analysis"] == "unsure" and not out["lines"]
        # Auch "complete" und eine hohe Trefferquote genügen nicht, wenn einzelne
        # Zeilen weiterhin nur unvalidierte Grobzeiten tragen.
        sync.aligner.result["aligned"] = 79
        for l in sync.aligner.result["lines"][:-1]:
            l["state"] = "done"
            l["words"] = [{"w": "Line", "s": l["t"], "e": l["t"] + 120}]
        out = await sync.for_track(uri, "Test", "Band", None, 231000)
        assert out["analysis"] == "unsure" and out["text"] == "\\n".join(plain) and not out["lines"]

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
        assert abs(audio[1][2][0] - 10000 - ahead) < 100, audio[1][2][0]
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
