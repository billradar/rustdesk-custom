#!/usr/bin/env python3
"""Run-bound source artifacts with public branding; no production credentials injected."""
import argparse, datetime, hashlib, json, os, re, shutil, subprocess, tarfile
from pathlib import Path, PurePosixPath
from scripts.upstream.patchsets import patch_hash, verify, require_active
from scripts.validation.compatibility import contracts
from scripts.build.build_adapter import check
from scripts.ci import bfp_intel_identity
ROOT=Path(__file__).resolve().parents[2]

def git(tree,*args):return subprocess.check_output(['git','-C',str(tree),*args],text=True).strip()
def run(*args):subprocess.run(list(map(str,args)),check=True)
def inventory(tree):
    result={}
    for p in sorted(tree.rglob('*')):
        relative=p.relative_to(tree)
        if '.git' in relative.parts:continue
        if p.is_symlink():result[relative.as_posix()]={'symlink':os.readlink(p)}
        elif p.is_file():result[relative.as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
    return result

def verify_tree(tree,variant,sha,patchset,custom_sha,run_id,*,formal_validation=False):
    require_active(patchset)
    manifest=json.loads((tree/'source-manifest.json').read_text(encoding='utf-8'))
    if manifest.get('patch_source_sha') != os.environ.get('NIGHTLY_PATCH_SHA'):
        raise ValueError('Prepared patch source differs from the pinned commit')
    if formal_validation:
        from scripts.build.formal_validation import verify_manifest
        verified = verify_manifest(manifest)
        if verified['schema'] == 'formal-bfp-intel-source-v1':
            if variant != verified['intel_experiment']['variant']:
                raise ValueError('Intel source variant differs from the experiment')
            if custom_sha != verified['custom_repository_sha']:
                raise ValueError('Intel source custom SHA differs from the experiment')
    elif 'formal_validation' in manifest:
        raise ValueError('Formal validation source cannot enter a release worker')
    expected={'variant':variant,'upstream_sha':sha,'patchset':patchset,'custom_repository_sha':custom_sha,
              'prepare_workflow_run':str(run_id),'upstream_repository':'rustdesk/rustdesk'}
    for k,v in expected.items():
        if manifest.get(k)!=v:raise ValueError('Prepared source provenance mismatch: '+k)
    if manifest['common_patch_hash']!=patch_hash('common',patchset):raise ValueError('Common source patch identity mismatch')
    if manifest['sos_patch_hash']!=(patch_hash('sos',patchset) if variant=='sos' else None):raise ValueError('SOS source patch identity mismatch')
    if git(tree,'rev-parse','HEAD')!=sha:raise ValueError('Prepared git source SHA mismatch')
    actual=inventory(tree);actual.pop('source-manifest.json',None)
    if actual!=manifest['files']:raise ValueError('Prepared source file inventory mismatch')
    identity_path=tree/'src/custom_update/build.json'
    if not identity_path.is_file():raise ValueError('Client update identity missing')
    update_identity=json.loads(identity_path.read_text(encoding='utf-8'))
    from scripts.upstream.patchsets import require_selection
    require_selection(manifest['upstream_version'], patchset, update_identity['channel'], source_sha=sha)
    if update_identity!=manifest.get('client_update_identity'):
        raise ValueError('Client update identity differs from prepared-source manifest')
    if any(update_identity[k]!=manifest[v] for k,v in
           [('repository','custom_repository'),('version','upstream_version'),('upstream_sha','upstream_sha'),
            ('variant','variant'),('build_run','prepare_workflow_run')]):
        raise ValueError('Client update identity differs from build provenance')
    from scripts.source.branding import load as load_branding
    branding_path=tree/'branding.json'
    if not branding_path.is_file() or hashlib.sha256(branding_path.read_bytes()).hexdigest()!=manifest.get('branding_sha256'):
        raise ValueError('Branding snapshot differs from prepared-source identity')
    load_branding(branding_path,manifest['custom_repository'])
    if patchset in ('v3', 'v4'):
        from scripts.source.api_policy import verify as verify_api_policy
        verify_api_policy(tree, manifest.get('api_policy_sha256'), os.environ.get('RUSTDESK_API_SERVER'))
    from scripts.source.update_identity import verify_about_identity
    verify_about_identity(tree)
    contracts(tree,variant,patchset)
    from scripts.build.formal_validation import build_profile
    if not formal_validation and (update_identity['channel']=='nightly' or os.environ.get('BUILD_CHANNEL')=='nightly'):
        if update_identity['channel']!='nightly' or os.environ.get('BUILD_CHANNEL')!='nightly':
            raise ValueError('Prepared Nightly worker channel mismatch')
        profile=check(tree,channel='nightly')
    else:
        profile=build_profile(tree,sha) if formal_validation else check(tree)
    from scripts.build import stable_dryrun_admission as admission
    from scripts.build import nightly_head
    if manifest.get('upstream_sha')==admission.SOURCE and not nightly_head.active(manifest.get('upstream_sha')) and update_identity['channel']=='stable':
        admission.manifest_context(manifest)
    if (formal_validation or nightly_head.active(sha) or update_identity['channel']=='nightly' or
            (manifest.get('upstream_sha')==admission.SOURCE and update_identity['channel']=='stable')) and profile['signature']!=manifest['build_adapter_signature']:
        raise ValueError('Formal prepared source build signature mismatch')
    if profile.get('nightly_head'):
        from scripts.platform.unified_drm import dependency_pin
        if manifest.get('libdrmtap_sha') != dependency_pin(tree, optional=True):
            raise ValueError('Prepared DRM dependency pin mismatch')
    return manifest

# Public upstream TLS integration-test key, never a deployment credential.
# Reviewed at rustdesk 1297da6d / hbb_common edefa08b; introduced in
# hbb_common 3aade011c08cb1937c903deb48a711fb0e856958 (WebSocket proxy tests).
# Only this source-relative path AND complete content digest are allowed.
PUBLIC_UPSTREAM_TEST_FIXTURES = {
    'libs/hbb_common/tests/data/websocket-key.pem':
        '95cf7a0a6890435c98bb3f644678d4fd20d80ff4a296d438a515802e233c6ec9',
}


def scan_prepared_source(tree):
    from scripts.signing.production_config import scan_bytes
    for p in tree.rglob('*'):
        relative = p.relative_to(tree)
        if not p.is_file() or '.git' in relative.parts:
            continue
        data = p.read_bytes()
        known = PUBLIC_UPSTREAM_TEST_FIXTURES.get(relative.as_posix())
        if known and hashlib.sha256(data).hexdigest() == known:
            continue
        try:
            scan_bytes(data)
        except ValueError:
            raise ValueError('Forbidden credential in prepared source file: ' + relative.as_posix()
                             + ' (value withheld)') from None


def prepare(base,output,ref,sha,name,bridge,*,formal_validation=False,intel_local_variant=None):
    if bfp_intel_identity.requested(os.environ) or intel_local_variant is not None:
        intel = bfp_intel_identity.from_env(os.environ)
        if (not intel or not formal_validation or intel_local_variant != intel['variant']
                or not ref == sha == bfp_intel_identity.SOURCE or name != 'v4'):
            raise ValueError('Intel prepare requires a local test-only variant and exact fixed source')
    verify(name)
    if git(base,'rev-parse','HEAD')!=sha or git(base,'status','--porcelain','--ignore-submodules=none'):
        raise ValueError('Prepare requires clean exact official source')
    if not re.fullmatch('[0-9a-f]{40}',sha):raise ValueError('Exact SHA required')
    formal_marker=None
    if formal_validation:
        from scripts.build.formal_validation import context
        formal_marker=context(sha)
        if name!='v4':raise ValueError('Formal validation requires v4')
    intel = (formal_marker or {}).get('intel_experiment')
    if intel or intel_local_variant is not None:
        if (not intel or intel_local_variant != intel['variant'] or
                output.absolute() != ROOT/'.work/native' or output.resolve() != output.absolute()):
            raise ValueError('Intel source stays in its local variant workspace')
        if (base.absolute() != ROOT/'.work/bfp-input/official' or base.resolve() != base.absolute()
                or bridge.absolute() != ROOT/'.work/bfp-input/bridge' or bridge.resolve() != bridge.absolute()):
            raise ValueError('Intel bridge and source must belong to the local same-run stage')
        from scripts.ci.bfp_intel_bridge import verify as verify_bridge
        verify_bridge(bridge.resolve(), intel)
    custom_sha = formal_marker['custom_repository_sha'] if formal_marker else os.environ['GITHUB_SHA']
    from scripts.build.formal_validation import build_profile
    profile=(build_profile(base,sha) if formal_validation else
             check(base,channel='nightly') if os.environ.get('BUILD_CHANNEL')=='nightly' else check(base))
    from scripts.upstream.patchsets import require_selection
    require_selection(profile['upstream_version'], name, os.environ['BUILD_CHANNEL'], source_sha=sha)
    os.environ['PATCHSET']=name
    output.mkdir(parents=True,exist_ok=False)
    common=output/'common'
    # Copies remove Git shared-object alternates; archives are standalone across runners.
    shutil.copytree(base,common,symlinks=True)
    run('bash',ROOT/'scripts/source/apply_patches.sh',common,'standard')
    api_digest = None
    if name in ('v3', 'v4'):
        from scripts.source.api_policy import apply as apply_api_policy, load as load_api_policy, resolve as resolve_api_policy
        policy_path = os.environ.get('API_POLICY_INPUT_PATH')
        policy = load_api_policy(policy_path) if policy_path else resolve_api_policy('', '')
        if formal_validation and policy != resolve_api_policy('https://api.test.invalid','https://fallback.api.test.invalid'):
            raise ValueError('Formal validation requires fictional API origins')
        api_digest = apply_api_policy(common, policy)
    for variant in ((intel_local_variant,) if intel else ('standard','sos')):
        tree=output/('source' if intel else variant)
        if intel:
            common.rename(tree)
        else:
            shutil.copytree(common,tree,symlinks=True)
        if variant=='sos':
            for p in sorted((ROOT/'patchsets'/name/'sos').glob('*.patch')):
                run('git','-C',tree,'apply','--check',p);run('git','-C',tree,'apply',p)
        contracts(tree,variant,name)
        run('python3',ROOT/'scripts/release/package.py','restore-bridge',tree,bridge)
        from scripts.source.update_identity import write_identity
        # Signing smoke tests also use the Stable build channel, but are not
        # release builds and must not invent a preflight revision.
        identity_channel=os.environ['BUILD_CHANNEL']
        if identity_channel=='stable' and os.environ.get('CLIENT_RELEASE_IDENTITY')!='true':
            identity_channel='ci'
        update_identity=write_identity(tree, repository=os.environ['GITHUB_REPOSITORY'],
                       version=profile['upstream_version'], sha=sha,
                       variant=variant, run=os.environ['GITHUB_RUN_ID'],
                       channel=identity_channel,
                       revision=os.environ.get('CLIENT_PATCH_REVISION', ''))
        from scripts.source.branding import load as load_branding, apply as apply_branding
        branding=load_branding(os.environ.get('BRANDING_INPUT_PATH'),os.environ['GITHUB_REPOSITORY'])
        if formal_validation:
            from scripts.source.branding import resolve as resolve_branding
            if branding!=resolve_branding({},os.environ['GITHUB_REPOSITORY']):
                raise ValueError('Formal validation requires default public branding')
        branding_sha256=apply_branding(tree,branding)
        scan_prepared_source(tree)
        if profile['source_sbom_requested']:
            run('syft','dir:'+str(tree),'-o','cyclonedx-json='+str(tree/'custom-source.sbom.json'))
        manifest={'upstream_repository':'rustdesk/rustdesk','upstream_ref':ref,'upstream_sha':sha,
                  'upstream_version':profile['upstream_version'],'patchset':name,
                  'common_patch_hash':patch_hash('common',name),
                  'sos_patch_hash':patch_hash('sos',name) if variant=='sos' else None,
                  'custom_repository':os.environ['GITHUB_REPOSITORY'],'custom_repository_sha':custom_sha,
                  'variant':variant,'prepare_workflow_run':os.environ['GITHUB_RUN_ID'],
                  'client_update_identity':update_identity,
                  'branding_sha256':branding_sha256,
                  'timestamp':datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  'build_adapter_signature':profile['signature'],'files':inventory(tree)}
        if profile.get('nightly_head'):
            from scripts.platform.unified_drm import dependency_pin
            manifest['libdrmtap_sha'] = dependency_pin(tree, optional=True)
        if name in ('v3', 'v4'):
            manifest['api_policy_sha256'] = api_digest
        if formal_marker is not None:manifest['formal_validation']=formal_marker
        if os.environ.get('NIGHTLY_PATCH_SHA'):
            manifest['patch_source_sha'] = os.environ['NIGHTLY_PATCH_SHA']
        (tree/'source-manifest.json').write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n', encoding='utf-8')
        verify_tree(tree,variant,sha,name,custom_sha,os.environ['GITHUB_RUN_ID'],formal_validation=formal_validation)
        if intel:
            # The experiment never creates or consumes a prepared-source archive.
            return tree
        bundle=output/('prepared-'+variant);bundle.mkdir()
        archive=bundle/'source.tar.gz'
        with tarfile.open(archive,'w:gz') as tar:tar.add(tree,arcname='source')
        shutil.copy2(tree/'source-manifest.json',bundle/'source-manifest.json')
        (bundle/'SHA256SUMS').write_text(hashlib.sha256(archive.read_bytes()).hexdigest()+'  source.tar.gz\n', encoding='utf-8')
    shutil.rmtree(common)

def unpack(bundle,destination,variant,sha,name,*,formal_validation=False):
    if bfp_intel_identity.requested(os.environ):
        raise ValueError('Intel experiment cannot consume a prepared-source artifact')
    archive=bundle/'source.tar.gz';digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    if (bundle/'SHA256SUMS').read_text(encoding='utf-8')!=digest+'  source.tar.gz\n':raise ValueError('Prepared archive checksum mismatch')
    destination.mkdir(parents=True,exist_ok=False)
    with tarfile.open(archive) as tar:
        members=tar.getmembers()
        for m in members:
            p=PurePosixPath(m.name)
            if p.is_absolute() or '..' in p.parts or not p.parts or p.parts[0]!='source':raise ValueError('Unsafe archive path')
            if m.islnk() or m.isdev() or m.isfifo():raise ValueError('Unsupported archive entry')
            if m.issym():
                resolved=(destination/m.name).parent.joinpath(m.linkname).resolve()
                if not resolved.is_relative_to(destination.resolve()):raise ValueError('Escaping source symlink')
        for m in members:
            target=(destination/m.name).resolve()
            if not target.is_relative_to(destination.resolve()):raise ValueError('Archive entry escapes through symlink')
            if m.issym() and not (destination/m.name).parent.joinpath(m.linkname).resolve().is_relative_to(destination.resolve()):
                raise ValueError('Archive symlink chain escapes')
            tar.extract(m,destination)
    tree=destination/'source'
    if (bundle/'source-manifest.json').read_bytes()!=(tree/'source-manifest.json').read_bytes():raise ValueError('Source manifest copy differs')
    verify_tree(tree,variant,sha,name,os.environ['GITHUB_SHA'],os.environ['GITHUB_RUN_ID'],formal_validation=formal_validation)
    print('Prepared source checksum/inventory/identity: PASS')
    return tree

if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='mode',required=True)
    a=sub.add_parser('prepare');a.add_argument('--base',type=Path,required=True);a.add_argument('--output',type=Path,required=True);a.add_argument('--ref',required=True);a.add_argument('--sha',required=True);a.add_argument('--patchset',required=True);a.add_argument('--bridge',type=Path,required=True)
    a=sub.add_parser('unpack');a.add_argument('--bundle',type=Path,required=True);a.add_argument('--destination',type=Path,required=True);a.add_argument('--variant',choices=['standard','sos'],required=True);a.add_argument('--sha',required=True);a.add_argument('--patchset',required=True)
    for command in sub.choices.values():command.add_argument('--formal-validation',action='store_true')
    a=p.parse_args()
    if a.mode=='prepare':prepare(a.base,a.output,a.ref,a.sha,a.patchset,a.bridge,formal_validation=a.formal_validation)
    else:unpack(a.bundle,a.destination,a.variant,a.sha,a.patchset,formal_validation=a.formal_validation)
