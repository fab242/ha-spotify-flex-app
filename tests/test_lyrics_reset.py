"""Analyse zurücksetzen: Vorschau mit einmaligem Token, erst dann wird gelöscht."""
import asyncio

import pytest

from flex import lyricsync as L
from flex.analysis.store import AlignError
from test_lyricsync import LINES, Clock, FakeLyrics, FakeRunner

CUR = "AAAAAAAAAAAAAAAAAAAAAA"


class ResetRunner(FakeRunner):
    """Zurücksetzen wie AnalysisRunner.reset: erst Token holen, dann mit Token löschen."""

    def __init__(self, reply=None):
        super().__init__()
        self.reply = {"deleted": 2, "missing": 1, "sessions": 0} if reply is None else reply
        self.tokens = {}

    def reset(self, ids, confirm):
        if confirm is None:
            token = f"tok{len(self.tokens)}"
            self.tokens[token] = list(ids)
            return {"confirm": token, "count": len(ids), "ttl_s": 60}
        if self.tokens.pop(confirm, None) != list(ids):
            raise AlignError("Zurücksetzen braucht die Bestätigung.")
        if isinstance(self.reply, Exception):
            raise self.reply
        self.resets.append(list(ids))
        return dict(self.reply)


def make(tmp_path, runner=None, playlists=None):
    idx = None
    if playlists is not None:
        async def lists():
            return [(pid, "s") for pid in playlists]

        async def tracks(pid):
            return list(playlists[pid]["ids"])

        idx = L.PlaylistIndex(lists, tracks, str(tmp_path / "pl.json"),
                              names=lambda: {pid: p["name"] for pid, p in playlists.items()})
        asyncio.run(idx.refresh(force=True))
    al = runner or ResetRunner()
    sync = L.LyricSync(None, FakeLyrics(LINES), al, Clock(uri=f"spotify:track:{CUR}"), playlists=idx)
    return sync, al


PL = {"PL1": {"name": "Sport", "ids": ["B" * 22, "C" * 22]}, "PL2": {"name": "Leer", "ids": []}}


def test_preview_gives_label_count_and_token_and_deletes_nothing(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    assert prev["label"] == "Sport" and prev["count"] == 2 and prev["ttl_s"] == 60 and prev["token"]
    assert not al.resets


def test_apply_confirms_with_runner_token_and_clears_caches(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    sync.beats["B" * 22] = {"bpm": 120}
    sync.no_lyrics.add("C" * 22)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    res = asyncio.run(sync.reset_apply(prev["token"]))
    assert al.resets == [["B" * 22, "C" * 22]] and not al.tokens       # Token eingelöst
    assert res == {"deleted": 2, "missing": 1, "sessions": 0, "count": 2}
    assert "B" * 22 not in sync.beats and "C" * 22 not in sync.no_lyrics


def test_current_track_can_be_reset(tmp_path):
    sync, al = make(tmp_path)
    prev = asyncio.run(sync.reset_preview("current", ""))
    assert prev["count"] == 1 and prev["label"] == "Lied"
    asyncio.run(sync.reset_apply(prev["token"]))
    assert al.resets == [[CUR]]


def test_token_works_once(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    asyncio.run(sync.reset_apply(prev["token"]))
    with pytest.raises(ValueError):
        asyncio.run(sync.reset_apply(prev["token"]))
    assert len(al.resets) == 1


def test_expired_token_is_rejected(tmp_path, monkeypatch):
    sync, al = make(tmp_path, playlists=PL)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    real = L.time.monotonic
    monkeypatch.setattr(L.time, "monotonic", lambda: real() + 61)
    with pytest.raises(ValueError):
        asyncio.run(sync.reset_apply(prev["token"]))
    assert not al.resets


def test_unknown_or_empty_playlist_is_rejected_without_runner_call(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    for target in ("PL2", "NOPE"):
        with pytest.raises(ValueError):
            asyncio.run(sync.reset_preview("playlist", target))
    assert not al.resets


def test_runner_error_leaves_caches_untouched(tmp_path):
    sync, al = make(tmp_path, runner=ResetRunner(reply=OSError("Platte voll")), playlists=PL)
    sync.beats["B" * 22] = {"bpm": 120}
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    with pytest.raises(RuntimeError):
        asyncio.run(sync.reset_apply(prev["token"]))
    assert "B" * 22 in sync.beats


def test_targets_list_current_track_and_playlists_with_names(tmp_path):
    sync, _ = make(tmp_path, playlists=PL)
    t = sync.reset_targets()
    assert t["current"] == {"id": CUR, "name": "Lied"}
    assert t["playlists"] == [{"id": "PL1", "name": "Sport", "tracks": 2}]


def test_playlist_over_500_tracks_is_sent_in_blocks_of_500(tmp_path):
    big = {"PLBIG": {"name": "Groß", "ids": [f"T{i:021d}" for i in range(1200)]}}
    sync, al = make(tmp_path, runner=ResetRunner(reply={"deleted": 500, "missing": 0, "sessions": 0}), playlists=big)
    prev = asyncio.run(sync.reset_preview("playlist", "PLBIG"))
    assert prev["count"] == 1200
    res = asyncio.run(sync.reset_apply(prev["token"]))
    sizes = [len(ids) for ids in al.resets]
    assert sizes == [500, 500, 200] and res["deleted"] == 1500 and res["count"] == 1200


def test_reset_stops_the_running_recording_of_that_track(tmp_path):
    sync, al = make(tmp_path)
    sync.feed = L.TrackFeed(CUR)
    sync.feed.state = "record"
    sync.feed.pieces.append((0, b"\0" * 8))
    prev = asyncio.run(sync.reset_preview("current", ""))
    asyncio.run(sync.reset_apply(prev["token"]))
    assert al.resets == [[CUR]]                                 # Warteschlange räumt der Runner selbst
    assert sync.feed.state == "off" and not sync.feed.pieces   # Mitschnitt wird nicht mehr übergeben
