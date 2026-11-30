"""Start der HA-App: Optionen aus /data/options.json in Umgebungsvariablen übernehmen, dann den Aligner starten."""
import json
import os
import sys
from pathlib import Path

OPTIONS = Path(os.environ.get("ALIGNER_OPTIONS", "/data/options.json"))


def environment(options: dict) -> dict:
    """Nur bekannte Optionen übernehmen; ungültige Werte fallen auf sichere Standards zurück."""
    env = {}
    threads = options.get("threads", 2)
    if isinstance(threads, int) and not isinstance(threads, bool) and 1 <= threads <= 4:
        env["ALIGNER_THREADS"] = str(threads)
    else:
        env["ALIGNER_THREADS"] = "2"
    token = options.get("token")
    if isinstance(token, str) and token.strip():
        env["ALIGNER_TOKEN"] = token.strip()
    return env


def main() -> None:
    try:
        options = json.loads(OPTIONS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        options = {}
    os.environ.update(environment(options if isinstance(options, dict) else {}))
    os.execv(sys.executable, [sys.executable, "-m", "aligner.server"])


if __name__ == "__main__":
    main()
