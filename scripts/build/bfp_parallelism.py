"""Bounded CI-only Intel experiment; preserve reviewed explicit overrides."""
import math
from scripts.build.bfp_resources import positive

KEYS = ("CARGO_BUILD_JOBS", "VCPKG_MAX_CONCURRENCY", "CMAKE_BUILD_PARALLEL_LEVEL")

def plan(resources, env):
    # Never combine a compiler treatment with the ordinary CI concurrency plan.
    if env.get("BFP_TRIAL") or env.get("BFP_TRIAL_ACTIVE"):
        return {}
    if (env.get("BUILD_CHANNEL") != "ci" or env.get("BUILD_CONFIGURATION") != "TEST ONLY"
            or env.get("FORMAL_VALIDATION") != "true"
            or env.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or env.get("PLATFORM") != "macos" or env.get("PLATFORM_ARCH") != "x86_64"
            or env.get("BFP_PARALLELISM") != "balanced"
            or resources.get("os") != "Darwin"):
        return {}
    cpu = positive(resources.get("logical_cpu"))
    memory = positive(resources.get("memory_mib"))
    if cpu is None or memory is None:
        return {}
    # Keep 2 GiB for OS/other tools and budget 2 GiB per concurrent task.
    # This is a starting experiment, not a measured per-crate memory requirement.
    cpus = [cpu]
    affinity = positive(resources.get("affinity_cpu"))
    if affinity:
        cpus.append(affinity)
    quota = resources.get("cgroup_cpu_quota")
    if isinstance(quota, (float, int)) and quota > 0:
        cpus.append(max(1, math.floor(quota)))
    limit = positive(resources.get("cgroup_memory_mib"))
    if limit:
        memory = min(memory, limit)
    jobs = min(*cpus, max(1, (memory - 2048) // 2048))
    return {key: str(jobs) for key in KEYS if key not in env}

def apply(resources, env):
    changes = plan(resources, env)
    env.update(changes)
    # Closed numeric fields only; no environment dump or compiler arguments.
    print("BFP parallelism requested: " + ", ".join(
        f"{key}={positive(env.get(key)) or 'tool-default/unknown'}" for key in KEYS),
        flush=True)
    return changes
