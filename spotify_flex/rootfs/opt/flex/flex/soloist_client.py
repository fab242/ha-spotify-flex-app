"""Spotify Soloist (WebSocket, 127.0.0.1:8771) mit dem bisherigen Statusformat der App.

Die App kennt Status und Ereignisse seit jeher im Format des früheren Empfängers. Dieser Adapter
übersetzt Soloist-Zustände (`playback_state` und Einzelereignisse) in genau dieses Format, damit
Server, Lyrics und HA-Integration unverändert weiterlaufen.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any, Awaitable, Callable

import aiohttp

from .api import SpotifyClient, SpotifyError, valid_uri
from .const import SOLOIST_WS
from .receiver import OwnTone

_LOGGER = logging.getLogger("flex.soloist_client")

COMMAND_TIMEOUT = 5.0     # Sekunden auf command_result oder error
VOLUME_QUIET = 5.0        # Sekunden nach Verbinden, auth_state und eigenem activate: Soloists -i 100 nicht übernehmen
VOLUME_REFRESH = 5.0      # Sekunden, nach denen die OwnTone-Lautstärke für die Anzeige neu gelesen wird
ECHO_WINDOW = 2.0         # Sekunden, in denen ein volume_changed als Echo des eigenen Aufrufs gilt
SEEK_TOLERANCE_MS = 1500  # Abweichung zur Vorhersage, ab der position_sync als Sprung gilt
ACTIVATE_WAIT = 10.0      # so lange auf das Gerät in der Web-API-Geräteliste warten
ACTIVATE_POLL = 1.0
NOT_CONNECTED = "Spotify (Soloist) ist nicht verbunden – läuft der Empfänger?"
LIBRARY_LOGIN_NEEDED = ("Zum Starten mit Playlist, Album oder Startposition ist die Anmeldung der Bibliothek "
                        "nötig (Einstellungen → Konten → Mit Spotify anmelden).")


def _dig(obj: Any, *keys: str) -> Any:
    """Verschachtelte Schlüssel lesen; fehlt etwas oder passt der Typ nicht, kommt None."""
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _number(value: Any) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _name(entity: Any) -> str | None:
    name = _dig(entity, "decorations", "identity", "name")
    return name if isinstance(name, str) and name else None


_SIZE_WORDS = {"thumbnail": 0, "small": 1, "default": 2, "medium": 2, "large": 3, "xlarge": 4}


def _size_rank(image: dict) -> float:
    size = image.get("size")
    if _number(size) is not None:
        return size
    if isinstance(size, dict):
        w, h = _number(size.get("width")), _number(size.get("height"))
        return (w or 0) * (h or 0) if (w or h) else -1
    if isinstance(size, str):
        return _SIZE_WORDS.get(size.lower(), -1)
    return _number(image.get("width")) or -1


def _cover(item: Any) -> str | None:
    images = _dig(item, "decorations", "visual_identity", "cover")
    candidates = [i for i in images if isinstance(i, dict) and isinstance(i.get("url"), str)] \
        if isinstance(images, list) else []
    if not candidates:
        return None
    return max(candidates, key=_size_rank)["url"]  # bei Gleichstand das erste


def _effective_position(state: Any) -> dict | None:
    """position-Block mit der Geschwindigkeit, die wirklich gilt (Pause, Leerlauf, Puffern = 0)."""
    pos = _dig(state, "position")
    if not isinstance(pos, dict) or _number(pos.get("position_ms")) is None or _number(pos.get("timestamp_ms")) is None:
        return None
    speed = _number(pos.get("speed")) or 0.0
    if state.get("status") in ("paused", "idle", "buffering") or state.get("is_active") is False:
        speed = 0.0
    return {"position_ms": pos["position_ms"], "timestamp_ms": pos["timestamp_ms"], "speed": float(speed)}


def _predict(position: dict | None, at_ms: float) -> float | None:
    if not position:
        return None
    return position["position_ms"] + (at_ms - position["timestamp_ms"]) * position["speed"]


def map_status(state: dict | None, device_name: str, volume: int | None, now_ms: float | None = None) -> dict | None:
    """Soloist-`playback_state` in den bisherigen Statusaufbau übersetzen (None ohne Zustand)."""
    if not isinstance(state, dict) or not state:
        return None
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    status = state.get("status")
    stopped = status == "idle" or state.get("is_active") is False
    item = state.get("item")
    track = None
    if isinstance(item, dict) and item.get("uri"):
        duration = _number(_dig(item, "decorations", "playback", "duration_ms"))
        position = _predict(_effective_position(state), now_ms)
        if position is not None:
            position = max(0, position)
            if duration:
                position = min(position, duration)
            position = int(position)
        creators = _dig(item, "decorations", "creators")
        artists = [n for n in (_name(_dig(c, "entity")) for c in creators) if n] if isinstance(creators, list) else []
        track = {
            "uri": item["uri"],
            "name": _name(item),
            "artist_names": artists,
            "album_name": _name(_dig(item, "decorations", "parent", "entity")),
            "album_cover_url": _cover(item),
            "position": position,
            "duration": int(duration) if duration else None,
        }
    options = state.get("options") if isinstance(state.get("options"), dict) else {}
    vol = volume if volume is not None else _number(state.get("volume"))
    return {
        "track": track,
        "paused": status == "paused",
        "stopped": stopped,
        "buffering": status == "buffering",
        "volume": int(vol) if vol is not None else None,
        "volume_steps": 100,
        "shuffle_context": bool(options.get("shuffle")),
        "repeat_context": options.get("repeat") == "context",
        "repeat_track": options.get("repeat") == "track",
        "context_uri": _dig(state, "context", "uri"),
        "device_id": None,
        "device_name": device_name,
        "username": None,
    }


def _status_kind(status: Any, is_active: Any = True) -> str | None:
    if is_active is False:
        return "stopped"
    return {"playing": "playing", "paused": "paused", "idle": "stopped", "buffering": "will_play"}.get(status)


def event_kinds(event: Any, previous: dict | None = None) -> list[str]:
    """Soloist-Ereignis in die bisherigen Ereignisnamen übersetzen.

    `previous` ist der Zustand vor dem Ereignis; nur damit lässt sich ein Sprung (`seek`) erkennen.
    """
    if not isinstance(event, dict):
        return []
    kind = event.get("type")
    if kind == "track_changed":
        return ["metadata"]
    if kind == "playback_changed":
        mapped = _status_kind(event.get("status"))
        return [mapped] if mapped else []
    if kind == "playback_state":
        out = []
        uri = _dig(event, "item", "uri")
        if uri and uri != _dig(previous, "item", "uri"):
            out.append("metadata")
        mapped = _status_kind(event.get("status"), event.get("is_active"))
        if isinstance(previous, dict) and previous \
                and mapped == _status_kind(previous.get("status"), previous.get("is_active")):
            mapped = None   # unveränderter Status (stilles get_state): nicht erneut melden
        return out + ([mapped] if mapped else [])
    if kind == "position_sync":
        new = _dig(event, "position")
        if not isinstance(new, dict) or _number(new.get("position_ms")) is None \
                or _number(new.get("timestamp_ms")) is None:
            return []
        predicted = _predict(_effective_position(previous), new["timestamp_ms"])
        if predicted is None:
            return []
        return ["seek"] if abs(new["position_ms"] - predicted) > SEEK_TOLERANCE_MS else []
    if kind == "volume_changed":
        return ["volume"]
    if kind == "options_changed":
        return ["shuffle_context", "repeat_context"]
    if kind == "device_changed":
        return ["active" if event.get("is_active") else "inactive"]
    if kind == "auth_state":
        return ["active" if event.get("logged_in") and event.get("is_active") else "inactive"]
    return []


FRAME_LOG = 20          # so viele Soloist-Nachrichten hält die Diagnoseansicht vor
FRAME_MAX_BYTES = 16000  # größere Nachrichten werden nur mit ihren Schlüsseln gezeigt


class SoloistClient:
    """Soloist über WebSocket steuern und beobachten (Ersatz für den früheren Empfänger-Client)."""

    def __init__(self, session: aiohttp.ClientSession, owntone: OwnTone,
                 api: Callable[[], SpotifyClient | None], device_name: Callable[[], str],
                 ws_url: str = SOLOIST_WS, *, now: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 reconnect_delay: float = 2.0, command_timeout: float = COMMAND_TIMEOUT,
                 activate_wait: float = ACTIVATE_WAIT, activate_poll: float = ACTIVATE_POLL) -> None:
        self._s = session
        self._owntone = owntone
        self._api = api
        self._device_name = device_name
        self._url = ws_url
        self._now = now
        self._sleep = sleep
        self._reconnect_delay = reconnect_delay
        self._command_timeout = command_timeout
        self._activate_wait = activate_wait
        self._activate_poll = activate_poll
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._lock: asyncio.Lock | None = None
        self._pending: tuple[str, asyncio.Future] | None = None
        self._state: dict | None = None
        self._auth: dict | None = None
        self._volume: int | None = None
        self._own_volume_at = float("-inf")
        self._frames: deque[dict] = deque(maxlen=FRAME_LOG)
        self._volume_read_at = float("-inf")   # wann _volume zuletzt aus OwnTone gelesen oder gesetzt wurde
        self._volume_quiet_until = float("-inf")
        self._activated = False
        self._state_asked = float("-inf")
        self._volume_asked = float("-inf")
        self._device_id: str | None = None
        self._device_id_name: str | None = None
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------ Zustand
    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    @property
    def logged_in(self) -> bool:
        return self.connected and bool(_dig(self._auth, "logged_in"))

    async def status(self) -> dict | None:
        """Zwischengespeicherter Zustand im alten Format; fehlt er, wird `get_state` angefordert."""
        if not self.connected:
            return None
        if (self._volume is None or self._now() - self._volume_read_at >= VOLUME_REFRESH) \
                and self._now() - self._volume_asked >= 3.0:
            self._volume_asked = self._now()
            started = self._now()
            try:  # die Anzeige folgt der OwnTone-Gesamtlautstärke (auch bei Änderungen hinter dem Rücken), nie Soloists eigener
                vol = _number((await self._owntone.player()).get("volume"))
                if vol is not None and self._volume_read_at <= started:   # kein eigener Aufruf währenddessen
                    self._volume = max(0, min(100, int(vol)))
                    self._volume_read_at = self._now()
            except SpotifyError:
                pass
        if self._state is None:
            # Nicht warten: status() läuft auch im Ereignis-Handler, der die Antwort erst liefert.
            if self.logged_in and self._now() - self._state_asked >= 3.0:
                self._state_asked = self._now()
                await self._send_quiet("get_state")
            return None
        out = map_status(self._state, self._device_name(), self._volume, self._now() * 1000)
        if out is not None:
            out["volume"] = self._volume  # nie Soloists interne Lautstärke
            out["device_id"] = self._device_id if self._device_id_name == self._device_name() else None
        return out

    async def device_id(self) -> str | None:
        """Web-API-Kennung dieses Geräts (nach Name gesucht, zwischengespeichert); None wenn nicht auffindbar."""
        name = self._device_name()
        if self._device_id and self._device_id_name == name:
            return self._device_id
        api = self._api()
        if api is None:
            return None
        try:
            devices = await api.devices()
        except SpotifyError:
            return None
        device = self._match_device(devices, name)
        if not device:
            return None
        self._device_id, self._device_id_name = device["id"], name
        return self._device_id

    @staticmethod
    def _match_device(devices: list[dict], name: str) -> dict | None:
        return next((d for d in devices if d.get("name") == name), None) \
            or next((d for d in devices if str(d.get("name", "")).casefold() == name.casefold()), None)

    def last_position(self) -> tuple[str | None, int, int, float] | None:
        """(uri, position_ms, timestamp_ms, speed) wie gemeldet; speed ist 0 bei Pause/Leerlauf."""
        pos = _effective_position(self._state)
        if not pos:
            return None
        return (_dig(self._state, "item", "uri"), int(pos["position_ms"]), int(pos["timestamp_ms"]), pos["speed"])

    # ------------------------------------------------------------ Befehle
    async def _send_quiet(self, name: str) -> None:
        try:
            if self._ws is not None:
                await self._ws.send_json({"type": "command", "command": name})
        except (ConnectionError, RuntimeError, aiohttp.ClientError):
            pass

    async def _command(self, name: str, **fields: Any) -> None:
        ws, lock = self._ws, self._lock
        if ws is None or ws.closed or lock is None:
            raise SpotifyError(NOT_CONNECTED)
        async with lock:
            fut = asyncio.get_running_loop().create_future()
            self._pending = (name, fut)
            try:
                await ws.send_json({"type": "command", "command": name, **fields})
                await asyncio.wait_for(fut, self._command_timeout)
            except asyncio.TimeoutError:
                raise SpotifyError(f"Spotify (Soloist) antwortet nicht auf „{name}“ – bitte erneut versuchen.") from None
            except (ConnectionError, RuntimeError, aiohttp.ClientError) as err:
                raise SpotifyError("Die Verbindung zu Spotify (Soloist) ist unterbrochen.") from err
            finally:
                self._pending = None

    async def activate(self) -> None:
        self._volume_quiet_until = self._now() + VOLUME_QUIET   # Soloist meldet danach gern seine eigene 100
        await self._command("activate")

    async def play(self, uri: str, skip_to_uri: str | None = None, position: int | None = None) -> None:
        uri = valid_uri(uri)
        skip = valid_uri(skip_to_uri) if skip_to_uri else None
        position_ms = max(0, int(position)) or None if position else None
        kind = uri.split(":")[1]
        if skip is None and position_ms is None and kind in ("track", "episode"):
            await self._command("play", uri=uri)
            return
        api = self._api()
        if api is None:
            raise SpotifyError(LIBRARY_LOGIN_NEEDED, 409)
        device = await self._find_device(api)
        if skip or kind not in ("track", "episode"):
            await api.play(device_id=device["id"], context_uri=uri, offset_uri=skip, position_ms=position_ms)
        else:
            await api.play(device_id=device["id"], uris=[uri], position_ms=position_ms)

    async def _find_device(self, api: SpotifyClient) -> dict:
        """Das Soloist-Gerät in der Web-API-Geräteliste suchen; fehlt es, erst aktivieren und warten."""
        name = self._device_name()

        def match(devices: list[dict]) -> dict | None:
            return self._match_device(devices, name)

        device = match(await api.devices())
        if device:
            self._device_id, self._device_id_name = device["id"], name
            return device
        await self.activate()
        waited = 0.0
        while waited < self._activate_wait:
            await self._sleep(self._activate_poll)
            waited += self._activate_poll
            device = match(await api.devices())
            if device:
                self._device_id, self._device_id_name = device["id"], name
                return device
        raise SpotifyError(f"Der Empfänger „{name}“ ist bei Spotify nicht aktiv – bitte in der Spotify-App "
                           "einmal auswählen und erneut versuchen.", 409)

    async def resume(self) -> None:
        await self._command("play")  # Phase 0: Fortsetzen ist `play` ohne uri

    async def pause(self) -> None:
        await self._command("pause")

    async def playpause(self) -> None:
        running = _dig(self._state, "status") in ("playing", "buffering") and self._state.get("is_active") is not False
        await (self.pause() if running else self.resume())

    async def next(self) -> None:
        await self._command("skip_next")

    async def prev(self) -> None:
        await self._command("skip_prev")

    async def seek(self, position_ms: int) -> None:
        await self._command("seek", position_ms=max(0, int(position_ms)))

    async def volume(self, percent: int) -> None:
        """Gesamtlautstärke von OwnTone setzen (Soloists eigene Lautstärke wirkt nicht hörbar)."""
        percent = max(0, min(100, int(percent)))
        self._own_volume_at = self._now()  # vor dem Aufruf: das Echo darf nicht zurückgespiegelt werden
        await self._owntone.master_volume(percent)
        self._volume = percent  # erst nach erfolgreichem Aufruf
        self._volume_read_at = self._now()

    async def shuffle(self, on: bool) -> None:
        await self._command("set_shuffle", enabled=bool(on))

    async def repeat(self, mode: str) -> None:
        await self._command("set_repeat_track", enabled=mode == "track")
        await self._command("set_repeat_context", enabled=mode in ("context", "all"))

    async def add_to_queue(self, uri: str) -> None:
        await self._command("add_to_queue", uri=valid_uri(uri))

    # ------------------------------------------------------------ Ereignisse
    def _apply(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "auth_state":
            self._auth = {"logged_in": bool(msg.get("logged_in")), "is_active": bool(msg.get("is_active")),
                          "device_name": msg.get("device_name")}
            if not msg.get("logged_in"):
                self._state = None
            elif self._state is not None:
                self._state["is_active"] = bool(msg.get("is_active"))
        elif kind == "playback_state":
            self._state = {k: v for k, v in msg.items() if k != "type"}
        elif self._state is not None:
            if kind == "track_changed":
                self._state["item"] = msg.get("item")
            elif kind == "playback_changed":
                self._rebase_position(msg.get("status"))
                self._state["status"] = msg.get("status")
            elif kind == "volume_changed":
                self._state["volume"] = msg.get("volume")
            elif kind == "options_changed":
                self._state["options"] = msg.get("options")
            elif kind == "position_sync":
                self._state["position"] = msg.get("position")
            elif kind == "context_changed":
                self._state["context"] = msg.get("context")
            elif kind == "device_changed":
                self._state["is_active"] = bool(msg.get("is_active"))

    def _rebase_position(self, status: Any) -> None:
        """Position vorläufig auf jetzt umrechnen und die Geschwindigkeit aus dem Status setzen, bis die
        nächste Positionsmeldung kommt (Soloist sendet beim Fortsetzen nicht immer eine)."""
        if status not in ("playing", "paused"):
            return
        now_ms = self._now() * 1000
        at_now = _predict(_effective_position(self._state), now_ms)
        if at_now is None:
            return
        self._state["position"] = {"position_ms": at_now, "timestamp_ms": now_ms,
                                   "speed": 1.0 if status == "playing" else 0.0}

    async def _mirror_volume(self, value: Any) -> None:
        """Lautstärke aus der Spotify-App auf OwnTone übertragen (außer Echo eines eigenen Aufrufs)."""
        if _number(value) is None:
            return
        percent = max(0, min(100, int(value)))
        if self._now() - self._own_volume_at < ECHO_WINDOW:
            return
        if self._now() < self._volume_quiet_until:
            return   # kurz nach Verbinden/Koppeln/activate: Soloists Startlautstärke, keine Eingabe des Nutzers
        if _dig(self._state, "is_active") is False or (self._state is None and _dig(self._auth, "is_active") is False):
            return   # inaktives Gerät: die Lautstärke gehört nicht zu dieser Wiedergabe
        try:
            await self._owntone.master_volume(percent)
            self._volume = percent
            self._volume_read_at = self._now()
        except SpotifyError as err:
            _LOGGER.warning("Lautstärke aus Spotify nicht an OwnTone übertragbar: %s", err)

    async def _auto_activate(self) -> None:
        try:
            await self.activate()
        except SpotifyError as err:
            _LOGGER.warning("Soloist-Gerät konnte nicht aktiviert werden: %s", err)

    def _remember(self, msg: dict) -> None:
        """Rohe Soloist-Nachricht für die Diagnose merken (enthält weder Schlüssel noch Token)."""
        try:
            size = len(json.dumps(msg))
        except (TypeError, ValueError):
            size = FRAME_MAX_BYTES + 1
        if size > FRAME_MAX_BYTES:
            msg = {"type": msg.get("type"), "truncated": True, "bytes": size, "keys": sorted(msg)}
        self._frames.append({"at": self._now(), "msg": msg})

    def recent_frames(self) -> list[dict]:
        """Die letzten Soloist-Nachrichten, älteste zuerst."""
        return list(self._frames)

    async def _dispatch(self, msg: dict, on_event: Callable[[dict], Awaitable[None]]) -> None:
        kind = msg.get("type")
        if kind == "command_result":
            if self._pending and self._pending[0] == msg.get("command") and not self._pending[1].done():
                self._pending[1].set_result(None)
            return
        if kind == "error":
            text = str(msg.get("message") or "Unbekannter Soloist-Fehler")
            if self._pending and not self._pending[1].done():
                self._pending[1].set_exception(SpotifyError(text))
            else:
                _LOGGER.warning("Soloist-Fehler ohne laufenden Befehl: %s", text)
            return
        kinds = event_kinds(msg, self._state)
        if kind == "auth_state":
            self._volume_quiet_until = self._now() + VOLUME_QUIET
        self._apply(msg)
        if kind == "playback_changed" and msg.get("status") in ("playing", "paused") \
                and self._now() - self._state_asked >= 3.0:
            self._state_asked = self._now()
            await self._send_quiet("get_state")
        if kind == "volume_changed":
            await self._mirror_volume(msg.get("volume"))
        elif kind == "device_changed" and msg.get("is_active") and self._state is None:
            await self._send_quiet("get_state")
        elif kind == "auth_state" and msg.get("logged_in") and not msg.get("is_active") and not self._activated:
            # Nach jedem (Neu-)Start ist das Gerät inaktiv und fehlt in der Web-API-Geräteliste.
            self._activated = True
            kinds = [k for k in kinds if k != "inactive"]  # gleich folgt "active"
            task = asyncio.create_task(self._auto_activate())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        for name in kinds:
            await on_event({"type": name, "data": {}})

    def _drop_connection(self) -> None:
        if self._pending and not self._pending[1].done():
            self._pending[1].set_exception(SpotifyError("Die Verbindung zu Spotify (Soloist) ist unterbrochen."))
        for task in list(self._tasks):
            task.cancel()
        self._ws, self._lock, self._pending = None, None, None
        self._state, self._auth = None, None
        self._volume, self._device_id, self._device_id_name = None, None, None

    async def events(self, on_event: Callable[[dict], Awaitable[None]], stop: asyncio.Event) -> None:
        """Dem WebSocket folgen; bei Verbindungsverlust mit Wartezeit neu verbinden, bis `stop` gesetzt ist."""
        delay = self._reconnect_delay
        while not stop.is_set():
            try:
                async with self._s.ws_connect(self._url, heartbeat=30) as ws:
                    delay = self._reconnect_delay
                    self._ws, self._lock, self._pending = ws, asyncio.Lock(), None
                    self._state, self._auth, self._activated = None, None, False
                    self._volume_quiet_until = self._now() + VOLUME_QUIET
                    await on_event({"type": "receiver_connected", "data": {}})
                    async for raw in ws:
                        if raw.type == aiohttp.WSMsgType.TEXT:
                            try:
                                msg = raw.json()
                            except ValueError:
                                continue
                            if not isinstance(msg, dict):
                                continue
                            self._remember(msg)
                            try:
                                await self._dispatch(msg, on_event)
                            except Exception:  # noqa: BLE001 - ein fehlerhaftes Ereignis beendet die Verbindung nicht
                                _LOGGER.warning("Soloist-Ereignis nicht verarbeitbar", exc_info=True)
                        elif raw.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass
            finally:
                self._drop_connection()
            if stop.is_set():
                return
            await asyncio.sleep(delay)
            delay = min(30.0, delay * 2)
