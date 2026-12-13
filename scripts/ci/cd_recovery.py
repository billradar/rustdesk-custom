"""Read-only CD evidence checks for one same-run BRF retry."""
import hashlib
import io
import json
import os
import re
import subprocess
import zipfile

from scripts.ci import brf_recovery as brf
from scripts.ci.planner import digest
from scripts.ci.release_dryrun import artifact_names, planned_targets
from scripts.upstream import patchsets

require = brf.require


def receipt(artifact, filename):
    require(artifact['size_in_bytes'] <= brf.LIMIT, 'OVERSIZE_RECEIPT')
    raw = brf.gh(f"/actions/artifacts/{artifact['id']}/zip")
    require(len(raw) == artifact['size_in_bytes'] and
            hashlib.sha256(raw).hexdigest() == artifact['digest'][7:], 'BAD_RECEIPT_DIGEST')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = archive.infolist()
        require(len(files) == 1 and files[0].filename == filename and
                0 < files[0].file_size <= brf.LIMIT, 'BAD_RECEIPT_CONTENTS')
        return archive.read(files[0])


def leaf(row):
    arch = row['arch']
    if row.get('build_flavor'):
        return f"unattended-wayland-{row['source_variant']}-{arch}"
    if row['platform'] == 'windows':
        return 'build/windows-' + ('aarch64-' if arch == 'aarch64' else '') + row['variant']
    return row['id']


def output(row, channel, version, sha):
    if row.get('build_flavor'):
        return f"rustdesk-wayland-{version}-{sha}-{row['source_variant']}-{row['arch']}"
    stem = 'android-build-input' if row['platform'] == 'android' else 'rustdesk'
    return f"{stem}-{channel}-{version}-{sha}-{row['variant']}-{row['platform']}-{row['arch']}"


def coverage(rows, jobs, candidates, channel, version, sha, artifacts, keep):
    by_leaf = {}
    for job in jobs:
        suffix = job['name'].split(' / ')[-1]
        require(suffix not in by_leaf, 'DUPLICATE_LEAF')
        by_leaf[suffix] = job
    expected = {leaf(r) for r in rows}
    require(set(by_leaf) <= expected, 'UNPLANNED_LEAF')
    missing = set()
    for r in rows:
        name = leaf(r)
        job = by_leaf.get(name)
        if not job and r['variant'] == 'sos' and not r.get('build_flavor'):
            job = by_leaf.get(leaf(dict(r, variant='standard', id=r['id'].removesuffix('-sos')+'-standard')))
            require(job and any(s['name']=='Check both source identities and shared dependency inputs'
                    and s['conclusion']=='success' for s in job.get('steps', [])), 'UNPROVEN_PAIR')
        require(job, 'MISSING_TARGET')
        package = output(r, channel, version, sha)
        if job['conclusion'] == 'success':
            keep(package)
        else:
            require(job['id'] in candidates and not any(a['name']==package for a in artifacts),
                    'UNSAFE_TARGET_OR_ARTIFACT_COLLISION')
            missing.add(job['id'])
    require(missing == set(candidates), 'CANDIDATE_DRIFT')


def audit(repo, run, jobs, candidates, api, target_job):
    rid, head = run['id'], run['head_sha']
    require(repo == brf.REPO and os.environ.get('GITHUB_SHA') == head and
            subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip() == head,
            'STALE_OBSERVER')
    root = 'repos/' + repo
    workflow = run['path'].split('@')[0].split('/')[-1]
    channel = 'stable' if workflow == 'tag.yml' else 'nightly'
    recent = api(f'{root}/actions/workflows/{workflow}/runs?branch=main&event=workflow_dispatch&per_page=1')
    require(recent['workflow_runs'] and recent['workflow_runs'][0]['id']==rid, 'SUPERSEDED_RUN')
    live = brf.latest_jobs(brf.inventory(f'{root}/actions/runs/{rid}/jobs?filter=all', 'jobs', api), run)
    require(live == {j['name']:j for j in jobs}, 'CHANGED_JOBS')
    artifacts = brf.inventory(f'{root}/actions/runs/{rid}/artifacts', 'artifacts', api)
    now = brf.now_utc()
    evidence = {}
    def keep(name):
        a = brf.retained(artifacts, name, run, now)
        evidence[name] = (a['id'], a['digest'])
        return a

    attempts = [n for n in range(1,run['run_attempt']+1)
                if any(a['name']==artifact_names(channel,rid,n)[1] for a in artifacts)]
    require(len(attempts)==1, 'AMBIGUOUS_RESOLUTION')
    attempt = attempts[0]
    plan_name, lock_name = artifact_names(channel,rid,attempt)
    raw = receipt(keep(lock_name), 'stable-lock.json' if channel=='stable' else 'nightly-discovery.json')
    lock = json.loads(raw)
    version = lock['version' if channel=='stable' else 'upstream_version']
    sha, patch = lock['upstream_sha'], lock['patchset']
    require(lock['channel']==channel and re.fullmatch('[0-9a-f]{40}', sha) and
            re.fullmatch(r'\d+\.\d+\.\d+', version) and re.fullmatch('v[1-9][0-9]*',patch),
            'INVALID_RESOLUTION')
    if channel=='stable':
        require(lock['custom_repository_sha']==head and str(lock['workflow_run'])==str(rid)
                and lock['wayland_included'] is False, 'FOREIGN_STABLE_LOCK')
    separate = channel=='nightly' and lock['separate_wayland']
    require(type(separate) is bool, 'INVALID_WAYLAND_POLICY')
    targets = planned_targets(channel, separate)
    from scripts.build import stable_dryrun_admission as admission
    from scripts.release.compat_proof import recorded_proof, verify_record
    token = recorded_proof(lock) if channel == 'stable' else ''
    if token:
        verify_record(token,sha,version,head)
        patchsets.require_selection(version, patch, channel='nightly', source_sha=sha)
    elif channel == 'stable' and sha == admission.SOURCE:
        require(version == admission.TAG and patch == 'v4' and ' / dry-run / ' in run['display_title']
                and lock.get('dry_run_admission') == admission.marker_fields(dict(custom_sha=head,run_id=rid)),
                'INVALID_DRY_RUN_MARKER')
    else:
        patchsets.require_selection(version, patch, channel=channel, source_sha=sha)
    hashes = patchsets.verify(patch)['hashes']
    for variant, kind in [('standard','common'),('sos','sos')]:
        require(lock[kind+'_patch_hash']==hashes[kind], 'PATCH_DRIFT')
        keep(f'prepared-{variant}-{sha}-{hashes[kind]}')
    if ' / dry-run / ' in run['display_title']:
        plan = json.loads(receipt(keep(plan_name), 'drf-release-plan.json'))
        stored = plan.pop('plan_digest')
        expected = dict(schema='drf-release-plan-v1', result='PLAN_READY', channel=channel,
                        repository=repo, custom_sha=head, run_id=rid, run_attempt=attempt,
                        upstream_sha=sha, upstream_version=version, patchset=patch, patch_hashes=hashes,
                        targets=targets, separate_wayland=separate, release_eligible=False,
                        resolved_identity_sha256=hashlib.sha256(raw).hexdigest())
        require(stored==digest(plan) and all(digest(plan[k])==digest(v) for k,v in expected.items()),
                'PLAN_DRIFT')
    for stem in ('target-plan-android','target-plan-platforms','windows-helper','windows-arm64-bridge'):
        keep(f'{stem}-{rid}')
    if any(s['name']=='Verify Mac ARM bridge artifact ownership' and s['conclusion']=='success'
           for j in jobs for s in j.get('steps',[])):
        keep(f'macos-arm64-bridge-{rid}')
    coverage(targets, [j for j in jobs if target_job(j)], candidates, channel, version, sha, artifacts, keep)
    require(api(root+'/git/ref/heads/main')['object']['sha']==head, 'STALE_MAIN')
    return digest(evidence)
