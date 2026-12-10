"""Stable 1.5.5 exact-source recipe review. No production authorization.

The historical archive digests are GitHub metadata, not independently downloaded
ZIP verification. This review never promotes a candidate or grants release rights.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from scripts.upstream import patchsets

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / 'docs/audits/stable-1.5.5-admission/review.json'
SOURCE = 'c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
HEAD = '744650883b63eb40d6245e3ed572cbc89a50835c'
COMMON = 'f52672c4f2739dac6cd7881d8678e4eba3a604294dfdb721274d656cdde179d4'
PATCH_HASHES = {"common":"7cd6ac399f1c3e5b68bedd730c7b0dd541d5bfa10b0fe549cf0ae95b6fd81eea","sos":"076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813"}
PLATFORMS = {"linux":"ec1318d8e03b9964ccaebceb09f28b73704f6e310bea2f669658116cc81ef1bb","windows":"7a835f1b6d13ac7027ebe0c06196be9f6e0cbdc6a3e582c6aba6430a580dd0f0","android":"65d6d514d7015d298c16b458fd8b5d561371c53fd2e9a5b54fbc6ec9719a00e2","macos":"0b56823564f7e75506fe9db8aa406e6e111dd363731c4eb08a2a5f5348b0f4d5"}
RUNNERS = {
    'windows': {'x86_64': 'windows-2022', 'aarch64': 'windows-11-arm'},
    'linux': {'x86_64': 'ubuntu-22.04', 'aarch64': 'ubuntu-22.04-arm'},
    'macos': {'x86_64': 'macos-26-intel', 'aarch64': 'macos-26'},
    'android': {'aarch64': 'ubuntu-24.04', 'armv7': 'ubuntu-24.04', 'x86_64': 'ubuntu-24.04'},
}
SUPPLEMENTAL = {'windows-aarch64-standard', 'windows-aarch64-sos'}


def require(ok, message):
    if not ok:
        raise ValueError('STABLE_155_RECIPE_REVIEW: ' + message)


def source(sha):
    require(sha == SOURCE, 'exact source required')
    meta = patchsets.verify('v4')
    require(meta['revision'] == 2 and meta['hashes'] == PATCH_HASHES,
            'patch content drift')
    selection = patchsets.require_selection('1.5.5', 'v4', channel='ci', source_sha=sha)
    require(selection['source_match'] and selection['compatibility_test_only']
            and not selection['stable_allowed'] and not selection['fallback'],
            'candidate authority changed')
    return sha


def expected_targets():
    return {f'{platform}-{arch}-{variant}': runner
            for platform, arches in RUNNERS.items() for arch, runner in arches.items()
            for variant in (('standard',) if platform == 'android' else ('standard', 'sos'))}


def artifact(row, name):
    require(row.get('name') == name and type(row.get('id')) is int and row['id'] > 0
            and type(row.get('size_in_bytes')) is int and row['size_in_bytes'] > 0
            and re.fullmatch(r'sha256:[0-9a-f]{64}', row.get('digest', '')),
            'invalid historical artifact metadata: ' + name)
    return row['id']


def validate_record(record):
    from scripts.release import candidate_evidence, qualification
    source(record.get('upstream_sha'))
    require(record.get('schema') == 'stable-155-native-recipe-review-v1'
            and record.get('upstream_repository') == 'rustdesk/rustdesk'
            and record.get('upstream_version') == '1.5.5'
            and record.get('patchset') == 'v4' and record.get('patch_revision') == 2
            and record.get('patch_hashes') == PATCH_HASHES
            and record.get('common_signature') == COMMON
            and record.get('platform_signatures') == PLATFORMS
            and record.get('hbb_common_sha') == '4aa4ed26519b15ede45ca3fa5b955c687b4cd3ae',
            'record identity drift')
    release = record['official_release']
    require(release['id'] == 473646319 and release['tag_name'] == '1.5.5'
            and release['draft'] is False and release['prerelease'] is False
            and record['official_tag'] == {'ref': 'refs/tags/1.5.5',
                                           'object': {'type': 'commit', 'sha': SOURCE}},
            'official tag/release mismatch')
    require(record['configuration'] == 'TEST ONLY'
            and record['stable_allowed'] is False and record['release_eligible'] is False
            and record['evidence_scope'] == 'GITHUB_REPORTED_ARCHIVE_DIGESTS_AND_SUCCESSFUL_AGGREGATE_JOBS'
            and all(record[k] == 'NOT_TESTED' for k in
                    ('production_configuration', 'production_signing', 'runtime_ui', 'real_remote_session')),
            'fixture evidence cannot confer production authority')
    evidence = record['evidence']
    require(evidence['repository'] == 'billradar/rustdesk-custom'
            and evidence['custom_head_sha'] == HEAD and evidence['pull_request'] == 291
            and evidence['run_id'] == 48357028053 and evidence['run_attempt'] == 2
            and evidence['workflow'] == '.github/workflows/build-validation.yml'
            and evidence['conclusion'] == 'success'
            and evidence['job_counts'] == {'success': 29, 'skipped': 3},
            'historical run identity mismatch')
    expected = expected_targets()
    selected = qualification.plan('stable')['selected']
    require(len(selected) == 15 and {e['id']: e['runner'] for e in selected} == expected
            and {e['id'] for e in selected if e['required']} == set(expected) - SUPPLEMENTAL
            and set(candidate_evidence.TARGETS) == set(expected) - SUPPLEMENTAL
            and set(evidence['targets']) == set(expected), 'matrix drift')
    ids = []
    for target, runner in expected.items():
        row = evidence['targets'][target]
        require(row['runner'] == runner and row['required'] is (target not in SUPPLEMENTAL),
                'target scope drift: ' + target)
        name = ('supplemental-windows-arm64-' + target.rsplit('-', 1)[1] + '-report'
                if target in SUPPLEMENTAL else candidate_evidence.expected_name(target))
        ids.append(artifact(row['report'], name))
    require(set(evidence['aggregates']) == {'base', 'windows_arm64'}
            and set(evidence['mac_receipts']) == {'standard', 'sos'}, 'aggregate inventory drift')
    for kind, attempt, count, job, artifact_id, name, digest in (
            ('base', 2, 13, 148728316517, 16342737581,
             'formal-v4-dry-run-48357028053-attempt-2',
             'sha256:509801441ec10c01d2b86e99ed7b4199ba5287bd8f0fc13fa664c2ea5b332077'),
            ('windows_arm64', 1, 2, 148696616072, 16312904420,
             'supplemental-windows-arm64-48357028053-attempt-1',
             'sha256:d0721ae123e3cbbda6b1b8024c946cb126c69946924426aa78049d491fa3fec0')):
        row = evidence['aggregates'][kind]
        require((row['attempt'], row['targets'], row['job_id']) == (attempt, count, job)
                and artifact(row['artifact'], name) == artifact_id
                and row['artifact']['digest'] == digest, 'aggregate identity drift')
        ids.append(artifact_id)
    for variant, row in evidence['mac_receipts'].items():
        ids.append(artifact(row, 'v4-formal-mac-arm64-' + variant + '-receipt'))
    require(len(ids) == len(set(ids)), 'duplicate evidence artifact')
    return record


def read():
    return validate_record(json.loads(RECORD.read_text()))


def inspect_source(tree):
    from scripts.build import build_adapter, macos_arm64_ci, windows_arm64, windows_arm64_fixture
    from scripts.platform import platform_adapter, unified_drm
    tree = Path(tree)
    record = read()
    source(build_adapter._official_sha(tree))
    require(not subprocess.check_output(['git', '-C', str(tree), 'status', '--porcelain',
                                         '--ignore-submodules=none']).strip(),
            'pristine official source required')
    require(subprocess.check_output(['git', '-C', str(tree), 'rev-parse', 'HEAD:libs/hbb_common'],
                                    text=True).strip() == record['hbb_common_sha'], 'submodule drift')
    require(os.environ.get('FORMAL_VALIDATION', 'false') != 'true'
            and not os.environ.get('BUILD_FLAVOR')
            and not any(k.startswith('DRMTAP_') for k in os.environ), 'review context drift')
    common = build_adapter.check(tree, channel='ci')
    require(common['signature'] == COMMON and common['upstream_version'] == '1.5.5'
            and common.get('candidate_source_sha') == SOURCE
            and common.get('ci_candidate_only') is True and common.get('stable_allowed') is False,
            'common candidate drift')
    profiles = {}
    for platform, arches in RUNNERS.items():
        for arch, runner in arches.items():
            if (platform, arch) == ('windows', 'aarch64'):
                # Supplemental ARM64 has its own exact recipe, not generic CI eligibility.
                windows_arm64.locked_inputs(tree, SOURCE)
                arm, identity = windows_arm64.inspect(tree, channel='ci')
                require(identity == windows_arm64_fixture.IDENTITY
                        and arm.get('candidate_source_sha') == SOURCE, 'Windows ARM64 bridge drift')
                p, job = platform_adapter.inspect(tree, platform, arch)
            else:
                p, job = platform_adapter.check(tree, platform, arch, channel='ci')
                require(p.get('candidate_source_sha') == SOURCE
                        and p.get('ci_candidate_only') is True
                        and p.get('stable_allowed') is False, 'platform candidate authority drift')
            require(p['signature'] == PLATFORMS[platform] and p['runner'] == runner
                    and p['platform'] == platform and p['architecture'] == arch
                    and not p['official_disabled'], 'platform identity drift')
            if platform == 'linux':
                # Compare exact recipe bytes without entering the formal-worker or production gate.
                require(unified_drm.sha(tree / 'build.py') == unified_drm.BUILD_SHA256
                        and platform_adapter.digest(json.loads(json.dumps(job))) == unified_drm.JOB_SHA256,
                        'unified DRM recipe drift')
                text = (tree / 'build.py').read_text()
                for key, value in [('LIBDRMTAP_REPO_PINNED', unified_drm.REPOSITORY),
                                   ('LIBDRMTAP_SHA_PINNED', unified_drm.PIN)]:
                    require(re.search(r'^' + key + r' = ' + re.escape(repr(value)) + r'$', text, re.M),
                            'libdrmtap pin drift')
            if (platform, arch) == ('macos', 'aarch64'):
                macos_arm64_ci.check_profile(tree, p)
            profiles[f'{platform}-{arch}'] = {'signature': p['signature'], 'runner': runner}
    return {'result': 'RECIPE_REVIEW_PASS', 'upstream_sha': SOURCE, 'patch_revision': 2,
            'patch_hashes': PATCH_HASHES, 'common_signature': COMMON, 'platforms': profiles,
            'targets': sorted(expected_targets()), 'historical_fixture_run': record['evidence']['run_id'],
            'historical_fixture_head': HEAD, 'stable_allowed': False, 'release_eligible': False,
            'production_configuration': 'NOT_TESTED', 'production_signing': 'NOT_TESTED'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = inspect_source(args.tree.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
