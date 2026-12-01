"""Spotify Soloist verwalten: laden, rechtzeitig aktualisieren und Startfehler melden.

Die alte Version bleibt, bis die neue ihre Version meldet. Ein neuer Stand wird erst eingeschaltet
und der Dienst erst neu gestartet, wenn nichts wiedergegeben wird. Den Zähler schneller Abstürze
und die Wartezeit führt die Shell (svc-soloist/finish und run); der Verwalter liest ihn nur.
Der API-Schlüssel wird hier weder gelesen noch gespeichert, ausgegeben oder weitergegeben.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger("flex.soloist")

SOLOIST_URL = "https://soloist-builds.spotifycdn.com/soloist_release_arm64.tar.gz"
SOLOIST_BASE = Path("/data/soloist")
EXIT_FILE = Path("/run/flex/soloist.exit")
FAILS_FILE = Path("/run/flex/soloist.fails")
SERVICE = "/run/service/svc-soloist"

LIFETIME = 90 * 86400          # Soloist-Builds laufen etwa 90 Tage
CHECK_WITHIN_DAYS = 14         # ab so vielen Resttagen wird nach einer neuen Version gesucht
CHECK_INTERVAL = 6 * 3600
RETRY_DELAYS = (60, 300, 600)  # fehlt das Programm: nach 1, 5, dann alle 10 Minuten erneut laden
MIN_BUILD_TS = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()   # frühere Daten sind unbrauchbar (z. B. mtime 0)
EXIT_SIGNAL = 256              # Ende durch Signal (z. B. s6-svc -r nach einem Update), kein Absturz
FORCE_MIN_INTERVAL = 600       # nach Exit-Code 10 höchstens alle 10 Minuten neu laden
CRASH_WINDOW = 600             # 3 Abstürze innerhalb von 10 Minuten gelten als "crashing"
CRASH_LIMIT = 3
EXIT_EXPIRED = 10              # Exit-Code von Soloist bei abgelaufenem Build

_VERSION = re.compile(r"(\d+(?:\.\d+)+)")
_BUILD_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def run_version(binary: Path) -> str | None:
    """`<binary> --version` mit leerer Umgebung (kein Schlüssel), Zeitgrenze 10 s."""
    try:
        out = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10,
                             env={"PATH": "/usr/bin:/bin"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    m = _VERSION.search(out.stdout + " " + out.stderr)
    return m.group(1) if m else None


def _plausible(ts: float | None) -> float | None:
    """Build-Datum nur, wenn es nach 2020 und nicht in der Zukunft liegt."""
    if ts is None or ts < MIN_BUILD_TS or ts > time.time() + 86400:
        return None
    return ts


def _header_date(resp) -> float | None:
    headers = getattr(resp, "headers", None)
    value = headers.get("Last-Modified") if headers is not None else None
    if not value:
        return None
    try:
        return _plausible(parsedate_to_datetime(value).timestamp())
    except (TypeError, ValueError):
        return None


def _newest_member(tar: tarfile.TarFile) -> float | None:
    times = [m.mtime for m in tar.getmembers() if m.isfile()]
    return _plausible(max(times)) if times else None


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    for member in tar.getmembers():
        name = member.name
        if name.startswith("/") or ".." in Path(name).parts or member.issym() or member.islnk():
            raise ValueError(f"unsicherer Eintrag im Archiv: {name}")
    tar.extractall(dest)


def _point_current(base: Path, version: str) -> None:
    """`current` atomar auf eine geladene Version umschalten."""
    tmp_link = base / "current.tmp"
    if tmp_link.is_symlink() or tmp_link.exists():
        tmp_link.unlink()
    tmp_link.symlink_to(f"releases/{version}/soloist")
    os.replace(tmp_link, base / "current")


def fetch(base: Path, url: str = SOLOIST_URL, opener=urllib.request.urlopen, activate: bool = True) -> dict:
    base = Path(base)
    current = base / "current"
    had_current = current.is_symlink()
    incoming = base / "incoming"
    shutil.rmtree(incoming, ignore_errors=True)
    incoming.mkdir(parents=True)
    result = {"version": None, "path": None, "kept_previous": False, "error": None}
    try:
        archive = incoming / "soloist.tar.gz"
        built = None
        with opener(url, timeout=120) as resp, open(archive, "wb") as fh:
            shutil.copyfileobj(resp, fh)
            built = _header_date(resp)   # Build-Datum: Last-Modified, sonst neuestes Archivmitglied, sonst Ladezeit
        with tarfile.open(archive) as tar:
            if built is None:
                built = _newest_member(tar)
            _safe_extract(tar, incoming / "x")
        found = [p for p in (incoming / "x").rglob("soloist") if p.is_file()]
        if not found:
            raise ValueError("kein Programm 'soloist' im Archiv")
        version = run_version(found[0])
        if not version:
            raise ValueError("neue Version meldet keine Versionsnummer")
        target = base / "releases" / version
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(found[0].parent, target)
        stamp = target / "fetched_at"
        if not stamp.exists():   # Ladezeit nur für neu angelegte Versionen; eine bekannte Version behält ihren Ablauf
            stamp.write_text(time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        built_stamp = target / "built_at"
        if built is not None and not built_stamp.exists():   # Build-Datum getrennt von der Ladezeit (für den Ablauf)
            built_stamp.write_text(datetime.fromtimestamp(built, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S%z"))
        if activate:
            _point_current(base, version)
        result.update(version=version, path=str(target / "soloist"))
    except Exception as err:  # noqa: BLE001 - jeder Fehler lässt die alte Version stehen
        result.update(error=str(err), kept_previous=had_current)
    finally:
        shutil.rmtree(incoming, ignore_errors=True)
    return result


def expires_at(version_text: str, fetched_at: float) -> float:
    """Ablaufzeit: Build-Datum (ISO JJJJ-MM-TT) der `--version`-Ausgabe plus 90 Tage, sonst Ladezeit plus 90 Tage."""
    m = _BUILD_DATE.search(version_text or "")
    if m:
        try:
            built = datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc).timestamp()
            return built + LIFETIME
        except ValueError:
            pass
    return fetched_at + LIFETIME


def _restart_service() -> None:
    subprocess.run(["/command/s6-svc", "-r", SERVICE], check=False, timeout=10)


class SoloistManager:
    def __init__(self, base: Path, playing: Callable[[], bool],
                 notify: Callable[[str, str], Awaitable[None]], now: Callable[[], float] = time.time,
                 *, url: str = SOLOIST_URL, opener=urllib.request.urlopen,
                 restart: Callable[[], None] = _restart_service,
                 monotonic: Callable[[], float] = time.monotonic):
        self.base = Path(base)
        self._playing = playing
        self._notify = notify
        self._now = now
        self._url = url
        self._opener = opener
        self._restart = restart
        self._monotonic = monotonic
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None
        self._missing_tries = 0               # Fehlversuche, solange das Programm fehlt (für die Wartezeit)
        self._retry_soon = False
        self._pending: str | None = None      # geladene, aber noch nicht eingeschaltete Version
        self._problem: str | None = None
        self._last_exit: dict | None = None
        self._failures: list[float] = []      # Zeitpunkte jüngster Abstürze
        self._last_line: str | None = None
        self._restarts = 0
        self._force_check = False
        self._last_forced = float("-inf")
        self._tasks: set[asyncio.Task] = set()

    # --- Zustand ---------------------------------------------------------------------------

    def _current_version(self) -> str | None:
        try:
            parts = Path(os.readlink(self.base / "current")).parts
        except OSError:
            return None
        return parts[-2] if len(parts) >= 2 else None

    def _binary_ok(self) -> bool:
        return os.access(self.base / "current", os.X_OK)

    def _stamp(self, version: str, name: str, mtime_fallback: bool = False) -> float | None:
        path = self.base / "releases" / version / name
        try:
            return datetime.strptime(path.read_text().strip(), "%Y-%m-%dT%H:%M:%S%z").timestamp()
        except (OSError, ValueError):
            if not mtime_fallback:
                return None
            try:
                return path.stat().st_mtime
            except OSError:
                return None

    def _fetched_at(self, version: str) -> float | None:
        """Wann geladen wurde."""
        return self._stamp(version, "fetched_at", mtime_fallback=True)

    def _expiry(self) -> float | None:
        version = self._current_version()
        if version is None:
            return None
        base = self._stamp(version, "built_at") or self._fetched_at(version)   # Build-Datum, sonst Ladezeit
        return None if base is None else expires_at(f"soloist {version}", base)

    def _days_left(self) -> int | None:
        expiry = self._expiry()
        return None if expiry is None else math.ceil((expiry - self._now()) / 86400)

    def status(self) -> dict:
        return {
            "version": self._current_version(),
            "expires_at": self._expiry(),
            "days_left": self._days_left(),
            "update_ready": self._pending is not None,
            "last_exit": dict(self._last_exit) if self._last_exit else None,
            "problem": self._problem,
        }

    def _guard(self) -> asyncio.Lock:
        """Sperre je Ereignisschleife: Knopf und Hauptschleife teilen sich `incoming/` und `current`."""
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    # --- Laden und Aktualisieren -----------------------------------------------------------

    def _is_playing(self) -> bool:
        try:
            return bool(self._playing())
        except Exception:  # noqa: BLE001 - im Zweifel wird nicht umgeschaltet
            log.warning("Wiedergabestatus nicht lesbar, Update wird aufgeschoben", exc_info=True)
            return True

    async def _download(self) -> dict:
        """Neue Version laden, ohne `current` anzufassen; Umschalten nur ohne Wiedergabe."""
        previous = self._current_version()
        res = await asyncio.to_thread(fetch, self.base, self._url, self._opener, False)
        new = res.get("version")
        if res.get("error") or not new:
            log.warning("Soloist-Download fehlgeschlagen: %s", res.get("error"))
            if previous is None:
                self._problem = "download"
                self._missing_tries += 1
            else:
                await self._update_failed("Download fehlgeschlagen")
            return res
        if previous is None:
            _point_current(self.base, new)    # Erstversion: nichts läuft, kein Neustart nötig
            self._missing_tries = 0
            if self._problem == "download":
                self._problem = None
        elif new == previous:
            await self._update_failed("keine neuere Version verfügbar")
        elif self._is_playing():
            self._pending = new
            log.info("Soloist %s geladen, wird nach der Wiedergabe eingeschaltet", new)
        else:
            self._switch(new)
            await self._activate_done()
        return res

    async def _update_failed(self, reason: str) -> None:
        """Kein neuer Stand, obwohl der alte bald abläuft oder abgelaufen ist: einmal melden."""
        days = self._days_left()
        if days is not None and days > CHECK_WITHIN_DAYS:
            return
        problem = "expired" if days is not None and days <= 0 else "download"
        if self._problem in (problem, "expired"):
            return
        self._problem = problem
        await self._guarded(self._notify(
            "Spotify Flex: Soloist-Update fehlgeschlagen",
            f"Soloist läuft bald ab oder ist abgelaufen, und das Update ist nicht möglich ({reason}). "
            "Es wird später erneut versucht."))

    def _switch(self, version: str) -> None:
        """`current` auf `version` umschalten; danach bleiben nur die neue und die bisherige Version."""
        previous = self._current_version()
        _point_current(self.base, version)
        keep = {version, previous, self._pending}
        try:
            for path in (self.base / "releases").iterdir():
                if path.name not in keep:
                    shutil.rmtree(path, ignore_errors=True)
        except OSError:
            log.warning("Alte Soloist-Versionen nicht aufräumbar", exc_info=True)

    def _reset_shell_counter(self) -> None:
        """Einzige erlaubte Schreibstelle für den Fehlzähler der Shell: eine neue Version startet frisch."""
        try:
            FAILS_FILE.parent.mkdir(parents=True, exist_ok=True)
            FAILS_FILE.write_text("0\n")
        except OSError:
            log.warning("Fehlzähler nicht zurücksetzbar", exc_info=True)

    async def _activate_done(self) -> None:
        """Neue Version ist eingeschaltet: Dienst neu starten, Probleme verwerfen."""
        self._pending = None
        self._reset_shell_counter()
        if self._problem in ("expired", "crashing", "download"):
            self._problem = None
        self._failures.clear()
        self._restarts += 1
        await asyncio.to_thread(self._restart)

    async def ensure(self) -> None:
        """Beim Start sicherstellen, dass eine lauffähige Version vorhanden ist."""
        async with self._guard():
            if self._binary_ok():
                return
            await self._download()

    async def check(self, force: bool = False) -> dict:
        """Auf neue Version prüfen: ab 14 Resttagen oder bei `force`; Umschalten nur ohne Wiedergabe."""
        async with self._guard():
            return await self._check(force)

    async def _check(self, force: bool) -> dict:
        if self._pending and not self._is_playing():
            version = self._pending
            self._switch(version)
            await self._activate_done()
            return {"checked": False, "error": None, "version": version, "restarted": True}
        if self._pending:   # Wiedergabe läuft noch
            return {"checked": False, "error": None, "version": None, "restarted": False}
        days = self._days_left()
        if not force and days is not None and days > CHECK_WITHIN_DAYS:
            return {"checked": False, "error": None, "version": None, "restarted": False}
        before = self._restarts
        res = await self._download()
        restarted = self._restarts != before
        return {"checked": True, "error": res.get("error"), "version": res.get("version"),
                "restarted": restarted}

    # --- Beendigung des Dienstes -----------------------------------------------------------

    def _shell_fails(self, since: float) -> int | None:
        """Zähler der Shell, nur wenn nach dem Ende des Laufs geschrieben (sonst unbekannt)."""
        try:
            if FAILS_FILE.stat().st_mtime < since - 1:
                return None
            return int(FAILS_FILE.read_text().strip() or 0)
        except (OSError, ValueError):
            return None

    def on_exit(self, line: str) -> None:
        """Eine Zeile aus soloist.exit auswerten: "nokey" oder "<code> <unix-zeit>"."""
        text = (line or "").strip()
        if text == "nokey":
            self._problem = "nokey"
            return
        parts = text.split()
        try:
            code = int(parts[0])
            ts = float(parts[1]) if len(parts) > 1 else self._now()
        except (IndexError, ValueError):
            log.warning("Unbekannte Zeile in soloist.exit ignoriert")
            return
        self._last_exit = {"code": code, "at": ts}

        if code == EXIT_SIGNAL:
            return   # gewollter Neustart (Signal), kein Absturz
        if code == 0:
            self._failures.clear()
            if self._problem in ("crashing", "expired", "nokey", "download"):
                self._problem = None
            return
        if code == EXIT_EXPIRED:
            self._force_check = True   # neue Version holen; die Schleife wertet das aus
            if self._problem != "expired":
                self._problem = "expired"
                self._spawn(self._notify(
                    "Spotify Flex: Soloist abgelaufen",
                    "Die Soloist-Version ist abgelaufen. Eine neue Version wird geladen, sobald möglich."))
            return
        if not self._binary_ok():
            # Programm fehlt: run beendet sich nach 10 s mit 1; das ist kein Absturz, sondern fehlender Download
            self._problem = "download"
            self._retry_soon = True   # die Schleife lädt in Kürze neu, nicht erst nach 6 Stunden
            return
        if self._problem in ("nokey", "download"):
            self._problem = None
        shell = self._shell_fails(ts)
        if shell == 0:
            # Shell hat den Zähler zurückgesetzt: der Lauf dauerte mindestens 120 s
            self._failures.clear()
            if self._problem == "crashing":
                self._problem = None
            return
        self._failures = [t for t in self._failures if ts - t <= CRASH_WINDOW] + [ts]
        if len(self._failures) >= CRASH_LIMIT or (shell or 0) >= CRASH_LIMIT:
            if self._problem != "crashing":
                self._problem = "crashing"
                self._spawn(self._notify(
                    "Spotify Flex: Soloist startet nicht stabil",
                    "Soloist ist mehrfach kurz hintereinander abgestürzt. Der Dienst startet mit Wartezeit neu."))

    def _spawn(self, coro: Awaitable[None]) -> None:
        """Meldung absenden; ohne laufende Ereignisschleife (Aufruf aus Testcode) sofort ausführen."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self._guarded(coro))
            return
        task = loop.create_task(self._guarded(coro))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _guarded(coro: Awaitable[None]) -> None:
        try:
            await coro
        except Exception:  # noqa: BLE001 - eine fehlgeschlagene Meldung darf den Verwalter nicht stoppen
            log.warning("Meldung konnte nicht gesendet werden", exc_info=True)

    # --- Hauptschleife ---------------------------------------------------------------------

    def _read_exit_file(self) -> None:
        try:
            line = EXIT_FILE.read_text().strip()
        except OSError:
            return
        if line and line != self._last_line:
            self._last_line = line
            self.on_exit(line)

    def _next_interval(self) -> float:
        """Fehlt das Programm: 1, 5, dann alle 10 Minuten; sonst die reguläre Prüfung alle 6 Stunden."""
        if self._binary_ok():
            return CHECK_INTERVAL
        return RETRY_DELAYS[min(max(self._missing_tries - 1, 0), len(RETRY_DELAYS) - 1)]

    async def loop(self, stop: asyncio.Event, poll: float = 2.0) -> None:
        """Alle 2 s soloist.exit lesen, alle 6 h auf eine neue Version prüfen."""
        try:
            await self.ensure()
        except Exception:  # noqa: BLE001
            log.warning("Soloist-Start-Prüfung fehlgeschlagen", exc_info=True)
        next_check = self._monotonic() + self._next_interval()
        while not stop.is_set():
            try:
                self._read_exit_file()
            except Exception:  # noqa: BLE001 - die Schleife darf nie enden (auch nicht bei kaputter Datei)
                log.warning("soloist.exit nicht auswertbar", exc_info=True)
            if self._retry_soon:
                self._retry_soon = False
                next_check = min(next_check, self._monotonic() + self._next_interval())
            if self._force_check and self._monotonic() - self._last_forced >= FORCE_MIN_INTERVAL:
                self._force_check = False
                self._last_forced = self._monotonic()
                next_check = self._last_forced + self._next_interval()
                try:
                    await self.check(force=True)
                except Exception:  # noqa: BLE001
                    log.warning("Soloist-Prüfung nach Ablauf fehlgeschlagen", exc_info=True)
            elif self._monotonic() >= next_check:
                try:
                    await self.check()
                except Exception:  # noqa: BLE001
                    log.warning("Soloist-Prüfung fehlgeschlagen", exc_info=True)
                next_check = self._monotonic() + self._next_interval()
            try:
                await asyncio.wait_for(stop.wait(), poll)
            except asyncio.TimeoutError:
                pass
