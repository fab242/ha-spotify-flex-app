"""Spotify Soloist (WebSocket, 127.0.0.1:8771) mit dem bisherigen Statusformat der App.

Die App kennt Status und Ereignisse seit jeher im Format des früheren Empfängers. Dieser Adapter
übersetzt Soloist-Zustände (`playback_state` und Einzelereignisse) in genau dieses Format, damit
Server, Lyrics und HA-Integration unverändert weiterlaufen.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from .api import SpotifyClient, SpotifyError, valid_uri
from .const import SOLOIST_WS, VOLUME_FILE
from .receiver import OwnTone

_LOGGER = logging.getLogger("flex.soloist_client")

COMMAND_TIMEOUT = 5.0     # Sekunden auf command_result oder error
VOLUME_QUIET = 5.0        # Sekunden nach Verbinden, auth_state und eigenem activate: Soloists Startlautstärke nicht übernehmen
START_QUIET = 3.0         # Sekunden nach Wiedergabestart: Spotify schickt die in der App gemerkte Lautstärke (b9)
VOLUME_REFRESH = 5.0      # Sekunden, nach denen die OwnTone-Lautstärke für die Anzeige neu gelesen wird
ECHO_WINDOW = 2.0         # Sekunden, in denen ein volume_changed mit gesendetem Wert als Echo des eigenen set_volume gilt
ECHO_TOLERANCE = 1        # Prozentpunkte Rundungsabweichung, die beim Echo noch als gleicher Wert zählen
VOLUME_SYNC_SLACK = 2     # mehr Abweichung zwischen Soloist und OwnTone (Punkte) gilt als „nicht abgeglichen“
RESYNC_DELAY = 1.5        # Sekunden Ruhe nach der letzten Spotify-Meldung, bevor Soloist nachgezogen wird
STALE_WINDOW = 3.0        # Sekunden nach eigenem Nachziehen, in denen die Spotify-App noch den alten Reglerstand melden kann
DRAG_STEP = 5             # so viele Punkte darf ein Schritt aus dem laufenden Ziehen höchstens betragen
DRAG_WINDOW = 2.0         # Spielraum (s) für das Alter der letzten Eingabe über Nachzieh-Wartezeit und Fenster hinaus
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


def read_saved_volume(path: str | Path | None) -> int | None:
    """Gespeicherte Lautstärke lesen; fehlt die Datei oder ist der Inhalt keine Zahl 0–100, kommt None."""
    if path is None:
        return None
    try:
        text = Path(path).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not text.isdigit() or len(text) > 3 or int(text) > 100:
        return None
    return int(text)


def write_saved_volume(path: str | Path, percent: int) -> None:
    """Lautstärke atomar speichern (temporäre Datei, dann umbenennen); OSError geht an den Aufrufer."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(f"{max(0, min(100, int(percent)))}\n", encoding="ascii")
    os.replace(tmp, path)


FRAME_LOG = 20          # so viele Soloist-Nachrichten hält die Diagnoseansicht vor
FRAME_MAX_BYTES = 16000  # größere Nachrichten werden nur mit ihren Schlüsseln gezeigt


class SoloistClient:
    """Soloist über WebSocket steuern und beobachten (Ersatz für den früheren Empfänger-Client)."""

    def __init__(self, session: aiohttp.ClientSession, owntone: OwnTone,
                 api: Callable[[], SpotifyClient | None], device_name: Callable[[], str],
                 ws_url: str = SOLOIST_WS, *, now: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 reconnect_delay: float = 2.0, command_timeout: float = COMMAND_TIMEOUT,
                 activate_wait: float = ACTIVATE_WAIT, activate_poll: float = ACTIVATE_POLL,
                 volume_file: str | Path | None = VOLUME_FILE, resync_delay: float = RESYNC_DELAY) -> None:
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
        self._volume_file = volume_file             # None: nichts speichern (Tests)
        self._saved_volume = read_saved_volume(volume_file)
        self._resync_delay = resync_delay
        self._soloist_volume: int | None = None     # zuletzt von Soloist gemeldet oder per set_volume gesendet
        self._sent_volumes: dict[int, float] = {}   # per set_volume gesendeter Wert -> Zeitpunkt (Echo-Erkennung)
        self._soloist_report_at = float("-inf")     # letzte volume_changed-Meldung aus der Spotify-App
        self._user_volume: int | None = None        # letzte übernommene Eingabe aus der Spotify-App
        self._resync_sent_at = float("-inf")        # wann Soloist zuletzt nach Ziehen in der App nachgezogen wurde
        self._sync_drag = False                     # vorgemerkter Wert stammt aus dem Ziehen in der App
        self._user_at = float("-inf")               # wann _user_volume übernommen wurde
        self._sync_target: int | None = None        # an Soloist zu sendender Wert (der jüngste gewinnt)
        self._sync_wait = False                     # erst senden, wenn die Spotify-Meldungen ruhen
        self._sync_task: asyncio.Task | None = None
        self._frames: deque[dict] = deque(maxlen=FRAME_LOG)
        self._volume_read_at = float("-inf")   # wann _volume zuletzt aus OwnTone gelesen oder gesetzt wurde
        self._volume_quiet_until = float("-inf")
        self._start_quiet_until = float("-inf")     # Teil des Ruhefensters nach einem Wiedergabestart
        self._start_pending = False                 # Start begann mit buffering, playing steht noch aus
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
            # die Anzeige folgt der OwnTone-Gesamtlautstärke (auch bei Änderungen hinter dem Rücken), nie Soloists eigener
            await self._read_owntone_volume()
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
        self._volume_quiet_until = self._now() + VOLUME_QUIET   # Soloist meldet danach gern seine Startlautstärke
        await self._command("activate")
        self._sync_soloist_after_active()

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
        await self._owntone.master_volume(percent)
        self._set_known_volume(percent)  # erst nach erfolgreichem Aufruf
        self._queue_soloist_volume(percent)  # Regler in der Spotify-App nachziehen (best effort, im Hintergrund)

    # ------------------------------------------------------------ Lautstärke-Abgleich
    def _set_known_volume(self, percent: int) -> None:
        """Bekannte OwnTone-Lautstärke merken und für den nächsten Soloist-Start speichern."""
        self._volume = percent
        self._volume_read_at = self._now()
        if self._volume_file is None or percent == self._saved_volume:
            return
        try:
            write_saved_volume(self._volume_file, percent)
            self._saved_volume = percent
        except OSError as err:
            _LOGGER.debug("Lautstärke nicht speicherbar (%s): %s", self._volume_file, err)

    async def _read_owntone_volume(self) -> int | None:
        """OwnTone-Gesamtlautstärke frisch lesen; ein währenddessen gesetzter Wert hat Vorrang."""
        started = self._now()
        try:
            vol = _number((await self._owntone.player()).get("volume"))
        except SpotifyError:
            return self._volume
        if vol is not None and self._volume_read_at <= started:   # kein eigener Aufruf währenddessen
            self._set_known_volume(max(0, min(100, int(vol))))
        return self._volume

    def _is_echo(self, percent: int) -> bool:
        """Meldet Soloist gerade einen Wert, den wir selbst per set_volume gesendet haben?"""
        now = self._now()
        self._sent_volumes = {v: t for v, t in self._sent_volumes.items() if now - t < ECHO_WINDOW}
        return any(abs(v - percent) <= ECHO_TOLERANCE for v in self._sent_volumes)

    def _queue_soloist_volume(self, percent: int, *, wait: bool = False, drag: bool | None = None) -> None:
        """set_volume an Soloist vormerken; ein Hintergrund-Task sendet den jüngsten Wert.

        Nie im Ereignis-Handler auf command_result warten (der liefert die Antwort erst). `wait`: erst
        senden, wenn die Spotify-App seit RESYNC_DELAY nichts mehr gemeldet hat (nicht mitten im Ziehen).
        """
        if not self.connected:
            return
        self._sync_target = percent
        self._sync_wait = self._sync_wait or wait
        # Nur ein Nachziehen aus dem Ziehen in der Spotify-App erlaubt die Bezugsregel in _mirror_volume;
        # kommt die Lautstärke von woanders (HA, Karte, Aktivwerden), ist die letzte Eingabe überholt.
        self._sync_drag = wait if drag is None else drag
        if not self._sync_drag:
            self._user_volume = None
        if self._sync_task is None or self._sync_task.done():
            self._sync_task = asyncio.create_task(self._sync_worker())
            self._tasks.add(self._sync_task)
            self._sync_task.add_done_callback(self._tasks.discard)

    async def _sync_worker(self) -> None:
        while self._sync_target is not None:
            if self._sync_wait:
                quiet = self._now() - self._soloist_report_at
                if quiet < self._resync_delay:
                    await self._sleep(self._resync_delay - quiet)
                    continue
            percent, self._sync_target, self._sync_wait = self._sync_target, None, False
            # vor dem Senden merken: Echo oder Nutzereingabe können vor command_result eintreffen
            self._sent_volumes[percent] = self._now()
            self._resync_sent_at = self._now() if self._sync_drag else float("-inf")
            before, self._soloist_volume = self._soloist_volume, percent
            try:
                await self._command("set_volume", volume=percent)
            except SpotifyError as err:
                _LOGGER.debug("set_volume %s an Soloist fehlgeschlagen: %s", percent, err)
                self._sent_volumes.pop(percent, None)
                if self._soloist_volume == percent:   # nichts Neueres gemeldet: alter Stand gilt weiter
                    self._soloist_volume = before

    def _sync_soloist_after_active(self) -> None:
        """Nach dem Aktivwerden Soloist einmal auf die echte (OwnTone-)Lautstärke stellen."""
        if not self.connected:
            return

        async def run() -> None:
            fresh = self._volume is not None and self._now() - self._volume_read_at < VOLUME_REFRESH
            percent = self._volume if fresh else await self._read_owntone_volume()
            # activate und das folgende device_changed: denselben Wert nur einmal senden
            if percent is not None and percent != self._sync_target and not self._is_echo(percent):
                self._queue_soloist_volume(percent)

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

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
            if self._state.get("status") != "buffering":
                self._start_pending = False      # vollständiger Zustand ohne buffering beendet einen offenen Start
            vol = _number(msg.get("volume"))
            if vol is not None:
                vol = max(0, min(100, int(vol)))
                # kurz nach eigenem set_volume kann der Zustand noch den alten Wert tragen: dann nicht übernehmen
                if self._is_echo(vol) or not self._sent_volumes:   # _is_echo räumt Abgelaufenes zuerst ab
                    self._soloist_volume = vol
        elif self._state is not None:
            if kind == "track_changed":
                old_uri, item = _dig(self._state, "item", "uri"), msg.get("item")
                self._state["item"] = item
                if isinstance(item, dict) and item.get("uri") != old_uri:
                    # neuer Titel beginnt bei 0: nie „neuer Titel + Position des alten“ bis zur nächsten Meldung
                    old = self._state.get("position") if isinstance(self._state.get("position"), dict) else {}
                    self._state["position"] = {"position_ms": 0, "timestamp_ms": self._now() * 1000,
                                               "speed": old.get("speed", 1.0)}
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
        """Lautstärke aus der Spotify-App auf OwnTone übertragen (außer Echo eines eigenen set_volume).

        Stimmen Soloist und OwnTone nicht überein (mehr als VOLUME_SYNC_SLACK Punkte), wird nur die
        Änderung übertragen statt des absoluten Werts – sonst springt die Musik beim ersten Ziehen laut.
        """
        if _number(value) is None:
            return
        new = max(0, min(100, int(value)))
        if self._is_echo(new):
            self._soloist_volume = new
            return
        previous, self._soloist_volume = self._soloist_volume, new   # auch im Ruhefenster festhalten
        self._soloist_report_at = self._now()
        if self._now() < self._volume_quiet_until:
            # kurz nach Verbinden/Koppeln/activate: Soloists Startlautstärke, keine Eingabe des Nutzers.
            # Nach einem Wiedergabestart schickt Spotify die in der App gemerkte Lautstärke (oft 100): nicht
            # übernehmen, sondern den Regler auf die echte Lautstärke stellen, sobald Spotify Ruhe gibt.
            if self._now() < self._start_quiet_until:
                owntone = self._volume
                if owntone is None or self._now() - self._volume_read_at >= VOLUME_REFRESH:
                    owntone = await self._read_owntone_volume()
                if owntone is not None and abs(new - owntone) > VOLUME_SYNC_SLACK:
                    self._queue_soloist_volume(owntone, wait=True, drag=False)
            return
        if _dig(self._state, "is_active") is False or (self._state is None and _dig(self._auth, "is_active") is False):
            return   # inaktives Gerät: die Lautstärke gehört nicht zu dieser Wiedergabe
        last_user, last_user_at = self._user_volume, self._user_at
        self._user_volume, self._user_at = new, self._now()
        # Kurz nach eigenem Nachziehen kann die Spotify-App aus dem laufenden Ziehen noch den alten Reglerstand
        # melden: ein kleiner Schritt nahe der letzten Eingabe, weit weg vom nachgezogenen Wert. Dann ist die
        # letzte Eingabe der Bezug (nur die Differenz zählt). Fehlgriffe ergeben so höchstens kleine Änderungen.
        if last_user is not None and previous is not None \
                and self._now() - self._resync_sent_at < STALE_WINDOW \
                and self._now() - last_user_at < STALE_WINDOW + self._resync_delay + DRAG_WINDOW \
                and abs(new - last_user) <= DRAG_STEP < abs(new - previous):
            previous = last_user
        owntone = self._volume
        if owntone is None or self._now() - self._volume_read_at >= VOLUME_REFRESH:
            owntone = await self._read_owntone_volume()
        relative = previous is not None and owntone is not None and abs(previous - owntone) > VOLUME_SYNC_SLACK
        target = max(0, min(100, owntone + new - previous)) if relative else new
        try:
            await self._owntone.master_volume(target)
        except SpotifyError as err:
            _LOGGER.warning("Lautstärke aus Spotify nicht an OwnTone übertragbar: %s", err)
            return
        self._set_known_volume(target)
        if relative:
            _LOGGER.debug("Lautstärke nicht abgeglichen (Soloist %s, OwnTone %s): %s -> OwnTone %s",
                          previous, owntone, new, target)
            self._queue_soloist_volume(target, wait=True)   # Regler nachziehen, sobald das Ziehen ruht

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
        if kind == "playback_changed":
            status, before = msg.get("status"), _dig(self._state, "status")
            # Wiedergabestart (nicht Titelwechsel während des Spielens): die folgende Lautstärkemeldung ist
            # Spotifys gemerkter Wert, keine Eingabe. Startet es mit buffering, gilt das Fenster beim
            # folgenden playing erneut – Puffern kann länger dauern als das Fenster.
            starting = (status in ("buffering", "playing") and before not in ("buffering", "playing")) \
                or (status == "playing" and before == "buffering" and self._start_pending)
            self._start_pending = status == "buffering" and (starting or self._start_pending)
            if starting:
                self._start_quiet_until = self._now() + START_QUIET
                self._volume_quiet_until = max(self._volume_quiet_until, self._start_quiet_until)
        self._apply(msg)
        if kind == "playback_changed" and msg.get("status") in ("playing", "paused") \
                and self._now() - self._state_asked >= 3.0:
            self._state_asked = self._now()
            await self._send_quiet("get_state")
        if kind in ("auth_state", "device_changed") and msg.get("is_active") \
                and (kind == "device_changed" or msg.get("logged_in")):
            self._sync_soloist_after_active()   # Regler in der Spotify-App auf die echte Lautstärke stellen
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
        self._soloist_volume, self._sync_target, self._sync_wait, self._sync_task = None, None, False, None
        self._user_volume, self._soloist_report_at, self._resync_sent_at = None, float("-inf"), float("-inf")
        self._sync_drag, self._user_at = False, float("-inf")
        self._sent_volumes = {}
        self._start_pending = False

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
