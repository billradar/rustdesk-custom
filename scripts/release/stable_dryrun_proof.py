"""Use successful dry-runs only as compatibility evidence for a fresh build."""
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import re
import subprocess
import zipfile

from scripts.build import stable_dryrun_admission as admission
from scripts.ci import evidence_admission as evidence
from scripts.ci.planner import ROOT, digest
from scripts.ci.release_dryrun import RECIPE_FILES, planned_targets
from scripts.release.channel import build_identity
from scripts.release.stable_lock import SCHEMA
from scripts.upstream.patchset_version import current
from scripts.upstream.patchsets import patchset_for_version
from scripts.upstream.resolve import api

REPO = evidence.REPO
PATH = '.github/workflows/tag.yml'
NIGHTLY = '.github/workflows/nightly.yml'
MANUAL = '.github/workflows/dry-run-manual.yml'
require = evidence.require
# Only the reviewed pre-rollout main can cross the initial controller change.
BASE = '8fb61b8c9ffe2754f16a4126e0b0373897c541fd'
CONTROL = {'AGENTS.md', 'scripts/release/compat_proof.py', 'scripts/release/stable_router.py',
           'scripts/release/stable_dryrun_proof.py', 'scripts/ci/contracts/test_stable_dryrun_proof.py'}


# Mirror the additional files in the v1.5.5 plan without changing its self-hashed
# producer. A changed producer list requires an explicit verifier update.
CANDIDATE_FILES = (
    'scripts/build/stable_dryrun_admission.py',
    'scripts/build/stable_recipe_review.py',
    'docs/audits/stable-1.5.5-admission/review.json',
    'scripts/upstream/patchsets.py',
    'scripts/build/build_adapter.py', 'scripts/build/nightly_head.py',
    'scripts/platform/platform_adapter.py',
    'scripts/build/windows_arm64.py',
    'scripts/build/macos_arm64.py',
    'scripts/platform/unified_drm.py',
    'scripts/source/prepared_source.py',
    'scripts/build/windows.sh',
    'scripts/build/generate_flutter344_bridge.sh',
    'scripts/build/windows_arm64_native.py',
    'scripts/build/macos_arm64_ci.py',
    'scripts/source/apply_patches.sh',
    'scripts/release/package.py',
    'scripts/release/github.py',
    'scripts/platform/platform_package.py',
    'scripts/platform/platform_commands.py',
    'scripts/build/linux.sh',
    'scripts/build/macos.sh',
)


def recipe_digest(sha):
    files = RECIPE_FILES + (CANDIDATE_FILES if sha == admission.SOURCE else ())
    return digest({name: hashlib.sha256((ROOT/name).read_bytes().replace(b'\r\n', b'\n')).hexdigest()
                   for name in files})


def compatible_revision(source, revision):
    require(evidence.hex_value(revision, 40), 'INVALID_COORDINATOR')
    if source == revision:
        return
    if source != BASE:
        # A synced development branch may have a different commit but the same tree.
        require(evidence.hex_value(source, 40), 'INVALID_SOURCE_REVISION')
        def tree(commit):
            row = api(f'repos/{REPO}/git/commits/{commit}')
            require(row.get('sha') == commit and evidence.hex_value(row.get('tree', {}).get('sha'), 40),
                    'INVALID_COMMIT')
            return row['tree']['sha']
        require(tree(source) == tree(revision), 'UNRELATED_COORDINATOR')
        return
    diff = api(f'repos/{REPO}/compare/{source}...{revision}')
    files = diff.get('files', [])
    require(diff.get('status') == 'ahead' and diff.get('behind_by') == 0
            and diff['merge_base_commit']['sha'] == source and 0 < len(files) <= len(CONTROL)
            and all(f['filename'] in CONTROL and f['status'] in ('added','modified')
                    and not f.get('previous_filename') for f in files), 'BUILD_INPUT_DRIFT')


def read(rows, run, name, filename, now):
    if run['head_branch'] == 'main':
        art = evidence.artifact_identity(rows, run, name, now)
    else:
        # Non-main callers must already be pinned to trusted code by compatible_revision.
        matches = [a for a in rows if a['name'] == name]
        require(len(matches) == 1, 'AMBIGUOUS_ARTIFACT')
        art = matches[0]
        origin = art['workflow_run']
        created = evidence.time(art['created_at'])
        require(origin['head_branch'] == run['head_branch'] and origin['id'] == run['id']
                and origin['head_sha'] == run['head_sha'] and art['expired'] is False
                and type(art['id']) is int and art['id'] > 0 and 0 < art['size_in_bytes'] <= evidence.LIMIT
                and evidence.time(run['created_at']) <= created <= evidence.time(run['updated_at']) <= now
                and now-created <= evidence.MAX_AGE and evidence.time(art['expires_at']) > now,
                'INVALID_BRANCH_ARTIFACT')
    blob = evidence.gh(f"repos/{REPO}/actions/artifacts/{art['id']}/zip")
    require(len(blob) == art['size_in_bytes'] and
            'sha256:'+hashlib.sha256(blob).hexdigest() == art['digest'], 'ARCHIVE_DIGEST_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        require(archive.namelist() == [filename] and
                0 < archive.getinfo(filename).file_size <= evidence.LIMIT, 'INVALID_PROOF_ARCHIVE')
        return archive.read(filename)


def validate(run, receipt, plan, raw_lock, sha, version):
    nightly = run['path'] == NIGHTLY
    channel = 'nightly' if nightly else 'stable'
    upstream, ids, _ = evidence.verify_receipt(receipt, run, 'release-completion')
    require(upstream == sha and receipt['upstream_version'] == version, 'WRONG_UPSTREAM')
    patch = patchset_for_version(version, 'nightly', source_sha=sha)
    meta = current(patch)
    targets = planned_targets(channel, plan['separate_wayland'])
    require(set(t['id'] for t in planned_targets('stable', False)) <= set(t['id'] for t in targets), 'TARGET_DRIFT')
    require(ids == [t['id'] for t in targets] and plan['targets'] == targets, 'INCOMPLETE_MATRIX')
    rid = run['id']
    attempt = receipt['planning_attempt']
    require(type(attempt) is int and 1 <= attempt <= run['run_attempt'], 'INVALID_PLAN_ATTEMPT')
    expected = dict(run_id=rid, custom_sha=run['head_sha'], channel=channel, repository=REPO,
                    upstream_sha=sha, upstream_version=version, patchset=patch,
                    patch_revision=meta['revision'], patch_hashes=meta['hashes'])
    require(all(plan[k] == v == receipt[k] for k,v in expected.items()), 'PATCH_OR_SOURCE_DRIFT')
    require(plan['schema'] == 'drf-release-plan-v1' and plan['result'] == 'PLAN_READY'
            and plan['purpose'] == 'ordinary-cd-dry-run-preflight' and plan['run_attempt'] == attempt
            and type(plan['separate_wayland']) is bool and plan['production_reusable'] is False
            and plan['release_eligible'] is False and plan['cross_run_reusable'] is False
            and plan['plan_digest'] == digest({k:v for k,v in plan.items() if k != 'plan_digest'})
            == receipt['plan_digest'] and plan['recipe_digest'] == receipt['recipe_digest'] == recipe_digest(None if nightly else sha)
            and evidence.hex_value(plan['recipe_digest'],64)
            and all(evidence.hex_value(receipt[k],64) for k in
                    ('qualification_digest','qualification_checksums_sha256'))
            and hashlib.sha256(raw_lock).hexdigest() == plan['resolved_identity_sha256'],
            'INVALID_PLAN_BINDING')
    lock = json.loads(raw_lock)
    if nightly:
        require(lock['upstream_repository'] == 'rustdesk/rustdesk' and lock['upstream_sha'] == sha
                and lock['upstream_version'] == version and lock['patchset'] == patch
                and lock['channel'] == channel and lock['upstream_ref'] == sha, 'DISCOVERY_DRIFT')
        return
    signing = lock['android_signing_enabled']
    tag = lock['upstream_tag']
    require(tag in (version, 'v'+version) and type(signing) is bool
            and run['display_title'] in {f"Stable {ref} / dry-run / android-signing={str(signing).lower()}"
                                         for ref in (tag, 'latest', version, 'v'+version)},
            'WRONG_MODE_OR_SIGNING_POLICY')
    common, sos = meta['hashes']['common'], meta['hashes']['sos']
    identity = build_identity(sha, patch, common, sos, wayland_included=False,
                              android_signing_enabled=signing)
    wanted = dict(schema=SCHEMA, channel='stable', version=version, upstream_sha=sha,
                  upstream_ref=tag, upstream_tag=tag, patchset=patch, custom_repository_sha=run['head_sha'],
                  workflow_run=str(rid), common_patch_hash=common, sos_patch_hash=sos,
                  wayland_included=False, wayland_policy_sha256='', android_signing_enabled=signing,
                  build_identity=identity)
    source = dict(kind='stable-lock', ref=tag, build_identity=identity)
    if sha == admission.SOURCE:
        marker = admission.marker_fields(expected)
        wanted['dry_run_admission'] = source['dry_run_admission'] = marker
        require(receipt.get('dry_run_admission') == marker, 'MISSING_CANDIDATE_MARKER')
    require(lock == wanted and plan['source'] == source, 'STABLE_LOCK_DRIFT')


UNAVAILABLE = (ValueError, KeyError, TypeError, AttributeError, OSError, zipfile.BadZipFile,
               subprocess.SubprocessError)


def is_dry_run(run):
    return run['path'] == MANUAL or bool(re.search(
        r' / dry-run / android-signing=(true|false)( / formal-v4-test-only)?$', run['display_title']))


def native_identity(run, sha, attempt):
    from scripts.ci.dryrun_entry import make_plan
    from scripts.ci.dryrun_evidence import configured_identity
    ref = 'refs/heads/'+run['head_branch']
    env = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=REPO, GITHUB_REF=ref,
               GITHUB_WORKFLOW_REF=f"{REPO}/{run['path']}@{ref}", GITHUB_EVENT_NAME='workflow_dispatch',
               GITHUB_RUN_ID=str(run['id']), GITHUB_RUN_ATTEMPT=str(run['run_attempt']), GITHUB_SHA=run['head_sha'])
    inputs = (dict(source_sha=sha) if run['path'] == MANUAL else
              dict(formal_source_sha=sha, release_mode='dry-run'))
    return configured_identity(make_plan(env, dict(inputs=inputs), planning_attempt=attempt))


def validate_native(run, receipt, sha, version):
    upstream, ids, _ = evidence.verify_receipt(receipt, run, 'ci-evidence')
    require(upstream == sha and receipt['identity']['upstream_version'] == version
            and ids == [t['id'] for t in planned_targets('stable', False)], 'NATIVE_SOURCE_OR_TARGETS')
    first = min(c['run_attempt'] for c in receipt['completions'].values())
    require(any(receipt['identity'] == native_identity(run, sha, n)
                for n in range(first, 0, -1)), 'NATIVE_RECIPE_DRIFT')


def verify(run, sha, version, revision):
    rid = run['id']
    require(run['path'] in (PATH, NIGHTLY, MANUAL) and is_dry_run(run)
            and run['event'] == 'workflow_dispatch' and run['head_branch']
            and all(run[k]['full_name'] == REPO for k in ('head_repository', 'repository'))
            and type(rid) is int and rid > 0 and type(run['run_attempt']) is int and run['run_attempt'] > 0
            and run['status'] == 'completed' and run['conclusion'] == 'success', 'UNTRUSTED_RUN')
    compatible_revision(run['head_sha'], revision)
    prefix = f'repos/{REPO}/actions/runs/{rid}'
    now = datetime.now(timezone.utc)

    def load(key, filename):
        rows = api(f'{prefix}/artifacts?name={key}&per_page=100')['artifacts']
        return read(rows, run, key, filename, now)

    suffix = f"{rid}-attempt-{run['run_attempt']}"
    if run['path'] == MANUAL or run['display_title'].endswith(' / formal-v4-test-only'):
        receipt = json.loads(load('drf-ci-evidence-'+suffix, 'drf-ci-evidence.json'))
        validate_native(run, receipt, sha, version)
    else:
        receipt = json.loads(load('drf-release-completion-'+suffix, 'drf-release-completion.json'))
        attempt = receipt['planning_attempt']
        require(type(attempt) is int and 1 <= attempt <= run['run_attempt'], 'INVALID_PLAN_ATTEMPT')
        plan = json.loads(load(f'drf-release-plan-{rid}-attempt-{attempt}', 'drf-release-plan.json'))
        raw = (load(f'stable-build-lock-{rid}-{attempt}', 'stable-lock.json') if run['path'] == PATH else
               load(f'nightly-discovery-{rid}-attempt-{attempt}', 'nightly-discovery.json'))
        validate(run, receipt, plan, raw, sha, version)
    latest = api(prefix)
    require(all(latest[k] == run[k] for k in ('id','head_sha','run_attempt','status','conclusion')),
            'RUN_CHANGED_DURING_VERIFICATION')
    print(f"Dry-run verified: {rid} attempt {run['run_attempt']}. Rebuild and production gates required.")


def find(data):
    for path in (PATH, MANUAL, NIGHTLY):
        try:
            rows = api(f"repos/{REPO}/actions/workflows/{path.split('/')[-1]}/runs?"
                       "event=workflow_dispatch&status=success&per_page=100")['workflow_runs']
        except UNAVAILABLE:
            continue
        for run in rows:
            try:
                if run['path'] != path or not is_dry_run(run):
                    continue
                verify(run, data['upstream_sha'], data['version'], os.environ['GITHUB_SHA'])
            except UNAVAILABLE as error:
                print('Skipping dry-run', run.get('id'), type(error).__name__)
                continue
            return f"{run['id']}:{run['run_attempt']}:{data['upstream_sha']}"
    return None
