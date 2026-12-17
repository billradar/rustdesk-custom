"""Metadata-only build telemetry, never upload raw Cargo HTML or compiler output."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time

DURATION = re.compile(r"(?:(\d+)h\s*)?(?:(\d+)m\s*)?(\d+(?:\.\d+)?)s")
VCPKG_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|min|h)")
ANSI_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
VCPKG_TOTAL = re.compile(r"^(?:Total install time|All requested installations completed successfully in):\s*(.+)$")
FLUTTER_MACOS_DONE = re.compile(r"^(?:✓\s*)?Built build/macos/Build/Products/Release/[^/\r\n]+\.app(?:\s|$)")
CARGO_FINISHED = re.compile(r"^\s*Finished .*? in (.+)$")
CACHE_RESTORED = re.compile(r"^Restored (\d+) package\(s\)")
XCODE = re.compile(r"Xcode build done\.\s+([0-9]+(?:\.[0-9]+)?)s")

def duration(text):
    m = DURATION.fullmatch(text.strip())
    if m:
        return round(int(m[1] or 0)*3600 + int(m[2] or 0)*60 + float(m[3]), 3)
    if m := VCPKG_DURATION.fullmatch(text.strip()):
        return round(float(m[1]) * {"ms": 0.001, "s": 1, "min": 60, "h": 3600}[m[2]], 3)
    return None

def child_usage():
    if sys.platform not in ("darwin", "linux"):
        return None
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_CHILDREN)
        return r.ru_utime + r.ru_stime, r.ru_maxrss
    except (ImportError, OSError, ValueError):
        return None

def timings_enabled(env):
    return (env.get("BUILD_CHANNEL") == "ci" and env.get("BUILD_CONFIGURATION") == "TEST ONLY"
            and env.get("FORMAL_VALIDATION") == "true"
            and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and env.get("PLATFORM") == "macos" and env.get("PLATFORM_ARCH") == "x86_64"
            and env.get("BFP_TIMINGS") == "on")

@contextmanager
def cargo_timings(env):
    # Only CI Intel: the reviewed build command and flags stay unchanged,
    # except Cargo's stable, diagnostic-only --timings option on cargo build.
    cargo = shutil.which("cargo")
    if not timings_enabled(env) or not cargo:
        yield
        return
    old_path = env.get("PATH", "")
    old_cargo = env.get("BFP_REAL_CARGO")
    with TemporaryDirectory(prefix="bfp-cargo-") as directory:
        wrapper = Path(directory) / "cargo"
        wrapper.write_text("""#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == build ]]; then
    for arg in "$@"; do
        if [[ "$arg" == --timings || "$arg" == --timings=* || "$arg" == -- ]]; then
            exec "$BFP_REAL_CARGO" "$@"
        fi
    done
    exec "$BFP_REAL_CARGO" "$@" --timings
fi
exec "$BFP_REAL_CARGO" "$@"
""", encoding="utf-8")
        wrapper.chmod(0o700)
        env["PATH"] = directory + os.pathsep + old_path
        env["BFP_REAL_CARGO"] = cargo
        try:
            yield
        finally:
            env["PATH"] = old_path
            if old_cargo is None:
                env.pop("BFP_REAL_CARGO", None)
            else:
                env["BFP_REAL_CARGO"] = old_cargo

def crate_summary(env):
    # Read only Cargo's own known report within the prepared variant tree.
    # No arbitrary report paths, raw HTML, package source, commands or env dump.
    if not timings_enabled(env) or not env.get("PREPARED_SOURCE_DIR"):
        return None
    try:
        tree = Path(env["PREPARED_SOURCE_DIR"]).resolve()
        p = (tree/"target/cargo-timings/cargo-timing.html").resolve()
        if not p.is_relative_to(tree) or not p.is_file() or p.stat().st_size > 16*1024*1024:
            return None
        html = p.read_text(encoding="utf-8")
        m = re.search(r"\b(?:const|let|var)\s+UNIT_DATA\s*=\s*", html)
        if not m:
            return None
        rows, _ = json.JSONDecoder().raw_decode(html[m.end():])
        if not isinstance(rows, list):
            return None
        result = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name, seconds = row.get("name"), row.get("duration")
            if (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.+-]{1,100}", name)
                    and type(seconds) in (float, int) and 0 <= seconds <= 86400):
                result.append({"crate": name, "seconds": round(seconds, 3)})
        return {"observed_units": len(result),
                "longest_units": sorted(result, key=lambda r:r["seconds"], reverse=True)[:10]} if result else None
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None

class Metrics:
    def __init__(self, resources, env):
        self.started = time.monotonic()
        self.before = child_usage()
        self.resources = resources
        self.target = "-".join(env[k] for k in ("PLATFORM", "PLATFORM_ARCH", "VARIANT"))
        self.platform = env["PLATFORM"]
        self.cargo, self.vcpkg, self.xcode, self.restored = [], [], [], []
        self.compiling = 0
        self.flutter_macos_started = None
        self.flutter_macos = []
        self.pub = self.vcpkg_outcome = None
        self.pub_resolved = False
        if env.get("BFP_TRIAL_ACTIVE") == "true":
            from scripts.ci.bfp_trial_evidence import PubObservation, VcpkgObservation
            self.pub, self.vcpkg_outcome = PubObservation(env), VcpkgObservation()

    def line(self, line):
        # Fixed patterns, numeric fields only. Unobserved stages remain absent.
        line = ANSI_CSI.sub("", line).strip()
        if self.pub:
            self.pub_resolved |= line == "Got dependencies!"
            self.vcpkg_outcome.line(line)
        if line.startswith("Compiling "):
            self.compiling += 1
        if m := CARGO_FINISHED.match(line):
            if (v := duration(m[1])) is not None:
                self.cargo.append(v)
        if m := VCPKG_TOTAL.match(line):
            if (v := duration(m[1])) is not None:
                self.vcpkg.append(v)
        if m := CACHE_RESTORED.match(line):
            self.restored.append(int(m[1]))
        if m := XCODE.search(line):
            self.xcode.append(float(m[1]))
        if self.platform == "macos":
            if line.startswith("Building macOS application..."):
                self.flutter_macos_started = time.monotonic()
            elif self.flutter_macos_started is not None and FLUTTER_MACOS_DONE.match(line):
                self.flutter_macos.append(round(time.monotonic() - self.flutter_macos_started, 3))
                self.flutter_macos_started = None

    def finish(self, code, env, *, rustc_observation=None):
        elapsed = round(time.monotonic() - self.started, 3)
        after = child_usage()
        cpu = rss = None
        # Docker daemon work is not accounted in RUSAGE_CHILDREN.
        if self.platform != "linux" and self.before and after:
            cpu = round(max(0, after[0] - self.before[0]), 3)
            rss = round(after[1] / (1024*1024 if sys.platform == "darwin" else 1024), 3)
        report = {"target": self.target, "exit_code": code,
                  "native_entry_wall_seconds": elapsed,
                  "observed_child_cpu_seconds": cpu,
                  "observed_max_child_rss_mib": rss,
                  "cargo_finished_seconds": self.cargo,
                  "cargo_compiling_lines": self.compiling,
                  "vcpkg_install_seconds": self.vcpkg,
                  "vcpkg_restored_packages": self.restored,
                  "xcode_reported_seconds": self.xcode,
                  "flutter_macos_observed_wall_seconds": self.flutter_macos,
                  "cargo_unit_timings": crate_summary(env),
                  "host_resources": self.resources,
                  "requested_jobs": {k: int(env[k]) if env.get(k, "").isdigit() else None
                                     for k in ("CARGO_BUILD_JOBS", "VCPKG_MAX_CONCURRENCY", "CMAKE_BUILD_PARALLEL_LEVEL")}}
        if self.pub:
            report["pub_packages"] = self.pub.finish(env, self.pub_resolved)
            report["vcpkg_packages"] = self.vcpkg_outcome.finish(self.restored)
        if rustc_observation:
            report["rustc_observation"] = rustc_observation
        # Diagnostics only, no raw logs, no credentials, no qualification claim.
        text = json.dumps(report, indent=2, allow_nan=False)
        print("BFP native entry measurements: " + text, flush=True)
        if env.get("GITHUB_STEP_SUMMARY"):
            with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
                out.write("\n### BFP build measurements\n\n```json\n" + text + "\n```\n")
                out.write("\nChild CPU/RSS are partial host accounting, not whole-tree peak or billed time. "
                          "Reported phase times can overlap; do not sum them.\n")
        from scripts.ci.bfp_trial import observation
        observation(env, report)
        return report
