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


class FakeRunner:
    """Analyse-Warteschlange ohne Kindprozess: merkt sich Aufträge, liefert ein gespeichertes Ergebnis."""

    def __init__(self, result=None):
        self.result, self.jobs, self.calls, self.resets = result, [], [], []

    def submit(self, track_id, meta, pieces):
        self.jobs.append((track_id, meta, pieces))
        return "running"

    def track(self, track_id):
        self.calls.append(("track", track_id))
        return self.result

    async def lookup(self, ids):
        self.calls.append(("lookup", list(ids)))
        return {"AAAAAAAAAAAAAAAAAAAAAA": {"complete": True, "aligned": 5, "total": 5}}

    def reset(self, ids, confirm):
        raise AssertionError("nicht erwartet")

    def state(self):
        return {"running": None, "waiting": None, "done": 3, "dropped": 1, "failed": 0, "last_errors": [],
                "min_mem_available_mb": 2500}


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


async def _until(cond, timeout=3.0):
    """Warten, bis die Vorbereitung im Hintergrund fertig ist (statt fester Pause; CI-Runner sind langsamer)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond() and loop.time() < end:
        await asyncio.sleep(0.01)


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
        al = FakeRunner()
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
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(result=res), Clock())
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
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), Clock(), tap_path=path)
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
            sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock)
            idx = _pump(sync, clock, 0.5, start_index=0, queued=queued)
            await _wait(clock, 0.15)
            _pump(sync, clock, 12.0, start_index=idx, queued=queued)
            res[queued] = sync.feed.pieces[0][0]
        assert abs((res[65536] - res[0]) - 65536 / 4 / L.RATE * 1000) <= 2, res
    asyncio.run(run())


def test_without_analysis_nothing_is_recorded_and_coverage_is_unavailable():
    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), None, clock)
        r = await sync.coverage(["spotify:track:4uLU6hMCjMI75M1A2tKUQC"])
        assert r["available"] is False
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.1)
        assert sync.feed.state == "skip" and not sync.feed.pieces
        assert sync.state()["configured"] is False and sync.state()["reachable"] is False
        assert await sync.health() == {"configured": False}
        out = await sync.for_track("spotify:track:AAAAAAAAAAAAAAAAAAAAAA", "Lied", "Band", None, 200000)
        assert out["analysis"] == "off"
        with pytest.raises(RuntimeError):
            await sync.reset_apply((await sync.reset_preview("current", ""))["token"])
    asyncio.run(run())


def test_pending_skips_exact_and_tracks_without_lyrics(tmp_path):
    class Cov(FakeRunner):
        async def lookup(self, ids):
            return {"AAAAAAAAAA": {"complete": True, "aligned": 4, "total": 5}, "BBBBBBBBBB": {"complete": False}}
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
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock, playlists=idx)
        _pump(sync, clock, 0.3, 0)
        await asyncio.sleep(0.15)
        _pump(sync, clock, 12, 20000)
        assert sync.feed.state == "off" and not sync.feed.pieces
        assert not al.calls                                                      # Analyse nicht bemüht
        assert idx.playlists.keys() == {"PL1", "PL2"}                           # fremde Playlist zählt nicht
        # Titel aus einer Playlist wird analysiert
        clock.uri = "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"
        clock.seek(0)
        _pump(sync, clock, 0.3, 40000)
        await _until(lambda: sync.feed.state != "pending")
        assert sync.feed.state == "record"
        # Titel wird zu PL2 hinzugefügt: neuer Snapshot -> beim nächsten Abspielen dabei (Drossel abgelaufen)
        content["PL2"] = ["BBBBBBBBBBBBBBBBBBBBBB"]
        lists[1] = ("PL2", "s2")
        idx.refreshed_at -= idx.MISS_REFRESH_S + 1
        calls["tracks"].clear()
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, 80000)
        await _until(lambda: sync.feed.state != "pending")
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

    async def run():
        lyr = L.Lyrics(None, "t", custom_dir=str(tmp_path / "own"))

        async def none(*a):                     # lrclib kennt den Titel nicht
            return {"lines": [], "text": "", "source": None}
        lyr._fetch = none
        al = FakeRunner()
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
        al = FakeRunner()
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
        al = FakeRunner()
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
        runner = FakeRunner()
        sync = L.LyricSync(None, lyr, runner, Clock())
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
        assert not runner.jobs
        assert lyr.custom("spotify:track:AAAAAAAAAAAAAAAAAAAAAA")["plain_lines"] == ["neu", "Text"]
    asyncio.run(run())


def test_mapping_diagnostics_are_recorded():
    async def run():
        clock = Clock(pos=0.0)
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock, latency=lambda: 4500.0)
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



# ------------------------------------------------------------------ verworfenes Audio (Fehlersuche, 2.0.0-b3)
class BufferingClock(Clock):
    """Soloist meldet zuerst „buffering“: Position steht auf 0, obwohl schon Audio fließt."""
    buffering = False

    def __call__(self):
        st, at = super().__call__()
        if self.buffering:
            st["track"]["position"] = 0
        return st, at


def test_buffering_then_playing_jump_is_counted_as_seek_flush(caplog):
    async def run():
        clock = BufferingClock(pos=0.0)
        clock.buffering = True
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.23, 0)               # 9 Nachrichten bei Position 0 (weniger als 20)
        clock.buffering = False
        clock.pos0 += 2000                              # „playing“ meldet die echte Position: Sprung > SEEK_JUMP_MS
        await _until(lambda: sync.feed.state == "record")
        idx = _pump(sync, clock, 35, idx)
        feed = sync.feed
        assert 180 <= feed.dropped_ms["seek_flush"] <= 240, feed.dropped_ms
        assert feed.dropped_ms["unstable_flush"] == 0
        assert feed.first_recorded_ms >= 2000
        d = sync.diag["AAAAAAAAAAAAAAAAAAAAAA"]
        assert d["first_recorded_ms"] == feed.first_recorded_ms and 180 <= d["dropped_ms"]["seek_flush"] <= 240
        assert set(d["dropped_ms"]) == set(L.DROP_REASONS)
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        with caplog.at_level("INFO", logger=L._LOGGER.name):
            _pump(sync, clock, 0.1, idx)
        assert len(al.jobs) == 1
        summary = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Mitschnitt ")]
        assert len(summary) == 1 and "seek_flush" in summary[0] and "erstes Audio bei" in summary[0], summary
        assert (await sync.track_detail("AAAAAAAAAAAAAAAAAAAAAA"))["app_mapping"]["dropped_ms"]["seek_flush"] >= 180
    asyncio.run(run())


def test_dropped_audio_is_counted_by_reason(monkeypatch):
    async def run():
        clock = Clock(pos=0.0)
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _until(lambda: sync.feed.state == "record")
        feed = sync.feed
        block = b"\0" * 4410 * 4                                       # 100 ms
        # alter Block vor einem Seek
        sync.mark_transport_change()
        sync.on_audio(idx, block, captured_ns=time.monotonic_ns() - 1_000_000_000)
        assert round(feed.dropped_ms["stale_block"]) == 100
        # keine Position (pausiert)
        clock.paused = True
        sync.on_audio(idx, block)
        clock.paused = False
        assert round(feed.dropped_ms["no_position"]) == 100
        # Lücke im Abzweig, bevor 20 Positionswerte stabil sind: Puffer verworfen
        feed.diffs.clear()
        idx = _pump(sync, clock, 0.1, idx)
        before = len(feed.buf) / 4 / RATE * 1000
        _pump(sync, clock, 0.05, idx + 5000)
        assert abs(feed.dropped_ms["unstable_flush"] - before) < 1
        # Höchstmenge im Speicher erreicht
        monkeypatch.setattr(L, "MAX_RECORD_BYTES", feed.piece_bytes)
        _pump(sync, clock, 1.5, idx + 10000)
        assert feed.dropped_ms["max_bytes"] > 400
        assert feed.dropped_ms["seek_flush"] == 0
    asyncio.run(run())


def test_audio_before_track_start_is_counted():
    async def run():
        clock = Clock(pos=-800.0)          # Position noch vor dem Titelanfang
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock)
        _pump(sync, clock, 3, 0)
        feed = sync.feed
        # die ersten ~0,8 s (minus Vorlauf) liegen vor 0: verworfen bzw. abgeschnitten, nichts anderes
        assert 650 <= feed.dropped_ms["before_start"] <= 800, feed.dropped_ms
        assert feed.first_recorded_ms == 0
        assert sum(v for k, v in feed.dropped_ms.items() if k != "before_start") == 0
        await asyncio.sleep(0.1)
    asyncio.run(run())


def test_fxt3_capture_time_removes_five_second_fifo_delay():
    """Old PCM must not inherit the Spotify position at the much later FIFO read."""
    async def run():
        clock = Clock(pos=5000.0)  # Spotify has advanced while 5s of PCM waited
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock, latency=lambda: 4500.0)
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
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock)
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
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), Clock(), tap_path=path)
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
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock)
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
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock, latency=lambda: 4000)
    track_id = "AAAAAAAAAAAAAAAAAAAAAA"
    sync._dynamics_state = {"track_id": track_id, "valid": True, "frame_ms": 500,
                            "bass_energy": 200, "energy": 100, "onset_strength": 255,
                            "sampled_at_ms": int(time.time() * 1000)}
    assert sync.dynamics_for(track_id)["valid"]
    sync.mark_transport_change()
    assert sync.dynamics_for(track_id)["valid"] is False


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
        sync = L.LyricSync(None, FakeLyrics(lines), FakeRunner(result=res), Clock())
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
def test_heard_track_is_sent_in_one_request_after_the_track_change():
    async def run():
        clock = Clock()
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 40, idx)
        assert not al.jobs                                     # während des Titels nichts übergeben
        heard_feed = sync.feed
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, idx)
        await asyncio.sleep(0.1)
        [(tid, meta, pieces)] = al.jobs
        assert tid == "AAAAAAAAAAAAAAAAAAAAAA" and meta["duration_ms"] == 200000
        assert meta["lines"] == LINES and not meta.get("beats_only") and meta["mapping_revision"] == 0
        heard = sum(len(p) for _, p in pieces) / 4 / RATE
        assert 39 <= heard <= 42 and pieces[0][0] < 100
        # Speicher: nach der Übergabe hält nur noch der Auftrag das Audio
        assert heard_feed.state == "sent" and heard_feed.pieces == [] and heard_feed.piece_bytes == 0
        assert sync.state()["tap_messages"] > 1000
    asyncio.run(run())


def test_track_that_ends_is_sent_without_a_next_track():
    async def run():
        clock = Clock(duration=45000)
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        _pump(sync, clock, 45, idx)
        await asyncio.sleep(0.1)
        assert len(al.jobs) == 1 and sync.feed.state == "sent"
    asyncio.run(run())


def test_stale_position_after_track_change_does_not_end_the_new_track():
    """b10 („You May Start“): Kurz nach dem Titelwechsel meldet der Status noch die Position am Ende des
    vorigen, längeren Titels. Dieses Audio liegt hinter dem Titelende und darf die Übergabe nicht auslösen."""
    async def run():
        clock = Clock(pos=633699.0, duration=60000)
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        assert sync.feed.state == "record"
        idx = _pump(sync, clock, 2.0, idx)                    # noch alte Position: hinter dem Titelende
        assert not al.jobs and sync.feed.state == "record"
        assert sync.feed.dropped_ms["beyond_end"] > 0 and sync.feed.pieces == []
        clock.seek(0)                                          # richtige Position kommt an
        idx = _pump(sync, clock, 40, idx)
        assert not al.jobs and sync.feed.state == "record"
        _pump(sync, clock, 21, idx)                            # bis zum echten Titelende
        await asyncio.sleep(0.1)
        [(_, _, pieces)] = al.jobs
        heard = sum(len(p) for _, p in pieces) / 4 / RATE
        assert heard >= 55 and pieces[0][0] < 2000
    asyncio.run(run())


def test_short_audio_near_the_end_does_not_end_the_track_early():
    """b10: Weniger als die Mindestdauer gehört und schon „am Ende“ – weiter mitschneiden statt abschließen."""
    async def run():
        clock = Clock(pos=58500.0, duration=60000)
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        _pump(sync, clock, 1.0, idx)
        assert not al.jobs and sync.feed.state == "record"
    asyncio.run(run())


def test_too_short_listening_is_not_sent():
    async def run():
        clock = Clock()
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 10, idx)
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        _pump(sync, clock, 0.3, idx)
        assert not al.jobs
    asyncio.run(run())


def test_failing_submit_never_reaches_playback():
    class Broken(FakeRunner):
        def submit(self, track_id, meta, pieces):
            raise RuntimeError("kaputt")

    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), Broken(), clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 35, idx)
        heard_feed = sync.feed
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, idx)                            # keine Ausnahme beim Titelwechsel
        assert sync.feed.track_id == "BBBBBBBBBBBBBBBBBBBBBB" and not heard_feed.pieces
    asyncio.run(run())


def test_finished_track_is_neither_recorded_nor_sent_and_its_beats_are_known():
    beats = {"version": 2, "bpm": 123.4, "offset_ms": 210, "confidence": 0.8, "covered_ms": 45000,
             "duration_ms": 200000, "mapping_revision": 1}
    stored = {"complete": True, "duration_ms": 200000, "mapping_revision": 1, "beats": beats,
              "aligned": 2, "total": 2, "lines": [dict(l, state="done") for l in LINES]}

    async def run():
        clock = Clock()
        al = FakeRunner(result=stored)
        sync = L.LyricSync(None, FakeLyrics(LINES), al, clock)
        idx = _pump(sync, clock, 0.5, 0, capture_age_ms=0)       # FXT3: Mapping-Revision 1
        await _wait(clock, 0.15)
        _pump(sync, clock, 40, idx, capture_age_ms=0)
        assert sync.feed.state == "skip" and not sync.feed.pieces
        assert sync.beats_for("AAAAAAAAAAAAAAAAAAAAAA") == {"bpm": 123.4, "offset_ms": 210, "confidence": 0.8,
                                                           "covered_ms": 45000}
        assert sync.beats_for(None) is None and sync.beats_for("BBBBBBBBBBBBBBBBBBBBBB") is None
        # anderer Liedtext als gespeichert: neu auswerten
        stored["lines"][0]["text"] = "anders"
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        _pump(sync, clock, 0.3, 900000, capture_age_ms=0)
        await asyncio.sleep(0.15)
        assert sync.feed.state == "record" and not sync.feed.meta.get("beats_only")
    asyncio.run(run())


def test_complete_lyrics_without_beats_are_recorded_for_beats_only():
    stored = {"complete": True, "duration_ms": 200000, "mapping_revision": 0, "aligned": 2, "total": 2,
              "lines": [dict(l, state="done") for l in LINES]}

    async def run():
        clock = Clock()
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(result=stored), clock)
        _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        assert sync.feed.state == "record" and sync.feed.meta["beats_only"] is True
    asyncio.run(run())


def test_track_without_lyrics_is_sent_for_beats_only():
    async def run():
        clock = Clock()
        al = FakeRunner()
        sync = L.LyricSync(None, FakeLyrics([]), al, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 35, idx)
        assert "AAAAAAAAAAAAAAAAAAAAAA" in sync.no_lyrics
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        _pump(sync, clock, 0.3, idx)
        await asyncio.sleep(0.1)
        [(_, meta, _)] = al.jobs
        assert meta["beats_only"] is True and meta["lines"] == []
        # Takt schon bekannt: nicht noch einmal
        al2 = FakeRunner(result={"duration_ms": 200000, "beats": {"version": 1, "bpm": 90, "offset_ms": 1,
                                                                   "confidence": 0.7, "covered_ms": 1,
                                                                   "duration_ms": 200000, "mapping_revision": 0}})
        sync2 = L.LyricSync(None, FakeLyrics([]), al2, Clock())
        sync2.status = clock2 = Clock()
        _pump(sync2, clock2, 0.3, 0)
        await asyncio.sleep(0.15)
        assert sync2.feed.state == "skip" and sync2.beats_for("AAAAAAAAAAAAAAAAAAAAAA")["bpm"] == 90
    asyncio.run(run())


def test_stop_drops_jobs_on_restart(tmp_path):
    """Neustart mit laufendem Auftrag: nichts gespeichert, beim nächsten Abspielen wird neu mitgeschnitten."""
    from flex.analysis.runner import AnalysisRunner
    from flex.analysis.store import Store
    from test_analysis_runner import FakeSpawn

    model = tmp_path / "align" / "mms-fa.onnx"
    model.parent.mkdir()
    model.write_bytes(b"x")

    def runner(spawn):
        return AnalysisRunner(Store(tmp_path / "tracks"), 3, spawn=spawn, mem_available=lambda: 4000,
                              model_path=str(model), poll_s=0.01, kill_grace_s=0.05)

    async def run():
        clock = Clock()
        spawn = FakeSpawn()
        first = runner(spawn)
        sync = L.LyricSync(None, FakeLyrics(LINES), first, clock)
        idx = _pump(sync, clock, 0.5, 0)
        await _wait(clock, 0.15)
        idx = _pump(sync, clock, 35, idx)
        clock.uri = "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"
        clock.seek(0)
        _pump(sync, clock, 0.3, idx)
        await asyncio.sleep(0.05)
        assert first.state()["running"] == "AAAAAAAAAAAAAAAAAAAAAA" and len(spawn.procs) == 1
        await sync.stop()
        await first.stop()                                        # wie server.shutdown
        assert spawn.procs[0].terminated and first.state()["running"] is None
        assert first.store.ids() == set()
        # nach dem Neustart: derselbe Titel wird erneut mitgeschnitten
        clock2 = Clock()
        again = L.LyricSync(None, FakeLyrics(LINES), runner(FakeSpawn()), clock2)
        _pump(again, clock2, 0.5, 0)
        await _wait(clock2, 0.15)
        assert again.feed.track_id == "AAAAAAAAAAAAAAAAAAAAAA" and again.feed.state == "record"
    asyncio.run(run())


def test_state_and_health_keep_their_shape_and_show_the_runner():
    async def run():
        sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), Clock())
        st = sync.state()
        assert st["configured"] is True and st["reachable"] is True and st["tap_messages"] == 0
        assert st["done"] == 3 and st["dropped"] == 1 and st["min_mem_available_mb"] == 2500
        assert {"error", "current", "scope", "playlist_tracks", "running", "waiting", "failed",
                "last_errors"} <= st.keys()
        h = await sync.health()
        assert h["configured"] and h["reachable"] and h["aligner"]["done"] == 3
        assert {"error", "no_lyrics", "scope", "playlists"} <= h.keys()
    asyncio.run(run())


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
        assert sync.feed.state == "skip"                          # ohne Analyse keine Aufträge
    asyncio.run(run())


def test_seek_immediately_invalidates_live_dynamics():
    clock = Clock(pos=4500)
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), clock, latency=lambda: 4000)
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
    sync = L.LyricSync(None, FakeLyrics(LINES), FakeRunner(), st, latency=lambda: 1000.0, clock=uhr)
    got_uri, pos = sync._now_position(time.monotonic_ns() - 500_000_000)
    assert got_uri == uri and abs(pos - 19500) <= 30           # Quelle, weder Latenz noch Versatz
    heard, _ = sync._heard_ms("AAAAAAAAAAAAAAAAAAAAAA")
    assert abs(heard - 19000) <= 30                            # Quelle − Latenz, ohne Versatz
