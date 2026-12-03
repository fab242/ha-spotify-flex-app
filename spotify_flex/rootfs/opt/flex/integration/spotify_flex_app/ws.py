"""HA-WebSocket commands for the player card: clock sync and the app's clock anchors.

- ``spotify_flex_app/ping`` -> result ``{"server_ms": <int>}`` (HA wall clock, for the card's clock offset).
- ``spotify_flex_app/subscribe`` (optional ``"dynamics": true``) -> result, then at once an event
  ``{"anchor": <Anchor.as_dict() or None>, "track_uri": <str or None>}`` and one such event per new anchor.
  With ``dynamics: true`` additionally events ``{"dynamics": {...}}``; while at least one such
  subscription exists the integration asks the app for live dynamics (``POST /api/dynamics``).

``heard_ms`` in the anchor already contains the user's sync offset (app option); the card must not add one.
"""
from __future__ import annotations

import time
from typing import Any

try:
    import probatio as vol
except ImportError:  # HA < 2026.x
    import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN


@callback
def async_setup_ws(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_ping)
    websocket_api.async_register_command(hass, ws_subscribe)


def _coordinator(hass: HomeAssistant):
    # Bekannte Grenze: ein Abo bleibt am Coordinator, der beim Abonnieren geladen war. Nach einem Neuladen
    # des Eintrags kommen dort keine Anker mehr; die Karte muss dann neu abonnieren (B3.3).
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


def _anchor_event(coordinator, anchor: dict | None) -> dict[str, Any]:
    track_uri = anchor.get("track_uri") if anchor else (coordinator.player.get("track") or {}).get("uri")
    return {"anchor": anchor, "track_uri": track_uri}


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/ping"})
@callback
def ws_ping(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    connection.send_result(msg["id"], {"server_ms": int(time.time() * 1000)})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/subscribe",
    vol.Optional("dynamics", default=False): bool,
})
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_loaded", "Spotify Flex ist nicht eingerichtet.")
        return
    msg_id = msg["id"]

    @callback
    def on_anchor(anchor: dict) -> None:
        connection.send_message(websocket_api.event_message(msg_id, _anchor_event(coordinator, anchor)))

    @callback
    def on_dynamics(frame: dict) -> None:
        connection.send_message(websocket_api.event_message(msg_id, {"dynamics": frame}))

    unsubs = [coordinator.subscribe_anchor(on_anchor)]
    if msg["dynamics"]:
        unsubs.append(coordinator.subscribe_dynamics(on_dynamics))

    @callback
    def unsub() -> None:
        for fn in unsubs:
            fn()

    connection.subscriptions[msg_id] = unsub
    connection.send_result(msg_id)
    connection.send_message(websocket_api.event_message(msg_id, _anchor_event(coordinator, coordinator.anchor)))
