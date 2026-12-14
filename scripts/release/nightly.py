#!/usr/bin/env python3
"""Lock the official default branch HEAD. Run history is only for legacy evidence."""
import argparse
import base64
from datetime import datetime, timezone
import json
import hashlib
import time
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.error
try:
    import tomllib
except ImportError:
    import tomli as tomllib
from scripts.release.router_retry_policy import decide, requested_force_retry, MAX_ATTEMPTS, RETRYABLE
from scripts.release.coordinator_lite import from_hashes as lite_identity, patchset_sha256
from scripts.upstream.resolve import api
from scripts.upstream.patchsets import profile_for_version, patch_hash, NIGHTLY_VERSION

REPO = 'billradar/rustdesk-custom'
OFFICIAL = 'rustdesk/rustdesk'
ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / '.work/qualification-aggregate/assets'

# New titles are for display only; dedup never trusts shortened SHA values.
DISPLAY_RUN_TITLE = re.compile(
    r'Nightly (?P<label>' + NIGHTLY_VERSION + r' / upstream=[0-9a-f]{8} / '
    r'patchset=v[1-9][0-9]*@[0-9a-f]{8} / build=[0-9a-f]{8})'
    r' / (?P<mode>dry-run|draft|release)(?: / wayland=(?P<wayland>true|false|auto))?'
    r' / android-signing=(?P<signing>true|false)'
)


def repository():
    """Use the repository that owns this workflow, including user clones."""
    repo = os.environ.get('GITHUB_REPOSITORY', REPO)
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError('Invalid custom repository identity')
    return repo


# Narrow exception for official-only Windows final signing. All other failure
# classes remain fail-closed until their independent-build safety is reviewed.
_NIGHTLY_PREFIX = 'run-flutter-nightly-build / '
_FINAL_SIGN = 'Sign rustdesk self-extracted file'
_SIGNING_JOBS = {'x86_64-pc-windows-msvc', 'aarch64-pc-windows-msvc'}
_REQUIRED_UPSTREAM_JOBS = _SIGNING_JOBS | {
    'validate-update-metadata-keys',
    'generate-bridge / generate_bridge (x86_64-unknown-linux-gnu, ubuntu-22.04, 3.44.9, bridge-artifact-flutter-3.44)',
    'generate-bridge / generate_bridge (x86_64-unknown-linux-gnu, ubuntu-22.04, 3.22.3, bridge-artifact)',
    'build-RustDeskTempTopMostWindow (windows-11-arm, ARM64) / build-RustDeskTempTopMostWindow',
    'build-RustDeskTempTopMostWindow (windows-2022, x64) / build-RustDeskTempTopMostWindow',
    'x86_64-apple-darwin', 'aarch64-apple-darwin',
    'build rustdesk linux x86_64-unknown-linux-gnu',
    'build rustdesk linux aarch64-unknown-linux-gnu',
    'build rustdesk android apk aarch64-linux-android',
    'build rustdesk android apk armv7-linux-androideabi',
    'build rustdesk android apk x86_64-linux-android',
    'build rustdesk android universal apk',
}
_ALLOWED_SKIPS = {'build-rustdesk-web', 'publish_unsigned', 'publish-signed-update-metadata'}


def trusted_official_run(run, branch):
    return (run.get('status') == 'completed'
            and run.get('conclusion') in ('success', 'failure')
            and run.get('head_branch') == branch
            and run.get('event') in ('schedule', 'workflow_dispatch')
            and run.get('path') == '.github/workflows/flutter-nightly.yml'
            and (run.get('head_repository') or {}).get('full_name') == OFFICIAL
            and re.fullmatch(r'[0-9a-f]{40}', str(run.get('head_sha', '')))
            and re.fullmatch(r'[1-9][0-9]*', str(run.get('id', ''))))


def official_admission(run):
    """Return bounded, attempt-specific evidence; never execute upstream logs."""
    if run['conclusion'] == 'success':
        return dict(official_admission='SUCCESS')
    attempt = str(run.get('run_attempt', ''))
    if not re.fullmatch(r'[1-9][0-9]*', attempt):
        return None
    run_id = str(run['id'])
    jobs = []
    for page in range(1, 11):
        packet = api(f'repos/{OFFICIAL}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page={page}')
        rows = packet.get('jobs')
        total = packet.get('total_count')
        if not isinstance(rows, list) or type(total) is not int or total <= 0:
            return None
        jobs.extend(rows)
        if len(jobs) >= total:
            if len(jobs) != total:
                return None
            break
        if len(rows) != 100:
            return None
    else:
        return None
    names, ids, failed = set(), set(), []
    for job in jobs:
        name = job.get('name', '')
        job_id = str(job.get('id', ''))
        if (not isinstance(name, str) or not name.startswith(_NIGHTLY_PREFIX)
                or not re.fullmatch(r'[1-9][0-9]*', job_id) or job_id in ids
                or str(job.get('run_id')) != run_id
                or str(job.get('run_attempt', attempt)) != attempt
                or job.get('head_sha', run['head_sha']) != run['head_sha']
                or job.get('status') != 'completed'):
            return None
        name = name[len(_NIGHTLY_PREFIX):]
        if name in names:
            return None
        names.add(name)
        ids.add(job_id)
        conclusion = job.get('conclusion')
        if conclusion == 'success':
            continue
        if conclusion == 'skipped' and name in _ALLOWED_SKIPS:
            continue
        if conclusion != 'failure' or name not in _SIGNING_JOBS:
            return None
        steps = job.get('steps')
        if not isinstance(steps, list) or not steps:
            return None
        if any(s.get('status', 'completed') != 'completed'
               or s.get('conclusion') not in ('success', 'skipped', 'failure') for s in steps):
            return None
        bad = [s for s in steps if s.get('conclusion') == 'failure']
        if len(bad) != 1 or bad[0].get('name') != _FINAL_SIGN:
            return None
        sign_index = steps.index(bad[0])
        required = ('Build rustdesk', 'Sign rustdesk files',
                    'Build self-extracted executable', 'Build msi')
        for step in required:
            matches = [s for s in steps[:sign_index] if s.get('name') == step]
            if len(matches) != 1 or matches[0].get('conclusion') != 'success':
                return None
        failed.append(job_id)
    if not failed or not _REQUIRED_UPSTREAM_JOBS <= names:
        return None
    # Bind evidence to the latest attempt, not a stale successful/failed snapshot.
    current = api(f'repos/{OFFICIAL}/actions/runs/{run_id}')
    if (not trusted_official_run(current, run['head_branch'])
            or any(current.get(k) != run.get(k) for k in
                   ('id', 'run_attempt', 'status', 'conclusion', 'head_sha', 'head_branch', 'event', 'path'))):
        return None
    return dict(official_admission='WINDOWS_FINAL_SIGN_ONLY',
                official_run_attempt=attempt, official_failed_job_ids=','.join(sorted(failed)))


def discover(run_id='', allow_retired_skip=False):
    routed = os.environ.get('MAIN_HEAD') if allow_retired_skip and not run_id else None
    branch = os.environ['MAIN_BRANCH'] if routed else api(f'repos/{OFFICIAL}')['default_branch']
    probe = os.environ.get('STABLE_PROBE','')
    if probe:
        from scripts.upstream.resolve import choose_stable
        if (run_id or os.environ.get('RELEASE_MODE') != 'dry-run'
                or os.environ.get('GITHUB_REF') != 'refs/heads/main'
                or os.environ.get('GITHUB_ACTOR') != 'github-actions[bot]'):
            raise ValueError('Only the main router can request a Stable compatibility probe')
        release = choose_stable(probe)
        sha = release['upstream_sha']
        if sha != os.environ.get('UPSTREAM_EXPECTED_SHA'):
            raise ValueError('Stable probe tag moved')
        origin = dict(source_kind='stable-probe', probe_tag=probe,
                      upstream_commit_url=f'https://github.com/{OFFICIAL}/commit/{sha}')
    elif run_id:
        if not re.fullmatch(r'[1-9][0-9]*', str(run_id)):
            raise ValueError('Invalid official run ID')
        run = api(f'repos/{OFFICIAL}/actions/runs/{run_id}')
        if str(run.get('id')) != str(run_id) or not trusted_official_run(run, branch):
            raise ValueError('Untrusted or incomplete official Nightly run')
        admission = official_admission(run)
        if not admission:
            raise ValueError('Official Nightly failure is not admitted')
        sha = run['head_sha']
        origin = dict(official_run_id=str(run['id']), official_run_url=run['html_url'], **admission)
    else:
        if branch not in ('main', 'master'):
            raise ValueError('Unexpected official default branch')
        sha = routed or api(f'repos/{OFFICIAL}/commits/{branch}')['sha']
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{40}', sha):
            raise ValueError('Invalid official default branch HEAD')
        origin = dict(source_kind='upstream-head', upstream_branch=branch,
                      upstream_commit_url=f'https://github.com/{OFFICIAL}/commit/{sha}')
    cargo = api(f'repos/{OFFICIAL}/contents/Cargo.toml?ref={sha}')
    version = tomllib.loads(base64.b64decode(cargo['content']).decode())['package']['version']
    if probe and version != release['version']:
        raise ValueError('Stable tag and Cargo version disagree')
    try:
        selection = profile_for_version(version, channel='nightly', source_sha=sha)
    except ValueError as error:
        # Match Stable's distinction between historical mappings and new-build
        # admission: an archived profile is valid history, not buildable input.
        # Only discovery-only callers may skip it. Pinned runs must fail closed.
        if run_id or not allow_retired_skip or not str(error).startswith('Retired Patchset '):
            raise
        return dict(channel='nightly', upstream_repository=OFFICIAL,
                    upstream_sha=sha, upstream_ref=sha, upstream_tag='',
                    upstream_version=version, **origin, dedup_state='RETIRED_PROFILE',
                    skip_reason=str(error), build_needed=False)
    return dict(channel='nightly', upstream_repository=OFFICIAL, upstream_sha=sha,
                upstream_ref=sha, upstream_tag='', upstream_version=version,
                patchset=selection['selected'], **selection,
                **origin,
                common_patch_hash=patch_hash('common', selection['selected']),
                sos_patch_hash=patch_hash('sos', selection['selected']))


def head_context(data):
    sha = data.get('upstream_sha', '')
    probe = data.get('source_kind') == 'stable-probe'
    if probe and (data.get('probe_tag') not in (data['upstream_version'],'v'+data['upstream_version'])
                  or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',data['upstream_version'])):
        raise ValueError('Invalid probe tag')
    if ((not probe and (data.get('source_kind') != 'upstream-head' or data.get('upstream_branch') not in ('main','master')))
            or data.get('upstream_repository') != OFFICIAL or data.get('upstream_ref') != sha
            or not re.fullmatch('[0-9a-f]{40}', sha) or data.get('upstream_tag') != ''
            or data.get('upstream_commit_url') != f'https://github.com/{OFFICIAL}/commit/{sha}'
            or any(k in data for k in ('official_run_id','official_run_url','official_admission'))):
        raise ValueError('Invalid default branch commit provenance')
    return {k:data[k] for k in ('source_kind','probe_tag' if probe else 'upstream_branch','upstream_commit_url')}


def require_nightly_build_profile(data, *, allow_dry_run=False):
    """Re-evaluate the canonical Profile at every Nightly build/release entrypoint.

    Compatibility-only selections normally remain read-only CI. The pinned
    main dry-run exception is independently bound to the dispatch event;
    it never authorizes signing, automatic routing, or Draft creation.
    Do not trust a discovery artifact flag to grant build admission.
    """
    sha = data.get('upstream_sha', '')
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise ValueError('Nightly build requires an exact official source SHA')
    selection = profile_for_version(data['upstream_version'], channel='nightly', source_sha=sha)
    if data.get('patchset') != selection['selected']:
        raise ValueError('Nightly patchset differs from selected Patch Profile')
    if data.get('source_kind') == 'stable-probe' and not allow_dry_run:
        raise ValueError('Stable probe cannot authorize a Nightly draft')
    if data.get('source_kind') in ('upstream-head','stable-probe'):
        head_context(data)
    elif selection['compatibility_test_only']:
        from scripts.build import nightly_admission
        if not (allow_dry_run and sha==nightly_admission.SOURCE and
                selection['source_match'] and nightly_admission.enabled()):
            raise ValueError('Compatibility-test-only Patch Profile cannot enter a Nightly build or Draft')
        official=nightly_admission.require_context(sha)
        if data.get('official_run_id') is not None and str(data['official_run_id'])!=official:
            raise ValueError('Nightly dry-run official run identity mismatch')
    for key in ('profile', 'fallback', 'source_match', 'compatibility_test_only', 'stable_allowed'):
        if key in data and data[key] != selection[key]:
            raise ValueError('Nightly discovery Patch Profile policy mismatch: ' + key)
    return selection


def nightly_identity(data, release_mode=None, wayland='true', signing='false'):
    """Dedup across build modes and options using source+both patch families."""
    return lite_identity(data['upstream_sha'], data['common_patch_hash'], data['sos_patch_hash'])


def display_label(data):
    """User-facing abbreviations of the already-defined Lite build identity."""
    version = data['upstream_version']
    patchset = data['patchset']
    if not isinstance(version, str) or not re.fullmatch(NIGHTLY_VERSION, version):
        raise ValueError('Invalid Nightly display version')
    if not isinstance(patchset, str) or not re.fullmatch(r'v[1-9][0-9]*', patchset):
        raise ValueError('Invalid Nightly display patchset')
    combined = patchset_sha256(data['common_patch_hash'], data['sos_patch_hash'])
    build = nightly_identity(data)
    return (f"{version} / upstream={data['upstream_sha'][:8]} / "
            f"patchset={patchset}@{combined[:8]} / build={build[:8]}")


def verify_display_label(data, supplied):
    """Fail closed if the Router's advertised version/source drifted."""
    if supplied and supplied != display_label(data):
        raise ValueError('Nightly display label disagrees with resolved build identity')


def require_router_source_authority(run_id):
    """Only accept caller-pinned upstream identities from the Actions router.

    A human workflow_dispatch may still request the latest admitted source,
    but must not be able to choose an older official run and refresh the
    shared Nightly draft with it. The router dispatches with GITHUB_TOKEN,
    whose workflow_dispatch actor is github-actions[bot].
    """
    if not run_id:
        return
    from scripts.build import nightly_admission
    if nightly_admission.enabled() and str(run_id)==nightly_admission.require_context(nightly_admission.SOURCE):
        return  # Exact, pinned main dry-run; never permission to refresh a Draft.
    if (os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or os.environ.get('GITHUB_ACTOR') != 'github-actions[bot]'):
        raise ValueError(
            'Router-pinned Nightly source is restricted to the GitHub Actions router'
        )


def is_dry_run(row):
    """Exclude historical test-only Nightly batches, including active ones."""
    title = row.get('display_title', '')
    new = DISPLAY_RUN_TITLE.fullmatch(title)
    if new:
        return new.group('mode') == 'dry-run'
    parts = title.split(' / ')
    return (len(parts) >= 4 and parts[0].startswith('Nightly ')
            and parts[2] == 'dry-run' and parts[3] in (
                'wayland=true', 'wayland=false', 'wayland=auto', 'android-signing=true', 'android-signing=false'))


def route_state(rows, identity, release_mode='draft', wayland='true', current_run_id='', signing='false', upstream_sha=''):
    """An active same-source production batch blocks duplicates; dry-run does not."""
    relevant = [r for r in rows if not is_dry_run(r)
                and r.get('event') == 'workflow_dispatch'
                and r.get('head_branch') == 'main'
                and str(r.get('id')) != str(current_run_id)]
    unresolved = [r for r in relevant if r.get('_nightly_identity_unresolved')
                  and (r.get('_upstream_sha') == upstream_sha
                       or not r.get('_upstream_sha'))]
    if any(r.get('status') != 'completed' for r in unresolved):
        return 'ACTIVE'
    if unresolved:
        return 'UNKNOWN'
    matched = [r for r in relevant if r.get('_nightly_identity') == identity
               and (not upstream_sha or r.get('_upstream_sha') in ('', upstream_sha))]
    if any(r.get('status') != 'completed' for r in matched):
        return 'ACTIVE'
    if any(r.get('conclusion') == 'success' for r in matched):
        return 'SUCCESS'
    return 'EXHAUSTED' if len(matched) >= 3 else 'RETRY'

def prior_history(rows, current_run_id=''):
    """Return only runs older than this run, excluding later queued dispatches."""
    if not current_run_id:
        return rows
    current = next((r for r in rows if str(r.get('id')) == str(current_run_id)), None)
    if current is None:
        raise ValueError('Current Nightly run is missing from workflow history; refusing unsafe deduplication')
    try:
        current_number = int(current['run_number'])
    except (KeyError, TypeError, ValueError):
        raise ValueError('Current Nightly run has no valid run number; refusing unsafe deduplication')
    prior = []
    for row in rows:
        if str(row.get('id')) == str(current_run_id):
            continue
        try:
            if int(row['run_number']) < current_number:
                prior.append(row)
        except (KeyError, TypeError, ValueError):
            continue
    return prior


def source_sha_from_run(row):
    """Recover source identity for historical titles while migrating to SHA-based names."""
    title = row.get('display_title', '')
    match = re.fullmatch(r'Nightly ([0-9a-f]{40}) / [0-9a-f]{40} / (?:dry-run|draft|release)(?: / wayland=(?:true|false|auto))?(?: / android-signing=(?:true|false))?', title)
    if match:
        return match.group(1)
    match = re.fullmatch(r'Nightly ([1-9][0-9]*) / [0-9a-f]{40} / (?:dry-run|draft|release)(?: / wayland=(?:true|false|auto))?(?: / android-signing=(?:true|false))?', title)
    if match:
        try:
            return discover(match.group(1))['upstream_sha']
        except (ValueError, KeyError, urllib.error.HTTPError) as error:
            print(f"Nightly dedup: cannot recover historical official run {match.group(1)}: {error}")
            return ''
    # Legacy latest and short-display titles need a full SHA from the immutable
    # same-run artifact, not from any eight-character title abbreviation.
    if (title.startswith('Nightly latest / ') or DISPLAY_RUN_TITLE.fullmatch(title)) and row.get('id'):
        data=discovery_from_run(row)
        if data:return data['upstream_sha']
    return ''


def discovery_from_run(row):
    """Read the run's immutable discovery artifact, which records selected patch hashes."""
    if not row.get('id'):
        return None
    with tempfile.TemporaryDirectory(prefix='nightly-dedup-') as temp:
        from scripts.release.artifacts import download
        try:
            download(repository(),row['id'],f'nightly-discovery-{row["id"]}',Path(temp))
        except (ValueError,KeyError,subprocess.CalledProcessError,subprocess.TimeoutExpired):
            return None
        candidates = list(Path(temp).rglob('nightly-discovery.json'))
        if len(candidates) != 1:
            return None
        try:
            data = json.loads(candidates[0].read_text())
        except (OSError, json.JSONDecodeError):
            return None
        required = ('upstream_sha', 'patchset', 'common_patch_hash', 'sos_patch_hash')
        if (not re.fullmatch(r'[0-9a-f]{40}', str(data.get('upstream_sha', '')))
                or not re.fullmatch(r'v[1-9][0-9]*', str(data.get('patchset', '')))
                or any(not re.fullmatch(r'[0-9a-f]{64}', str(data.get(key, ''))) for key in required[2:])):
            return None
        return data


def annotate_history(rows, upstream_sha=None):
    for row in rows:
        if is_dry_run(row):
            # No discovery download, uncertainty marker or retry accounting.
            continue
        row['_upstream_sha'] = source_sha_from_run(row)
        title = row.get('display_title', '')
        new = DISPLAY_RUN_TITLE.fullmatch(title)
        if (upstream_sha and row['_upstream_sha'] != upstream_sha
                and not title.startswith('Nightly latest /') and not new):
            continue
        legacy = re.fullmatch(r'Nightly (?:[0-9a-f]{40}|[1-9][0-9]*|latest) / [0-9a-f]{40} / (dry-run|draft|release)(?: / wayland=(true|false|auto))?(?: / android-signing=(true|false))?', title)
        if not legacy and not new:
            continue
        data = discovery_from_run(row)
        if data and data.get('dedup_state') in ('ACTIVE', 'SUCCESS', 'COOLDOWN', 'WAIT_FOR_CHANGE', 'DISPLAY_MISMATCH', 'PROFILE_REJECTED'):
            row['_nightly_identity_skipped'] = True
            continue
        if (not data or (row['_upstream_sha'] and data['upstream_sha'] != row['_upstream_sha'])
                or (upstream_sha and data and data['upstream_sha'] != upstream_sha)):
            row['_nightly_identity_unresolved'] = True
            continue
        if new:
            try:
                if new.group('label') != display_label(data):
                    row['_nightly_identity_unresolved'] = True
                    continue
            except (KeyError, TypeError, ValueError):
                row['_nightly_identity_unresolved'] = True
                continue
        mode = new.group('mode') if new else legacy.group(1)
        wayland = new.group('wayland') if new else legacy.group(2)
        signing = new.group('signing') if new else (legacy.group(3) or 'false')
        row['_nightly_identity'] = nightly_identity(data, mode, wayland, signing)
    return rows


def retry_decision(rows, data, force_retry):
    # Only failed HEAD builds consume the current coordinator revision's budget.
    # Active, successful, cancelled and uncertain outcomes keep their protection.
    revision = os.environ.get('GITHUB_SHA', '')
    live = data.get('source_kind') == 'upstream-head' and re.fullmatch('[0-9a-f]{40}', revision)
    if live:
        rows = [r for r in rows if not (
            r.get('status') == 'completed' and r.get('conclusion') in RETRYABLE
            and re.fullmatch('[0-9a-f]{40}', str(r.get('head_sha', '')))
            and r['head_sha'] != revision)]
    state = decide(rows, force_retry=force_retry)
    if (live and state == 'REVIEW' and len(rows) >= MAX_ATTEMPTS
            and all(r.get('conclusion') in RETRYABLE for r in rows)):
        state = 'WAIT_FOR_CHANGE'
    if live:
        message = f'Nightly {state} · upstream {data["upstream_sha"][:12]} · main {revision[:12]}'
        if state == 'WAIT_FOR_CHANGE':
            message += f' · {MAX_ATTEMPTS} failed builds. Waiting for a source, patch or main update.'
        print(message)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
                print('### ' + message, file=out)
    return state


def route(data):
    repo = repository()
    if (os.environ.get('GITHUB_REF') != 'refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME') not in ('schedule', 'workflow_dispatch')):
        raise ValueError('Nightly router requires trusted main context')
    require_nightly_build_profile(data)
    generation = build_generation(data)
    force_retry = requested_force_retry()
    rows = []
    for page in range(1, 11):
        batch = api(f'repos/{repo}/actions/workflows/nightly.yml/runs?event=workflow_dispatch&branch=main&per_page=100&page={page}')['workflow_runs']
        rows += batch
        if len(batch) < 100:
            break
    else:
        raise ValueError('Route history exhausted; refusing unsafe deduplication')
    signing = os.environ.get('ANDROID_PRODUCTION_SIGNING_ENABLED', 'false').lower()
    if signing not in ('true', 'false'):
        raise ValueError('Invalid Android signing toggle')
    separate = generation == 'LEGACY'
    identity_data = dict(data, wayland_policy_sha256=wayland_policy_hash(separate))
    identity = nightly_identity(identity_data, 'draft', str(separate).lower(), signing)
    annotate_history(rows, data['upstream_sha'])
    state = route_state(rows, identity, signing=signing, upstream_sha=data['upstream_sha'])
    if state == 'ACTIVE':
        print('Nightly route: ACTIVE (including unresolved pending discovery); skip.')
        return
    if state == 'UNKNOWN':
        raise ValueError('Unresolved Nightly build identity; manual review required')
    matching = [r for r in rows if not is_dry_run(r)
                and r.get('_nightly_identity') == identity
                and r.get('event') == 'workflow_dispatch'
                and r.get('head_branch') == 'main']
    state = retry_decision(matching, data, force_retry)
    print('Nightly route: ' + state + (' (manual force_retry)' if force_retry else ''))
    if state == 'REVIEW':
        raise ValueError('Nightly retry requires manual review (cancelled, unknown, or exhausted)')
    if state == 'RETRY':
        upstream_sha = str(data.get('upstream_sha', '')).strip()
        if not re.fullmatch(r'[0-9a-f]{40}', upstream_sha):
            raise ValueError('Router requires a full immutable upstream SHA')
        subprocess.run(['gh', 'workflow', 'run', 'nightly.yml', '--repo', repo, '--ref', 'main',
                        '-f', 'release_mode=draft',
                        '-f', f'force_retry={str(force_retry).lower()}',
                        '-f', f'display_label={display_label(data)}',
                        '-f', f'expected_sha={upstream_sha}'], check=True)


def skip_duplicate_dispatch(state, mode):
    """Deduplicate Draft builds; publication mode is rejected at admission."""
    if mode not in ('dry-run', 'draft'):
        raise ValueError('Invalid Nightly release mode for deduplication')
    if mode == 'dry-run':
        return False  # Dry runs never enter Lite admission.
    if state not in ('ACTIVE', 'SUCCESS', 'COOLDOWN', 'RETRY', 'WAIT_FOR_CHANGE'):
        raise ValueError('Unreviewed Nightly dedup state')
    return state in ('ACTIVE', 'COOLDOWN', 'SUCCESS', 'WAIT_FOR_CHANGE')


def dedup():
    """Skip duplicate manual dispatches before preparation/build/signing begins."""
    repository()
    if (os.environ.get('GITHUB_REF') not in ('refs/heads/main', 'refs/heads/development')
            or os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'):
        raise ValueError('Nightly dedup requires a trusted branch workflow_dispatch context')
    current = os.environ.get('GITHUB_RUN_ID', '')
    mode = os.environ.get('RELEASE_MODE', 'draft')
    wayland = os.environ.get('INCLUDE_WAYLAND', 'true').lower()
    signing = os.environ.get('ANDROID_PRODUCTION_SIGNING_ENABLED', 'false').lower()
    if mode not in ('dry-run', 'draft') or wayland not in ('true', 'false') or signing not in ('true', 'false'):
        raise ValueError('Invalid Nightly dedup configuration')
    resolved = dict(upstream_version=os.environ['UPSTREAM_VERSION'],
                    upstream_sha=os.environ.get('UPSTREAM_EXPECTED_SHA', ''), patchset=os.environ['PATCHSET'])
    if os.environ.get('NIGHTLY_SOURCE_KIND') in ('upstream-head','stable-probe'):
        locked = json.loads(Path('.work/nightly-discovery.json').read_text())
        head_context(locked)
        if any(locked.get(k) != v for k,v in resolved.items()):
            raise ValueError('Nightly source lock drift')
        resolved = locked
    require_nightly_build_profile(resolved, allow_dry_run=mode=='dry-run')
    generation = build_generation(resolved)
    if generation == 'UNIFIED' and wayland != 'false':
        raise ValueError('Unified Wayland source cannot schedule a separate lane')
    force_retry = requested_force_retry()
    if force_retry and mode == 'dry-run':
        raise ValueError('force_retry is not valid for dry-run')
    if os.environ['GITHUB_REF'] == 'refs/heads/development' and mode != 'dry-run':
        raise ValueError('Development Nightly runs are dry-run only')
    if mode == 'dry-run':
        # No build-history query on any branch. A successful dry-run also has
        # no effect on later Draft/Release scheduling or their retry budget.
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
                output.write('skip=false\nstate=RETRY\n')
        print('Nightly dry-run: no Lite history lookup or duplicate suppression')
        return
    rows = []
    for page in range(1, 11):
        batch = api(f'repos/{repository()}/actions/workflows/nightly.yml/runs?event=workflow_dispatch&branch=main&per_page=100&page={page}')['workflow_runs']
        rows += batch
        if len(batch) < 100:
            break
    else:
        raise ValueError('Nightly history exhausted; refusing unsafe deduplication')
    rows = prior_history(rows, current)
    identity_data = dict(upstream_sha=os.environ['UPSTREAM_EXPECTED_SHA'],
                         patchset=os.environ['PATCHSET'],
                         common_patch_hash=patch_hash('common', os.environ['PATCHSET']),
                         sos_patch_hash=patch_hash('sos', os.environ['PATCHSET']),
                         wayland_policy_sha256=wayland_policy_hash(wayland == 'true'))
    identity = nightly_identity(identity_data, mode, wayland, signing)
    annotate_history(rows, identity_data['upstream_sha'])
    state = route_state(rows, identity, mode, wayland, current, signing, identity_data['upstream_sha'])
    print('Nightly dedup: ' + state)
    if state == 'UNKNOWN':
        raise ValueError('A matching Nightly run has no discovery artifact; inspect it before retrying')
    if state != 'ACTIVE':
        matching = [r for r in rows if not is_dry_run(r)
                    and r.get('_nightly_identity') == identity
                    and r.get('event') == 'workflow_dispatch'
                    and r.get('head_branch') == 'main']
        state = retry_decision(matching, resolved, force_retry)
    if state == 'REVIEW':
        raise ValueError('Nightly retry requires manual review')
    skip = skip_duplicate_dispatch(state, mode)
    if state == 'SUCCESS' and mode == 'release':
        print('Nightly manual release: prior build succeeded; proceed through full release gates')
    if skip:
        # This dispatch did not build. Preserve provenance but never count it
        # as an attempted build or as a successful completed build.
        discovery_path = Path('.work/nightly-discovery.json')
        if discovery_path.is_file():
            discovery = json.loads(discovery_path.read_text())
            discovery['dedup_state'] = state
            discovery_path.write_text(json.dumps(discovery, indent=2) + '\n')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('skip=' + str(skip).lower() + '\n')
            output.write('state=' + state + '\n')


def wayland_generation(upstream_sha):
    """Classify the immutable official Git history, not version or SHA ordering."""
    from scripts.platform.unified_drm import SOURCE
    if not isinstance(upstream_sha, str) or not re.fullmatch(r'[0-9a-f]{40}', upstream_sha):
        raise ValueError('Exact source required for Wayland routing')
    if upstream_sha == SOURCE:
        return 'UNIFIED'
    # GitHub Compare is anchored to the official repository and two full SHAs.
    # Reject divergent history, inconsistent responses and API failures.
    evidence = api(f'repos/{OFFICIAL}/compare/{SOURCE}...{upstream_sha}?per_page=1')
    if not isinstance(evidence, dict):
        raise ValueError('Unknown Wayland ancestry')
    base = evidence.get('base_commit')
    merge = evidence.get('merge_base_commit')
    ahead, behind = evidence.get('ahead_by'), evidence.get('behind_by')
    if (not isinstance(base, dict) or base.get('sha') != SOURCE
            or not isinstance(merge, dict) or type(ahead) is not int
            or type(behind) is not int or ahead < 0 or behind < 0):
        raise ValueError('Invalid Wayland ancestry evidence')
    if evidence.get('status') == 'ahead' and ahead > 0 and behind == 0 and merge.get('sha') == SOURCE:
        return 'UNIFIED'
    if evidence.get('status') == 'behind' and behind > 0 and ahead == 0 and merge.get('sha') == upstream_sha:
        return 'LEGACY'
    raise ValueError('Divergent or unknown Wayland ancestry; review required')


def separate_wayland(upstream_sha, requested):
    if type(requested) is not bool:
        raise ValueError('Invalid separate Wayland option')
    return wayland_generation(upstream_sha) == 'LEGACY' and requested


def require_reviewed_wayland_generation(upstream_sha):
    """Scheduling classification must not approve a new production DRM recipe."""
    from scripts.platform.unified_drm import enabled
    generation = wayland_generation(upstream_sha)
    if generation == 'UNIFIED' and not enabled(upstream_sha):
        raise ValueError('Unified Wayland source requires exact-source DRM recipe review; no legacy fallback')
    return generation


def build_generation(data):
    if data.get('source_kind') in ('upstream-head','stable-probe'):
        head_context(data)
        return 'UNIFIED'
    return require_reviewed_wayland_generation(data['upstream_sha'])


def save(data):
    if os.environ.get('NIGHTLY_PATCH_SHA'):
        if data['patchset'] != 'v4':
            raise ValueError('Unmapped development patchset')
        data['patch_source_sha'] = os.environ['NIGHTLY_PATCH_SHA']
    Path('.work').mkdir(exist_ok=True)
    generation = build_generation(data) if data.get('source_kind') in ('upstream-head','stable-probe') else wayland_generation(data['upstream_sha'])
    data['wayland_generation'] = generation
    data['separate_wayland'] = generation == 'LEGACY'
    data['wayland_policy_sha256'] = wayland_policy_hash(data['separate_wayland'])
    write_discovery(data)


def write_discovery(data):
    Path('.work').mkdir(exist_ok=True)
    Path('.work/nightly-discovery.json').write_text(json.dumps(data, indent=2) + '\n')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
            for k, v in data.items():
                if isinstance(v, bool):
                    v = str(v).lower()
                elif not isinstance(v, str):
                    raise ValueError('Invalid Nightly output field: ' + k)
                if '\n' in v or '\r' in v:
                    raise ValueError('Unsafe Nightly output')
                f.write(k + '=' + v + '\n')
    print(json.dumps(data, indent=2))


def wayland_policy_hash(enabled):
    if not enabled:
        return ''
    from scripts.platform.wayland import POLICY
    return hashlib.sha256(POLICY.read_bytes()).hexdigest()


def preflight(tree):
    from scripts.platform.platform_adapter import check
    from scripts.release.qualification import plan
    actual = subprocess.check_output(['git', '-C', str(tree), 'rev-parse', 'HEAD'], text=True).strip()
    if actual != os.environ['UPSTREAM_EXPECTED_SHA']:
        raise ValueError('Nightly platform preflight source SHA mismatch')
    from scripts.build import nightly_admission
    exact_dry_run = actual==nightly_admission.SOURCE and nightly_admission.enabled()
    checked = set()
    errors = []
    for target in plan('nightly')['selected']:
        pair = (target['platform'], target['arch'])
        if pair in checked or (pair[0]=='windows' and not exact_dry_run):
            continue  # Historical recipes keep their existing common Windows gate.
        # The pinned candidate must review all nine architecture recipes
        # before fetching Bridge/native dependencies.
        checked.add(pair)
        try:
            profile, _ = check(tree, *pair)
            if exact_dry_run and pair==('windows','aarch64'):
                from scripts.build import windows_arm64
                windows_arm64.check(tree)
            if profile['runner'] != target['runner']:
                raise ValueError('Canonical native runner mismatch')
            print('Nightly platform preflight: ' + '/'.join(pair) + ' PASS')
        except ValueError as error:
            errors.append('/'.join(pair) + ': ' + str(error))
    if errors:
        raise ValueError('Nightly platform review required before native dependencies: ' + '; '.join(errors))


def aggregate(root, discovery):
    from scripts.release.qualification import aggregate as qualify
    data = json.loads(discovery.read_text())
    required = dict(channel='nightly', upstream_sha=os.environ['UPSTREAM_EXPECTED_SHA'],
                    upstream_version=os.environ['UPSTREAM_VERSION'], patchset=os.environ['PATCHSET'],
                    upstream_repository=OFFICIAL)
    if data.get('patch_source_sha') != os.environ.get('NIGHTLY_PATCH_SHA'):
        raise ValueError('Nightly patch snapshot mismatch')
    if any(data.get(k) != v for k, v in required.items()):
        raise ValueError('Nightly discovery identity mismatch')
    mode = os.environ.get('RELEASE_MODE', 'dry-run')
    plan_mode = bool(os.environ.get('MAIN_ROUTE_PLAN'))
    if plan_mode:
        from scripts.release.main_route_handoff import consume, worker_discovery
        handoff = consume(os.environ, Path('.work/main-route-aggregate-input'))
        if data != worker_discovery(handoff):
            raise ValueError('Nightly discovery differs from verified Main Route plan')
        generation = data['wayland_generation']
        if os.environ.get('INCLUDE_WAYLAND') != str(data['separate_wayland']).lower():
            raise ValueError('Nightly Wayland worker selection differs from plan')
    else:
        if data.get('source_kind') == 'main-route-plan':
            raise ValueError('Main Route discovery requires explicit plan input')
        require_nightly_build_profile(data,allow_dry_run=mode=='dry-run')
        generation = build_generation(data)
    if generation == 'UNIFIED' and (data.get('wayland_generation') != generation
            or data.get('separate_wayland') is not False
            or os.environ.get('INCLUDE_WAYLAND') != 'false'
            or data.get('wayland_policy_sha256') != ''):
        raise ValueError('Unified Linux source cannot aggregate separate Wayland assets')
    mode = os.environ.get('RELEASE_MODE', 'dry-run')
    if mode not in ('dry-run', 'draft'):
        raise ValueError('Unsupported Nightly release mode')
    signing_required = os.environ.get('ANDROID_PRODUCTION_SIGNING_ENABLED', 'false').lower() == 'true'
    os.environ['REQUIRE_ANDROID_PRODUCTION_SIGNING'] = 'true' if signing_required and mode == 'draft' else 'false'
    infos = []
    for p in root.rglob('build-info.json'):
        info = json.loads(p.read_text())
        infos.append(info)
        expected = dict(required, custom_repository_sha=os.environ['GITHUB_SHA'],
                        common_patch_hash=patch_hash('common', data['patchset']))
        expected.pop('upstream_repository')
        for k, v in expected.items():
            if info.get(k) != v:
                raise ValueError('Nightly artifact identity mismatch: ' + k)
        if str(info['build_run']) != os.environ['GITHUB_RUN_ID']:
            raise ValueError('Nightly artifacts must be from this exact run')
        if info.get('upstream_tag'):
            raise ValueError('Nightly must not claim a Stable tag')
        if plan_mode:
            manifest = json.loads((p.parent/'source-manifest.json').read_text())
            expected_sos = data['sos_patch_hash'] if info.get('variant') == 'sos' else None
            if (manifest.get('build_adapter_signature') != data['build_signature']
                    or manifest.get('common_patch_hash') != data['common_patch_hash']
                    or manifest.get('sos_patch_hash') != expected_sos
                    or manifest.get('custom_repository_sha') != data['custom_repository_sha']
                    or str(manifest.get('prepare_workflow_run')) != os.environ['GITHUB_RUN_ID']):
                raise ValueError('Prepared source manifest differs from Main Route plan')
        from scripts.build import nightly_admission
        if data['upstream_sha']==nightly_admission.SOURCE:
            nightly_admission.validate_manifest(json.loads((p.parent/'source-manifest.json').read_text()),info)
    android = [i for i in infos if i.get('platform') == 'android']
    signed = len(android) == 3 and all(i.get('signed_status') == 'PRODUCTION SIGNED / IDENTITY VERIFIED' and i.get('signing_identity_verified') is True and {2, 3}.issubset(set(i.get('signing_schemes', []))) for i in android)
    if mode == 'draft' and signing_required and not signed:
        raise ValueError('Nightly draft/release requires all three production-signed Android targets with v2 and v3')
    if plan_mode:
        context = {k: data[k] for k in ('source_kind', 'plan_id', 'main_route_run_id',
                                        'main_route_run_attempt', 'build_signature')}
        report = qualify(root, 'nightly', False, release_context=context, report_only=True)
        if report['result'] != 'PASS':
            raise ValueError('Complete Nightly plan matrix required')
        report.update(publication_authorized=False, draft_authorized=False,
                      android_production_signing=False, release_eligible=False)
        (ROOT / '.work/qualification-aggregate/nightly.json').write_text(json.dumps(report, indent=2) + '\n')
        return report
    if data.get('source_kind') == 'stable-probe':
        report = qualify(root,'nightly',False,release_context=head_context(data),report_only=True)
        if report['result'] != 'PASS':
            raise ValueError('Stable probe requires all Nightly targets')
        report.update(publication_authorized=False, draft_authorized=False, release_eligible=False)
        (ROOT / '.work/qualification-aggregate/nightly.json').write_text(json.dumps(report,indent=2)+'\n')
        return report
    provenance = (head_context(data) if data.get('source_kind') == 'upstream-head' else
                  dict(official_run_id=data['official_run_id'], official_run_url=data['official_run_url']))
    report = qualify(root, 'nightly', False, release_context=provenance)
    if report['result'] != 'PASS':
        raise ValueError('Complete Nightly matrix required')
    report.update(**provenance,
                  publication_authorized=False, draft_authorized=mode == 'draft', android_production_signing=signed)
    (ROOT / '.work/qualification-aggregate/nightly.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def require_draft_context():
    repo = repository()
    expected = {'GITHUB_REPOSITORY': repo, 'GITHUB_REF': 'refs/heads/main',
                'GITHUB_EVENT_NAME': 'workflow_dispatch',
                'GITHUB_WORKFLOW_REF': repo + '/.github/workflows/nightly.yml@refs/heads/main'}
    if any(os.environ.get(k) != v for k, v in expected.items()) or os.environ.get('RELEASE_MODE') != 'draft':
        raise ValueError('Nightly release writes require the protected main workflow and qualified mode')


def upstream_nightly_release():
    """Return the official Nightly title and visible release notes verbatim."""
    release = api(f'repos/{OFFICIAL}/releases/tags/nightly')
    name = release.get('name') or 'nightly'
    body = release.get('body') or ''
    if not body.strip():
        raise ValueError('Official upstream Nightly release description is unavailable')
    return name, body.rstrip()


def cleanup_superseded_nightly_releases(current_release_id, release_name):
    raise ValueError('Nightly public release cleanup is disabled; private Drafts only')


def delete_refresh_draft(existing):
    """Delete only the unchanged workflow-owned private Draft selected for refresh."""
    from scripts.release.github import gh
    require_draft_context()
    if (existing.get('draft') is not True or existing.get('prerelease') is not True
            or existing.get('immutable') is True
            or not re.fullmatch(r'[1-9][0-9]*',str(existing.get('id','')))):
        raise ValueError('Refusing to delete a non-owned, published or immutable Nightly release')
    path=f'repos/{repository()}/releases/{existing["id"]}'
    fresh=api(path,missing=True)
    fields=('id','draft','prerelease','immutable','tag_name','target_commitish','updated_at')
    if not fresh or any(fresh.get(key)!=existing.get(key) for key in fields):
        raise ValueError('Nightly Draft changed before deletion; refusing to delete')
    from scripts.release.attestation import read_release
    read_release(fresh,'nightly',tag='nightly',enforce_current_signing=False)
    gh('api','--method','DELETE',path)
    if api(path,missing=True) is not None:
        raise ValueError('Old Nightly Draft still exists; refusing duplicate creation')
    print('Deleted prior private Nightly Draft: '+str(existing['id']))


def draft(root, discovery):
    from scripts.release.github import request, gh
    from scripts.release.production import scan_job_log
    require_draft_context()
    release_mode = os.environ['RELEASE_MODE']
    signing_required = os.environ.get('REQUIRE_ANDROID_PRODUCTION_SIGNING', 'false').lower() == 'true'
    report = aggregate(root, discovery)  # Revalidate downloaded binaries and signatures in write job.
    if report['result'] != 'PASS' or (signing_required and not report['android_production_signing']):
        raise ValueError('Incomplete signed Nightly aggregate')
    data = json.loads(discovery.read_text())
    repo = repository()
    if data.get('source_kind') == 'upstream-head':
        head_context(data)
        release_name = 'nightly'
        upstream_notes = f"Upstream [{data['upstream_branch']} @ {data['upstream_sha']}]({data['upstream_commit_url']})"
    else:
        release_name, upstream_notes = upstream_nightly_release()
        if not re.fullmatch(r'[1-9][0-9]*', str(data['official_run_id'])):
            raise ValueError('Invalid official run identity')
    identity_data = dict(upstream_repository=OFFICIAL, upstream_sha=data['upstream_sha'],
                         patchset=data['patchset'],
                         common_patch_hash=patch_hash('common', data['patchset']),
                         sos_patch_hash=patch_hash('sos', data['patchset']),
                         wayland_included=os.environ.get('INCLUDE_WAYLAND', 'true').lower() == 'true',
                         wayland_policy_sha256=report.get('wayland', {}).get('policy_sha256', ''),
                         release_mode=release_mode,
                         signing='true' if signing_required else 'false')
    identity_source = dict(upstream_sha=identity_data['upstream_sha'],
                           patchset=identity_data['patchset'],
                           common_patch_hash=identity_data['common_patch_hash'],
                           sos_patch_hash=identity_data['sos_patch_hash'],
                           wayland_policy_sha256=identity_data['wayland_policy_sha256'])
    identity = nightly_identity(identity_source,
                                wayland=str(identity_data['wayland_included']).lower(),
                                signing=identity_data['signing'])
    tag = 'nightly'
    jobs_path = f'repos/{repo}/actions/runs/{os.environ["GITHUB_RUN_ID"]}/jobs?per_page=100'
    for attempt in range(5):
        try:
            jobs = api(jobs_path)['jobs']
            break
        except urllib.error.HTTPError as error:
            if error.code not in (408, 429, 500, 502, 503, 504) or attempt == 4:
                raise
            delay = min(2 ** attempt, 16)
            print(f'GitHub Actions jobs API returned HTTP {error.code}; retrying in {delay}s')
            time.sleep(delay)
    for job in jobs:
        if job['status'] == 'completed' and job['conclusion'] == 'success':
            scan_job_log(job['id'], repo)
    from scripts.release.attestation import attach
    attach(ASSETS, 'nightly')
    files = sorted(p for p in ASSETS.iterdir() if p.is_file())
    expected = {p.name: {'size': p.stat().st_size, 'digest': 'sha256:' + hashlib.sha256(p.read_bytes()).hexdigest()} for p in files}
    # Release note content is reviewed alongside the Common/SOS patch hashes;
    # it is never a Coordinator Lite deduplication input.
    from scripts.upstream.patchset_version import current as current_patchset, SCHEMA as VERSION_SEMANTICS
    from scripts.release.content import notes as patchset_notes
    reviewed_patchset = current_patchset(data['patchset'])
    content_version = f'{data["patchset"]}.{reviewed_patchset["revision"]}'
    if reviewed_patchset['hashes'] != {
            'common': identity_data['common_patch_hash'],
            'sos': identity_data['sos_patch_hash']}:
        raise ValueError('Nightly Patchset notes differ from compiled patch content')
    notes=upstream_notes+'\n\n'+patchset_notes(data['patchset'],nightly=True)

    # Only private Drafts may be refreshed; published records are never changed.
    existing = api(f'repos/{repository()}/releases/tags/{tag}', missing=True)
    # Tag lookup may miss Draft/legacy records. Locate the workflow-owned
    # Nightly record by metadata before a guarded refresh.
    if not existing:
        matches = []
        for page in range(1, 11):
            rows = api(f'repos/{repository()}/releases?per_page=100&page={page}') or []
            matches.extend(r for r in rows
                           if r.get('prerelease') is True
                           and (r.get('tag_name')=='nightly' or r.get('name')==release_name))
            if len(rows) < 100:
                break
        else:
            raise ValueError('Too many release pages to safely locate an existing Nightly release')
        if len(matches) > 1:
            raise ValueError('Multiple workflow-owned Nightly releases exist; refusing ambiguous replacement')
        existing = matches[0] if matches else None
    if existing and existing.get('immutable') is True:
        raise ValueError('The nightly release is immutable and cannot be refreshed')
    if existing:
        from scripts.release.attestation import read_release
        read_release(existing,'nightly',tag='nightly',enforce_current_signing=False)
    if existing and existing.get('draft') is True:
        # Restore a missing canonical ref before discarding the old Release identity.
        # Creating its replacement as a private Draft does not create a Git tag.
        if not api(f'repos/{repository()}/git/ref/tags/{tag}', missing=True):
            restored_ref = request('POST', f'repos/{repository()}/git/refs',
                                   dict(ref='refs/tags/' + tag, sha=os.environ['GITHUB_SHA']))
            if restored_ref.get('object', {}).get('sha') != os.environ['GITHUB_SHA']:
                raise ValueError('Nightly tag could not be recreated at the validated custom source commit')
        # All local package/signature/checksum/log gates above have passed.
        # Keep the Git ref; deleting the Release removes its old attachments.
        delete_refresh_draft(existing)
        existing = None
    elif existing and release_mode == 'draft':
        raise ValueError('Nightly is publicly released; Draft refresh must not hide or delete it')
    if existing:
        raise ValueError('Nightly public releases are immutable inputs; publication and replacement are disabled')
    ref_path = f'repos/{repository()}/git/ref/tags/{tag}'
    ref_update_path = f'repos/{repository()}/git/refs/tags/{tag}'
    current_ref = api(ref_path, missing=True)
    if current_ref:
        if current_ref.get('object', {}).get('sha') != os.environ['GITHUB_SHA']:
            updated_ref = request('PATCH', ref_update_path, dict(sha=os.environ['GITHUB_SHA'], force=True))
            if updated_ref.get('object', {}).get('sha') != os.environ['GITHUB_SHA']:
                raise ValueError('Nightly tag did not move to the validated custom source commit')
    else:
        # A new private Draft does not create a backing Git ref on GitHub.
        # Keep one canonical moving `nightly` tag, even for the first Draft.
        created_ref = request('POST', f'repos/{repository()}/git/refs',
                              dict(ref='refs/tags/' + tag, sha=os.environ['GITHUB_SHA']))
        if created_ref.get('object', {}).get('sha') != os.environ['GITHUB_SHA']:
            raise ValueError('Nightly tag could not be created at the validated custom source commit')
    if not existing:
        created = request('POST', f'repos/{repository()}/releases',
                          dict(tag_name=tag, name=release_name,
                               target_commitish=os.environ['GITHUB_SHA'], body=notes,
                               draft=True, prerelease=True))
        if created.get('tag_name') != tag or created.get('target_commitish') != os.environ['GITHUB_SHA']:
            raise ValueError('Nightly release tag was not created at the validated custom source commit')
        release_id = created['id']
    else:
        release_id = existing['id']
    current_release = api(f'repos/{repository()}/releases/{release_id}')
    if current_release.get('tag_name') != tag or current_release.get('draft') is not True:
        raise ValueError('Nightly replacement release is not safely staged as a draft')
    gh('release', 'upload', tag, *map(str, files), '--repo', repository())
    for attempt in range(12):
        uploaded = {a['name']: {'size': a['size'], 'digest': a.get('digest')} for a in
                    (api(f'repos/{repository()}/releases/{release_id}/assets?per_page=100') or []) if a.get('state') == 'uploaded'}
        if uploaded == expected:
            break
        if attempt < 11:
            time.sleep(5)
    if uploaded != expected:
        raise ValueError('Incomplete Nightly upload/checksum verification; draft remains incomplete')
    # GitHub's Release date can follow the tag commit date even for a fresh object.
    # Record actual package verification time separately, without changing source identity.
    verified_at = datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    completed_notes = (notes
                       + f'\nLatest packages verified (UTC): `{verified_at}` · '
                       + f'[Actions run {os.environ["GITHUB_RUN_ID"]}]'
                       + f'(https://github.com/{repo}/actions/runs/{os.environ["GITHUB_RUN_ID"]})\n')
    # Publication is the final irreversible step, only after every signed asset digest matches.
    final = request('PATCH', f'repos/{repository()}/releases/{release_id}',
                    dict(tag_name=tag, target_commitish=os.environ['GITHUB_SHA'],
                         name=release_name, draft=True, prerelease=True,
                         body=completed_notes))
    if final.get('draft') is not True or final.get('prerelease') is not True:
        raise ValueError('Nightly release state mismatch')
    if final.get('tag_name') != tag:
        raise ValueError('Completed Nightly release does not use the canonical tag')
    result = dict(tag=tag, release_id=release_id, draft=True, prerelease=True,
                  workflow_run=os.environ['GITHUB_RUN_ID'], assets=expected)
    (ROOT / '.work/nightly-draft.json').write_text(json.dumps(result, indent=2) + '\n')
    print('Verified Nightly ' + release_mode + ' created: ' + tag)
    return result


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('mode', choices=['resolve', 'route', 'dedup', 'aggregate', 'preflight', 'draft'])
    p.add_argument('--root', type=Path, default=Path('.work/all-targets'))
    p.add_argument('--tree', type=Path)
    p.add_argument('--discovery', type=Path, default=Path('.work/nightly-discovery.json'))
    a = p.parse_args(argv)
    if a.mode == 'preflight':
        if a.tree is None:
            p.error('preflight requires --tree')
        preflight(a.tree)
    elif a.mode == 'draft':
        draft(a.root, a.discovery)
    elif a.mode == 'dedup':
        dedup()
    elif a.mode == 'aggregate':
        aggregate(a.root, a.discovery)
    elif a.mode == 'resolve' and os.environ.get('MAIN_ROUTE_PLAN'):
        from scripts.release.main_route_handoff import consume, worker_discovery
        handoff = consume(os.environ, Path('.work/main-route-handoff-input'))
        write_discovery(worker_discovery(handoff))
    else:
        if a.mode == 'resolve':
            run_id = os.environ.get('OFFICIAL_RUN_ID', '').strip()
            expected_sha = os.environ.get('UPSTREAM_EXPECTED_SHA', '').strip()
            if run_id and not expected_sha:
                raise ValueError('Router-pinned Nightly source requires both official_run_id and expected_sha')
            require_router_source_authority(run_id)
            if expected_sha and not run_id:
                require_router_source_authority(expected_sha)
            if run_id and os.environ.get('RELEASE_MODE') != 'dry-run':
                raise ValueError('Historical official runs are dry-run only')
            if expected_sha and not re.fullmatch(r'[0-9a-f]{40}', expected_sha):
                raise ValueError('Invalid router-pinned upstream SHA')
            if run_id:
                data = discover(run_id)
            elif os.environ.get('RELEASE_MODE') == 'dry-run':
                data = discover(allow_retired_skip=True)
                if data.get('dedup_state') == 'RETIRED_PROFILE':
                    verify_display_label(data, os.environ.get('NIGHTLY_DISPLAY_LABEL', ''))
                    write_discovery(data)
                    notice = 'Nightly skipped (RETIRED_PROFILE). No build or qualification. ' + data['skip_reason']
                    print('::warning::' + notice)
                    if os.environ.get('GITHUB_STEP_SUMMARY'):
                        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
                            print('### ' + notice, file=summary)
                    return
            else:
                data = discover()
            try:
                if expected_sha and data['upstream_sha'] != expected_sha:
                    raise ValueError('Official run SHA disagrees with router-pinned expected SHA')
                verify_display_label(data, os.environ.get('NIGHTLY_DISPLAY_LABEL', ''))
            except ValueError:
                # Preserve evidence that this dispatch did not build. This is
                # deliberately excluded from retry accounting by dedup logic.
                data['dedup_state'] = 'DISPLAY_MISMATCH'
                save(data)
                raise
            try:
                require_nightly_build_profile(data,allow_dry_run=os.environ.get('RELEASE_MODE')=='dry-run')
            except ValueError as error:
                data['dedup_state'] = 'PROFILE_REJECTED'
                data['skip_reason'] = str(error)
                save(data)
                raise
        else:
            # The scheduled/manual Router must resolve once, then pass this
            # immutable source identity to the downstream Resolve workflow.
            data = discover(allow_retired_skip=(a.mode == 'route'))
        if a.mode == 'route' and data.get('compatibility_test_only') and data.get('source_kind') != 'upstream-head':
            data.update(dedup_state='COMPATIBILITY_TEST_ONLY', build_needed=False,
                        skip_reason='Compatibility-test-only Patch Profile: run exact-source CI; no Nightly build or Draft')
        if data.get('dedup_state') == 'RETIRED_PROFILE':
            write_discovery(data)
        else:
            save(data)
        if a.mode == 'route':
            if data.get('dedup_state') in ('RETIRED_PROFILE', 'COMPATIBILITY_TEST_ONLY'):
                print('Nightly route skipped: ' + data['skip_reason'])
                return
            route(data)


if __name__ == '__main__':
    main()
