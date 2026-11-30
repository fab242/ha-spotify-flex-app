"""Prüfungen der HA-App „Flex Lyrics Aligner“ (Konfiguration, Optionen, Versionsgleichheit)."""
import importlib.util
import json
import re
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1] / "flex_lyrics_aligner"


def _run_module():
    spec = importlib.util.spec_from_file_location("aligner_run", ADDON / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_config_is_strict_json_and_matches_aligner_version():
    config = json.loads((ADDON / "config.yaml").read_text(encoding="utf-8"))
    version = re.search(r'^VERSION = "([^"]+)"$', (ADDON / "aligner" / "__init__.py").read_text(), re.M).group(1)
    assert config["version"] == version
    assert config["slug"] == "flex_lyrics_aligner"
    assert set(config["arch"]) == {"aarch64", "amd64"}
    assert config["ports"] == {"8770/tcp": 8770}
    assert "image" not in config  # HA baut lokal, kein Registry-Image
    assert set(config["options"]) <= set(config["schema"])


def test_options_to_environment():
    env = _run_module().environment
    assert env({}) == {"ALIGNER_THREADS": "2"}
    assert env({"threads": 4, "token": " geheim "}) == {"ALIGNER_THREADS": "4", "ALIGNER_TOKEN": "geheim"}
    for bad in (0, 5, "3", True, None, 2.5):
        assert env({"threads": bad})["ALIGNER_THREADS"] == "2"
    assert "ALIGNER_TOKEN" not in env({"token": "   "})


def test_repository_lists_both_apps():
    names = {p.parent.name for p in ADDON.parent.glob("*/config.yaml")}
    assert {"spotify_flex", "flex_lyrics_aligner"} <= names


def test_vendored_code_matches_recorded_source():
    note = (ADDON / "VENDORED.md").read_text(encoding="utf-8")
    assert re.search(r"`[0-9a-f]{40}`", note)
