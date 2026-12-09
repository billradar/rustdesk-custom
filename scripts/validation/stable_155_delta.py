"""Incremental, read-only CI recipe review; never approves a production profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from scripts.build import build_adapter, windows_arm64
from scripts.platform import platform_adapter, unified_drm
from scripts.upstream import patchsets

BASE = '7c980dfa24fedfc700df196adfe2d6db1912a7d8'
TARGET = 'c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
ROOT = Path(__file__).resolve().parents[2]


def require(ok, message):
    if not ok:
        raise ValueError('STABLE_155_DELTA: ' + message)


def git(tree, *args):
    return subprocess.check_output(['git', '-C', str(tree), *args])


def raw(tree, path):
    return (tree/path).read_bytes().replace(b'\r\n', b'\n')


def version_only(old, new, before, after, path):
    require(old.count(before) == 1 and old.replace(before, after, 1) == new,
            'unexpected non-version change in ' + path)


def context(tree):
    require(git(tree, 'rev-parse', 'HEAD').decode().strip() == TARGET
            and os.environ.get('UPSTREAM_EXPECTED_SHA') == TARGET
            and os.environ.get('BUILD_CHANNEL') == 'ci'
            and os.environ.get('PATCHSET') == 'v4',
            'exact 1.5.5 CI candidate required')
    p = patchsets.require_selection('1.5.5', 'v4', channel='ci', source_sha=TARGET)
    require(p['source_match'] and p['compatibility_test_only'] and not p['stable_allowed'],
            'candidate must remain CI-only')
    meta = patchsets.verify('v4')
    require(meta['revision'] == 2, 'expected v4.2')
    return dict(schema='stable-155-delta-v1', base_sha=BASE, upstream_sha=TARGET,
                custom_sha=os.environ['GITHUB_SHA'], run_id=os.environ['GITHUB_RUN_ID'],
                run_attempt=os.environ['GITHUB_RUN_ATTEMPT'], patch_revision=meta['revision'],
                patch_hashes=meta['hashes'], release_eligible=False, native_builds_executed=False)


def helper_identity(tree):
    require(windows_arm64.sha(tree/windows_arm64.PATCH) == windows_arm64.LOCKED_HELPER_SHA256,
            'Flutter 3.44 helper differs from reviewed 1.5.4')
    require(git(tree, 'hash-object', windows_arm64.LOCKED_DIFF).decode().strip()
            == windows_arm64.LOCKED_DIFF_BLOB, 'Flutter lock diff changed')


def review(tree):
    result = context(tree)
    require(not git(tree, 'status', '--porcelain', '--ignore-submodules=none').strip(),
            'inspect clean official source before patches')
    git(tree, 'fetch', '--no-tags', '--depth=1', 'origin', BASE)
    with tempfile.TemporaryDirectory(prefix='stable-155-baseline-') as td:
        base = Path(td)/'source'
        git(tree, 'worktree', 'add', '--detach', str(base), BASE)
        try:
            require(git(base, 'rev-parse', 'HEAD').decode().strip() == BASE, 'baseline drift')
            require(git(base, 'rev-parse', 'HEAD:libs/hbb_common') ==
                    git(tree, 'rev-parse', 'HEAD:libs/hbb_common'), 'hbb_common drift')
            for path, old, new in (
                    ('.github/workflows/flutter-build.yml', b'  VERSION: "1.5.4"', b'  VERSION: "1.5.5"'),
                    ('Cargo.toml', b'version = "1.5.4"', b'version = "1.5.5"'),
                    ('flutter/pubspec.yaml', b'version: 1.5.4+72', b'version: 1.5.5+73')):
                version_only(raw(base, path), raw(tree, path), old, new, path)
            paths = set(build_adapter.CRITICAL_FILES + platform_adapter.FILES + [
                'flutter/build_android_deps.sh', 'flutter/ndk_arm64.sh', 'flutter/ndk_arm.sh',
                'flutter/ndk_x64.sh', 'flutter/android/app/build.gradle',
                windows_arm64.PATCH, windows_arm64.LOCKED_DIFF])
            paths -= {'Cargo.toml', 'flutter/pubspec.yaml'}
            for path in sorted(paths):
                require(raw(base, path) == raw(tree, path), 'changed reviewed build input: ' + path)
            helper_identity(tree)
            old, old_critical = build_adapter.inspect(base)
            new, new_critical = build_adapter.inspect(tree)
            known = json.loads((ROOT/'metadata/build/adapter-ci-candidates.json').read_text())['candidates']
            rows = [r for r in known if r['source_sha'] == BASE]
            require(len(rows) == 1 and rows[0]['signature'] == old['signature']
                    and rows[0]['ci_only'] is True and rows[0]['stable_allowed'] is False,
                    'baseline common candidate mismatch')
            require(old_critical == new_critical and old['signature'] == new['signature']
                    and old['upstream_version'] == '1.5.4' and new['upstream_version'] == '1.5.5',
                    'common adapter drift')
            known_platforms = json.loads((ROOT/'metadata/platform/ci-candidates.json').read_text())['candidates']
            platforms = {}
            for platform, runners in platform_adapter.CI_PLATFORM_RUNNERS.items():
                rows = [r for r in known_platforms if r['source_sha'] == BASE and r['platform'] == platform]
                require(len(rows) == 1 and rows[0]['ci_only'] is True and
                        rows[0]['stable_allowed'] is False and rows[0]['runners'] == runners,
                        'baseline platform candidate mismatch: ' + platform)
                observations = []
                for arch, runner in runners.items():
                    p, job = platform_adapter.inspect(base, platform, arch)
                    n, new_job = platform_adapter.inspect(tree, platform, arch)
                    require(p['signature'] == rows[0]['signature'] and p['runner'] == n['runner'] == runner
                            and job == new_job, 'platform job drift: ' + platform + '/' + arch)
                    old_tools, new_tools = dict(p['tools']), dict(n['tools'])
                    require(old_tools.pop('VERSION') == '1.5.4' and new_tools.pop('VERSION') == '1.5.5'
                            and old_tools == new_tools, 'platform environment drift')
                    for field in ('target', 'triplet', 'rust', 'flutter', 'vcpkg', 'ndk', 'cargo_ndk', 'cmake',
                                  'official_matrix', 'upstream_runner', 'official_disabled'):
                        require(p[field] == n[field], 'platform field drift: ' + platform + '/' + field)
                    if platform == 'linux':
                        # Validate the existing reviewed recipe on the historical source,
                        # then compare the actual new packaging job and build.py bytes.
                        unified_drm.validate_recipe(base, p, job)
                    observations.append(dict(arch=arch, runner=runner, signature=n['signature']))
                require(len({o['signature'] for o in observations}) == 1, 'platform signatures disagree')
                platforms[platform] = dict(signature=observations[0]['signature'], targets=observations)
            result.update(result='PASS', common_signature=new['signature'],
                          platform_interfaces=platforms, unchanged_build_inputs=sorted(paths),
                          unified_drm_recipe='UNCHANGED / NEW SOURCE NOT ADMITTED',
                          flutter_helper='UNCHANGED / TRANSFORM CHECK SEPARATE')
        finally:
            git(tree, 'worktree', 'remove', '--force', str(base))
    return result


def transform(tree):
    result = context(tree)
    variant = os.environ.get('VARIANT')
    require(variant in ('standard', 'sos'), 'invalid variant')
    helper_identity(tree)
    names = windows_arm64.LOCKED_TRANSFORMS
    before = {p: hashlib.sha256(raw(tree, p)).hexdigest() for p in names}
    subprocess.run(['bash', windows_arm64.PATCH], cwd=tree, check=True)
    after = {p: hashlib.sha256(raw(tree, p)).hexdigest() for p in names}
    require(all(before[p] != after[p] for p in names), 'incomplete Flutter transformation')
    subprocess.run(['bash', windows_arm64.PATCH], cwd=tree, check=True)
    require(after == {p: hashlib.sha256(raw(tree, p)).hexdigest() for p in names},
            'Flutter transformation is not idempotent')
    result.update(result='PASS', variant=variant, transforms=names, before=before, after=after,
                  flutter_pub_get='NOT RUN', bridge_codegen='NOT RUN')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['review', 'transform'])
    parser.add_argument('tree', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = (review if args.mode == 'review' else transform)(args.tree.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
