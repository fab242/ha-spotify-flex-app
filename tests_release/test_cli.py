import contextlib
import io
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from release_tools import cli, lib
from tests_release.common import ASSET_ID, COMMIT, RELEASE_ID, TAG, ReleaseCase, make_draft, tag_ref


class CliTests(ReleaseCase):
    def run_cli(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or {}, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(map(str, argv)))
        return code, out.getvalue(), err.getvalue()

    def files(self, directory):
        base = Path(directory)
        (base / "draft.json").write_text(json.dumps(self.draft))
        (base / "tag.json").write_text(json.dumps(tag_ref()))
        (base / "ha-spotify-flex-app-1.2.3.zip").write_bytes(self.zip)
        return base

    def common(self, base):
        return ["--root", self.root, "--tag", TAG, "--commit", COMMIT, "--release-id", RELEASE_ID,
                "--asset-id", ASSET_ID, "--release-json", base / "draft.json",
                "--artifact", base / "ha-spotify-flex-app-1.2.3.zip"]

    def test_build_zip_matches_library_and_requires_matching_tag(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "x.zip"
            code, stdout, _ = self.run_cli("build-zip", "--root", self.root, "--tag", TAG, "--output", out)
            self.assertEqual((code, stdout.strip(), out.read_bytes()), (0, self.digest, self.zip))
            code, _, err = self.run_cli("build-zip", "--root", self.root, "--tag", "v9.9.9", "--output", out)
            self.assertEqual(code, 1)
            code, _, _ = self.run_cli("build-zip", "--root", self.root, "--tag", TAG, "--rev", "HEAD",
                                      "--commit", "b" * 40, "--output", out)
            self.assertEqual(code, 1)
            head = lib.resolve_commit(self.root, "HEAD")
            code, _, _ = self.run_cli("build-zip", "--root", self.root, "--tag", TAG, "--rev", "HEAD",
                                      "--commit", head, "--output", out)
            self.assertEqual(code, 0)
            self.assertIn("DENIED", err)

    def test_prepare_manifest_and_signed_verification_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self.files(directory)
            output = base / "release-manifest.json"
            code, _, _ = self.run_cli("prepare-manifest", *self.common(base), "--output", output)
            self.assertEqual(code, 0)
            self.assertEqual(output.read_bytes(), self.manifest())
            (base / "bundle.json").write_text("{}")
            ok = mock.Mock()
            with mock.patch.object(lib, "SigstoreVerifier", return_value=ok):
                code, _, _ = self.run_cli("verify-signed", *self.common(base),
                                          "--manifest", output, "--bundle", base / "bundle.json")
            self.assertEqual(code, 0)
            ok.verify.assert_called_once()

    def test_verify_approval_reads_env_and_fails_without_it(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self.files(directory)
            args = ("verify-approval", *self.common(base), "--tag-ref-json", base / "tag.json")
            payload, signature, key = self.approver.sign(self.approver.payload(self.digest, issued_at=1, expires_at=2))
            with mock.patch.object(lib.time, "time", return_value=1):
                code, out, _ = self.run_cli(*args, env={
                    "RELEASE_APPROVAL_PAYLOAD_B64": payload, "RELEASE_APPROVAL_SIGNATURE_B64": signature,
                    "RELEASE_APPROVAL_PUBLIC_KEY_B64": key})
            self.assertEqual(code, 0)
            self.assertIn("nothing was signed", out)
            code, _, err = self.run_cli(*args, env={
                "RELEASE_APPROVAL_PAYLOAD_B64": "", "RELEASE_APPROVAL_SIGNATURE_B64": "",
                "RELEASE_APPROVAL_PUBLIC_KEY_B64": ""})
            self.assertEqual(code, 1)
            self.assertIn("DENIED", err)

    def test_approval_payload_round_trip_with_offline_signature(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self.files(directory)
            payload_file, sign_input = base / "approval.json", base / "approval-to-sign.bin"
            code, out, _ = self.run_cli(
                "approval-payload", "--tag", TAG, "--commit", COMMIT, "--digest", self.digest,
                "--release-id", RELEASE_ID, "--asset-id", ASSET_ID,
                "--output", payload_file, "--sign-input", sign_input)
            self.assertEqual(code, 0)
            raw = payload_file.read_bytes()
            self.assertEqual(sign_input.read_bytes(), lib.DOMAIN + raw)
            doc = json.loads(raw)
            self.assertEqual(set(doc), lib.APPROVAL_FIELDS)
            self.assertEqual(raw, lib.canonical(doc))
            self.assertEqual(doc["expires_at"] - doc["issued_at"], 900)
            self.assertEqual((doc["ref"], doc["source_commit"], doc["artifact_sha256"]),
                             ("refs/tags/" + TAG, COMMIT, self.digest))
            self.assertEqual((doc["draft_release_id"], doc["asset_id"]), (RELEASE_ID, ASSET_ID))
            self.assertIs(doc["public_log_consent"], True)
            # The owner signs exactly the sign-input bytes; the workflow then accepts the triple.
            from tests_release.common import b64
            triple = (out.strip(), b64(self.approver.key.sign(sign_input.read_bytes())),
                      b64(self.approver.public))
            self.assertEqual(triple[0], b64(raw))
            verified = lib.verify_approval(*triple, draft=self.draft, artifact=self.zip,
                                           tag_ref=tag_ref(), tag=TAG, commit=COMMIT,
                                           release_id=RELEASE_ID, asset_id=ASSET_ID)
            self.assertEqual(verified["nonce"], doc["nonce"])

    def test_approval_payload_rejects_bad_inputs_and_writes_nothing(self):
        good = {"--tag": TAG, "--commit": COMMIT, "--digest": self.digest,
                "--release-id": RELEASE_ID, "--asset-id": ASSET_ID}
        for flag, bad in (("--tag", "v1.2"), ("--tag", "v1.2.3-rc1"), ("--commit", "abc"),
                          ("--digest", "sha256:xyz"), ("--digest", "e" * 64),
                          ("--release-id", 0), ("--asset-id", -5), ("--asset-id", 10 ** 16)):
            with tempfile.TemporaryDirectory() as directory, self.subTest(flag=flag, bad=bad):
                base = Path(directory)
                argv = []
                for name, value in dict(good, **{flag: bad}).items():
                    argv += [name, value]
                code, _, err = self.run_cli("approval-payload", *argv, "--output", base / "a.json",
                                            "--sign-input", base / "a.bin")
                self.assertEqual(code, 1)
                self.assertIn("DENIED", err)
                self.assertEqual(list(base.iterdir()), [])

    def test_approval_payload_limits(self):
        make = lambda **over: lib.approval_payload(**dict(
            dict(tag=TAG, commit=COMMIT, digest=self.digest, release_id=RELEASE_ID, asset_id=ASSET_ID), **over))
        fixed = json.loads(make(now=1000, nonce="ab" * 16, lifetime=60))
        self.assertEqual((fixed["issued_at"], fixed["expires_at"], fixed["nonce"]), (1000, 1060, "ab" * 16))
        self.assertNotEqual(json.loads(make())["nonce"], json.loads(make())["nonce"])
        for over in ({"lifetime": 901}, {"lifetime": 59}, {"lifetime": 60.0}, {"nonce": "short"},
                     {"nonce": "AB" * 16}, {"release_id": True}, {"now": 1.5}):
            with self.subTest(over=over), self.assertRaises(lib.ReleaseError):
                make(**over)

    def test_errors_do_not_leak_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            base = self.files(directory)
            (base / "draft.json").write_text(json.dumps(make_draft(self.zip, draft=False)))
            code, out, err = self.run_cli("prepare-manifest", *self.common(base), "--output", base / "m.json")
            self.assertEqual(code, 1)
            self.assertFalse((base / "m.json").exists())
            self.assertNotIn(COMMIT, out + err)
