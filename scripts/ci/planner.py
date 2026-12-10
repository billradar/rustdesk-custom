"""CIF planning core; deterministic scope and fail-closed validation."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

from scripts.validation.change_classification import SHA, changed_paths, rules

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def git_paths(event, base, head, cwd=None):
    return changed_paths(base, head, event, cwd)


def enabled_targets(metadata):
    rows = metadata['entries']
    if not isinstance(rows, list):
        raise ValueError('matrix entries must be an array')
    selected = []
    seen = set()
    for row in rows:
        if type(row['enabled']) is not bool or not isinstance(row['id'], str) or not row['id'] or row['id'] in seen:
            raise ValueError('invalid or duplicate target')
        seen.add(row['id'])
        if row['enabled']:
            for field in ('platform','arch','variant','runner'):
                if not isinstance(row[field], str) or not row[field]:
                    raise ValueError('invalid target field: '+field)
            if row['id']!='-'.join(row[k] for k in ('platform','arch','variant')):
                raise ValueError('target ID does not match metadata')
            selected.append({k: row[k] for k in ('id','platform','arch','variant','runner')})
    if not selected:
        raise ValueError('empty enabled matrix')
    return sorted(selected, key=lambda x:x['id'])


def plan(metadata, paths, *, event, custom_sha, force=False):
    if not isinstance(custom_sha,str) or not SHA.fullmatch(custom_sha) or custom_sha == '0'*40:
        raise ValueError('missing custom SHA')
    targets = enabled_targets(metadata)
    policy = rules()
    platforms = set(); sos = False; unknown = False
    paths = sorted(set(paths)) if paths is not None else None
    if force or event not in {'pull_request','push'} or not paths:
        unknown = True
    else:
        for path in paths:
            if path in policy['documentation']:
                continue
            matches = [p for p, names in policy['platform_files'].items() if path in names]
            if matches:
                platforms.update(matches)
            elif re.fullmatch(policy['sos_pattern'], path):
                sos = True
            else:
                unknown = True
    if unknown:
        level, selected = 'L3', targets
    elif platforms or sos:
        level = 'L2'
        selected = [r for r in targets if r['platform'] in platforms or (sos and r['variant']=='sos')]
        if not selected or not platforms.issubset({r['platform'] for r in selected}):
            level, selected = 'L3', targets
    else:
        level, selected = 'L0', []
    # Each target requires its own receipt; aggregate status alone is insufficient.
    required = ['fast'] + (['compatibility'] if level != 'L0' else []) + ['target:'+r['id'] for r in selected]
    result = {'schema':'cif-plan-v1','event':event,'custom_sha':custom_sha,'level':level,'paths':paths,'targets':selected,'required':required,'matrix_digest':digest(metadata),'release_eligible':False}
    return {**result,'plan_digest':digest(result)}


def concurrency(event, repository, *, pr_number=None, run_id=None):
    if event == 'pull_request':
        if type(pr_number) is not int or pr_number < 1:
            raise ValueError('missing PR number')
        return f'cif-pr-{repository}-{pr_number}', True
    if type(run_id) is not int or run_id < 1:
        raise ValueError('missing run ID')
    return f'cif-{event}-{repository}-{run_id}', False


def gate(p, receipts, *, custom_sha, run_id, run_attempt):
    """Fail closed on abstract receipt contracts; no claim of artifact authentication."""
    if p.get('plan_digest') != digest({k:v for k,v in p.items() if k != 'plan_digest'}) or p.get('custom_sha') != custom_sha or p.get('release_eligible') is not False:
        raise ValueError('invalid plan identity')
    expected = set(p['required'])
    if not expected or 'fast' not in expected or len(expected) != len(p['required']):
        raise ValueError('invalid required set')
    found = set(); errors = []
    for receipt in receipts:
        key = receipt.get('job')
        if key in found:
            errors.append(f'duplicate: {key}')
        found.add(key)
        if key not in expected:
            errors.append(f'unexpected: {key}'); continue
        identity = {'custom_sha':custom_sha,'run_id':run_id,'run_attempt':run_attempt,'plan_digest':p['plan_digest']}
        if any(receipt.get(k) != v for k,v in identity.items()):
            errors.append(f'identity mismatch: {key}')
        if receipt.get('result') != 'success':
            errors.append(f'not successful: {key}')
    errors.extend(f'missing: {k}' for k in sorted(expected-found))
    return errors


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--matrix',type=Path,default=Path('metadata/platform/matrix.json'))
    parser.add_argument('--event',required=True)
    parser.add_argument('--base');parser.add_argument('--head');parser.add_argument('--custom-sha',required=True)
    parser.add_argument('--force',action='store_true')
    args=parser.parse_args()
    print(json.dumps(plan(json.loads(args.matrix.read_text()),git_paths(args.event,args.base,args.head),event=args.event,custom_sha=args.custom_sha,force=args.force),indent=2))

if __name__=='__main__':
    main()
