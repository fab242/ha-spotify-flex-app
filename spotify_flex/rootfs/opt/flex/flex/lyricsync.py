"""Liedtexte für die Kachel – und genaue Wortzeiten über den Analyse-Container (flex-lyrics-aligner).

* Liedtext: lrclib.net, danach optional Netease, Better Lyrics und SyncLRC; pro Titel zwischengespeichert.
* Genauigkeit: flex-eq zweigt das gespielte PCM nicht-blockierend nach /run/flex/tap.raw ab. Dieses Modul
  ordnet jede Probe der Titelposition zu und hält das Gehörte des laufenden Titels im Speicher. Nach dem
  Titel geht alles in EINER Anfrage an den Container im Heimnetz, der den Text Wort für Wort an den Gesang
  anlegt und den Takt erkennt. Gespeichert werden dort nur Zeitstempel; hier wird das Audio danach verworfen.
* Live-Dynamik (Lautstärke, Bass, Einsätze) berechnet die App selbst aus demselben PCM – ohne Container.

Zuordnung Probe -> Titelposition: Der Abzweig liefert einen lückenlosen Probenzähler. Für jede Nachricht
gilt Position ≈ (Spotify-Position laut Empfänger, hochgerechnet auf jetzt) − Probenzeit; der Median über
viele Nachrichten glättet Zufallsschwankungen. Springt die Differenz (Spulen), beginnt ein neuer Abschnitt.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import math
import statistics
import struct
from array import array
from operator import add, mul
import time
from collections import OrderedDict, deque
from typing import Any, Awaitable, Callable

import aiohttp

from .clock import Clock
from .lyrics_providers import ExtraLyricsProviders

_LOGGER = logging.getLogger("flex.lyrics")

TAP_PATH = "/run/flex/tap.raw"
NO_LYRICS_FILE = "/data/lyrics_none_v2.json"   # Titel ohne synchronen Liedtext (für „noch nicht exakt“)
RATE = 44100
FRAME_BYTES = 4
HEADER = struct.Struct("<4sIQI")   # FXT2: Frames, Frame-Zähler, Bytes in der Pipe zu OwnTone
HEADER3_TIME = struct.Struct("<Q")  # FXT3: zusätzliche CLOCK_MONOTONIC-Nanosekunden am PCM-Abzweig
MAX_TAP_AGE_MS = 30_000          # extrem verspätete FIFO-Nachrichten nicht falsch zuordnen
LA_FRAMES = 256                       # Verzögerung des Limiters in flex-eq
CHUNK_SECONDS = 0.5
PCM_OVERLAP_FRAMES = 441  # 10 ms gegen gerundete PCM-Positionsmarken
MIN_ANALYZE_SECONDS = 30.0       # weniger Gehörtes lohnt keine Auswertung
MAX_RECORD_BYTES = 900 * RATE * FRAME_BYTES   # höchstens 15 min je Titel im Speicher (~160 MB)
END_MARGIN_MS = 2000             # so kurz vor Titelende gilt der Titel als gehört
ANALYZE_RETRY_DELAYS = (5, 30, 120)   # s zwischen Versuchen, einen Auftrag zuzustellen
ANALYZE_TIMEOUT_S = 180
JOB_QUEUE = 2                    # höchstens so viele gehörte Titel warten auf die Zustellung
DYNAMICS_TICK_SECONDS = 0.1
DYNAMICS_NOTIFY_SECONDS = 0.5    # höchstens 2 Meldungen pro Sekunde an Home Assistant
DYNAMICS_STALE_MS = 1000
DYNAMICS_KEEP_MS = 30_000        # gemessene Frames so lange behalten (Latenz bis zum Lautsprecher)
DYNAMICS_HOP_MS = 100
DYNAMICS_SAMPLES = RATE * DYNAMICS_HOP_MS // 1000
LRCLIB = "https://lrclib.net/api"
TS = re.compile(r"\[(\d+):(\d+(?:[.,]\d+)?)\]")
WTS = re.compile(r"<(\d+):(\d+(?:[.,]\d+)?)>")
RESET_BLOCK = 500   # Titel je Aufruf an /reset des Containers
SPOTIFY_TRACK = re.compile(r"^spotify:track:([A-Za-z0-9]{8,40})$")
SEEK_JUMP_MS = 1500
DOWN_DELAYS = (2, 4, 8, 16, 30)          # s Pause nach aufeinanderfolgenden Ausfällen bei Aufträgen


def parse_lrc(raw: str | None) -> list[dict]:
    """LRC -> [{t (ms), text}] (sortiert, leere Zeilen weg, Wort-Marken entfernt)."""
    out = []
    for line in str(raw or "").splitlines():
        stamps = TS.findall(line)
        if not stamps:
            continue
        text = re.sub(r"\s+", " ", WTS.sub("", TS.sub("", line))).strip()
        if not text:
            continue
        for m, s in stamps:
            out.append({"t": int(round((int(m) * 60 + float(s.replace(",", "."))) * 1000)), "text": text})
    out.sort(key=lambda l: l["t"])
    return out


# Zusätze, die Spotify an Titel hängt, die aber nicht zum Liedtext gehören („Song - Remastered 2011“,
# „Song (feat. X)“, „Song - Radio Edit“). Für die Suche werden sie abgeschnitten.
_TITLE_SUFFIX = re.compile(r"\s+-\s+(?:.*\b(?:remaster(?:ed)?|version|edit|mix|mono|stereo|live|demo|session|"
                           r"acoustic|single|bonus|deluxe|anniversary|recorded|from)\b.*)$", re.I)
_TITLE_PAREN = re.compile(r"\s*[(\[](?:feat\.?|ft\.?|with|featuring|remaster(?:ed)?|\d{4} remaster|"
                          r"radio edit|single version|album version|mono|stereo)\b[^)\]]*[)\]]", re.I)
# Netease setzt Mitwirkende als Zeilen an den Anfang („作词 : …“) – kein Liedtext.
_CREDIT = re.compile(r"^\s*(?:作词|作曲|编曲|制作人|混音|母带|和声|吉他|贝斯|鼓|词|曲|lyrics?\s+by|"
                     r"composed\s+by|written\s+by|producers?)\s*[:：]", re.I)
NETEASE = "https://music.163.com/api"
DURATION_TOLERANCE_S = 8          # Suchtreffer weiter weg gelten als andere Fassung
MISS_TTL_S = 6 * 3600             # „nichts gefunden“ so lange merken, danach erneut suchen


def clean_title(title: str) -> str:
    """Titel ohne Remaster-/Feat.-/Versions-Zusätze (für die Suche)."""
    t = _TITLE_PAREN.sub("", title or "")
    t = _TITLE_SUFFIX.sub("", t)
    return re.sub(r"\s+", " ", t).strip() or (title or "").strip()


def _norm(s: str) -> str:
    """Vergleichsform: klein, ohne Akzente/Satzzeichen."""
    import unicodedata
    s = unicodedata.normalize("NFKD", clean_title(s or "")).encode("ascii", "ignore").decode() or (s or "")
    return re.sub(r"[^a-z0-9一-鿿]+", "", s.lower())


def _strip_credits(lines: list[dict]) -> list[dict]:
    return [l for l in lines if not _CREDIT.match(l["text"])]


EXACT_SHARE = 0.5   # „exakt“ erst, wenn mindestens so viele Zeilen wirklich auf dem Gesang liegen


def exact_enough(res: dict | None) -> bool:
    """Analyse fertig UND der Großteil der Zeilen hat echte Wortzeiten (sonst nur lrclib-Zeiten)."""
    total = (res or {}).get("total") or 0
    return bool(res and res.get("complete") and total and (res.get("aligned") or 0) >= EXACT_SHARE * total)


class Lyrics:
    """Liedtext-Abruf mit Zwischenspeicher (im Speicher, pro Titel-URI).

    Reihenfolge: lrclib (genau, bereinigt, Suche) → Netease → Better Lyrics → SyncLRC (optional).
    Ein synchroner Text schlägt immer einen reinen Klartext, egal aus welcher Quelle.
    """

    def __init__(self, session: aiohttp.ClientSession, version: str, extra_sources: bool = True,
                 custom_dir: str | None = None) -> None:
        self._s = session
        self.custom_dir = custom_dir            # eigene Liedtexte: <dir>/<Titel-ID>.txt
        self._ua = f"spotify-flex {version} (https://github.com/fab242/ha-spotify-flex-app)"
        self.extra_sources = extra_sources
        self._fallback = ExtraLyricsProviders(session)
        self.cache: OrderedDict[str, dict] = OrderedDict()
        self.misses: OrderedDict[str, float] = OrderedDict()   # uri -> Zeitpunkt des letzten Fehlschlags
        self._pending: dict[str, asyncio.Task] = {}

    async def _get(self, path: str, params: dict) -> Any:
        try:
            async with self._s.get(f"{LRCLIB}/{path}", params=params, headers={"Lrclib-Client": self._ua},
                                   timeout=aiohttp.ClientTimeout(total=15)) as r:
                return await r.json() if r.status == 200 else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

    async def _ne_get(self, path: str, params: dict) -> Any:
        try:
            async with self._s.get(f"{NETEASE}/{path}", params=params,
                                   headers={"Referer": "https://music.163.com/", "User-Agent": "Mozilla/5.0"},
                                   timeout=aiohttp.ClientTimeout(total=10)) as r:
                return await r.json(content_type=None) if r.status == 200 else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

    # ------------------------------------------------------------- eigene Liedtexte
    def _custom_path(self, uri: str) -> str | None:
        m = SPOTIFY_TRACK.match(uri or "")
        return os.path.join(self.custom_dir, m.group(1) + ".txt") if (m and self.custom_dir) else None

    def custom(self, uri: str) -> dict | None:
        """Selbst hinterlegter Text: mit [mm:ss]-Zeiten wie lrclib, sonst Zeilen ohne Zeitstempel."""
        path = self._custom_path(uri)
        if not path or not os.path.exists(path):
            return None
        try:
            raw = open(path, encoding="utf-8").read()
        except OSError:
            return None
        lines = parse_lrc(raw)
        if lines:
            return {"lines": lines, "text": "", "plain_lines": [], "source": "custom"}
        plain = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        return {"lines": [], "text": "\n".join(plain), "plain_lines": plain, "source": "custom"} if plain else None

    def set_custom(self, uri: str, text: str) -> bool:
        """Eigenen Text speichern (leer = löschen). True = jetzt ein eigener Text vorhanden."""
        path = self._custom_path(uri)
        if not path:
            raise ValueError("Nur für Spotify-Titel (spotify:track:…)")
        self.cache.pop(uri, None)
        self.misses.pop(uri, None)
        text = "\n".join(ln.rstrip() for ln in str(text or "").replace("\r\n", "\n").split("\n")).strip()
        if not text:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            return False
        if len(text) > 20000:
            raise ValueError("Liedtext zu lang (max. 20 000 Zeichen)")
        os.makedirs(self.custom_dir, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        os.replace(path + ".tmp", path)
        return True

    async def fetch(self, uri: str, title: str, artist: str, album: str | None, duration_ms: int | None) -> dict:
        own = self.custom(uri)
        if own:
            return own
        if uri in self.cache:
            self.cache.move_to_end(uri)
            return self.cache[uri]
        missed = self.misses.get(uri)
        if missed is not None and time.monotonic() - missed < MISS_TTL_S:
            return {"lines": [], "text": "", "source": None}
        if uri not in self._pending:
            self._pending[uri] = asyncio.ensure_future(self._fetch(title, artist, album, duration_ms))
        try:
            res = await self._pending[uri]
        finally:
            self._pending.pop(uri, None)
        if res["lines"] or res["text"]:
            self.misses.pop(uri, None)
            self.cache[uri] = res
            while len(self.cache) > 300:
                self.cache.popitem(last=False)
        else:
            self.misses[uri] = time.monotonic()
            while len(self.misses) > 2000:
                self.misses.popitem(last=False)
        return res

    async def _fetch(self, title: str, artist: str, album: str | None, duration_ms: int | None) -> dict:
        artists = [a.strip() for a in (artist or "").split(",") if a.strip()]
        plain: dict | None = None
        hit = await self._lrclib(title, artists, album, duration_ms)
        if hit:
            if hit["lines"]:
                return hit
            plain = hit
        if self.extra_sources:
            ne = await self._netease(title, artists, duration_ms)
            if ne and ne["lines"]:
                return ne
            plain = plain or ne

            # Neue Quellen nur als Fallback: eigene Texte und bisherige Treffer behalten Vorrang.
            # Auch hier sind verlässliche Zeilenzeiten wichtiger als ungetakteter Klartext.
            cleaned, main = clean_title(title), artists[0] if artists else ""
            duration_s = round(duration_ms / 1000) if duration_ms else None
            better = await self._fallback.betterlyrics(cleaned, main, album or "", duration_s)
            if better and better["lines"]:
                return better
            plain = plain or better

            sync = await self._fallback.synclrc(cleaned, main, album or "", duration_s)
            if sync and sync["lines"]:
                return sync
            plain = plain or sync
        return plain or {"lines": [], "text": "", "source": None}

    @staticmethod
    def _result(raw_synced: str | None, raw_plain: str | None, source: str) -> dict | None:
        lines = _strip_credits(parse_lrc(raw_synced))
        text = "" if lines else str(raw_plain or "").strip()
        return {"lines": lines, "text": text, "source": source} if (lines or text) else None

    async def _lrclib(self, title: str, artists: list[str], album: str | None, duration_ms: int | None) -> dict | None:
        main = artists[0] if artists else ""
        cleaned = clean_title(title)
        dur = round(duration_ms / 1000) if duration_ms else None
        plain = None
        # 1) genaue Abfrage – erst wie bei Spotify, dann mit bereinigtem Titel (ohne Album, das passt dann oft nicht)
        attempts = [(title, main, album)]
        if cleaned != title:
            attempts.append((cleaned, main, None))
        for t, a, alb in attempts:
            params = {"track_name": t, "artist_name": a}
            if alb:
                params["album_name"] = alb
            if dur:
                params["duration"] = str(dur)
            got = await self._get("get", params)
            if isinstance(got, dict):
                res = self._result(got.get("syncedLyrics"), got.get("plainLyrics"), "lrclib")
                if res and res["lines"]:
                    return res
                plain = plain or res
        # 2) Suche – Treffer nur in passender Länge, synchron bevorzugt
        queries = [{"track_name": cleaned, "artist_name": main}]
        if len(artists) > 1:
            queries.append({"q": f"{cleaned} {' '.join(artists)}"})
        queries.append({"q": f"{cleaned} {main}".strip()})
        for q in queries:
            found = await self._get("search", q)
            if not isinstance(found, list) or not found:
                continue
            found = [x for x in found if isinstance(x, dict) and not x.get("instrumental")]
            if dur:
                found = [x for x in found if abs((x.get("duration") or dur) - dur) <= DURATION_TOLERANCE_S]
            want = _norm(cleaned)
            found = [x for x in found if not want or want in _norm(x.get("trackName") or "")
                     or _norm(x.get("trackName") or "") in want] or []
            found.sort(key=lambda x: abs((x.get("duration") or 0) - (dur or 0)))
            for x in found:
                res = self._result(x.get("syncedLyrics"), x.get("plainLyrics"), "lrclib")
                if res and res["lines"]:
                    return res
                plain = plain or res
        return plain

    async def _netease(self, title: str, artists: list[str], duration_ms: int | None) -> dict | None:
        """Netease Cloud Music: großer Bestand an synchronen Texten, auch für westliche Titel.
        Inoffizielle öffentliche Schnittstelle – Treffer nur bei passendem Titel, Künstler und Länge."""
        cleaned = clean_title(title)
        found = await self._ne_get("search/get", {"s": f"{cleaned} {artists[0] if artists else ''}".strip(),
                                                  "type": "1", "limit": "10"})
        songs = ((found or {}).get("result") or {}).get("songs") or []
        want_t, want_a = _norm(cleaned), {_norm(a) for a in artists}
        cands = []
        for s in songs:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            nt = _norm(s.get("name") or "")
            if want_t and not (want_t == nt or (want_t in nt and len(nt) <= len(want_t) + 4)):
                continue
            names = {_norm(a.get("name") or "") for a in s.get("artists") or [] if isinstance(a, dict)}
            if want_a and not (want_a & names):
                continue
            d = (s.get("duration") or 0) / 1000
            if duration_ms and d and abs(d - duration_ms / 1000) > DURATION_TOLERANCE_S:
                continue
            cands.append((abs(d - (duration_ms or 0) / 1000) if d and duration_ms else 99, s["id"]))
        plain = None
        for _, sid in sorted(cands)[:3]:
            lyr = await self._ne_get("song/lyric", {"id": str(sid), "lv": "1", "kv": "1", "tv": "-1"})
            if not isinstance(lyr, dict) or lyr.get("nolyric") or lyr.get("uncollected"):
                continue
            raw = (lyr.get("lrc") or {}).get("lyric")
            lines = _strip_credits(parse_lrc(raw))
            if lines:
                return {"lines": lines, "text": "", "source": "netease"}
            text = "\n".join(l for l in (TS.sub("", x).strip() for x in str(raw or "").splitlines())
                             if l and not _CREDIT.match(l))
            plain = plain or ({"lines": [], "text": text, "source": "netease"} if text else None)
        return plain


class AlignerClient:
    """HTTP-Zugang zum Analyse-Container.

    Nur Ausfälle bei Aufträgen (POST, außer /lookup) führen zu einer kurzen, wachsenden Pause. Reine Abfragen
    (Dynamik, Takt, Ergebnisse, Status) dürfen die Analyse nie abschalten, und eine abgelehnte Anfrage (4xx)
    heißt: der Container ist erreichbar.
    """

    def __init__(self, session: aiohttp.ClientSession, url: str, token: str = "") -> None:
        self._s = session
        self.url = url.rstrip("/")
        self._h = {"Authorization": f"Bearer {token}"} if token else {}
        self.down_until = 0.0
        self.failures = 0
        self.last_error: str | None = None
        self.last_status: int | None = None   # HTTP-Status der letzten Antwort, None = keine Antwort

    @property
    def available(self) -> bool:
        return bool(self.url) and time.monotonic() >= self.down_until

    async def call(self, method: str, path: str, *, json_body: Any = None, data: bytes | None = None,
                   params: dict | None = None, timeout: float = 20, missing: Any = None) -> Any:
        command = method != "GET" and path != "/lookup"     # Auftrag (Zustellung) statt Abfrage
        status: int | None = None
        try:
            async with self._s.request(method, self.url + path, json=json_body, data=data, params=params,
                                       headers=self._h, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                status = r.status
                body = await r.json(content_type=None)
                self.last_status = status
                if status == 404:
                    self.last_error = None
                    return missing
                if status >= 400:
                    raise RuntimeError((body or {}).get("error") or f"HTTP {status}")
                self.last_error = None
                if command:
                    self.failures, self.down_until = 0, 0.0
                return body
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, RuntimeError) as err:
            self.last_status = status
            self.last_error = f"{type(err).__name__}: {err}"
            if command and not (status is not None and 400 <= status < 500):
                self.down_until = time.monotonic() + DOWN_DELAYS[min(self.failures, len(DOWN_DELAYS) - 1)]
                self.failures += 1
                _LOGGER.warning("Liedtext-Analyse nicht erreichbar (%s %s: %s)", method, path, self.last_error)
            elif command:
                _LOGGER.warning("Liedtext-Analyse lehnt ab (%s %s: %s)", method, path, self.last_error)
            else:
                _LOGGER.debug("Abfrage fehlgeschlagen (%s %s: %s)", method, path, self.last_error)
            return None


def line_times(times: list[int], analysed: list[dict], offset_ms: int | None, shift: bool) -> list[int]:
    """Zeilenzeiten auf die Zeitbasis der Wortzeiten (Aufnahme) bringen.

    Zeilen mit Wortzeiten beginnen beim ersten Wort. Die übrigen werden um den Versatz der benachbarten
    exakten Zeilen verschoben (ohne solche: Versatz des Titels). Textreihenfolge bleibt immer erhalten.
    `shift=False`: `times` liegen schon auf der Zeitbasis der Aufnahme.
    """
    starts = {i: int(a["words"][0]["s"]) for i, a in enumerate(analysed) if a.get("words")}
    if not starts and not (shift and offset_ms):
        return list(times)
    out: list[int] = []
    prev = -1
    for i, base in enumerate(times):
        if i in starts:
            t = starts[i]
        else:
            t = base
            if shift:
                before = max((k for k in starts if k < i), default=None)
                after = min((k for k in starts if k > i), default=None)
                near = [(times[k], starts[k] - times[k]) for k in (before, after) if k is not None]
                if len(near) == 2:
                    (t0, d0), (t1, d1) = near
                    frac = min(1.0, max(0.0, (base - t0) / (t1 - t0))) if t1 != t0 else 0.5
                    t = round(base + d0 + (d1 - d0) * frac)
                elif near:
                    t = base + near[0][1]
                else:
                    t = base + int(offset_ms or 0)
            upcoming = next((starts[k] for k in sorted(starts) if k > i), None)
            if upcoming is not None:
                t = min(t, upcoming - 1)
        prev = max(int(t), prev + 1, 0)
        out.append(prev)
    return out


def _encode_db(v: float) -> int:
    """0 bei <= -60 dBFS, 255 bei >= -12 dBFS – dieselbe Skala wie früher im Container."""
    return int(min(255, max(0, round((20 * math.log10(max(v, 1e-6)) + 60) * 255 / 48))))


def measure(window: bytes) -> tuple[int, int]:
    """Bass- und Gesamtenergie eines 100-ms-Fensters (44,1 kHz Stereo, s16le), je 0..255.

    Ohne numpy: Mono-Summe, RMS; Bass über Blockmittel (8 Proben ≙ 5,5 kHz) und einen zweistufigen
    Tiefpass bei ~150 Hz. Kostet auf dem CM4 grob 2 % eines Kerns.
    """
    a = array("h")
    a.frombytes(window[: len(window) // 4 * 4])
    mono = list(map(add, a[0::2], a[1::2]))           # L + R, bis 65534
    n = len(mono)
    if not n:
        return 0, 0
    scale = 2 * 32768.0
    rms = math.sqrt(sum(map(mul, mono, mono)) / n) / scale
    alpha = 1 - math.exp(-2 * math.pi * 150 / (RATE / 8))
    y1 = y2 = acc = 0.0
    blocks = 0
    for k in range(0, n - 7, 8):
        x = sum(mono[k:k + 8]) / (8 * scale)
        y1 += alpha * (x - y1)
        y2 += alpha * (y1 - y2)
        acc += y2 * y2
        blocks += 1
    bass = math.sqrt(acc / blocks) if blocks else 0.0
    return _encode_db(bass) if bass > 0 else 0, _encode_db(rms) if rms > 0 else 0


class TrackFeed:
    """Der laufende Titel: Zuordnung, Mitschnitt für die spätere Auswertung, Live-Dynamik."""

    def __init__(self, track_id: str) -> None:
        self.track_id = track_id
        self.diffs: deque[float] = deque(maxlen=400)   # Positions-Differenzen (ms) dieses Abschnitts
        self.buf = bytearray()
        self.buf_pos: float | None = None              # Probenindex des ersten Puffer-Samples
        self.tail_pcm = b""                             # Überlappung des vorigen PCM-Stücks
        self.next_frame: int | None = None
        # pending (Liedtext wird geprüft) | record (wird mitgeschnitten) | skip (nichts auszuwerten)
        # | sent (an den Container übergeben) | off (verworfen)
        self.state = "pending"
        self.pieces: list[tuple[int, bytes]] = []      # (Titelposition ms, PCM) – nur bis zur Übergabe
        self.piece_bytes = 0
        self.meta: dict | None = None                  # Liedtext/Dauer für den Auftrag
        self.duration_ms = 0
        self.dyn: dict[int, tuple[int, int, int]] = {}  # Frame (ms) -> (Bass, Energie, Einsatz)
        self.sent_ms = 0.0
        self.ahead_ms = 0.0                            # zuletzt: Pipe + Limiter + Block bis OwnTone liest
        self.diag: deque[tuple[float, float, float, float]] = deque(maxlen=120)  # (Etikett−Spotify, Latenz, Vorlauf, FIFO-Alter)
        self.capture_ns: int | None = None             # Aufnahmezeit des jüngsten PCM-Blocks
        self.tap_age_ms = 0.0
        self.mapping_revision = 0                      # FXT3-Zeitbasis, 0 = altes FXT2
        self.uri = f"spotify:track:{track_id}"

    @property
    def active(self) -> bool:
        return self.state == "record"

    def heard_until_ms(self) -> int:
        return max((p + len(d) * 1000 // (RATE * FRAME_BYTES) for p, d in self.pieces), default=0)


class PlaylistIndex:
    """Welche Titel in den eigenen Playlists stehen – nur diese werden analysiert.

    Gelesen wird ``/me/playlists`` (alle Seiten) und pro Playlist die Titelliste. Spotify liefert zu jeder
    Playlist eine ``snapshot_id``; ist sie unverändert, wird die Titelliste nicht neu geholt. Der Stand liegt in
    ``/data/lyrics_playlists.json`` und übersteht Neustarts. Aktualisiert wird alle 30 Minuten und zusätzlich,
    wenn ein Titel läuft, der noch nicht bekannt ist (höchstens alle 3 Minuten) – so ist ein gerade
    hinzugefügter Titel sofort dabei. Playlists, deren Titel Spotify nicht herausgibt (fremde), zählen nicht.
    """

    REFRESH_S = 1800
    MISS_REFRESH_S = 180

    def __init__(self, list_playlists: Callable[[], Awaitable[list[tuple[str, str]]]],
                 list_tracks: Callable[[str], Awaitable[list[str]]], path: str | None = None,
                 names: Callable[[], dict[str, str]] | None = None) -> None:
        self.list_playlists = list_playlists
        self.list_tracks = list_tracks
        self.names = names                         # Playlist-Namen (nur zur Anzeige, z. B. beim Zurücksetzen)
        self.path = path
        self.playlists: dict[str, dict] = {}      # id -> {"snapshot": str, "ids": [track_id, …]}
        self.ids: set[str] = set()
        self.loaded = False                        # mindestens einmal erfolgreich gelesen
        self.refreshed_at = 0.0
        self.last_error: str | None = None
        self._lock = asyncio.Lock()
        if path:
            try:
                data = json.loads(open(path, encoding="utf-8").read())
                self.playlists = {k: v for k, v in (data.get("playlists") or {}).items() if isinstance(v, dict)}
                self.refreshed_at = float(data.get("refreshed_at") or 0)
                self.loaded = bool(self.playlists)
                self._rebuild()
            except (OSError, ValueError, TypeError, AttributeError):
                pass

    def _rebuild(self) -> None:
        self.ids = {t for p in self.playlists.values() for t in p.get("ids") or []}

    def _save(self) -> None:
        if not self.path:
            return
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"refreshed_at": self.refreshed_at, "playlists": self.playlists}, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    async def refresh(self, force: bool = False, min_age: float | None = None) -> bool:
        """Liste neu lesen, wenn sie älter als ``min_age`` (Standard 30 min) ist. True = gelesen."""
        age = time.time() - self.refreshed_at
        if not force and age < (self.REFRESH_S if min_age is None else min_age):
            return False
        async with self._lock:
            if not force and time.time() - self.refreshed_at < (self.REFRESH_S if min_age is None else min_age):
                return False                          # parallel schon erledigt
            try:
                lists = await self.list_playlists()
            except Exception as err:  # noqa: BLE001
                self.last_error = str(err)[:200]
                self.refreshed_at = time.time() - self.REFRESH_S + 300   # in 5 min erneut versuchen
                _LOGGER.warning("Playlists für die Liedtext-Analyse nicht lesbar: %s", err)
                return False
            new: dict[str, dict] = {}
            fetched = 0
            known = dict(self.names() or {}) if self.names else {}
            for pid, snapshot in lists:
                old = self.playlists.get(pid)
                if old and snapshot and old.get("snapshot") == snapshot:
                    new[pid] = old
                    if known.get(pid):
                        old["name"] = known[pid]
                    continue
                try:
                    ids = await self.list_tracks(pid)
                    fetched += 1
                except Exception as err:  # noqa: BLE001 – fremde Playlist (403) o. Ä.
                    status = getattr(err, "status", None)
                    if status not in (403, 404) and old:
                        new[pid] = old                # vorübergehender Fehler: alten Stand behalten
                    continue
                new[pid] = {"snapshot": snapshot, "ids": ids,
                            "name": known.get(pid) or (old or {}).get("name") or ""}
            self.playlists = new
            self._rebuild()
            self.refreshed_at = time.time()
            self.loaded = True
            self.last_error = None
            self._save()
            _LOGGER.info("Liedtext-Analyse: %d Titel in %d Playlists (%d neu gelesen)",
                         len(self.ids), len(self.playlists), fetched)
            return True

    async def contains(self, track_id: str) -> bool:
        """Steht der Titel in einer eigenen Playlist? Unbekannt -> Liste (gedrosselt) auffrischen."""
        await self.refresh()
        if track_id in self.ids:
            return True
        if await self.refresh(min_age=self.MISS_REFRESH_S):
            return track_id in self.ids
        return False

    def options(self) -> list[dict]:
        """Playlists mit Titeln (für die Auswahl beim Zurücksetzen); ohne Namen gilt die ID."""
        return [{"id": pid, "name": p.get("name") or pid, "tracks": len(p.get("ids") or [])}
                for pid, p in self.playlists.items() if p.get("ids")]

    def state(self) -> dict:
        return {"loaded": self.loaded, "playlists": len(self.playlists), "tracks": len(self.ids),
                "refreshed_at": int(self.refreshed_at) or None, "error": self.last_error}


class LyricSync:
    """Verbindet Abzweig, Empfänger-Status und Analyse-Container."""

    def __init__(self, session: aiohttp.ClientSession, lyrics: Lyrics, aligner: AlignerClient | None,
                 status: Callable[[], tuple[dict | None, float]], tap_path: str = TAP_PATH,
                 no_lyrics_file: str | None = None, playlists: PlaylistIndex | None = None,
                 latency: Callable[[], float | None] | None = None,
                 dynamics_notify: Callable[[dict], Awaitable[None]] | None = None,
                 clock: Clock | None = None) -> None:
        self.clock = clock                              # gesetzt: Quellposition aus der gemeinsamen Uhr
        self.latency = latency                          # gemessene Verzögerung Spotify-Position -> hörbar (ms)
        self.dynamics_notify = dynamics_notify
        self._dynamics_task: asyncio.Task | None = None
        self._dynamics_state: dict | None = None
        self.diag: OrderedDict[str, dict] = OrderedDict()   # Zeitzuordnung je Titel (zur Fehlersuche)
        self._time_discontinuity_ns = 0                 # Seek/Titelwechsel: alte FIFO-Blöcke verwerfen
        self._transport_generation = 0                 # In-flight Dynamics-HTTP-Antworten entwerten
        self.lyrics = lyrics
        self.playlists = playlists                    # gesetzt: nur Titel aus eigenen Playlists analysieren
        self.aligner = aligner
        self.status = status
        self.tap_path = tap_path
        self.feed: TrackFeed | None = None
        self.no_lyrics_file = no_lyrics_file
        self.no_lyrics: set[str] = set()               # dauerhaft: hier gibt es nichts zu analysieren
        if no_lyrics_file:
            try:
                self.no_lyrics = set(json.loads(open(no_lyrics_file, encoding="utf-8").read()))
            except (OSError, ValueError, TypeError):
                pass
        self.beats: OrderedDict[str, dict] = OrderedDict()   # Takt je Titel (Tempo, Taktstart, Vertrauen)
        self._task: asyncio.Task | None = None
        self._sender: asyncio.Task | None = None
        self._indexer: asyncio.Task | None = None
        self.jobs: asyncio.Queue = asyncio.Queue(maxsize=JOB_QUEUE)   # gehörte Titel zur Auswertung
        self._preparers: set[asyncio.Task] = set()
        self.analyze_error: str | None = None

    # ------------------------------------------------------------- Lebenszyklus
    def start(self) -> None:
        """Abzweig lesen: für die Live-Dynamik immer, für die Auswertung nur mit Container."""
        analysis = bool(self.aligner and self.aligner.url)
        if not self._task and (analysis or self.dynamics_notify):
            self._task = asyncio.ensure_future(self._read_tap())
        if analysis and not self._sender:
            self._sender = asyncio.ensure_future(self._send_loop())
            if self.playlists:
                self._indexer = asyncio.ensure_future(self._index_loop())

    async def _index_loop(self) -> None:
        """Playlist-Liste im Hintergrund aktuell halten (wenige Abrufe dank snapshot_id)."""
        await asyncio.sleep(20)                       # Anmeldung bei Spotify abwarten
        while True:
            try:
                await self.playlists.refresh()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Playlist-Liste konnte nicht aufgefrischt werden")
            await asyncio.sleep(300)

    async def stop(self) -> None:
        for task in (self._task, self._sender, self._indexer, self._dynamics_task, *self._preparers):
            if task:
                task.cancel()
        self._task = self._sender = self._indexer = self._dynamics_task = None

    async def _send_loop(self) -> None:
        """Gehörte Titel nacheinander zustellen."""
        while True:
            job = await self.jobs.get()
            try:
                await self._deliver(job)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Auftrag an die Liedtext-Analyse fehlgeschlagen")

    @staticmethod
    def _body(meta: dict, pieces: list[tuple[int, bytes]]) -> bytes:
        """FXA1 | uint32 Länge | JSON | wiederholt: int64 pos_ms, uint32 Länge, PCM."""
        m = json.dumps(meta, ensure_ascii=False).encode()
        out = [b"FXA1", struct.pack("<I", len(m)), m]
        for pos, pcm in pieces:
            out += [struct.pack("<qI", int(pos), len(pcm)), pcm]
        return b"".join(out)

    async def _deliver(self, job: tuple[str, dict, list[tuple[int, bytes]]]) -> None:
        """Einen gehörten Titel übergeben; nach Ausfällen später erneut, nach Ablehnung nicht."""
        track_id, meta, pieces = job
        body = self._body(meta, pieces)
        for delay in (*ANALYZE_RETRY_DELAYS, None):
            res = await self.aligner.call("POST", f"/tracks/{track_id}/analyze", data=body,
                                          timeout=ANALYZE_TIMEOUT_S)
            if res is not None:
                self.analyze_error = None
                _LOGGER.info("Liedtext-Analyse: %s übergeben (%s, %.0f s Audio)", track_id, res.get("state"),
                             sum(len(p) for _, p in pieces) / (RATE * FRAME_BYTES))
                return
            status = getattr(self.aligner, "last_status", None)
            if status == 404:
                self.analyze_error = "Analyse-Container zu alt: bitte aktualisieren (kein /analyze)"
                _LOGGER.warning(self.analyze_error)
                return
            if status is not None and 400 <= status < 500:
                _LOGGER.warning("Liedtext-Analyse lehnt %s ab: %s", track_id, self.aligner.last_error)
                return
            if delay is None:
                break
            await asyncio.sleep(delay)
        _LOGGER.warning("Liedtext-Analyse: %s nicht erreichbar, Titel wird beim nächsten Abspielen ausgewertet",
                        track_id)

    def _enqueue(self, job: tuple) -> None:
        """Wartet der Container schon auf mehrere Titel, den ältesten verwerfen (Speicher bleibt begrenzt)."""
        while self.jobs.full():
            dropped = self.jobs.get_nowait()
            _LOGGER.info("Liedtext-Analyse: %s verworfen (Warteschlange voll)", dropped[0])
        self.jobs.put_nowait(job)

    def _submit(self, feed: TrackFeed) -> None:
        """Mitschnitt eines Titels als Auftrag übergeben (einmal je Titel)."""
        if feed.state != "record" or feed.meta is None:
            return
        pieces, feed.pieces, feed.piece_bytes = feed.pieces, [], 0
        feed.state = "sent"
        heard = sum(len(p) for _, p in pieces) / (RATE * FRAME_BYTES)
        if heard < MIN_ANALYZE_SECONDS:
            feed.state = "off"
            return
        self._enqueue((feed.track_id, dict(feed.meta, mapping_revision=feed.mapping_revision), pieces))

    def _record(self, feed: TrackFeed, pos_ms: int, data: bytes) -> None:
        if feed.state not in ("pending", "record"):
            return
        if feed.piece_bytes + len(data) > MAX_RECORD_BYTES:
            return
        feed.pieces.append((pos_ms, data))
        feed.piece_bytes += len(data)
        if (feed.state == "record" and feed.duration_ms
                and pos_ms + len(data) * 1000 / (RATE * FRAME_BYTES) >= feed.duration_ms - END_MARGIN_MS):
            self._submit(feed)                          # Titel zu Ende gehört – nicht auf den nächsten warten

    async def _read_tap(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                if not os.path.exists(self.tap_path):
                    os.mkfifo(self.tap_path)
                # lesend UND schreibend öffnen: die FIFO meldet dann nie „Ende“, auch wenn flex-eq
                # gerade (noch) nicht schreibt – flex-eq kann sich jederzeit dazuschalten
                fd = os.open(self.tap_path, os.O_RDWR | os.O_NONBLOCK)
                reader = asyncio.StreamReader(limit=1 << 22)
                transport, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader),
                                                            os.fdopen(fd, "rb", buffering=0))
                try:
                    while True:
                        head = await reader.readexactly(HEADER.size)
                        magic, frames, index, queued = HEADER.unpack(head)
                        if magic not in (b"FXT2", b"FXT3") or frames > 4096:
                            raise ValueError("Abzweig: Datenstrom aus dem Tritt")
                        captured_ns = (HEADER3_TIME.unpack(await reader.readexactly(HEADER3_TIME.size))[0]
                                       if magic == b"FXT3" else None)
                        pcm = await reader.readexactly(frames * FRAME_BYTES)
                        if captured_ns is None:
                            self.on_audio(index, pcm, queued)  # bestehende FXT2-Nachrichten bleiben lesbar
                        else:
                            self.on_audio(index, pcm, queued, captured_ns)
                finally:
                    transport.close()
            except asyncio.CancelledError:
                raise
            except (asyncio.IncompleteReadError, ValueError, OSError) as err:
                _LOGGER.debug("Abzweig neu öffnen: %s", err)
                await asyncio.sleep(1)

    # ------------------------------------------------------------- Zuordnung
    def mark_transport_change(self) -> None:
        """Bei Seek/Titelwechsel keine davor aufgenommenen FIFO-Blöcke dem neuen Abschnitt zuweisen."""
        self._time_discontinuity_ns = time.monotonic_ns()
        self._transport_generation += 1
        self._dynamics_state = None

    def _now_position(self, captured_ns: int | None = None) -> tuple[str | None, float | None]:
        st, at = self.status()
        if not st or st.get("paused") or st.get("stopped"):
            return None, None
        track = st.get("track") or {}
        uri, pos = track.get("uri"), track.get("position")
        if not uri or pos is None or not at:
            return uri, None
        # Spotify-Status ist die aktuelle Uhr, das PCM kann bereits Sekunden in der FIFO warten.
        # C und Python verwenden dieselbe CLOCK_MONOTONIC-Uhr des HA-Containers.
        age_ms = (time.monotonic_ns() - captured_ns) / 1_000_000 if captured_ns is not None else 0.0
        if age_ms < -100 or age_ms > MAX_TAP_AGE_MS:
            return uri, None
        if self.clock is not None:
            # Quellzeitachse (ohne Latenz und Nutzerversatz) zum Aufnahmezeitpunkt des Audios
            src = self.clock.source_ms_at(captured_ns if captured_ns is not None else time.monotonic_ns())
            if self.clock.source_uri != uri or src is None:
                return uri, None
            return uri, float(src)
        return uri, pos + (time.time() - at) * 1000 - age_ms

    def on_audio(self, index: int, pcm: bytes, queued_bytes: int = 0,
                 captured_ns: int | None = None) -> None:
        """PCM beim Abzweigen zeitlich zuordnen, nicht beim späteren Lesen der Tap-FIFO.

        Der OwnTone-Pipe-/Limiter-Vorlauf wird weiterhin zur Positionsberechnung addiert.
        FXT2 ohne Zeitstempel nutzt aus Kompatibilitätsgründen den bisherigen Lesezeitpunkt.
        """
        if captured_ns is not None and captured_ns <= self._time_discontinuity_ns:
            return  # alter Block vor Seek/Titelwechsel; nicht dem aktuellen Abschnitt zuordnen
        uri, pos_now = self._now_position(captured_ns)
        m = SPOTIFY_TRACK.match(uri or "")
        if not m or pos_now is None:
            return
        track_id = m.group(1)
        if self.feed is None or self.feed.track_id != track_id:
            self._switch(track_id, uri)
        feed = self.feed
        if feed is None:
            return
        frames = len(pcm) // FRAME_BYTES
        end_ms = (index + frames) * 1000 / RATE
        ahead_ms = (queued_bytes / FRAME_BYTES + LA_FRAMES + frames) * 1000 / RATE
        diff = pos_now + ahead_ms - end_ms
        feed.ahead_ms = ahead_ms
        if feed.diffs and abs(diff - statistics.median(feed.diffs)) > SEEK_JUMP_MS:
            self._flush(feed)                           # gespult: neuer Abschnitt
            feed.tail_pcm = b""
            feed.diffs.clear()
        if feed.next_frame is not None and index != feed.next_frame:
            self._flush(feed)                           # Lücke im Abzweig
            feed.tail_pcm = b""
        feed.diffs.append(diff)
        feed.next_frame = index + frames
        feed.capture_ns = captured_ns
        feed.tap_age_ms = max(0.0, (time.monotonic_ns() - captured_ns) / 1_000_000) if captured_ns else 0.0
        if captured_ns is not None:
            feed.mapping_revision = 1
        if not feed.buf:
            feed.buf_pos = index
        feed.buf.extend(pcm)
        # Erst den Positionsmedian aus 20 Nachrichten stabilisieren, sonst ginge
        # bei kurzen Stücken der gesamte Anfang verloren.
        if len(feed.buf) >= CHUNK_SECONDS * RATE * FRAME_BYTES and len(feed.diffs) >= 20:
            self._flush(feed)

    def _note_mapping(self, feed: TrackFeed, label_end_ms: float) -> None:
        """Festhalten, wie das gerade abgezweigte Audio zugeordnet wurde – im Vergleich zur Spotify-Position und
        zur hörbaren Position, nach der die Kachel läuft (Spotify − Latenz)."""
        _, pos_now = self._now_position(feed.capture_ns)
        if pos_now is None:
            return
        lat = self.latency() if self.latency else None
        feed.diag.append((label_end_ms - pos_now, lat if lat is not None else float("nan"),
                          feed.ahead_ms, feed.tap_age_ms))
        vs_spot = statistics.median(d[0] for d in feed.diag)
        lats = [d[1] for d in feed.diag if d[1] == d[1]]
        lat_med = statistics.median(lats) if lats else None
        self.diag[feed.track_id] = {
            "label_vs_spotify_ms": round(vs_spot),
            "latency_ms": round(lat_med) if lat_med is not None else None,
            "label_vs_heard_ms": round(vs_spot + lat_med) if lat_med is not None else None,
            "ahead_ms": round(statistics.median(d[2] for d in feed.diag)),
            "tap_age_ms": round(statistics.median(d[3] for d in feed.diag)),
            "mapping_revision": feed.mapping_revision,
            "samples": len(feed.diag), "at": int(time.time()),
        }
        self.diag.move_to_end(feed.track_id)
        while len(self.diag) > 30:
            self.diag.popitem(last=False)

    def _flush(self, feed: TrackFeed) -> None:
        if not feed.buf or feed.buf_pos is None or len(feed.diffs) < 20:
            feed.buf.clear()
            feed.buf_pos = None
            feed.tail_pcm = b""
            return
        offset = statistics.median(feed.diffs)
        tail = feed.tail_pcm
        pos_ms = int(round((feed.buf_pos - len(tail) // FRAME_BYTES) * 1000 / RATE + offset))
        data = tail + bytes(feed.buf)
        self._note_mapping(feed, pos_ms + len(data) / FRAME_BYTES * 1000 / RATE)
        feed.tail_pcm = bytes(feed.buf[-PCM_OVERLAP_FRAMES * FRAME_BYTES:])
        feed.buf.clear()
        feed.buf_pos = None
        if pos_ms < -500:
            feed.tail_pcm = b""
            return
        if pos_ms < 0:
            trim = min(len(data) // FRAME_BYTES, int(round(-pos_ms * RATE / 1000)))
            data = data[trim * FRAME_BYTES:]
            pos_ms = 0
        if not data:
            return
        feed.sent_ms += len(data) / FRAME_BYTES * 1000 / RATE
        self._measure(feed, pos_ms, data)
        self._record(feed, pos_ms, data)

    @staticmethod
    def _measure(feed: TrackFeed, pos_ms: int, data: bytes) -> None:
        """Live-Dynamik je 100-ms-Frame der Titelposition."""
        end_ms = pos_ms + len(data) * 1000 / (RATE * FRAME_BYTES)
        frame = -(-pos_ms // DYNAMICS_HOP_MS) * DYNAMICS_HOP_MS
        while frame + DYNAMICS_HOP_MS <= end_ms:
            off = round((frame - pos_ms) * RATE / 1000) * FRAME_BYTES
            window = data[off:off + DYNAMICS_SAMPLES * FRAME_BYTES]
            if len(window) < DYNAMICS_SAMPLES * FRAME_BYTES:
                break
            bass, energy = measure(window)
            prev = feed.dyn.get(frame - DYNAMICS_HOP_MS)
            onset = min(255, max(0, (energy - prev[1]) * 4)) if prev else 0
            feed.dyn[frame] = (bass, energy, onset)
            frame += DYNAMICS_HOP_MS
        if len(feed.dyn) > 2 * DYNAMICS_KEEP_MS // DYNAMICS_HOP_MS:
            newest = max(feed.dyn)
            for k in [k for k in feed.dyn if k < newest - DYNAMICS_KEEP_MS]:
                del feed.dyn[k]

    def _switch(self, track_id: str, uri: str) -> None:
        old, self.feed = self.feed, TrackFeed(track_id)
        if old:
            self._flush(old)
            self._submit(old)
        self.feed.uri = uri
        st, _ = self.status()
        self.feed.duration_ms = int(((st or {}).get("track") or {}).get("duration") or 0)
        if self.dynamics_notify:
            self._watch_dynamics(track_id)
        if not (self.aligner and self.aligner.url):
            self.feed.state = "skip"
            return
        task = asyncio.ensure_future(self._prepare(self.feed))
        self._preparers.add(task)
        task.add_done_callback(self._preparers.discard)

    # ------------------------------------------------------------- Dynamik
    @staticmethod
    def _blank_dynamics(track_id: str) -> dict:
        return {"track_id": track_id, "valid": False, "frame_ms": None,
                "bass_energy": None, "energy": None, "onset_strength": None,
                "sampled_at_ms": int(time.time() * 1000)}

    def dynamics_for(self, track_id: str | None) -> dict | None:
        """Fremde, alte oder bei Pause veraltete Frames nicht an HA weitergeben."""
        if not track_id:
            return None
        d = self._dynamics_state
        st, _ = self.status()
        if (not d or d.get("track_id") != track_id or not st or
                st.get("paused") or st.get("stopped") or st.get("buffering") or
                time.time() * 1000 - d.get("sampled_at_ms", 0) > DYNAMICS_STALE_MS):
            return self._blank_dynamics(track_id)
        return d

    def _watch_dynamics(self, track_id: str) -> None:
        if self._dynamics_task and not self._dynamics_task.done():
            self._dynamics_task.cancel()
        self._dynamics_state = self._blank_dynamics(track_id)
        self._dynamics_task = asyncio.ensure_future(self._poll_dynamics(track_id))

    def _heard_ms(self, track_id: str) -> tuple[int, int] | None:
        st, at = self.status()
        if not st or st.get("paused") or st.get("stopped") or st.get("buffering") or not at:
            return None
        track = st.get("track") or {}
        if track.get("uri") != f"spotify:track:{track_id}":
            return None
        duration, position = track.get("duration"), track.get("position")
        latency = self.latency() if self.latency else None
        age = time.time() - at
        elapsed = age                      # seit der Statusmeldung vergangene Zeit
        if self.clock is not None and self.clock.source_uri == track.get("uri"):
            now_ns = time.monotonic_ns()
            position, elapsed = self.clock.source_ms_at(now_ns), 0.0   # Quellzeitachse, ohne Latenz
            if self.clock.updated_ns is not None:
                age = (now_ns - self.clock.updated_ns) / 1e9           # Alter monoton, nicht per Wanduhr
        if (not isinstance(position, (int, float)) or not isinstance(duration, int) or
                duration < 10000 or not isinstance(latency, (int, float)) or
                not 0 <= latency <= 12000 or not 0 <= age <= 15):
            return None
        heard = int(position + elapsed * 1000 - latency)
        return (heard, duration) if 0 <= heard < duration else None

    def _dynamics_at(self, track_id: str) -> dict:
        """Lokal gemessener Frame an der gerade hörbaren Position."""
        blank = self._blank_dynamics(track_id)
        feed = self.feed
        if not feed or feed.track_id != track_id:
            return blank
        pos = self._heard_ms(track_id)
        if pos is None:
            return blank
        frame = pos[0] // DYNAMICS_HOP_MS * DYNAMICS_HOP_MS
        values = feed.dyn.get(frame)
        if values is None:
            return blank
        return {"track_id": track_id, "valid": True, "frame_ms": frame,
                "bass_energy": values[0], "energy": values[1], "onset_strength": values[2],
                "sampled_at_ms": int(time.time() * 1000)}

    async def _poll_dynamics(self, track_id: str) -> None:
        """Alle 100 ms aktualisieren, an Home Assistant höchstens alle 0,5 s melden."""
        previous, last_sent = None, 0.0
        try:
            while self.feed and self.feed.track_id == track_id:
                try:
                    state = self._dynamics_at(track_id)
                    self._dynamics_state = state
                    key = tuple(state.get(k) for k in (
                        "valid", "frame_ms", "bass_energy", "energy", "onset_strength"))
                    now = time.monotonic()
                    if (key != previous and self.dynamics_notify and
                            (now - last_sent >= DYNAMICS_NOTIFY_SECONDS or not state["valid"])):
                        await self.dynamics_notify(state)
                        previous, last_sent = key, now
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("Live-Dynamik fehlgeschlagen", exc_info=True)
                    self._dynamics_state = self._blank_dynamics(track_id)
                await asyncio.sleep(DYNAMICS_TICK_SECONDS)
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------- Takt
    def beats_for(self, track_id: str | None) -> dict | None:
        """Bekannter Takt eines Titels (nur Zahlen) oder None."""
        return self.beats.get(track_id) if track_id else None

    def _remember_beats(self, track_id: str, b: Any) -> None:
        if isinstance(b, dict) and b.get("bpm"):
            self.beats[track_id] = {k: b.get(k) for k in ("bpm", "offset_ms", "confidence", "covered_ms")}
            self.beats.move_to_end(track_id)
            while len(self.beats) > 50:
                self.beats.popitem(last=False)

    async def _prepare(self, feed: TrackFeed) -> None:
        """Beim Titelstart klären, ob und womit der Titel nach dem Hören ausgewertet wird."""
        try:
            st, _ = self.status()
            track = (st or {}).get("track") or {}
            if track.get("uri") != feed.uri:
                feed.state = "off"
                return
            if self.playlists and not await self.playlists.contains(feed.track_id):
                feed.state = "off"                        # nicht in einer Playlist: keine Analyse
                return
            res = await self.lyrics.fetch(feed.uri, track.get("name") or "",
                                          ", ".join(track.get("artist_names") or []),
                                          track.get("album_name"), track.get("duration"))
            send = res["lines"] or [{"text": t} for t in res.get("plain_lines") or []]
            if not send:
                self._remember_no_lyrics(feed.track_id)
            stored = await self.aligner.call("GET", f"/tracks/{feed.track_id}", timeout=8)
            stored = stored if isinstance(stored, dict) else None
            self._remember_beats(feed.track_id, (stored or {}).get("beats"))
            if self._finished(stored, send, feed.duration_ms):
                feed.state = "skip"
            elif self.feed is feed and feed.state == "pending":
                feed.meta = {"duration_ms": feed.duration_ms, "lines": send}
                if not send:
                    feed.meta["beats_only"] = True
                feed.state = "record"
                _LOGGER.info("Liedtext-Analyse: %s wird mitgeschnitten (%s)", track.get("name"), feed.track_id)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Liedtext-Analyse: Titel konnte nicht vorbereitet werden")
            feed.state = "off"
        finally:
            if feed.state not in ("pending", "record"):
                feed.pieces.clear()
                feed.piece_bytes = 0

    @staticmethod
    def _finished(stored: dict | None, send: list[dict], duration_ms: int) -> bool:
        """Liegt schon alles vor? Der Container entscheidet zwar selbst, aber so wird nichts unnötig übertragen."""
        if not stored or not stored.get("beats") or stored.get("duration_ms") != duration_ms:
            return False
        if not send:
            return True
        return (bool(stored.get("complete")) and int(stored.get("mapping_revision") or 0) >= 1 and
                [l.get("text") for l in stored.get("lines") or []] == [l.get("text") for l in send])

    def set_custom(self, uri: str, text: str) -> dict:
        """Eigenen Liedtext hinterlegen; der Titel wird beim nächsten Abspielen (neu) analysiert."""
        has = self.lyrics.set_custom(uri, text)
        tid = SPOTIFY_TRACK.match(uri).group(1)
        if self.feed and self.feed.track_id == tid and self.feed.state in ("record", "pending"):
            self.feed.state = "off"          # Mitschnitt mit dem alten Text nicht mehr auswerten
            self.feed.pieces.clear()
            self.feed.piece_bytes = 0
        if tid in self.no_lyrics:
            self.no_lyrics.discard(tid)
            self._save_no_lyrics()
        own = self.lyrics.custom(uri) if has else None
        return {"uri": uri, "custom": has, "lines": len((own or {}).get("lines") or (own or {}).get("plain_lines") or []),
                "timed": bool(own and own.get("lines"))}

    RESET_TOKEN_TTL_S = 60

    def reset_targets(self) -> dict:
        """Was sich zurücksetzen lässt: der laufende Titel und die Playlists."""
        track = (self.status()[0] or {}).get("track") or {}
        m = SPOTIFY_TRACK.match(track.get("uri") or "")
        return {"current": {"id": m.group(1), "name": track.get("name") or m.group(1)} if m else None,
                "playlists": self.playlists.options() if self.playlists else []}

    async def reset_preview(self, kind: str, target: str) -> dict:
        """Erster Schritt: nennt, was gelöscht würde, und gibt ein einmaliges Token (60 s). Löscht nichts."""
        if kind == "current":
            cur = self.reset_targets()["current"]
            if not cur:
                raise ValueError("Es läuft gerade kein Spotify-Titel.")
            ids, label = [cur["id"]], cur["name"]
        elif kind == "playlist":
            opt = next((o for o in (self.playlists.options() if self.playlists else []) if o["id"] == target), None)
            if not opt:
                raise ValueError("Playlist unbekannt oder ohne Titel.")
            ids, label = list(self.playlists.playlists[target]["ids"]), opt["name"]
        else:
            raise ValueError("Unbekanntes Ziel.")
        now = time.monotonic()
        self._reset_tokens = {k: v for k, v in getattr(self, "_reset_tokens", {}).items() if v[0] > now}
        token = secrets.token_urlsafe(16)
        self._reset_tokens[token] = (now + self.RESET_TOKEN_TTL_S, ids, label)
        return {"label": label, "count": len(ids), "token": token, "ttl_s": self.RESET_TOKEN_TTL_S}

    async def reset_apply(self, token: str) -> dict:
        """Zweiter Schritt: Token einlösen (einmalig), Ergebnisse im Container löschen, Zwischenspeicher leeren."""
        tokens = getattr(self, "_reset_tokens", {})
        entry = tokens.pop(str(token), None)
        if not entry or entry[0] <= time.monotonic():
            raise ValueError("Die Bestätigung ist abgelaufen oder schon benutzt. Bitte neu beginnen.")
        _, ids, _label = entry
        if not (self.aligner and self.aligner.available):
            raise RuntimeError("Der Analyse-Container ist nicht erreichbar.")
        totals = {"deleted": 0, "missing": 0, "sessions": 0}
        for i in range(0, len(ids), RESET_BLOCK):          # der Container nimmt höchstens 500 Titel je Aufruf
            res = await self.aligner.call("POST", "/reset", json_body={"ids": ids[i:i + RESET_BLOCK],
                                                                       "confirm": "RESET"}, timeout=90)
            if not res:
                raise RuntimeError("Der Analyse-Container hat das Zurücksetzen nicht bestätigt"
                                   + (f" (nach {i} von {len(ids)} Titeln)." if i else "."))
            for key in totals:
                totals[key] += int(res.get(key) or 0)
        gone = set(ids)
        for tid in ids:
            self.beats.pop(tid, None)
            self.diag.pop(tid, None)
            self.no_lyrics.discard(tid)
        self._save_no_lyrics()
        # Schon gehörtes Audio und eingereihte Aufträge dieser Titel nicht mehr übergeben, sonst entstünde
        # die Analyse ohne erneutes Hören gleich wieder.
        keep = []
        while not self.jobs.empty():
            job = self.jobs.get_nowait()
            if job[0] not in gone:
                keep.append(job)
        for job in keep:
            self.jobs.put_nowait(job)
        if self.feed and self.feed.track_id in gone and self.feed.state in ("record", "pending"):
            self.feed.state = "off"
            self.feed.pieces.clear()
            self.feed.piece_bytes = 0
        return {**totals, "count": len(ids)}

    def _save_no_lyrics(self) -> None:
        if self.no_lyrics_file:
            try:
                with open(self.no_lyrics_file, "w", encoding="utf-8") as fh:
                    json.dump(sorted(self.no_lyrics)[-20000:], fh)
            except OSError:
                pass

    def _remember_no_lyrics(self, track_id: str) -> None:
        if track_id in self.no_lyrics:
            return
        self.no_lyrics.add(track_id)
        if self.no_lyrics_file:
            try:
                with open(self.no_lyrics_file, "w", encoding="utf-8") as fh:
                    json.dump(sorted(self.no_lyrics)[-20000:], fh)
            except OSError:
                pass

    async def pending(self, uris: list[str]) -> dict:
        """Titel einer Liste, die noch keine genauen Wortzeiten haben (Reihenfolge bleibt).
        Titel ohne synchronen Liedtext zählen nicht – dort gibt es nichts zu analysieren."""
        if self.playlists:
            await self.playlists.refresh()
        cov = await self.coverage(uris)
        if not cov.get("available"):
            return {"available": False, "pending": [], "total": cov.get("total", 0)}
        done = {u for u, v in (cov.get("tracks") or {}).items() if exact_enough(v)}
        todo, seen = [], set()
        for u in uris:
            m = SPOTIFY_TRACK.match(u or "")
            if not m or u in seen or u in done or m.group(1) in self.no_lyrics:
                continue
            if self.playlists and m.group(1) not in self.playlists.ids:
                continue                                  # würde ohnehin nicht analysiert
            seen.add(u)
            todo.append(u)
        return {"available": True, "pending": todo, "total": cov.get("total", 0), "exact": cov.get("exact", 0)}

    async def health(self) -> dict:
        """Status des Containers (Warteschlange, Rechenzeiten) – zur Fehlersuche."""
        if not (self.aligner and self.aligner.url):
            return {"configured": False}
        res = await self.aligner.call("GET", "/health", timeout=10)
        return {"configured": True, "reachable": res is not None, "error": self.aligner.last_error,
                "aligner": res, "no_lyrics": len(self.no_lyrics),
                "scope": "playlists" if self.playlists else "all",
                "playlists": self.playlists.state() if self.playlists else None}

    async def track_detail(self, track_id: str) -> dict | None:
        res = await self.aligner.call("GET", f"/tracks/{track_id}", timeout=10) if self.aligner else None
        if track_id in self.diag:
            res = dict(res or {}, app_mapping=self.diag[track_id])
        return res

    # ------------------------------------------------------------- für die Kachel
    async def for_track(self, uri: str, title: str, artist: str, album: str | None, duration_ms: int | None) -> dict:
        res = await self.lyrics.fetch(uri, title, artist, album, duration_ms)
        out = {"uri": uri, "source": res.get("source"), "lines": [dict(l) for l in res["lines"]], "text": res["text"],
               "exact": False, "aligned": 0, "total": 0, "analysis": "off"}
        m = SPOTIFY_TRACK.match(uri or "")
        plain = res.get("plain_lines") or []
        out["custom"] = res.get("source") == "custom"
        if not (m and (res["lines"] or plain) and self.aligner and self.aligner.url):
            return out
        out["analysis"] = "unreachable" if not self.aligner.available else "pending"
        if not self.aligner.available:
            return out
        al = await self.aligner.call("GET", f"/tracks/{m.group(1)}", timeout=8)
        if not al:
            if self.aligner.last_error:
                out["analysis"] = "unreachable"
            return out
        if plain:   # eigener Text ohne Zeitstempel: Zeiten kommen erst aus der Analyse
            al_lines = al.get("lines") or []
            if [l.get("text") for l in al_lines] != plain:
                return out
            # Grob geschätzte Zeitmarken sind keine Karaoke-Zeiten: erst nach
            # abgeschlossener, ausreichend sicherer Analyse die Timings freigeben.
            if not exact_enough(al) or any(l.get("t") is None for l in al_lines):
                out["analysis"] = "unsure" if al.get("complete") else "running"
                return out
            out["lines"] = [{"t": int(l["t"]), "text": l["text"]} for l in al_lines]
            out["text"] = ""
        texts = [l["text"] for l in out["lines"]]
        if [l["text"] for l in al.get("lines", [])] != texts:
            return out                                  # anderer Liedtext als analysiert – nicht mischen
        retimed = bool(al.get("retimed")) and all(a.get("t") is not None for a in al["lines"])
        for line, a in zip(out["lines"], al["lines"]):
            if a.get("words"):
                line["words"] = a["words"]
            if retimed:                                 # lrclib-Zeiten passten nicht zu dieser Fassung
                line["t"] = int(a["t"])
        times = line_times([int(l["t"]) for l in out["lines"]], al["lines"], al.get("offset_ms"),
                           shift=not (retimed or plain))
        for line, t in zip(out["lines"], times):
            line["t"] = t
        good = exact_enough(al)
        out.update(aligned=al.get("aligned", 0), total=al.get("total", 0), exact=good, retimed=retimed,
                   analysis="done" if good else "unsure" if al.get("complete") else "running")
        return out

    async def coverage(self, uris: list[str]) -> dict:
        ids = {SPOTIFY_TRACK.match(u).group(1): u for u in uris if SPOTIFY_TRACK.match(u or "")}
        if not ids or not (self.aligner and self.aligner.available):
            return {"available": False, "exact": 0, "total": len(ids)}
        res = await self.aligner.call("POST", "/lookup", json_body={"ids": list(ids)}, timeout=10)
        if res is None:   # Container nicht erreichbar: keine Anzeige statt „0 von N“
            return {"available": False, "exact": 0, "total": len(ids)}
        tracks = res.get("tracks") or {}
        exact = sum(1 for k, t in tracks.items() if k in ids and exact_enough(t))
        return {"available": True, "exact": exact, "total": len(ids),
                "tracks": {ids[k]: v for k, v in tracks.items() if k in ids}}

    def state(self) -> dict:
        return {"configured": bool(self.aligner and self.aligner.url),
                "reachable": bool(self.aligner and self.aligner.available),
                "error": self.analyze_error or (self.aligner.last_error if self.aligner else None),
                "current": self.feed.track_id if self.feed and self.feed.active else None,
                "scope": "playlists" if self.playlists else "all",
                "playlist_tracks": len(self.playlists.ids) if self.playlists else None}
