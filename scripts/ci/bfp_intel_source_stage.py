"""Isolated Intel source-stage helpers. No client build, upload, or release entry."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess

from scripts.build import bfp_parallelism
from scripts.ci import bfp_admission_only as admission, bfp_candidate as candidate
from scripts.ci import bfp_intel_identity as identity, stack_ci
from scripts.ci.planner import enabled_targets

CALLER, EXECUTOR = identity.CALLER, identity.EXECUTOR
LOCK = 'metadata/ci/bfp-intel-executor-lock.json'
INTEL = identity.RUNNER
VARIANTS = ('standard', 'sos')  # expected CIF coverage; staging is Standard-only
TARGETS = {f'{system}-{arch}-{variant}' for system in ('macos', 'linux', 'windows')
           for arch in ('x86_64', 'aarch64') for variant in VARIANTS}
TARGETS |= {f'android-{arch}-standard' for arch in ('x86_64', 'aarch64', 'armv7')}
PREFLIGHT_SCOPE = 'bfp-intel-source-preflight-only-v1'
require = candidate.require


def reviewed_tree(root, merge):
    """Remove exactly the identical, non-executable lock to avoid a self-reference."""
    entry = candidate.git('ls-tree', '-z', root, '--', LOCK)
    require(entry.startswith(b'100644 blob ') and entry.count(b'\0') == 1 and
            candidate.git('ls-tree', '-z', merge, '--', LOCK) == entry, 'lock changed in candidate')
    records = candidate.git('ls-tree', '-rz', '--full-tree', merge)
    require(records.count(entry) == 1, 'missing lock')
    return hashlib.sha256(records.replace(entry, b'')).hexdigest()


def approved_lock(root, request):
    # Never use candidate data, dispatch inputs or a pre-computed receipt as approval.
    def unique(rows):
        require(len(rows) == len(dict(rows)), 'duplicate lock field')
        return dict(rows)
    lock = json.loads(candidate.git_file(root, LOCK), object_pairs_hook=unique)
    require(isinstance(lock, dict), 'invalid review lock')
    require(lock.pop('scope', None) == PREFLIGHT_SCOPE, 'not reviewed for source preflight')
    require(set(lock) == {'executor_sha', 'tree_sha256', 'recipe_digest', 'source', 'bridge_manifest_sha256'}
            and stack_ci.oid(lock['executor_sha']) and candidate.sha256(lock['tree_sha256'])
            and candidate.sha256(lock['bridge_manifest_sha256']) and lock['source'] == identity.SOURCE
            and all(request[key] == lock[key] for key in ('recipe_digest', 'source')),
            'missing independent source, recipe or executor review')
    return lock


def verify_pin(get, controller, lock):
    run = get('/actions/runs/' + str(controller['run_id']))
    expected = candidate.REPO + '/' + EXECUTOR + '@' + lock['executor_sha']
    refs = run.get('referenced_workflows')
    require(isinstance(refs, list) and len(refs) == 1 and refs[0].get('path') == expected
            and refs[0].get('sha') == lock['executor_sha'], 'unreviewed reusable workflow ref')


def trust(env, event, get, inventory, download):
    """Recompute the trusted source-preflight admission on a read-only controller."""
    root = candidate.git('rev-parse', 'HEAD').decode().strip()
    controller = admission._context(env, event, get, root, CALLER)
    inputs = dict(event['inputs'])
    profile = inputs.pop('profile', None)
    require(profile == 'off', 'preflight cannot measure a treatment')
    request = admission.request(dict(event, inputs=inputs))
    lock = approved_lock(root, request)
    verify_pin(get, controller, lock)
    admission.fetch_candidate(request, get)
    merge = request['merge']
    tree = candidate.git('rev-parse', merge + '^{tree}').decode().strip()
    require(stack_ci.oid(tree) and reviewed_tree(root, merge) == lock['tree_sha256'], 'candidate tree not reviewed')
    matrix = json.loads(candidate.git_file(merge, 'metadata/platform/matrix.json'))
    rows = enabled_targets(matrix)
    require(len(rows) == 15 and {r['id'] for r in rows} == TARGETS
            and all(r['runner'] == INTEL for r in rows if r['id'].startswith('macos-x86_64-')),
            'unexpected native target set')
    result = candidate.resolve(request, get, inventory, download)
    require(result['root_sha'] == root and result['execution_authorized'] is False
            and result['release_eligible'] is False and result['cif_attempt'] == 1
            and admission._context(env, event, get, root, CALLER) == controller,
            'stale controller or candidate')
    return dict(controller=controller, candidate_tree=tree, executor_sha=lock['executor_sha'],
                profile=profile, candidate=result, bridge_manifest_sha256=lock['bridge_manifest_sha256'])


def host(env, trial):
    require(env.get('GITHUB_JOB') == 'intel' and env.get('RUNNER_OS') == 'macOS' and env.get('RUNNER_ARCH') == 'X64'
            and env.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and env.get('EXPECTED_RUNNER') == INTEL and env.get('PLATFORM') == 'macos'
            and env.get('PLATFORM_ARCH') == 'x86_64' and env.get('VARIANT') == 'standard' and trial['profile'] == 'off'
            and env.get('BUILD_CHANNEL') == 'ci' and env.get('BUILD_CONFIGURATION') == 'TEST ONLY'
            and env.get('FORMAL_VALIDATION') == 'true' and env.get('PATCHSET') == 'v4'
            and env.get('UPSTREAM_EXPECTED_SHA') == trial['candidate']['source'] == identity.SOURCE
            and env.get('UPSTREAM_VERSION') == env.get('ARTIFACT_IDENTITY') == identity.VERSION
            and env.get('GITHUB_SHA') == trial['controller']['custom_sha']
            and env.get('GITHUB_RUN_ATTEMPT') == '1' and env.get('GITHUB_RUN_ID') == str(trial['controller']['run_id'])
            and not any(env.get(k) for k in ('CIF_STACK_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN', 'RELEASE_APP_PRIVATE_KEY',
                      'BFP_TRIAL', identity.ENV, 'BFP_CUSTOM_SHA', 'NIGHTLY_PATCH_SHA', 'CLIENT_PATCH_REVISION', 'BUILD_FLAVOR', 'CARGO_TARGET_DIR', 'RUSTC_WRAPPER',
                      'RUSTC_WORKSPACE_WRAPPER', 'RUSTFLAGS', 'CARGO_ENCODED_RUSTFLAGS', *bfp_parallelism.KEYS))
            and not any(k.startswith(('CARGO_PROFILE_', 'CARGO_TARGET_', 'RUSTDESK_')) for k in env),
            'not an isolated fresh Intel worker')
    allowed = ('PATH', 'HOME', 'TMPDIR', 'LANG', 'LC_ALL', 'RUNNER_TEMP', 'RUNNER_OS', 'RUNNER_ARCH',
               'RUNNER_ENVIRONMENT', 'GITHUB_ACTIONS', 'GITHUB_EVENT_NAME', 'GITHUB_REF',
               'GITHUB_WORKFLOW_REF', 'GITHUB_REF_PROTECTED', 'GITHUB_WORKFLOW_SHA', 'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT',
               'GITHUB_JOB', 'GITHUB_SHA', 'GITHUB_REPOSITORY', 'GITHUB_REPOSITORY_ID',
               'GITHUB_REPOSITORY_OWNER_ID', 'GITHUB_EVENT_PATH', 'PLATFORM', 'PLATFORM_ARCH',
               'BUILD_CHANNEL', 'BUILD_CONFIGURATION', 'FORMAL_VALIDATION', 'PATCHSET', 'VARIANT',
               'UPSTREAM_EXPECTED_SHA', 'UPSTREAM_VERSION', 'ARTIFACT_IDENTITY', 'EXPECTED_RUNNER',
               'ImageOS', 'ImageVersion', 'VCPKG_ROOT', 'FLUTTER_ROOT', 'BFP_BRIDGE_FLUTTER_ARCHIVE', 'RUSTUP_HOME', 'CARGO_HOME')
    clean = {k: env[k] for k in allowed if k in env}
    clean.update(PYTHONPATH='.', PYTHONDONTWRITEBYTECODE='1', BFP_PARALLELISM=trial['profile'],
                 BFP_TIMINGS='off', VCPKG_BINARY_SOURCES='clear', CARGO_INCREMENTAL='0')
    return clean


def git_at(repo, *args):
    return candidate.git('-C', str(repo), *args).decode().strip()


def checkout(repo, sha, tree=None):
    require(repo.resolve() == repo and stack_ci.oid(sha)
            and git_at(repo, 'rev-parse', '--show-toplevel') == str(repo)
            and git_at(repo, 'rev-parse', 'HEAD') == sha
            and (tree is None or git_at(repo, 'rev-parse', 'HEAD^{tree}') == tree)
            and not git_at(repo, 'status', '--porcelain', '--untracked-files=all', '--ignored', '--',
                           '.', ':(exclude).work'), 'dirty or unexpected checkout')


def fresh(repo, env, trial):
    """Prepared source is fresh, already inventory-checked by formal validation."""
    tree = repo / '.work/native/source'
    native = repo / '.work/vcpkg'
    require(repo.resolve() == repo and tree.resolve() == tree and native.resolve() == native
            and Path(env['VCPKG_ROOT']).resolve() == native, 'workspace alias')
    for path in (tree/'target', tree/'flutter/build', native/'installed', native/'buildtrees',
                 native/'packages', repo/'.work/native/package-report.json', repo/'.work/target-diagnostic'):
        require(not path.exists() and not path.is_symlink(), 'stale source, dependency or report')
    manifest = tree/'source-manifest.json'
    require(manifest.is_file() and not manifest.is_symlink(), 'missing source')
    data = json.loads(manifest.read_bytes())
    request = trial['candidate']
    marker = data['formal_validation']
    identity.require_marker(marker, source_identity(trial, env['VARIANT']))
    require(marker['custom_repository_sha'] == data['custom_repository_sha'] == request['merge']
            and marker['upstream_sha'] == data['upstream_sha'] == request['source']
            and marker['workflow_run'] == data['prepare_workflow_run'] == env['GITHUB_RUN_ID']
            and data['variant'] == env['VARIANT'] and marker['release_eligible'] is False
            and marker['configuration'] == 'TEST ONLY' and data['patchset'] == 'v4'
            and data['custom_repository'] == candidate.REPO
            and data['client_update_identity']['channel'] == 'ci', 'wrong source or run')
    return tree, hashlib.sha256(manifest.read_bytes()).hexdigest()


def prepare_source(repo, worker_env, *, timeout=2400):
    """Run the sole fixed staging command and terminate its process group on exit."""
    with subprocess.Popen(['/bin/bash', '-c', PREPARE], cwd=repo, env=worker_env,
                          start_new_session=True, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        try:
            code = process.wait(timeout=timeout)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        require(code == 0, 'Intel source staging command failed: ' + str(code))


def receipt_key(trial):
    return dict(run_id=trial['controller']['run_id'], attempt=1,
                controller_sha=trial['controller']['custom_sha'], executor_sha=trial['executor_sha'],
                custom_sha=trial['candidate']['merge'], upstream_sha=trial['candidate']['source'],
                recipe_digest=trial['candidate']['recipe_digest'], profile=trial['profile'],
                cif_run=trial['candidate']['cif_run'], head=trial['candidate']['head'],
                base=trial['candidate']['base'], tree=trial['candidate_tree'],
                proof_digest=trial['candidate']['drf_evidence_digest'],
                bridge_manifest_sha256=trial['bridge_manifest_sha256'])


def source_identity(trial, variant):
    require(variant == 'standard', 'preflight is Standard-only')
    return identity.shape(dict(receipt_key(trial), variant=variant))


@contextmanager
def local_stage(repo, env):
    """Own only a dedicated candidate work tree; no artifact upload, no ACF writes."""
    work = repo/'.work'
    require(repo.resolve() == repo and work.resolve() == work and work.is_dir()
            and Path(env['VCPKG_ROOT']) == (work/'vcpkg').resolve() == work/'vcpkg'
            and shutil.rmtree.avoids_symlink_attacks, 'unsafe local staging root')
    claimed = work.stat()
    require(claimed.st_uid == os.getuid(), 'worker must own its local staging root')
    runtime = work/'bfp-runtime'
    old = {}
    received = None
    cleaning = False

    def interrupt(sig, frame):
        nonlocal received
        if received is None:
            received = sig
            if not cleaning:
                raise InterruptedError('Intel worker cancellation signal: ' + str(sig))

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            old[sig] = signal.signal(sig, interrupt)
        runtime.mkdir(mode=0o700)
        # Create inputs ourselves after an ownership check; no prebuilt bridge
        # or prepared-source directory is accepted even when its bytes match.
        for path in (work/'bfp-input', work/'native'):
            require(not path.exists() and not path.is_symlink(), 'pre-existing experiment input')
        (work/'bfp-input').mkdir(mode=0o700)
        env.update(TMPDIR=str(runtime), RUNNER_TEMP=str(runtime),
                   API_POLICY_INPUT_PATH=str(runtime/'public-api-policy.json'))
        yield work
    finally:
        cleaning = True
        try:
            require(repo.resolve() == repo and work.resolve() == work and work.is_dir(),
                    'staging root moved before cleanup')
            now = work.stat()
            require((now.st_dev, now.st_ino) == (claimed.st_dev, claimed.st_ino),
                    'staging root was replaced')
            shutil.rmtree(work)
            require(not work.exists() and not work.is_symlink(), 'local staging cleanup failed')
        finally:
            for sig, handler in old.items():
                signal.signal(sig, handler)
    if received is not None:
        raise InterruptedError('Intel worker cancelled during cleanup: ' + str(received))


PREPARE = '''set -euo pipefail
python3 -m scripts.ci.bfp_intel_bridge
source scripts/validation/test_config.sh
RUSTDESK_API_FALLBACK_SERVER=https://fallback.api.test.invalid python3 -m scripts.source.api_policy --output "$API_POLICY_INPUT_PATH"
python3 - <<'STAGE'
import os
from pathlib import Path
from scripts.source.prepared_source import prepare
sha = os.environ['UPSTREAM_EXPECTED_SHA']
prepare(Path('.work/bfp-input/official'), Path('.work/native'), sha, sha, 'v4', Path('.work/bfp-input/bridge'),
        formal_validation=True, intel_local_variant=os.environ['VARIANT'])
STAGE
'''
