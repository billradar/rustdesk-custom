"""Exact-source Intel host runtime reuse; no Homebrew installation."""
import ctypes
import hashlib
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile

SOURCE = "c8fcee54fa301850cbe22190e0c2dc38ba4f67bf"
DMG_VERSION = "1.3.0"
# Homebrew/core 78be471e76fd08fda249cd6d800d265d04eb631e, Formula/c/create-dmg.rb
DMG_SHA256 = "c50d2bc97c3d6292642bac55f530d247eaf4bf65ee605f26b4caf339383e381c"
DMG_URL = "https://github.com/create-dmg/create-dmg/archive/refs/tags/v1.3.0.tar.gz"
RECIPE = (
    "brew install llvm create-dmg",
    "if command -v pkg-config &>/dev/null; then",
    'echo "pkg-config is already installed"',
    "else",
    "brew install pkg-config",
    "fi",
)


def applies(env, arch):
    if arch != "x86_64" or env.get("UPSTREAM_EXPECTED_SHA") != SOURCE:
        return False
    if env.get("BUILD_CHANNEL") == "ci":
        return env.get("FORMAL_VALIDATION") == "true"
    return (env.get("BUILD_CHANNEL") in ("stable", "nightly")
            and env.get("BUILD_CONFIGURATION") == "PRODUCTION"
            and env.get("PLATFORM") == "macos"
            and env.get("FORMAL_VALIDATION", "") != "true")


def validate_recipe(script):
    actual = tuple(line.strip() for line in script.splitlines()
                   if line.strip() and not line.lstrip().startswith("#"))
    if actual != RECIPE:
        raise ValueError("BFP_INTEL_RUNTIME: official setup recipe changed")


def run(*argv, timeout=30):
    return subprocess.check_output(argv, text=True, timeout=timeout).strip()


def require(condition, message):
    if not condition:
        raise ValueError("BFP_INTEL_RUNTIME: " + message)


def prepare(output):
    require(applies(os.environ, os.environ.get("PLATFORM_ARCH")), "not admitted")
    require(sys.platform == "darwin" and platform.machine() == "x86_64",
            "native Intel macOS required")
    for name in ("pkg-config", "cmake", "xcodebuild", "hdiutil", "make", "curl"):
        require(shutil.which(name), "missing preinstalled " + name)
    print("BFP Intel runtime: " + run("pkg-config", "--version"), flush=True)
    print(run("xcodebuild", "-version"), flush=True)
    # Query only: do not install, upgrade, link or mutate a Homebrew formula.
    prefix = Path(run("brew", "--prefix", "llvm@20")).resolve()
    clang = prefix / "bin/clang"
    config = prefix / "bin/llvm-config"
    lib = prefix / "lib/libclang.dylib"
    require(clang.is_file() and config.is_file() and lib.is_file(),
            "preinstalled llvm@20 is incomplete")
    version = run(str(config), "--version")
    require(version.split(".")[0] == "20", "unreviewed LLVM major")
    for binary in (clang, lib):
        require("x86_64" in run("lipo", "-archs", str(binary)).split(),
                "non-Intel LLVM binary")
    handle = ctypes.CDLL(str(lib))
    handle.clang_createIndex.argtypes = [ctypes.c_int, ctypes.c_int]
    handle.clang_createIndex.restype = ctypes.c_void_p
    handle.clang_disposeIndex.argtypes = [ctypes.c_void_p]
    handle.clang_disposeIndex.restype = None
    index = handle.clang_createIndex(0, 0)
    require(index, "libclang initialization failed")
    handle.clang_disposeIndex(index)
    print("BFP Intel LLVM: " + version + "; libclang load: PASS", flush=True)

    # A small pinned shell utility; never ask Homebrew to resolve dependencies.
    # Verify the entire archive before extracting. No native code is compiled.
    work = Path(tempfile.mkdtemp(prefix="rustdesk-intel-runtime-",
                                 dir=os.environ["RUNNER_TEMP"]))
    archive = work / "create-dmg.tar.gz"
    run("curl", "--fail", "--location", "--silent", "--show-error",
        "--connect-timeout", "15", "--max-time", "90",
        "--output", str(archive), DMG_URL, timeout=100)
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == DMG_SHA256,
            "create-dmg archive digest mismatch")
    run("tar", "-xzf", str(archive), "-C", str(work))
    source = work / ("create-dmg-" + DMG_VERSION)
    install = work / "install"
    run("make", "-C", str(source), "install", "prefix=" + str(install))
    dmg = install / "bin/create-dmg"
    require(run(str(dmg), "--version") == "create-dmg " + DMG_VERSION,
            "create-dmg version mismatch")
    require((install / "share/create-dmg/support").is_dir(), "missing DMG support files")
    values = {
        "LIBCLANG_PATH": str(lib.parent),
        "LLVM_CONFIG_PATH": str(config),
        "CLANG_PATH": str(clang),
        "PATH": str(dmg.parent) + os.pathsep + os.environ["PATH"],
        "BFP_MACOS_INTEL_RUNTIME": "1",
        "HOMEBREW_NO_AUTO_UPDATE": "1",
        "HOMEBREW_NO_INSTALL_UPGRADE": "1",
        "HOMEBREW_NO_INSTALL_CLEANUP": "1",
    }
    output.write_text("".join("export " + key + "=" + shlex.quote(value) + "\n"
                              for key, value in values.items()))
    print("BFP Intel runtime ready: LLVM " + version + ", create-dmg " + DMG_VERSION,
          flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 -m scripts.build.macos_intel_runtime ENV_FILE")
    prepare(Path(sys.argv[1]))
