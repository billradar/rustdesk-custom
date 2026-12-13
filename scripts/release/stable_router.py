#!/usr/bin/env python3
"""Route the latest official Stable release to a complete private Draft build."""
import os
import json
from pathlib import Path
import tempfile
import re
import subprocess
import sys

from scripts.release.router_retry_policy import decide, requested_force_retry
from scripts.release.coordinator_lite import from_hashes as lite_identity
from scripts.release.channel import build_identity, release_preflight, wayland_identity
from scripts.upstream.patchsets import ROOT, V2_BOUNDARY, version_tuple, patch_hash, patchset_for_version
from scripts.upstream.resolve import api, choose_stable

REPOSITORY = 'billradar/rustdesk-custom'
WORKFLOW = 'tag.yml'
MAX_ATTEMPTS = 3


def verify_context():
    """Only allow scheduled/manual routing from the trusted main branch."""
    if os.environ.get('GITHUB_REPOSITORY') != REPOSITORY:
        raise ValueError('Stable router may only run in the release repository')
    if os.environ.get('GITHUB_REF') != 'refs/heads/main':
        raise ValueError('Stable router may only dispatch from main')
    if os.environ.get('GITHUB_EVENT_NAME') not in ('schedule', 'workflow_dispatch'):
        raise ValueError('Unsupported Stable router trigger')
    if not re.fullmatch(r'[0-9a-f]{40}', os.environ.get('GITHUB_SHA', '')):
        raise ValueError('Stable router requires an exact custom repository SHA')


def discovery():
    release = choose_stable()
    if version_tuple(release['version']) >= (1,5,5):
        return dict(release,channel='stable',upstream_ref=release['upstream_tag'],
                    patchset=patchset_for_version(release['version'],'nightly',source_sha=release['upstream_sha']))
    data = {
        'channel': 'stable',
        'upstream_tag': release['upstream_tag'],
        'upstream_ref': release['upstream_tag'],
        'upstream_sha': release['upstream_sha'],
        'version': release['version'],
        'patchset': patchset_for_version(release['version'], channel='stable', source_sha=release['upstream_sha']),
    }
    return data



def existing_build(data):
    """Use the downstream release gate as the sole authority for reuse."""
    os.environ['INCLUDE_WAYLAND'] = 'false'
    return not release_preflight(data)['build_needed']


def _historical_patchset(version):
    """Validate recorded routing without admitting an archived generation to a new build.

    Historical exact mappings remain in the registry after retirement. Unknown
    versions must not inherit today's latest-maintained compatibility fallback.
    Current discovery/prepare/worker admission still use the active-only API.
    """
    numeric = version_tuple(version)
    registry = json.loads((ROOT / 'metadata/patch-profiles.json').read_text())
    if registry.get('schema') != 'patch-profiles-v1':
        raise ValueError('Unknown historical Patch Profile schema')
    normalized = '.'.join(map(str, numeric))
    profile_id = registry['exact_versions'].get(normalized)
    if profile_id is None and numeric < V2_BOUNDARY:
        profile_id = 'legacy-pre-1.5'
    if profile_id is None:
        raise ValueError('Unknown historical Stable version')
    selected = registry['profiles'][profile_id]['patchset']
    if not re.fullmatch(r'v[1-9][0-9]*', selected):
        raise ValueError('Invalid historical Patch Profile patchset')
    if selected not in registry.get('retired_patchsets', []):
        return patchset_for_version(version, channel='stable')
    return selected


def failed_before_lock(row):
    """Ignore only proven first-attempt Source resolver failures, never builds."""
    rid = row.get('id')
    if (type(rid) is not int or rid < 1 or row.get('run_attempt') != 1
            or row.get('path') != '.github/workflows/tag.yml'
            or row.get('head_branch') != 'main' or row.get('event') != 'workflow_dispatch'
            or row.get('status') != 'completed' or row.get('conclusion') != 'failure'
            or not re.fullmatch(r'[0-9a-f]{40}', str(row.get('head_sha', '')))
            or not all((row.get(k) or {}).get('full_name') == REPOSITORY
                       for k in ('repository','head_repository'))):
        return False
    jobs = api(f'repos/{REPOSITORY}/actions/runs/{rid}/attempts/1/jobs?per_page=100')
    rows = jobs['jobs']
    if (not rows or jobs.get('total_count') != len(rows) or len(rows) >= 100
            or any(j.get('run_id') != rid or j.get('run_attempt') != 1
                   or j.get('head_sha') != row['head_sha'] or j.get('status') != 'completed'
                   for j in rows)):
        return False
    sources = [j for j in rows if j['name'] == '01 · Source']
    if (len(sources) != 1 or sources[0]['conclusion'] != 'failure'
            or any(j['conclusion'] != 'skipped' for j in rows if j is not sources[0])):
        return False
    steps = sources[0]['steps']
    resolver = [s for s in steps if s['name'].startswith(
        'Run python3 scripts/release/channel.py resolve --channel ')]
    locks = [s for s in steps if s['name'] == 'Automatically freeze Stable build identity']
    return (len(resolver) == len(locks) == 1
            and resolver[0]['conclusion'] == 'failure'
            and locks[0]['conclusion'] == 'skipped'
            and resolver[0]['number'] < locks[0]['number'])


def recorded_identity(row):
    """Recover automatically computed identity from the run's latest lock attempt."""
    run_id = str(row.get('id', ''))
    if not re.fullmatch(r'[1-9][0-9]*', run_id):
        raise ValueError('Stable run identity missing; manual review required')
    with tempfile.TemporaryDirectory(prefix='stable-dedup-') as temp:
        result = subprocess.run(['gh', 'run', 'download', run_id, '--repo', REPOSITORY,
                                 '--pattern', f'stable-build-lock-{run_id}-*', '--dir', temp],
                                text=True, capture_output=True)
        candidates = []
        for path in Path(temp).glob('stable-build-lock-*/stable-lock.json'):
            match = re.fullmatch(r'stable-build-lock-' + run_id + r'-([1-9][0-9]*)', path.parent.name)
            if match:
                candidates.append((int(match.group(1)), path))
        if result.returncode != 0 or not candidates:
            if not candidates and failed_before_lock(row):
                print('Ignoring verified pre-lock Source failure:', run_id)
                return None
            raise ValueError('Stable build lock unavailable; manual review required')
        data = json.loads(max(candidates)[1].read_text())
    from scripts.release.stable_lock import SCHEMA
    if (data.get('schema') != SCHEMA or data.get('channel') != 'stable'
            or data.get('workflow_run') != run_id
            or data.get('custom_repository_sha') != row.get('head_sha')
            or type(data.get('wayland_included')) is not bool
            or type(data.get('android_signing_enabled')) is not bool):
        raise ValueError('Invalid historical Stable lock provenance')
    for key, size in (('upstream_sha', 40), ('common_patch_hash', 64), ('sos_patch_hash', 64)):
        if not re.fullmatch('[0-9a-f]{' + str(size) + '}', str(data.get(key, ''))):
            raise ValueError('Invalid historical Stable source identity')
    from scripts.release.compat_proof import recorded_proof
    token = recorded_proof(data)
    if token:
        if not re.fullmatch(r'[1-9][0-9]*:[1-9][0-9]*:'+data['upstream_sha'],str(token)):
            raise ValueError('Invalid historical proof identity')
        selected = patchset_for_version(data['version'],'nightly',source_sha=data['upstream_sha'])
    else:
        selected = _historical_patchset(data.get('version',''))
    if data.get('patchset') != selected:
        raise ValueError('Invalid historical Stable patchset')
    identity = build_identity(data['upstream_sha'], data['patchset'], data['common_patch_hash'],
                              data['sos_patch_hash'], wayland_included=data['wayland_included'],
                              wayland_policy_sha256=data.get('wayland_policy_sha256', ''),
                              android_signing_enabled=data['android_signing_enabled'])
    if data.get('build_identity') != identity:
        raise ValueError('Invalid historical Stable build identity')
    # A duplicate that skipped compilation has a successful workflow conclusion
    # but is not a successful build; do not let it poison future dedup.
    if data.get('dedup_state') in ('ACTIVE', 'SUCCESS', 'COOLDOWN'):
        return None
    if 'dedup_state' in data:
        raise ValueError('Unrecognized historical Stable skip marker')
    return lite_identity(data['upstream_sha'], data['common_patch_hash'], data['sos_patch_hash'])


def workflow_runs(tag, identity, signing_enabled=False, prior_run_number=None):
    """Find matching locked batches; unknown active dispatches block duplicate work."""
    runs = []
    for page in range(1, 11):
        batch = api(f'repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/runs?branch=main&event=workflow_dispatch&per_page=100&page={page}') or {}
        runs.extend(batch.get('workflow_runs', []))
        if len(batch.get('workflow_runs', [])) < 100:
            break
    else:
        raise ValueError('Stable workflow run history exceeds lookup limit; manual review required')
    # Only draft/release runs participate. Even an active or failed dry-run
    # must never block publication builds or consume their retry allowance.
    # Match requested source (or 'latest') regardless of Wayland/signing.
    selected = []
    candidates = {tag, tag.lstrip('v'), 'v' + tag.lstrip('v'), 'latest'}
    for row in runs:
        if row.get('head_branch') != 'main' or row.get('event') != 'workflow_dispatch':
            continue
        if prior_run_number is not None:
            try:
                number = int(row['run_number'])
            except (KeyError, ValueError, TypeError) as error:
                raise ValueError('Historical Stable run number unavailable') from error
            if number >= prior_run_number:
                continue
        # Admission-only dispatches never create locks or build artifacts.
        if row.get('display_title', '').endswith(' / admission-only'):
            continue
        parts = row.get('display_title', '').split(' / ')
        if len(parts) >= 4 and parts[2] in ('wayland=true', 'wayland=false'):
            del parts[2]  # Historical titles included the Wayland switch.
        if (len(parts) < 3 or not parts[0].startswith('Stable ')
                or parts[0][len('Stable '):] not in candidates
                or parts[1] not in ('draft', 'release')
                or parts[2] not in ('android-signing=true', 'android-signing=false')):
            continue
        if row.get('status') != 'completed':
            selected.append(row)
        elif recorded_identity(row) == identity:
            selected.append(row)
    return selected

def run_state(rows):
    if any(row.get('status') != 'completed' for row in rows):
        return 'ACTIVE'
    return 'EXHAUSTED' if len(rows) >= MAX_ATTEMPTS else 'RETRY'


def dispatch(tag, force_retry=False, proof=None):
    subprocess.run([
        'gh', 'workflow', 'run', WORKFLOW,
        '--repo', REPOSITORY,
        '--ref', 'main',
        '-f', f'upstream_ref={tag}',
        '-f', 'release_mode=draft',
        *(['-f','compatibility_proof='+proof] if proof else []),
        '-f', f'force_retry={str(force_retry).lower()}',
    ], check=True)


def dedup():
    """Admit only the oldest matching Stable workflow dispatch before any build."""
    if (os.environ.get('GITHUB_REF') != 'refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or os.environ.get('GITHUB_REPOSITORY') != REPOSITORY):
        raise ValueError('Stable Lite admission requires main workflow_dispatch')
    mode = os.environ.get('RELEASE_MODE', 'draft')
    if mode not in ('draft', 'dry-run'):
        raise ValueError('Invalid Stable release mode')
    force_retry = requested_force_retry()
    if force_retry and mode == 'dry-run':
        raise ValueError('force_retry is not valid for dry-run')
    if mode == 'dry-run':
        # Dry runs are isolated from both historical and active Lite admission.
        # Continue to the normal source/patch/lock and build validation.
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
                output.write('skip=false\n')
        print('Stable dry-run: no Lite history lookup or duplicate suppression')
        return
    try:
        number = int(os.environ['GITHUB_RUN_NUMBER'])
    except (KeyError, ValueError) as error:
        raise ValueError('Stable run number unavailable') from error
    if number < 1:
        raise ValueError('Invalid Stable run number')
    locked = json.loads(Path('.work/stable-lock.json').read_text())
    if (str(locked.get('workflow_run')) != os.environ.get('GITHUB_RUN_ID')
            or locked.get('custom_repository_sha') != os.environ.get('GITHUB_SHA')
            or locked.get('channel') != 'stable'):
        raise ValueError('Stable Lite lock provenance mismatch')
    identity = lite_identity(locked['upstream_sha'], locked['common_patch_hash'],
                             locked['sos_patch_hash'])
    rows = workflow_runs(locked['upstream_tag'], identity, prior_run_number=number)
    state = decide(rows, force_retry=force_retry)
    if state == 'REVIEW':
        raise ValueError('Stable Lite uncertain historical run requires manual review')
    # Build admission never authorizes publication.
    skip = state in ('ACTIVE', 'COOLDOWN', 'SUCCESS')
    if skip:
        # The frozen hash is not consumed on skipped workflows: flag the
        # uploaded lock so a skipped workflow success is never reused as output.
        locked['dedup_state'] = state
        Path('.work/stable-lock.json').write_text(json.dumps(locked, indent=2, sort_keys=True) + '\n')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('skip=' + str(skip).lower() + '\n')
    print('Stable Lite admission: ' + state + (' / skip' if skip else ' / continue'))

def manual_admission():
    """Resolve and freeze a proof for a manual Draft without caller-supplied proof."""
    verify_context()
    if (os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or os.environ.get('GITHUB_WORKFLOW_REF') !=
            f'{REPOSITORY}/.github/workflows/tag.yml@refs/heads/main'):
        raise ValueError('Manual Stable admission requires protected main Tag dispatch')
    inputs = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8-sig'))['inputs']
    from scripts.release.compat_proof import recorded_proof
    if (inputs.get('release_mode') != 'draft' or recorded_proof(inputs)
            or inputs.get('formal_source_sha')):
        raise ValueError('Manual admission requires ordinary Draft without proof')
    data = choose_stable(inputs.get('upstream_ref', ''))
    from scripts.release.stable_dryrun_proof import find
    proof = find(data)
    if not proof:
        # This entry is read-only until evidence exists. The scheduled router
        # owns compatibility probing and retries; never launch an extra build here.
        raise ValueError('No successful verified same-upstream compatibility run found; waiting for evidence')
    print('Automatic Stable admission:', data['upstream_tag'], proof)
    dispatch(data['upstream_tag'], force_retry=requested_force_retry(), proof=proof)


def route():
    verify_context()
    force_retry = requested_force_retry()
    data = discovery()
    # Rebuild eligibility is determined by upstream+patchset, not release
    # version alone: a changed patchset on the same upstream is a new build.
    identity = lite_identity(data['upstream_sha'],
                             patch_hash('common', data['patchset']),
                             patch_hash('sos', data['patchset']))
    matches = workflow_runs(data['upstream_tag'], identity)
    state = decide(matches, force_retry=force_retry)
    if state in ('ACTIVE', 'SUCCESS', 'COOLDOWN'):
        print(f"Stable matching build state={state}; skip.")
        return
    if state == 'REVIEW':
        raise ValueError('Stable retry requires manual review (cancelled, unknown, or exhausted)')
    if data.get('official_release_id'):
        from scripts.release.compat_proof import find_or_probe
        from scripts.release.stable_dryrun_proof import find
        proof = find(data)
        origin = 'Compatibility' if proof else 'Nightly'
        if not proof:
            proof = find_or_probe(data)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
                print('### Stable ' + data['upstream_tag'], file=out)
                print('Source `' + data['upstream_sha'] + '`',file=out)
                if proof:
                    print(f" · [{origin} proof](https://github.com/{REPOSITORY}/actions/runs/{proof.split(':')[0]})",file=out)
                else:
                    print(' · Waiting for a successful compatibility build.',file=out)
        if proof:
            # tag.yml rechecks the proof, then performs its usual Draft preflight.
            dispatch(data['upstream_tag'],force_retry=force_retry,proof=proof)
        return
    if existing_build(data):
        print(f"Complete Stable build already exists for {data['upstream_tag']}; skip.")
        return

    dispatch(data['upstream_tag'], force_retry=force_retry)
    print(f"Dispatched Stable Draft build for {data['upstream_tag']}."
          + (' (manual force_retry)' if force_retry else ''))


if __name__ == '__main__':
    if sys.argv[1:] == ['dedup']:
        dedup()
    elif sys.argv[1:] == ['manual-admission']:
        manual_admission()
    elif not sys.argv[1:]:
        route()
    else:
        raise SystemExit('Usage: stable_router.py [dedup|manual-admission]')
