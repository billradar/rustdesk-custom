"""Descriptive comparison of downloaded metadata-only trial samples.

Local files are not authenticated GitHub evidence. Never admit a production
profile or skip a build based on this output.
"""
import argparse
import json
import math
from pathlib import Path
import statistics

from scripts.ci.bfp_trial import PROFILES, FLAGS, require


def number(v):
    return type(v) in (float, int) and math.isfinite(v) and v > 0


def stats(values):
    return dict(median=round(statistics.median(values), 3),
                minimum=round(min(values), 3), maximum=round(max(values), 3))


def compare(samples, baseline, candidate):
    require(baseline in PROFILES and candidate in PROFILES and baseline != candidate, "invalid profiles")
    require((baseline, candidate) in (("off", "balanced"), ("balanced", "thin-lto"),
                                    ("balanced", "codegen-16")), "one factor per comparison")
    groups = {baseline: [], candidate: []}
    runs = set()
    identity = None
    for s in samples:
        c = s["completion"]
        m = s["measurements"]
        profile = s["profile"]
        require(s.get("schema") == "bfp-trial-sample-v1" and s.get("package_check") == "PASS"
                and s.get("release_eligible") is False and s.get("cross_run_reusable") is False
                and s.get("production_reusable") is False and s.get("attempt") == 1
                and c.get("schema") == "drf-native-completion-v1" and c.get("result") == "PASS"
                and c.get("release_eligible") is False and c.get("cross_run_reusable") is False
                and c.get("run_attempt") == 1 and c.get("run_id") == s["run_id"]
                and c.get("custom_sha") == s["custom_sha"] and c.get("upstream_sha") == s["upstream_sha"]
                and c.get("target_id") == m.get("target") == s["target"] and m.get("exit_code") == 0
                and profile in groups and s.get("requested_profile") == FLAGS.get(profile, {})
                and type(s["run_id"]) is int and s["run_id"] > 0 and s["run_id"] not in runs
                and number(m.get("native_entry_wall_seconds"))
                and isinstance(s["package_sizes"], list) and bool(s["package_sizes"])
                and all(type(n) is int and n > 0 for n in s["package_sizes"]), "invalid or duplicate sample")
        runs.add(s["run_id"])
        cache = s["cache"]
        require(set(cache) == {"sdk", "crates", "native", "gradle"}
                and all(cache[k] in ("true", "false", None) for k in cache)
                and all(cache[k] is not None for k in ("sdk", "crates", "native"))
                and (not s["target"].startswith("android-") or cache["gradle"] is not None),
                "unknown or invalid dependency-cache state")
        resources = m["host_resources"]
        require(number(resources.get("logical_cpu")) and number(resources.get("memory_mib"))
                and c.get("image_os") and c.get("image_version")
                and c["tools"].get("rustc") and c["tools"].get("cargo")
                and c["tools"].get("vcpkg_commit"), "missing runner or tool observations")
        current = (s["custom_sha"], s["upstream_sha"], s["target"], c["runner_os"], c["runner_arch"],
                   c["image_os"], c["image_version"], c["tools"], cache,
                   {k: resources.get(k) for k in ("logical_cpu", "physical_cpu", "affinity_cpu",
                                                  "memory_mib", "cgroup_cpu_quota", "cgroup_memory_mib")})
        if identity is None:
            identity = current
        require(current == identity, "source, runner, tool, resources or cache drift")
        groups[profile].append(s)
    require(all(len(g) >= 3 for g in groups.values()), "at least three independent fresh runs per profile")
    require(len(groups[baseline]) == len(groups[candidate]), "balanced sample counts required")
    measures = {}
    for profile, rows in groups.items():
        measures[profile] = dict(samples=len(rows), run_ids=sorted(s["run_id"] for s in rows),
            native_seconds=stats([s["measurements"]["native_entry_wall_seconds"] for s in rows]),
            total_package_bytes=stats([sum(s["package_sizes"]) for s in rows]))
    a = measures[baseline]["native_seconds"]["median"]
    b = measures[candidate]["native_seconds"]["median"]
    return dict(schema="bfp-trial-comparison-v1", interpretation="DESCRIPTIVE_LOCAL_METADATA_ONLY",
                target=identity[2], custom_sha=identity[0], upstream_sha=identity[1],
                profiles=measures, median_native_change_percent=round(100*(b-a)/a, 2),
                release_eligible=False, production_reusable=False, automatic_promotion=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("samples", type=Path, nargs="+")
    args = parser.parse_args()
    samples = []
    for path in args.samples:
        require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 1024*1024,
                "expected bounded regular metadata file")
        samples.append(json.loads(path.read_text(encoding="utf-8")))
    result = compare(samples, args.baseline, args.candidate)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
