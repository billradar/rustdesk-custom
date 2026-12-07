"""Isolated Windows ARM64 native package validation; never a release receipt."""
import argparse
import hashlib
import importlib.util
import sys
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from scripts.build import formal_validation as formal, windows_arm64 as arm
from scripts.platform import platform_adapter as adapter

SOURCE = arm.LOCKED_SOURCE
RECEIPT = 'windows-arm64-fixture-transform.json'
BRIDGE_INFO = 'macos-arm64-bridge-info.json'
SIGNATURE = '98cf15131e5c60e9f6cf59c36df49e8f94aace331b3e2e36e9f1fd77eb7fc810'
IDENTITY = dict(signature='f52672c4f2739dac6cd7881d8678e4eba3a604294dfdb721274d656cdde179d4',
                runner='windows-11-arm', target='aarch64-pc-windows-msvc',
                triplet='arm64-windows-static', flutter='3.44.9', bridge_flutter='3.44.9',
                patch_sha256=arm.LOCKED_HELPER_SHA256)


def require(ok, message):
    if not ok:
        raise ValueError('WINDOWS_ARM64_FIXTURE: '+message)


def job_context():
    marker = formal.context(SOURCE)
    require(os.environ.get('FORMAL_VALIDATION') == 'true'
            and os.environ.get('GITHUB_JOB') == 'windows-arm64-fixture'
            and os.environ.get('PLATFORM') == 'windows'
            and os.environ.get('PLATFORM_ARCH') == 'aarch64'
            and os.environ.get('WINDOWS_ARCH') == 'aarch64'
            and os.environ.get('RUNNER_OS') == 'Windows'
            and os.environ.get('RUNNER_ARCH') == 'ARM64'
            and os.environ.get('RUSTDESK_ID_SERVER') == 'test.invalid'
            and os.environ.get('VARIANT') in ('standard','sos'),
            'native isolated candidate worker required')
    return marker


def context(tree, variant=None):
    job_context()
    require(Path(tree).resolve() == Path('.work/native/source').resolve(),
            'isolated source required')
    require(variant is None or variant == os.environ['VARIANT'], 'variant mismatch')
    return formal.worker_identity(tree, variant)


def sha(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), 'missing or unsafe input: '+path.name)
    return arm.sha(path)


def read(path):
    sha(path)
    return json.loads(Path(path).read_bytes())


def profile(tree, *, pristine=True):
    tree = Path(tree)
    context(tree)
    arm.locked_inputs(tree, SOURCE)
    p, identity = arm.inspect(tree, channel='ci')
    require(identity == IDENTITY and p.get('candidate_source_sha') == SOURCE
            and p.get('ci_candidate_only') is True and p.get('stable_allowed') is False,
            'unreviewed ARM64 candidate recipe')
    if pristine:
        native, _ = adapter.inspect(tree, 'windows', 'aarch64')
        require(native['signature'] == SIGNATURE and native['runner'] == IDENTITY['runner']
                and not native['official_disabled'], 'native recipe signature drift')
    return p


def bridge_checks(info, manifest):
    require(set(info)=={'upstream_sha','custom_sha','workflow_run','flutter','patch_sha256','files'},
            'unknown dedicated bridge schema')
    require(all(info.get(k)==v for k,v in {
        'upstream_sha':SOURCE,'custom_sha':manifest['custom_repository_sha'],
        'workflow_run':str(manifest['prepare_workflow_run']),
        'flutter':IDENTITY['bridge_flutter'],'patch_sha256':IDENTITY['patch_sha256']}.items()),
        'bridge provenance mismatch')
    require(set(info['files'])==set(arm.BRIDGE_FILES)
            and all(re.fullmatch('[0-9a-f]{64}',h) for h in info['files'].values()),
            'bridge inventory mismatch')


def receipt_checks(r, manifest, manifest_sha):
    marker = formal.verify_manifest(manifest)
    require(set(r)=={'schema','release_eligible','formal_validation','variant','upstream_sha',
                    'source_manifest_sha256','identity','platform_signature','bridge','before','after'}
            and r['schema']=='windows-arm64-fixture-v1' and r['release_eligible'] is False
            and r['formal_validation']==marker and r['upstream_sha']==SOURCE
            and r['variant']==manifest['variant'] and r['source_manifest_sha256']==manifest_sha
            and r['identity']==IDENTITY and r['platform_signature']==SIGNATURE,
            'fixture receipt identity mismatch')
    names = arm.receipt_inventory(r, SOURCE)
    require(all(r['before'][n]==manifest['files'].get(n)
                and re.fullmatch('[0-9a-f]{64}',r['after'][n]) for n in names),
            'transformation inventory drift')
    bridge_checks(r['bridge'],manifest)
    require(all(r['after'][n]==r['bridge']['files'][n] for n in arm.BRIDGE_FILES),
            'transformed bridge mismatch')


def transform(tree, bridge):
    tree, bridge = Path(tree), Path(bridge)
    evidence = context(tree)
    profile(tree)
    require(not (tree/RECEIPT).exists() and not (tree/'windows-arm64-transform.json').exists(),
            'source already transformed')
    require(not bridge.is_symlink(), 'unsafe bridge directory')
    require({p.relative_to(bridge).as_posix() for p in bridge.rglob('*')
             if p.is_file() or p.is_symlink()} == set(arm.BRIDGE_FILES)|{BRIDGE_INFO},
            'unexpected dedicated bridge inventory')
    manifest = read(tree/'source-manifest.json')
    info = read(bridge/BRIDGE_INFO)
    bridge_checks(info,manifest)
    require(all(sha(bridge/n)==info['files'][n] for n in arm.BRIDGE_FILES),
            'bridge content drift')
    names = arm.transform_inputs(SOURCE)+arm.BRIDGE_FILES
    before = {n:sha(tree/n) for n in names}
    require(all(before[n]==manifest['files'].get(n) for n in names), 'prepared source drift')
    from scripts.source.prepared_source import inventory
    protected = {n:h for n,h in manifest['files'].items() if n not in names}
    arm.apply(tree)
    actual = inventory(tree)
    actual.pop('source-manifest.json', None)
    require({n:h for n,h in actual.items() if n not in names} == protected,
            'helper modified protected prepared source')
    for n in arm.BRIDGE_FILES:
        shutil.copy2(bridge/n,tree/n)
    r = dict(schema='windows-arm64-fixture-v1',release_eligible=False,
             formal_validation=evidence['formal_validation'],variant=manifest['variant'],
             upstream_sha=SOURCE,source_manifest_sha256=evidence['source_manifest_sha256'],
             identity=IDENTITY,platform_signature=SIGNATURE,bridge=info,before=before,
             after={n:sha(tree/n) for n in names})
    receipt_checks(r,manifest,sha(tree/'source-manifest.json'))
    (tree/RECEIPT).write_text(json.dumps(r,indent=2,sort_keys=True)+'\n')
    verify(tree)


def verify(tree):
    tree = Path(tree)
    p = profile(tree, pristine=False)
    manifest = read(tree/'source-manifest.json')
    r = read(tree/RECEIPT)
    receipt_checks(r,manifest,sha(tree/'source-manifest.json'))
    verify_after(tree,r['after'],'post-transform')
    return p


def verify_after(tree, expected, stage):
    changed=[n for n,h in expected.items() if sha(Path(tree)/n)!=h]
    require(not changed, stage+' source drift: '+', '.join(changed))


def locked_flutter_command(command):
    # The dedicated worker already ran pub get --enforce-lockfile.
    # Do not let the official build's implicit second pub get rewrite inputs.
    if command == 'flutter build windows --release':
        return command+' --no-pub'
    return command


# These are the three native stages of the exact pinned upstream build.py.
# In particular the virtual-display crate has its own Cargo command and cwd.
NATIVE_STAGES = (
    ('libs/virtual_display/dylib','cargo build --locked --release','virtual display Cargo'),
    ('.','cargo build --locked --features hwcodec,flutter --lib --release','main Cargo'),
    ('flutter','flutter build windows --release','Flutter'),
)


def checked_native_command(tree, expected, seen, command, original):
    if not command.startswith(('cargo build ', 'flutter build ')):
        return original(command)
    require(len(seen)<len(NATIVE_STAGES), 'extra native build command: '+command)
    relative, wanted, stage=NATIVE_STAGES[len(seen)]
    require(command==wanted and Path.cwd().resolve()==(Path(tree)/relative).resolve(),
            'unexpected '+stage+' command or directory: '+command)
    verify_after(tree,expected,'before '+stage)
    original(locked_flutter_command(command))
    verify_after(tree,expected,'after '+stage)
    seen.append(stage)


def build(tree):
    """Run the reviewed upstream build without a second dependency resolution."""
    tree=Path(tree).resolve()
    verify(tree)
    manifest=read(tree/'source-manifest.json')
    receipt=read(tree/RECEIPT)
    expected=receipt['after']
    from scripts.platform.unified_drm import BUILD_SHA256
    raw=(tree/'build.py').read_bytes()
    require(sha(tree/'build.py')==manifest['files'].get('build.py')
            and hashlib.sha256(raw.replace(b'\r\n',b'\n')).hexdigest()==BUILD_SHA256,
            'unreviewed upstream build script')
    cwd=Path.cwd()
    argv=sys.argv[:]
    seen=[]
    try:
        os.chdir(tree)
        spec=importlib.util.spec_from_file_location('upstream_windows_build',tree/'build.py')
        module=importlib.util.module_from_spec(spec)
        sys.argv=['build.py','--portable','--flutter','--skip-portable-pack','--hwcodec']
        spec.loader.exec_module(module)
        original=module.system2
        def checked(command):
            return checked_native_command(tree,expected,seen,command,original)
        module.system2=checked
        module.main()
        require(seen==[stage for _,_,stage in NATIVE_STAGES],
                'incomplete reviewed Windows native build sequence')
    finally:
        os.chdir(cwd)
        sys.argv=argv
    verify(tree)


def validate_package(folder, info):
    """Only the native test job may validate this non-production receipt."""
    job_context()
    folder=Path(folder)
    require(info.get('configuration')=='TEST ONLY' and info.get('channel')=='ci'
            and info.get('architecture')=='aarch64' and info.get('upstream_sha')==SOURCE
            and info.get('variant')==os.environ['VARIANT']
            and info.get('formal_source_evidence',{}).get('release_eligible') is False
            and not (folder/'windows-arm64-transform.json').exists(), 'package purpose mismatch')
    receipt_checks(read(folder/RECEIPT),read(folder/'source-manifest.json'),
                   sha(folder/'source-manifest.json'))
    require(info.get('engine_library_sha256')==sha(folder/'rustdesk/flutter_windows.dll'),
            'native engine digest mismatch')


def report(tree):
    from scripts.release.github import validate
    job_context()
    tree=Path(tree)
    verify(tree)
    variant=os.environ['VARIANT']
    folders=list(Path('artifacts').glob('rustdesk-*-'+variant+'-test-windows-aarch64'))
    require(len(folders)==1,'expected one native fixture bundle')
    folder=folders[0]
    info=validate(folder)
    packages=sorted((folder/'packages').iterdir())
    output=Path('.work/native/windows-arm64-report')
    output.mkdir(exist_ok=False)
    for name in (RECEIPT,'source-manifest.json'):
        shutil.copy2(folder/name,output/name)
    (output/'report.json').write_text(json.dumps(dict(
        schema='windows-arm64-fixture-package-v1',result='PASS',release_eligible=False,
        upstream_sha=SOURCE,variant=variant,architecture='aarch64',
        source_evidence=info['formal_source_evidence'],receipt_sha256=sha(folder/RECEIPT),
        packages=[dict(name=p.name,size=p.stat().st_size,sha256=sha(p)) for p in packages],
        native_architecture='PASS',msi_template='Arm64',configuration='TEST ONLY'),
        indent=2,sort_keys=True)+'\n')


def aggregate(root, output):
    marker=formal.context(SOURCE)
    root=Path(root)
    names={'supplemental-windows-arm64-'+v+'-report' for v in ('standard','sos')}
    require({p.name for p in root.iterdir()}==names,'incomplete or extra supplemental reports')
    results={}
    for v in ('standard','sos'):
        folder=root/('supplemental-windows-arm64-'+v+'-report')
        r=read(folder/'report.json')
        m=read(folder/'source-manifest.json')
        receipt_checks(read(folder/RECEIPT),m,sha(folder/'source-manifest.json'))
        require(r['schema']=='windows-arm64-fixture-package-v1' and r['result']=='PASS'
                and r['release_eligible'] is False and r['architecture']=='aarch64'
                and r['variant']==m['variant']==v and r['upstream_sha']==SOURCE
                and r['source_evidence']==dict(formal_validation=marker,
                    source_manifest_sha256=sha(folder/'source-manifest.json'),
                    variant=v,release_eligible=False)
                and r['receipt_sha256']==sha(folder/RECEIPT)
                and r['native_architecture']=='PASS' and r['msi_template']=='Arm64'
                and r['configuration']=='TEST ONLY','supplemental evidence mismatch')
        require(sorted(Path(p['name']).suffix for p in r['packages'])==['.exe','.msi']
                and all(type(p['size']) is int and p['size']>0
                        and re.fullmatch('[0-9a-f]{64}',p['sha256']) for p in r['packages']),
                'package metadata mismatch')
        results[v]=r
    require(results['standard']['source_evidence']['source_manifest_sha256'] !=
            results['sos']['source_evidence']['source_manifest_sha256'],'variants share one manifest')
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(dict(schema='windows-arm64-supplemental-v1',
        result='PASS',release_eligible=False,target_count=2,targets=results),indent=2)+'\n')
    print('Supplemental Windows ARM64: 2/2 package targets verified (no release authority)')


def main():
    a=argparse.ArgumentParser()
    a.add_argument('mode',choices=['profile','transform','verify','build','report','aggregate'])
    a.add_argument('tree',type=Path)
    a.add_argument('--bridge',type=Path)
    a.add_argument('--output',type=Path)
    args=a.parse_args()
    if args.mode=='transform':
        transform(args.tree,args.bridge)
    elif args.mode=='verify':
        verify(args.tree)
    elif args.mode=='build':
        build(args.tree)
    elif args.mode=='report':
        report(args.tree)
    elif args.mode=='aggregate':
        aggregate(args.tree,args.output)
    else:
        p=profile(args.tree)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as f:
                for k in ('rust','flutter','llvm','vcpkg','helper_commit'):
                    f.write(k+'='+p[k]+'\n')


if __name__=='__main__':
    main()
