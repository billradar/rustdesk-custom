"""Explicit historical batch cleanup with verified inventory plans.

The preparation step is read-only. Apply uses the exact uploaded plan.
No historical artifact contents are downloaded or migrated.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from scripts.ci import artifact_cleanup as acf, artifact_history as history

SCHEMA = 'acf-history-plan-v2'


def confirm_upload(directory, artifact_id, own_run, expected_sha, *, get=acf.api):
    path = directory/'plan.json'
    acf.require(path.is_file() and not path.is_symlink()
                and path.stat().st_size <= history.MAX_METADATA
                and list(directory.iterdir()) == [path], 'INVALID_PLAN_FILE')
    raw = path.read_bytes()
    acf.require(re.fullmatch('[0-9a-f]{64}', expected_sha or '')
                and hashlib.sha256(raw).hexdigest() == expected_sha, 'PLAN_DIGEST_MISMATCH')
    plan = json.loads(raw)
    acf.require(plan['schema'] == SCHEMA, 'UNKNOWN_PLAN')
    row = get('/actions/artifacts/' + str(artifact_id))
    run = get('/actions/runs/' + str(own_run))
    origin = row.get('workflow_run', {})
    acf.require(run.get('id') == own_run and
                run.get('head_branch') == 'main' and
                run.get('path','').split('@')[0] == '.github/workflows/artifact-history.yml' and
                run.get('event') == 'workflow_dispatch' and run.get('status') == 'in_progress' and
                all((run.get(k) or {}).get('id') == acf.REPO_ID and
                    (run.get(k) or {}).get('full_name') == acf.REPO
                    for k in ('repository','head_repository')) and
                row.get('id') == artifact_id and row.get('expired') is False and
                type(row.get('size_in_bytes')) is int and 0 < row['size_in_bytes'] <= history.MAX_METADATA + 65536 and
                re.fullmatch('sha256:[0-9a-f]{64}',row.get('digest') or '') and
                origin.get('id') == own_run and
                origin.get('repository_id') == acf.REPO_ID and
                origin.get('head_repository_id') == acf.REPO_ID and
                origin.get('head_branch') == 'main' and
                origin.get('head_sha') == run.get('head_sha') and
                row.get('name') == f"acf-history-plan-{own_run}-attempt-{run['run_attempt']}",
                'UNTRUSTED_STAGED_UPLOAD')
    return plan


def eligible(entry):
    return entry['decision'] == 'DELETE_TRANSIENT'


def apply_record(record, directory, *, get=acf.api, remove=None):
    """Re-read complete terminal inventory before each delete. Missing old IDs
    are accepted only for previously planned deletions; retained evidence may
    not vanish or change. A changed attempt or new artifact blocks the run.
    """
    remove = remove or (lambda aid: acf.api('/actions/artifacts/' + str(aid), 'DELETE'))
    rid = record['run'][0]
    cfg = acf.policy()
    root = '/actions/runs/' + str(rid)
    original = {e['identity'][0]: e for e in record['artifacts']}
    acf.require(len(original) == len(record['artifacts']), 'AMBIGUOUS_PLAN')
    receipt = dict(run_id=rid, result='CHECKING', deleted=[], already_absent=[],
                   held=[], failed=[], deleted_bytes=0)
    path = directory / (str(rid) + '.json')

    def save():
        path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')

    def current():
        run = get(root)
        acf.require(list(acf.run_identity(run, rid, cfg)) == record['run'], 'RUN_CHANGED')
        return run

    def live_inventory():
        run = current()
        rows = acf.inventory(root+'/artifacts','artifacts',get)
        live = {a['id']: a for a in rows}
        acf.require(live.keys() <= original.keys(), 'NEW_ARTIFACT')
        for aid, row in live.items():
            entry = original[aid]
            acf.require(list(acf.artifact_identity(row, run)) == entry['identity'] and
                        acf.classify(row['name'],rid,cfg,run) == entry['decision'],
                        'ARTIFACT_CHANGED')
        acf.require(all(aid in live or eligible(e) for aid,e in original.items()),
                    'RETAINED_ARTIFACT_MISSING')
        current()
        return live

    try:
        current()
        jobs = acf.inventory(root+'/jobs?filter=all','jobs',get)
        acf.require(bool(jobs) and all(j.get('run_id') == rid and
                    j.get('status') == 'completed' for j in jobs), 'JOBS_NOT_TERMINAL')
        live_inventory()
        for aid, entry in sorted(original.items()):
            if not eligible(entry):
                if entry['decision'].startswith('HOLD_'):
                    receipt['held'].append(aid)
                continue
            live = live_inventory()
            if aid not in live:
                receipt['already_absent'].append(aid)
                save()
                continue
            current()
            row = get('/actions/artifacts/'+str(aid))
            acf.require(list(acf.artifact_identity(row,current())) == entry['identity'],
                        'ARTIFACT_CHANGED')
            # One mutation per fresh snapshot. Confirm ambiguous API outcomes
            # using a new complete inventory, never blindly replay a DELETE.
            try:
                remove(aid)
            except (OSError, subprocess.SubprocessError):
                if aid in live_inventory():
                    receipt['failed'].append(aid)
                    save()
                    continue
            if aid in live_inventory():
                receipt['failed'].append(aid)
            else:
                receipt['deleted'].append(aid)
                receipt['deleted_bytes'] += entry['identity'][2]
            save()
        live = live_inventory()
        remaining = sorted(aid for aid,e in original.items() if eligible(e) and aid in live)
        receipt['remaining'] = remaining
        receipt['result'] = ('PARTIAL' if remaining else
                             'COMPLETE_WITH_HOLDS' if receipt['held'] else 'COMPLETE')
        return receipt
    except Exception as exc:
        receipt['result'] = 'BLOCKED'
        receipt['error'] = str(exc) if isinstance(exc,ValueError) and re.fullmatch(
            '[A-Z_]{1,80}',str(exc)) else type(exc).__name__
        return receipt
    finally:
        save()


def apply(plan, directory, *, get=acf.api, remove=None):
    acf.require(plan['schema'] == SCHEMA and len(plan['runs']) <= history.MAX_RUNS,
                'UNKNOWN_PLAN')
    directory.mkdir(parents=True, exist_ok=False)
    results = [apply_record(r,directory,get=get,remove=remove) for r in plan['runs']]
    summary = dict(schema='acf-history-cleanup-v1', runs=results,
                   scan_failures=plan['failures'],
                   deleted_bytes=sum(r['deleted_bytes'] for r in results))
    (directory/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('prepare','apply'))
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--artifact-id', default='')
    parser.add_argument('--plan-sha256', default='')
    args = parser.parse_args()
    acf.require(os.environ.get('GITHUB_REPOSITORY') == acf.REPO and
                os.environ.get('GITHUB_REF') == 'refs/heads/main' and
                os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and
                os.environ.get('GITHUB_WORKFLOW_REF') ==
                acf.REPO+'/.github/workflows/artifact-history.yml@refs/heads/main' and
                os.environ.get('GITHUB_RUN_ATTEMPT') == '1', 'UNTRUSTED_HISTORY_CALLER')
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    inputs = event['inputs']
    ids = history.parse_ids(inputs.get('run_ids',''))
    delete = inputs.get('delete','false')
    acf.require(delete in ('true','false') and (bool(ids) or delete == 'false'),
                'EXPLICIT_RUN_IDS_REQUIRED')
    if args.command == 'prepare':
        if not ids:
            limit = inputs.get('scan_limit','10')
            acf.require(re.fullmatch('[1-9][0-9]?',limit or ''),'INVALID_SCAN_LIMIT')
            ids = history.discover(acf.api,int(limit))
        plan = history.prepare(ids,args.stage)
        with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as stream:
            stream.write('plan_sha256='+hashlib.sha256((args.stage/'plan.json').read_bytes()).hexdigest()+'\n')
        print('ACF historical plan:',len(plan['runs']),'runs;',len(plan['failures']),'blocked')
        return
    acf.require(delete == 'true' and args.output is not None and
                re.fullmatch('[1-9][0-9]*',args.artifact_id), 'EXPLICIT_DELETE_REQUIRED')
    plan = confirm_upload(args.stage,int(args.artifact_id),int(os.environ['GITHUB_RUN_ID']),args.plan_sha256)
    acf.require(set(r['run'][0] for r in plan['runs']) |
                set(r['run_id'] for r in plan['failures']) == set(ids), 'PLAN_INPUT_MISMATCH')
    summary = apply(plan,args.output)
    print('ACF historical deleted bytes:',summary['deleted_bytes'])
    if summary['scan_failures'] or any(r['result'] != 'COMPLETE' for r in summary['runs']):
        raise ValueError('HISTORY_CLEANUP_INCOMPLETE')


if __name__ == '__main__':
    main()
