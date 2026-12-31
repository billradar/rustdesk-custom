"""Fresh, manual, scoped CI-only compiler trials; never grant release authority."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from scripts.ci.planner import digest, enabled_targets
from scripts.ci.workflow import POLICY, canonical_matrix, read, workflow_plan, write_output

REPO = "billradar/rustdesk-custom"
WORKFLOW = "bfp-compiler-pilot.yml"
KIND = "bfp-compiler-pilot"
PURPOSE = "compiler-measurement-only"
TARGET = "macos-x86_64-standard"
FLAGS = {
    "thin-lto": {"CARGO_PROFILE_RELEASE_LTO": "thin"},
    "codegen-16": {"CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "16"},
}
PROFILES = {"off", *FLAGS}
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
            and env.get("GITHUB_REF_PROTECTED") == "true"
            and env.get("GITHUB_REPOSITORY_ID") == "1399548376"
            and env.get("GITHUB_REPOSITORY_OWNER_ID") == "56966687"
            and bool(env.get("GITHUB_ACTOR")) and env.get("GITHUB_ACTOR") == env.get("GITHUB_TRIGGERING_ACTOR")
            and env.get("GITHUB_WORKFLOW_SHA") == env.get("GITHUB_SHA")
            and env.get("GITHUB_WORKFLOW_REF") == f"{REPO}/.github/workflows/{WORKFLOW}@{ref}"
            and env.get("GITHUB_RUN_ATTEMPT") == "1"
            and bool(re.fullmatch(r"[0-9a-f]{40}", env.get("GITHUB_SHA", "")))
            and bool(re.fullmatch(r"[1-9][0-9]*", env.get("GITHUB_RUN_ID", "")))
            and isinstance(inputs, dict) and set(inputs) == {"source_sha", "custom_sha", "profile", "cif_run", "recipe_digest"}
            and all(isinstance(value, str) for value in inputs.values())
            and inputs["source_sha"] == read(POLICY)["native_source"]["sha"]
            and inputs["custom_sha"] == env.get("GITHUB_SHA")
            and bool(re.fullmatch(r"[1-9][0-9]{0,18}", inputs["cif_run"]))
            and bool(re.fullmatch(r"[0-9a-f]{64}", inputs["recipe_digest"]))
            and inputs["profile"] in PROFILES)


def make_plan(env, event):
    require(context(env, event), "exact main manual fresh trial required")
    i = event["inputs"]
    matrix = canonical_matrix()
    p = workflow_plan(matrix, None, event="workflow_dispatch",
                      custom_sha=env["GITHUB_SHA"], run_id=int(env["GITHUB_RUN_ID"]), attempt=1)
    rows = [r for r in enabled_targets(matrix) if r["id"] == TARGET]
    require(len(rows) == 1 and rows[0]["runner"] == "macos-26-intel", "missing reviewed target")
    p.update(level="L2", validation_mode="NORMAL", targets=rows,
             purpose=PURPOSE, entry_kind=KIND, bfp_trial=i["profile"], bfp_target=TARGET,
             bfp_reference=dict(cif_run=int(i["cif_run"]), recipe_digest=i["recipe_digest"]),
             required=["native-gate"] + ["target:" + r["id"] for r in rows])
    del p["jobs"]
    p.pop("plan_digest")
    p["plan_digest"] = digest(p)
    return p


def admit(env, event, get, download, resolve=None):
    require(context(env, event), "exact protected main dispatch required")
    from scripts.ci import bfp_candidate
    from scripts.ci.dryrun_evidence import policy, recipe_digest
    i = event["inputs"]
    root = get("")
    registration = get("/actions/workflows/" + WORKFLOW)
    run = get("/actions/runs/" + env["GITHUB_RUN_ID"])
    sha = env["GITHUB_SHA"]
    require(bfp_candidate.repo_identity(root) and root.get("default_branch") == "main"
            and (root.get("owner") or {}).get("id") == 56966687
            and registration.get("state") == "active"
            and registration.get("path") == ".github/workflows/" + WORKFLOW
            and type(registration.get("id")) is int and registration["id"] > 0
            and run.get("event") == "workflow_dispatch" and run.get("run_attempt") == 1
            and run.get("status") == "in_progress" and run.get("head_branch") == "main"
            and run.get("head_sha") == sha and run.get("workflow_id") == registration["id"]
            and run.get("id") == int(env["GITHUB_RUN_ID"])
            and all(bfp_candidate.repo_identity(run.get(k)) for k in ("repository", "head_repository"))
            and (run.get("actor") or {}).get("login") == env["GITHUB_ACTOR"],
            "unregistered or unexpected main pilot run")
    require(i["recipe_digest"] == recipe_digest(policy()), "checked-out pilot recipe drift")
    request = dict(pr=0, cif_run=int(i["cif_run"]), head=sha, base=sha, merge=sha,
                   source=i["source_sha"], recipe_digest=i["recipe_digest"])
    result = (resolve or bfp_candidate.resolve)(request, get, lambda: (), download)
    require(result["root_sha"] == sha and result["cif_attempt"] == 1 and result["stack"] is None
            and result["execution_authorized"] is False and result["release_eligible"] is False,
            "not exact main inspection evidence")
    return make_plan(env, event)


def public_main(env):
    # No planner token, git credential helper, or user-selected source.
    return subprocess.check_output(
        ["git", "ls-remote", "--refs", "https://github.com/billradar/rustdesk-custom.git", "refs/heads/main"],
        timeout=30, text=True, stderr=subprocess.DEVNULL,
        env={"PATH": env.get("PATH", os.defpath), "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}).rstrip("\n")


def event_data(env):
    return json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8-sig"))


def worker(env, event):
    require(context(env, event), "untrusted or stale trial worker")
    i = event["inputs"]
    require(env.get("BUILD_CHANNEL") == "ci" and env.get("BUILD_CONFIGURATION") == "TEST ONLY"
            and env.get("FORMAL_VALIDATION") == "true" and env.get("PATCHSET") == "v4"
            and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and env.get("RUNNER_OS") == "macOS" and env.get("RUNNER_ARCH") == "X64"
            and "-".join(env.get(k, "") for k in ("PLATFORM", "PLATFORM_ARCH", "VARIANT")) == TARGET
            and env.get("UPSTREAM_EXPECTED_SHA") == i["source_sha"]
            and env.get("BFP_TRIAL") == i["profile"]
            and env.get("BFP_DESKTOP_PAIR") != "true"
            and not any(env.get(k) for k in ("GH_TOKEN", "GITHUB_TOKEN", "CIF_STACK_TOKEN", "RELEASE_APP_PRIVATE_KEY",
                                             "CLIENT_PATCH_REVISION", "BUILD_FLAVOR", "RUSTC_WRAPPER")),
            "isolated independent fixture required")
    return i


def configure(env, event=None, *, live_main=public_main):
    if not env.get("BFP_TRIAL"):
        return
    i = worker(env, event if event is not None else event_data(env))
    from scripts.ci.dryrun_evidence import policy, recipe_digest
    require(i["recipe_digest"] == recipe_digest(policy()), "worker recipe drift")
    require(live_main(env) == env["GITHUB_SHA"] + "\trefs/heads/main", "main advanced before the compiler started")
    # Do not silently override an existing profile or compare different flags.
    require(not any(k in env for k in PROFILE_KEYS), "preexisting Cargo profile override")
    from scripts.build.bfp_parallelism import KEYS
    require(not any(k in env for k in KEYS), "preexisting concurrency override")
    env["BFP_PARALLELISM"] = "off"
    env["BFP_TRIAL_ACTIVE"] = "true"
    env["BFP_TIMINGS"] = "on"
    env.update(FLAGS.get(i["profile"], {}))
    print("BFP trial requested: " + i["profile"], flush=True)


def cache_key_digest(env, pool):
    key = env.get("BFP_TRIAL_" + pool.upper() + "_KEY", "")
    return hashlib.sha256(key.encode("ascii")).hexdigest() if re.fullmatch(r"bfp-ci-[A-Za-z0-9_.-]{1,220}", key) else None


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
                cache_key_sha256={k: cache_key_digest(env, k) for k in ("sdk", "crates", "native", "gradle")},
                recipe_digest=i["recipe_digest"], patchset=env["PATCHSET"],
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
            and item["recipe_digest"] == i["recipe_digest"] and item["patchset"] == env["PATCHSET"]
            and item["requested_profile"] == FLAGS.get(i["profile"], {})
            and item["measurements"]["exit_code"] == 0, "measurement or package identity mismatch")
    sizes = [x["size"] for x in report["packages"]]
    require(bool(sizes) and all(type(x) is int and x > 0 for x in sizes), "invalid package sizes")
    from scripts.ci.bfp_trial_evidence import comparison_identity
    comparison_identity(dict(item, completion=completion))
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
        from scripts.ci import branch_ci
        write_output("plan", admit(env, event, branch_ci.get,
                                   lambda aid: branch_ci.gh(f"repos/{REPO}/actions/artifacts/{aid}/zip")))
    else:
        sample(env, event, args.report)


if __name__ == "__main__":
    main()
