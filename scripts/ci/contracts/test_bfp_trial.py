import copy
import unittest
from unittest.mock import Mock

from scripts.ci import bfp_trial as t
from scripts.ci.dryrun_evidence import policy, recipe_digest
from scripts.ci.native_scope import verify_plan
from scripts.ci.workflow import POLICY, read, gate, canonical_matrix


class TrialTests(unittest.TestCase):
    def fixture(self, profile="off"):
        sha = read(POLICY)["native_source"]["sha"]
        env = dict(GITHUB_ACTIONS="true", GITHUB_REPOSITORY=t.REPO,
                   GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main",
                   GITHUB_REF_PROTECTED="true", GITHUB_REPOSITORY_ID="1399548376",
                   GITHUB_REPOSITORY_OWNER_ID="56966687", GITHUB_ACTOR="billradar",
                   GITHUB_TRIGGERING_ACTOR="billradar",
                   GITHUB_WORKFLOW_REF=f"{t.REPO}/.github/workflows/{t.WORKFLOW}@refs/heads/main",
                   GITHUB_WORKFLOW_SHA="a"*40, GITHUB_SHA="a"*40, GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="1",
                   BUILD_CHANNEL="ci", BUILD_CONFIGURATION="TEST ONLY", FORMAL_VALIDATION="true",
                   PATCHSET="v4", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="macOS", RUNNER_ARCH="X64",
                   PLATFORM="macos", PLATFORM_ARCH="x86_64", VARIANT="standard",
                   UPSTREAM_EXPECTED_SHA=sha, BFP_TRIAL=profile)
        i = dict(source_sha=sha, custom_sha=env["GITHUB_SHA"], profile=profile, cif_run="123",
                 recipe_digest=recipe_digest(policy()))
        repo = dict(full_name=t.REPO, id=1399548376)
        responses = {"": dict(repo, default_branch="main", owner={"id": 56966687}),
                     "/actions/workflows/" + t.WORKFLOW:
                        dict(state="active", path=".github/workflows/" + t.WORKFLOW, id=17),
                     "/actions/runs/42": dict(id=42, event="workflow_dispatch", run_attempt=1,
                         status="in_progress", head_branch="main", head_sha=env["GITHUB_SHA"],
                         workflow_id=17, actor={"login": "billradar"}, repository=repo, head_repository=repo)}
        return env, {"inputs": i}, responses

    def test_exact_scope_and_no_cif_gate(self):
        env, event, _ = self.fixture()
        p = t.make_plan(env, event)
        self.assertEqual([r["id"] for r in p["targets"]], ["macos-x86_64-standard"])
        self.assertEqual(p["bfp_reference"]["cif_run"], 123)
        self.assertFalse(p["release_eligible"])
        verify_plan(p, canonical_matrix(), env["GITHUB_SHA"])
        with self.assertRaisesRegex(ValueError, "native-only"):
            gate(p, {}, custom_sha=env["GITHUB_SHA"], run_id=42, attempt=1)
        for changes in (dict(GITHUB_RUN_ATTEMPT="2"), dict(GITHUB_REF="refs/heads/other"),
                        dict(GITHUB_REPOSITORY="fork/repo"), dict(GITHUB_EVENT_NAME="pull_request"),
                        dict(GITHUB_REF_PROTECTED="false"), dict(GITHUB_WORKFLOW_SHA="b"*40),
                        dict(GITHUB_TRIGGERING_ACTOR="other")):
            self.assertFalse(t.context(dict(env, **changes), event))
        for changes in ({"pr": "380"}, {"custom_sha": "b"*40}, {"profile": "balanced"},
                        {"recipe_digest": "A"*64}, {"cif_run": "0"}):
            self.assertFalse(t.context(env, {"inputs":dict(event["inputs"], **changes)}))

    def test_registered_plan_requires_current_main_inspection(self):
        env, event, res = self.fixture()
        resolve = Mock(return_value=dict(root_sha="a"*40, cif_attempt=1, stack=None,
                                         execution_authorized=False, release_eligible=False))
        downloader = Mock()
        plan = t.admit(env, event, res.__getitem__, downloader, resolve)
        request = resolve.call_args.args[0]
        self.assertEqual(request, dict(pr=0, cif_run=123, head="a"*40, base="a"*40, merge="a"*40,
                                       source=event["inputs"]["source_sha"],
                                       recipe_digest=event["inputs"]["recipe_digest"]))
        self.assertEqual(plan, t.make_plan(env, event))
        for entry, key, value in (("", "default_branch", "development"),
                                  ("/actions/workflows/"+t.WORKFLOW, "state", "disabled_manually"),
                                  ("/actions/runs/42", "head_sha", "c"*40),
                                  ("/actions/runs/42", "workflow_id", 42),
                                  ("/actions/runs/42", "run_attempt", 2)):
            changed = copy.deepcopy(res)
            changed[entry][key] = value
            resolve.reset_mock()
            with self.assertRaises(ValueError):
                t.admit(env, event, changed.__getitem__, downloader, resolve)
            resolve.assert_not_called()
        with self.assertRaisesRegex(ValueError, "recipe drift"):
            t.admit(env, {"inputs":dict(event["inputs"], recipe_digest="d"*64)}, res.__getitem__, downloader, resolve)
        resolve.side_effect=ValueError("CIF latest first-attempt gate absent")
        with self.assertRaisesRegex(ValueError, "gate absent"):
            t.admit(env, event, res.__getitem__, downloader, resolve)

    def test_only_closed_profile_changes_and_no_stale_worker(self):
        live = lambda env: env["GITHUB_SHA"] + "\trefs/heads/main"
        for profile in t.PROFILES:
            env, event, _ = self.fixture(profile)
            t.configure(env, event, live_main=live)
            self.assertEqual(env["BFP_PARALLELISM"], "off")
            self.assertEqual(env["CARGO_BUILD_JOBS"] if profile == "cargo-jobs-2"
                             else env.get("CARGO_BUILD_JOBS"), "2" if profile == "cargo-jobs-2" else None)
        env, event, _ = self.fixture("cargo-jobs-2")
        for change in ({"BUILD_CHANNEL":"stable"}, {"CARGO_PROFILE_RELEASE_LTO":"fat"},
                       {"BFP_DESKTOP_PAIR":"true"}, {"VARIANT":"sos"},
                       {"CIF_STACK_TOKEN":"tripwire"}, {"CARGO_BUILD_JOBS":"8"}):
            with self.assertRaises(ValueError):
                t.configure(dict(env, **change), event, live_main=live)
        with self.assertRaisesRegex(ValueError, "main advanced"):
            t.configure(env, event, live_main=lambda e: "b"*40 + "\trefs/heads/main")
        plain = {"BUILD_CHANNEL": "stable"}
        t.configure(plain, live_main=Mock(side_effect=AssertionError))
        self.assertEqual(plain, {"BUILD_CHANNEL": "stable"})
