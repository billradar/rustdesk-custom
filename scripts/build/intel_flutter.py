"""Bound the Flutter subprocesses of the reviewed Intel CI build."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def run_stage(stage, argv, cwd, env, seconds):
    started = time.monotonic()
    print(f"Intel Flutter {stage} start limit={seconds}s", flush=True)
    process = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True)
    try:
        while True:
            remaining = seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise subprocess.TimeoutExpired(stage, seconds)
            try:
                status = process.wait(timeout=min(remaining, 300))
                break
            except subprocess.TimeoutExpired:
                if remaining <= 300:
                    raise
                print(f"Intel Flutter {stage} running elapsed={time.monotonic()-started:.1f}s", flush=True)
    except subprocess.TimeoutExpired:
        # Kill the group, including Pub, git and any inherited pipe writers.
        try:
            os.killpg(process.pid, signal.SIGTERM)
            time.sleep(2)
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        print(f"Intel Flutter {stage} timeout elapsed={time.monotonic()-started:.1f}s",
              file=sys.stderr, flush=True)
        return 124
    print(f"Intel Flutter {stage} exit={status} elapsed={time.monotonic()-started:.1f}s", flush=True)
    return status if status >= 0 else 128 - status


def build(root, args):
    flutter = shutil.which("flutter")
    if not flutter:
        raise RuntimeError("Intel CI requires Flutter")
    flutter = os.path.abspath(flutter)
    cwd = root / "flutter"
    env = dict(os.environ, FLUTTER_SUPPRESS_ANALYTICS="true", DART_SUPPRESS_ANALYTICS="true")
    for stage, command, limit in (("startup", ["--version"], 180),
                                  ("pub", ["pub", "get"], 900)):
        status = run_stage(stage, [flutter, *command], cwd, env, limit)
        if status:
            raise SystemExit(status)
    lock = cwd / "pubspec.lock"
    expected = lock.read_bytes()
    if not expected or not (cwd / ".dart_tool/package_config.json").is_file():
        raise RuntimeError("Intel Flutter dependency resolution incomplete")
    with tempfile.TemporaryDirectory(prefix="intel-flutter-") as directory:
        receipt = Path(directory) / "build-status"
        shim = Path(directory) / "flutter"
        shim.write_text('#!/bin/sh\nexec "$INTEL_PYTHON" "$INTEL_DRIVER" "$@"\n')
        shim.chmod(0o700)
        env.update(INTEL_RECEIPT=str(receipt), INTEL_PYTHON=sys.executable, INTEL_DRIVER=str(Path(__file__).resolve()),
                   INTEL_FLUTTER=flutter, INTEL_ROOT=str(cwd), INTEL_PATH=env["PATH"],
                   PATH=directory + os.pathsep + env["PATH"])
        result = subprocess.run(args, cwd=root, env=env)
        # Pinned build.py system2 maps all command failures to exit 255.
        # Recover only a recorded Flutter failure, never mask a later error.
        outer = result.returncode
        if outer < 0:
            raise SystemExit(128 - outer)
        if outer not in (0, 255):
            raise SystemExit(outer)
        if not receipt.is_file():
            if outer:
                raise SystemExit(outer)
            raise RuntimeError("Intel Flutter build wrapper did not complete")
        value = receipt.read_bytes()
        if not (1 <= len(value) <= 3 and value.isdigit() and int(value) <= 255):
            raise RuntimeError("Invalid Intel Flutter build status")
        if int(value) or outer:
            raise SystemExit(int(value) or outer)
    if lock.read_bytes() != expected:
        raise RuntimeError("Intel Flutter lock changed after resolution")


def forward(args):
    env = dict(os.environ)
    flutter = env.pop("INTEL_FLUTTER")
    env["PATH"] = env.pop("INTEL_PATH")
    if args[:2] != ["build", "macos"]:
        os.execve(flutter, [flutter, *args], env)
    if not Path.cwd().samefile(env["INTEL_ROOT"]) or "--pub" in args:
        raise RuntimeError("Unexpected Intel Flutter project or Pub override")
    status = run_stage("build", [flutter, "build", "macos", "--no-pub", *args[2:]],
                       Path.cwd(), env, 4500)
    with Path(env["INTEL_RECEIPT"]).open("x", encoding="ascii") as receipt:
        receipt.write(str(status))
    return status


if __name__ == "__main__":
    raise SystemExit(forward(sys.argv[1:]))
