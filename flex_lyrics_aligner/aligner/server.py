"""HTTP-Schnittstelle für die Spotify-Flex-App (nur im Heimnetz)."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import struct
from pathlib import Path

from aiohttp import web

from . import VERSION
from .service import AlignError, Service, Store

_LOGGER = logging.getLogger("aligner")
MAX_CHUNK = 64 * 1024 * 1024
MAX_ANALYZE = 192 * 1024 * 1024     # ganzer Titel, 44,1 kHz Stereo: reicht für ~18 min
ANALYZE_MAGIC = b"FXA1"


def parse_analyze(body: bytes) -> tuple[dict, list[tuple[int, bytes]]]:
    """FXA1 | uint32 Länge | JSON-Metadaten | wiederholt: int64 pos_ms, uint32 Länge, PCM (s16le, Stereo)."""
    if len(body) < 8 or body[:4] != ANALYZE_MAGIC:
        raise ValueError("Kein FXA1-Auftrag")
    (meta_len,) = struct.unpack_from("<I", body, 4)
    end = 8 + meta_len
    if end > len(body):
        raise ValueError("Metadaten abgeschnitten")
    meta = json.loads(body[8:end])
    if not isinstance(meta, dict) or "duration_ms" not in meta:
        raise ValueError("Metadaten unvollständig")
    pieces, i = [], end
    while i < len(body):
        if i + 12 > len(body):
            raise ValueError("Audiokopf abgeschnitten")
        pos, n = struct.unpack_from("<qI", body, i)
        i += 12
        if i + n > len(body) or n % 4 or pos < 0:
            raise ValueError("Audiostück ungültig")
        pieces.append((pos, body[i:i + n]))
        i += n
    return meta, pieces


def build_app(service: Service, token: str = "") -> web.Application:
    @web.middleware
    async def guard(request: web.Request, handler):
        if token and request.path != "/health":
            given = request.headers.get("Authorization", "")[7:]
            if not hmac.compare_digest(given.encode(), token.encode()):
                return web.json_response({"error": "Token fehlt oder ist falsch."}, status=401)
        try:
            return await handler(request)
        except AlignError as err:
            return web.json_response({"error": str(err)}, status=err.status)
        except (ValueError, KeyError, TypeError) as err:
            return web.json_response({"error": f"Ungültige Anfrage: {err}"}, status=400)

    app = web.Application(middlewares=[guard], client_max_size=MAX_ANALYZE)
    r = web.RouteTableDef()

    # Alle Dienstaufrufe laufen in Threads: Lesen, Zusammenführen und Takterkennung dürfen die
    # Ereignisschleife (und damit /health und die Audio-Annahme) nie anhalten.
    @r.get("/health")
    async def health(_req):
        return web.json_response({**await asyncio.to_thread(service.health), "version": VERSION})

    @r.post("/lookup")
    async def lookup(req):
        data = await req.json()
        ids = [str(i) for i in data.get("ids") or []][:2000]
        return web.json_response({"tracks": await asyncio.to_thread(service.lookup, ids)})

    @r.get("/tracks/{tid}")
    async def track(req):
        res = await asyncio.to_thread(service.track, req.match_info["tid"])
        if res is None:
            return web.json_response({"error": "unbekannt"}, status=404)
        return web.json_response(res)

    @r.get("/tracks/{tid}/dynamics")
    async def track_dynamics(req):
        start = stop = None
        if "from_ms" in req.query or "to_ms" in req.query:
            start = max(0, int(req.query.get("from_ms", "0")))
            stop = int(req.query.get("to_ms", str(start + 2000)))
            if stop < start or stop - start > 10000:
                raise AlignError("Zeitfenster muss zwischen 0 und 10000 ms liegen.")
        res = await asyncio.to_thread(service.track_dynamics, req.match_info["tid"], start, stop)
        if res is None:
            return web.json_response({"error": "keine Dynamikdaten"}, status=404)
        return web.json_response(res)

    @r.post("/tracks/{tid}/start")
    async def start(req):
        data = await req.json()
        return web.json_response(await asyncio.to_thread(
            service.start, req.match_info["tid"], int(data["duration_ms"]),
            list(data.get("lines") or []), data.get("language"), int(data.get("mapping_revision") or 0),
            bool(data.get("beats_only")), bool(data.get("dynamics_only"))))

    @r.post("/tracks/{tid}/audio")
    async def audio(req):
        if (req.content_length or 0) > MAX_CHUNK:
            raise ValueError("Audiostück zu groß")
        pcm = await req.read()
        return web.json_response(await asyncio.to_thread(
            service.audio, req.match_info["tid"], int(req.query["pos_ms"]), pcm))

    @r.post("/tracks/{tid}/analyze")
    async def analyze(req):
        meta, pieces = parse_analyze(await req.read())
        return web.json_response(await asyncio.to_thread(service.analyze, req.match_info["tid"], meta, pieces))

    @r.post("/reset")
    async def reset(req):
        data = await req.json()
        return web.json_response(await asyncio.to_thread(
            service.reset, [str(i) for i in data.get("ids") or []], data.get("confirm")))

    @r.post("/tracks/{tid}/finish")
    async def finish(req):
        return web.json_response(await asyncio.to_thread(service.finish, req.match_info["tid"]))

    app.add_routes(r)
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .engines import build, separation_mode
    sep, aligner = build()
    service = Service(Store(Path(os.environ.get("ALIGNER_DATA", "/data")) / "tracks"), sep, aligner,
                      float(os.environ.get("ALIGNER_MIN_SCORE", "-2.5")), separation_mode())
    service.start_worker()
    _LOGGER.info("flex-lyrics-aligner %s bereit (Freistellen: %s)", VERSION, "an" if sep else "aus")
    web.run_app(build_app(service, os.environ.get("ALIGNER_TOKEN", "")), host="0.0.0.0",
                port=int(os.environ.get("ALIGNER_PORT", "8770")), access_log=None, print=None)


if __name__ == "__main__":
    main()
