"""Exact-source macOS ARM64 Flutter 3.44 bridge and transformation receipts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from scripts.build import windows_arm64 as bridge_recipe

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT/'metadata/build/macos-arm64-policy.json'
RECEIPT = 'macos-arm64-transform.json'
BRIDGE_INFO = 'macos-arm64-bridge-info.json'
BRIDGE_FILES = bridge_recipe.BRIDGE_FILES
TRANSFORMS = bridge_recipe.TRANSFORMS
INPUTS = TRANSFORMS + BRIDGE_FILES
POLICY_KEYS = ('signature','runner','upstream_runner','target','triplet','rust','flutter','vcpkg',
               'bridge_signature','bridge_flutter','bridge_rust','cargo_expand','frb','patch_sha256','source_workflow_sha256')
# Exact substitutions in the already reviewed official Mac ARM build step.
# These are checked only after compilation; all remaining bytes must still
# hash to the immutable prepared inventory. Never ignore whole recipe files.
DEPLOYMENT_EDITS = {
    'build.py': (b'MACOSX_DEPLOYMENT_TARGET=10.14', b'MACOSX_DEPLOYMENT_TARGET=12.3'),
    'Cargo.toml': (b'osx_minimum_system_version = "10.14"', b'osx_minimum_system_version = "12.3"'),
}


def require(value, message):
    if not value:
        raise ValueError('BUILD_COMPAT: '+message)


def sha(path):
    path=Path(path)
    require(path.is_file() and not path.is_symlink(), 'Nonregular Mac ARM input: '+path.name)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    path=Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size<=(16 if path.name=='source-manifest.json' else 2)*1024*1024,
            'Missing/oversized Mac ARM receipt')
    return json.loads(path.read_bytes())


def policy():
    value=read(POLICY)
    require(set(value)=={'schema_version','profiles'} and type(value['schema_version']) is int
            and value['schema_version']==1 and type(value['profiles']) is list and value['profiles']
            and all(set(p)==set(POLICY_KEYS) and all(type(v) is str and v for v in p.values())
                    for p in value['profiles']), 'Unknown Mac ARM policy schema')
    return value


def approved(profile):
    from scripts.build import nightly_head
    if nightly_head.active() and profile.get('nightly_head') is True:
        require(profile.get('architecture') == 'aarch64' and profile.get('platform') == 'macos'
                and profile.get('flutter') == profile.get('bridge_flutter'), 'Nightly Mac bridge SDK mismatch')
        return profile
    from scripts.build import stable_dryrun_admission
    if profile.get('signature')==stable_dryrun_admission.review.PLATFORMS['macos']:
        stable_dryrun_admission.mac_identity(profile)
        return profile
    if profile.get('signature')==LOCKED_PLATFORM_SIGNATURE:
        from scripts.build import nightly_admission
        nightly_admission.mac_identity(profile)
        return profile
    approved_profiles=policy()['profiles']
    identity={key:profile.get(key) for key in POLICY_KEYS}
    if identity not in approved_profiles:
        print('BUILD_COMPAT: Unreviewed macOS ARM64/Flutter 3.44 recipe', file=sys.stderr)
        print('Observed recipe identity:', file=sys.stderr)
        for key in POLICY_KEYS:
            print('  {}: {}'.format(key, identity[key] if identity[key] is not None else '<missing>'),
                  file=sys.stderr)
        for index, approved_identity in enumerate(approved_profiles, 1):
            differences=[key for key in POLICY_KEYS if identity[key] != approved_identity[key]]
            print('Closest approved profile #{} ({} of {} fields differ):'.format(
                index, len(differences), len(POLICY_KEYS)), file=sys.stderr)
            if not differences:
                print('  No identity differences; investigate profile-purpose metadata.', file=sys.stderr)
            for key in differences:
                actual=identity[key] if identity[key] is not None else '<missing>'
                expected=approved_identity[key]
                print('  {}:'.format(key), file=sys.stderr)
                print('    approved: {}'.format(expected), file=sys.stderr)
                print('    observed: {}'.format(actual), file=sys.stderr)
        raise ValueError('Unreviewed macOS ARM64/Flutter 3.44 recipe; see field-level differences above')
    require(profile.get('platform')=='macos' and profile.get('architecture')=='aarch64'
            and profile.get('macos_flutter344') is True, 'Wrong Mac ARM recipe purpose')
    return profile


LOCKED_PLATFORM_SIGNATURE = '4d5e2bbd778390f6a81b66083c193e44b811eab887c5b21424815f1d68150bfc'


def locked_original(tree):
    """Read immutable Git recipe bytes, even after Flutter/Cargo transformations.

    Candidate recipe verification is reusable; it grants no production authority.
    """
    from scripts.build import macos_arm64_ci as candidate
    from scripts.build import nightly_recipe_review
    actual=candidate.source_sha(tree)
    require(actual==bridge_recipe.LOCKED_SOURCE and
            actual==os.environ.get('UPSTREAM_EXPECTED_SHA'),
            'locked Mac Git source drift')
    nightly_recipe_review.source(actual)
    p,job=candidate.original(tree,reviewed_source=True)
    require(p.get('candidate_source_sha')==actual and
            p.get('signature')==LOCKED_PLATFORM_SIGNATURE,
            'locked Mac original recipe mismatch')
    return p,job


def locked_production_profile(p):
    # Approval remains a separate policy check. A successful candidate recipe
    # review, or a CI receipt, must never authorize this production path.
    require(os.environ.get('BUILD_CHANNEL')=='nightly' and
            os.environ.get('UPSTREAM_EXPECTED_SHA')==bridge_recipe.LOCKED_SOURCE and
            p.get('candidate_source_sha')==bridge_recipe.LOCKED_SOURCE and
            p.get('signature')==LOCKED_PLATFORM_SIGNATURE and
            p.get('ci_candidate_only') is True and p.get('stable_allowed') is False,
            'locked Mac recipe requires exact Nightly production context')
    approved(p)
    return dict(p,ci_candidate_only=False,nightly_dry_run_admitted=True,
                release_eligible=False,platform_review_status='NIGHTLY_DRY_RUN_RECIPE')


def check_profile(tree, profile):
    if profile.get('nightly_head') is True:
        bridge=bridge_recipe.check(tree)
        return approved(dict(profile, macos_flutter344=True, bridge_signature=bridge['signature'],
            source_workflow_sha256=sha(Path(tree)/'.github/workflows/flutter-build.yml'),
            **{k:bridge[k] for k in ('bridge_flutter','bridge_rust','cargo_expand','frb','patch_sha256')}))
    from scripts.build import stable_dryrun_admission
    if profile.get('signature')==stable_dryrun_admission.review.PLATFORMS['macos']:
        from scripts.build import macos_arm64_ci as candidate
        from scripts.platform.platform_adapter import _ci_platform_candidate
        stable_dryrun_admission.event_context(candidate.source_sha(tree))
        original_profile,_=candidate.original(tree,reviewed_source=True)
        live=candidate.check_profile(tree,_ci_platform_candidate(tree,dict(profile),'macos','aarch64'))
        require(all(live.get(k)==original_profile.get(k) for k in POLICY_KEYS),
                'Stable Mac live recipe differs from immutable Git source')
        return stable_dryrun_admission.mac_profile(original_profile)
    if profile.get('signature')==LOCKED_PLATFORM_SIGNATURE:
        from scripts.build import macos_arm64_ci as candidate
        from scripts.platform.platform_adapter import _ci_platform_candidate
        # Check both the live pristine recipe and its independently reconstructed
        # Git identity. The policy gate below remains closed until admission.
        original_profile,_=locked_original(tree)
        live=candidate.check_profile(tree,_ci_platform_candidate(
            tree,dict(profile),'macos','aarch64'))
        require(all(live.get(k)==original_profile.get(k) for k in POLICY_KEYS),
                'locked Mac live recipe differs from immutable Git source')
        return locked_production_profile(original_profile)
    # Reuse the already reviewed official Linux bridge generator policy, never
    # a Windows binary or Windows package transformation receipt.
    bridge=bridge_recipe.check(tree)
    profile=dict(profile,macos_flutter344=True,bridge_signature=bridge['signature'],
                 source_workflow_sha256=sha(Path(tree)/'.github/workflows/flutter-build.yml'),
                 **{k:bridge[k] for k in ('bridge_flutter','bridge_rust','cargo_expand','frb','patch_sha256')})
    return approved(profile)


def production_transform_inputs(sha):
    """Source-bound inventory; selecting it never grants recipe approval."""
    return bridge_recipe.transform_inputs(sha)


def production_inputs(profile, manifest):
    approved(profile)
    from scripts.build import nightly_head
    if nightly_head.active(manifest.get('upstream_sha')) and profile.get('nightly_head') is True:
        require('formal_validation' not in manifest and manifest['client_update_identity']['channel']==os.environ['BUILD_CHANNEL']
                and profile['patch_sha256']==manifest['files'][bridge_recipe.PATCH]
                and profile['bridge_signature']==manifest['build_adapter_signature']
                and profile['source_workflow_sha256']==manifest['files']['.github/workflows/flutter-build.yml'],
                'Nightly Mac recipe manifest mismatch')
        return production_transform_inputs(manifest['upstream_sha'])+BRIDGE_FILES
    if manifest.get('upstream_sha')==bridge_recipe.CI_STABLE_SOURCE:
        from scripts.build import stable_dryrun_admission
        stable_dryrun_admission.manifest_context(manifest)
        stable_dryrun_admission.mac_identity(profile)
        require(profile['patch_sha256']==manifest['files'].get(bridge_recipe.PATCH)
                and profile['source_workflow_sha256']==manifest['files'].get('.github/workflows/flutter-build.yml'),
                'Stable Mac production recipe manifest mismatch')
        return production_transform_inputs(manifest['upstream_sha'])+BRIDGE_FILES
    require('formal_validation' not in manifest and
            not profile.get('ci_candidate_only') and
            (profile.get('release_eligible') is not False or
             (profile.get('nightly_dry_run_admitted') is True and
              manifest.get('upstream_sha')==bridge_recipe.LOCKED_SOURCE)),
            'CI or formal Mac recipe cannot acquire production receipt')
    sha=manifest['upstream_sha']
    if sha == bridge_recipe.LOCKED_SOURCE:
        from scripts.build import macos_arm64_ci as candidate
        require(manifest.get('client_update_identity',{}).get('channel')=='nightly'
                and profile.get('signature')=='4d5e2bbd778390f6a81b66083c193e44b811eab887c5b21424815f1d68150bfc'
                and profile.get('bridge_signature')=='f52672c4f2739dac6cd7881d8678e4eba3a604294dfdb721274d656cdde179d4'
                and profile.get('patch_sha256')==bridge_recipe.LOCKED_HELPER_SHA256
                and all(profile.get(k)==v for k,v in candidate.TOOLS.items())
                and all(profile.get(k)==v for k,v in dict(candidate.BRIDGE_TOOLS,bridge_flutter='3.44.9').items()),
                'locked Mac production recipe/source identity mismatch')
        require(profile['patch_sha256']==manifest['files'].get(bridge_recipe.PATCH)
                and profile['source_workflow_sha256']==manifest['files'].get('.github/workflows/flutter-build.yml'),
                'locked Mac production recipe manifest mismatch')
    else:
        require(profile.get('patch_sha256')!=bridge_recipe.LOCKED_HELPER_SHA256,
                'locked Mac helper requires exact source')
    return production_transform_inputs(sha)+BRIDGE_FILES


def formal_transform_inputs(sha):
    from scripts.build import formal_validation as formal, macos_arm64_ci as candidate
    return bridge_recipe.transform_inputs(sha) if sha in formal.CANDIDATE_VERSIONS else list(candidate.TRANSFORMS)


def review_profile(tree, profile):
    """Review the newer dedicated Bridge and exact three-file transformation.

    The Windows ARM64 policy is not authority for this Mac recipe. Reuse the
    candidate's pinned official inputs, but do not issue a production receipt.
    """
    from scripts.build import formal_validation as formal, macos_arm64_ci as candidate, recipe_admission
    actual=candidate.source_sha(tree)
    if actual in formal.CANDIDATE_VERSIONS:
        profile = formal.platform_profile(profile, 'macos', 'aarch64')
    else:
        require(profile.get('production_recipe_approved') is True and profile.get('release_eligible') is False,
                'Mac formal review admission missing')
        require(profile.get('recipe_admission_source_sha')==actual,'Mac review source mismatch')
        recipe_admission.check_platform(profile,'macos','aarch64')
    reviewed=candidate.check_profile(tree,profile)
    return dict(reviewed,reviewed_transform_inputs=formal_transform_inputs(actual),
                reviewed_bridge_inputs=list(candidate.BRIDGE_FILES),
                production_receipt_qualified=False)


def formal_original(tree):
    from scripts.build import formal_validation as formal, macos_arm64_ci as candidate, recipe_admission
    formal.context(candidate.source_sha(tree))
    p,job=candidate.original(tree,reviewed_source=True)
    p=formal.platform_profile(p,'macos','aarch64')
    return dict(p,reviewed_transform_inputs=formal_transform_inputs(candidate.source_sha(tree)),
                reviewed_bridge_inputs=list(candidate.BRIDGE_FILES),production_receipt_qualified=False),job


def formal_approved(p,manifest):
    from scripts.build import formal_validation as formal, macos_arm64_ci as candidate
    marker=formal.verify_manifest(manifest)
    sha=manifest['upstream_sha']
    if sha in formal.CANDIDATE_VERSIONS:
        require('production_recipe_approved' not in p and p.get('ci_candidate_only') is True,
                'Mac CI fixture cannot claim production approval')
        tools=dict(candidate.BRIDGE_TOOLS,bridge_flutter='3.44.9')
        bridge_signature=formal.candidate_signature(sha)
    else:
        require(p.get('recipe_admission_source_sha')==sha and
                p.get('production_recipe_approved') is True,
                'Mac formal recipe approval mismatch')
        tools=candidate.BRIDGE_TOOLS
        bridge_signature=candidate.BRIDGE_SIGNATURE
    transforms=formal_transform_inputs(sha)
    require(p.get('candidate_source_sha')==sha and p.get('release_eligible') is False and
            p.get('production_receipt_qualified') is False and p.get('stable_allowed') is False and
            p.get('platform')=='macos' and p.get('architecture')=='aarch64' and
            p.get('macos_flutter344') is True and p.get('bridge_signature')==bridge_signature and
            all(p.get(k)==v for k,v in (candidate.TOOLS|tools).items()) and
            p.get('reviewed_transform_inputs')==transforms and
            p.get('reviewed_bridge_inputs')==list(candidate.BRIDGE_FILES) and
            p.get('patch_sha256')==manifest['files'].get(bridge_recipe.PATCH) and
            p.get('source_workflow_sha256')==manifest['files'].get('.github/workflows/flutter-build.yml'),
            'Formal Mac ARM recipe/source identity mismatch')
    formal.platform_profile(p,'macos','aarch64')
    return marker,transforms+list(candidate.BRIDGE_FILES)


def normalized_profile(p):
    from scripts.build.recipe_admission import serialize_report
    return json.loads(serialize_report(p))


def profile(tree, *, formal_validation=False):
    from scripts.platform.platform_adapter import check
    if formal_validation:
        from scripts.build import formal_validation as formal, macos_arm64_ci as candidate
        sha = candidate.source_sha(tree)
        formal.context(sha)
        if sha in formal.CANDIDATE_VERSIONS:
            from scripts.platform.platform_adapter import inspect, _ci_platform_candidate
            p, _ = inspect(tree, 'macos', 'aarch64')
            return review_profile(tree, _ci_platform_candidate(tree, p, 'macos', 'aarch64'))
        return check(tree,'macos','aarch64',channel='stable',recipe_review=True)[0]
    return check(tree,'macos','aarch64')[0]


def original(tree):
    """Reconstruct only reviewed recipe inputs from this tree's exact Git HEAD.

    pubspec is deliberately transformed on the worker. Its modified bytes may
    never be used to silently select a different approved recipe.
    """
    from scripts.platform.platform_adapter import FILES, check
    from scripts.build.build_adapter import CRITICAL_FILES
    tree=Path(tree)
    actual=subprocess.check_output(['git','-C',str(tree),'rev-parse','HEAD'],text=True).strip()
    require(actual==os.environ['UPSTREAM_EXPECTED_SHA'], 'Mac ARM Git source drift')
    from scripts.build import nightly_head
    if actual==bridge_recipe.CI_STABLE_SOURCE and not nightly_head.active(actual):
        from scripts.build import macos_arm64_ci as candidate, stable_dryrun_admission
        stable_dryrun_admission.event_context(actual)
        p,job=candidate.original(tree,reviewed_source=True)
        return stable_dryrun_admission.mac_profile(p),job
    if actual==bridge_recipe.LOCKED_SOURCE:
        p,job=locked_original(tree)
        return locked_production_profile(p),job
    paths=set(FILES+CRITICAL_FILES+['.github/workflows/flutter-build.yml',bridge_recipe.PATCH])
    with tempfile.TemporaryDirectory(prefix='macos-arm64-recipe-') as tmp:
        root=Path(tmp)
        for name in sorted(paths):
            raw=subprocess.check_output(['git','-C',str(tree),'show','HEAD:'+name])
            dest=root/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(raw)
        result=check(root,'macos','aarch64')
    require(result[0].get('macos_flutter344') is True, 'Legacy source cannot acquire a Mac ARM receipt')
    return result


def verify_sdk(profile):
    require(os.environ.get('RUNNER_OS')=='macOS' and os.environ.get('RUNNER_ARCH')=='ARM64',
            'Native Mac ARM runner required')
    sdk=json.loads(subprocess.check_output(['flutter','--version','--machine'],text=True))
    require(sdk.get('frameworkVersion')==profile['flutter'], 'Mac ARM Flutter SDK mismatch')


def bridge_info(tree, *, formal_validation=False):
    if formal_validation:
        p,_=formal_original(tree)
        info={'upstream_sha':p['candidate_source_sha'],'custom_sha':os.environ['GITHUB_SHA'],
              'workflow_run':os.environ['GITHUB_RUN_ID'],'flutter':p['bridge_flutter'],
              'patch_sha256':p['patch_sha256'],'files':{n:sha(Path(tree)/n) for n in BRIDGE_FILES}}
        (Path(tree)/BRIDGE_INFO).write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
        return
    p,_=original(tree)
    if p.get('candidate_source_sha') in bridge_recipe.LOCKED_TRANSFORM_SOURCES:
        # A dedicated Mac Bridge is independently source-bound. Do not require
        # the Windows package policy or reuse its production receipt.
        tree=Path(tree)
        info={'upstream_sha':p['candidate_source_sha'],'custom_sha':os.environ['GITHUB_SHA'],
              'workflow_run':os.environ['GITHUB_RUN_ID'],'flutter':p['bridge_flutter'],
              'patch_sha256':p['patch_sha256'],'files':{n:sha(tree/n) for n in BRIDGE_FILES}}
        (tree/BRIDGE_INFO).write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
        return
    bridge_recipe.bridge_info(tree)
    src=Path(tree)/'arm64-bridge-info.json';info=read(src)
    require(info['flutter']==p['bridge_flutter'] and info['patch_sha256']==p['patch_sha256'],
            'Mac bridge generator recipe mismatch')
    src.rename(Path(tree)/BRIDGE_INFO)


def verify_bridge(info, p, manifest):
    require(set(info)=={'upstream_sha','custom_sha','workflow_run','flutter','patch_sha256','files'},
            'Unknown Mac bridge schema')
    for key,value in {'upstream_sha':manifest['upstream_sha'],
                      'custom_sha':manifest['custom_repository_sha'],
                      'workflow_run':str(manifest['prepare_workflow_run']),
                      'flutter':p['bridge_flutter'],'patch_sha256':p['patch_sha256']}.items():
        require(info.get(key)==value, 'Mac bridge provenance mismatch: '+key)
    require(set(info['files'])==set(BRIDGE_FILES), 'Incomplete Mac bridge inventory')


def transform(tree, bridge, *, formal_validation=False):
    tree,bridge=Path(tree),Path(bridge)
    if formal_validation:
        p=profile(tree,formal_validation=True)
    else:
        p=profile(tree);approved(p)
    verify_sdk(p)
    require(not (tree/RECEIPT).exists() and not (tree/'macos-arm64-ci-transform.json').exists(), 'Mac source was already transformed')
    require(not bridge.is_symlink(), 'Symlinked Mac bridge directory')
    inventory={p.relative_to(bridge).as_posix() for p in bridge.rglob('*') if p.is_file() or p.is_symlink()}
    require(inventory==set(BRIDGE_FILES)|{BRIDGE_INFO}, 'Unexpected Mac bridge artifact inventory')
    manifest=read(tree/'source-manifest.json');info=read(bridge/BRIDGE_INFO)
    require(manifest['upstream_sha']==os.environ['UPSTREAM_EXPECTED_SHA']
            and manifest['custom_repository_sha']==os.environ['GITHUB_SHA']
            and str(manifest['prepare_workflow_run'])==os.environ['GITHUB_RUN_ID']
            and manifest['variant'] in ('standard','sos'), 'Mac transformation source context mismatch')
    if formal_validation:
        marker,inputs=formal_approved(p,manifest)
        expected,_=formal_original(tree)
        require(normalized_profile(p)==normalized_profile(expected),'Formal Mac recipe differs from exact Git source')
    else:
        require('formal_validation' not in manifest,'Formal source cannot acquire production receipt')
        inputs=production_inputs(p,manifest)
        if manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES:
            bridge_recipe.locked_inputs(tree,manifest['upstream_sha'])
    verify_bridge(info,p,manifest)
    before={name:sha(tree/name) for name in inputs}
    require(all(before[n]==manifest['files'].get(n) for n in inputs), 'Mac transformation input drift')
    require(all(sha(bridge/n)==info['files'][n] for n in BRIDGE_FILES), 'Mac bridge content drift')
    bridge_recipe.apply(tree)
    if formal_validation or manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES:
        transforms=p['reviewed_transform_inputs'] if formal_validation else production_transform_inputs(manifest['upstream_sha'])
        require(all(sha(tree/n)!=before[n] for n in transforms),
                'Incomplete Mac transformation')
    for name in BRIDGE_FILES:
        shutil.copy2(bridge/name,tree/name)
    receipt={'schema_version':1,'profile':p,'upstream_sha':manifest['upstream_sha'],
             'variant':manifest['variant'],'source_manifest_sha256':sha(tree/'source-manifest.json'),
             'bridge':info,'before':before,'after':{name:sha(tree/name) for name in inputs}}
    if formal_validation:
        receipt.update(schema_version=2,profile=normalized_profile(p),formal_validation=marker,release_eligible=False)
    if not formal_validation and (p.get('nightly_head') or manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES):
        receipt['profile']=normalized_profile(p)
    (tree/RECEIPT).write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
    if formal_validation:verified(tree,formal_validation=True)
    else:verified(tree)


def receipt_checks(receipt, manifest, manifest_sha, *, formal_validation=False):
    fields={'schema_version','profile','upstream_sha','variant','source_manifest_sha256','bridge','before','after'}
    if formal_validation:
        require(set(receipt)==fields|{'formal_validation','release_eligible'} and
                type(receipt['schema_version']) is int and receipt['schema_version']==2 and
                receipt['release_eligible'] is False,'Unknown formal Mac transformation schema')
        p=receipt['profile'];marker,inputs=formal_approved(p,manifest)
        require(receipt['formal_validation']==marker,'Formal Mac receipt approval drift')
    else:
        require(set(receipt)==fields and type(receipt['schema_version']) is int and
                receipt['schema_version']==1 and 'formal_validation' not in manifest,
                'Unknown Mac transformation schema or formal validation receipt')
        p=receipt['profile'];inputs=production_inputs(p,manifest)
    require(receipt['source_manifest_sha256']==manifest_sha
            and receipt['upstream_sha']==manifest['upstream_sha']
            and receipt['variant']==manifest['variant'], 'Mac source receipt identity mismatch')
    require(set(receipt['before'])==set(inputs) and set(receipt['after'])==set(inputs),
            'Mac transformation inventory mismatch')
    require(all(receipt['before'][n]==manifest['files'].get(n) for n in inputs),
            'Mac transformation before-state mismatch')
    if formal_validation or manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES:
        transforms=p['reviewed_transform_inputs'] if formal_validation else production_transform_inputs(manifest['upstream_sha'])
        require(all(receipt['before'][n]!=receipt['after'][n] for n in transforms),
                'Incomplete Mac transformation receipt')
    verify_bridge(receipt['bridge'],p,manifest)
    require(all(receipt['after'][n]==receipt['bridge']['files'][n] for n in BRIDGE_FILES),
            'Mac transformed bridge mismatch')
    return p


def protected_digest(tree, name, *, post_build=False):
    path=Path(tree)/name;digest=sha(path)
    if post_build and name in DEPLOYMENT_EDITS:
        before,after=DEPLOYMENT_EDITS[name];raw=path.read_bytes()
        require(raw.count(after)==1, 'Mac protected recipe deployment target drift: '+name)
        digest=hashlib.sha256(raw.replace(after,before)).hexdigest()
    return digest


def verified(tree, *, post_build=False, formal_validation=False):
    tree=Path(tree);receipt=read(tree/RECEIPT);manifest=read(tree/'source-manifest.json')
    p=receipt_checks(receipt,manifest,sha(tree/'source-manifest.json'),formal_validation=formal_validation)
    require(manifest['upstream_sha']==os.environ['UPSTREAM_EXPECTED_SHA']
            and manifest['custom_repository_sha']==os.environ['GITHUB_SHA']
            and str(manifest['prepare_workflow_run'])==os.environ['GITHUB_RUN_ID'],
            'Mac receipt belongs to another worker context')
    if formal_validation:
        original_profile,job=formal_original(tree);expected=normalized_profile(original_profile)
        inputs=p['reviewed_transform_inputs']+BRIDGE_FILES
    else:
        expected,job=original(tree);inputs=production_inputs(p,manifest)
        if expected.get('nightly_head') or manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES:
            original_profile=expected;expected=normalized_profile(expected)
    require(p==expected, 'Mac receipt differs from exact official recipe')
    for name in inputs:
        require(receipt['after'][name]==sha(tree/name), 'Mac transformed source drift: '+name)
    from scripts.platform.platform_adapter import FILES
    protected = set(FILES+['.github/workflows/flutter-build.yml',bridge_recipe.PATCH])-set(inputs)
    if manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES:
        from scripts.build import macos_arm64_ci as candidate
        protected.update(candidate.recipe_blobs(manifest['upstream_sha']))
    for name in protected:
        digest=protected_digest(tree,name,post_build=post_build)
        require(digest==manifest['files'].get(name), 'Mac protected recipe input drift: '+name)
    verify_sdk(p)
    # Preserve upstream YAML matrix key types for recipe rendering.
    return (original_profile if formal_validation or p.get('nightly_head') or manifest['upstream_sha'] in bridge_recipe.LOCKED_TRANSFORM_SOURCES else p),job


def requires_receipt(info, manifest):
    # A worker cannot evade the new gate by clearing its opt-in flag or claiming
    # an older SDK/signature. The immutable prepared workflow bytes also bind it.
    policies=policy()['profiles']
    signature=info.get('platform_adapter_signature',info.get('signature'))
    sdk=info.get('build_toolchain',{}).get('flutter',info.get('flutter',''))
    return (manifest.get('upstream_sha') in bridge_recipe.LOCKED_TRANSFORM_SOURCES
            or info.get('macos_flutter344') is True or sdk.startswith('3.44.')
            or any(signature==p['signature'] or manifest.get('files',{}).get(
                '.github/workflows/flutter-build.yml')==p['source_workflow_sha256'] for p in policies))


def validate_receipt(folder, info):
    folder=Path(folder);manifest=read(folder/'source-manifest.json')
    p=receipt_checks(read(folder/RECEIPT),manifest,sha(folder/'source-manifest.json'))
    from scripts.build import nightly_head
    if manifest['upstream_sha']==bridge_recipe.CI_STABLE_SOURCE and not nightly_head.active(manifest['upstream_sha']):
        from scripts.build import stable_dryrun_admission
        stable_dryrun_admission.validate_manifest(manifest,info)
        stable_dryrun_admission.mac_identity(p)
    elif manifest['upstream_sha']==bridge_recipe.LOCKED_SOURCE:
        from scripts.build import nightly_admission
        nightly_admission.validate_manifest(manifest,info)
        require(p.get('nightly_dry_run_admitted') is True and p.get('release_eligible') is False,
                'Locked Mac package lacks dry-run admission')
    require(info['platform']=='macos' and info['architecture']=='aarch64'
            and info.get('macos_flutter344') is True and info['variant']==manifest['variant']
            and info['upstream_sha']==manifest['upstream_sha']
            and info['custom_repository_sha']==manifest['custom_repository_sha']
            and str(info['workflow_run'])==str(manifest['prepare_workflow_run'])
            and info['prepared_source_identity']==sha(folder/'source-manifest.json')
            and info['platform_adapter_signature']==p['signature'], 'Mac package receipt provenance mismatch')
    require(all(info['build_toolchain'][k]==p[k] for k in ('rust','flutter','vcpkg')),
            'Mac package toolchain mismatch')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=('profile','bridge-info','transform','verify'))
    parser.add_argument('tree',type=Path);parser.add_argument('--bridge',type=Path)
    parser.add_argument('--formal-validation',action='store_true');args=parser.parse_args()
    if args.mode=='bridge-info':bridge_info(args.tree,formal_validation=args.formal_validation)
    elif args.mode=='transform':
        require(args.bridge is not None,'Mac bridge input required');transform(args.tree,args.bridge,formal_validation=args.formal_validation)
    elif args.mode=='verify':
        verified(args.tree,formal_validation=args.formal_validation)
        print('Mac source and bridge receipt: PASS')
    else:
        p=profile(args.tree,formal_validation=args.formal_validation);required=p.get('macos_flutter344') is True
        outputs={'required':str(required).lower()}
        if required:outputs.update({k:p[k] for k in ('flutter','bridge_flutter','bridge_rust','cargo_expand','frb')})
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as stream:
                for key,value in outputs.items():stream.write(key+'='+str(value)+'\n')
        print('Reviewed Mac ARM bridge requirement: '+outputs['required'])


if __name__=='__main__':main()
