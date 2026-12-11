"""Partition the canonical platform metadata into existing native worker lanes.

This module never selects a release channel or authorizes production activity.
It is intended for a planned CI-only invocation of the existing worker DAG.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
from scripts.ci.planner import digest, enabled_targets


def partition(matrix, target_ids):
    rows = {r['id']: r for r in enabled_targets(matrix)}
    if not isinstance(target_ids, list) or not target_ids or len(target_ids) != len(set(target_ids)):
        raise ValueError('nonempty unique target list required')
    if not set(target_ids) <= rows.keys():
        raise ValueError('unknown or disabled target')
    groups = {'package': [], 'linux': [], 'windows_arm64': []}
    for key in sorted(target_ids):
        row = rows[key]
        platform, arch, variant = (row[k] for k in ('platform', 'arch', 'variant'))
        if platform == 'linux' and arch in ('x86_64', 'aarch64'):
            groups['linux'].append({**row, 'target':arch+'-unknown-linux-gnu'})
        elif platform == 'windows' and arch == 'aarch64':
            groups['windows_arm64'].append(row)
        elif (platform, arch) in {('windows','x86_64'), ('macos','x86_64'), ('macos','aarch64'),
                                  ('android','aarch64'), ('android','armv7'), ('android','x86_64')}:
            if platform == 'android' and variant != 'standard':
                raise ValueError('no Android SOS worker')
            groups['package'].append(row)
        else:
            raise ValueError('unsupported native worker lane: '+key)
        if variant not in {'standard','sos'}:
            raise ValueError('unknown variant')
    native = [r for g in groups.values() for r in g]
    if {r['id'] for r in native} != set(target_ids) or len(native) != len(target_ids):
        raise ValueError('native lane coverage mismatch')
    groups['need_bridge'] = bool(groups['windows_arm64'] or any(r['platform']=='macos' and r['arch']=='aarch64' for r in groups['package']))
    return groups


def verify_plan(plan, metadata, custom_sha):
    if plan.get('schema') != 'cif-plan-v1' or plan.get('release_eligible') is not False:
        raise ValueError('not a CI-only plan')
    if plan.get('custom_sha') != custom_sha or plan.get('matrix_digest') != digest(metadata):
        raise ValueError('plan source or matrix mismatch')
    if plan.get('plan_digest') != digest({k:v for k,v in plan.items() if k!='plan_digest'}):
        raise ValueError('plan digest mismatch')
    selected = plan['targets']
    canonical = enabled_targets(metadata)
    ids = [r['id'] for r in selected]
    if selected != [r for r in canonical if r['id'] in ids]:
        raise ValueError('noncanonical target metadata')
    if plan['level']=='L3' and selected != canonical:
        raise ValueError('incomplete full matrix')
    if plan['level'] not in {'L2','L3'}:
        raise ValueError('no native build authorized by plan')
    return partition(metadata, ids)


# Explicit, same-repository stack edges; never admit arbitrary non-main PRs.
STACK_EDGES = {
    ('stack/cif-release-completion', 'refactor/cif-unified-dryrun'),
    ('stack/cif-evidence-admission', 'stack/cif-release-completion'),
    ('stack/cif-retire-validation', 'stack/cif-evidence-admission'),
}


def cif_context(env, event):
    """Restrict an eventual new CI-only candidate path to its explicit caller.

    Does not replace or modify formal_validation.context or release admission.
    """
    repo = 'billradar/rustdesk-custom'
    ref = env.get('GITHUB_REF','')
    if (env.get('GITHUB_ACTIONS')!='true' or env.get('GITHUB_REPOSITORY')!=repo
        or env.get('BUILD_CHANNEL')!='ci' or not (env.get('BUILD_CONFIGURATION')=='TEST ONLY' or (env.get('BUILD_CONFIGURATION')=='CI_PACKAGE_TEST' and env.get('FORMAL_VALIDATION')=='true' and env.get('PLATFORM')=='linux'))
        or env.get('PATCHSET')!='v4' or env.get('CLIENT_RELEASE_IDENTITY','false')!='false'
        or env.get('CLIENT_PATCH_REVISION') or env.get('BUILD_FLAVOR')):
        return False
    if env.get('GITHUB_WORKFLOW_REF') != f'{repo}/.github/workflows/ci.yml@{ref}':
        from scripts.ci.dryrun_entry import dispatch_kind
        return dispatch_kind(env, event) is not None
    kind = env.get('GITHUB_EVENT_NAME')
    if kind=='pull_request':
        try:
            pr=event['pull_request']; n=event['number']
            return (type(n) is int and n>0 and ref==f'refs/pull/{n}/merge'
                    and pr['head']['repo']['full_name']==repo
                    and pr['head']['ref']==env.get('GITHUB_HEAD_REF')
                    and (pr['base']['ref']=='main' or
                         ((pr['head']['ref'], pr['base']['ref']) in STACK_EDGES
                          and pr['base']['repo']['full_name']==repo
                          and env.get('GITHUB_BASE_REF')==pr['base']['ref'])))
        except (KeyError,TypeError):
            return False
    if kind in ('schedule','push'):
        return ref=='refs/heads/main'
    if kind=='workflow_dispatch':
        return ref.startswith('refs/heads/') and event.get('inputs',{}).get('automation_source','manual')=='manual'
    return False


def active_context():
    try:
        return cif_context(os.environ, json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()))
    except (OSError, KeyError, TypeError, ValueError):
        return False


def native_inputs():
    from scripts.ci.workflow import canonical_matrix, verify_identity, write_output
    metadata=canonical_matrix()
    raw=os.environ.get('CIF_PLAN','')
    if raw:
        p=json.loads(raw)
        verify_identity(p,custom_sha=os.environ['GITHUB_SHA'],run_id=int(os.environ['GITHUB_RUN_ID']),attempt=int(os.environ['GITHUB_RUN_ATTEMPT']))
        if not active_context():raise ValueError('not a verified CIF/DRF-only caller')
        from scripts.ci.dryrun_entry import verify_caller_plan
        verify_caller_plan(p, os.environ, json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()))
        g=verify_plan(p,metadata,os.environ['GITHUB_SHA'])
    else:
        # Legacy formal dry-run callers retain their complete base scope.
        ids=[r['id'] for r in enabled_targets(metadata)
             if not (r['platform']=='windows' and r['arch']=='aarch64')
             and (r['platform']!='linux' or os.environ.get('LEGACY_INCLUDE_LINUX')=='true')]
        g=partition(metadata,ids)
        g['need_bridge']=True
    for name in ('package','linux','windows_arm64'):
        write_output(name,{'include':g[name]})
        write_output('has_'+name,'true' if g[name] else 'false')
    write_output('has_base','true' if g['package'] or g['linux'] else 'false')
    write_output('has_mac_receipts','true' if any(r['platform']=='macos' and r['arch']=='aarch64' for r in g['package']) else 'false')
    write_output('need_bridge','true' if g['need_bridge'] else 'false')
    write_output('base_targets',sorted(r['id'] for r in g['package']+g['linux']))
    write_output('arm_variants',[r['variant'] for r in g['windows_arm64']])


if __name__=='__main__':native_inputs()
