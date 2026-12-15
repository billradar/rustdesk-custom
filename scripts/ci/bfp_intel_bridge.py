"""Produce a fresh local bridge for the unregistered Intel experiment.

The current verified bridge lane uses Linux. This Intel adaptation is not
approved for hosted activation until validated natively. The immutable review
lock must still match the byte inventory; local generation alone is not trust.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from scripts.ci import bfp_intel_identity as identity

TOOLS = dict(bridge_rust='1.75', bridge_flutter='3.22.3', cargo_expand='1.0.95', frb='1.80.1')
RUSTUP_TOOLCHAIN = '1.75.0-x86_64-apple-darwin'
FLUTTER_REVISION = 'b0850beeb25f6d5b10426284f506557f66181b36'
FLUTTER_X64_ARCHIVE_SHA256 = 'b30b28ad6dd5ae1a6aefa23ff72d2418ef5e378a79bc55f7d8d5ba241416acbf'
LOCK_PATCH = '.github/patches/flutter_3.22_bridge_pubspec.lock.diff'
LOCK_SHA = '16a9b85e521ddb056312342aba8b43bbcb7c9ab3042763f7a1454b7e2a4eda53'
PROOF = 'bfp-intel-bridge.json'
FILES = ('src/bridge_generated.rs', 'src/bridge_generated.io.rs',
         'flutter/lib/generated_bridge.dart', 'flutter/lib/generated_bridge.freezed.dart',
         'flutter/macos/Runner/bridge_generated.h', 'flutter/ios/Runner/bridge_generated.h')


def require(ok, msg):
    if not ok:
        raise ValueError('BFP_INTEL_BRIDGE: ' + msg)


def digest(path, limit=16*1024*1024):
    require(path.resolve() == path and path.is_file() and 0 < path.stat().st_size <= limit,
            'unexpected generated bridge member')
    hashed = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024), b''):
            hashed.update(block)
    return hashed.hexdigest()


def proof(intel):
    return dict(schema='bfp-intel-bridge-same-worker-v1', intel_experiment=identity.shape(intel),
                tools=dict(TOOLS, framework_revision=FLUTTER_REVISION, flutter_archive_sha256=FLUTTER_X64_ARCHIVE_SHA256,
                           rustup_toolchain=RUSTUP_TOOLCHAIN),
                pub_lock_patch_sha256=LOCK_SHA, release_eligible=False, cross_run_reusable=False)


def verify(bridge, intel):
    manifest = bridge/'bridge-info.json'
    require(digest(manifest, 65536) == intel['bridge_manifest_sha256'], 'reviewed bridge digest mismatch')
    document = json.loads(manifest.read_bytes())
    require(document == dict(upstream_sha=identity.SOURCE, files={x:digest(bridge/x) for x in FILES}),
            'invalid generated bridge inventory')
    path = bridge/PROOF
    fingerprint = digest(path, 8192)
    record = json.loads(path.read_bytes())
    require(record == proof(intel) and identity.shape(record['intel_experiment']) == intel,
            'bridge did not belong to this exact Intel stage')
    mac, ios = FILES[-2:]
    require(document['files'][mac] == document['files'][ios], 'bridge headers differ')
    return fingerprint


def command(argv, cwd, env, *, capture=False):
    run = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         check=False, timeout=1080, text=True)
    require(run.returncode == 0, 'bridge command failed: ' + Path(argv[0]).name)
    if capture:
        require(len(run.stdout) <= 65536, 'unexpected bridge tool response')
        return run.stdout.strip()


def git(work, env, *args):
    return command(['git', '--no-replace-objects', *args], work, env, capture=True)


def pinned_flutter(private, env):
    supplied = Path(env.get('BFP_BRIDGE_FLUTTER_ARCHIVE',''))
    require(supplied.is_absolute() and supplied.resolve()==supplied and supplied.is_file()
            and 0 < supplied.stat().st_size < 2*1024**3, 'official Intel Flutter archive required')
    archive = private/'flutter-sdk.zip'
    shutil.copyfile(supplied,archive)
    require(digest(archive,2*1024**3)==FLUTTER_X64_ARCHIVE_SHA256, 'Intel Flutter archive digest mismatch')
    install = private/'flutter-install'
    install.mkdir(mode=0o700)
    command(['/usr/bin/ditto','-x','-k',str(archive),str(install)],private,env)
    sdk = install/'flutter'
    dart = sdk/'bin/cache/dart-sdk/bin/dart'
    require(sdk.resolve()==sdk and dart.is_file() and dart.resolve()==dart, 'missing SDK or native Dart')
    require(command(['/usr/bin/lipo','-archs',str(dart)],private,env,capture=True)=='x86_64',
            'bridge Dart is not native Intel')
    flutter = sdk/'bin/flutter'
    require(flutter.resolve()==flutter and flutter.is_file(), 'missing verified Flutter entry')
    env['FLUTTER_ROOT'] = str(sdk)
    return sdk, flutter


def generate(root, env):
    """Fixed command path, after protected controller admission and token removal."""
    intel = identity.from_env(env)
    require(intel and sys.platform=='darwin' and platform.machine()=='x86_64', 'native Intel stage required')
    identity.checkout(intel, root)
    work = root/'.work'
    runtime = work/'bfp-runtime'
    staging = work/'bfp-input'
    require(all(x.resolve() == x and x.is_dir() for x in (work, runtime, staging))
            and env.get('RUNNER_TEMP') == env.get('TMPDIR') == str(runtime)
            and not any(staging.iterdir()), 'bridge must start in an empty owned stage')
    base = staging/'official'
    bridge = staging/'bridge'
    source = runtime/'bridge-src'
    private = runtime/'bridge-tool'
    private.mkdir(mode=0o700)
    # Branch code cannot provide URLs or a generator command. Use the existing
    # reviewed source fetcher at the fixed public upstream commit.
    isolated = dict(env, GIT_TERMINAL_PROMPT='0', GIT_CONFIG_NOSYSTEM='1',
                    GIT_CONFIG_GLOBAL='/dev/null', GIT_ALLOW_PROTOCOL='https',
                    CARGO_HOME=str(private/'cargo'), PUB_CACHE=str(private/'pub'),
                    CARGO_TARGET_DIR=str(private/'target'), HOME=str(private),
                    RUSTUP_TOOLCHAIN=RUSTUP_TOOLCHAIN, CARGO_INCREMENTAL='0')
    require(Path(env.get('RUSTUP_HOME','')).is_absolute(), 'pinned Rust toolchains required')
    command(['/bin/bash','scripts/source/prepare.sh',identity.SOURCE,str(base)], root, isolated)
    require(git(base, isolated, 'rev-parse', '--show-toplevel', 'HEAD').splitlines()
            == [str(base), identity.SOURCE]
            and not git(base, isolated, 'status', '--porcelain', '--untracked-files=all', '--ignored',
                        '--ignore-submodules=none'), 'not a pristine exact official source')
    from scripts.build.formal_validation import build_profile
    profile = build_profile(base, identity.SOURCE)
    require(all(profile.get(k) == v for k,v in TOOLS.items()), 'bridge tool profile changed')
    sdk, flutter = pinned_flutter(private, isolated)
    rustup = shutil.which('rustup', path=env['PATH'])
    require(rustup and Path(rustup).is_absolute(), 'missing Rust toolchain resolver')
    paths = command([rustup,'which','--toolchain',RUSTUP_TOOLCHAIN,'rustc'], private, isolated, capture=True)
    toolchain = Path(paths).parent
    require(toolchain.is_absolute() and toolchain.is_dir()
            and toolchain.resolve().is_relative_to(Path(env['RUSTUP_HOME']).resolve()),
            'Rust binary does not belong to pinned installation')
    tool_bin = private/'install/bin'
    isolated['PATH'] = os.pathsep.join((str(sdk/'bin'),str(tool_bin),str(toolchain),env['PATH']))
    version = command([str(toolchain/'rustc'),'-vV'], private, isolated,capture=True)
    require('release: 1.75.0' in version.splitlines() and 'host: x86_64-apple-darwin' in version.splitlines(),
            'bridge compiler version or architecture changed')
    fv = json.loads(command([str(flutter),'--version','--machine'],private,isolated,capture=True))
    require(fv.get('frameworkVersion') == TOOLS['bridge_flutter'] and fv.get('channel') == 'stable'
            and fv.get('frameworkRevision') == FLUTTER_REVISION,
            'bridge Flutter revision missing or version changed')
    compiler = Path(command(['xcrun','--sdk','macosx','--find','clang'],private,isolated,capture=True))
    sdkroot = Path(command(['xcrun','--sdk','macosx','--show-sdk-path'],private,isolated,capture=True))
    require(sdkroot.is_absolute() and (sdkroot/'usr/include').is_dir(), 'missing Xcode SDK headers')
    clang_library = compiler.parent.parent/'lib/libclang.dylib'
    require(compiler.is_absolute() and clang_library.is_file(), 'missing Xcode libclang')
    for binary in (compiler, clang_library):
        require('x86_64' in command(['/usr/bin/lipo','-archs',str(binary)], private,isolated,
                                    capture=True).split(), 'not Intel-capable Xcode binaries')
    isolated.update(SDKROOT=str(sdkroot), LIBCLANG_PATH=str(clang_library.parent))
    smoke = private/'sdk-check.c'
    smoke.write_text('#include <stdlib.h>\n#include <inttypes.h>\n')
    command([str(compiler),'-arch','x86_64','-isysroot',str(sdkroot),'-fsyntax-only',str(smoke)],private,isolated)
    command([sys.executable,'-I','-c','import ctypes,sys; print(ctypes.CDLL(sys.argv[1]).clang_createIndex)',
             str(clang_library)],private,isolated)
    # No global installs, source mutations in official input, or cache warmed in
    # the actual measured worker by the bridge's Cargo/pub operations.
    cargo = str(toolchain/'cargo')
    root_args = ['--locked','--root',str(tool_bin.parent)]
    command([cargo,'install','cargo-expand','--version',TOOLS['cargo_expand'],*root_args],private,isolated)
    command([cargo,'install','flutter_rust_bridge_codegen','--version',TOOLS['frb'],
             '--features','uuid',*root_args],private,isolated)
    shutil.copytree(base,source,symlinks=True)
    require(all(not (source/p).exists() and not (source/p).is_symlink() for p in FILES),
            'source already contains a generated bridge')
    path = source/'flutter/pubspec.yaml'
    require(path.is_file() and path.resolve()==path, 'missing bridge pubspec')
    yaml = path.read_text()
    require(yaml.count('extended_text: 14.0.0')==1, 'bridge pubspec pin changed')
    path.write_text(yaml.replace('extended_text: 14.0.0', 'extended_text: 13.0.0'))
    require(digest(source/LOCK_PATCH) == LOCK_SHA, 'bridge lock patch changed')
    git(source,isolated,'apply','--check',LOCK_PATCH)
    git(source,isolated,'apply',LOCK_PATCH)
    lock = digest(source/'flutter/pubspec.lock')
    command([str(flutter),'pub','get','--enforce-lockfile'],source/'flutter',isolated)
    require(digest(source/'flutter/pubspec.lock') == lock, 'bridge lock drifted')
    command([str(tool_bin/'flutter_rust_bridge_codegen'),'--rust-input','./src/flutter_ffi.rs',
             '--dart-output','./flutter/lib/generated_bridge.dart',
             '--c-output','./flutter/macos/Runner/bridge_generated.h'],source,isolated)
    mac, ios = FILES[-2:]
    digest(source/mac)
    dest = source/ios
    require(not dest.exists() and dest.resolve()==dest, 'bridge target escaped source')
    shutil.copyfile(source/mac,dest)
    bridge.mkdir(mode=0o700)
    for name in FILES:
        digest(source/name)
        target = bridge/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source/name,target)
    # Preserve the reviewed repository's bridge metadata byte encoding.
    (bridge/'bridge-info.json').write_text(json.dumps(dict(upstream_sha=identity.SOURCE,
        files={x:digest(bridge/x) for x in FILES}),indent=2)+'\n')
    (bridge/PROOF).write_text(json.dumps(proof(intel),sort_keys=True)+'\n')
    return verify(bridge,intel)


if __name__ == '__main__':
    generate(Path.cwd().resolve(),os.environ)
