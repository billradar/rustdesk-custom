#!/usr/bin/env python3
"""Native Windows ARM64 recipe and exact-source Flutter 3.44 bridge gates."""
import argparse, hashlib, json, os, shutil, struct, subprocess, sys
from pathlib import Path
import yaml
from scripts.build.build_adapter import check as baseline
from scripts.build import nightly_head
ROOT = Path(__file__).resolve().parents[2]
PATCH = '.github/patches/apply_flutter_3.44_source_patches.sh'
BRIDGE_FILES = ['src/bridge_generated.rs', 'src/bridge_generated.io.rs',
 'flutter/lib/generated_bridge.dart', 'flutter/lib/generated_bridge.freezed.dart',
 'flutter/macos/Runner/bridge_generated.h', 'flutter/ios/Runner/bridge_generated.h']
# Historical receipt schema remains valid for previously reviewed recipes.
TRANSFORMS = ['flutter/lib/common.dart', 'flutter/pubspec.yaml']
LOCKED_SOURCE = '7c980dfa24fedfc700df196adfe2d6db1912a7d8'
# Test-only successor; the production check still binds LOCKED_SOURCE.
CI_STABLE_SOURCE = 'c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
LOCKED_TRANSFORM_SOURCES = frozenset((LOCKED_SOURCE, CI_STABLE_SOURCE))
LOCKED_HELPER_SHA256 = 'eac264ffd703f656c80e2aeddf3311c6fce6c4a553f63e3e77f98e3283bc32ee'
LOCKED_DIFF = '.github/patches/flutter_3.44_pubspec.lock.diff'
LOCKED_DIFF_BLOB = 'd6dd9f3d8c2ea1207619fad27cde992135dd08be'
LOCKED_TRANSFORMS = TRANSFORMS + [
    'flutter/lib/common/widgets/dialog.dart',
    'flutter/lib/desktop/pages/connection_page.dart',
    'flutter/pubspec.lock',
]


def transform_inputs(source_sha):
    """Exact-source inventory, independent of production recipe approval."""
    return list(LOCKED_TRANSFORMS if source_sha in LOCKED_TRANSFORM_SOURCES or nightly_head.active(source_sha) else TRANSFORMS)


def source_sha(tree):
    return subprocess.check_output(
        ['git', '-C', str(tree), 'rev-parse', 'HEAD'], text=True).strip()


def locked_inputs(tree, upstream_sha):
    """Validate both the helper and lock diff before running a new recipe."""
    if upstream_sha not in LOCKED_TRANSFORM_SOURCES:
        return
    if source_sha(tree) != upstream_sha or sha(Path(tree)/PATCH) != LOCKED_HELPER_SHA256:
        raise ValueError('ARM64 exact source/helper mismatch')
    raw = (Path(tree)/LOCKED_DIFF).read_bytes()
    blob = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    if blob != LOCKED_DIFF_BLOB:
        raise ValueError('ARM64 lock diff mismatch')


def receipt_inventory(receipt, upstream_sha):
    names = set(transform_inputs(upstream_sha) + BRIDGE_FILES)
    if set(receipt['before']) != names or set(receipt['after']) != names:
        raise ValueError('ARM transform inventory mismatch')
    if upstream_sha in LOCKED_TRANSFORM_SOURCES:
        if any(receipt['before'][name] == receipt['after'][name]
               for name in LOCKED_TRANSFORMS):
            raise ValueError('ARM64 incomplete locked transformation')
    return names

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def inspect(tree, *, channel='stable'):
    tree = Path(tree); p = baseline(tree, channel=channel)
    workflow = yaml.safe_load((tree/'.github/workflows/flutter-build.yml').read_text())
    row = next(r for r in workflow['jobs']['build-for-windows-flutter']['strategy']['matrix']['job'] if r['arch']=='aarch64')
    bridge = yaml.safe_load((tree/'.github/workflows/bridge.yml').read_text())
    b = next(r for r in bridge['jobs']['generate_bridge']['strategy']['matrix']['job'] if r['artifact-name']=='bridge-artifact-flutter-3.44')
    p.update(runner=row.get('os') or row.get('on') or row.get(True), target=row['target'], triplet=row['vcpkg-triplet'],
             flutter=str(workflow['env']['FLUTTER_WINDOWS_ARM_VERSION']), bridge_flutter=str(b['flutter-version']),
             patch_sha256=sha(tree/PATCH), architecture='aarch64')
    if channel == os.environ.get('BUILD_CHANNEL') and nightly_head.active():
        p['runner'] = 'windows-11-arm'
    identity = {k:p[k] for k in ('signature','runner','target','triplet','flutter','bridge_flutter','patch_sha256')}
    return p, identity

def check(tree):
    # Preserve historical Stable approval; Nightly selects its own channel.
    p, identity = inspect(tree,channel='nightly') if os.environ.get('BUILD_CHANNEL')=='nightly' else inspect(tree)
    approved = json.loads((ROOT/'metadata/build/windows-arm64-policy.json').read_text())['profiles']
    if p.get('stable_dry_run_admitted'):
        from scripts.build import stable_dryrun_admission
        stable_dryrun_admission.windows_identity(identity,source_sha(tree))
    elif p.get('nightly_dry_run_admitted'):
        from scripts.build import nightly_admission
        nightly_admission.windows_identity(identity,source_sha(tree))
    elif not nightly_head.active() and identity not in approved: raise ValueError('Unreviewed Windows ARM64/Flutter 3.44 recipe')
    if p['runner']!='windows-11-arm' or p['target']!='aarch64-pc-windows-msvc' or p['triplet']!='arm64-windows-static':
        raise ValueError('Native Windows ARM64 recipe required')
    # Legacy approved recipes can be reconstructed in a non-Git scratch tree.
    # Only the new helper identity requires an actual exact-source checkout.
    if not nightly_head.active() and p['patch_sha256'] == LOCKED_HELPER_SHA256:
        locked_inputs(tree, CI_STABLE_SOURCE if p.get('stable_dry_run_admitted') else LOCKED_SOURCE)
    return p

def pe(path, arch='aarch64'):
    b=Path(path).read_bytes(); machine={'aarch64':0xaa64,'x86_64':0x8664}[arch]
    if len(b)<64 or b[:2]!=b'MZ': raise ValueError('Missing PE header: '+Path(path).name)
    off=struct.unpack_from('<I',b,0x3c)[0]
    if off+6>len(b) or b[off:off+4]!=b'PE\0\0' or struct.unpack_from('<H',b,off+4)[0]!=machine:
        raise ValueError('Wrong Windows '+arch+' machine: '+Path(path).name)

def apply(tree):
    from scripts.build.worker import windows_bash
    shell = windows_bash(os.environ) if os.name == 'nt' else 'bash'
    subprocess.run([shell, PATCH], cwd=tree, check=True)


def bridge_info(tree):
    p=check(tree)
    info={'upstream_sha':subprocess.check_output(['git','-C',str(tree),'rev-parse','HEAD'],text=True).strip(),
          'custom_sha':os.environ['GITHUB_SHA'],'workflow_run':os.environ['GITHUB_RUN_ID'],
          'flutter':p['bridge_flutter'],'patch_sha256':p['patch_sha256'],
          'files':{n:sha(tree/n) for n in BRIDGE_FILES}}
    if info['upstream_sha']!=os.environ['UPSTREAM_EXPECTED_SHA']: raise ValueError('ARM bridge source mismatch')
    (tree/'arm64-bridge-info.json').write_text(json.dumps(info,indent=2)+'\n')

def transform(tree,bridge):
    p=check(tree); manifest=json.loads((tree/'source-manifest.json').read_text())
    info=json.loads((bridge/'arm64-bridge-info.json').read_text())
    for k,v in {'upstream_sha':manifest['upstream_sha'],'custom_sha':os.environ['GITHUB_SHA'],
                'workflow_run':os.environ['GITHUB_RUN_ID'],'flutter':p['bridge_flutter'],'patch_sha256':p['patch_sha256']}.items():
        if info.get(k)!=v: raise ValueError('ARM bridge identity mismatch: '+k)
    if set(info['files'])!=set(BRIDGE_FILES): raise ValueError('Incomplete ARM bridge inventory')
    if 'formal_validation' in manifest or manifest['upstream_sha'] != source_sha(tree):
        raise ValueError('ARM production source manifest mismatch')
    names = transform_inputs(manifest['upstream_sha']) + BRIDGE_FILES
    before={n:sha(tree/n) for n in names}
    if any(before[n]!=manifest['files'][n] for n in before): raise ValueError('ARM transformation input drift')
    apply(tree)
    for n in BRIDGE_FILES:
        if sha(bridge/n)!=info['files'][n]: raise ValueError('ARM bridge digest mismatch')
        shutil.copy2(bridge/n,tree/n)
    receipt={'profile':p,'upstream_sha':manifest['upstream_sha'],'source_manifest_sha256':sha(tree/'source-manifest.json'),
             'bridge':info,'before':before,'after':{n:sha(tree/n) for n in before}}
    receipt_inventory(receipt, manifest['upstream_sha'])
    (tree/'windows-arm64-transform.json').write_text(json.dumps(receipt,indent=2)+'\n')

def verify_transform(tree):
    p=check(tree); r=json.loads((tree/'windows-arm64-transform.json').read_text())
    manifest=json.loads((tree/'source-manifest.json').read_text())
    if r['profile']!=p or r['source_manifest_sha256']!=sha(tree/'source-manifest.json') or r['upstream_sha']!=manifest['upstream_sha']:
        raise ValueError('ARM source transformation provenance mismatch')
    if 'formal_validation' in manifest or manifest['upstream_sha'] != source_sha(tree):
        raise ValueError('ARM production source manifest mismatch')
    names=receipt_inventory(r, manifest['upstream_sha'])
    for n in names:
        if r['before'][n]!=manifest['files'][n] or r['after'][n]!=sha(tree/n): raise ValueError('ARM transformed source drift: '+n)
    for n in BRIDGE_FILES:
        if r['after'][n]!=r['bridge']['files'][n]: raise ValueError('ARM bridge/source mismatch')
    return p

def build_locked(tree):
    """Production wrapper for the locked sequence, including trusted live admission."""
    tree=Path(tree).resolve()
    manifest=json.loads((tree/'source-manifest.json').read_text())
    source=manifest.get('upstream_sha')
    live = nightly_head.active(source)
    channel = os.environ.get('BUILD_CHANNEL') if live else ('stable' if source == CI_STABLE_SOURCE else 'nightly')
    if (not isinstance(source, str) or len(source) != 40 or
            (not live and source not in LOCKED_TRANSFORM_SOURCES) or
            channel not in ('stable','nightly') or os.environ.get('BUILD_CHANNEL')!=channel
            or os.environ.get('BUILD_CONFIGURATION')!='PRODUCTION'
            or os.environ.get('RUNNER_OS')!='Windows' or os.environ.get('RUNNER_ARCH')!='ARM64'
            or os.environ.get('WINDOWS_ARCH')!='aarch64'
            or os.environ.get('UPSTREAM_EXPECTED_SHA')!=source
            or manifest.get('custom_repository_sha')!=os.environ.get('GITHUB_SHA')
            or str(manifest.get('prepare_workflow_run'))!=os.environ.get('GITHUB_RUN_ID')
            or manifest.get('client_update_identity',{}).get('channel')!=channel
            or 'formal_validation' in manifest):
        raise ValueError('ARM64 locked production worker context mismatch')
    if not live and source==CI_STABLE_SOURCE:
        from scripts.build import stable_dryrun_admission
        stable_dryrun_admission.manifest_context(manifest)
    # Live admission is still owned by the trusted Nightly/Stable Proof resolver.
    # Never replace its production transform receipt with CI fixture evidence.
    profile = verify_transform(tree)
    if live and (profile.get('nightly_head') is not True
                 or profile.get('signature') != manifest.get('build_adapter_signature')
                 or not profile.get('signature')):
        raise ValueError('ARM64 live recipe provenance mismatch')
    receipt=json.loads((tree/'windows-arm64-transform.json').read_text())
    from scripts.build import windows_arm64_native
    if live and source not in LOCKED_TRANSFORM_SOURCES:
        # A new live source must retain the reviewed native command sequence
        # and its own verified build.py digest; never relax the fixed pins.
        windows_arm64_native.build(tree,manifest,receipt['after'],live_recipe=True)
    else:
        windows_arm64_native.build(tree,manifest,receipt['after'])
    verify_transform(tree)


def validate_receipt(folder, info):
    """Revalidate the ARM build's immutable transformation evidence at fan-in."""
    r=json.loads((folder/'windows-arm64-transform.json').read_text())
    m=json.loads((folder/'source-manifest.json').read_text())
    if r['source_manifest_sha256']!=sha(folder/'source-manifest.json') or r['upstream_sha']!=info['upstream_sha']:
        raise ValueError('ARM package/source receipt mismatch')
    identity={k:r['profile'][k] for k in ('signature','runner','target','triplet','flutter','bridge_flutter','patch_sha256')}
    approved=json.loads((ROOT/'metadata/build/windows-arm64-policy.json').read_text())['profiles']
    from scripts.build import nightly_head
    if info['upstream_sha']==CI_STABLE_SOURCE and not nightly_head.active(info['upstream_sha']):
        from scripts.build import stable_dryrun_admission
        stable_dryrun_admission.validate_manifest(m,info)
        stable_dryrun_admission.windows_identity(identity,info['upstream_sha'])
        if r['profile'].get('stable_dry_run_admitted') is not True or r['profile'].get('release_eligible') is not False:
            raise ValueError('Stable Windows package lacks dry-run admission')
    elif info['upstream_sha']==LOCKED_SOURCE:
        from scripts.build import nightly_admission
        nightly_admission.validate_manifest(m,info)
        nightly_admission.windows_identity(identity,info['upstream_sha'])
        if r['profile'].get('nightly_dry_run_admitted') is not True or r['profile'].get('release_eligible') is not False:
            raise ValueError('Locked Windows package lacks dry-run admission')
    elif nightly_head.active(info['upstream_sha']):
        if (info.get('channel') != os.environ['BUILD_CHANNEL'] or r['profile'].get('nightly_head') is not True
                or identity['patch_sha256'] != m['files'].get(PATCH)
                or identity['signature'] != m['build_adapter_signature']):
            raise ValueError('Nightly ARM bridge source mismatch')
    elif identity not in approved: raise ValueError('Unreviewed packaged ARM recipe')
    for k,v in {'upstream_sha':info['upstream_sha'],'custom_sha':info['custom_repository_sha'],
                'workflow_run':str(info['workflow_run']),'flutter':r['profile']['bridge_flutter'],
                'patch_sha256':r['profile']['patch_sha256']}.items():
        if r['bridge'].get(k)!=v: raise ValueError('ARM package bridge provenance mismatch: '+k)
    if 'formal_validation' in m or m['upstream_sha'] != info['upstream_sha']:
        raise ValueError('ARM packaged production source manifest mismatch')
    receipt_inventory(r, info['upstream_sha'])
    for n in r['before']:
        if r['before'][n]!=m['files'][n]: raise ValueError('ARM package transformation source mismatch')
    for n in BRIDGE_FILES:
        if r['after'][n]!=r['bridge']['files'][n]: raise ValueError('ARM package bridge checksum mismatch')
    if info.get('engine_library_sha256')!=sha(folder/'rustdesk/flutter_windows.dll'):
        raise ValueError('ARM native engine checksum mismatch')

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('mode',choices=['profile','bridge-info','transform','verify','build-locked']);a.add_argument('tree',type=Path);a.add_argument('--bridge',type=Path);a=a.parse_args()
    if a.mode=='bridge-info': bridge_info(a.tree)
    elif a.mode=='transform': transform(a.tree,a.bridge)
    elif a.mode=='verify': verify_transform(a.tree)
    elif a.mode=='build-locked': build_locked(a.tree)
    else:
        p=check(a.tree)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as f:
                for k,v in p.items():
                    if isinstance(v,(str,int)): f.write(f'{k}={v}\n')
        print('Reviewed native Windows ARM64 recipe: PASS')
