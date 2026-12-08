"""Exact-source Nightly gate audit. Diagnostic only; never grants admission."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import yaml

from scripts.build import build_adapter, macos_arm64, windows_arm64
from scripts.platform import platform_adapter, wayland
from scripts.release import nightly
from scripts.upstream import patchsets

SOURCE = '7c980dfa24fedfc700df196adfe2d6db1912a7d8'
ROOT = Path(__file__).resolve().parents[2]


def git(tree, *args):
    return subprocess.check_output(['git', '-C', str(tree), *args], text=True).strip()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def gate(fn):
    try:
        fn()
    except ValueError as exc:
        return {'result': 'BLOCKED', 'reason': str(exc)}
    return {'result': 'PASS'}


def simulate_dry_run_recipe_path(tree):
    """Static real-source positive/negative integration, not a real dispatch.

    Use an isolated synthetic event only inside this read-only process.
    Never upload credentials, production configuration, or package evidence.
    """
    from scripts.build import nightly_admission as admission
    from scripts.build import nightly_recipe_review as review
    inputs=dict(release_mode='dry-run',expected_sha=SOURCE,official_run_id='123',
                formal_source_sha='',force_retry='false',include_wayland='false')
    with tempfile.TemporaryDirectory(prefix='nightly-diagnostic-event-') as td:
        event=Path(td)/'event.json'
        event.write_text(json.dumps({'inputs':inputs}))
        env=dict(GITHUB_REPOSITORY=admission.REPOSITORY,GITHUB_REF='refs/heads/main',
                 GITHUB_WORKFLOW_REF=admission.REPOSITORY+'/.github/workflows/nightly.yml@refs/heads/main',
                 GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_SHA='a'*40,GITHUB_RUN_ID='123',
                 GITHUB_EVENT_PATH=str(event),BUILD_CHANNEL='nightly',RELEASE_MODE='dry-run',
                 FORMAL_VALIDATION='false',UPSTREAM_EXPECTED_SHA=SOURCE,VARIANT='standard')
        data=dict(upstream_sha=SOURCE,upstream_version='1.5.4',patchset='v4',official_run_id='123')
        with patch.dict(os.environ,env):
            require(admission.enabled(),'synthetic pinned dry-run rejected')
            nightly.require_nightly_build_profile(data,allow_dry_run=True)
            require(gate(lambda: nightly.require_nightly_build_profile(data))['result']=='BLOCKED',
                    'dry-run can enter Draft source gate')
            common=build_adapter.check(tree,channel='nightly')
            require(common['nightly_dry_run_admitted'] is True and common['release_eligible'] is False,
                    'common dry-run boundary drift')
            recipes={}
            for name,(_,runners) in review.PLATFORMS.items():
                for arch,runner in runners.items():
                    p,_=platform_adapter.check(tree,name,arch,channel='nightly')
                    require(p.get('nightly_dry_run_admitted') is True and
                            p.get('release_eligible') is False and p.get('stable_allowed') is False and
                            p['runner']==runner,'dry-run native recipe boundary drift')
                    require(gate(lambda: platform_adapter.check(tree,name,arch,channel='stable'))['result']=='BLOCKED',
                            'Nightly recipe escaped into Stable')
                    recipes[name+'-'+arch]={'result':'PASS','signature':p['signature'],'runner':runner}
            win=windows_arm64.check(tree)
            mac=macos_arm64.profile(tree)
            require(win.get('nightly_dry_run_admitted') is True and mac.get('nightly_dry_run_admitted') is True,
                    'dedicated ARM bridge dry-run not admitted')
            nightly.preflight(tree)
            require(gate(lambda: build_adapter.check(tree,channel='stable'))['result']=='BLOCKED',
                    'common Nightly recipe escaped into Stable')
            # The same actual source is rejected when the dispatch mode changes.
            event.write_text(json.dumps({'inputs':dict(inputs,release_mode='draft')}))
            require(not admission.enabled() and
                    gate(lambda: build_adapter.check(tree,channel='nightly'))['result']=='BLOCKED' and
                    gate(lambda: windows_arm64.check(tree))['result']=='BLOCKED' and
                    gate(lambda: macos_arm64.profile(tree))['result']=='BLOCKED',
                    'Draft context bypassed recipe admission')
    return dict(result='STATIC_DRY_RUN_RECIPE_PATH_PASS',synthetic_event=True,
                release_eligible=False,production_configuration='NOT_TESTED',
                native_builds_executed=False,common_signature=common['signature'],
                platforms=recipes,windows_arm64_bridge='PASS',macos_arm64_bridge='PASS',
                draft_gate='BLOCKED',stable_gate='BLOCKED')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    tree = args.tree.resolve()
    require(git(tree, 'rev-parse', 'HEAD') == SOURCE, 'wrong official source')
    require(not git(tree, 'status', '--porcelain', '--untracked-files=all'), 'clean source required')
    meta = patchsets.verify('v4')
    require(meta['revision'] == 2 and meta['hashes']['common'] ==
            '7cd6ac399f1c3e5b68bedd730c7b0dd541d5bfa10b0fe549cf0ae95b6fd81eea',
            'different patch revision; review required')
    common, _ = build_adapter.inspect(tree)
    require(common['upstream_version'] == '1.5.4', 'wrong official version')
    # CI candidate identity is checked independently of production gate outcomes.
    build_adapter._ci_candidate(tree, common)
    workflow = yaml.safe_load((tree / '.github/workflows/flutter-build.yml').read_text())
    bridge = yaml.safe_load((tree / '.github/workflows/bridge.yml').read_text())
    w = next(row for row in workflow['jobs']['build-for-windows-flutter']['strategy']['matrix']['job']
             if row['arch'] == 'aarch64')
    b = next(row for row in bridge['jobs']['generate_bridge']['strategy']['matrix']['job']
             if row['artifact-name'] == 'bridge-artifact-flutter-3.44')
    win = dict(signature=common['signature'], runner=w.get('os') or w.get('on') or w.get(True),
               target=w['target'], triplet=w['vcpkg-triplet'],
               flutter=str(workflow['env']['FLUTTER_WINDOWS_ARM_VERSION']),
               bridge_flutter=str(b['flutter-version']), patch_sha256=windows_arm64.sha(tree / windows_arm64.PATCH))
    win_policy = json.loads((ROOT/'metadata/build/windows-arm64-policy.json').read_text())['profiles']
    jobs = workflow['jobs']
    stock = jobs['build-rustdesk-linux']
    stock_step = next(s for s in stock['steps'] if s.get('name') == 'Build rustdesk' and 'with' in s)
    build_text = (tree/'build.py').read_text()
    import re
    pin = re.search(r"^LIBDRMTAP_SHA_PINNED = '([0-9a-f]{40})'$", build_text, re.M)
    require(pin is not None, 'missing reviewed-format libdrmtap pin')
    platforms = {}
    for name, arch in [('windows','x86_64'),('windows','aarch64'),('linux','x86_64'),
                       ('linux','aarch64'),('macos','x86_64'),('macos','aarch64'),
                       ('android','aarch64'),('android','armv7'),('android','x86_64')]:
        p, _ = platform_adapter.inspect(tree, name, arch)
        platforms[name+'-'+arch] = {
            'signature': p['signature'], 'runner': p['runner'],
            'production_gate': gate(lambda: platform_adapter.check(tree, name, arch, channel='nightly'))}
    from scripts.platform import unified_drm
    rendered = {}
    for arch in ('x86_64','aarch64'):
        p, job = platform_adapter.inspect(tree,'linux',arch)
        unified_drm.validate_recipe(tree,p,job)
        script=unified_drm.adapt(platform_adapter.render(stock_step['with']['run'],p))
        subprocess.run(['bash','-n'],input=script,text=True,check=True)
        rendered[arch]=hashlib.sha256(script.encode()).hexdigest()
    gates = {
        'nightly_source_profile': gate(lambda: nightly.require_nightly_build_profile(
            dict(upstream_sha=SOURCE, upstream_version='1.5.4', patchset='v4'))),
        'stable_source_profile': gate(lambda: patchsets.profile_for_version('1.5.4','stable',source_sha=SOURCE)),
        'common_production_adapter': gate(lambda: build_adapter.check(tree)),
        'windows_arm64': gate(lambda: windows_arm64.check(tree)),
        'wayland_drm_policy': gate(lambda: wayland.policy_for_tree(tree)),
    }
    # Observe the exact Mac production inventory without allowing the CI
    # recipe to acquire a production receipt or changing an approval list.
    from scripts.build import macos_arm64_ci
    mac_profile, _ = macos_arm64.locked_original(tree)
    mac_inventory = macos_arm64.production_transform_inputs(SOURCE)+macos_arm64.BRIDGE_FILES
    require(mac_inventory==macos_arm64.formal_transform_inputs(SOURCE)+macos_arm64.BRIDGE_FILES,
            'Mac production/CI transformation inventory mismatch')
    gates['macos_arm64_production_recipe'] = gate(lambda: macos_arm64.check_profile(
        tree,platform_adapter.inspect(tree,'macos','aarch64')[0]))
    from scripts.build import nightly_recipe_review
    reviewed = nightly_recipe_review.inspect_source(tree)
    require(reviewed['result']=='RECIPE_REVIEW_PASS' and not reviewed['nightly_build_admitted'],
            'explicit Nightly recipe review boundary lost')
    simulated=simulate_dry_run_recipe_path(tree)
    # Run the pinned upstream helper only on the isolated official checkout.
    # No build dependencies, production settings, secrets, signing, or packages.
    windows_arm64.locked_inputs(tree, SOURCE)
    windows_arm64.apply(tree)
    changed = set(git(tree,'diff','--name-only','HEAD').splitlines())
    unexpected_untracked = git(tree,'ls-files','--others','--exclude-standard').splitlines()
    expected = set(macos_arm64.formal_transform_inputs(SOURCE))
    # The helper intentionally modified pubspec/lock and Dart files; immutable
    # recipe reconstruction must still return the original reviewed identity.
    reconstructed,_=macos_arm64.locked_original(tree)
    require(macos_arm64.normalized_profile(reconstructed)==macos_arm64.normalized_profile(mac_profile),
            'Mac original recipe reconstruction depends on transformed source')
    report = {
        'schema': 'nightly-admission-audit-v1', 'result': 'REVIEW_REQUIRED',
        'release_eligible': False, 'native_builds_executed': False,
        'upstream_sha': SOURCE, 'custom_sha': os.environ.get('GITHUB_SHA'),
        'run_id': os.environ.get('GITHUB_RUN_ID'), 'attempt': os.environ.get('GITHUB_RUN_ATTEMPT'),
        'patchset': 'v4.2', 'patch_hashes': meta['hashes'], 'gates': gates,
        'platforms': platforms,
        'nightly_recipe_review': json.loads(json.dumps(reviewed)),
        'synthetic_dry_run_recipe_path': simulated,
        'macos_arm64': {'observed_recipe': {k:mac_profile[k] for k in macos_arm64.POLICY_KEYS},
            'production_receipt_inputs':mac_inventory,'production_approved':False},
        'windows_arm64': {'observed_recipe': win, 'recipe_policy_match': win in win_policy,
            'actual_transform_files': sorted(changed), 'expected_candidate_transform_files': sorted(expected),
            'missing_from_production_receipt': sorted(changed - set(windows_arm64.transform_inputs(SOURCE))),
            'untracked_files': unexpected_untracked},
        'wayland': {'dedicated_job_present': 'build-rustdesk-linux-drm' in jobs,
            'stock_job_signature': platform_adapter.digest(json.loads(json.dumps(stock))),
            'unified_recipe_sha256': rendered,
            'stock_job_compiles_drm': '--features hwcodec,flutter,unix-file-copy-paste,drm,drm-wake' in stock_step['with']['run'],
            'build_py_sha256': hashlib.sha256((tree/'build.py').read_bytes()).hexdigest(),
            'libdrmtap_sha': pin.group(1), 'reviewed_pins': [p['libdrmtap_sha'] for p in wayland.profiles()]},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')
    print(json.dumps(report, indent=2, sort_keys=True))
    # Success of the diagnostic is not success of any blocked production gate.
    require(all(row['result']=='BLOCKED' for row in gates.values()),
            'production admission changed; review the report before proceeding')
    require(changed == expected == set(windows_arm64.transform_inputs(SOURCE)) and not unexpected_untracked,
            'unexpected Flutter transform inventory')
    require(report['wayland']['stock_job_compiles_drm'] and not report['wayland']['dedicated_job_present'],
            'DRM job structure changed; review required')
    print('Audit collected; production admission remains blocked (no native builds).')


if __name__ == '__main__':
    main()
