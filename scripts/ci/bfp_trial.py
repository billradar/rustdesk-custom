"""Fresh, manual, scoped CI-only compiler trials; never grant release authority."""
import argparse
import json
import math
import os
from pathlib import Path
import re

from scripts.ci.planner import digest, enabled_targets
from scripts.ci.workflow import POLICY, canonical_matrix, read, workflow_plan, write_output

REPO = "billradar/rustdesk-custom"
WORKFLOW = "bfp-compiler-pilot.yml"
KIND = "bfp-compiler-pilot"
PURPOSE = "compiler-measurement-only"
HOSTS = {"macos-x86_64": ("macOS", "X64"), "macos-aarch64": ("macOS", "ARM64"),
         "windows-x86_64": ("Windows", "X64"), "windows-aarch64": ("Windows", "ARM64"),
         "android-x86_64": ("Linux", "X64"), "android-aarch64": ("Linux", "X64"),
         "android-armv7": ("Linux", "X64")}
TARGETS = set(HOSTS)
PROFILES = {"off", "balanced", "thin-lto", "codegen-16"}
FLAGS = {
    "thin-lto": {"CARGO_PROFILE_RELEASE_LTO": "thin"},
    "codegen-16": {"CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "16"},
}
PROFILE_KEYS = {"CARGO_PROFILE_RELEASE_LTO", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS"}


def require(ok, message):
    if not ok:
        raise ValueError("BFP_TRIAL: " + message)


def context(env, event):
    inputs = event.get("inputs") if isinstance(event, dict) else None
    ref = "refs/heads/main"
    return (env.get("GITHUB_ACTIONS") == "true" and env.get("GITHUB_REPOSITORY") == REPO
            and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and env.get("GITHUB_REF") == ref
            and env.get("GITHUB_WORKFLOW_REF") == f"{REPO}/.github/workflows/{WORKFLOW}@{ref}"
            and env.get("GITHUB_RUN_ATTEMPT") == "1"
            and bool(re.fullmatch(r"[0-9a-f]{40}", env.get("GITHUB_SHA", "")))
            and bool(re.fullmatch(r"[1-9][0-9]*", env.get("GITHUB_RUN_ID", "")))
            and isinstance(inputs, dict) and set(inputs) == {"source_sha", "target", "profile"}
            and inputs["source_sha"] == read(POLICY)["native_source"]["sha"]
            and isinstance(inputs["target"], str) and isinstance(inputs["profile"], str)
            and inputs["target"] in TARGETS and inputs["profile"] in PROFILES
            and (inputs["target"] == "macos-x86_64" or inputs["profile"] in ("off", "balanced")))


def make_plan(env, event):
    require(context(env, event), "exact main manual fresh trial required")
    i = event["inputs"]
    matrix = canonical_matrix()
    p = workflow_plan(matrix, None, event="workflow_dispatch",
                      custom_sha=env["GITHUB_SHA"], run_id=int(env["GITHUB_RUN_ID"]), attempt=1)
    rows = [r for r in enabled_targets(matrix) if r["id"].rsplit("-", 1)[0] == i["target"]]
    require(bool(rows), "missing reviewed targets")
    p.update(level="L2", validation_mode="NORMAL", targets=rows,
             purpose=PURPOSE, entry_kind=KIND, bfp_trial=i["profile"], bfp_target=i["target"],
             required=["native-gate"] + ["target:" + r["id"] for r in rows])
    del p["jobs"]
    p.pop("plan_digest")
    p["plan_digest"] = digest(p)
    return p


def event_data(env):
    return json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8-sig"))


def worker(env, event):
    require(context(env, event), "untrusted or stale trial worker")
    i = event["inputs"]
    require(env.get("BUILD_CHANNEL") == "ci" and env.get("BUILD_CONFIGURATION") == "TEST ONLY"
            and env.get("FORMAL_VALIDATION") == "true" and env.get("PATCHSET") == "v4"
            and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and (env.get("RUNNER_OS"), env.get("RUNNER_ARCH")) == HOSTS[i["target"]]
            and "-".join((env.get("PLATFORM", ""), env.get("PLATFORM_ARCH", ""))) == i["target"]
            and env.get("VARIANT") in (("standard",) if i["target"].startswith("android-") else ("standard", "sos"))
            and env.get("UPSTREAM_EXPECTED_SHA") == i["source_sha"]
            and env.get("BFP_TRIAL") == i["profile"]
            and env.get("BFP_DESKTOP_PAIR") != "true"
            and not any(env.get(k) for k in ("GH_TOKEN", "GITHUB_TOKEN", "RELEASE_APP_PRIVATE_KEY",
                                             "CLIENT_PATCH_REVISION", "BUILD_FLAVOR", "RUSTC_WRAPPER")),
            "isolated independent fixture required")
    return i


def configure(env, event=None):
    if not env.get("BFP_TRIAL"):
        return
    i = worker(env, event if event is not None else event_data(env))
    # Do not silently override an existing profile or compare different flags.
    require(not any(k in env for k in PROFILE_KEYS), "preexisting Cargo profile override")
    from scripts.build.bfp_parallelism import KEYS
    require(not any(k in env for k in KEYS), "preexisting concurrency override")
    env["BFP_PARALLELISM"] = "off" if i["profile"] == "off" else "balanced"
    env["BFP_TIMINGS"] = "on"
    env["BFP_TRIAL_ACTIVE"] = "true"
    env.update(FLAGS.get(i["profile"], {}))
    print("BFP trial requested: " + i["profile"], flush=True)


def observation(env, report):
    if not env.get("BFP_TRIAL"):
        return
    i = worker(env, event_data(env))
    # Fixed numeric measurements, no compiler arguments, binaries or raw logs.
    item = dict(schema="bfp-trial-measurement-v1", custom_sha=env["GITHUB_SHA"],
                upstream_sha=i["source_sha"], run_id=int(env["GITHUB_RUN_ID"]), attempt=1,
                profile=i["profile"], target=report["target"], measurements=report,
                cache={k: env.get("BFP_TRIAL_" + k.upper()) if env.get("BFP_TRIAL_" + k.upper()) in ("true", "false") else None
                       for k in ("sdk", "crates", "native", "gradle")},
                requested_profile=FLAGS.get(i["profile"], {}), release_eligible=False)
    p = Path(".work/target-diagnostic/bfp-trial.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(item, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def sample(env, event, package_path):
    i = worker(env, event)
    p = Path(".work/target-diagnostic/bfp-trial.json")
    item = json.loads(p.read_text())
    report = json.loads(package_path.read_text())
    from scripts.ci.native_completion import verify
    completion = report["native_completion"]
    evidence = report.get("formal_source_evidence", report.get("source_evidence", {}))
    target = "-".join(env[k] for k in ("PLATFORM", "PLATFORM_ARCH", "VARIANT"))
    verify(completion, target, evidence["formal_validation"], evidence["source_manifest_sha256"],
           report["packages"], max_attempt=1)
    require(item["target"] == target and item["profile"] == i["profile"]
            and item["custom_sha"] == completion["custom_sha"] == env["GITHUB_SHA"]
            and item["upstream_sha"] == completion["upstream_sha"] == i["source_sha"]
            and item["run_id"] == completion["run_id"] == int(env["GITHUB_RUN_ID"])
            and item["attempt"] == completion["run_attempt"] == 1
            and item["measurements"]["exit_code"] == 0, "measurement or package identity mismatch")
    sizes = [x["size"] for x in report["packages"]]
    require(bool(sizes) and all(type(x) is int and x > 0 for x in sizes), "invalid package sizes")
    item.update(schema="bfp-trial-sample-v1", package_sizes=sorted(sizes),
                completion=completion, package_check="PASS", cross_run_reusable=False,
                production_reusable=False)
    p.write_text(json.dumps(item, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("plan", "sample"))
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    env = os.environ
    event = event_data(env)
    if args.command == "plan":
        write_output("plan", make_plan(env, event))
    else:
        sample(env, event, args.report)


if __name__ == "__main__":
    main()
