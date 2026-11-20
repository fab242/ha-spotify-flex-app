"""Shared fixtures for the offline release tests (stdlib unittest only)."""
from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from release_tools import lib

COMMIT = "a" * 40
TAG = "v1.2.3"
RELEASE_ID = 4242
ASSET_ID = 777
NOW = 1_800_000_000


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


BASE = {"aarch64": "ghcr.io/home-assistant/aarch64-base@sha256:" + "1" * 64,
        "amd64": "ghcr.io/home-assistant/amd64-base@sha256:" + "2" * 64}
GOLANG = "docker.io/library/golang@sha256:" + "3" * 64


def app_config(version: str) -> dict:
    return {"name": "Test App", "version": version, "slug": "spotify_flex", "description": "synthetic",
            "url": "https://example.invalid", "arch": ["aarch64", "amd64"], "init": False,
            "startup": "services", "boot": "auto", "host_network": True, "ingress": True,
            "ingress_port": 8099, "panel_icon": "mdi:spotify", "panel_title": "Test",
            "homeassistant_api": True, "hassio_api": True, "discovery": ["spotify_flex_app"],
            "map": [{"type": "addon_config", "read_only": False}],
            "options": {"device_name": "x"}, "schema": {"device_name": "str"}}


def dockerfile_text() -> str:
    return ("ARG BUILD_ARCH\n# comment\nFROM %s AS build\nRUN true\n" % GOLANG
            + "".join("FROM %s AS base-%s\n" % (BASE[a], a) for a in sorted(BASE))
            + "FROM base-${BUILD_ARCH}\nCOPY rootfs /\n")


def make_root(directory: str, version: str = "1.2.3") -> Path:
    root = Path(directory)
    addon = root / lib.ADDON_DIR
    s6 = addon / "rootfs/etc/s6-overlay/s6-rc.d"
    (s6 / "init-flex").mkdir(parents=True)
    (s6 / "user/contents.d").mkdir(parents=True)
    (addon / "rootfs/opt/flex/flex").mkdir(parents=True)
    (addon / "eq").mkdir()
    (addon / "config.yaml").write_text(json.dumps(app_config(version), indent=2) + "\n")
    (addon / "build.yaml").write_text(json.dumps({"build_from": BASE}, indent=2) + "\n")
    (addon / "Dockerfile").write_text(dockerfile_text())
    (addon / "DOCS.md").write_text("docs\n")
    (addon / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
    (addon / "eq" / "flexeq.c").write_text("int main(void){return 0;}\n")
    (s6 / "init-flex" / "up-script").write_text("#!/bin/sh\n")
    (s6 / "init-flex" / "type").write_text("oneshot\n")
    (s6 / "user/contents.d" / "init-flex").write_text("")
    (addon / "rootfs/opt/flex/flex/__init__.py").write_text("")
    (addon / "rootfs/opt/flex/flex/server.py").write_text("VALUE = 1\n")
    git(root, "init", "-q")
    commit(root)
    return root


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
                   check=True, capture_output=True)


def commit(root, message="c"):
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "--allow-empty", "-m", message)


def make_draft(payload: bytes, **over) -> dict:
    draft = {
        "id": RELEASE_ID, "tag_name": TAG, "target_commitish": COMMIT,
        "draft": True, "prerelease": False,
        "assets": [{"id": ASSET_ID, "name": lib.artifact_name(TAG[1:]), "state": "uploaded",
                    "size": len(payload), "digest": lib.sha256_digest(payload)}],
    }
    draft.update(over)
    return draft


def tag_ref(**over) -> dict:
    ref = {"ref": "refs/tags/" + TAG, "object": {"type": "commit", "sha": COMMIT}}
    ref.update(over)
    return ref


class Approver:
    """An in-test Ed25519 approver; its fingerprint is patched in as the trust anchor."""

    def __init__(self):
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.fingerprint = hashlib.sha256(self.public).hexdigest()

    def payload(self, digest: str, **over) -> dict:
        doc = {
            "schema_version": 1, "purpose": lib.PURPOSE, "repository": lib.REPOSITORY,
            "workflow": lib.WORKFLOW, "event": lib.EVENT, "ref": "refs/tags/" + TAG,
            "source_commit": COMMIT, "draft_release_id": RELEASE_ID, "asset_id": ASSET_ID,
            "artifact_sha256": digest, "public_log_consent": True,
            "issued_at": NOW - 30, "expires_at": NOW + 300, "nonce": "0123456789abcdef" * 2,
        }
        doc.update(over)
        return doc

    def sign(self, doc: dict, *, raw: bytes | None = None, domain: bytes = lib.DOMAIN):
        raw = raw if raw is not None else json.dumps(
            doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        return b64(raw), b64(self.key.sign(domain + raw)), b64(self.public)


class ReleaseCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = make_root(tmp.name)
        self.zip = lib.build_zip(self.root)
        self.draft = make_draft(self.zip)
        self.digest = lib.sha256_digest(self.zip)
        self.approver = Approver()
        patcher = mock.patch.object(lib, "TRUSTED_APPROVER_ED25519_PUBLIC_KEY_SHA256",
                                    self.approver.fingerprint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def verify(self, triple, **over):
        args = dict(draft=self.draft, artifact=self.zip, tag_ref=tag_ref(), tag=TAG,
                    commit=COMMIT, release_id=RELEASE_ID, asset_id=ASSET_ID, now=NOW)
        args.update(over)
        return lib.verify_approval(*triple, **args)

    def manifest(self, **over):
        args = dict(tag=TAG, source_commit=COMMIT, release_id=RELEASE_ID, asset_id=ASSET_ID)
        args.update(over)
        return lib.build_manifest(self.draft, self.zip, self.root, **args)
