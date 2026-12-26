"""Production boundary for experimental compiler profiles.

The first policy deliberately admits no optimized profile. Changing a variable,
passing a successful trial, or supplying a receipt cannot grant production use.
"""
import json
from pathlib import Path

POLICY = Path(__file__).resolve().parents[2] / "metadata/ci/bfp-production-policy.json"
REQUIRED = ["controlled-hosted-comparison", "full-15-target-cif", "independent-review",
            "runtime-and-package-regression", "fresh-release-dry-run", "explicit-maintainer-authorization"]


def guard(env):
    if env.get("BUILD_CHANNEL") not in ("stable", "nightly"):
        return
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    if type(policy) is not dict or policy.get("automatic_promotion") is not False:
        raise ValueError("BFP_ADMISSION: unreviewed production policy")
    if policy != dict(schema="bfp-production-policy-v1", default="baseline",
                      admitted_profiles=[], required_evidence=REQUIRED, automatic_promotion=False):
        raise ValueError("BFP_ADMISSION: unreviewed production policy")
    if (env.get("BFP_PRODUCTION_PROFILE", "baseline") != "baseline"
            or "CARGO_PROFILE_RELEASE_LTO" in env
            or "CARGO_PROFILE_RELEASE_CODEGEN_UNITS" in env
            or env.get("BFP_TRIAL") or env.get("BFP_TRIAL_ACTIVE")):
        raise ValueError("BFP_ADMISSION: compiler experiment is not production admitted")
