"""Explicit exact-source Nightly recipe review, never production authorization."""
import re
from pathlib import Path
from scripts.upstream import patchsets

SOURCE = '7c980dfa24fedfc700df196adfe2d6db1912a7d8'
EVIDENCE_HEAD = 'f7a45b7991212f7b8aff32b93869928256102590'
EVIDENCE_RUN = 47961398312
COMMON = 'f52672c4f2739dac6cd7881d8678e4eba3a604294dfdb721274d656cdde179d4'
PATCH_HASHES = {
    'common':'7cd6ac399f1c3e5b68bedd730c7b0dd541d5bfa10b0fe549cf0ae95b6fd81eea',
    'sos':'076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813',
}
PLATFORMS = {
    'windows': ('98cf15131e5c60e9f6cf59c36df49e8f94aace331b3e2e36e9f1fd77eb7fc810',
                {'x86_64':'windows-2022','aarch64':'windows-11-arm'}),
    'linux': ('e0088ad3904b46512dbee723259d39c34e8abad6da7f70bd04922119a03abc30',
              {'x86_64':'ubuntu-22.04','aarch64':'ubuntu-22.04-arm'}),
    'macos': ('4d5e2bbd778390f6a81b66083c193e44b811eab887c5b21424815f1d68150bfc',
              {'x86_64':'macos-26-intel','aarch64':'macos-26'}),
    'android': ('c6af6e0b7aafc65c2bd8a019ee2c3ff6fb6f1a8cb7c35ed604bff942a586d4e0',
                {'aarch64':'ubuntu-24.04','armv7':'ubuntu-24.04','x86_64':'ubuntu-24.04'}),
}
# GitHub reported these archive digests. Archive bytes were not downloaded.
AGGREGATES = {
    'base': {'id':16135948416,'attempt':2,'targets':13,
             'digest':'sha256:81179550a39370f47804960d02e8d7f90d091fe4205581e5f997a396f7c99b1f'},
    'windows_arm64': {'id':16127732581,'attempt':1,'targets':2,
                      'digest':'sha256:35daf82421463ce71488af41ecfb6ab1705a599eb6931d47d5957f3aa364792b'},
}


def require(ok, message):
    if not ok:
        raise ValueError('NIGHTLY_RECIPE_REVIEW: '+message)


def source(sha):
    require(sha==SOURCE,'exact reviewed source required')
    meta=patchsets.verify('v4')
    require(meta['revision']==2 and meta['hashes']==PATCH_HASHES,'patch content changed after native CI')
    selected=patchsets.profile_for_version('1.5.4','ci',source_sha=sha)
    require(selected['selected']=='v4' and selected['source_match'] and
            selected['compatibility_test_only'] and not selected['stable_allowed'],
            'candidate admission boundary changed')
    return sha


def annotations():
    return dict(nightly_recipe_reviewed=True,reviewed_source_sha=SOURCE,
                review_evidence_custom_sha=EVIDENCE_HEAD,review_evidence_run=EVIDENCE_RUN,
                release_eligible=False,nightly_build_admitted=False,
                stable_allowed=False,ci_candidate_only=True)


def common(candidate, profile):
    source(candidate['source_sha'])
    require(profile['upstream_version']=='1.5.4' and
            profile['signature']==candidate['signature']==COMMON,
            'common recipe signature drift')
    return dict(profile,**annotations())


def platform(profile, name, arch):
    source(profile.get('candidate_source_sha'))
    signature,runners=PLATFORMS.get(name,('',{}))
    require(arch in runners and profile['platform']==name and profile['architecture']==arch
            and profile['signature']==signature and profile['runner']==runners[arch]
            and not profile['official_disabled'], 'platform recipe drift')
    return dict(profile,**annotations())


def windows_arm(tree):
    from scripts.build import windows_arm64, windows_arm64_fixture
    from scripts.platform import platform_adapter
    source(windows_arm64.source_sha(tree))
    windows_arm64.locked_inputs(tree,SOURCE)
    p,identity=windows_arm64.inspect(tree,channel='ci')
    require(identity==windows_arm64_fixture.IDENTITY and p.get('candidate_source_sha')==SOURCE,
            'Windows ARM64 bridge/recipe mismatch')
    native,_=platform_adapter.inspect(tree,'windows','aarch64')
    native.update(candidate_source_sha=SOURCE)
    return dict(platform(native,'windows','aarch64'),dedicated_bridge=identity)


def inspect_source(tree):
    """Review the production matrix recipes without credentials or native builds."""
    from scripts.build import build_adapter, macos_arm64, macos_arm64_ci
    from scripts.platform import platform_adapter, unified_drm
    from scripts.release.qualification import plan
    tree=Path(tree)
    source(build_adapter._official_sha(tree))
    reviewed_common=build_adapter.check(tree,channel='nightly',recipe_review=True)
    profiles={}
    for name,(_,runners) in PLATFORMS.items():
        for arch in runners:
            if (name,arch)==('windows','aarch64'):
                p=windows_arm(tree)
            else:
                p,job=platform_adapter.check(tree,name,arch,channel='nightly',recipe_review=True)
                if name=='linux':
                    unified_drm.validate_recipe(tree,p,job)
                if (name,arch)==('macos','aarch64'):
                    original,_=macos_arm64_ci.original(tree,reviewed_source=True)
                    require(all(p[k]==original[k] for k in macos_arm64.POLICY_KEYS),
                            'Mac recipe differs from immutable Git source')
            require(p['release_eligible'] is False and p['nightly_build_admitted'] is False,
                    'review cannot authorize production')
            profiles[name+'-'+arch]=p
    expected={name+'-'+arch+'-'+variant
              for name,(_,runners) in PLATFORMS.items() for arch in runners
              for variant in (('standard',) if name=='android' else ('standard','sos'))}
    selected=plan('nightly')['selected']
    require({x['id'] for x in selected}==expected and len(expected)==15,
            'Nightly matrix differs from native CI evidence')
    for target in selected:
        require(profiles[target['platform']+'-'+target['arch']]['runner']==target['runner'],
                'Nightly runner drift')
    return dict(result='RECIPE_REVIEW_PASS',upstream_sha=SOURCE,common=reviewed_common,
                platforms=profiles,targets=sorted(expected),evidence=AGGREGATES,
                evidence_run=EVIDENCE_RUN,evidence_custom_sha=EVIDENCE_HEAD,
                release_eligible=False,nightly_build_admitted=False,
                production_configuration='NOT_TESTED',production_signing='NOT_TESTED')
