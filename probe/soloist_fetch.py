"""Soloist von Spotifys offizieller Adresse laden, Version prüfen und erst dann umschalten.

Die alte Version bleibt, bis die neue ihre Version meldet. Der API-Schlüssel wird nie an das
geprüfte Programm weitergegeben und nie ausgegeben.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

URL = "https://soloist-builds.spotifycdn.com/soloist_release_arm64.tar.gz"
_VERSION = re.compile(r"(\d+(?:\.\d+)+)")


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


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    for member in tar.getmembers():
        name = member.name
        if name.startswith("/") or ".." in Path(name).parts or member.issym() or member.islnk():
            raise ValueError(f"unsicherer Eintrag im Archiv: {name}")
    tar.extractall(dest)


def fetch(base: Path, url: str = URL, opener=urllib.request.urlopen) -> dict:
    base = Path(base)
    current = base / "current"
    had_current = current.is_symlink()
    incoming = base / "incoming"
    shutil.rmtree(incoming, ignore_errors=True)
    incoming.mkdir(parents=True)
    result = {"version": None, "path": None, "kept_previous": False, "error": None}
    try:
        archive = incoming / "soloist.tar.gz"
        with opener(url, timeout=120) as resp, open(archive, "wb") as fh:
            shutil.copyfileobj(resp, fh)
        with tarfile.open(archive) as tar:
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
        (target / "fetched_at").write_text(time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        tmp_link = base / "current.tmp"
        if tmp_link.is_symlink() or tmp_link.exists():
            tmp_link.unlink()
        tmp_link.symlink_to(f"releases/{version}/soloist")
        os.replace(tmp_link, current)
        result.update(version=version, path=str(target / "soloist"))
    except Exception as err:  # noqa: BLE001 - jeder Fehler lässt die alte Version stehen
        result.update(error=str(err), kept_previous=had_current)
    finally:
        shutil.rmtree(incoming, ignore_errors=True)
    return result


if __name__ == "__main__":
    import json
    print(json.dumps(fetch(Path("/data/soloist")), ensure_ascii=False))
