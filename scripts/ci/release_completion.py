"""Same-run ordinary dry-run completion after the existing package qualification.

Metadata only. This is NOT a provenance attestation, toolchain proof, release
eligibility, or permission to reuse binaries or skip a future build.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re

from scripts.ci import release_dryrun as planning, release_execution
from scripts.ci.planner import digest


def require(ok, reason):
    if not ok:
        raise ValueError('DRF_RELEASE_COMPLETION: ' + reason)


def read_json(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4*1024*1024, 'missing or invalid metadata')
    value = json.loads(path.read_text())
    require(isinstance(value, dict), 'invalid metadata object')
    return value


def sha(path):
    require(path.is_file() and not path.is_symlink(), 'missing or unsafe file')
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def target_id(info):
    platform = info.get('platform', '')
    platform = 'windows' if platform.startswith('windows-') else platform
    variant = info.get('variant')
    arch = info.get('architecture')
    require(all(isinstance(x, str) and re.fullmatch(r'[a-z0-9_]+', x) for x in (platform, arch, variant)), 'invalid target')
    flavor = info.get('build_flavor')
    require(flavor in (None, '', 'unattended-wayland'), 'unknown build flavor')
    if flavor:
        require(platform == 'linux' and variant in ('standard', 'sos'), 'invalid Wayland target')
        return f'linux-{arch}-'+('sos-' if variant == 'sos' else '')+'unattended-wayland'
    return '-'.join((platform, arch, variant))


def checksum_inventory(path):
    require(path.is_file() and not path.is_symlink(), 'missing checksums')
    manifest = {}
    for line in path.read_text().splitlines():
        parts = line.split(None, 1)
        require(len(parts) == 2 and planning.hex_value(parts[0],64) and parts[1] not in manifest, 'invalid checksum inventory')
        manifest[parts[1]] = parts[0]
    return manifest


def package_inventory(folder):
    packages = folder/'packages'
    require(packages.is_dir() and not packages.is_symlink(), 'missing package folder')
    manifest = checksum_inventory(folder/'SHA256SUMS')
    records = []
    for p in sorted(packages.iterdir()):
        require(p.is_file() and not p.is_symlink() and p.stat().st_size > 0, 'invalid package')
        name = p.relative_to(folder).as_posix()
        actual = sha(p)
        require(manifest.get(name) == actual, 'package checksum mismatch')
        records.append(dict(name=p.name, size=p.stat().st_size, sha256=actual))
    for name in ('build-info.json','source-manifest.json'):
        require(manifest.get(name)==sha(folder/name), 'metadata checksum mismatch')
    require(records and set(k for k in manifest if k.startswith('packages/')) == {'packages/'+r['name'] for r in records}, 'incomplete package coverage')
    return records


def complete(plan, report, roots, *, attempt, aggregate_checksums):
    qualified_files = checksum_inventory(aggregate_checksums)
    require(plan.get('schema') == 'drf-release-plan-v1' and plan.get('result') == 'PLAN_READY'
            and plan.get('release_eligible') is False and plan.get('cross_run_reusable') is False
            and plan.get('plan_digest') == digest({k:v for k,v in plan.items() if k!='plan_digest'}), 'invalid plan')
    require(type(attempt) is int and type(plan.get('run_attempt')) is int and 1 <= plan['run_attempt'] <= attempt, 'invalid attempt')
    require(report.get('result') == 'PASS' and report.get('required_gate') == 'PASS' and report.get('errors') == [], 'qualification incomplete')
    for key, value in dict(channel=plan['channel'], upstream_sha=plan['upstream_sha'], patchset=plan['patchset'], custom_repository_sha=plan['custom_sha'], build_run=str(plan['run_id'])).items():
        require(str(report.get(key)) == str(value), 'aggregate identity mismatch: '+key)
    from scripts.build import stable_dryrun_admission as admission
    candidate = plan['channel']=='stable' and plan['upstream_sha']==admission.SOURCE
    if candidate:
        require(plan.get('source',{}).get('dry_run_admission')==admission.lock_marker()
                and report.get('dry_run_admission')==plan['source']['dry_run_admission']
                and report.get('release_eligible') is False,
                'missing exact Stable dry-run completion marker')
        require({r['id']:r['runner'] for r in plan['targets']}==admission.review.expected_targets(),
                'candidate dry-run requires exact full target matrix')
    expected = {r['id']:r for r in plan['targets']}
    require(len(expected)==len(plan['targets']), 'duplicate plan target')
    ordinary = {k for k,r in expected.items() if not r.get('build_flavor')}
    require(set(report.get('targets',{}))==ordinary and all(r.get('result')=='PASS' for r in report['targets'].values()), 'ordinary target coverage mismatch')
    legacy = set(expected)-ordinary
    wayland = report.get('wayland',{})
    require(bool(legacy)==plan['separate_wayland'], 'legacy scope mismatch')
    if legacy:
        require(wayland.get('result')=='PASS' and wayland.get('publication_authorized') is False and set(wayland.get('targets',{}))=={expected[k]['source_variant']+'-'+expected[k]['arch'] for k in legacy}, 'legacy qualification missing')
        for key,value in dict(channel=plan['channel'],custom_sha=plan['custom_sha'],upstream_sha=plan['upstream_sha'],patchset=plan['patchset'],workflow_run=str(plan['run_id'])).items():
            require(str(wayland.get(key))==str(value), 'legacy qualification identity mismatch: '+key)
    else:
        require(not wayland, 'unexpected legacy qualification')
    found = {}
    for root in roots:
        require(root.is_dir() and not root.is_symlink(), 'missing target artifact root')
        for path in root.rglob('build-info.json'):
            info = read_json(path); key = target_id(info)
            require(key in expected and key not in found, 'unexpected or duplicate target: '+key)
            row=expected[key]; variant=row.get('source_variant',row['variant'])
            for field,value in dict(channel=plan['channel'], upstream_sha=plan['upstream_sha'], upstream_version=plan['upstream_version'], patchset=plan['patchset'], common_patch_hash=plan['patch_hashes']['common'], sos_patch_hash=plan['patch_hashes']['sos'] if variant=='sos' else None, custom_repository_sha=plan['custom_sha'], build_run=str(plan['run_id'])).items():
                require(str(info.get(field))==str(value),'worker identity mismatch: '+field)
            require(info.get('configuration')=='PRODUCTION' and info.get('configuration_validation')=='PASS', 'unvalidated worker')
            if row['platform']=='windows':
                require(info.get('password_configuration_validation')=='PASS' and info.get('signed') is False, 'invalid Windows validation')
            else:
                require(all(info.get(k)=='PASS' for k in ('package_validation','architecture_validation','credential_scan')), 'invalid platform validation')
            require(not info.get('formal_source_evidence') and info.get('release_eligible') is not False, 'CI-only worker is not ordinary CD')
            if row['platform']=='android':
                require(info.get('signed_status')=='TEST SIGNED / NOT PRODUCTION SIGNED', 'ordinary dry-run requires test-signed Android')
            if candidate:
                admission.validate_manifest(read_json(path.parent/'source-manifest.json'),info)
            packages=package_inventory(path.parent)
            if key in ordinary:
                for name in ['build-info.json','source-manifest.json','SHA256SUMS'] + ['packages/'+p['name'] for p in packages]:
                    require(qualified_files.get(key+'/'+name)==sha(path.parent/name), 'aggregate checksum mismatch')
            if key in legacy:
                observed=wayland['targets'][variant+'-'+row['arch']]
                require(observed.get('build_info_sha256')==sha(path) and observed.get('packages')=={p['name']:p['sha256'] for p in packages}, 'legacy report/package mismatch')
            found[key] = dict(target_id=key, packages=packages, build_info_sha256=sha(path), source_manifest_sha256=sha(path.parent/'source-manifest.json'))
    require(set(found)==set(expected), 'missing planned worker evidence')
    result=dict(schema='drf-release-completion-v1', result='PASS', purpose='ordinary-cd-dry-run-completion', repository=plan['repository'], channel=plan['channel'], custom_sha=plan['custom_sha'], upstream_sha=plan['upstream_sha'], upstream_version=plan['upstream_version'], patchset=plan['patchset'], patch_revision=plan['patch_revision'], patch_hashes=plan['patch_hashes'], run_id=plan['run_id'], planning_attempt=plan['run_attempt'], run_attempt=attempt, plan_digest=plan['plan_digest'], recipe_digest=plan['recipe_digest'], qualification_digest=digest(report), qualification_checksums_sha256=sha(aggregate_checksums), targets=[found[k] for k in sorted(found)], toolchain_attested=False, producer_attempt_verified=False, release_eligible=False, production_reusable=False, cross_run_reusable=False)
    if candidate:
        result['dry_run_admission']=plan['source']['dry_run_admission']
    return dict(result, completion_digest=digest(result))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--channel', choices=planning.CALLERS, required=True)
    for arg in ('plan','resolved','report','output','aggregate-checksums'):
        p.add_argument('--'+arg,type=Path,required=True)
    p.add_argument('--root',type=Path,action='append',required=True)
    a=p.parse_args()
    # The aggregate job already owns non-secret worker labels, but the planner
    # must not inherit them. Never remove or ignore an actual credential.
    require(not any(os.environ.get(k) for k in ('RUSTDESK_KEY','RUSTDESK_PASSWORD','RELEASE_APP_PRIVATE_KEY','GH_TOKEN','GITHUB_TOKEN')), 'credential environment forbidden')
    require(os.environ.get('BUILD_CHANNEL')==a.channel and os.environ.get('BUILD_CONFIGURATION')=='PRODUCTION', 'ordinary aggregate context required')
    for k in ('BUILD_CHANNEL','BUILD_CONFIGURATION','CLIENT_PATCH_REVISION'):
        os.environ.pop(k,None)
    event=read_json(Path(os.environ['GITHUB_EVENT_PATH']))
    release_execution.verify(a.channel,'dry-run',event,a.plan,a.resolved)
    receipt=complete(read_json(a.plan),read_json(a.report),a.root,attempt=int(os.environ['GITHUB_RUN_ATTEMPT']),aggregate_checksums=a.aggregate_checksums)
    from scripts.ci.matrix_acceptance import record
    record(receipt, os.environ, a.channel, read_json(a.plan)['separate_wayland'])
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
    print('DRF ordinary dry-run complete; metadata only, no reuse or release authority')


if __name__=='__main__':
    main()
