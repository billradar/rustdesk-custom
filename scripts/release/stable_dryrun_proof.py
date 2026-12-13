"""Use successful dry-runs and Nightly Drafts as compatibility evidence only."""
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile

from scripts.build import stable_dryrun_admission as admission
from scripts.ci import evidence_admission as evidence
from scripts.ci.planner import ROOT, digest
from scripts.ci.release_dryrun import RECIPE_FILES, planned_targets
from scripts.release.channel import build_identity
from scripts.release.stable_lock import SCHEMA
from scripts.upstream.patchset_version import current
from scripts.upstream.resolve import api

REPO = evidence.REPO
PATH = '.github/workflows/tag.yml'
NIGHTLY = '.github/workflows/nightly.yml'
MANUAL = '.github/workflows/dry-run-manual.yml'
require = evidence.require
# Historical recipe reconstruction helper for producer contract fixtures only.
# Cross-run admission compares recorded digests within the evidence, not current files.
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
    """Validate provenance identifiers; compatibility is keyed by upstream SHA."""
    require(evidence.hex_value(source, 40) and evidence.hex_value(revision, 40),
            'INVALID_COORDINATOR')


def trusted_branch(run, revision):
    # Main runs are trusted historical producers, not required to equal the
    # current checkout. Non-main runs still need trusted code provenance:
    # merged history or an exactly synced tree, never an arbitrary branch.
    source = run['head_sha']
    compatible_revision(source, revision)
    if run['head_branch'] == 'main' or source == revision:
        return
    diff = api(f'repos/{REPO}/compare/{source}...{revision}')
    if (diff.get('status') in ('ahead', 'identical')
            and diff.get('merge_base_commit', {}).get('sha') == source):
        return
    def tree(commit):
        row = api(f'repos/{REPO}/git/commits/{commit}')
        require(row.get('sha') == commit and evidence.hex_value(row.get('tree', {}).get('sha'), 40),
                'INVALID_COMMIT')
        return row['tree']['sha']
    require(tree(source) == tree(revision), 'UNTRUSTED_BRANCH_PRODUCER')


def recorded_patch(record):
    patch, rev, hashes = (record.get(k) for k in ('patchset','patch_revision','patch_hashes'))
    require(isinstance(patch, str) and re.fullmatch(r'v[1-9][0-9]*', patch)
            and type(rev) is int and rev > 0 and isinstance(hashes, dict)
            and set(hashes) == {'common','sos'}
            and all(evidence.hex_value(h, 64) for h in hashes.values()), 'INVALID_RECORDED_PATCH')
    return patch, rev, hashes


def target_identity(row):
    return tuple(row[k] for k in ('id','platform','arch','variant'))


def read(rows, run, name, filename, now):
    if run['head_branch'] == 'main':
        art = evidence.artifact_identity(rows, run, name, now)
    else:
        # Non-main callers must already be pinned to trusted code by trusted_branch.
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
    patch, patch_revision, hashes = recorded_patch(plan)
    targets = plan['targets']
    required = {target_identity(t) for t in planned_targets('stable', False)}
    require(isinstance(targets, list) and ids == [t['id'] for t in targets]
            and required <= {target_identity(t) for t in targets}, 'INCOMPLETE_MATRIX')
    rid = run['id']
    attempt = receipt['planning_attempt']
    require(type(attempt) is int and 1 <= attempt <= run['run_attempt'], 'INVALID_PLAN_ATTEMPT')
    expected = dict(run_id=rid, custom_sha=run['head_sha'], channel=channel, repository=REPO,
                    upstream_sha=sha, upstream_version=version, patchset=patch,
                    patch_revision=patch_revision, patch_hashes=hashes)
    require(all(plan[k] == v == receipt[k] for k,v in expected.items()), 'PATCH_OR_SOURCE_DRIFT')
    require(plan['schema'] == 'drf-release-plan-v1' and plan['result'] == 'PLAN_READY'
            and plan['purpose'] == 'ordinary-cd-dry-run-preflight' and plan['run_attempt'] == attempt
            and type(plan['separate_wayland']) is bool and plan['production_reusable'] is False
            and plan['release_eligible'] is False and plan['cross_run_reusable'] is False
            and plan['plan_digest'] == digest({k:v for k,v in plan.items() if k != 'plan_digest'})
            == receipt['plan_digest'] and plan['recipe_digest'] == receipt['recipe_digest']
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
    common, sos = hashes['common'], hashes['sos']
    identity = build_identity(sha, patch, common, sos, wayland_included=False,
                              android_signing_enabled=signing)
    wanted = dict(schema=SCHEMA, channel='stable', version=version, upstream_sha=sha,
                  upstream_ref=tag, upstream_tag=tag, patchset=patch, custom_repository_sha=run['head_sha'],
                  workflow_run=str(rid), common_patch_hash=common, sos_patch_hash=sos,
                  wayland_included=False, wayland_policy_sha256='', android_signing_enabled=signing,
                  build_identity=identity)
    source = dict(kind='stable-lock', ref=tag, build_identity=identity)
    if 'dry_run_admission' in lock or 'dry_run_admission' in plan['source'] or 'dry_run_admission' in receipt:
        marker = dict(schema='stable-155-dry-run-lock-v1', upstream_sha=sha,
                      upstream_tag=tag, official_release_id=473646319, patchset=patch,
                      patch_revision=patch_revision, patch_hashes=hashes,
                      custom_sha=run['head_sha'], run_id=rid, stable_allowed=False,
                      release_eligible=False, production_signing=False)
        require(sha == admission.SOURCE and receipt.get('dry_run_admission') == marker,
                'INVALID_CANDIDATE_MARKER')
        wanted['dry_run_admission'] = source['dry_run_admission'] = marker
    require(lock == wanted and plan['source'] == source, 'STABLE_LOCK_DRIFT')


UNAVAILABLE = (ValueError, KeyError, TypeError, AttributeError, OSError, zipfile.BadZipFile,
               subprocess.SubprocessError)


def is_dry_run(run):
    return run.get('path') == MANUAL or bool(re.search(
        r' / dry-run / android-signing=(true|false)( / formal-v4-test-only)?


def is_nightly_draft(run):
    return run.get('path') == NIGHTLY and bool(re.search(
        r' / draft / android-signing=(true|false)$', run.get('display_title', '')))


def is_eligible(run):
    return is_dry_run(run) or is_nightly_draft(run)


def validate_nightly_draft(run, manifest, sha, version):
    from scripts.release import attestation
    value = attestation.validate(manifest)
    require(value['channel'] == 'nightly' and value['upstream_sha'] == sha
            and value['upstream_version'] == version
            and str(value['build_run']) == str(run['id'])
            and value['custom_repository_sha'] == run['head_sha'],
            'NIGHTLY_DRAFT_SOURCE_OR_RUN_MISMATCH')
    required = {(t['platform'], t['arch'], t['variant'])
                for t in planned_targets('stable', False)}
    actual = {(a['os'], a['arch'], a['variant']) for a in value['assets']
              if a['flavor'] == 'ordinary'}
    require(required <= actual, 'INCOMPLETE_NIGHTLY_DRAFT_MATRIX')
    require(value['android_signing_enabled'] ==
            run['display_title'].endswith('android-signing=true'), 'NIGHTLY_DRAFT_MODE_MISMATCH')
    attestation.require_production_signing(value, enforce_current=False)
    return value


def verify_nightly_draft(run, sha, version, now):
    """Verify the attempt-bound small manifest handoff, never download packages."""
    from scripts.release import attestation
    require(run['head_branch'] == 'main', 'UNTRUSTED_NIGHTLY_DRAFT_BRANCH')
    name = f"release-attestation-nightly-{run['id']}-attempt-{run['run_attempt']}"
    rows = api(f"repos/{REPO}/actions/runs/{run['id']}/artifacts?name={name}&per_page=100")['artifacts']
    art = evidence.artifact_identity(rows, run, name, now)
    blob = evidence.gh(f"repos/{REPO}/actions/artifacts/{art['id']}/zip")
    require(len(blob) == art['size_in_bytes'] and
            'sha256:'+hashlib.sha256(blob).hexdigest() == art['digest'], 'ARCHIVE_DIGEST_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        require(sorted(archive.namelist()) == sorted([attestation.MANIFEST, attestation.BUNDLE])
                and all(0 < info.file_size <= evidence.LIMIT for info in archive.infolist()),
                'INVALID_NIGHTLY_DRAFT_PROOF_ARCHIVE')
        raw = archive.read(attestation.MANIFEST)
        bundle = archive.read(attestation.BUNDLE)
    value = validate_nightly_draft(run, attestation.loads(raw), sha, version)
    with tempfile.TemporaryDirectory(prefix='nightly-compatibility-') as tmp:
        from pathlib import Path
        manifest = Path(tmp) / attestation.MANIFEST
        proof = Path(tmp) / attestation.BUNDLE
        manifest.write_bytes(raw)
        proof.write_bytes(bundle)
        attestation.verify_signature(manifest, proof, value)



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
    identity = receipt['identity']
    recorded_patch(identity)
    kind = {PATH: 'stable-formal', NIGHTLY: 'nightly-formal', MANUAL: 'manual'}[run['path']]
    require(identity.get('upstream_repository') == 'rustdesk/rustdesk'
            and identity.get('entry_kind') == kind and identity.get('mode') == 'full'
            and identity.get('reuse_scope') == 'same-run-only'
            and all(evidence.hex_value(identity.get(k), 64) for k in
                    ('recipe_digest','policy_digest','cif_plan_digest','build_adapter_signature'))
            and all(tuple(identity['targets'][t['id']][k] for k in ('platform','arch','variant'))
                    == tuple(t[k] for k in ('platform','arch','variant'))
                    for t in planned_targets('stable', False)), 'INVALID_NATIVE_IDENTITY')


def verify(run, sha, version, revision):
    rid = run['id']
    require(run['path'] in (PATH, NIGHTLY, MANUAL) and is_dry_run(run)
            and run['event'] == 'workflow_dispatch' and run['head_branch']
            and all(run[k]['full_name'] == REPO for k in ('head_repository', 'repository'))
            and type(rid) is int and rid > 0 and type(run['run_attempt']) is int and run['run_attempt'] > 0
            and run['status'] == 'completed' and run['conclusion'] == 'success', 'UNTRUSTED_RUN')
    trusted_branch(run, revision)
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
, run.get('display_title', '')))


def is_nightly_draft(run):
    return run.get('path') == NIGHTLY and bool(re.search(
        r' / draft / android-signing=(true|false)$', run.get('display_title', '')))


def is_eligible(run):
    return is_dry_run(run) or is_nightly_draft(run)


def validate_nightly_draft(run, manifest, sha, version):
    from scripts.release import attestation
    value = attestation.validate(manifest)
    require(value['channel'] == 'nightly' and value['upstream_sha'] == sha
            and value['upstream_version'] == version
            and str(value['build_run']) == str(run['id'])
            and value['custom_repository_sha'] == run['head_sha'],
            'NIGHTLY_DRAFT_SOURCE_OR_RUN_MISMATCH')
    required = {(t['platform'], t['arch'], t['variant'])
                for t in planned_targets('stable', False)}
    actual = {(a['os'], a['arch'], a['variant']) for a in value['assets']
              if a['flavor'] == 'ordinary'}
    require(required <= actual, 'INCOMPLETE_NIGHTLY_DRAFT_MATRIX')
    require(value['android_signing_enabled'] ==
            run['display_title'].endswith('android-signing=true'), 'NIGHTLY_DRAFT_MODE_MISMATCH')
    attestation.require_production_signing(value, enforce_current=False)
    return value


def verify_nightly_draft(run, sha, version, now):
    """Verify the attempt-bound small manifest handoff, never download packages."""
    from scripts.release import attestation
    require(run['head_branch'] == 'main', 'UNTRUSTED_NIGHTLY_DRAFT_BRANCH')
    name = f"release-attestation-nightly-{run['id']}-attempt-{run['run_attempt']}"
    rows = api(f"repos/{REPO}/actions/runs/{run['id']}/artifacts?name={name}&per_page=100")['artifacts']
    art = evidence.artifact_identity(rows, run, name, now)
    blob = evidence.gh(f"repos/{REPO}/actions/artifacts/{art['id']}/zip")
    require(len(blob) == art['size_in_bytes'] and
            'sha256:'+hashlib.sha256(blob).hexdigest() == art['digest'], 'ARCHIVE_DIGEST_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        require(sorted(archive.namelist()) == sorted([attestation.MANIFEST, attestation.BUNDLE])
                and all(0 < info.file_size <= evidence.LIMIT for info in archive.infolist()),
                'INVALID_NIGHTLY_DRAFT_PROOF_ARCHIVE')
        raw = archive.read(attestation.MANIFEST)
        bundle = archive.read(attestation.BUNDLE)
    value = validate_nightly_draft(run, attestation.loads(raw), sha, version)
    with tempfile.TemporaryDirectory(prefix='nightly-compatibility-') as tmp:
        from pathlib import Path
        manifest = Path(tmp) / attestation.MANIFEST
        proof = Path(tmp) / attestation.BUNDLE
        manifest.write_bytes(raw)
        proof.write_bytes(bundle)
        attestation.verify_signature(manifest, proof, value)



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
    identity = receipt['identity']
    recorded_patch(identity)
    kind = {PATH: 'stable-formal', NIGHTLY: 'nightly-formal', MANUAL: 'manual'}[run['path']]
    require(identity.get('upstream_repository') == 'rustdesk/rustdesk'
            and identity.get('entry_kind') == kind and identity.get('mode') == 'full'
            and identity.get('reuse_scope') == 'same-run-only'
            and all(evidence.hex_value(identity.get(k), 64) for k in
                    ('recipe_digest','policy_digest','cif_plan_digest','build_adapter_signature'))
            and all(tuple(identity['targets'][t['id']][k] for k in ('platform','arch','variant'))
                    == tuple(t[k] for k in ('platform','arch','variant'))
                    for t in planned_targets('stable', False)), 'INVALID_NATIVE_IDENTITY')


def verify(run, sha, version, revision):
    rid = run['id']
    require(run['path'] in (PATH, NIGHTLY, MANUAL) and is_dry_run(run)
            and run['event'] == 'workflow_dispatch' and run['head_branch']
            and all(run[k]['full_name'] == REPO for k in ('head_repository', 'repository'))
            and type(rid) is int and rid > 0 and type(run['run_attempt']) is int and run['run_attempt'] > 0
            and run['status'] == 'completed' and run['conclusion'] == 'success', 'UNTRUSTED_RUN')
    trusted_branch(run, revision)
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
