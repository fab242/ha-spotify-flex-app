"""Liedtext-Quellen: lrclib (genau, bereinigt, Suche) und Netease als Ausweichquelle.
Alle Titel und Texte hier sind ausgedacht."""
import asyncio

from flex import lyricsync as L

SYNCED = "[00:01.00]Erste ausgedachte Zeile\n[00:04.50]Zweite ausgedachte Zeile"
NE_SYNCED = "[00:00.00]作词 : Jemand\n[00:00.50]作曲 : Jemand\n[00:02.00]Ausgedachte Zeile A\n[00:05.00]Ausgedachte Zeile B"


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status = data, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self.data


class Session:
    """Antwortet je nach URL-Ende über eine Funktion (path, params) -> Daten | None."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        data = self.handler(url, params or {})
        return Resp(data, 200 if data is not None else 404)


def run(coro):
    return asyncio.run(coro)


def test_clean_title():
    assert L.clean_title("Sonnenlied - Remastered 2011") == "Sonnenlied"
    assert L.clean_title("Sonnenlied (feat. Jemand)") == "Sonnenlied"
    assert L.clean_title("Sonnenlied - Radio Edit") == "Sonnenlied"
    assert L.clean_title("Sonnenlied - Live at Nirgendwo") == "Sonnenlied"
    assert L.clean_title("Rot - Grün") == "Rot - Grün"          # echter Bindestrich im Titel bleibt


def test_lrclib_exact_hit_wins_and_netease_not_asked():
    def h(url, p):
        return {"syncedLyrics": SYNCED} if url.endswith("lrclib.net/api/get") else None
    s = Session(h)
    res = run(L.Lyrics(s, "t").fetch("spotify:track:X", "Sonnenlied", "Band", "Album", 200000))
    assert res["source"] == "lrclib" and [l["t"] for l in res["lines"]] == [1000, 4500]
    assert not any("163.com" in u for u, _ in s.calls)


def test_cleaned_title_second_try():
    def h(url, p):
        if url.endswith("lrclib.net/api/get") and p["track_name"] == "Sonnenlied":
            assert "album_name" not in p
            return {"syncedLyrics": SYNCED}
        return None
    res = run(L.Lyrics(Session(h), "t").fetch("u", "Sonnenlied - Remastered 2011", "Band", "Best of", 200000))
    assert res["lines"] and res["source"] == "lrclib"


def test_search_drops_wrong_length_and_wrong_title():
    def h(url, p):
        if url.endswith("/search"):
            return [{"trackName": "Sonnenlied", "duration": 260, "syncedLyrics": SYNCED},      # Live-Fassung
                    {"trackName": "Ganz anderes Lied", "duration": 200, "syncedLyrics": SYNCED},
                    {"trackName": "Sonnenlied", "duration": 201, "syncedLyrics": "[00:09.00]Richtig"}]
        return None
    res = run(L.Lyrics(Session(h), "t", extra_sources=False).fetch("u", "Sonnenlied", "Band", None, 200000))
    assert res["lines"] == [{"t": 9000, "text": "Richtig"}]


def test_netease_fallback_strips_credits_and_checks_match():
    def h(url, p):
        if url.endswith("/search/get"):
            return {"result": {"songs": [
                {"id": 1, "name": "Sonnenlied", "artists": [{"name": "Andere Band"}], "duration": 200000},
                {"id": 2, "name": "Sonnenlied", "artists": [{"name": "Band"}], "duration": 330000},
                {"id": 3, "name": "Sonnenlied", "artists": [{"name": "Band"}], "duration": 199000}]}}
        if url.endswith("/song/lyric"):
            assert p["id"] == "3"
            return {"lrc": {"lyric": NE_SYNCED}}
        return None
    res = run(L.Lyrics(Session(h), "t").fetch("u", "Sonnenlied", "Band", None, 200000))
    assert res["source"] == "netease"
    assert [l["text"] for l in res["lines"]] == ["Ausgedachte Zeile A", "Ausgedachte Zeile B"]


def test_synced_from_netease_beats_plain_from_lrclib():
    def h(url, p):
        if url.endswith("lrclib.net/api/get"):
            return {"plainLyrics": "Nur Klartext"}
        if url.endswith("/search/get"):
            return {"result": {"songs": [{"id": 7, "name": "Sonnenlied", "artists": [{"name": "Band"}],
                                          "duration": 200000}]}}
        if url.endswith("/song/lyric"):
            return {"lrc": {"lyric": NE_SYNCED}}
        return None
    res = run(L.Lyrics(Session(h), "t").fetch("u", "Sonnenlied", "Band", None, 200000))
    assert res["source"] == "netease" and res["lines"]


def test_plain_lrclib_kept_when_nothing_synced():
    def h(url, p):
        return {"plainLyrics": "Nur Klartext"} if url.endswith("lrclib.net/api/get") else None
    res = run(L.Lyrics(Session(h), "t").fetch("u", "Sonnenlied", "Band", None, 200000))
    assert res == {"lines": [], "text": "Nur Klartext", "source": "lrclib"}


def test_miss_is_remembered():
    s = Session(lambda url, p: None)
    lyr = L.Lyrics(s, "t")

    async def twice():
        await lyr.fetch("u", "Sonnenlied", "Band", None, 200000)
        n = len(s.calls)
        res = await lyr.fetch("u", "Sonnenlied", "Band", None, 200000)
        return n, len(s.calls), res
    n1, n2, res = run(twice())
    assert n1 > 0 and n1 == n2 and res["source"] is None


def test_extra_sources_off():
    s = Session(lambda url, p: None)
    run(L.Lyrics(s, "t", extra_sources=False).fetch("u", "Sonnenlied", "Band", None, 200000))
    assert not any("163.com" in u for u, _ in s.calls)
