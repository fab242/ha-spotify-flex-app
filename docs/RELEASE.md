# Signierter Release Spotify Flex App (Release Contract v1)

Stand 2026-11-20: Werkzeuge und Workflows vorbereitet (PR), noch kein Tag, kein Release, kein Ruleset. Installation in Home Assistant läuft über den MCP-App-Ausführer (Ziel `ha-spotify-flex-app`) und ist ein eigener Schritt.

Herkunft: übernommen aus `fab242/SDUI` (sdui-ha, dort aus `fab242/spotify-flex` 512b8d5 bzw. `fab242/Delivery`). Angepasst wurden Repository, Paketquelle (ganzer App-Ordner), Dockerfile-Regel (gepinnte golang-Build-Stufe), Dateinamen, Freigabe-Domäne und Zweck. Signatur- und Freigabeprüfung sind unverändert; der Freigabeschlüssel ist der gemeinsame Schlüssel aller Projekte.

## Bestandteile
- `release_tools/`, `tests_release/` – Offline-Werkzeuge und Tests (ZIP bauen, Freigabe-Nutzlast, Manifest, Freigabe- und Signaturprüfung).
- `.github/workflows/release.yml` – nur `workflow_dispatch` auf einem Tag `v<MAJOR.MINOR.PATCH>`; Jobs `snapshot`, `authorize`, `sign` (einziger Job mit OIDC), `verify`.
- `.github/workflows/release-checks.yml` – Offline-Tests bei jedem Pull Request (kein Pfadfilter; Check `release-tools`).
- `.github/workflows/image-pins.yml` – prüft, dass alle Image-Digests existieren und Dockerfile und `build.yaml` übereinstimmen, und baut das echte App-Image für amd64 (ohne Push).
- `requirements-release-signing.lock` – hash-gepinnte Wheels, byteidentisch zur Vorlage.

## Paketregeln (gleich wie im MCP-App-Ausführer)
- `spotify_flex/config.yaml` und `build.yaml` sind **striktes JSON** (YAML-kompatibel, Home Assistant liest sie unverändert).
- `build.yaml` pinnt die Basis je Architektur per Digest; das `Dockerfile` pinnt dieselben Images selbst
  (`ARG BUILD_ARCH`, `FROM docker.io/library/golang@sha256:… AS build`, je Architektur `FROM …@sha256:… AS base-<arch>`, zuletzt `FROM base-${BUILD_ARCH}`), kein `BUILD_FROM`.
- go-librespot wird per Commit geholt (`GLR_COMMIT`), OwnTone per SHA-256 geprüft.
- Das ZIP enthält den **ganzen** Ordner `spotify_flex/` aus den committeten Git-Objekten des Tags (ohne `__pycache__`), deterministisch; verboten sind Symlinks, Sicherungs-/Schlüsseldateien, unsichere Namen, mehr als 8 Pfadteile und Zugangsdaten-artige Inhalte.
- Pflichtdateien: `config.yaml`, `build.yaml`, `Dockerfile`, `rootfs/etc/s6-overlay/s6-rc.d/init-flex/up-script`, `rootfs/opt/flex/flex/server.py`.

## Artefakte
- `ha-spotify-flex-app-<version>.zip`
- `release-manifest.json` (Ziel `ha_app`, Mindestversion HA 2026.11.0, `restart_required: true`, `rollback.supported: false`, `requires_backup: true`) und `release-manifest.sigstore.json`.
- Tag und Version in `config.yaml` müssen übereinstimmen.

## Identität (für Bridge-Policy)
`repository = fab242/ha-spotify-flex-app`, `workflow = .github/workflows/release.yml`, `event = workflow_dispatch`, Ref `refs/tags/v<version>`, Projektschlüssel `ha-spotify-flex-app`.

## Ablauf
Siehe `docs/RELEASE_CHECKLIST.md` in `fab242/MCP`. Der Tag muss nach dem Merge der Workflows gesetzt werden, weil der Workflow im Tag-Commit enthalten sein muss. Öffentlicher Sigstore-Eintrag nur mit der Eingabe `I_AUTHORIZE_PUBLIC_SIGSTORE_LOG` nach gesonderter Zustimmung. Nach der Installation einer neuen Version kopiert die App die mitgelieferte Integration; danach ist ein HA-Neustart nötig.
