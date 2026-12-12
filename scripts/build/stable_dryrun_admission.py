"""Read-only exact-source Stable 1.5.5 CD dry-run request validation.

This checkpoint is not wired into release workers. A verified request is not
build, signing, Draft, publication, or historical artifact reuse authority.
"""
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
            and env.get('GITHUB_WORKFLOW_REF') == REPO+'/.github/workflows/tag.yml@refs/heads/main'
            and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch',
            'trusted main Stable dispatch required')
    require(valid_sha(env.get('GITHUB_SHA')) and positive(env.get('GITHUB_RUN_ID'))
            and positive(env.get('GITHUB_RUN_ATTEMPT')), 'missing run identity')
    inputs = event.get('inputs') if isinstance(event, dict) else None
    require(isinstance(inputs, dict) and set(inputs) <= INPUTS
            and inputs.get('upstream_ref') == TAG and inputs.get('release_mode') == 'dry-run'
            and inputs.get('formal_source_sha', '') == ''
            and (inputs.get('force_retry', False) is False or inputs.get('force_retry') == 'false'),
            'explicit exact-tag ordinary dry-run required')
    require(env.get('RELEASE_MODE', 'dry-run') == 'dry-run'
            and env.get('BUILD_CHANNEL', 'stable') == 'stable'
            and env.get('FORMAL_VALIDATION', 'false') != 'true'
            and env.get('INCLUDE_WAYLAND', 'false') == 'false', 'worker context drift')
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
