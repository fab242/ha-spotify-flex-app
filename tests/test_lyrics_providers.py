"""Offline-Fixtures für neue API-Fallbacks: keine echten Liedtexte oder Netzwerkzugriffe."""
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flex.lyrics_providers import ExtraLyricsProviders, parse_lrc, parse_qrc, parse_ttml


class FakeResponse:
    def __init__(self, data=None, status=200, headers=None):
        self.status = status
        self.headers = {"Content-Type": "application/json", **(headers or {})}
        self.content = self
        self.data = json.dumps(data if data is not None else {}).encode()

    async def read(self, n):
        return self.data[:n]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url, *, params, timeout):
        self.calls.append((url, params))
        return self.responses.get(url, FakeResponse(status=404))


def test_ttml_parser_handles_namespace_words_and_bad_xml():
    ttml = ('<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
            '<p begin="00:00:18.234"><span>The </span><span>night</span></p>'
            '<p begin="1:02.005">comes again</p><p>no timing</p>'
            '</div></body></tt>')
    assert parse_ttml(ttml) == [{"t": 18234, "text": "The night"}, {"t": 62005, "text": "comes again"}]
    assert parse_ttml('<!DOCTYPE foo [<!ENTITY x "repeat">]><tt><p begin="0:01">&x;</p></tt>') == []
    assert parse_ttml('<tt>') == []


def test_qrc_parser_removes_metadata_credits_and_word_tokens():
    qrc = ('<?xml version="1.0"?><QrcInfos><LyricInfo><Lyric_1 LyricContent="'
           '[ti:Blue Monday]&#10;[ar:New Order]&#10;'
           '[1000,450]Blue (1000,200)Monday(1200,200)&#10;'
           '[2000,500]Lyrics by：(2000,200)Someone(2200,200)&#10;'
           '[12000,850]How (12000,200)does (12200,150)it (12350,200)feel(12550,300)'
           '"/></LyricInfo></QrcInfos>')
    assert parse_qrc(qrc, 'Blue Monday', 'New Order') == [{"t": 12000, "text": "How does it feel"}]
    assert parse_qrc(qrc, 'Blue Monday', 'Other Artist') == []


def test_lrc_fallback_rejects_credit_lines():
    data = '[00:02.0]Lyrics by: Someone\n[00:05.00]One <00:05.20>more line'
    assert parse_lrc(data) == [{"t": 5000, "text": "One more line"}]


def test_betterlyrics_fallback_chain_ttml_qq_kugou():
    async def run():
        from flex.lyrics_providers import BETTERLYRICS
        tt = '<tt><body><p begin="00:00:10.050">Leave in Silence</p></body></tt>'
        s = FakeSession({BETTERLYRICS + '/getLyrics': FakeResponse({'ttml': tt})})
        out = await ExtraLyricsProviders(s).betterlyrics('Leave in Silence', 'Depeche Mode', 'A Broken Frame', 245)
        assert out['source'] == 'betterlyrics_ttml' and out['lines'][0]['t'] == 10050
        assert len(s.calls) == 1
        qrc = '<QrcInfos><LyricInfo><Lyric_1 LyricContent="[ti:A]&#10;[ar:B]&#10;[10000,200]words(10000,200)"/></LyricInfo></QrcInfos>'
        s2 = FakeSession({BETTERLYRICS + '/getLyrics': FakeResponse(status=401),
                          BETTERLYRICS + '/qq/getLyrics': FakeResponse({'lyrics': qrc})})
        client = ExtraLyricsProviders(s2)
        out = await client.betterlyrics('A', 'B', 'Album', 200)
        assert out['source'] == 'betterlyrics_qq'
        assert len(s2.calls) == 2
        await client.betterlyrics('A', 'B', 'Album', 200)
        assert sum(path.endswith('/getLyrics') and '/qq/' not in path for path, _ in s2.calls) == 1
        s3 = FakeSession({BETTERLYRICS + '/kugou/getLyrics': FakeResponse({
            'lyrics': '[00:08.00]Something else'})})
        hit = await ExtraLyricsProviders(s3).betterlyrics('X', 'Y', '', 180)
        assert hit['source'] == 'betterlyrics_kugou' and hit['lines'][0]['t'] == 8000
    asyncio.run(run())


def test_synclrc_matches_track_artist_and_duration_before_accepting():
    async def run():
        from flex.lyrics_providers import SYNCLRC
        correct = {'track': 'Enjoy the Silence', 'artist': 'Depeche Mode', 'duration': 248,
                   'synced': '[00:08.00]Words are very unnecessary', 'plain': 'backup'}
        s = FakeSession({SYNCLRC + '/lyrics': FakeResponse(correct)})
        provider = ExtraLyricsProviders(s)
        out = await provider.synclrc('Enjoy the Silence', 'Depeche Mode', 'Violator', 248)
        assert out['lines'][0]['t'] == 8000 and out['source'] == 'synclrc'
        assert s.calls[0][1]['duration'] == 248
        for change in ({'track': 'Enjoy the Silence remix'}, {'artist': 'Another Artist'}, {'duration': 277},
                       {'instrumental': True}):
            s.responses[SYNCLRC + '/lyrics'] = FakeResponse({**correct, **change})
            assert await provider.synclrc('Enjoy the Silence', 'Depeche Mode', 'Violator', 248) is None
        s.responses[SYNCLRC + '/lyrics'] = FakeResponse({**correct, 'synced': '', 'plain': 'Plain lyrics'})
        assert (await provider.synclrc('Enjoy the Silence', 'Depeche Mode', 'Violator', 248))['text'] == 'Plain lyrics'
    asyncio.run(run())


def test_rate_limit_backoff_and_length_validation():
    async def run():
        from flex.lyrics_providers import BETTERLYRICS, SYNCLRC, MAX_RESPONSE
        rate = FakeSession({SYNCLRC + '/lyrics': FakeResponse(status=429, headers={'Retry-After': '120'})})
        p = ExtraLyricsProviders(rate)
        assert await p.synclrc('T', 'A', '', 90) is None
        assert await p.synclrc('T', 'A', '', 90) is None
        assert len(rate.calls) == 1
        overflow = FakeResponse({'ttml': 'x' * MAX_RESPONSE})
        s = FakeSession({BETTERLYRICS + '/getLyrics': overflow})
        assert await ExtraLyricsProviders(s).betterlyrics('T', 'A', '', 90) is None
    asyncio.run(run())


def test_lyricsync_preserves_existing_priority_and_best_plain_fallback():
    """Die Integration wird im Gesamt-Testlauf mit dem echten Lyrics-Objekt geprüft."""
    from flex.lyricsync import Lyrics

    async def run():
        events = []
        lyr = Lyrics(None, 'test', extra_sources=True)

        class NewSources:
            async def betterlyrics(self, *args):
                events.append('betterlyrics')
                return {'lines': [{'t': 1500, 'text': 'new synced'}], 'text': '', 'source': 'betterlyrics_ttml'}

            async def synclrc(self, *args):
                events.append('synclrc')
                return {'lines': [], 'text': 'new plain', 'source': 'synclrc'}

        async def lrclib(*args):
            events.append('lrclib')
            return {'lines': [], 'text': 'old plain', 'source': 'lrclib'}

        async def netease(*args):
            events.append('netease')
            return None

        lyr._lrclib = lrclib
        lyr._netease = netease
        lyr._fallback = NewSources()
        got = await lyr._fetch('Dark Wave', 'New Order', 'Unknown', 230000)
        assert got['source'] == 'betterlyrics_ttml' and events == ['lrclib', 'netease', 'betterlyrics']

        events.clear()
        lyr.extra_sources = False
        got = await lyr._fetch('Dark Wave', 'New Order', 'Unknown', 230000)
        assert got['source'] == 'lrclib' and events == ['lrclib']

        events.clear()
        lyr.extra_sources = True

        async def no_new(*args):
            events.append('betterlyrics')
            return None

        lyr._fallback.betterlyrics = no_new
        got = await lyr._fetch('Dark Wave', 'New Order', 'Unknown', 230000)
        assert got['source'] == 'lrclib' and events == ['lrclib', 'netease', 'betterlyrics', 'synclrc']

        async def synced(*args):
            events.append('lrclib')
            return {'lines': [{'t': 1000, 'text': 'original'}], 'text': '', 'source': 'lrclib'}

        events.clear()
        lyr._lrclib = synced
        got = await lyr._fetch('Dark Wave', 'New Order', 'Unknown', 230000)
        assert got['source'] == 'lrclib' and events == ['lrclib']

    asyncio.run(run())
