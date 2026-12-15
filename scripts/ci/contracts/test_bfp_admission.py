import copy
import unittest
from scripts.build.bfp_admission import guard
from scripts.ci.bfp_trial_compare import compare


class AdmissionTests(unittest.TestCase):
    def test_no_variable_or_trial_can_promote(self):
        for channel in ("stable", "nightly"):
            env = {"BUILD_CHANNEL": channel}
            guard(env)
            guard(dict(env, BFP_PRODUCTION_PROFILE="baseline"))
            for changes in ({"BFP_PRODUCTION_PROFILE": "balanced"},
                            {"BFP_TRIAL": "off"}, {"BFP_TRIAL_ACTIVE": "true"}):
                with self.assertRaisesRegex(ValueError, "not production admitted"):
                    guard(dict(env, **changes))
        guard({"BUILD_CHANNEL": "ci", "BFP_TRIAL": "balanced"})

    def rows(self):
        out = []
        for i in range(6):
            target = "macos-x86_64-standard"
            custom, upstream = "a"*40, "b"*40
            out.append(dict(schema="bfp-trial-sample-v1", profile="off" if i<3 else "balanced",
                target=target, custom_sha=custom, upstream_sha=upstream, run_id=i+1, attempt=1,
                release_eligible=False, cross_run_reusable=False, production_reusable=False,
                package_check="PASS", requested_profile={}, package_sizes=[100],
                cache=dict(sdk="true", crates="true", native="true", gradle=None),
                measurements=dict(target=target, exit_code=0, native_entry_wall_seconds=100 if i<3 else 90,
                    host_resources=dict(logical_cpu=4, memory_mib=14336)),
                completion=dict(schema="drf-native-completion-v1", result="PASS", release_eligible=False,
                    cross_run_reusable=False, run_id=i+1, run_attempt=1, custom_sha=custom,
                    upstream_sha=upstream, target_id=target, runner_os="macOS", runner_arch="X64",
                    image_os="macos26", image_version="1", tools=dict(rustc="1.81", cargo="1.81", vcpkg_commit="c"*40))))
        return out

    def test_descriptive_only_and_identity(self):
        rows = self.rows()
        r = compare(rows, "off", "balanced")
        self.assertEqual(r["median_native_change_percent"], -10)
        self.assertFalse(r["release_eligible"])
        self.assertFalse(r["automatic_promotion"])
        for change in ("duplicate", "cache", "image", "size", "few"):
            bad = copy.deepcopy(rows)
            if change == "duplicate":
                bad[0] = bad[1]
            elif change == "cache":
                bad[0]["cache"]["native"] = "false"
            elif change == "image":
                bad[0]["completion"]["image_version"] = "2"
            elif change == "size":
                bad[0]["package_sizes"] = [0]
            else:
                bad.pop()
            with self.assertRaises(ValueError):
                compare(bad, "off", "balanced")
