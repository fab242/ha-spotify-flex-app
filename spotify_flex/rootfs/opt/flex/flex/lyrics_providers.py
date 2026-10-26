"""Zusätzliche dokumentierte Liedtext-APIs – keine HTML-Scraper, keine Zugangsdaten.

Nur Fallback: Lyricsync priorisiert eigene Texte, LRCLIB und Netease davor.
Wir geben Zeilenzeiten weiter; die lokale Analyse erstellt bei Bedarf Wortzeiten.
"""
from __future__ import annotations

import asyncio
from collections import deque
import json
import logging
import re
import time
import unicodedata
from xml.etree import ElementTree as ET

import aiohttp

_LOGGER = logging.getLogger("flex.lyrics")
BETTERLYRICS = "https://api.betterlyrics.org"
SYNCLRC = "https://api.synclrc.dev"
MAX_RESPONSE = 256 * 1024
DURATION_TOLERANCE_S = 8
_LRC_TIME = re.compile(r"\[(\d+):(\d+(?:[.,]\d+)?)\]")
_WORD_TIME = re.compile(r"<\d+:\d+(?:[.,]\d+)?>")
_QRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$", re.S)
_QRC_WORD = re.compile(r"\(\d+,\d+\)")
_CREDIT = re.compile(r"^\s*(?:作词|作曲|编曲|制作人|混音|母带|和声|吉他|贝斯|鼓|词|曲|"
                     r"lyrics?\s+by|composed\s+by|written\s+by|arranged\s+by|producers?)\s*[:：]", re.I)


def _norm(value: str) -> str:
    s = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode() or (value or "")
    return re.sub(r"[^a-z0-9一-鿿]+", "", s.lower())


def _matches(expected: str, actual: str) -> bool:
    want, got = _norm(expected), _norm(actual)
    return bool(want and got and want == got)


def _timestamp_ms(value: str) -> int | None:
    """TTML: hh:mm:ss.ms oder m:ss.ms; keine relativen oder Frame-Zeitangaben."""
    bits = value.strip().replace(",", ".").split(":")
    if len(bits) not in (2, 3):
        return None
    try:
        if any(not re.fullmatch(r"\d+(?:\.\d+)?", b) for b in bits):
            return None
        seconds = float(bits[-1]) + int(bits[-2]) * 60 + (int(bits[0]) * 3600 if len(bits) == 3 else 0)
        return round(seconds * 1000) if 0 <= seconds <= 12 * 3600 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _line(t: int, text: str) -> dict | None:
    clean = re.sub(r"\s+", " ", text).strip()
    return {"t": t, "text": clean} if clean and not _CREDIT.match(clean) else None


def _xml(raw: str) -> ET.Element | None:
    if not isinstance(raw, str) or len(raw) > MAX_RESPONSE or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I):
        return None
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        return None


def parse_ttml(raw: str) -> list[dict]:
    root = _xml(raw)
    if root is None:
        return []
    out = []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] != "p":
            continue
        start = _timestamp_ms(el.get("begin", ""))
        if start is None:
            continue
        item = _line(start, "".join(el.itertext()))
        if item:
            out.append(item)
    return sorted(out, key=lambda x: x["t"])


def parse_lrc(raw: str) -> list[dict]:
    out = []
    if not isinstance(raw, str) or len(raw) > MAX_RESPONSE:
        return out
    for row in raw.splitlines():
        stamps = _LRC_TIME.findall(row)
        if not stamps:
            continue
        text = _WORD_TIME.sub("", _LRC_TIME.sub("", row))
        for m, sec in stamps:
            try:
                item = _line(round((int(m) * 60 + float(sec.replace(",", "."))) * 1000), text)
            except (ValueError, OverflowError):
                continue
            if item:
                out.append(item)
    return sorted(out, key=lambda x: x["t"])


def parse_qrc(raw: str, title: str, artist: str) -> list[dict]:
    root = _xml(raw)
    if root is None:
        return []
    body = next((el.get("LyricContent") for el in root.iter()
                 if el.tag.rsplit("}", 1)[-1].startswith("Lyric_") and el.get("LyricContent")), None)
    if not body:
        return []
    # QQ liefert gelegentlich Metadaten einer anderen Aufnahme: dann nichts übernehmen.
    for key, wanted in (("ti", title), ("ar", artist)):
        match = re.search(r"^\[" + key + r":([^\]]+)\]", body, re.M | re.I)
        if match and not _matches(wanted, match.group(1)):
            return []
    out = []
    for row in body.splitlines():
        match = _QRC_LINE.match(row.strip())
        if not match:
            continue
        start = int(match.group(1))
        text = _QRC_WORD.sub("", match.group(3))
        item = _line(start, text)
        if not item:
            continue
        if start <= 15000 and (_matches(title, item["text"]) or _matches(artist, item["text"]) or
                               _norm(item["text"]) == _norm(title + " - " + artist)):
            continue
        out.append(item)
    return sorted(out, key=lambda x: x["t"])


def _pack(lines: list[dict], source: str, duration_s: int | None) -> dict | None:
    if not lines:
        return None
    if duration_s and any(line["t"] > (duration_s + DURATION_TOLERANCE_S) * 1000 for line in lines):
        return None
    return {"lines": lines, "text": "", "source": source}


class ExtraLyricsProviders:
    """Ein Client pro App-Prozess mit Timeouts, 429-Backoff und SyncLRC-Minutenlimit."""

    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.disabled_until: dict[str, float] = {}
        self.synclrc_calls: deque[float] = deque()

    async def _get(self, base: str, path: str, params: dict, provider: str) -> dict | None:
        now = time.monotonic()
        if now < self.disabled_until.get(provider, 0):
            return None
        if provider == "synclrc":
            while self.synclrc_calls and now - self.synclrc_calls[0] >= 60:
                self.synclrc_calls.popleft()
            if len(self.synclrc_calls) >= 29:  # Reserve für ggf. parallele Prozesse/IP-Verbraucher
                return None
            self.synclrc_calls.append(now)
        try:
            async with self.session.get(base + path, params=params,
                                        timeout=aiohttp.ClientTimeout(total=6)) as res:
                if res.status == 429:
                    try:
                        retry = float(res.headers.get("Retry-After", "60"))
                    except ValueError:
                        retry = 60
                    self.disabled_until[provider] = time.monotonic() + min(3600, max(60, retry))
                    return None
                if res.status == 401 and provider == "betterlyrics_ttml":
                    self.disabled_until[provider] = time.monotonic() + 1800  # ungecachte TTML ohne API-Key
                    return None
                if res.status != 200 or "json" not in res.headers.get("Content-Type", "application/json"):
                    return None
                body = await res.content.read(MAX_RESPONSE + 1)
                if len(body) > MAX_RESPONSE:
                    return None
                data = json.loads(body)
                return data if isinstance(data, dict) else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, UnicodeError, OSError) as err:
            _LOGGER.debug("Liedtextquelle %s nicht erreichbar: %s", provider, err)
            return None

    async def betterlyrics(self, title: str, artist: str, album: str, duration_s: int | None) -> dict | None:
        params = {"s": title, "a": artist, "al": album or "", "d": str(duration_s or "")}
        for name, path in (("betterlyrics_ttml", "/getLyrics"), ("betterlyrics_qq", "/qq/getLyrics"),
                           ("betterlyrics_kugou", "/kugou/getLyrics")):
            data = await self._get(BETTERLYRICS, path, params, name)
            if not data:
                continue
            if name == "betterlyrics_ttml":
                score = data.get("score")
                if isinstance(score, (int, float)) and score < 0.75:
                    continue
                lines = parse_ttml(data.get("ttml"))
            elif name == "betterlyrics_qq":
                lines = parse_qrc(data.get("lyrics"), title, artist)
            else:
                lines = parse_lrc(data.get("lyrics"))
            hit = _pack(lines, name, duration_s)
            if hit:
                return hit
        return None

    async def synclrc(self, title: str, artist: str, album: str, duration_s: int | None) -> dict | None:
        params = {"track": title, "artist": artist, "album": album or ""}
        if duration_s:
            params["duration"] = duration_s
        data = await self._get(SYNCLRC, "/lyrics", params, "synclrc")
        if not data or data.get("instrumental"):
            return None
        if not _matches(title, str(data.get("track") or "")) or not _matches(artist, str(data.get("artist") or "")):
            return None
        try:
            dur = float(data.get("duration") or 0)
        except (ValueError, TypeError):
            return None
        if duration_s and dur and abs(dur - duration_s) > DURATION_TOLERANCE_S:
            return None
        for field in ("synced", "karaoke"):
            hit = _pack(parse_lrc(data.get(field)), "synclrc", duration_s)
            if hit:
                return hit
        plain = data.get("plain")
        if isinstance(plain, str) and plain.strip() and len(plain) <= MAX_RESPONSE:
            return {"lines": [], "text": plain.strip(), "source": "synclrc"}
        return None
