"""Metadata-only CI worker observations, not a toolchain attestation or cache key."""
from __future__ import annotations
import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from scripts.ci.planner import digest

OS = {'linux': 'Linux', 'windows': 'Windows', 'macos': 'macOS', 'android': 'Linux'}
ARCH = {'x86_64': 'X64', 'aarch64': 'ARM64', 'armv7': 'X64'}
SHA = re.compile(r'[0-9a-f]{40}')
HEX = re.compile(r'[0-9a-f]{64}')
TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+:-]{0,99}')
BASE_TOOLS = {'rustc', 'cargo', 'cmake', 'vcpkg_commit'}


def require(ok, msg):
    if not ok:
        raise ValueError('DRF_COMPLETION: ' + msg)


def tools_for(platform):
    return BASE_TOOLS | {'linux': {'docker_image'}, 'windows': {'flutter'},
                         'macos': {'flutter', 'xcode'}, 'android': {'flutter', 'ndk'}}[platform]


def token(value):
    return value if isinstance(value, str) and TOKEN.fullmatch(value) else None


def probe(argv, pattern):
    """Only retain a bounded version token, never log command output or environment."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=25, check=True)
        m = re.search(pattern, r.stdout, re.MULTILINE)
        return token(m.group(1)) if m else None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def observe(platform, arch, variant):
    env = os.environ
    result = {
        'rustc': probe(['rustc', '--version'], r'^rustc ([0-9][\w.+-]*)'),
        'cargo': probe(['cargo', '--version'], r'^cargo ([0-9][\w.+-]*)'),
        'cmake': probe(['cmake', '--version'], r'^cmake version ([0-9][\w.+-]*)'),
        'vcpkg_commit': probe(['git', '-C', env['VCPKG_ROOT'], 'rev-parse', 'HEAD'], r'^([0-9a-f]{40})$') if env.get('VCPKG_ROOT') else None,
    }
    if platform == 'linux':
        image = f"rustdesk-build-{arch}-{variant}-{env['GITHUB_RUN_ID']}"
        result['docker_image'] = probe(['docker', 'image', 'inspect', '--format', '{{.Id}}', image], r'^(sha256:[0-9a-f]{64})$')
    else:
        # Windows ARM64 uses a pinned bridge; this is the observable CLI, not proof of the embedded engine.
        # Flutter may be a .bat shim on Windows, so explicitly invoke cmd with a fixed command.
        argv = ['cmd.exe', '/d', '/c', 'flutter --version --machine'] if platform == 'windows' else ['flutter', '--version', '--machine']
        result['flutter'] = probe(argv, r'"frameworkVersion"\s*:\s*"([0-9][\w.+-]*)"')
    if platform == 'macos':
        result['xcode'] = probe(['xcodebuild', '-version'], r'^Xcode ([0-9][\w.+-]*)')
    if platform == 'android':
        ndk = env.get('ANDROID_NDK_HOME') or env.get('ANDROID_NDK_ROOT')
        try:
            text = (Path(ndk)/'source.properties').read_text() if ndk else ''
            m = re.search(r'^Pkg.Revision\s*=\s*([0-9][\w.+-]*)', text, re.MULTILINE)
            result['ndk'] = token(m.group(1)) if m else None
        except (OSError, UnicodeError):
            result['ndk'] = None
    return result


def completion(report, platform, arch, variant, env, tools):
    target = '-'.join((platform, arch, variant))
    evidence = report.get('formal_source_evidence', report.get('source_evidence', {}))
    marker = evidence.get('formal_validation', {})
    require(env.get('BUILD_CHANNEL') == 'ci' and env.get('FORMAL_VALIDATION') == 'true', 'not isolated fixture')
    require(report.get('release_eligible') is False and evidence.get('release_eligible') is False
            and report.get('variant') == variant and report.get('upstream_sha') == env.get('UPSTREAM_EXPECTED_SHA')
            and marker.get('custom_repository_sha') == env.get('GITHUB_SHA')
            and marker.get('workflow_run') == env.get('GITHUB_RUN_ID'), 'source/run mismatch')
    require(report.get('architecture', report.get('arch')) == arch, 'architecture mismatch')
    if 'platform' in report:
        require(report['platform'] == platform, 'platform mismatch')
    item = dict(schema='drf-native-completion-v1', target_id=target, result='PASS', release_eligible=False,
                run_id=int(env['GITHUB_RUN_ID']), run_attempt=int(env['GITHUB_RUN_ATTEMPT']),
                custom_sha=env['GITHUB_SHA'], upstream_sha=env['UPSTREAM_EXPECTED_SHA'],
                source_manifest_sha256=evidence.get('source_manifest_sha256'),
                package_inventory_sha256=digest(report['packages']),
                runner_os=env.get('RUNNER_OS'), runner_arch=env.get('RUNNER_ARCH'),
                image_os=token(env.get('ImageOS')), image_version=token(env.get('ImageVersion')),
                tools=tools, observation_scope='worker-host-and-linux-image-id',
                cross_run_reusable=False)
    verify(item, target, marker, evidence['source_manifest_sha256'], report['packages'], max_attempt=item['run_attempt'])
    return item


def verify(item, target, marker, manifest, packages, *, max_attempt):
    platform, arch, variant = target.split('-')
    require(isinstance(item, dict) and set(item)=={'schema','target_id','result','release_eligible','run_id','run_attempt','custom_sha','upstream_sha','source_manifest_sha256','package_inventory_sha256','runner_os','runner_arch','image_os','image_version','tools','observation_scope','cross_run_reusable'}, 'invalid completion fields')
    require(item.get('schema') == 'drf-native-completion-v1' and item.get('target_id') == target
            and item.get('result') == 'PASS' and item.get('release_eligible') is False
            and item.get('cross_run_reusable') is False and item.get('observation_scope') == 'worker-host-and-linux-image-id'
            and item.get('custom_sha') == marker.get('custom_repository_sha')
            and item.get('upstream_sha') == marker.get('upstream_sha')
            and type(item.get('run_id')) is int and str(item['run_id']) == marker.get('workflow_run')
            and type(item.get('run_attempt')) is int and 1 <= item['run_attempt'] <= max_attempt
            and isinstance(manifest, str) and HEX.fullmatch(manifest) and item.get('source_manifest_sha256') == manifest
            and item.get('package_inventory_sha256') == digest(packages), 'completion identity mismatch: ' + target)
    # Android cross-compiles all three ABIs on x64; all other targets are native workers.
    require(item.get('runner_os') == OS[platform] and item.get('runner_arch') == ('X64' if platform == 'android' else ARCH[arch]), 'runner identity mismatch: ' + target)
    tools = item.get('tools')
    require(isinstance(tools, dict) and set(tools) == tools_for(platform)
            and all(v is None or token(v) == v for v in tools.values()), 'invalid observation inventory')
    for k in ('image_os', 'image_version'):
        require(item.get(k) is None or token(item[k]) == item[k], 'invalid runner image token')
    require(tools['vcpkg_commit'] is None or SHA.fullmatch(tools['vcpkg_commit']), 'invalid vcpkg commit')
    if platform == 'linux':
        require(isinstance(tools['docker_image'], str) and re.fullmatch(r'sha256:[0-9a-f]{64}', tools['docker_image']), 'missing actual Linux build image')
    return digest(item)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('report', type=Path); p.add_argument('platform', choices=OS)
    p.add_argument('arch', choices=ARCH); p.add_argument('variant', choices=('standard', 'sos'))
    a = p.parse_args()
    report = json.loads(a.report.read_text())
    require('native_completion' not in report, 'duplicate completion')
    report['native_completion'] = completion(report, a.platform, a.arch, a.variant, os.environ, observe(a.platform, a.arch, a.variant))
    a.report.write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')

if __name__ == '__main__':
    main()
