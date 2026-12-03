"""Keeps the app state: WebSocket push plus a slow poll as safety net."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import FlexAuthError, FlexClient, FlexError
from .const import DOMAIN, POLL_SECONDS

_LOGGER = logging.getLogger(__name__)


class FlexCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: FlexClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN,
                         update_interval=timedelta(seconds=POLL_SECONDS))
        self.client = client
        self._stop = asyncio.Event()
        self._ws_task: asyncio.Task | None = None
        self.sleep_ends = None  # datetime (UTC) when the sleep timer pauses playback
        self.sleep_cancel = None
        # letzter Uhr-Anker der App (Anchor.as_dict(): track_uri, heard_ms, mono_ns, wall_ms, playing, seq,
        # offset_ms); heard_ms enthält den Nutzerversatz schon – hier nichts mehr addieren
        self.anchor: dict | None = None
        self._anchor_subs: list[Callable[[dict], None]] = []
        self._dynamics_subs: list[Callable[[dict], None]] = []
        self._dynamics_sent: bool | None = None       # zuletzt an die App gemeldeter Wunsch
        self._dynamics_lock = asyncio.Lock()
        self._dynamics_failing = False                # letzter Versuch gescheitert (Warnung nur einmal je Ausfall)

    async def _async_update_data(self) -> dict:
        try:
            data = await self.client.state()
        except FlexAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FlexError as err:
            raise UpdateFailed(str(err)) from err
        if self._dynamics_needs_sync():
            self._schedule_dynamics_sync()            # Selbstheilung nach gescheitertem POST /api/dynamics
        return data

    def start_push(self) -> None:
        self._ws_task = self.config_entry.async_create_background_task(
            self.hass, self.client.events(self._on_message, self._stop, self._on_connect), f"{DOMAIN}_ws")

    async def stop_push(self) -> None:
        if self.sleep_cancel:
            self.sleep_cancel()
            self.sleep_cancel = None
        self._stop.set()
        if self._ws_task:
            self._ws_task.cancel()
        self._anchor_subs.clear()
        self._dynamics_subs.clear()
        # unter dem Lock: ein noch wartendes on:true sieht danach _stop und landet nicht nach diesem off
        async with self._dynamics_lock:
            if self._dynamics_sent is not False:
                try:
                    await self.client.set_dynamics(False)
                    self._dynamics_sent = False
                except FlexError as err:
                    _LOGGER.debug("dynamics off on unload: %s", err)

    async def _on_connect(self) -> None:
        """Nach (Wieder-)Verbindung: die App startet mit Dynamik aus – aktuellen Wunsch erneut senden."""
        async with self._dynamics_lock:
            self._dynamics_sent = None
        self._schedule_dynamics_sync()

    async def _on_message(self, msg: dict) -> None:
        if not self.data:
            return
        kind, payload = msg.get("type"), msg.get("data")
        if kind == "status" and isinstance(payload, dict):
            self.async_set_updated_data(dict(self.data, player=payload))
        elif kind == "anchor" and isinstance(payload, dict):
            self.anchor = dict(payload)
            # Abonnenten: Karten (ws.py) und die Player selbst – diese schreiben ihren Zustand nur,
            # wenn der Anker die Position wirklich ändert (media_player._on_anchor)
            for cb in list(self._anchor_subs):
                cb(self.anchor)
        elif kind == "dynamics" and isinstance(payload, dict):
            # nur an Abonnenten, die Dynamik wollen; nicht als Zustandsattribut
            for cb in list(self._dynamics_subs):
                cb(payload)
        elif kind == "speakers" and isinstance(payload, dict):
            new = dict(self.data)
            for key in ("speakers", "groups", "active_group"):
                if key in payload:
                    new[key] = payload[key]
            self.async_set_updated_data(new)

    # ---- subscriptions (HA-WebSocket, see ws.py)
    @callback
    def subscribe_anchor(self, cb: Callable[[dict], None]) -> Callable[[], None]:
        self._anchor_subs.append(cb)

        @callback
        def unsub() -> None:
            if cb in self._anchor_subs:
                self._anchor_subs.remove(cb)
        return unsub

    @callback
    def subscribe_dynamics(self, cb: Callable[[dict], None]) -> Callable[[], None]:
        """Solange mindestens ein Abo Dynamik will, sendet die App sie (POST /api/dynamics on=true)."""
        self._dynamics_subs.append(cb)
        self._schedule_dynamics_sync()

        @callback
        def unsub() -> None:
            if cb in self._dynamics_subs:
                self._dynamics_subs.remove(cb)
                self._schedule_dynamics_sync()
        return unsub

    @callback
    def _schedule_dynamics_sync(self) -> None:
        if self._stop.is_set():
            return
        self.config_entry.async_create_background_task(self.hass, self._sync_dynamics(), f"{DOMAIN}_dynamics")

    def _dynamics_needs_sync(self) -> bool:
        """Wunsch weicht vom zuletzt Bestätigten ab (bei unbekanntem Stand nur, wenn jemand Dynamik will
        oder der letzte Versuch scheiterte; den Normalfall erledigt _on_connect)."""
        want = bool(self._dynamics_subs)
        if want == self._dynamics_sent:
            return False
        return want or self._dynamics_sent is not None or self._dynamics_failing

    async def _sync_dynamics(self) -> None:
        async with self._dynamics_lock:      # nacheinander, immer den aktuellen Wunsch
            if self._stop.is_set():
                return
            want = bool(self._dynamics_subs)
            if want == self._dynamics_sent:
                return
            try:
                await self.client.set_dynamics(want)
            except FlexError as err:
                if not self._dynamics_failing:
                    _LOGGER.warning("Spotify Flex: Live-Dynamik %s nicht übernommen (%s); neuer Versuch "
                                    "bei der nächsten Aktualisierung", "an" if want else "aus", err)
                self._dynamics_failing = True
                return
            self._dynamics_sent = want
            if self._dynamics_failing:
                _LOGGER.info("Spotify Flex: Live-Dynamik wieder übernommen (%s)", "an" if want else "aus")
            self._dynamics_failing = False

    # ---- commands (always followed by a fresh state)
    async def command(self, method: str, path: str, body=None) -> dict | None:
        try:
            result = await self.client.request(method, path, body)
        except FlexError as err:
            from homeassistant.exceptions import HomeAssistantError
            raise HomeAssistantError(str(err)) from err
        if isinstance(result, dict) and "speakers" in result and self.data:
            new = dict(self.data)
            for key in ("speakers", "groups", "active_group"):
                if key in result:
                    new[key] = result[key]
            if "player" in result:
                new["player"] = result["player"]
            self.async_set_updated_data(new)
        elif isinstance(result, dict) and "player" in result and self.data:
            self.async_set_updated_data(dict(self.data, player=result["player"]))
        return result

    # ---- helpers
    @property
    def speakers(self) -> list[dict]:
        return (self.data or {}).get("speakers") or []

    @property
    def groups(self) -> list[dict]:
        return (self.data or {}).get("groups") or []

    @property
    def player(self) -> dict:
        return (self.data or {}).get("player") or {}

    def selected_ids(self) -> list[str]:
        return [s["id"] for s in self.speakers if s.get("selected")]
