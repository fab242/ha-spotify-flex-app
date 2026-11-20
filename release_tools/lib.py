"""Offline building blocks for the signed Spotify Flex app release (Release Contract v1).

Ported from fab242/SDUI release_tools (sdui-ha, itself from spotify-flex @ 512b8d5) and adapted for the
Spotify Flex Home Assistant app (target ha_app, ZIP = the whole app folder in the layout the MCP
ha_app executor verifies for the target ha-spotify-flex-app).

Nothing here talks to GitHub, signs, uploads or publishes. Every function works
on local bytes/dicts so it can be unit-tested without network or credentials.
Schema validity and a matching digest are never treated as authentication: the
signature check (Sigstore, bound to repo + workflow + tag + commit + trigger)
and the external Ed25519 approval are separate gates.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPOSITORY = "fab242/ha-spotify-flex-app"
PROJECT = "ha-spotify-flex-app"
WORKFLOW = ".github/workflows/release.yml"
EVENT = "workflow_dispatch"
ADDON_DIR = "spotify_flex"
# Minimum Home Assistant Core version (owner decision 2026-11-17). config.yaml has no allowed place for it.
MIN_HA_VERSION = "2026.11.0"
DEFAULT_BRANCH = "main"
MANIFEST_NAME = "release-manifest.json"
BUNDLE_NAME = "release-manifest.sigstore.json"
SCHEMA_PATH = Path(__file__).resolve().parent / "release-manifest-v1.schema.json"

# Stricter than the bridge TAG regex: no prerelease suffix (the bridge would list
# it as a stable release) and no build metadata ("+" is not valid in a basename).
TAG = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
NONCE = re.compile(r"[0-9a-f]{32}")
B64URL = re.compile(r"[A-Za-z0-9_-]+")

# Same limits as the MCP ha_app executor package contract.
MAX_FILES = 400
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_ZIP_BYTES = 8 * 1024 * 1024
MAX_JSON = 1024 * 1024
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)

# Independent trust anchor: SHA-256 of the raw 32-byte PUBLIC Ed25519 key of the release
# approver (key id fab242-delivery-release-approver-2026-11). By owner decision of 2026-11-13
# this ONE approver key is shared by all release projects. The private key exists only
# encrypted at the owner; it is never in this repository, a workflow or a chat. This value
# must never come from workflow inputs, variables or environment. Changing it needs its own PR.
TRUSTED_APPROVER_ED25519_PUBLIC_KEY_SHA256 = "f24125d2c0e4cc744b293690f9223664d97496c3336824b783e93bc1c36c2162"
# Because the key is shared, DOMAIN and PURPOSE are project specific: an approval signed for
# another project (Delivery, flex-lyrics-aligner, ...) can never verify here, and vice versa.
DOMAIN = b"HA-SPOTIFY-FLEX-APP-RELEASE-EXTERNAL-APPROVAL-V1\x00"
PURPOSE = "ha-spotify-flex-app-release-public-log-and-signature-v1"
MAX_APPROVAL_WINDOW = 900
ARCHITECTURES = frozenset({"amd64", "aarch64"})
CONFIG_KEYS = frozenset({"name", "version", "slug", "description", "url", "arch", "init", "startup", "boot",
                         "host_network", "ingress", "ingress_port", "panel_icon", "panel_title",
                         "homeassistant_api", "hassio_api", "discovery", "map", "options", "schema"})
ROOT_FILES = ("config.yaml", "build.yaml", "Dockerfile")
# Files that must be in every package (the executor checks the same list).
REQUIRED_FILES = ROOT_FILES + ("rootfs/etc/s6-overlay/s6-rc.d/init-flex/up-script",
                               "rootfs/opt/flex/flex/server.py")
BASE_PIN = re.compile(r"ghcr\.io/[a-z0-9_./-]+@sha256:[0-9a-f]{64}")
# Build stage of the Dockerfile (Docker Hub golang image, pinned by index digest).
BUILD_STAGE_PIN = re.compile(r"docker\.io/library/golang@sha256:[0-9a-f]{64}")
# The whole app folder is packaged: every path segment must look like this, at most 8 deep.
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
MAX_DEPTH = 8
APPROVAL_FIELDS = frozenset({
    "schema_version", "purpose", "repository", "workflow", "event", "ref",
    "source_commit", "draft_release_id", "asset_id", "artifact_sha256",
    "public_log_consent", "issued_at", "expires_at", "nonce",
})

# Obvious credential shapes only; this is a tripwire, not a full secret scanner.
_SECRET_PATTERNS = (
    re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(rb"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(rb"AKIA[0-9A-Z]{16}"),
    re.compile(rb"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(rb"AIza[0-9A-Za-z_-]{35}"),
    re.compile(rb"hooks\.slack\.com/services/[A-Za-z0-9/_-]{20,}"),
    re.compile(rb"eyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}"),
)
_FORBIDDEN_NAME = re.compile(
    r"(^|/)(\.env[^/]*|secrets\.ya?ml|\.DS_Store|[^/]*\.(pem|key|p12|pfx|swp|swo|bak|orig))$", re.I)
_MODES = frozenset({"100644", "100755"})


class ReleaseError(ValueError):
    """Safe, generic validation failure; messages never carry secrets."""


def artifact_name(version: str) -> str:
    return f"ha-spotify-flex-app-{version}.zip"


def allowed_name(name: str) -> bool:
    """Path rule shared with the executor: plain segments, max depth, no caches or backups."""
    parts = name.split("/")
    return (0 < len(name) <= 200 and len(parts) <= MAX_DEPTH
            and all(_SEGMENT.fullmatch(p) and p not in (".", "..", "__pycache__") for p in parts)
            and ".bak" not in parts[-1])


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ReleaseError("Duplicate JSON key")
        out[key] = value
    return out


def load_json(raw: bytes) -> dict:
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_JSON:
        raise ReleaseError("JSON absent or too large")
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates,
                         parse_constant=lambda _v: (_ for _ in ()).throw(ReleaseError("Invalid JSON constant")))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ReleaseError("Invalid JSON") from exc
    if not isinstance(obj, dict):
        raise ReleaseError("JSON must be an object")
    return obj


def validate_schema(document: dict) -> None:
    from jsonschema import Draft202012Validator

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if list(Draft202012Validator(schema).iter_errors(document)):
        raise ReleaseError("Manifest fails Release Contract v1")


def check_dockerfile(dockerfile: bytes, arch: list, bases: dict, error):
    """Dockerfile pins every image itself (the Supervisor rejects '@' in build.yaml build_from).

    Layout: ARG BUILD_ARCH first, the build stage 'FROM docker.io/library/golang@sha256:... AS build',
    one 'FROM <pin from build.yaml> AS base-<arch>' per architecture, then exactly one final
    'FROM base-${BUILD_ARCH}'. No BUILD_FROM, no other FROM lines.
    """
    try:
        text = dockerfile.decode("utf-8")
    except UnicodeError:
        raise error("Dockerfile is not UTF-8")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    froms = [line for line in lines if line.upper().startswith("FROM ")]
    stages = ["FROM %s AS base-%s" % (bases[a], a) for a in sorted(arch)]
    build = froms[0].split(" ") if froms else []
    if ("BUILD_FROM" in text or not lines or lines[0] != "ARG BUILD_ARCH" or len(froms) != len(arch) + 2
            or len(build) != 4 or build[0] != "FROM" or not BUILD_STAGE_PIN.fullmatch(build[1])
            or build[2:] != ["AS", "build"] or froms[1:-1] != stages or froms[-1] != "FROM base-${BUILD_ARCH}"):
        raise error("Dockerfile must pin every image (ARG BUILD_ARCH, pinned golang build stage, one pinned "
                    "stage per arch, final FROM base-${BUILD_ARCH})")


def addon_config(files: dict) -> dict:
    """Strict-JSON config.yaml plus the executor package contract (keys, arch, pins, Dockerfile base pins)."""
    config = load_json(files.get("config.yaml", b""))
    build = load_json(files.get("build.yaml", b""))
    arch = config.get("arch")
    if (set(config) != CONFIG_KEYS or not isinstance(arch, list) or not arch
            or any(type(a) is not str or a not in ARCHITECTURES for a in arch)):
        raise ReleaseError("config.yaml violates the app package contract")
    bases = build.get("build_from")
    if (set(build) != {"build_from"} or not isinstance(bases, dict) or set(bases) != set(arch)
            or not all(type(v) is str and BASE_PIN.fullmatch(v) for v in bases.values())):
        raise ReleaseError("build.yaml must pin every base image by digest")
    check_dockerfile(files.get("Dockerfile", b""), arch, bases, ReleaseError)
    if config.get("slug") != "spotify_flex" or type(config.get("version")) is not str:
        raise ReleaseError("App slug or version invalid")
    return config


def check_tag(tag: str, files: dict) -> str:
    """Tag must be v<semver> and equal the version in config.yaml."""
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ReleaseError("Unexpected release tag")
    version = addon_config(files)["version"]
    if tag[1:] != version:
        raise ReleaseError("Tag does not match the app version")
    return version


def _git(root: Path, *args: str) -> bytes:
    try:
        proc = subprocess.run(["git", "-C", str(root), *args], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReleaseError("git unavailable") from exc
    if proc.returncode != 0:
        raise ReleaseError("git command failed")
    return proc.stdout


def resolve_commit(root: Path, rev: str) -> str:
    if not isinstance(rev, str) or not rev or rev.startswith("-"):
        raise ReleaseError("Invalid revision")
    sha = _git(root, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode().strip()
    if not SHA.fullmatch(sha):
        raise ReleaseError("Invalid revision")
    return sha


def package_files(root: Path, rev: str = "HEAD", *, expect_commit: str | None = None) -> dict:
    """Package files read from the committed git objects of `rev`.

    The whole app folder is packaged (Dockerfile COPYs eq/ and rootfs/; DOCS, CHANGELOG, icons and
    translations are shown by Home Assistant). __pycache__ is skipped; symlinks, submodules,
    unsafe or backup names and credential-like content are refused.
    """
    commit = resolve_commit(root, rev)
    if expect_commit is not None and commit != expect_commit:
        raise ReleaseError("Revision does not match the expected commit")
    listing = _git(root, "ls-tree", "-r", "-z", "--full-tree", commit, "--", ADDON_DIR + "/")
    chosen = {}
    for entry in filter(None, listing.split(b"\0")):
        try:
            meta, raw_path = entry.split(b"\t", 1)
            mode, kind, blob = meta.decode("ascii").split(" ")
            path = raw_path.decode("utf-8")
        except (ValueError, UnicodeError) as exc:
            raise ReleaseError("Unreadable git tree entry") from exc
        if kind != "blob" or mode not in _MODES:
            raise ReleaseError("Only regular files are allowed (no symlinks or submodules)")
        name = path[len(ADDON_DIR) + 1:]
        if (not path.startswith(ADDON_DIR + "/") or not name or ".." in name.split("/") or "\\" in name):
            raise ReleaseError("Unsafe path in release")
        if "__pycache__" in name.split("/"):
            continue
        if _FORBIDDEN_NAME.search(name) or not allowed_name(name):
            raise ReleaseError("Forbidden file name in release")
        chosen[name] = blob
    if not 1 <= len(chosen) <= MAX_FILES:
        raise ReleaseError("Unexpected number of release files")
    files, total = {}, 0
    for name in sorted(chosen):
        data = _git(root, "cat-file", "blob", chosen[name])
        if len(data) > MAX_FILE_BYTES:
            raise ReleaseError("Release file too large")
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise ReleaseError("Release too large")
        for pattern in _SECRET_PATTERNS:
            if pattern.search(data):
                raise ReleaseError("Credential-like content found in release file")
        files[name] = data
    for required in REQUIRED_FILES:
        if required not in files:
            raise ReleaseError("Required app file missing from release")
    addon_config(files)
    return files


def build_zip(root: Path, rev: str = "HEAD", *, expect_commit: str | None = None) -> bytes:
    """Deterministic, uncompressed ZIP of the app package (executor layout, files at the ZIP root).

    ZIP_STORED, sorted names, fixed timestamp and permissions: the bytes do not depend on
    zlib, the runner or the clock.
    """
    files = package_files(root, rev, expect_commit=expect_commit)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, files[name])
    data = buffer.getvalue()
    if len(data) > MAX_ZIP_BYTES:
        raise ReleaseError("Release ZIP too large")
    return data


def _zip_files(payload: bytes) -> dict:
    """Read the package ZIP back into memory (same limits as the executor), nothing touches disk."""
    files, total = {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            if not 1 <= len(infos) <= MAX_FILES:
                raise ReleaseError("Unexpected number of release files")
            for info in infos:
                name = info.filename
                if (info.is_dir() or name in files
                        or not allowed_name(name)
                        or info.file_size > MAX_FILE_BYTES):
                    raise ReleaseError("Unexpected file in release ZIP")
                total += info.file_size
                if total > MAX_TOTAL_BYTES:
                    raise ReleaseError("Release too large")
                files[name] = archive.read(info)
    except (zipfile.BadZipFile, OSError, RuntimeError, EOFError, NotImplementedError) as exc:
        raise ReleaseError("Release ZIP unreadable") from exc
    return files


def sha256_digest(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _int_id(value) -> bool:
    return type(value) is int and 1 <= value <= 999_999_999_999_999


def check_draft(draft: dict, payload: bytes, *, tag: str, source_commit: str,
                release_id: int, asset_id: int) -> str:
    """Require exactly the approved unpublished draft with the rebuilt ZIP.

    GitHub reports the default branch name as target_commitish for a draft created on an
    already existing tag, so the full SHA or "main" is accepted. The commit binding does
    not rest on that field: the live lightweight tag ref must point at the signed commit
    (verify_approval), the signing certificate carries the workflow SHA, and the manifest
    records it.
    """
    if (not isinstance(draft, dict) or not isinstance(tag, str) or not TAG.fullmatch(tag)
            or not isinstance(source_commit, str) or not SHA.fullmatch(source_commit)
            or not _int_id(release_id) or not _int_id(asset_id)):
        raise ReleaseError("Unexpected release ref, commit or ID")
    if (type(draft.get("id")) is not int or draft["id"] != release_id
            or draft.get("tag_name") != tag
            or draft.get("target_commitish") not in (source_commit, DEFAULT_BRANCH)
            or draft.get("draft") is not True
            or draft.get("prerelease") is not False):
        raise ReleaseError("Expected exactly the approved unpublished draft at the signed commit")
    if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_TOTAL_BYTES + 1024 * 1024:
        raise ReleaseError("Invalid release artifact")
    assets = draft.get("assets")
    if not isinstance(assets, list) or len(assets) != 1:
        raise ReleaseError("Draft must contain exactly one uploaded release ZIP")
    asset = assets[0]
    digest = sha256_digest(payload)
    if (not isinstance(asset, dict) or type(asset.get("id")) is not int
            or asset["id"] != asset_id or asset.get("name") != artifact_name(tag[1:])
            or asset.get("state") != "uploaded"
            or type(asset.get("size")) is not int or asset["size"] != len(payload)):
        raise ReleaseError("Draft asset ID, name, state or size mismatch")
    # GitHub's server-side digest is mandatory; there is no missing-digest bypass.
    if asset.get("digest") != digest:
        raise ReleaseError("Uploaded asset digest differs from the rebuilt ZIP")
    return digest


def build_manifest(draft: dict, payload: bytes, root: Path, *, tag: str,
                   source_commit: str, release_id: int, asset_id: int) -> bytes:
    version = check_tag(tag, _zip_files(payload))
    digest = check_draft(draft, payload, tag=tag, source_commit=source_commit,
                         release_id=release_id, asset_id=asset_id)
    manifest = {
        "schema_version": 1,
        "project_id": PROJECT,
        "source_repository": REPOSITORY,
        "source_commit": source_commit,
        "version": version,
        "target": "ha_app",
        "artifact": {"type": "release_asset", "asset_id": asset_id,
                     "filename": artifact_name(version), "digest": digest},
        "signature": {"type": "sigstore_bundle", "artifact": BUNDLE_NAME},
        "compatibility": {"min_ha_version": MIN_HA_VERSION},
        "activation": {"restart_required": True, "reload_required": False},
        "rollback": {"supported": False, "requires_backup": True},
    }
    validate_schema(manifest)
    return (json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("utf-8")


# ---------------------------------------------------------------- approval

def _reject(message="Invalid external signing approval"):
    raise ReleaseError(message)


def _decode(value: str, *, limit: int) -> bytes:
    if not isinstance(value, str) or not 1 <= len(value) <= limit * 2 or not B64URL.fullmatch(value):
        _reject()
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, base64.binascii.Error):
        _reject()
    if not 1 <= len(raw) <= limit or base64.urlsafe_b64encode(raw).decode().rstrip("=") != value:
        _reject()
    return raw


def canonical(doc: dict) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def _strict_approval_json(raw: bytes) -> dict:
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates,
                         parse_constant=lambda _v: _reject())
    except (ValueError, UnicodeError):
        _reject()
    if not isinstance(obj, dict) or set(obj) != APPROVAL_FIELDS:
        _reject()
    if canonical(obj) != raw:
        _reject("Noncanonical approval payload")
    return obj


def approval_payload(*, tag: str, commit: str, digest: str, release_id: int, asset_id: int,
                     now: int | None = None, nonce: str | None = None,
                     lifetime: int = MAX_APPROVAL_WINDOW) -> bytes:
    """Canonical approval bytes for the owner to sign (offline helper, signs nothing).

    The owner signs DOMAIN + these bytes with the offline Ed25519 approver key. Every value
    is re-checked by verify_approval against the live tag, the draft and the rebuilt ZIP.
    """
    if (not isinstance(tag, str) or not TAG.fullmatch(tag)
            or not isinstance(commit, str) or not SHA.fullmatch(commit)
            or not isinstance(digest, str) or not DIGEST.fullmatch(digest)
            or not _int_id(release_id) or not _int_id(asset_id)):
        raise ReleaseError("Invalid tag, commit, digest or ID")
    moment = int(time.time()) if now is None else now
    if nonce is None:
        import secrets

        nonce = secrets.token_hex(16)
    if (type(moment) is not int or not isinstance(nonce, str) or not NONCE.fullmatch(nonce)
            or type(lifetime) is not int or not 60 <= lifetime <= MAX_APPROVAL_WINDOW):
        raise ReleaseError("Invalid time, nonce or lifetime")
    return canonical({
        "schema_version": 1, "purpose": PURPOSE, "repository": REPOSITORY,
        "workflow": WORKFLOW, "event": EVENT, "ref": "refs/tags/" + tag,
        "source_commit": commit, "draft_release_id": release_id, "asset_id": asset_id,
        "artifact_sha256": digest, "public_log_consent": True,
        "issued_at": moment, "expires_at": moment + lifetime, "nonce": nonce,
    })


def verify_approval(payload_b64: str, signature_b64: str, public_key_b64: str, *,
                    draft: dict, artifact: bytes, tag_ref: dict, tag: str,
                    commit: str, release_id: int, asset_id: int,
                    now: int | None = None, check_expiry: bool = True) -> dict:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    fingerprint = TRUSTED_APPROVER_ED25519_PUBLIC_KEY_SHA256
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
        _reject("No independent approval trust anchor is pinned")
    public_key = _decode(public_key_b64, limit=32)
    signature = _decode(signature_b64, limit=64)
    if len(public_key) != 32 or len(signature) != 64:
        _reject()
    if hashlib.sha256(public_key).hexdigest() != fingerprint:
        _reject("Untrusted approval key")
    raw = _decode(payload_b64, limit=4096)
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, DOMAIN + raw)
    except (ValueError, InvalidSignature):
        _reject("Invalid external approval signature")
    doc = _strict_approval_json(raw)
    if type(doc["schema_version"]) is not int or doc["schema_version"] != 1:
        _reject()
    if (not isinstance(tag, str) or not TAG.fullmatch(tag)
            or doc["purpose"] != PURPOSE or doc["repository"] != REPOSITORY
            or doc["workflow"] != WORKFLOW or doc["event"] != EVENT
            or doc["ref"] != "refs/tags/" + tag
            or not isinstance(commit, str) or not SHA.fullmatch(commit)
            or doc["source_commit"] != commit
            or type(doc["draft_release_id"]) is not int or doc["draft_release_id"] != release_id
            or type(doc["asset_id"]) is not int or doc["asset_id"] != asset_id
            or doc["public_log_consent"] is not True
            or not isinstance(doc["nonce"], str) or not NONCE.fullmatch(doc["nonce"])):
        _reject("Approval scope does not match the requested operation")
    issued, expires = doc["issued_at"], doc["expires_at"]
    moment = int(time.time()) if now is None else now
    if (type(issued) is not int or type(expires) is not int or type(moment) is not int
            or expires <= issued or expires - issued > MAX_APPROVAL_WINDOW
            or (check_expiry and (issued > moment + 60 or moment >= expires))):
        _reject("Approval expired or outside allowed time window")
    if (not isinstance(tag_ref, dict) or tag_ref.get("ref") != "refs/tags/" + tag
            or not isinstance(tag_ref.get("object"), dict)
            or tag_ref["object"].get("type") != "commit"
            or tag_ref["object"].get("sha") != commit):
        _reject("Current GitHub tag is not a lightweight tag on the approved commit")
    digest = check_draft(draft, artifact, tag=tag, source_commit=commit,
                         release_id=release_id, asset_id=asset_id)
    if not DIGEST.fullmatch(str(doc["artifact_sha256"])) or doc["artifact_sha256"] != digest:
        _reject("Approved digest does not match the uploaded artifact")
    return doc


# ---------------------------------------------------------------- signature

class SigstoreVerifier:
    """Offline `sigstore verify github`; identity is bound to this workflow."""

    def __init__(self, *, timeout: int = 50):
        self.timeout = timeout

    def verify(self, manifest: bytes, bundle: bytes, *, tag: str, commit: str) -> None:
        if not manifest or not bundle or len(bundle) > 256 * 1024:
            raise ReleaseError("Missing or oversized signed material")
        identity = f"https://github.com/{REPOSITORY}/{WORKFLOW}@refs/tags/{tag}"
        with tempfile.TemporaryDirectory(prefix="spotify-flex-sig-") as directory:
            path = Path(directory) / "manifest.json"
            bundle_path = Path(directory) / "bundle.sigstore.json"
            path.write_bytes(manifest)
            bundle_path.write_bytes(bundle)
            args = [sys.executable, "-m", "sigstore", "verify", "github", "--offline",
                    "--bundle", str(bundle_path), "--cert-identity", identity,
                    "--repository", REPOSITORY, "--sha", commit,
                    "--ref", "refs/tags/" + tag, "--trigger", EVENT, str(path)]
            try:
                proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, timeout=self.timeout, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ReleaseError("Sigstore verification unavailable") from exc
            if proc.returncode != 0:
                raise ReleaseError("Sigstore verification failed")


def verify_signed(manifest: bytes, bundle: bytes, draft: dict, artifact: bytes, root: Path, *,
                  tag: str, commit: str, release_id: int, asset_id: int, verifier=None) -> None:
    # The signed bytes must equal the manifest we would build ourselves.
    expected = build_manifest(draft, artifact, root, tag=tag, source_commit=commit,
                              release_id=release_id, asset_id=asset_id)
    if manifest != expected:
        raise ReleaseError("Signed manifest differs from the expected manifest")
    (verifier if verifier is not None else SigstoreVerifier()).verify(
        manifest, bundle, tag=tag, commit=commit)
