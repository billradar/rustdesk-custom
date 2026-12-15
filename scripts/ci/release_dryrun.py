"""Credential-free configuration planning for ordinary CD dry-runs.

This receipt records the resolved channel identity and expected targets. It is
not a build receipt, attestation, signing authorization, or cache admission.
The existing channel resolver, preflight, native workers and aggregate gates
remain authoritative. No production secret or secret fingerprint is consumed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from scripts.upstream.patchsets import valid_version

from scripts.ci.planner import ROOT, digest
from scripts.release import nightly, qualification, stable_lock
from scripts.upstream import patchsets


CALLERS = {'stable': 'tag.yml', 'nightly': 'nightly.yml'}
RECIPE_FILES = ('scripts/build/worker.py', 'scripts/platform/run_platform.py',
                'scripts/build/bfp_resources.py', 'scripts/build/bfp_parallelism.py', 'scripts/build/bfp_build_metrics.py',
                'scripts/build/bfp_admission.py', 'scripts/ci/bfp_trial.py', 'metadata/ci/bfp-production-policy.json',
                'scripts/build/schedule.py', 'scripts/build/cd_pair.py',
                'scripts/build/worker_dependencies.py', 'scripts/build/cd_dependencies.py',
                'scripts/build/bridge_dependencies.sh', 'scripts/build/android_host.sh',
                'scripts/build/ndk_compilers.sh', 'scripts/build/prepare_windows_x64_flutter.ps1',
                'scripts/build/prepare_windows_arm64_flutter.ps1','scripts/build/patch_windows_sdk.sh',
                'scripts/ci/bfp_linux.py','scripts/ci/bfp_sdk.py','scripts/ci/bfp_pool.py',
                '.github/actions/worker-sdk/action.yml', '.github/actions/worker-pool/action.yml',
                '.github/actions/cd-dependencies/action.yml', '.github/actions/worker-pool-save/action.yml',
                'scripts/ci/matrix_acceptance.py', 'scripts/ci/evidence_admission.py', 'scripts/ci/release_priority.py', 'scripts/ci/release_dryrun.py', 'scripts/ci/release_execution.py', 'scripts/ci/release_completion.py',
                '.github/workflows/release-execution.yml', 'scripts/release/stable_lock.py',
                'scripts/release/channel.py', 'scripts/release/nightly.py',
                'scripts/release/main_route_handoff.py', 'scripts/release/qualification.py',
                'metadata/platform/matrix.json', 'metadata/platform/legacy-wayland-targets.json',
                'metadata/patch-profiles.json', 'metadata/ci/dryrun-policy.json',
                '.github/workflows/tag.yml', '.github/workflows/nightly.yml',
                '.github/workflows/prepare-source.yml', '.github/workflows/build-platform.yml',
                '.github/workflows/build-stable-windows.yml', '.github/workflows/build-stable-platforms.yml',
                '.github/workflows/build-stable-android.yml', '.github/workflows/wayland.yml',
                '.github/workflows/build-wayland-target.yml')


def require(ok, message):
    if not ok:
        raise ValueError('DRF_RELEASE_PLAN: ' + message)


def hex_value(value, length):
    return isinstance(value, str) and re.fullmatch(f'[0-9a-f]{{{length}}}', value) is not None


def positive(value):
    return isinstance(value, str) and re.fullmatch('[1-9][0-9]*', value) is not None


def context(channel, event, mode='dry-run'):
    env = os.environ
    repo, ref = env.get('GITHUB_REPOSITORY', ''), env.get('GITHUB_REF', '')
    require(channel in CALLERS and env.get('GITHUB_ACTIONS') == 'true'
            and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo)
            and ref.startswith('refs/heads/') and len(ref) > len('refs/heads/')
            and env.get('GITHUB_WORKFLOW_REF') == f'{repo}/.github/workflows/{CALLERS[channel]}@{ref}'
            and (channel == 'stable' or ref in ('refs/heads/main', 'refs/heads/development')),
            'ordinary CD dispatch caller required')
    inputs = event.get('inputs') if isinstance(event, dict) else None
    require(isinstance(inputs, dict) and inputs.get('release_mode') == mode
            and inputs.get('formal_source_sha', '') == '', 'ordinary '+mode+' only')
    require(hex_value(env.get('GITHUB_SHA'), 40) and positive(env.get('GITHUB_RUN_ID'))
            and positive(env.get('GITHUB_RUN_ATTEMPT')), 'missing run identity')
    # Keep this stage outside the credential-bearing workers. Never include
    # environment values, secret hashes, or unfiltered discovery in the receipt.
    require(not any(env.get(k) for k in ('RUSTDESK_KEY', 'RUSTDESK_PASSWORD',
                'RELEASE_APP_PRIVATE_KEY', 'GH_TOKEN', 'GITHUB_TOKEN', 'CLIENT_PATCH_REVISION',
                'BUILD_CONFIGURATION', 'BUILD_CHANNEL')), 'credential or worker environment forbidden')
    return inputs


def planned_targets(channel, separate):
    rows = [{k: r[k] for k in ('id', 'platform', 'arch', 'variant', 'runner', 'required')}
            for r in qualification.plan(channel)['selected']]
    if separate:
        require(channel == 'nightly', 'Stable legacy Wayland forbidden')
        legacy = json.loads((ROOT/'metadata/platform/legacy-wayland-targets.json').read_text())
        extras = [{k: r[k] for k in ('id', 'platform', 'arch', 'variant', 'runner', 'required', 'build_flavor', 'source_variant')}
                  for r in legacy['entries'] if r.get('workflow_enabled') is True]
        require(len(extras) == 4 and {(r['arch'], r['source_variant']) for r in extras}
                == {(a, v) for a in ('x86_64', 'aarch64') for v in ('standard', 'sos')}
                and all(r['platform'] == 'linux' and r['build_flavor'] == 'unattended-wayland' for r in extras),
                'legacy Wayland matrix drift')
        rows += extras
    require(len({r['id'] for r in rows}) == len(rows), 'duplicate target')
    return sorted(rows, key=lambda r: r['id'])


def make_plan(channel, path, event, *, plan_attempt=None):
    inputs = context(channel, event)
    env = os.environ
    attempt = int(env['GITHUB_RUN_ATTEMPT']) if plan_attempt is None else plan_attempt
    require(type(attempt) is int and 1 <= attempt <= int(env['GITHUB_RUN_ATTEMPT']), 'invalid planning attempt')
    require(path.is_file() and not path.is_symlink(), 'missing resolved channel identity')
    raw = path.read_bytes()
    require(len(raw) <= 1024 * 1024, 'oversized resolved identity')
    data = json.loads(raw)
    require(isinstance(data, dict) and data.get('channel') == channel, 'channel mismatch')
    sha, patch = data.get('upstream_sha'), data.get('patchset')
    version = data.get('version') if channel == 'stable' else data.get('upstream_version')
    require(hex_value(sha, 40) and isinstance(version, str) and valid_version(version, channel),
            'invalid resolved source')
    require(sha == env.get('DRF_EXPECTED_UPSTREAM_SHA') and version == env.get('DRF_EXPECTED_VERSION')
            and patch == env.get('DRF_EXPECTED_PATCHSET'), 'resolver output mismatch')
    meta = patchsets.verify(patchsets.require_selection(version, patch, channel=channel, source_sha=sha)['selected'])
    require(data.get('common_patch_hash') == meta['hashes']['common']
            and data.get('sos_patch_hash') == meta['hashes']['sos'], 'patch hash mismatch')
    if channel == 'stable':
        # Re-read the original Stable lock, including its run, custom SHA,
        # official tag, content and signing-policy identity. No release API.
        lock = stable_lock.read(path, env.get('STABLE_LOCK_SHA256'), env.get('EXPECTED_BUILD_IDENTITY'))
        require(lock == data and lock['wayland_included'] is False and not lock['wayland_policy_sha256'],
                'Stable lock or Wayland mismatch')
        separate = False
        source = {'kind': 'stable-lock', 'ref': lock['upstream_ref'], 'build_identity': lock['build_identity']}
        from scripts.build import stable_dryrun_admission as admission
        if sha == admission.SOURCE:
            require(lock.get('dry_run_admission') == admission.lock_marker(sha, env=env, event=event),
                    'missing exact Stable dry-run lock marker')
            source['dry_run_admission'] = lock['dry_run_admission']
    else:
        require(data.get('upstream_repository') == 'rustdesk/rustdesk' and data.get('upstream_ref') == sha
                and data.get('upstream_tag') == '', 'Nightly source identity mismatch')
        # Source admission stays owned by Nightly resolve. Re-evaluate the
        # existing exact-profile restriction, including its pinned exception.
        nightly.require_nightly_build_profile(data, allow_dry_run=True)
        separate = data.get('separate_wayland')
        generation = data.get('wayland_generation')
        require(type(separate) is bool and generation in ('LEGACY', 'UNIFIED')
                and not (separate and generation != 'LEGACY')
                and data.get('wayland_policy_sha256') == nightly.wayland_policy_hash(separate)
                and str(separate).lower() == env.get('DRF_EXPECTED_WAYLAND'), 'Nightly Wayland mismatch')
        handoff = inputs.get('main_route_plan', '')
        if handoff:
            # Main Route consumption was authenticated in resolve. Bind the
            # already verified identity, not a new admission or network fetch.
            require(data.get('source_kind') == 'main-route-plan'
                    and data.get('custom_repository_sha') == env['GITHUB_SHA']
                    and hex_value(data.get('plan_id'), 64)
                    and hex_value(data.get('build_signature'), 64)
                    and positive(str(data.get('main_route_run_id', '')))
                    and positive(str(data.get('main_route_run_attempt', '')))
                    and handoff == ':'.join(str(data[k]) for k in ('main_route_run_id', 'main_route_run_attempt', 'plan_id')),
                    'Main Route discovery mismatch')
            source = {k: data[k] for k in ('plan_id', 'main_route_run_id', 'main_route_run_attempt', 'build_signature')}
            source['kind'] = 'main-route-plan'
        elif data.get('source_kind') == 'stable-probe':
            require(inputs.get('stable_probe') == data.get('probe_tag') and inputs.get('expected_sha') == sha,
                    'Stable probe dispatch mismatch')
            source = dict(kind='stable-probe', **nightly.head_context(data))
        elif data.get('source_kind') == 'upstream-head':
            require(not inputs.get('official_run_id') and inputs.get('expected_sha') in (None,'',sha),
                    'Nightly HEAD dispatch mismatch')
            source = dict(kind='upstream-head', **nightly.head_context(data))
        else:
            require(not data.get('source_kind') and positive(str(data.get('official_run_id', '')))
                    and (not inputs.get('official_run_id') or str(data['official_run_id']) == str(inputs['official_run_id']))
                    and (not inputs.get('expected_sha') or inputs['expected_sha'] == sha), 'official Nightly run mismatch')
            source = {'kind': 'official-nightly', 'official_run_id': str(data['official_run_id'])}
    recipe_files = RECIPE_FILES
    if channel == 'stable' and 'dry_run_admission' in source:
        recipe_files += ('scripts/build/stable_dryrun_admission.py',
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
                         'scripts/build/macos.sh')
    recipes = {name: hashlib.sha256((ROOT/name).read_bytes().replace(b'\r\n', b'\n')).hexdigest() for name in recipe_files}
    plan = dict(schema='drf-release-plan-v1', purpose='ordinary-cd-dry-run-preflight',
                result='PLAN_READY', channel=channel, upstream_sha=sha, upstream_version=version,
                patchset=patch, patch_revision=meta['revision'], patch_hashes=meta['hashes'],
                custom_sha=env['GITHUB_SHA'], repository=env['GITHUB_REPOSITORY'],
                run_id=int(env['GITHUB_RUN_ID']), run_attempt=attempt,
                resolved_identity_sha256=hashlib.sha256(raw).hexdigest(), source=source,
                separate_wayland=separate, targets=planned_targets(channel, separate),
                recipe_digest=digest(recipes), native_build='NOT_RUN', toolchain_observation='NOT_CAPTURED',
                production_configuration='NOT_VERIFIED', release_eligible=False,
                production_reusable=False, cross_run_reusable=False)
    return dict(plan, plan_digest=digest(plan))


def artifact_names(channel, run, attempt):
    return (f'drf-release-plan-{run}-attempt-{attempt}',
            f'stable-build-lock-{run}-{attempt}' if channel == 'stable'
            else f'nightly-discovery-{run}-attempt-{attempt}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--channel', required=True, choices=CALLERS)
    p.add_argument('--resolved', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    args = p.parse_args()
    plan = make_plan(args.channel, args.resolved, json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n')
    if os.environ.get('GITHUB_OUTPUT'):
        artifact, resolved = artifact_names(args.channel,plan['run_id'],plan['run_attempt'])
        with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
            out.write(f"digest={plan['plan_digest']}\nartifact={artifact}\nresolved_artifact={resolved}\n")
    print('DRF Release Dry-run plan ready; native build and production configuration not verified')


if __name__ == '__main__':
    main()
