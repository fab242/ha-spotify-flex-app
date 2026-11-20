"""Static guards for the release workflows and the signer lock (text-based, no PyYAML)."""
import re
import tempfile
import unittest
from pathlib import Path

from release_tools import lib, wheelhouse

ROOT = Path(__file__).resolve().parents[1]
RELEASE = (ROOT / ".github/workflows/release.yml").read_text()
CHECKS = (ROOT / ".github/workflows/release-checks.yml").read_text()
LOCK = (ROOT / "requirements-release-signing.lock").read_text()


def jobs(text):
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([a-z-]+):\n", body)
    return dict(zip(parts[1::2], parts[2::2]))


class ReleaseWorkflowTests(unittest.TestCase):
    def test_only_manual_dispatch_and_empty_default_permissions(self):
        head = RELEASE.split("\njobs:\n", 1)[0]
        triggers = head.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"(?m)^  ([a-z_]+):", triggers), ["workflow_dispatch"])
        self.assertIn("\npermissions: {}\n", head)

    def test_filename_and_identity_constants_agree(self):
        self.assertTrue((ROOT / lib.WORKFLOW).is_file())
        self.assertEqual(lib.EVENT, "workflow_dispatch")
        self.assertEqual(lib.REPOSITORY, "fab242/ha-spotify-flex-app")
        self.assertEqual(RELEASE.count("github.repository == 'fab242/ha-spotify-flex-app'"), 4)
        self.assertEqual(RELEASE.count("https://api.github.com/repos/fab242/ha-spotify-flex-app/"), 4)
        self.assertEqual(len(re.findall(r"api\.github\.com/repos/", RELEASE)), 4)
        # nothing of the project this tooling was ported from may remain in the workflows
        for text in (RELEASE, CHECKS):
            self.assertNotIn("delivery", text.lower())
        self.assertEqual(RELEASE.count('"ha-spotify-flex-app-${GITHUB_REF_NAME#v}.zip"'), 9)

    def test_oidc_only_in_sign_job(self):
        parts = jobs(RELEASE)
        self.assertEqual(list(parts), ["snapshot", "authorize", "sign", "verify"])
        self.assertEqual(RELEASE.count("id-token: write"), 1)
        self.assertIn("id-token: write", parts["sign"])
        self.assertEqual(parts["sign"].count("sigstore sign"), 1)
        self.assertNotIn("sigstore sign", parts["snapshot"] + parts["authorize"] + parts["verify"])
        for name in ("snapshot", "authorize", "verify"):
            self.assertNotIn("id-token:", parts[name])

    def test_no_write_permissions_anywhere_except_snapshot_read(self):
        self.assertEqual(re.findall(r"(?m)^\s+([a-z-]+): write", CHECKS), [])
        # contents: write exists only because drafts are invisible to contents: read tokens
        # (HTTP 403, measured in fab242/Delivery); it is confined to the snapshot job, which performs ONE GET.
        self.assertEqual(re.findall(r"(?m)^\s+([a-z-]+): write", RELEASE), ["contents", "id-token"])
        parts = jobs(RELEASE)
        self.assertEqual(parts["snapshot"].count("contents: write"), 1)
        self.assertEqual(RELEASE.count("contents: write"), 1)
        for name in ("authorize", "sign", "verify"):
            self.assertNotIn("contents: write", parts[name])
            self.assertIn("contents: read", parts[name])
        snap = parts["snapshot"]
        self.assertEqual(snap.count("curl "), 1)
        self.assertNotIn("--request", snap)
        self.assertNotIn("--data", snap)
        for forbidden in ("actions/checkout", "secrets.", "id-token", "--location", " -L "):
            self.assertNotIn(forbidden, snap)
        self.assertEqual(re.findall(r"(?m)^\s+uses: (\S+)@", snap), ["actions/upload-artifact"])
        self.assertIn("/releases/$RELEASE_DRAFT_ID", snap)
        self.assertIn('d.get("draft") is True', snap)
        self.assertIn('d.get("id") == int(os.environ["RELEASE_DRAFT_ID"])', snap)
        self.assertNotIn("needs:", snap)
        self.assertEqual(len(re.findall(r"(?m)^\s+run: \|", snap)), 1)
        self.assertIn("path: draft-release.json", snap)
        for forbidden in ("-X", " -d ", " -T ", "--upload-file", " -F ", "--form", "--json",
                          "wget", "urllib", "requests", "gh ", "git "):
            self.assertNotIn(forbidden, snap)
        for name in ("authorize", "sign", "verify"):
            self.assertNotIn("/releases/", parts[name])
            self.assertEqual(parts[name].count("spotify-flex-app-release-draft-snapshot"), 1)
            # never unpack the snapshot artifact into the checkout: a poisoned artifact must not overwrite code
            self.assertRegex(parts[name], r"name: spotify-flex-app-release-draft-snapshot\n\s+path: snapshot\n")
            self.assertEqual(parts[name].count('[[ "$(ls -A snapshot)" == "draft-release.json" ]] || exit 1'), 1)
            self.assertNotIn("--release-json draft-release.json", parts[name])
            self.assertEqual(parts[name].count("git/ref/tags/$GITHUB_REF_NAME"), 1)
        for forbidden in ("gh release", "gh api", "-X POST", "--request POST", "--method POST", "git push", "git tag"):
            self.assertNotIn(forbidden, RELEASE)

    def test_every_job_is_guarded_and_repeats_the_consent(self):
        for name, body in jobs(RELEASE).items():
            with self.subTest(name):
                self.assertIn("inputs.public_log_ack == 'I_AUTHORIZE_PUBLIC_SIGSTORE_LOG'", body)
                self.assertIn("github.ref_type == 'tag'", body)
                self.assertIn("timeout-minutes", body)
        for name in ("authorize", "sign", "verify"):
            self.assertIn("needs.snapshot.result == 'success'", jobs(RELEASE)[name])
        for name in ("sign", "verify"):
            self.assertIn("needs.authorize.result == 'success'", jobs(RELEASE)[name])
        self.assertIn("needs.sign.result == 'success'", jobs(RELEASE)["verify"])

    def test_sign_job_repeats_all_checks_before_signing(self):
        sign = jobs(RELEASE)["sign"]
        order = [sign.index(marker) for marker in (
            "check-wheelhouse", "build-zip", "verify-approval", "prepare-manifest",
            "cmp --silent preflight/release-manifest.json", "sigstore sign")]
        self.assertEqual(order, sorted(order))

    def test_actions_are_pinned_to_full_commit_shas(self):
        for text in (RELEASE, CHECKS):
            uses = re.findall(r"(?m)^\s+uses: (\S+)", text)
            self.assertTrue(uses)
            for ref in uses:
                self.assertRegex(ref, r"^[\w./-]+@[0-9a-f]{40}$")

    def test_no_inputs_or_github_context_expanded_inside_shell(self):
        for block in re.findall(r"(?ms)^\s+run: \|\n(.*?)(?=^\s+- name:|\Z)", RELEASE + CHECKS):
            self.assertNotIn("${{", block)

    def test_checkout_never_persists_credentials(self):
        for text in (RELEASE, CHECKS):
            self.assertEqual(text.count("actions/checkout@"), text.count("persist-credentials: false"))

    def test_wheels_installed_offline_with_hashes_only(self):
        self.assertNotIn("pip install -r", RELEASE)
        blocks = re.findall(r"pip install(?:[^\n]*\\\n)*[^\n]*", RELEASE + CHECKS)
        self.assertGreaterEqual(len(blocks), 4)
        for block in blocks:
            for flag in ("--no-index", "--require-hashes", "--only-binary=:all:"):
                self.assertIn(flag, block)
        self.assertIn("pip download --only-binary=:all: --require-hashes", RELEASE)

    def test_expiry_skip_only_in_verify_and_zip_comes_from_git_head(self):
        parts = jobs(RELEASE)
        self.assertEqual(RELEASE.count("--no-expiry-check"), 1)
        self.assertIn("--no-expiry-check", parts["verify"])
        self.assertEqual(RELEASE.count('build-zip --tag "$GITHUB_REF_NAME" --rev HEAD --commit "$GITHUB_SHA"'), 3)

    def test_prerelease_tags_are_refused_everywhere(self):
        self.assertNotIn("(-[0-9A-Za-z]", RELEASE)
        self.assertIsNone(lib.TAG.fullmatch("v1.0.0-rc1"))

    def test_checks_run_on_every_pull_request_without_path_filter(self):
        # A required check with a paths filter never reports on other PRs and would block the monorepo.
        head = CHECKS.split("\njobs:\n", 1)[0]
        self.assertNotIn("paths:", head)
        self.assertIn("\n  release-tools:\n", CHECKS)

    def test_artifact_retention_is_short(self):
        self.assertEqual(RELEASE.count("retention-days: 1"), RELEASE.count("upload-artifact@"))

    def test_checks_workflow_is_pull_request_only_and_read_only(self):
        head = CHECKS.split("\njobs:\n", 1)[0]
        self.assertIn("\non:\n  pull_request:", head)
        self.assertNotIn("workflow_dispatch", head)
        self.assertIn("\npermissions:\n  contents: read\n", head)
        self.assertNotIn("id-token:", CHECKS)
        self.assertNotIn("secrets.", CHECKS + RELEASE)


class SigstoreCliContractTests(unittest.TestCase):
    """Run 42966842403 failed (before any OIDC use) on an argument combination the pinned CLI rejects."""

    SIGN = ["sign", "--bundle", "release-manifest.sigstore.json", "release-manifest.json"]

    def test_sign_step_uses_exactly_the_accepted_arguments(self):
        sign = jobs(RELEASE)["sign"]
        self.assertNotIn("--no-default-files", RELEASE)
        self.assertEqual(sign.count("-m sigstore sign"), 1)
        self.assertRegex(sign, r"-m sigstore sign \\\n\s+--bundle release-manifest\.sigstore\.json \\\n"
                               r"\s+release-manifest\.json\n")
        for flag in ("--signature", "--certificate", "--overwrite", "--output-directory", "--staging",
                     "--identity-token", "--oidc-disable-ambient-providers"):
            self.assertNotIn(flag, sign)

    def test_pinned_cli_parses_our_sign_and_verify_arguments(self):
        try:
            from sigstore import _cli
        except ImportError:
            self.skipTest("sigstore is only installed in the signing jobs")
        parser = _cli._parser()
        args = parser.parse_args(self.SIGN)
        self.assertFalse(args.no_default_files and args.bundle)
        self.assertFalse(args.signature or args.certificate)
        verify = parser.parse_args([
            "verify", "github", "--offline", "--bundle", "b.json",
            "--cert-identity", f"https://github.com/{lib.REPOSITORY}/{lib.WORKFLOW}@refs/tags/v1.2.3",
            "--repository", lib.REPOSITORY, "--sha", "0" * 40, "--ref", "refs/tags/v1.2.3",
            "--trigger", lib.EVENT, str(ROOT / "README.md")])  # the input must be an existing file
        self.assertTrue(verify.offline)


class SignerLockTests(unittest.TestCase):
    def test_lock_is_fully_hash_pinned_and_contains_signer_runtime(self):
        entries = wheelhouse.parse_lock(LOCK)
        self.assertEqual(len(entries), 34)
        for needed in ("sigstore", "jsonschema", "cryptography"):
            self.assertIn(needed, entries)
        self.assertEqual(entries["sigstore"][0].split("-")[1], "4.5.1")

    def test_lock_rejects_unpinned_lines(self):
        for bad in ("requests>=2\n", "pkg==1.0\n", "--extra-index-url https://x\n",
                    LOCK + LOCK.splitlines()[-1] + "\n"):
            with self.subTest(bad=bad[:25]), self.assertRaises(wheelhouse.WheelhouseError):
                wheelhouse.parse_lock(bad)

    def test_wheelhouse_must_match_exactly(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(wheelhouse.WheelhouseError):
                wheelhouse.check_wheelhouse(LOCK, Path(directory), require_runner=False)
