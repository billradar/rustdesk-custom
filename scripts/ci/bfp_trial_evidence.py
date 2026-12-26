"""Metadata-only comparability for the Intel Standard compiler experiment."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import median
from urllib.parse import unquote, urlsplit

from scripts.ci.planner import digest
from scripts.ci.native_completion import token

TARGET = "macos-x86_64-standard"
POOLS = {"sdk", "crates", "native"}
TOOLS = {"rustc", "cargo", "flutter", "xcode", "cmake", "vcpkg_commit"}
SHA = re.compile(r"[0-9a-f]{40}")
HEX = re.compile(r"[0-9a-f]{64}")
LIMIT = 1024 * 1024

# These are the narrow vcpkg output forms observed on the pinned Intel worker.
PORT = r"([a-z0-9-]+:[a-z0-9-]+@[A-Za-z0-9_.+#~-]+?)"
INSTALL = re.compile(r"Installing ([1-9][0-9]*)/([1-9][0-9]*) " + PORT + r"\.\.\.")
SOURCE = re.compile(r"Building " + PORT + r"\.\.\.")


def require(ok, message):
    if not ok:
        raise ValueError("BFP_TRIAL: " + message)


def hex_value(value, pattern=HEX):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def quantity(v):
    return type(v) is int and 0 <= v <= 100000


def pub_inventory(root):
    """Dart's supported hosted / git layout only; never read arbitrary caches."""
    paths = set()
    for relative in ("hosted", "git"):
        base = root / relative
        if base.is_symlink():
            raise ValueError("unexpected Pub cache symlink")
        if not base.exists():
            continue
        for container in base.iterdir():
            if not container.is_dir() or container.is_symlink() or container.name in ("cache", ".cache"):
                continue
            candidates = container.iterdir() if relative == "hosted" else (container,)
            for item in candidates:
                if item.is_dir() and not item.is_symlink():
                    paths.add(item.relative_to(root).as_posix())
                if len(paths) > 10000:
                    raise ValueError("Pub cache inventory too large")
    return paths


class PubObservation:
    def __init__(self, env):
        self.before = None
        try:
            home = Path(env["HOME"]).resolve()
            root = Path(env.get("PUB_CACHE") or home / ".pub-cache").resolve()
            if root != home and root.is_relative_to(home):
                self.root = root
                self.before = pub_inventory(root)
        except (KeyError, OSError, ValueError):
            pass

    def finish(self, env, resolved):
        if not resolved or self.before is None:
            return None
        try:
            source = Path(env["PREPARED_SOURCE_DIR"]).resolve()
            config = (source / "flutter/.dart_tool/package_config.json").resolve()
            lock = (source / "flutter/pubspec.lock").resolve()
            if not all(p.is_relative_to(source) and p.is_file() and 0 < p.stat().st_size <= LIMIT
                       for p in (config, lock)):
                return None
            rows = json.loads(config.read_text(encoding="utf-8"))["packages"]
            if not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
                return None
            active = set()
            for row in rows:
                uri = urlsplit(row["rootUri"])
                if uri.scheme not in ("", "file") or uri.netloc or uri.query or uri.fragment:
                    return None
                path = (config.parent / unquote(uri.path)).resolve()
                if not path.is_relative_to(self.root):
                    continue
                parts = path.relative_to(self.root).parts
                n = {"hosted": 3, "git": 2}.get(parts[0]) if parts else None
                if n is None or len(parts) < n:
                    return None
                active.add("/".join(parts[:n]))
            if not active or not active <= pub_inventory(self.root):
                return None
            prior, added = active & self.before, active - self.before
            return dict(lock_sha256=hashlib.sha256(lock.read_bytes()).hexdigest(),
                        packages_sha256=digest(sorted(active)), preexisting_sha256=digest(sorted(prior)),
                        newly_populated_sha256=digest(sorted(added)),
                        preexisting=len(prior), newly_populated=len(added))
        except (KeyError, OSError, TypeError, ValueError, AttributeError, UnicodeError):
            return None


class VcpkgObservation:
    def __init__(self):
        self.installs, self.builds = [], set()

    def line(self, line):
        if m := INSTALL.fullmatch(line):
            self.installs.append((int(m[1]), int(m[2]), m[3]))
        if m := SOURCE.fullmatch(line):
            self.builds.add(m[1])

    def finish(self, restored):
        n = len(self.installs)
        ports = {x[2] for x in self.installs}
        if not (n and len(ports) == n and self.builds <= ports and restored == [n - len(self.builds)]
                and [(x[0], x[1]) for x in self.installs] == [(i, n) for i in range(1, n + 1)]):
            return None
        return dict(installed=n, restored=restored[0], catalog_sha256=digest(sorted(ports)),
                    rebuilt_sha256=digest(sorted(self.builds)))


def comparison_identity(item):
    """Reject even a checked package when measured environmental evidence is missing."""
    c, m = item.get("completion", {}), item.get("measurements", {})
    tools = c.get("tools", {})
    require(c.get("runner_os") == "macOS" and c.get("runner_arch") == "X64"
            and all(token(c.get(k)) for k in ("image_os", "image_version"))
            and isinstance(tools, dict) and set(tools) == TOOLS
            and all(token(tools[k]) for k in TOOLS) and hex_value(tools["vcpkg_commit"], SHA),
            "missing real runner image or tool version")
    cache, keys = item.get("cache", {}), item.get("cache_key_sha256", {})
    for k in POOLS:
        require(cache.get(k) in ("true", "false") and hex_value(keys.get(k)), "unknown dependency archive state")
    p, v = m.get("pub_packages"), m.get("vcpkg_packages")
    require(isinstance(p, dict) and set(p) == {"lock_sha256", "packages_sha256", "preexisting_sha256",
                "newly_populated_sha256", "preexisting", "newly_populated"}
            and all(hex_value(p[k]) for k in p if k.endswith("sha256"))
            and all(quantity(p[k]) for k in ("preexisting", "newly_populated"))
            and 0 < p["preexisting"] + p["newly_populated"] <= 2000, "missing actual Flutter Pub package state")
    require(isinstance(v, dict) and set(v) == {"installed", "restored", "catalog_sha256", "rebuilt_sha256"}
            and all(quantity(v[k]) for k in ("installed", "restored"))
            and 0 <= v["restored"] <= v["installed"] and v["installed"] > 0
            and all(hex_value(v[k]) for k in ("catalog_sha256", "rebuilt_sha256")),
            "missing actual vcpkg restore/build outcome")
    require(item.get("patchset") == "v4" and hex_value(item.get("recipe_digest"))
            and all(hex_value(item.get(k), SHA) for k in ("custom_sha", "upstream_sha")),
            "unknown exact source or recipe")
    r = m.get("host_resources", {})
    observed = m.get("rustc_observation", {})
    peak, n = observed.get("peak_rustc_processes"), observed.get("compilations")
    profile, jobs = item.get("profile"), m.get("requested_jobs")
    expected_jobs = {"CARGO_BUILD_JOBS": 2 if profile == "cargo-jobs-2" else None,
                     "VCPKG_MAX_CONCURRENCY": None, "CMAKE_BUILD_PARALLEL_LEVEL": None}
    # Retain historical jobs=2 receipts without allowing new dispatches.
    expected_bin = {"lto": "thin" if profile == "thin-lto" else "fat",
                    "codegen_units": 16 if profile == "codegen-16" else 1}
    require(profile in ("off", "cargo-jobs-2", "thin-lto", "codegen-16") and jobs == expected_jobs
            and quantity(n) and quantity(peak) and n >= peak > 0
            and (peak <= 2 if profile == "cargo-jobs-2" else peak > 2)
            and observed.get("rustdesk_bin") == expected_bin,
            "missing or incorrect measured Rust treatment")
    require(quantity(r.get("logical_cpu")) and r["logical_cpu"] > 2
            and quantity(r.get("memory_mib")) and r["memory_mib"] > 0,
            "missing worker resources")
    return dict(target=TARGET, custom_sha=item["custom_sha"], upstream_sha=item["upstream_sha"],
                recipe_digest=item["recipe_digest"], patchset=item["patchset"],
                image=[c["image_os"], c["image_version"]], tools=tools, pub=p, vcpkg=v,
                cache={k: [cache[k], keys[k]] for k in sorted(POOLS)},
                resource=[r.get(k) for k in ("logical_cpu", "physical_cpu", "affinity_cpu", "memory_mib")],
                rustdesk_bin=observed["rustdesk_bin"])


def compare(samples):
    from scripts.ci.bfp_trial import FLAGS

    samples = list(samples)
    candidates = {row.get("profile") for row in samples} - {"off"}
    require(len(candidates) == 1, "compare off with exactly one treatment")
    candidate = candidates.pop()
    expected = {"CARGO_BUILD_JOBS": "2"} if candidate == "cargo-jobs-2" else FLAGS.get(candidate)
    groups = {"off": [], candidate: []}
    seen, identity = set(), None
    for s in samples:
        c, m, run = s["completion"], s["measurements"], s.get("run_id")
        require(s.get("schema") == "bfp-trial-sample-v1" and s.get("package_check") == "PASS"
                and all(s.get(k) is False for k in ("release_eligible", "cross_run_reusable", "production_reusable"))
                and s.get("attempt") == c.get("run_attempt") == 1 and c.get("run_id") == run
                and s.get("target") == m.get("target") == c.get("target_id") == TARGET
                and c.get("schema") == "drf-native-completion-v1" and c.get("result") == "PASS"
                and c.get("release_eligible") is False and c.get("cross_run_reusable") is False
                and c.get("custom_sha") == s.get("custom_sha") and c.get("upstream_sha") == s.get("upstream_sha")
                and isinstance(s.get("package_sizes"), list) and bool(s["package_sizes"])
                and all(type(n) is int and n > 0 for n in s["package_sizes"])
                and m.get("exit_code") == 0 and type(run) is int and run > 0 and run not in seen
                and type(m.get("native_entry_wall_seconds")) in (int, float)
                and math.isfinite(m["native_entry_wall_seconds"]) and m["native_entry_wall_seconds"] > 0,
                "invalid, duplicate or provisional package sample")
        require(s.get("requested_profile") == ({} if s["profile"] == "off" else expected),
                "requested profile mismatch")
        current = comparison_identity(s)
        # Each arm's exact binary flags were checked above. Only these may differ.
        current.pop("rustdesk_bin")
        if identity is None:
            identity = current
        require(current == identity, "runner, tool, source or dependency identity differs")
        seen.add(run)
        groups[s["profile"]].append(m["native_entry_wall_seconds"])
    require(len(groups["off"]) == len(groups[candidate]) >= 3, "need at least three matched samples per arm")
    seconds = {k: dict(samples=len(v), median=median(v), minimum=min(v), maximum=max(v)) for k, v in groups.items()}
    return dict(interpretation="PAIRED_LOCAL_METADATA_ONLY", target=TARGET, native_seconds=seconds,
                relative_median_percent=round(100*(seconds[candidate]["median"]/seconds["off"]["median"]-1), 2),
                automatic_promotion=False, release_eligible=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("samples", nargs="+", type=Path)
    parsed = p.parse_args()
    bounded = []
    for path in parsed.samples:
        require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= LIMIT, "invalid sample file")
        bounded.append(json.loads(path.read_text(encoding="utf-8")))
    print(json.dumps(compare(bounded), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
