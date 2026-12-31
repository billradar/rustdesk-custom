"""Allowlisted rustc evidence for the isolated Intel compiler trial only."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

LIMIT = 8 * 1024 * 1024
SINK = "BFP_RUSTC_OBSERVATION"


def values(args, flag):
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            yield args[i + 1]
        elif arg.startswith(flag + "="):
            yield arg[len(flag) + 1:]


def classify(args):
    """Never return paths, arguments, environment, crate names or source text."""
    if (not list(values(args, "--crate-name")) or not list(values(args, "--emit"))
            or "--print" in args or any(arg.startswith("--print=") for arg in args)):
        return None
    if (list(values(args, "--crate-name")) != ["rustdesk"]
            or "bin" not in {kind for item in values(args, "--crate-type") for kind in item.split(",")}):
        return {}
    options = []
    for i, arg in enumerate(args):
        if arg == "-C" and i + 1 < len(args):
            options.append(args[i + 1])
        elif arg.startswith("-C") and arg != "-C":
            options.append(arg[2:])
    result = {"lto": "not-explicit", "codegen_units": None}
    for opt in options:
        key, _, value = opt.partition("=")
        if key == "lto":
            result["lto"] = ({"": "fat", "yes": "fat", "true": "fat", "fat": "fat",
                              "thin": "thin", "no": "off", "false": "off",
                              "off": "off"}.get(value, "unknown"))
        if key == "codegen-units":
            result["codegen_units"] = int(value) if re.fullmatch(r"[1-9][0-9]{0,3}", value) else None
    return result


def record(sink, args, start, end):
    flags = classify(args)
    if flags is None:
        return
    data = (json.dumps([start, end, flags], separators=(",", ":")) + "\n").encode()
    fd = os.open(sink, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    try:
        if os.fstat(fd).st_size < LIMIT:
            os.write(fd, data)
    finally:
        os.close(fd)


def summarize(path):
    if path.stat().st_size > LIMIT:
        return {}
    endpoints, roots = [], set()
    for line in path.read_text(encoding="ascii").splitlines():
        start, end, flags = json.loads(line)
        if type(start) is not int or type(end) is not int or start >= end:
            return {}
        endpoints.extend(((start, 1), (end, -1)))
        if flags:
            roots.add((flags["lto"], flags["codegen_units"]))
    peak = active = 0
    for _, delta in sorted(endpoints):
        active += delta
        peak = max(peak, active)
    return dict(compilations=len(endpoints)//2, peak_rustc_processes=peak,
                rustdesk_bin=(dict(zip(("lto", "codegen_units"), next(iter(roots))))
                              if len(roots) == 1 else None))


@contextmanager
def capture(env):
    evidence = {}
    if (env.get("BFP_TRIAL_ACTIVE") != "true" or env.get("BUILD_CHANNEL") != "ci"
            or env.get("BUILD_CONFIGURATION") != "TEST ONLY"
            or env.get("FORMAL_VALIDATION") != "true"
            or env.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or (env.get("PLATFORM"), env.get("PLATFORM_ARCH")) != ("macos", "x86_64")):
        yield evidence
        return
    if any(k in env for k in ("RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", SINK)):
        raise ValueError("BFP_TRIAL: unexpected existing rustc observer or wrapper")
    with TemporaryDirectory(prefix="bfp-rustc-") as tmp:
        directory = Path(tmp)
        sink = directory / "events.jsonl"
        sink.touch(mode=0o600)
        entry = directory / "rustc-observer"
        entry.write_text("#!/bin/sh\nexec " +
                         " ".join(shlex.quote(s) for s in
                                  (sys.executable, "-BS", str(Path(__file__).resolve()))) +
                         ' "$@"\n', encoding="utf-8")
        entry.chmod(0o700)
        env["RUSTC_WRAPPER"], env[SINK] = str(entry), str(sink)
        try:
            yield evidence
        finally:
            env.pop("RUSTC_WRAPPER")
            env.pop(SINK)
            try:
                evidence.update(summarize(sink))
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                pass  # Missing observations do not change compatibility results.


def main():
    start = time.monotonic_ns()
    # Match direct rustc invocation semantics, including Cargo's inherited jobserver fds.
    result = subprocess.run(sys.argv[1:], close_fds=False)
    if result.returncode == 0:
        try:
            record(os.environ[SINK], sys.argv[2:], start, time.monotonic_ns())
        except (KeyError, OSError):
            pass
    if result.returncode < 0:
        sig = -result.returncode
        if sig not in (signal.SIGKILL, signal.SIGSTOP):
            signal.signal(sig, signal.SIG_DFL)
        os.kill(os.getpid(), sig)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
