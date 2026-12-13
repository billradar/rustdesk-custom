"""Nightly-only exact-source production-configuration dry-run admission.

No Draft, signing, Stable admission, or automatic router authority is granted.
The immutable dispatch event must independently bind the official run and SHA.
"""
import json
import os
from pathlib import Path
import re
from scripts.build import nightly_recipe_review as review

SOURCE=review.SOURCE
REPOSITORY='billradar/rustdesk-custom'
EVIDENCE_HEAD='b9389a428325955fdfd5f5c7a4e7349f9c598f23'
EVIDENCE_RUN=47997323914
AGGREGATES={
    'base': {'id':16146920474,'targets':13,'digest':'sha256:18c92926dc478fde7d3ef9f4c4fec24af810e695c5ecf4763a32527d06d9db0d'},
    'windows_arm64': {'id':16144679459,'targets':2,'digest':'sha256:ffd01f13db30b757ba0e76a7f706a659cdb624f2dd74c15df07d1f47c829ac30'},
}
MAC_WORKFLOW_SHA256='2c89f6818319a4dff4fac0a8a13d4cbf3c57ddab649fa880997598210e29c5e8'


def require(ok,message):
    if not ok:
        raise ValueError('NIGHTLY_DRY_RUN_ADMISSION: '+message)


def require_context(sha):
    review.source(sha)
    require(os.environ.get('GITHUB_REPOSITORY')==REPOSITORY and
            os.environ.get('GITHUB_REF')=='refs/heads/main' and
            os.environ.get('GITHUB_WORKFLOW_REF')==REPOSITORY+'/.github/workflows/nightly.yml@refs/heads/main' and
            os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch',
            'trusted main Nightly dispatch required')
    require(re.fullmatch(r'[0-9a-f]{40}',os.environ.get('GITHUB_SHA','')) and
            re.fullmatch(r'[1-9][0-9]*',os.environ.get('GITHUB_RUN_ID','')),
            'missing immutable custom run identity')
    try:
        event=json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
        inputs=event['inputs']
    except (OSError,KeyError,ValueError,TypeError) as exc:
        raise ValueError('NIGHTLY_DRY_RUN_ADMISSION: missing dispatch event') from exc
    require(isinstance(inputs,dict) and inputs.get('release_mode')=='dry-run' and
            inputs.get('expected_sha')==SOURCE and
            re.fullmatch(r'[1-9][0-9]*',str(inputs.get('official_run_id',''))) and
            inputs.get('formal_source_sha','')=='' and inputs.get('stable_probe','')=='' and
            inputs.get('force_retry','false') in ('false',False) and
            inputs.get('include_wayland', False) in ('false',False),
            'explicit pinned dry-run only, no separate Wayland or force retry')
    require(os.environ.get('RELEASE_MODE','dry-run')=='dry-run' and
            os.environ.get('UPSTREAM_EXPECTED_SHA',SOURCE) in ('',SOURCE) and
            os.environ.get('BUILD_CHANNEL','nightly')=='nightly' and
            os.environ.get('FORMAL_VALIDATION','false')!='true',
            'worker channel/mode differs from dispatch')
    return str(inputs['official_run_id'])


def enabled():
    # Keep all other invocations on the original fail-closed path.
    try:
        require_context(SOURCE)
    except ValueError:
        return False
    return True


def annotations():
    require_context(SOURCE)
    return dict(nightly_dry_run_admitted=True,nightly_build_admitted=True,
                ci_candidate_only=False,stable_allowed=False,release_eligible=False,
                admission_evidence_custom_sha=EVIDENCE_HEAD,admission_evidence_run=EVIDENCE_RUN)


def common(candidate,profile):
    return dict(review.common(candidate,profile),**annotations())


def platform(profile,name,arch):
    return dict(review.platform(profile,name,arch),**annotations())


def windows_identity(identity,sha):
    from scripts.build.windows_arm64_fixture import IDENTITY
    require_context(sha)
    require(identity==IDENTITY,'Windows ARM64 dedicated recipe drift')


def mac_identity(profile):
    from scripts.build import macos_arm64_ci as ci, windows_arm64 as arm
    require_context(profile.get('candidate_source_sha'))
    expected=dict(ci.TOOLS,**dict(ci.BRIDGE_TOOLS,bridge_flutter='3.44.9'))
    expected.update(signature=review.PLATFORMS['macos'][0],bridge_signature=review.COMMON,
                    patch_sha256=arm.LOCKED_HELPER_SHA256,source_workflow_sha256=MAC_WORKFLOW_SHA256,
                    platform='macos',architecture='aarch64',macos_flutter344=True)
    require(all(profile.get(k)==v for k,v in expected.items()),'Mac ARM64 dedicated recipe drift')


def validate_manifest(manifest, info):
    require_context(manifest.get('upstream_sha'))
    require('formal_validation' not in manifest and info.get('configuration')=='PRODUCTION' and
            info.get('channel')=='nightly' and
            manifest.get('client_update_identity',{}).get('channel')=='nightly' and
            manifest.get('upstream_version')=='1.5.4' and manifest.get('patchset')=='v4' and
            manifest.get('build_adapter_signature')==review.COMMON and
            manifest.get('custom_repository_sha')==os.environ.get('GITHUB_SHA') and
            str(manifest.get('prepare_workflow_run'))==os.environ.get('GITHUB_RUN_ID') and
            manifest.get('variant')==info.get('variant') and
            manifest.get('common_patch_hash')==review.PATCH_HASHES['common'] and
            manifest.get('sos_patch_hash')==(review.PATCH_HASHES['sos'] if info.get('variant')=='sos' else None),
            'production manifest provenance mismatch')
    name=info['platform']
    if name.startswith('windows-'):
        require(info.get('build_adapter_signature')==review.COMMON,'Windows package common signature mismatch')
        name='windows'
    else:
        require(name in review.PLATFORMS and
                info.get('platform_adapter_signature')==review.PLATFORMS[name][0],
                'native package recipe signature mismatch')
    require(name in review.PLATFORMS and info.get('architecture') in review.PLATFORMS[name][1] and
            info.get('variant') in (('standard',) if name=='android' else ('standard','sos')),
            'unexpected production target')
