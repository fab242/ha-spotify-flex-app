"""Analyse zurücksetzen: Vorschau mit einmaligem Token, erst dann wird gelöscht."""
import asyncio

import pytest

from flex import lyricsync as L
from test_lyricsync import LINES, Clock, FakeAligner, FakeLyrics

CUR = "AAAAAAAAAAAAAAAAAAAAAA"


class ResetAligner(FakeAligner):
    def __init__(self, reply=None):
        super().__init__()
        self.reply = {"deleted": 2, "missing": 1, "sessions": 0} if reply is None else reply

    async def call(self, method, path, **kw):
        if path == "/reset":
            self.calls.append((method, path, kw.get("json_body"), None, None))
            return self.reply or None
        return await super().call(method, path, **kw)


def make(tmp_path, aligner=None, playlists=None):
    idx = None
    if playlists is not None:
        async def lists():
            return [(pid, "s") for pid in playlists]

        async def tracks(pid):
            return list(playlists[pid]["ids"])

        idx = L.PlaylistIndex(lists, tracks, str(tmp_path / "pl.json"),
                              names=lambda: {pid: p["name"] for pid, p in playlists.items()})
        asyncio.run(idx.refresh(force=True))
    al = aligner or ResetAligner()
    sync = L.LyricSync(None, FakeLyrics(LINES), al, Clock(uri=f"spotify:track:{CUR}"), playlists=idx)
    return sync, al


PL = {"PL1": {"name": "Sport", "ids": ["B" * 22, "C" * 22]}, "PL2": {"name": "Leer", "ids": []}}


def test_preview_gives_label_count_and_token_and_deletes_nothing(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    assert prev["label"] == "Sport" and prev["count"] == 2 and prev["ttl_s"] == 60 and prev["token"]
    assert not [c for c in al.calls if c[1] == "/reset"]


def test_apply_calls_aligner_with_confirm_reset_and_clears_caches(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    sync.beats["B" * 22] = {"bpm": 120}
    sync.no_lyrics.add("C" * 22)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    res = asyncio.run(sync.reset_apply(prev["token"]))
    call = [c for c in al.calls if c[1] == "/reset"][0]
    assert call[2] == {"ids": ["B" * 22, "C" * 22], "confirm": "RESET"}
    assert res == {"deleted": 2, "missing": 1, "sessions": 0, "count": 2}
    assert "B" * 22 not in sync.beats and "C" * 22 not in sync.no_lyrics


def test_current_track_can_be_reset(tmp_path):
    sync, al = make(tmp_path)
    prev = asyncio.run(sync.reset_preview("current", ""))
    assert prev["count"] == 1 and prev["label"] == "Lied"
    asyncio.run(sync.reset_apply(prev["token"]))
    assert [c for c in al.calls if c[1] == "/reset"][0][2]["ids"] == [CUR]


def test_token_works_once(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    asyncio.run(sync.reset_apply(prev["token"]))
    with pytest.raises(ValueError):
        asyncio.run(sync.reset_apply(prev["token"]))
    assert len([c for c in al.calls if c[1] == "/reset"]) == 1


def test_expired_token_is_rejected(tmp_path, monkeypatch):
    sync, al = make(tmp_path, playlists=PL)
    prev = asyncio.run(sync.reset_preview("playlist", "PL1"))
    real = L.time.monotonic
    monkeypatch.setattr(L.time, "monotonic", lambda: real() + 61)
    with pytest.raises(ValueError):
        asyncio.run(sync.reset_apply(prev["token"]))
    assert not [c for c in al.calls if c[1] == "/reset"]


def test_unknown_or_empty_playlist_is_rejected_without_aligner_call(tmp_path):
    sync, al = make(tmp_path, playlists=PL)
    for target in ("PL2", "NOPE"):
        with pytest.raises(ValueError):
            asyncio.run(sync.reset_preview("playlist", target))
    assert not [c for c in al.calls if c[1] == "/reset"]


def test_aligner_error_leaves_caches_untouched(tmp_path):
    sync, al = make(tmp_path, aligner=ResetAligner(reply={}), playlists=PL)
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
