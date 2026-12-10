"""Consume a trusted Main Route plan for read-only handoff validation.

The handoff verifies provenance; the worker adapter only permits an already
maintained, non-candidate build profile in dry-run mode. No release authority.
"""
import json
import os
from pathlib import Path
import re
import subprocess

from scripts.release.artifacts import api
from scripts.upstream import main_route_receipt, patchsets

REPO = 'billradar/rustdesk-custom'
ROUTE = '.github/workflows/upstream-main-compatibility.yml'
NIGHTLY = '.github/workflows/nightly.yml'
PLAN_KEYS = frozenset(('schema', 'upstream_repository', 'upstream_branch',
    'upstream_sha', 'upstream_version', 'custom_repository_sha', 'patchset',
    'patch_revision', 'patch_hashes', 'build_signature', 'wayland_generation',
    'separate_wayland', 'wayland_policy_sha256', 'targets', 'release_mode'))


def require(ok, message):
    if not ok:
        raise ValueError('MAIN_ROUTE_HANDOFF: ' + message)


def hex_value(value, length):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{%d}' % length, value) is not None


def context(env):
    require(env.get('GITHUB_REPOSITORY') == REPO and
            env.get('GITHUB_REF') == 'refs/heads/main' and
            env.get('GITHUB_WORKFLOW_REF') == REPO + '/' + NIGHTLY + '@refs/heads/main' and
            env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch',
            'protected main Nightly workflow required')
    require(env.get('RELEASE_MODE') == 'dry-run' and
            env.get('FORCE_RETRY') == 'false' and
            env.get('MAIN_ROUTE_INPUT_WAYLAND', env.get('INCLUDE_WAYLAND')) == 'false' and
            not any(env.get(k) for k in ('FORMAL_SOURCE_SHA', 'OFFICIAL_RUN_ID',
                                        'ROUTER_EXPECTED_SHA', 'NIGHTLY_DISPLAY_LABEL')),
            'isolated read-only handoff; no legacy or release inputs')
    match = re.fullmatch(r'([1-9][0-9]*):([1-9][0-9]*):([0-9a-f]{64})',
                         env.get('MAIN_ROUTE_PLAN', ''))
    require(match is not None, 'expected run_id:attempt:plan_id')
    require(hex_value(env.get('GITHUB_SHA'), 40), 'invalid custom checkout')
    return match.groups()


def validate_run(run, run_id, attempt, custom_sha):
    require(str(run.get('id')) == run_id and str(run.get('run_attempt')) == attempt and
            run.get('repository', {}).get('full_name') == REPO and
            run.get('head_repository', {}).get('full_name') == REPO and
            run.get('head_branch') == 'main' and run.get('head_sha') == custom_sha and
            run.get('path') == ROUTE and run.get('event') in ('schedule', 'workflow_dispatch') and
            run.get('status') == 'completed' and run.get('conclusion') == 'success',
            'untrusted, stale or unsuccessful Main Route run')


def validate_receipt(data, run_id, attempt, plan_id, custom_sha):
    require(isinstance(data, dict) and
            data.get('schema') == 'main-route-compatibility-v1' and
            data.get('decision') == 'DRY_RUN_PLAN_READY' and
            data.get('compatibility_result') == 'PASS' and
            data.get('interface_review_result') == 'success' and
            data.get('reason') == 'COMPATIBILITY_AND_POLICY_PASS' and
            data.get('custom_ref') == 'refs/heads/main' and
            data.get('workflow_run_id') == run_id and
            data.get('workflow_run_attempt') == attempt and
            data.get('custom_repository_sha') == custom_sha and
            data.get('upstream_repository') == 'rustdesk/rustdesk' and
            all(data.get(k) is False for k in
                ('nightly_build_admitted', 'release_eligible', 'dispatch_enabled')),
            'receipt is not a valid diagnostic plan')
    plan = data.get('build_plan')
    require(isinstance(plan, dict) and set(plan) == PLAN_KEYS and
            plan.get('schema') == 'main-route-build-plan-v1' and
            plan.get('release_mode') == 'dry-run',
            'invalid plan shape or mode')
    require(hex_value(plan_id, 64) and data.get('plan_id') == plan_id and
            main_route_receipt.plan_digest(plan) == plan_id,
            'plan digest mismatch')
    for key in ('upstream_repository', 'upstream_branch', 'upstream_sha',
                'upstream_version', 'custom_repository_sha', 'patchset',
                'patch_revision', 'patch_hashes', 'build_signature'):
        require(plan[key] == data.get(key), 'receipt/plan mismatch: ' + key)
    require(hex_value(plan['upstream_sha'], 40) and
            hex_value(plan['build_signature'], 64) and
            isinstance(plan['upstream_branch'], str) and
            plan['upstream_branch'] and not any(c.isspace() for c in plan['upstream_branch']) and
            isinstance(plan['upstream_version'], str) and
            re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', plan['upstream_version']) and
            type(plan['patch_revision']) is int and plan['patch_revision'] > 0 and
            isinstance(plan['patch_hashes'], dict) and
            set(plan['patch_hashes']) == {'common', 'sos'} and
            all(hex_value(v, 64) for v in plan['patch_hashes'].values()),
            'invalid immutable build identity')
    require(isinstance(plan['patchset'], str) and re.fullmatch(r'v[1-9][0-9]*', plan['patchset']),
            'invalid patchset identity')
    meta = patchsets.verify(plan['patchset'])
    require(meta['revision'] == plan['patch_revision'] and
            meta['hashes'] == plan['patch_hashes'],
            'local patch bytes differ from plan')
    generation = plan['wayland_generation']
    require(generation in ('UNIFIED', 'LEGACY') and
            type(plan['separate_wayland']) is bool and
            plan['separate_wayland'] == (generation == 'LEGACY') and
            (hex_value(plan['wayland_policy_sha256'], 64) if generation == 'LEGACY'
             else plan['wayland_policy_sha256'] == ''),
            'invalid Wayland plan identity')
    targets = plan['targets']
    require(isinstance(targets, list) and targets and
            all(isinstance(t, dict) and set(t) == {'id', 'runner', 'required'} and
                isinstance(t['id'], str) and re.fullmatch(r'[a-z0-9_-]+', t['id']) and
                isinstance(t['runner'], str) and t['runner'] and type(t['required']) is bool
                for t in targets), 'invalid target list')
    ids = [t['id'] for t in targets]
    require(ids == sorted(set(ids)), 'duplicate or unordered targets')
    return plan


def consume(env, destination):
    run_id, attempt, plan_id = context(env)
    custom_sha = env['GITHUB_SHA']
    run_path = f'repos/{REPO}/actions/runs/{run_id}'
    validate_run(api(run_path), run_id, attempt, custom_sha)
    artifact_name = f'main-route-compatibility-{run_id}-attempt-{attempt}'
    found = []
    for page in range(1, 101):
        rows = api(f'{run_path}/artifacts?per_page=100&page={page}')['artifacts']
        found.extend(row for row in rows if row.get('name') == artifact_name and
                     row.get('expired') is False)
        if len(rows) < 100:
            break
    else:
        raise ValueError('MAIN_ROUTE_HANDOFF: artifact pagination exhausted')
    require(len(found) == 1 and type(found[0].get('size_in_bytes')) is int and
            0 < found[0]['size_in_bytes'] <= 1024 * 1024,
            'missing, duplicate or oversized attempt artifact')
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    require(not any(destination.iterdir()), 'handoff download directory must be empty')
    subprocess.run(['gh', 'run', 'download', run_id, '--repo', REPO,
                    '--name', artifact_name, '--dir', str(destination)],
                   check=True, timeout=60)
    path = destination / 'main-route-compatibility.json'
    require(list(destination.iterdir()) == [path] and path.is_file() and
            not path.is_symlink() and path.stat().st_size <= 1024 * 1024,
            'invalid handoff artifact contents')
    # Reject a rerun or source revision change during the download.
    validate_run(api(run_path), run_id, attempt, custom_sha)
    plan = validate_receipt(json.loads(path.read_text()), run_id, attempt, plan_id, custom_sha)
    return {'schema': 'nightly-main-route-handoff-v1', 'result': 'PASS',
            'main_route_run_id': run_id, 'main_route_run_attempt': attempt,
            'plan_id': plan_id, 'build_plan': plan, 'execution_enabled': False,
            'release_eligible': False}


def worker_discovery(handoff):
    """Convert a verified plan to existing worker inputs without official-run IDs.

    Do not expand candidate admission here; the current worker policy must
    already accept the exact source. Candidate migration is a separate step.
    """
    from scripts.release import nightly, qualification
    plan = handoff['build_plan']
    selection = patchsets.require_selection(plan['upstream_version'], plan['patchset'],
                                            channel='nightly', source_sha=plan['upstream_sha'])
    require(selection['source_match'] and not selection['fallback'] and
            not selection['compatibility_test_only'],
            'candidate or unknown profile still requires worker admission migration')
    targets = sorted(({'id': t['id'], 'runner': t['runner'], 'required': t['required']}
                      for t in qualification.plan('nightly')['selected']), key=lambda t: t['id'])
    require(plan['targets'] == targets, 'worker matrix differs from admitted plan')
    require(plan['wayland_policy_sha256'] == nightly.wayland_policy_hash(plan['separate_wayland']),
            'local Wayland policy differs from plan')
    return dict(channel='nightly', upstream_repository=plan['upstream_repository'],
                upstream_sha=plan['upstream_sha'], upstream_ref=plan['upstream_sha'],
                upstream_tag='', upstream_version=plan['upstream_version'],
                patchset=plan['patchset'], **selection,
                common_patch_hash=plan['patch_hashes']['common'],
                sos_patch_hash=plan['patch_hashes']['sos'],
                custom_repository_sha=plan['custom_repository_sha'],
                build_signature=plan['build_signature'],
                wayland_generation=plan['wayland_generation'],
                separate_wayland=plan['separate_wayland'],
                wayland_policy_sha256=plan['wayland_policy_sha256'],
                source_kind='main-route-plan', plan_id=handoff['plan_id'],
                main_route_run_id=handoff['main_route_run_id'],
                main_route_run_attempt=handoff['main_route_run_attempt'])


def main():
    data = consume(os.environ, Path('.work/main-route-handoff-input'))
    path = Path('.work/nightly-main-route-handoff.json')
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
