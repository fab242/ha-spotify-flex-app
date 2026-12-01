"""Soloist-Probe (Phase 0, Teil 2): beobachten, Steuerung prüfen, gezielten Start über die Web API prüfen.

Läuft in der Probe-App neben PipeWire -> flex-eq -> OwnTone. Schreibt nur Ereignisse, Pegel und Zeiten
nach /data/report; kein Spotify-Audio wird gespeichert. Der Soloist-Schlüssel kommt hier nie vor.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
import secrets
import struct
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

WS_URL = "ws://127.0.0.1:8771"
TAP = "/run/flex/tap.raw"
REPORT = Path("/data/report")
TAP_HEAD = 28
BYTES_PER_MS = 44100 * 4 / 1000
AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
REDIRECT_URI = "http://127.0.0.1:8765/callback"          # wie die bisherige App
SCOPES = "user-read-playback-state user-modify-playback-state"


# ---------------------------------------------------------------------------- reine Logik
def parse_fxt3(msg: bytes) -> tuple[int, int, bytes]:
    """flex-eq-Abzweig: "FXT3", u32 Frames, u64 Zähler, u32 Bytes in der OwnTone-Pipe, u64 CLOCK_MONOTONIC-ns, PCM."""
    if msg[:4] != b"FXT3":
        raise ValueError("kein FXT3-Kopf")
    frames, _idx, _queued, ns = struct.unpack_from("<IQIQ", msg, 4)
    return frames, ns, msg[TAP_HEAD:TAP_HEAD + frames * 4]


def read_exact(fd: int, n: int) -> bytes | None:
    """Genau n Bytes aus der FIFO lesen (os.read darf kürzer liefern); None bei Dateiende."""
    buf = bytearray()
    while len(buf) < n:
        chunk = os.read(fd, n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


def rms_dbfs(pcm: bytes) -> float:
    n = len(pcm) // 2
    if not n:
        return -120.0
    vals = struct.unpack(f"<{n}h", pcm[: n * 2])
    rms = math.sqrt(sum(v * v for v in vals[::8]) / max(1, len(vals[::8])))
    return 20 * math.log10(rms / 32768) if rms > 0 else -120.0


class SilenceWatch:
    """Meldet einen Titel als stumm, wenn hold_s nach Titelbeginn noch kein hörbarer Ton durch flex-eq kam."""

    def __init__(self, threshold_dbfs: float = -60.0, hold_s: float = 3.0) -> None:
        self.threshold = threshold_dbfs
        self.hold_ns = int(hold_s * 1e9)
        self.start_ns: int | None = None
        self.heard_ns: int | None = None

    def track_started(self, mono_ns: int) -> None:
        self.start_ns, self.heard_ns = mono_ns, None

    def feed(self, pcm: bytes, mono_ns: int) -> None:
        if self.start_ns is not None and self.heard_ns is None and mono_ns >= self.start_ns \
                and rms_dbfs(pcm) > self.threshold:
            self.heard_ns = mono_ns

    def silent_after_start(self, now_ns: int) -> bool:
        """Zeitbasiert, weil bei einem stummen Titel auch gar kein PCM fließen kann."""
        return self.start_ns is not None and self.heard_ns is None and now_ns - self.start_ns >= self.hold_ns


def wall_to_mono(wall_ms: int, ref: tuple[int, int]) -> int:
    """Soloist-Zeitstempel (Unix-ms) in CLOCK_MONOTONIC-ns umrechnen; ref = (time_ns(), monotonic_ns()) gleichzeitig."""
    wall_ref, mono_ref = ref
    return mono_ref + (wall_ms * 1_000_000 - wall_ref)


def confirms(command: str, event: dict, params: dict) -> bool:
    """Bestätigt dieses Ereignis den Befehl? (Soloist meldet nur 'angenommen', die Wirkung kommt als Ereignis.)"""
    t = event.get("type")
    if command == "pause":
        return t in ("playback_changed", "playback_state") and event.get("status") == "paused"
    if command == "play":
        return t in ("playback_changed", "playback_state") and event.get("status") == "playing"
    if command == "seek":
        pos = (event.get("position") or {}).get("position_ms")
        return t == "position_sync" and pos is not None and abs(pos - params["position_ms"]) <= 3000
    if command in ("skip_next", "skip_prev"):
        return t == "track_changed"
    if command == "set_volume":
        return t == "volume_changed" and event.get("volume") == params["volume"]
    if command == "add_to_queue":
        return t == "queue_changed" and any(e.get("source") == "queue" and (e.get("item") or {}).get("uri") == params["uri"]
                                            for e in event.get("upcoming") or [])
    return False


# ---------------------------------------------------------------------------- Ablauf
def log(msg: str) -> None:
    print(msg, flush=True)


class Probe:
    def __init__(self, check: str, queue_uri: str, context: str, offset_uri: str, client_id: str, redirect: str) -> None:
        self.check, self.queue_uri, self.context, self.offset_uri = check, queue_uri, context, offset_uri
        self.client_id, self.redirect = client_id, redirect
        self.watch = SilenceWatch()
        self.lock = threading.Lock()
        self.events: asyncio.Queue = asyncio.Queue()
        self.summary = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "check": check, "auth": None,
                        "transitions": 0, "silent": [], "start_delay_ms": [], "owntone_queue_ms": [],
                        "autoplay_seen": False, "controls": None, "webapi": None}
        self.last_queued = None
        self.status = "idle"
        self.volume = None
        self.current_uri = None
        self.ref = (time.time_ns(), time.monotonic_ns())

    # --- Abzweig lesen (eigener Thread, blockierend) ---
    def tap_reader(self) -> None:
        announced = False
        while True:
            try:
                fd = os.open(TAP, os.O_RDONLY | os.O_NONBLOCK)
                os.set_blocking(fd, True)
                try:
                    while True:
                        head = read_exact(fd, TAP_HEAD)
                        if head is None:
                            break
                        frames = struct.unpack_from("<I", head, 4)[0]
                        body = read_exact(fd, frames * 4)
                        if body is None:
                            break
                        _, ns, pcm = parse_fxt3(head + body)
                        if not announced:
                            log("Abgriff liest Ton von flex-eq")
                            announced = True
                        self.last_queued = struct.unpack_from("<I", head, 16)[0]
                        with self.lock:
                            was = self.watch.heard_ns
                            self.watch.feed(pcm, ns)
                            if was is None and self.watch.heard_ns is not None and self.watch.start_ns:
                                delay = (self.watch.heard_ns - self.watch.start_ns) / 1e6
                                self.summary["start_delay_ms"].append(round(delay))
                                self.summary["owntone_queue_ms"].append(round((self.last_queued or 0) / BYTES_PER_MS))
                finally:
                    os.close(fd)
            except Exception as err:  # noqa: BLE001 - Abgriff darf nie still sterben
                log(f"Abgriff-Fehler: {err}")
            time.sleep(0.5)

    def save(self) -> None:
        (REPORT / "soloist-summary.json").write_text(json.dumps(self.summary, ensure_ascii=False, indent=1))

    def record(self, event: dict) -> None:
        with open(REPORT / "soloist-events.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"mono_ns": time.monotonic_ns(), **event}, ensure_ascii=False) + "\n")

    async def silence_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            with self.lock:
                silent = self.status == "playing" and self.watch.silent_after_start(time.monotonic_ns())
                if silent:
                    self.watch.start_ns = None          # nur einmal je Titel melden
            if silent:
                self.summary["silent"].append(self.current_uri)
                log(f"STUMM: {self.current_uri} (kein Ton {self.watch.hold_ns / 1e9:.0f} s nach Titelbeginn)")
                self.save()

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        self.record(ev)
        if t == "auth_state":
            self.summary["auth"] = {"logged_in": ev.get("logged_in"), "is_active": ev.get("is_active")}
            log(f"Anmeldung: angemeldet={ev.get('logged_in')} aktiv={ev.get('is_active')}")
        elif t in ("playback_state", "playback_changed"):
            self.status = ev.get("status", self.status)
            if t == "playback_state":
                self.volume = ev.get("volume", self.volume)
                self.current_uri = (ev.get("item") or {}).get("uri") or self.current_uri
        elif t == "volume_changed":
            self.volume = ev.get("volume")
        elif t == "track_changed":
            uri = (ev.get("item") or {}).get("uri")
            if uri != self.current_uri:
                self.current_uri = uri
                self.summary["transitions"] += 1
                with self.lock:
                    self.watch.track_started(time.monotonic_ns())
                log(f"WECHSEL {self.summary['transitions']}: {uri}")
        elif t == "queue_changed":
            if any(e.get("source") == "autoplay" for e in (ev.get("upcoming") or [])):
                if not self.summary["autoplay_seen"]:
                    log("Autoplay: Soloist hat Autoplay-Titel in der Warteschlange")
                self.summary["autoplay_seen"] = True
        elif t == "position_sync":
            pos = ev.get("position") or {}
            if pos.get("timestamp_ms"):
                self.summary["last_position_lag_ms"] = round(
                    (time.monotonic_ns() - wall_to_mono(int(pos["timestamp_ms"]), self.ref)) / 1e6)
        self.save()

    async def run(self) -> None:
        import aiohttp
        threading.Thread(target=self.tap_reader, daemon=True).start()
        asyncio.create_task(self.silence_loop())
        async with aiohttp.ClientSession() as http:
            while True:
                try:
                    async with http.ws_connect(WS_URL, heartbeat=30) as ws:
                        log("Verbunden mit Soloist")
                        reader = asyncio.create_task(self.read(ws))
                        if self.check == "steuerung" and self.summary["controls"] is None:
                            await self.controls(ws)
                        elif self.check == "webapi" and self.summary["webapi"] is None:
                            await self.webapi(http, ws)
                        await reader
                except (aiohttp.ClientError, OSError):
                    await asyncio.sleep(2)

    async def read(self, ws) -> None:
        async for msg in ws:
            if msg.type.name != "TEXT":
                continue
            ev = json.loads(msg.data)
            self.on_event(ev)
            await self.events.put(ev)

    async def wait_active(self) -> None:
        while not (self.summary.get("auth") or {}).get("logged_in") or self.status != "playing":
            await asyncio.sleep(1)

    async def send_and_confirm(self, ws, command: str, **params) -> dict:
        while not self.events.empty():
            self.events.get_nowait()
        await ws.send_str(json.dumps({"type": "command", "command": command, **params}))
        deadline = time.monotonic() + 3.0
        res = {"command": command, "accepted": False, "confirmed": False}
        while time.monotonic() < deadline:
            try:
                ev = await asyncio.wait_for(self.events.get(), deadline - time.monotonic())
            except asyncio.TimeoutError:
                break
            if ev.get("type") == "command_result" and ev.get("command") == command:
                res["accepted"] = True
            elif ev.get("type") == "error":
                res["error"] = ev.get("message")
            if confirms(command, ev, params):
                res["confirmed"] = True
                break
        log(f"STEUERUNG {command}: angenommen={res['accepted']} bestätigt={res['confirmed']}")
        return res

    async def controls(self, ws) -> None:
        log("Steuerprüfung wartet auf laufende Wiedergabe …")
        await self.wait_active()
        await asyncio.sleep(5)
        vol = self.volume if isinstance(self.volume, int) else 40
        results = []
        for cmd, params in (("pause", {}), ("play", {}), ("seek", {"position_ms": 60000}), ("skip_next", {}),
                            ("skip_prev", {}), ("set_volume", {"volume": 30}), ("add_to_queue", {"uri": self.queue_uri})):
            results.append(await self.send_and_confirm(ws, cmd, **params))
            await asyncio.sleep(2)
        await ws.send_str(json.dumps({"type": "command", "command": "set_volume", "volume": vol}))
        self.summary["controls"] = {"all_confirmed": all(r["confirmed"] for r in results), "results": results}
        log(f"Steuerprüfung fertig: alle bestätigt={self.summary['controls']['all_confirmed']}")
        self.save()

    # --- Web API: gezielter Start in einer Playlist ab Position ---
    async def token(self, http) -> str | None:
        tok_file, pend_file = Path("/data/probe_token.json"), Path("/data/probe_pending.json")
        if tok_file.exists():
            return json.loads(tok_file.read_text()).get("access_token")
        if not self.client_id:
            log("Web-API-Prüfung: Option client_id fehlt.")
            return None
        if self.redirect and pend_file.exists():
            pend = json.loads(pend_file.read_text())
            q = parse_qs(urlparse(self.redirect).query)
            if (q.get("state") or [None])[0] != pend["state"]:
                log("Web-API-Prüfung: eingefügte Adresse gehört zu einem älteren Versuch – neue Anmeldung nötig.")
            else:
                async with http.post(TOKEN_URL, data={"grant_type": "authorization_code", "code": q["code"][0],
                                                      "redirect_uri": REDIRECT_URI, "client_id": self.client_id,
                                                      "code_verifier": pend["verifier"]}) as resp:
                    data = await resp.json(content_type=None)
                pend_file.unlink(missing_ok=True)
                if data.get("access_token"):
                    tok_file.write_text(json.dumps({"access_token": data["access_token"]}))
                    os.chmod(tok_file, 0o600)
                    log("Web-API-Prüfung: angemeldet. Bitte Option oauth_redirect wieder leeren.")
                    return data["access_token"]
                log(f"Web-API-Prüfung: Anmeldung abgelehnt ({data.get('error')}).")
        verifier = secrets.token_urlsafe(64)[:96]
        state = secrets.token_urlsafe(16)
        pend_file.write_text(json.dumps({"state": state, "verifier": verifier}))
        os.chmod(pend_file, 0o600)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        url = AUTHORIZE_URL + "?" + urlencode({"client_id": self.client_id, "response_type": "code",
                                               "redirect_uri": REDIRECT_URI, "code_challenge_method": "S256",
                                               "code_challenge": challenge, "state": state, "scope": SCOPES})
        log("Web-API-Prüfung: Diese Adresse im Browser öffnen, anmelden und die danach angezeigte Adresse "
            "(beginnt mit http://127.0.0.1:8765/callback) in die Option oauth_redirect kopieren, dann Probe neu starten:")
        log(url)
        return None

    async def webapi(self, http, ws) -> None:
        tok = await self.token(http)
        if not tok:
            return
        headers = {"Authorization": f"Bearer {tok}"}
        # Nach einem Neustart ist Soloist nicht aktiv und fehlt dann in /me/player/devices: erst aktivieren, dann warten.
        await ws.send_str(json.dumps({"type": "command", "command": "activate"}))
        log("Web-API-Prüfung: Gerät aktiviert, warte bis zu 2 min, bis Spotify es listet …")
        dev = None
        for _ in range(24):
            async with http.get("https://api.spotify.com/v1/me/player/devices", headers=headers) as resp:
                devices = (await resp.json(content_type=None) or {}).get("devices") or []
            dev = next((d for d in devices if d.get("name") == "Home Flex Probe"), None)
            if dev:
                break
            await asyncio.sleep(5)
        if not dev:
            self.summary["webapi"] = {"ok": False, "reason": "Gerät 'Home Flex Probe' nicht in /me/player/devices"}
            log("Web-API-Prüfung: Gerät nicht gefunden – erst in der Spotify-App koppeln/auswählen.")
            self.save()
            return
        while not self.events.empty():
            self.events.get_nowait()
        async with http.put("https://api.spotify.com/v1/me/player/play", params={"device_id": dev["id"]}, headers=headers,
                            json={"context_uri": self.context, "offset": {"uri": self.offset_uri},
                                  "position_ms": 30000}) as resp:
            status = resp.status
        got_track = got_pos = False
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not (got_track and got_pos):
            try:
                ev = await asyncio.wait_for(self.events.get(), deadline - time.monotonic())
            except asyncio.TimeoutError:
                break
            if ev.get("type") in ("track_changed", "playback_state") and (ev.get("item") or {}).get("uri") == self.offset_uri:
                got_track = True
            pos = (ev.get("position") or {}).get("position_ms")
            if got_track and pos is not None and 25000 <= pos <= 40000:
                got_pos = True
        self.summary["webapi"] = {"ok": got_track and got_pos, "http": status, "track": got_track, "position": got_pos}
        log(f"Web-API-Prüfung: HTTP {status}, richtiger Titel={got_track}, Position ~30 s={got_pos}")
        self.save()


def select_speakers(names: list[str], timeout_s: int = 90) -> None:
    """OwnTone-Ausgänge nach Namen wählen (AirPlay-Geräte erscheinen erst nach einigen Sekunden)."""
    import urllib.request
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:3689/api/outputs", timeout=5) as resp:
                outputs = json.load(resp).get("outputs") or []
            ids = [str(o["id"]) for o in outputs if o.get("name") in names]
            if len(ids) == len(names):
                req = urllib.request.Request("http://127.0.0.1:3689/api/outputs/set", method="PUT",
                                             data=json.dumps({"outputs": ids}).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=5).close()
                log(f"Lautsprecher gewählt: {', '.join(names)}")
                return
        except OSError:
            pass
        time.sleep(3)
    log(f"Lautsprecher nicht alle gefunden: {', '.join(names)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--select-speakers", default="")
    ap.add_argument("--check", default="beobachten")
    ap.add_argument("--queue-uri", default="")
    ap.add_argument("--context", default="")
    ap.add_argument("--offset-uri", default="")
    args = ap.parse_args()
    if args.select_speakers:
        select_speakers([n.strip() for n in args.select_speakers.split(",") if n.strip()])
        return
    REPORT.mkdir(parents=True, exist_ok=True)
    opts = json.loads(Path("/data/options.json").read_text())
    probe = Probe(args.check, args.queue_uri, args.context, args.offset_uri,
                  opts.get("client_id") or "", opts.get("oauth_redirect") or "")
    asyncio.run(probe.run())


if __name__ == "__main__":
    main()
