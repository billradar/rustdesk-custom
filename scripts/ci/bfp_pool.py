"""CI-only dependency pools; never cache prepared source or client binaries.

Cargo verifies locked crate archives. vcpkg determines native binary compatibility
with its own ABI keys (compiler, features, triplet, dependencies). Outer keys
partition the storage; they are not a build or release attestation.
"""
from __future__ import annotations

import hashlib
import sys
import os
from pathlib import Path
import re

from scripts.ci.native_scope import active_context
from scripts.ci.planner import ROOT
from scripts.ci.workflow import write_output

HOSTS = {
    ('linux', 'x86_64'): ('Linux', 'X64'),
    ('linux', 'aarch64'): ('Linux', 'ARM64'),
    ('windows', 'x86_64'): ('Windows', 'X64'),
    ('windows', 'aarch64'): ('Windows', 'ARM64'),
    ('macos', 'x86_64'): ('macOS', 'X64'),
    ('macos', 'aarch64'): ('macOS', 'ARM64'),
    **{('android', a): ('Linux', 'X64') for a in ('x86_64', 'aarch64', 'armv7')},
}


def hash_inputs(tree, names):
    h = hashlib.sha256()
    for name in names:
        p = tree / name
        if p.is_symlink():
            raise ValueError('BFP: symlinked dependency input')
        h.update(name.encode() + b'\0')
        if p.is_file():
            h.update(hashlib.sha256(p.read_bytes()).digest())
        else:
            h.update(b'missing')
    return h.hexdigest()


def keys(tree, platform, arch, host, host_arch, vcpkg):
    if HOSTS.get((platform, arch)) != (host, host_arch):
        raise ValueError('BFP: unexpected worker architecture')
    if not re.fullmatch(r'[0-9a-f]{40}', vcpkg):
        raise ValueError('BFP: missing reviewed vcpkg revision')
    # Cargo archive data is portable between target ABIs, but GitHub's archive
    # backend and home paths are host-specific. Linux's compiler runs inside a
    # container: do not claim its registry is the host registry.
    cargo = '' if platform == 'linux' or not (tree/'Cargo.lock').is_file() else (
        f'bfp-ci-crates-v1-{host}-{host_arch}-' + hash_inputs(tree, ['Cargo.lock']))
    native = '' if not (tree/'vcpkg.json').is_file() else (
        f'bfp-ci-vcpkg-v1-{host}-{host_arch}-{platform}-{arch}-{vcpkg}-'
        + hash_inputs(tree, ['vcpkg.json','vcpkg-configuration.json']))
    return cargo, native


def gradle_key(tree):
    """Portable dependency downloads only, never Gradle scripts or transforms.

    Use the reviewed project dependency configuration, not target ABI or a
    hand-maintained Gradle/SDK version list. Gradle still resolves dependencies.
    """
    root = tree/'flutter/android'
    if not root.is_dir() or root.is_symlink():
        return ''
    names = ['flutter/pubspec.lock']
    for path in root.rglob('*'):
        if path.is_symlink():
            continue
        if path.is_file() and (path.name.endswith(('.gradle','.gradle.kts','.lockfile'))
                or path.name in ('gradle.properties','gradle-wrapper.properties','libs.versions.toml','verification-metadata.xml')):
            if path.resolve().is_relative_to(root.resolve()):
                names.append(path.relative_to(tree).as_posix())
    if len(names)==1:
        return ''
    return 'bfp-ci-gradle-downloads-v1-Linux-X64-'+hash_inputs(tree,sorted(names))


def binary_sources(directory):
    path = str(directory.resolve())
    if any(c in path for c in ',;\r\n'):
        raise ValueError('BFP: unsafe cache path')
    return 'clear;files,' + path + ',readwrite'


def paired_sources(tree, directory, variant):
    """Local pilot only: share native archive cache after manifest match."""
    if variant not in ('standard', 'sos') or not (tree/'vcpkg.json').is_file():
        raise ValueError('BFP: invalid paired dependency input')
    if directory.resolve() != directory.absolute():
        raise ValueError('BFP: unsafe paired cache directory')
    marker = directory/'manifest.sha256'
    cache = directory/'archives'
    fingerprint = hash_inputs(tree, ['vcpkg.json','vcpkg-configuration.json'])
    if variant == 'standard':
        # New local pool, never resume a previous attempt or inherited cache.
        directory.mkdir(parents=True, exist_ok=False)
        cache.mkdir()
        marker.write_text(fingerprint+'\n', encoding='ascii')
    elif (not marker.is_file() or marker.is_symlink() or not cache.is_dir()
          or cache.is_symlink() or marker.read_text().strip() != fingerprint):
        return 'clear'
    return binary_sources(cache)


def pair_main():
    from scripts.ci.bfp_linux import worker_plan
    p = worker_plan()
    if p['mode'] != 'paired':
        raise ValueError('BFP: paired pilot required')
    print(paired_sources(ROOT/'.work/native/source', ROOT/'.work/bfp/paired-dependencies', os.environ['VARIANT']))


def main():
    if sys.argv[1:] == ['pair']:
        return pair_main()
    if sys.argv[1:]:
        raise ValueError('BFP: unexpected arguments')
    ci_pool()


def ci_pool():
    env = os.environ
    # No fork, production, signing or self-hosted worker can use this pool.
    if not active_context() or env.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise ValueError('BFP: CI-only hosted worker required')
    if any(env.get(k) for k in ('GH_TOKEN','GITHUB_TOKEN','RELEASE_APP_PRIVATE_KEY')):
        raise ValueError('BFP: privileged context forbidden')
    configure(env, ROOT/'.work/native/source', 'bfp-ci-')


def configure(env, tree, prefix):
    platform, arch = env['PLATFORM'], env['PLATFORM_ARCH']
    if not tree.is_dir() or tree.is_symlink():
        raise ValueError('BFP: verified source workspace required')
    cargo, native = keys(tree, platform, arch, env['RUNNER_OS'], env['RUNNER_ARCH'], env['BFP_VCPKG'])
    if cargo:
        home = Path.home().resolve()
        cargo_home = Path(env.get('CARGO_HOME') or home/'.cargo').resolve()
        if not cargo_home.is_relative_to(home):
            # Nonstandard runner setup: normal download path, no cache.
            cargo = ''
        else:
            directory = cargo_home/'registry/cache'
            if not directory.resolve().is_relative_to(home):
                raise ValueError('BFP: unsafe Cargo archive path')
            write_output('cargo_path', str(directory))
    if native:
        directory = ROOT/'.work/bfp-dependency-cache/vcpkg'
        if directory.resolve() != directory.absolute():
            raise ValueError('BFP: unsafe native cache path')
        directory.mkdir(parents=True, exist_ok=True)
        write_output('vcpkg_path', str(directory))
        # vcpkg owns ABI matching; a miss always compiles dependencies normally.
        with open(env['GITHUB_ENV'], 'a', encoding='utf-8') as out:
            out.write('VCPKG_BINARY_SOURCES='+binary_sources(directory)+'\n')
    gradle = ''
    if platform == 'android':
        home = Path.home().resolve()
        gradle_home = Path(env.get('GRADLE_USER_HOME') or home/'.gradle').resolve()
        directory = gradle_home/'caches/modules-2/files-2.1'
        if gradle_home.is_relative_to(home) and directory.resolve()==directory:
            gradle = gradle_key(tree)
            if gradle:
                write_output('gradle_path', str(directory))
    write_output('gradle_key', gradle.replace('bfp-ci-', prefix, 1))
    write_output('cargo_key', cargo.replace('bfp-ci-', prefix, 1))
    write_output('vcpkg_key', native.replace('bfp-ci-', prefix, 1))


if __name__ == '__main__':
    main()
