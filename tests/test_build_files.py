"""Prüft die Build-Dateien der Debian-Basis (B1.1): keine Altlasten, eine Versionsquelle, nur aarch64."""
import json
import re
from pathlib import Path

from flex import const

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "spotify_flex"
S6 = APP / "rootfs/etc/s6-overlay/s6-rc.d"


def _config():
    # config.yaml und build.yaml sind gültiges JSON (und damit YAML).
    return json.loads((APP / "config.yaml").read_text())


def test_no_librespot_left():
    """Build-, Dienst-, Python- und Statikdateien kennen go-librespot nicht mehr (Doku folgt in Phase 4)."""
    files = [APP / "Dockerfile", APP / "build.yaml", APP / "config.yaml"]
    files += [p for p in (APP / "rootfs/etc").rglob("*") if p.is_file()]
    files += [p for p in (APP / "translations").rglob("*") if p.is_file()]
    flex = APP / "rootfs/opt/flex"
    files += [p for pattern in ("*.py", "*.js", "*.html") for p in flex.rglob(pattern)]
    treffer = [str(p.relative_to(ROOT)) for p in files if "librespot" in p.read_text(errors="replace").lower()]
    assert treffer == []
    assert not (S6 / "svc-golibrespot").exists()
    assert not (S6 / "user/contents.d/svc-golibrespot").exists()


def test_single_version_source():
    version = _config()["version"]
    manifest = json.loads((APP / "rootfs/opt/flex/integration/spotify_flex_app/manifest.json").read_text())
    assert version == const.VERSION == manifest["version"]


def test_soloist_run_never_echoes_key():
    run = (S6 / "svc-soloist/run").read_text()
    assert "'.soloist_api_key // empty'" in run and "bashio" not in run
    code = [line for line in run.splitlines() if not line.lstrip().startswith("#")]
    assert not re.search(r"set\s+-\w*x|xtrace", "\n".join(code))
    for line in code:
        if re.search(r"\becho\b|\bprintf\b|bashio::log", line):
            assert not re.search(r"\$\{?KEY\b", line), line
    # der Schlüssel steht nur in der exec-Zeile (Soloist kennt keinen anderen Weg)
    assert len(re.findall(r"\$\{?KEY\b", run)) >= 2  # Zuweisungsprüfung + exec
    assert '-k "$KEY"' in run


def test_arch_is_aarch64_only():
    assert _config()["arch"] == ["aarch64"]
    assert list(json.loads((APP / "build.yaml").read_text())["build_from"]) == ["aarch64"]


def test_base_image_same_in_dockerfile_and_build_yaml():
    docker = (APP / "Dockerfile").read_text()
    base = re.search(r"^FROM (\S+) AS base-aarch64$", docker, re.M).group(1)
    assert base == json.loads((APP / "build.yaml").read_text())["build_from"]["aarch64"]
    assert base.startswith("ghcr.io/home-assistant/aarch64-base-debian:trixie")
    assert re.search(r"^FROM docker\.io/library/debian:trixie-slim\S* AS build$", docker, re.M)
    assert re.search(r"^FROM base-\$\{BUILD_ARCH\}$", docker, re.M)


def test_service_chain_and_registration():
    def deps(name):
        d = S6 / name / "dependencies.d"
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    assert "svc-eq" in deps("svc-pipewire")
    assert deps("svc-wireplumber") == ["svc-pipewire"]
    assert deps("svc-soloist") == ["svc-wireplumber"]
    registered = {p.name for p in (S6 / "user/contents.d").iterdir()}
    assert {"svc-pipewire", "svc-wireplumber", "svc-soloist"} <= registered
    for name in ("svc-pipewire", "svc-wireplumber", "svc-soloist"):
        assert (S6 / name / "type").read_text().strip() == "longrun"
        assert (S6 / name / "run").is_file()
    assert (S6 / "svc-soloist/finish").is_file()
    assert "/run/flex/soloist.exit" in (S6 / "svc-soloist/finish").read_text()


def test_avahi_filter_drops_legacy_unicast_flood():
    run = (ROOT / "spotify_flex/rootfs/etc/s6-overlay/s6-rc.d/svc-avahi/run").read_text()
    # Avahi schneidet lange Zeilen ab ("... not fitting in lega"), daher das kurze Muster.
    assert "not fitting in l" in run and "not fitting in legacy unicast packet" not in run


def test_soloist_verbose_option_in_schema():
    cfg = json.loads((ROOT / "spotify_flex/config.yaml").read_text())
    assert cfg["options"]["soloist_verbose"] is False and cfg["schema"]["soloist_verbose"] == "bool?"
