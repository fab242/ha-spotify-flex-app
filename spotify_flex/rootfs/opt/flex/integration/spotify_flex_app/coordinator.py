"""Keeps the app state: WebSocket push plus a slow poll as safety net."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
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
        self._dynamics_watch: asyncio.Task | None = None
        self._dynamics_seen_at = 0.0
        self.sleep_ends = None  # datetime (UTC) when the sleep timer pauses playback
        self.sleep_cancel = None

    async def _async_update_data(self) -> dict:
        try:
            data = await self.client.state()
            if isinstance(data.get("player"), dict):
                data["player"] = self._checked_player(data["player"])
            return data
        except FlexAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FlexError as err:
            raise UpdateFailed(str(err)) from err

    def start_push(self) -> None:
        self._ws_task = self.config_entry.async_create_background_task(
            self.hass, self.client.events(self._on_message, self._stop), f"{DOMAIN}_ws")
        self._dynamics_watch = self.config_entry.async_create_background_task(
            self.hass, self._expire_dynamics(), f"{DOMAIN}_dynamics_expiry")

    async def stop_push(self) -> None:
        if self.sleep_cancel:
            self.sleep_cancel()
            self.sleep_cancel = None
        self._stop.set()
        if self._ws_task:
            self._ws_task.cancel()
        if self._dynamics_watch:
            self._dynamics_watch.cancel()

    def _checked_player(self, player: dict) -> dict:
        """Zeitstempel nur aus dieser App und höchstens 1 s alt akzeptieren."""
        out = dict(player)
        track = out.get("track")
        if not isinstance(track, dict):
            return out
        track = dict(track)
        dyn = track.get("dynamics")
        uri = track.get("uri") or ""
        expected = uri.rpartition(":")[2] if uri.startswith("spotify:track:") else None
        ts = (dyn or {}).get("sampled_at_ms") if isinstance(dyn, dict) else None
        if (isinstance(dyn, dict) and dyn.get("valid") is True and
                expected is not None and dyn.get("track_id") == expected and
                out.get("playing") and type(ts) in (int, float) and
                -500 <= time.time() * 1000 - ts <= 1000):
            self._dynamics_seen_at = time.monotonic()
        elif isinstance(dyn, dict):
            track["dynamics"] = {"track_id": expected, "valid": False}
        out["track"] = track
        return out

    async def _expire_dynamics(self) -> None:
        """WebSocket-Abbruch darf keinen alten Basswert in HA festhalten."""
        try:
            while not self._stop.is_set():
                await asyncio.sleep(0.25)
                self._invalidate_dynamics_if_stale()
        except asyncio.CancelledError:
            pass

    def _invalidate_dynamics_if_stale(self) -> None:
        if not self.data or not self._dynamics_seen_at or (
                time.monotonic() - self._dynamics_seen_at <= 1.0):
            return
        player = self.player
        track = player.get("track") or {}
        dyn = track.get("dynamics") or {}
        self._dynamics_seen_at = 0.0
        if dyn.get("valid") is not True:
            return
        new_track = dict(track, dynamics={"track_id": dyn.get("track_id"), "valid": False})
        self.async_set_updated_data(dict(self.data, player=dict(player, track=new_track)))

    async def _on_message(self, msg: dict) -> None:
        if not self.data:
            return
        kind, payload = msg.get("type"), msg.get("data")
        if kind == "status" and isinstance(payload, dict):
            self.async_set_updated_data(dict(self.data, player=self._checked_player(payload)))
        elif kind == "dynamics" and isinstance(payload, dict):
            player = self.player
            track = player.get("track") or {}
            uri = track.get("uri") or ""
            if uri.startswith("spotify:track:") and payload.get("track_id") == uri.rpartition(":")[2]:
                self.async_set_updated_data(dict(self.data, player=self._checked_player(
                    dict(player, track=dict(track, dynamics=payload)))))
        elif kind == "speakers" and isinstance(payload, dict):
            new = dict(self.data)
            for key in ("speakers", "groups", "active_group"):
                if key in payload:
                    new[key] = payload[key]
            self.async_set_updated_data(new)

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
