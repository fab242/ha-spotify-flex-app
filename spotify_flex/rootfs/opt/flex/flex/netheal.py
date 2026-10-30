"""Work around Spotify servers that are unreachable from this network.

Some networks silently drop single Spotify IPs (seen here: 35.186.224.28 behind
gew4-spclient.spotify.com, every port). Spotify's Google front ends serve every
*.spotify.com host on every front-end IP, so a host whose own IP is dead can be
pinned to another front-end IP that answers - verified with a real HTTPS request
for that host name before it is used. Only this container's /etc/hosts is touched.

Stability rules:
* A probe counts only if the front end answers an HTTP request in time; a TLS
  handshake alone does not prove that requests are served.
* An existing pin is kept while it still answers (no flapping between equally good
  front-end IPs) and is only replaced after FAIL_LIMIT failed runs in a row.
* If no Spotify server answers at all (network down), /etc/hosts stays as it was.

Run as a script at startup (blocking, bounded by the caller) and periodically from the server.
"""
from __future__ import annotations

import json
import socket
import ssl
import sys
import time
import urllib.request
from pathlib import Path

HOSTS_FILE = Path("/etc/hosts")
REPORT_FILE = Path("/data/netheal.json")
MARK = "# spotify-flex-netheal"
FIXED = ["api.spotify.com", "spclient.wg.spotify.com", "login5.spotify.com",
         "clienttoken.spotify.com", "apresolve.spotify.com", "accounts.spotify.com"]
PROBE_TIMEOUT = 3     # Sekunden je Verbindungsschritt einer Probe
SLOW = 2.0            # langsamere Antworten gelten als nicht erreichbar
FAIL_LIMIT = 2        # so viele Fehlläufe in Folge, bis ein bestehender Pin ersetzt wird
MAX_IPS = 2           # geprüfte DNS-IPs je Host
MAX_CANDIDATES = 4    # geprüfte Ausweich-IPs je kaputtem Host


def _clean_hosts() -> list[str]:
    try:
        lines = HOSTS_FILE.read_text().splitlines()
    except OSError:
        return []
    return [line for line in lines if MARK not in line]


def _pinned() -> dict[str, str]:
    """Current pins written by an earlier run: {host: ip}."""
    try:
        lines = HOSTS_FILE.read_text().splitlines()
    except OSError:
        return {}
    pins = {}
    for line in lines:
        if MARK in line:
            parts = line.split()
            if len(parts) >= 2:
                pins[parts[1]] = parts[0]
    return pins


def _fail_streak() -> dict[str, int]:
    try:
        data = json.loads(REPORT_FILE.read_text())
        return {str(h): int(n) for h, n in (data.get("fail_streak") or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _resolve_v4(host: str) -> list[str]:
    try:
        return sorted({ai[4][0] for ai in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)})
    except OSError:
        return []


def _probe(ip: str, host: str, port: int = 443) -> float | None:
    """HTTPS request to `ip` for `host`; seconds until the status line, None if dead.

    Any HTTP status (also 4xx/5xx) proves the front end serves requests; only
    timeouts, resets and TLS errors count as dead.
    """
    start = time.monotonic()
    try:
        with socket.create_connection((ip, port), timeout=PROBE_TIMEOUT) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
                tls.settimeout(PROBE_TIMEOUT)
                tls.sendall(f"HEAD / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
                head = tls.recv(16)
    except (OSError, ssl.SSLError):
        return None
    if not head.startswith(b"HTTP/"):
        return None
    return time.monotonic() - start


def _fast(ip: str, host: str) -> float | None:
    t = _probe(ip, host)
    return t if t is not None and t <= SLOW else None


def _apresolve_hosts() -> list[str]:
    try:
        with urllib.request.urlopen(
            "https://apresolve.spotify.com/?type=spclient&type=dealer", timeout=10) as resp:
            data = json.load(resp)
    except Exception:  # noqa: BLE001
        return []
    hosts = []
    # Access points (ap-*.spotify.com) are NOT HTTPS front ends - they speak Spotify's
    # own protocol and have their own fallback list, so they are never pinned.
    for kind in ("spclient", "dealer"):
        for hp in data.get(kind, [])[:6]:
            host, _, port = hp.rpartition(":")
            if port == "443" and host and host not in hosts and not host.startswith("ap-"):
                hosts.append(host)
    return hosts


def _write_hosts(lines: list[str]) -> None:
    try:
        HOSTS_FILE.write_text("\n".join(lines) + "\n")
    except OSError as err:
        print(f"[spotify-flex] netheal: cannot write /etc/hosts: {err}", file=sys.stderr)


def _write_report(report: dict) -> None:
    try:
        REPORT_FILE.write_text(json.dumps(report))
    except OSError:
        pass


def heal() -> dict:
    prev = _pinned()
    streak = _fail_streak()
    # resolve against the real DNS, not our own earlier overrides
    base = _clean_hosts()
    _write_hosts(base)

    hosts = _apresolve_hosts() + [h for h in FIXED]
    seen, good_ips, broken = set(), [], []
    alive = False
    for host in hosts:
        if host in seen:
            continue
        seen.add(host)
        ips = _resolve_v4(host)
        if not ips:
            continue
        ok = False
        for ip in ips[:MAX_IPS]:
            t = _probe(ip, host)
            if t is not None:
                alive = True
                if t <= SLOW:
                    ok = True
                    break
        if ok:
            good_ips.extend(ip for ip in ips if ip not in good_ips)
        else:
            broken.append((host, ips))

    if not alive:
        # No Spotify server answered at all: the network is down, not single IPs.
        # Keep the previous pins instead of judging every server dead.
        _write_hosts(base + [f"{ip} {host} {MARK}" for host, ip in prev.items()])
        report = {"checked_at": time.time(), "checked": len(seen), "unreachable": [],
                  "overrides": prev, "fail_streak": streak, "skipped": "network"}
        _write_report(report)
        return report

    overrides, new_streak = {}, {}
    for host, ips in broken:
        old = prev.get(host)
        if old and old not in ips:
            if _fast(old, host) is not None:
                overrides[host] = old          # current pin still answers: keep it
                continue
            fails = streak.get(host, 0) + 1
            if fails < FAIL_LIMIT:
                overrides[host] = old          # one bad run is not enough to switch
                new_streak[host] = fails
                continue
        best = None
        for ip in [ip for ip in good_ips if ip not in ips and ip != old][:MAX_CANDIDATES]:
            t = _fast(ip, host)
            if t is not None and (best is None or t < best[0]):
                best = (t, ip)
        if best:
            overrides[host] = best[1]
        elif old and old not in ips:
            overrides[host] = old              # nothing better found: keep the old pin

    _write_hosts(base + [f"{ip} {host} {MARK}" for host, ip in overrides.items()])
    report = {
        "checked_at": time.time(),
        "checked": len(seen),
        "unreachable": [{"host": h, "ips": ips} for h, ips in broken],
        "overrides": overrides,
        "fail_streak": new_streak,
    }
    _write_report(report)
    return report


if __name__ == "__main__":
    r = heal()
    if r.get("skipped"):
        print("[spotify-flex] netheal: kein Spotify-Server erreichbar – /etc/hosts unverändert")
    elif r["unreachable"]:
        for item in r["unreachable"]:
            target = r["overrides"].get(item["host"], "keine Ausweich-IP gefunden")
            print(f"[spotify-flex] netheal: {item['host']} ({', '.join(item['ips'])}) nicht erreichbar -> {target}")
    else:
        print(f"[spotify-flex] netheal: alle {r['checked']} Spotify-Server erreichbar")
