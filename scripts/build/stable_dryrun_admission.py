"""Read-only exact-source Stable 1.5.5 CD dry-run request validation.

Exact protected-main Stable dry-run admission. No maintained Profile,
Draft, signing, publication, router, or historical artifact reuse authority.
"""
import json
import os
from pathlib import Path
import re

from scripts.build import stable_recipe_review as review

REPO = 'billradar/rustdesk-custom'
TAG = '1.5.5'
SOURCE = review.SOURCE
INPUTS = {'upstream_ref', 'release_mode', 'formal_source_sha', 'force_retry'}


def require(ok, reason):
    if not ok:
        raise ValueError('STABLE_155_DRY_RUN_ADMISSION: ' + reason)


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{40}', value) and value != '0'*40


def positive(value):
    return isinstance(value, str) and re.fullmatch(r'[1-9][0-9]*', value)


def context(env, event):
    """Validate the original dispatch envelope; no generic profile promotion."""
    require(env.get('GITHUB_ACTIONS') == 'true'
            and env.get('GITHUB_REPOSITORY') == REPO
            and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_REF_PROTECTED') == 'true'
            and env.get('GITHUB_WORKFLOW_REF') == REPO+'/.github/workflows/tag.yml@refs/heads/main'
            and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch',
            'trusted main Stable dispatch required')
    require(valid_sha(env.get('GITHUB_SHA')) and positive(env.get('GITHUB_RUN_ID'))
            and positive(env.get('GITHUB_RUN_ATTEMPT')), 'missing run identity')
    inputs = event.get('inputs') if isinstance(event, dict) else None
    require(isinstance(inputs, dict) and set(inputs) <= INPUTS | {'compatibility_proof','nightly_proof'}
            and not (inputs.get('compatibility_proof') or inputs.get('nightly_proof'))
            and inputs.get('upstream_ref') == TAG and inputs.get('release_mode') == 'dry-run'
            and inputs.get('formal_source_sha', '') == ''
            and (inputs.get('force_retry', False) is False or inputs.get('force_retry') == 'false'),
            'explicit exact-tag ordinary dry-run required')
    require(env.get('RELEASE_MODE', 'dry-run') == 'dry-run'
            and env.get('BUILD_CHANNEL', 'stable') == 'stable'
            and env.get('FORMAL_VALIDATION', 'false') == 'false'
            and env.get('INCLUDE_WAYLAND', 'false') == 'false'
            and env.get('UPSTREAM_EXPECTED_SHA', SOURCE) in ('', SOURCE)
            and not env.get('BUILD_FLAVOR'), 'worker context drift')
    return dict(custom_sha=env['GITHUB_SHA'], run_id=int(env['GITHUB_RUN_ID']),
                run_attempt=int(env['GITHUB_RUN_ATTEMPT']))


def verify_request(env, event, discovery, official_tag, official_release):
    """Compare trusted resolver/API observations with immutable reviewed identity.

    The caller must obtain tag/release observations from the official GitHub API,
    not from dispatch fields or an arbitrary receipt. No API or build is run here.
    """
    identity = context(env, event)
    record = review.read()
    require(isinstance(discovery, dict) and discovery.get('channel') == 'stable'
            and discovery.get('upstream_sha') == SOURCE and discovery.get('version') == TAG
            and discovery.get('upstream_ref') == TAG and discovery.get('upstream_tag') == TAG,
            'resolved Stable source mismatch')
    require(isinstance(official_tag, dict) and official_tag.get('ref') == 'refs/tags/'+TAG
            and isinstance(official_tag.get('object'), dict)
            and official_tag['object'].get('type') == 'commit'
            and official_tag['object'].get('sha') == SOURCE, 'official tag drift')
    require(isinstance(official_release, dict)
            and type(official_release.get('id')) is int
            and official_release['id'] == record['official_release']['id']
            and official_release.get('tag_name') == TAG
            and official_release.get('draft') is False
            and official_release.get('prerelease') is False, 'official release drift')
    return dict(schema='stable-155-dry-run-request-v1', result='REQUEST_VERIFIED_NO_BUILD_AUTHORITY',
                repository=REPO, channel='stable', upstream_sha=SOURCE, upstream_tag=TAG,
                patchset=record['patchset'], patch_revision=record['patch_revision'],
                patch_hashes=record['patch_hashes'], common_signature=record['common_signature'],
                platform_signatures=record['platform_signatures'], **identity,
                stable_allowed=False, release_eligible=False, production_signing=False,
                cross_run_reusable=False)


def event_context(sha=SOURCE, *, env=None, event=None):
    """Recheck actual dispatch in every candidate consumer."""
    env = os.environ if env is None else env
    require(sha == SOURCE, 'exact reviewed source required')
    if event is None:
        try:
            event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text(encoding='utf-8-sig'))
        except (OSError, KeyError, ValueError, TypeError) as exc:
            raise ValueError('STABLE_155_DRY_RUN_ADMISSION: missing dispatch event') from exc
    identity = context(env, event)
    review.source(sha)
    return identity


def lock_marker(sha=SOURCE, *, env=None, event=None):
    # The existing artifact selector binds the planning attempt separately.
    identity = event_context(sha, env=env, event=event)
    return marker_fields(identity)


def marker_fields(identity):
    # Comparison only. Admission always goes through event_context above.
    return dict(schema='stable-155-dry-run-lock-v1', upstream_sha=SOURCE,
                upstream_tag=TAG, official_release_id=473646319,
                patchset='v4', patch_revision=2, patch_hashes=review.PATCH_HASHES,
                custom_sha=identity['custom_sha'], run_id=identity['run_id'],
                stable_allowed=False, release_eligible=False, production_signing=False)


def annotations(sha):
    event_context(sha)
    return dict(stable_dry_run_admitted=True, ci_candidate_only=False,
                stable_allowed=False, release_eligible=False,
                platform_review_status='STABLE_155_DRY_RUN_RECIPE')


def common(candidate, profile):
    event_context(candidate.get('source_sha'))
    require(profile.get('upstream_version') == TAG
            and profile.get('signature') == candidate.get('signature') == review.COMMON,
            'common recipe signature drift')
    return dict(profile, **annotations(SOURCE))


def platform(profile, name, arch):
    event_context(profile.get('candidate_source_sha'))
    require(name in review.RUNNERS and arch in review.RUNNERS[name]
            and profile.get('platform') == name and profile.get('architecture') == arch
            and profile.get('signature') == review.PLATFORMS[name]
            and profile.get('runner') == review.RUNNERS[name][arch]
            and profile.get('official_disabled') is False, 'platform recipe drift')
    return dict(profile, **annotations(SOURCE))


def windows_identity(identity, sha):
    from scripts.build.windows_arm64_fixture import IDENTITY
    event_context(sha)
    require(identity == IDENTITY, 'Windows ARM64 dedicated recipe drift')


def mac_identity(profile):
    from scripts.build import macos_arm64_ci as ci, windows_arm64 as arm
    event_context(profile.get('candidate_source_sha'))
    expected = dict(ci.TOOLS, **dict(ci.BRIDGE_TOOLS, bridge_flutter='3.44.9'))
    expected.update(signature=review.PLATFORMS['macos'], bridge_signature=review.COMMON,
                    patch_sha256=arm.LOCKED_HELPER_SHA256, platform='macos',
                    architecture='aarch64', macos_flutter344=True,
                    stable_dry_run_admitted=True, release_eligible=False,
                    ci_candidate_only=False, stable_allowed=False)
    require(all(profile.get(k) == v for k, v in expected.items())
            and re.fullmatch(r'[0-9a-f]{64}', profile.get('source_workflow_sha256', '')),
            'Mac ARM64 dedicated recipe drift')


def mac_profile(profile):
    result = platform(profile, 'macos', 'aarch64')
    mac_identity(result)
    return result


def manifest_context(manifest):
    identity = event_context(manifest.get('upstream_sha'))
    variant = manifest.get('variant')
    require('formal_validation' not in manifest and variant in ('standard', 'sos')
            and manifest.get('client_update_identity', {}).get('channel') == 'stable'
            and manifest.get('upstream_repository') == 'rustdesk/rustdesk'
            and manifest.get('custom_repository') == REPO
            and manifest.get('upstream_version') == TAG and manifest.get('patchset') == 'v4'
            and manifest.get('build_adapter_signature') == review.COMMON
            and manifest.get('custom_repository_sha') == identity['custom_sha']
            and str(manifest.get('prepare_workflow_run')) == str(identity['run_id'])
            and manifest.get('common_patch_hash') == review.PATCH_HASHES['common']
            and manifest.get('sos_patch_hash') == (review.PATCH_HASHES['sos'] if variant == 'sos' else None),
            'production dry-run source provenance mismatch')
    return identity


def validate_manifest(manifest, info):
    identity = manifest_context(manifest)
    name = info.get('platform', '')
    if name.startswith('windows-'):
        name = 'windows'
    arch, variant = info.get('architecture'), info.get('variant')
    require(name in review.RUNNERS and arch in review.RUNNERS[name]
            and variant == manifest['variant'] and (name != 'android' or variant == 'standard')
            and info.get('configuration') == 'PRODUCTION'
            and info.get('channel') == 'stable' and info.get('upstream_sha') == SOURCE
            and info.get('upstream_version') == TAG and info.get('patchset') == 'v4'
            and info.get('common_patch_hash') == review.PATCH_HASHES['common']
            and info.get('sos_patch_hash') == (review.PATCH_HASHES['sos'] if variant == 'sos' else None)
            and info.get('custom_repository_sha') == identity['custom_sha']
            and str(info.get('build_run')) == str(identity['run_id'])
            and not info.get('formal_source_evidence') and not info.get('build_flavor'),
            'production dry-run target provenance mismatch')
    if name == 'windows':
        require(info.get('build_adapter_signature') == review.COMMON and info.get('signed') is False,
                'Windows package recipe or signing drift')
    else:
        require(info.get('platform_adapter_signature') == review.PLATFORMS[name],
                'native package recipe signature drift')
    if name == 'android':
        require(info.get('signed_status') == 'TEST SIGNED / NOT PRODUCTION SIGNED',
                'Android production signing forbidden for candidate dry-run')
