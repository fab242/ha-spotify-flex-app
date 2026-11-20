"""Command line entry points used by .github/workflows/release.yml.

python -m release_tools.cli <build-zip|approval-payload|prepare-manifest|verify-approval|verify-signed|check-wheelhouse>
No command signs, uploads, publishes or writes to GitHub. approval-payload is the only command
meant for the owner's terminal: it writes the bytes the owner signs offline, and signs nothing.
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path

from release_tools import lib, wheelhouse


def _json_file(path: Path) -> dict:
    return lib.load_json(path.read_bytes())


def _common(parser: argparse.ArgumentParser, *, release: bool = True) -> None:
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--tag", required=True)
    if release:
        parser.add_argument("--commit", required=True)
        parser.add_argument("--release-id", type=int, required=True)
        parser.add_argument("--asset-id", type=int, required=True)
        parser.add_argument("--release-json", type=Path, required=True)
        parser.add_argument("--artifact", type=Path, required=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Offline Spotify Flex app release tooling")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build-zip")
    _common(p, release=False)
    p.add_argument("--rev", default="HEAD", help="git revision to package (default HEAD)")
    p.add_argument("--commit", help="expected full commit SHA of --rev")
    p.add_argument("--output", type=Path, required=True)

    p = sub.add_parser("approval-payload", help="write canonical approval bytes for the owner to sign")
    p.add_argument("--tag", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--digest", required=True, help="sha256:<hex> printed by build-zip")
    p.add_argument("--release-id", type=int, required=True, help="numeric ID of the draft release")
    p.add_argument("--asset-id", type=int, required=True, help="numeric ID of the uploaded ZIP asset")
    p.add_argument("--output", type=Path, required=True, help="canonical approval JSON")
    p.add_argument("--sign-input", type=Path, required=True, help="domain-separated bytes to sign")

    p = sub.add_parser("prepare-manifest")
    _common(p)
    p.add_argument("--output", type=Path, required=True)

    p = sub.add_parser("verify-approval")
    _common(p)
    p.add_argument("--tag-ref-json", type=Path, required=True)
    p.add_argument("--no-expiry-check", action="store_true",
                   help="only for the verify job after signing; scope and signature stay enforced")

    p = sub.add_parser("verify-signed")
    _common(p)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--bundle", type=Path, required=True)

    p = sub.add_parser("check-wheelhouse")
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--wheelhouse", type=Path, required=True)

    args = ap.parse_args(argv)
    if args.command == "check-wheelhouse":
        return wheelhouse.main(["--lock", str(args.lock), "--wheelhouse", str(args.wheelhouse)])
    try:
        if args.command == "build-zip":
            lib.check_tag(args.tag, lib.package_files(args.root, args.rev, expect_commit=args.commit))
            data = lib.build_zip(args.root, args.rev, expect_commit=args.commit)
            args.output.write_bytes(data)
            print(lib.sha256_digest(data))
            return 0
        if args.command == "approval-payload":
            raw = lib.approval_payload(tag=args.tag, commit=args.commit, digest=args.digest,
                                       release_id=args.release_id, asset_id=args.asset_id)
            args.output.write_bytes(raw)
            args.sign_input.write_bytes(lib.DOMAIN + raw)
            print(base64.urlsafe_b64encode(raw).decode().rstrip("="))
            return 0
        draft = _json_file(args.release_json)
        artifact = args.artifact.read_bytes()
        ids = dict(tag=args.tag, commit=args.commit, release_id=args.release_id, asset_id=args.asset_id)
        if args.command == "prepare-manifest":
            data = lib.build_manifest(draft, artifact, args.root, tag=args.tag,
                                      source_commit=args.commit, release_id=args.release_id,
                                      asset_id=args.asset_id)
            args.output.write_bytes(data)
            print("Manifest structurally valid; NOT signed")
        elif args.command == "verify-approval":
            lib.verify_approval(
                os.environ.get("RELEASE_APPROVAL_PAYLOAD_B64", ""),
                os.environ.get("RELEASE_APPROVAL_SIGNATURE_B64", ""),
                os.environ.get("RELEASE_APPROVAL_PUBLIC_KEY_B64", ""),
                draft=draft, artifact=artifact, tag_ref=_json_file(args.tag_ref_json),
                check_expiry=not args.no_expiry_check, **ids)
            print("External Ed25519 approval verified; nothing was signed")
        else:
            lib.verify_signed(args.manifest.read_bytes(), args.bundle.read_bytes(), draft,
                              artifact, args.root, **ids)
            print("Signature and draft binding verified; NOT published")
        return 0
    except (lib.ReleaseError, OSError, ValueError, KeyError) as exc:
        print(f"{args.command} DENIED (no GitHub action taken): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
