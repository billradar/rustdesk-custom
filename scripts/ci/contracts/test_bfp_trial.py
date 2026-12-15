import unittest
from scripts.ci import bfp_trial as t
from scripts.ci.workflow import POLICY, read, gate
from scripts.ci.native_scope import verify_plan
from scripts.ci.workflow import canonical_matrix

class TrialTests(unittest.TestCase):
    def fixture(self, profile="off", target="macos-x86_64"):
        sha = read(POLICY)["native_source"]["sha"]
        env = dict(GITHUB_ACTIONS="true", GITHUB_REPOSITORY=t.REPO,
                   GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=f"{t.REPO}/.github/workflows/{t.WORKFLOW}@refs/heads/main",
                   GITHUB_SHA="a"*40, GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="1",
                   BUILD_CHANNEL="ci", BUILD_CONFIGURATION="TEST ONLY", FORMAL_VALIDATION="true",
                   PATCHSET="v4", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="macOS", RUNNER_ARCH="X64",
                   PLATFORM="macos", PLATFORM_ARCH="x86_64", VARIANT="standard",
                   UPSTREAM_EXPECTED_SHA=sha, BFP_TRIAL=profile)
        return env, {"inputs": dict(source_sha=sha, target=target, profile=profile)}

    def test_exact_scope_and_no_cif_gate(self):
        env, event = self.fixture()
        p = t.make_plan(env, event)
        self.assertEqual([r["id"] for r in p["targets"]], ["macos-x86_64-sos", "macos-x86_64-standard"])
        self.assertFalse(p["release_eligible"])
        verify_plan(p, canonical_matrix(), env["GITHUB_SHA"])
        with self.assertRaisesRegex(ValueError, "native-only"):
            gate(p, {}, custom_sha=env["GITHUB_SHA"], run_id=42, attempt=1)
        for changes in (dict(GITHUB_RUN_ATTEMPT="2"), dict(GITHUB_REF="refs/heads/other"),
                        dict(GITHUB_REPOSITORY="fork/repo"), dict(GITHUB_EVENT_NAME="pull_request")):
            self.assertFalse(t.context(dict(env, **changes), event))

    def test_only_closed_profile_changes(self):
        for profile in t.PROFILES:
            env, event = self.fixture(profile)
            t.configure(env, event)
            self.assertEqual(env["BFP_PARALLELISM"], "off" if profile == "off" else "balanced")
            self.assertEqual({k: env[k] for k in t.PROFILE_KEYS if k in env}, t.FLAGS.get(profile, {}))
        env, event = self.fixture("thin-lto")
        with self.assertRaises(ValueError):
            t.configure(dict(env, BUILD_CHANNEL="stable"), event)
        with self.assertRaises(ValueError):
            t.configure(dict(env, CARGO_PROFILE_RELEASE_LTO="fat"), event)
        with self.assertRaises(ValueError):
            t.configure(dict(env, BFP_DESKTOP_PAIR="true"), event)
        plain = {"BUILD_CHANNEL": "stable"}
        t.configure(plain)
        self.assertEqual(plain, {"BUILD_CHANNEL": "stable"})

    def test_cross_platform_scope_and_experimental_flags(self):
        for target, (os_name, arch) in t.HOSTS.items():
            platform, target_arch = target.split("-")
            env, event = self.fixture("balanced", target)
            env.update(PLATFORM=platform, PLATFORM_ARCH=target_arch,
                       RUNNER_OS=os_name, RUNNER_ARCH=arch)
            p = t.make_plan(env, event)
            self.assertEqual(len(p["targets"]), 1 if platform == "android" else 2)
            t.configure(env, event)
            self.assertEqual(env["BFP_TRIAL_ACTIVE"], "true")
            if target != "macos-x86_64":
                _, bad = self.fixture("thin-lto", target)
                self.assertFalse(t.context(env, bad))
        env, event = self.fixture("balanced", "android-aarch64")
        self.assertFalse(t.context(env, {"inputs": dict(event["inputs"], target="linux-x86_64")}))
