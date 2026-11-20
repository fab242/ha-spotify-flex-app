import json
import subprocess
from unittest import mock

from release_tools import lib
from tests_release.common import (ASSET_ID, COMMIT, NOW, RELEASE_ID, TAG, ReleaseCase, b64,
                                  make_draft, tag_ref)


class ApprovalTests(ReleaseCase):
    def good(self, **over):
        return self.approver.sign(self.approver.payload(self.digest, **over))

    def test_valid_approval(self):
        doc = self.verify(self.good())
        self.assertEqual(doc["artifact_sha256"], self.digest)

    def test_fails_closed_without_pinned_trust_anchor(self):
        triple = self.good()
        for empty in ("", None, "xyz", "A" * 64):
            with mock.patch.object(lib, "TRUSTED_APPROVER_ED25519_PUBLIC_KEY_SHA256", empty):
                with self.subTest(pin=empty), self.assertRaises(lib.ReleaseError):
                    self.verify(triple)

    def test_shipped_trust_anchor_is_the_reviewed_fingerprint(self):
        import importlib
        fresh = importlib.reload(lib)
        pinned = fresh.TRUSTED_APPROVER_ED25519_PUBLIC_KEY_SHA256
        self.assertEqual(pinned, "f24125d2c0e4cc744b293690f9223664d97496c3336824b783e93bc1c36c2162")
        self.assertRegex(pinned, r"^[0-9a-f]{64}$")
        # Must not be the Sigstore pilot approver or the GHCR issuer key.
        self.assertNotIn(pinned, {"cfd978f03831869739119286ea3243db271683d99420850b5a4284c0915028cd",
                                  "be146bf55951c0d91ef6a07efc15878fef6782bd5d89d59ebe44c0a9c3b53039"})

    def test_shipped_anchor_rejects_unknown_keys(self):
        # Without the test patch the real pin is active: a fresh random key is untrusted.
        from tests_release.common import Approver
        stranger = Approver()
        with mock.patch.object(lib, "TRUSTED_APPROVER_ED25519_PUBLIC_KEY_SHA256",
                               "f24125d2c0e4cc744b293690f9223664d97496c3336824b783e93bc1c36c2162"):
            with self.assertRaises(lib.ReleaseError):
                self.verify(stranger.sign(stranger.payload(self.digest)))

    def test_untrusted_key_and_bad_signature(self):
        from tests_release.common import Approver
        other = Approver()
        with self.assertRaises(lib.ReleaseError):
            self.verify(other.sign(other.payload(self.digest)))
        payload, signature, key = self.good()
        flipped = b64(bytes([signature_byte ^ 1 if i == 0 else signature_byte
                             for i, signature_byte in enumerate(__import__("base64").urlsafe_b64decode(signature + "==")) ]))
        with self.assertRaises(lib.ReleaseError):
            self.verify((payload, flipped, key))

    def test_domain_separation(self):
        doc = self.approver.payload(self.digest)
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.approver.sign(doc, domain=b"MCP-SIGSTORE-PILOT-EXTERNAL-APPROVAL-V1\x00"))

    def test_shared_approver_key_cannot_be_replayed_across_projects(self):
        # The approver key is shared by all release projects (owner decision 2026-11-13).
        # Domain and purpose are therefore project specific and must differ from the others.
        self.assertEqual(lib.DOMAIN, b"HA-SPOTIFY-FLEX-APP-RELEASE-EXTERNAL-APPROVAL-V1\x00")
        self.assertEqual(lib.PURPOSE, "ha-spotify-flex-app-release-public-log-and-signature-v1")
        others = {
            "Delivery": (b"DELIVERY-RELEASE-EXTERNAL-APPROVAL-V1\x00",
                         "delivery-release-public-log-and-signature-v1", "fab242/Delivery"),
            "aligner": (b"FLEX-LYRICS-ALIGNER-RELEASE-EXTERNAL-APPROVAL-V1\x00",
                        "flex-lyrics-aligner-release-public-log-and-signature-v1",
                        "fab242/flex-lyrics-aligner"),
        }
        for label, (domain, purpose, repository) in others.items():
            with self.subTest(label):
                self.assertNotEqual(lib.DOMAIN, domain)
                # same key, same fields, but signed under the other project's domain
                with self.assertRaises(lib.ReleaseError):
                    self.verify(self.approver.sign(self.approver.payload(self.digest), domain=domain))
                # a complete approval of the other project, signed under its own domain
                foreign = self.approver.payload(self.digest, purpose=purpose, repository=repository)
                with self.assertRaises(lib.ReleaseError):
                    self.verify(self.approver.sign(foreign, domain=domain))
                # the other project's scope smuggled under our domain
                with self.assertRaises(lib.ReleaseError):
                    self.verify(self.approver.sign(foreign))

    def test_scope_mismatches(self):
        cases = {
            "purpose": {"purpose": "other"}, "repository": {"repository": "fab242/MCP"},
            "repository case": {"repository": "fab242/Spotify-Flex"},
            "workflow": {"workflow": ".github/workflows/other.yml"}, "event": {"event": "push"},
            "ref": {"ref": "refs/tags/v9.9.9"}, "commit": {"source_commit": "b" * 40},
            "draft": {"draft_release_id": RELEASE_ID + 1}, "asset": {"asset_id": ASSET_ID + 1},
            "consent": {"public_log_consent": False}, "digest": {"artifact_sha256": "sha256:" + "1" * 64},
            "nonce": {"nonce": "short"}, "bool id": {"draft_release_id": True},
            "schema": {"schema_version": 2},
        }
        for label, over in cases.items():
            with self.subTest(label), self.assertRaises(lib.ReleaseError):
                self.verify(self.good(**over))

    def test_time_window(self):
        for label, over in {
            "expired": {"issued_at": NOW - 600, "expires_at": NOW - 1},
            "future": {"issued_at": NOW + 120, "expires_at": NOW + 400},
            "too long": {"issued_at": NOW - 10, "expires_at": NOW + 1000},
            "inverted": {"issued_at": NOW, "expires_at": NOW - 5},
            "float": {"issued_at": float(NOW - 10), "expires_at": NOW + 100},
        }.items():
            with self.subTest(label), self.assertRaises(lib.ReleaseError):
                self.verify(self.good(**over))

    def test_payload_shape(self):
        doc = self.approver.payload(self.digest)
        extra = dict(doc, extra=1)
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.approver.sign(extra))
        pretty = json.dumps(doc, sort_keys=True, indent=1).encode()
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.approver.sign(doc, raw=pretty))
        duplicate = b'{"schema_version":1,"schema_version":1}'
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.approver.sign(doc, raw=duplicate))

    def test_encoding_is_strict(self):
        payload, signature, key = self.good()
        for triple in ((payload + "=", signature, key), (payload, signature + "!", key),
                       ("", signature, key), (payload, signature, key[:-2])):
            with self.subTest(triple=triple[0][-3:]), self.assertRaises(lib.ReleaseError):
                self.verify(triple)

    def test_expiry_can_be_skipped_only_by_flag_but_scope_stays_enforced(self):
        late = self.good(issued_at=NOW - 800, expires_at=NOW - 10)
        with self.assertRaises(lib.ReleaseError):
            self.verify(late)
        self.verify(late, check_expiry=False)
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.good(issued_at=NOW - 2000, expires_at=NOW - 10), check_expiry=False)
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.good(source_commit="b" * 40, issued_at=NOW - 800, expires_at=NOW - 10),
                        check_expiry=False)

    def test_tag_snapshot_must_be_lightweight_commit_tag(self):
        for ref in (tag_ref(object={"type": "tag", "sha": COMMIT}),
                    tag_ref(object={"type": "commit", "sha": "c" * 40}),
                    tag_ref(ref="refs/tags/v9.9.9"), {}, []):
            with self.subTest(ref=str(ref)[:30]), self.assertRaises(lib.ReleaseError):
                self.verify(self.good(), tag_ref=ref)

    def test_branch_name_target_does_not_weaken_the_tag_binding(self):
        draft = make_draft(self.zip, target_commitish="main")
        self.verify(self.good(), draft=draft)
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.good(), draft=draft, tag_ref=tag_ref(object={"type": "commit", "sha": "c" * 40}))

    def test_draft_and_artifact_rechecked(self):
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.good(), draft=make_draft(self.zip, draft=False))
        with self.assertRaises(lib.ReleaseError):
            self.verify(self.good(), artifact=self.zip + b"\0")


class VerifySignedTests(ReleaseCase):
    def setUp(self):
        super().setUp()
        self.signed = self.manifest()

    def run_verify(self, manifest=None, verifier=None, draft=None, bundle=b"{}"):
        return lib.verify_signed(manifest if manifest is not None else self.signed, bundle,
                                 draft or self.draft, self.zip, self.root, tag=TAG, commit=COMMIT,
                                 release_id=RELEASE_ID, asset_id=ASSET_ID, verifier=verifier)

    def test_success_calls_verifier_with_bound_identity(self):
        verifier = mock.Mock()
        self.run_verify(verifier=verifier)
        verifier.verify.assert_called_once_with(self.signed, b"{}", tag=TAG, commit=COMMIT)

    def test_manifest_drift_is_rejected_before_signature_check(self):
        verifier = mock.Mock()
        doc = json.loads(self.signed)
        doc["activation"]["restart_required"] = False
        tampered = (json.dumps(doc, sort_keys=True, indent=2) + "\n").encode()
        with self.assertRaises(lib.ReleaseError):
            self.run_verify(manifest=tampered, verifier=verifier)
        verifier.verify.assert_not_called()

    def test_verifier_failure_propagates(self):
        verifier = mock.Mock()
        verifier.verify.side_effect = lib.ReleaseError("Sigstore verification failed")
        with self.assertRaises(lib.ReleaseError):
            self.run_verify(verifier=verifier)

    def test_draft_drift_rejected(self):
        with self.assertRaises(lib.ReleaseError):
            self.run_verify(draft=make_draft(self.zip, draft=False), verifier=mock.Mock())


class SigstoreCommandTests(ReleaseCase):
    def run_real(self, returncode=0, exc=None, bundle=b"{}"):
        with mock.patch.object(lib.subprocess, "run") as run:
            if exc:
                run.side_effect = exc
            else:
                run.return_value = subprocess.CompletedProcess([], returncode)
            lib.SigstoreVerifier().verify(b"manifest", bundle, tag=TAG, commit=COMMIT)
        return run

    def test_command_binds_repo_workflow_tag_commit_trigger_offline(self):
        args = self.run_real().call_args.args[0]
        self.assertEqual(args[1:5], ["-m", "sigstore", "verify", "github"])
        pairs = dict(zip(args[5:-1:1], args[6:]))
        self.assertIn("--offline", args)
        self.assertEqual(pairs["--cert-identity"],
                         "https://github.com/fab242/ha-spotify-flex-app/.github/workflows/release.yml@refs/tags/v1.2.3")
        self.assertEqual(pairs["--repository"], "fab242/ha-spotify-flex-app")
        self.assertEqual(pairs["--sha"], COMMIT)
        self.assertEqual(pairs["--ref"], "refs/tags/v1.2.3")
        self.assertEqual(pairs["--trigger"], "workflow_dispatch")

    def test_failure_modes(self):
        with self.assertRaises(lib.ReleaseError):
            self.run_real(returncode=1)
        with self.assertRaises(lib.ReleaseError):
            self.run_real(exc=OSError("missing"))
        with self.assertRaises(lib.ReleaseError):
            self.run_real(exc=subprocess.TimeoutExpired("x", 1))
        with self.assertRaises(lib.ReleaseError):
            self.run_real(bundle=b"")
        with self.assertRaises(lib.ReleaseError):
            self.run_real(bundle=b"x" * (256 * 1024 + 1))
