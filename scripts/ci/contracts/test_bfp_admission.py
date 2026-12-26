import json
from unittest.mock import patch
import unittest
from scripts.build.bfp_admission import guard
from scripts.build import bfp_admission


class AdmissionTests(unittest.TestCase):
    def test_no_variable_or_trial_can_promote(self):
        for channel in ("stable", "nightly"):
            env = {"BUILD_CHANNEL": channel}
            guard(env)
            guard(dict(env, BFP_PRODUCTION_PROFILE="baseline"))
            for changes in ({"BFP_PRODUCTION_PROFILE": "balanced"},
                            {"CARGO_PROFILE_RELEASE_LTO": "thin"},
                            {"CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "16"},
                            {"BFP_TRIAL": "off"}, {"BFP_TRIAL_ACTIVE": "true"}):
                with self.assertRaisesRegex(ValueError, "not production admitted"):
                    guard(dict(env, **changes))
        guard({"BUILD_CHANNEL": "ci", "BFP_TRIAL": "balanced"})

    def test_policy_drift_fails_closed(self):
        policy = json.loads(bfp_admission.POLICY.read_text())
        for change in ({"default": "thin-lto"}, {"automatic_promotion": True},
                       {"automatic_promotion": 0},
                       {"admitted_profiles": ["codegen-16"]}, {"required_evidence": []}):
            with patch.object(bfp_admission, "POLICY") as source:
                source.read_text.return_value = json.dumps(dict(policy, **change))
                with self.assertRaisesRegex(ValueError, "unreviewed production policy"):
                    guard({"BUILD_CHANNEL": "stable"})
