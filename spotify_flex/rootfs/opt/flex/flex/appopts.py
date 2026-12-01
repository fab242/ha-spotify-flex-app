"""Einstellungen von Empfänger und Feinregler auf der Konfigurationsseite (Gerätename, Versatz).

Die Werte bleiben App-Optionen von Home Assistant (einzige Quelle, auch sichtbar unter
Einstellungen -> Apps -> Spotify Flex -> Konfiguration). Speichern schreibt sie an den Supervisor;
nur ein neuer Gerätename startet Soloist neu (er liest ihn beim Start), der Versatz wirkt sofort.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path

import aiohttp

from .const import OPTIONS_FILE, SOLOIST_SERVICE, SUPERVISOR_URL

_LOGGER = logging.getLogger("flex.appopts")

DEFAULTS = {"device_name": "Home Flex"}
NAME_MAX = 60
OFFSET_MIN, OFFSET_MAX = -2000, 2000
# Optionen früherer Versionen: im Schema nicht mehr vorhanden, werden beim Speichern entfernt.
REMOVED = ("bitrate", "normalisation", "zeroconf", "log_level", "ha_integration",
           "lyrics_aligner_url", "lyrics_aligner_token")


class OptionsError(ValueError):
    """Invalid value or the Supervisor refused the change."""


def receiver_settings(options: dict) -> dict:
    return {key: options.get(key) or default for key, default in DEFAULTS.items()}


def sync_offset(options: dict) -> int:
    try:
        return int(options.get("sync_offset_ms") or 0)
    except (TypeError, ValueError):
        return 0


def editable_settings(options: dict) -> dict:
    """Was die App-Seite anzeigt und ändern darf (nie Schlüssel oder Client-ID)."""
    return {**receiver_settings(options), "sync_offset_ms": sync_offset(options)}


def validate(changes: dict) -> dict:
    out: dict = {}
    if "device_name" in changes:
        name = re.sub(r"\s+", " ", str(changes["device_name"] or "")).strip()
        if not name:
            raise OptionsError("Der Gerätename darf nicht leer sein.")
        if len(name) > NAME_MAX:
            raise OptionsError(f"Der Gerätename darf höchstens {NAME_MAX} Zeichen haben.")
        if any(c in name for c in '"\\') or any(ord(c) < 32 for c in name):
            raise OptionsError("Der Gerätename enthält ungültige Zeichen.")
        out["device_name"] = name
    if "sync_offset_ms" in changes:
        raw = changes["sync_offset_ms"]
        try:
            offset = int(raw) if not isinstance(raw, bool) else None
        except (TypeError, ValueError):
            offset = None
        if offset is None or not OFFSET_MIN <= offset <= OFFSET_MAX:
            raise OptionsError(f"Der Versatz muss eine ganze Zahl zwischen {OFFSET_MIN} und {OFFSET_MAX} ms sein.")
        out["sync_offset_ms"] = offset
    return out


async def push_supervisor(session: aiohttp.ClientSession, options: dict) -> None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise OptionsError("Kein Zugriff auf den Supervisor – Einstellung nicht gespeichert.")
    try:
        async with session.post(f"{SUPERVISOR_URL}/addons/self/options", json={"options": options},
                                headers={"Authorization": f"Bearer {token}"},
                                timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status >= 400:
                text = (await resp.text())[:300]
                _LOGGER.warning("saving app options failed: HTTP %s %s", resp.status, text)
                raise OptionsError(f"Home Assistant hat die Einstellung abgelehnt (HTTP {resp.status}).")
    except (aiohttp.ClientError, TimeoutError) as err:
        raise OptionsError(f"Supervisor nicht erreichbar: {err}") from err


async def restart_receiver() -> bool:
    try:
        proc = await asyncio.create_subprocess_exec("/command/s6-svc", "-r", SOLOIST_SERVICE,
                                                    stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.PIPE)
        _out, err = await asyncio.wait_for(proc.communicate(), 10)
        if proc.returncode:
            _LOGGER.warning("receiver restart failed: %s", err.decode(errors="replace").strip())
        return proc.returncode == 0
    except (OSError, asyncio.TimeoutError) as err:
        _LOGGER.warning("receiver restart failed: %s", err)
        return False


async def apply(session: aiohttp.ClientSession, options: dict, changes: dict) -> tuple[dict, bool]:
    """Save changes; returns (new options, Soloist restarted). Nur ein neuer Gerätename startet neu."""
    clean = validate(changes)
    current = {**editable_settings(options)}
    changed = {k: v for k, v in clean.items() if current[k] != v}
    if not changed:
        return options, False
    merged = {k: v for k, v in {**options, **clean}.items() if k not in REMOVED}
    await push_supervisor(session, merged)
    try:  # Supervisor writes options.json only on the next start - keep ours in step
        tmp = Path(OPTIONS_FILE + ".tmp")
        tmp.write_text(json.dumps(merged))
        tmp.replace(OPTIONS_FILE)
    except OSError as err:
        _LOGGER.warning("could not update %s: %s", OPTIONS_FILE, err)
    return merged, "device_name" in changed and await restart_receiver()
