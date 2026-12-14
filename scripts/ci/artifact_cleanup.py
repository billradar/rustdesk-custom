"""Delete only closed-list transient Actions artifacts of completed release/DRF runs.

Historical compatibility receipts are never deleted. No Release, tag, cache, job
rerun, artifact download, untrusted checkout or artifact execution is supported.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

REPO = 'billradar/rustdesk-custom'
REPO_ID = 1399548376
ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / 'metadata/ci/artifact-cleanup-policy.json'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def positive(n):
    return type(n) is int and n > 0


def policy():
    data = json.loads(POLICY.read_text())
    require(data['schema'] == 'acf-policy-v1', 'UNKNOWN_POLICY')
    ids = data['workflow_ids']
    require(set(ids) == set(data['workflows']) and all(positive(n) for n in ids.values())
            and len(set(ids.values())) == len(ids), 'INVALID_WORKFLOW_IDS')
    return data


def api(path, method='GET'):
    result = subprocess.run(['gh', 'api', '--method', method,
                             'repos/' + REPO + path], check=True,
                            capture_output=True, text=True, timeout=60)
    return json.loads(result.stdout) if method == 'GET' else None


def inventory(path, key, get):
    rows = []
    total = None
    for page in range(1, 101):
        data = get(path + ('&' if '?' in path else '?') +
                   urlencode(dict(per_page=100, page=page)))
        count, batch = data['total_count'], data[key]
        require(type(count) is int and count >= 0 and isinstance(batch, list)
                and len(batch) <= 100 and (total is None or total == count),
                'INVENTORY_CHANGED')
        total = count
        rows.extend(batch)
        require(len(rows) <= total, 'INVENTORY_OVERFLOW')
        if len(rows) == total:
            require(all(positive(x.get('id')) for x in rows)
                    and len({x['id'] for x in rows}) == len(rows), 'DUPLICATE_ID')
            return rows
        require(len(batch) == 100, 'INCOMPLETE_INVENTORY')
    raise ValueError('INVENTORY_LIMIT')


def run_identity(run, rid, cfg):
    path = run.get('path', '').split('@')[0]
    require(positive(rid) and run.get('id') == rid
            and path in cfg['workflows']
            # Run names may be dynamic. The repository-scoped workflow ID is stable.
            and positive(run.get('workflow_id'))
            and run['workflow_id'] == cfg['workflow_ids'][path]
            and run.get('event') == 'workflow_dispatch'
            and run.get('status') == 'completed'
            and run.get('conclusion') in ('success', 'failure', 'cancelled',
                                          'timed_out', 'startup_failure',
                                          'action_required', 'neutral', 'skipped', 'stale')
            and positive(run.get('run_attempt'))
            and isinstance(run.get('head_branch'), str) and bool(run['head_branch'])
            and re.fullmatch('[0-9a-f]{40}', run.get('head_sha', ''))
            and all((run.get(k) or {}).get('full_name') == REPO
                    and (run.get(k) or {}).get('id') == REPO_ID
                    for k in ('repository', 'head_repository')), 'UNTRUSTED_OR_ACTIVE_RUN')
    if path != '.github/workflows/dry-run-manual.yml':
        require(re.search(r' / (?:dry-run|draft) / ', run.get('display_title', '')),
                'NOT_DRAFT_OR_DRY_RUN')
    return tuple(run[k] for k in ('id', 'run_attempt', 'head_sha', 'head_branch',
                                  'status', 'conclusion', 'path', 'event', 'updated_at',
                                  'workflow_id', 'display_title'))


def artifact_identity(row, run):
    origin = row.get('workflow_run') or {}
    require(positive(row.get('id')) and isinstance(row.get('name'), str)
            and 0 < len(row['name']) <= 255
            and type(row.get('size_in_bytes')) is int and row['size_in_bytes'] >= 0
            and type(row.get('expired')) is bool
            and origin.get('id') == run['id']
            and origin.get('head_sha') == run['head_sha']
            and origin.get('head_branch') == run['head_branch']
            and origin.get('repository_id') == REPO_ID
            and origin.get('head_repository_id') == REPO_ID, 'FOREIGN_ARTIFACT')
    return row['id'], row['name'], row['size_in_bytes'], row.get('digest')


def classify(name, rid, cfg, run=None):
    # Retention wins even if a new rule would overlap a proof prefix.
    if any(name.startswith(prefix) for prefix in cfg['keep_prefixes']):
        return 'KEEP_METADATA'
    for pattern in cfg['legacy_mixed_patterns']:
        if re.fullmatch(pattern.replace('{run}', str(rid)), name):
            # Old aggregate names can also describe a report-only upload.
            # Use the known producer/mode, never guess from archive size.
            if run is None:
                return 'HOLD_UNKNOWN'
            path = run['path'].split('@')[0]
            if name.startswith('channel-validation-'):
                if path == '.github/workflows/nightly.yml':
                    return 'KEEP_METADATA'
                if path == '.github/workflows/tag.yml':
                    return 'DELETE_TRANSIENT'
            if run.get('conclusion') == 'success':
                if name.startswith('platform-aggregate-') and path == '.github/workflows/tag.yml':
                    return 'DELETE_TRANSIENT'
                if (name.startswith('nightly-qualification-') and path == '.github/workflows/nightly.yml'
                        and ' / draft / ' in run.get('display_title', '')):
                    return 'DELETE_TRANSIENT'
            return 'HOLD_UNKNOWN'
    for pattern in cfg['delete_patterns']:
        if re.fullmatch(pattern.replace('{run}', str(rid)), name):
            return 'DELETE_TRANSIENT'
    return 'HOLD_UNKNOWN'


def clean(rid, incoming, output, *, delete=False, get=None, remove=None):
    get = get or api
    remove = remove or (lambda aid: api('/actions/artifacts/' + str(aid), 'DELETE'))
    cfg = policy()
    root = '/actions/runs/' + str(rid)
    report = dict(schema='acf-cleanup-receipt-v1', run_id=rid,
                  delete_requested=delete, result='NOT_ADMITTED', artifacts=[],
                  deleted_bytes=0, candidate_bytes=0)
    output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        output.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')

    try:
        run = get(root)
        snapshot = run_identity(run, rid, cfg)
        if incoming is not None:
            require(run_identity(incoming, rid, cfg) == snapshot, 'STALE_COMPLETION_EVENT')
        report.update(run_attempt=run['run_attempt'], head_sha=run['head_sha'],
                      workflow=run['path'], conclusion=run['conclusion'])

        def current():
            require(run_identity(get(root), rid, cfg) == snapshot, 'RUN_CHANGED')

        jobs = inventory(root + '/jobs?filter=all', 'jobs', get)
        require(bool(jobs) and all(j.get('run_id') == rid
                and j.get('status') == 'completed' for j in jobs), 'JOBS_NOT_TERMINAL')
        rows = inventory(root + '/artifacts', 'artifacts', get)
        require(len({a.get('name') for a in rows}) == len(rows), 'AMBIGUOUS_ARTIFACT_NAME')
        planned = []
        # Validate the entire inventory before the first mutation.
        for a in rows:
            identity = artifact_identity(a, run)
            decision = classify(a['name'], rid, cfg, run)
            item = dict(id=a['id'], name=a['name'], size=a['size_in_bytes'],
                        decision=decision, result='RETAINED')
            report['artifacts'].append(item)
            if decision == 'DELETE_TRANSIENT':
                report['candidate_bytes'] += a['size_in_bytes']
                item['result'] = 'PLANNED'
                planned.append((a, identity, item))
        current()
        report['result'] = 'PREVIEW' if not delete else 'DELETING'
        save()
        if not delete:
            return report
        for original, identity, item in planned:
            current()
            aid = original['id']
            # Never delete an ID merely because a caller supplied its name.
            live = get('/actions/artifacts/' + str(aid))
            require(artifact_identity(live, run) == identity, 'ARTIFACT_CHANGED')
            current()
            try:
                remove(aid)
            except (OSError, subprocess.SubprocessError):
                # A timed-out DELETE may already have completed; no blind replay.
                remaining = inventory(root + '/artifacts', 'artifacts', get)
                if any(x['id'] == aid for x in remaining):
                    item['result'] = 'DELETE_FAILED'
                    raise
            item['result'] = 'DELETED'
            report['deleted_bytes'] += original['size_in_bytes']
            save()
        current()
        remaining = inventory(root + '/artifacts', 'artifacts', get)
        require(not ({a['id'] for a, _, _ in planned} & {a['id'] for a in remaining}),
                'DELETE_NOT_CONFIRMED')
        report['result'] = ('COMPLETE_WITH_HOLDS' if any(
            a['decision'].startswith('HOLD_') for a in report['artifacts']) else 'COMPLETE')
        return report
    except Exception as exc:
        report['result'] = 'FAILED' if report['result'] == 'DELETING' else 'NOT_ADMITTED'
        report['error'] = str(exc) if isinstance(exc, ValueError) and re.fullmatch(
            '[A-Z_]{1,80}', str(exc)) else type(exc).__name__
        raise
    finally:
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    require(os.environ.get('GITHUB_REPOSITORY') == REPO
            and os.environ.get('GITHUB_REF') == 'refs/heads/main'
            and os.environ.get('GITHUB_WORKFLOW_REF') ==
            REPO + '/.github/workflows/artifact-cleanup.yml@refs/heads/main',
            'UNTRUSTED_CLEANUP_CALLER')
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    kind = os.environ.get('GITHUB_EVENT_NAME')
    if kind == 'workflow_run':
        require(event.get('action') == 'completed', 'NOT_COMPLETION_EVENT')
        incoming = event['workflow_run']
        rid, delete = incoming['id'], True
    elif kind == 'workflow_dispatch':
        incoming = None
        inputs = event['inputs']
        require(re.fullmatch('[1-9][0-9]*', str(inputs.get('run_id', '')))
                and inputs.get('delete', 'false') in ('true', 'false'), 'INVALID_MANUAL_INPUT')
        rid, delete = int(inputs['run_id']), inputs.get('delete', 'false') == 'true'
    else:
        raise ValueError('UNSUPPORTED_EVENT')
    report = clean(rid, incoming, args.output, delete=delete)
    print('ACF:', report['result'], 'candidate bytes:', report['candidate_bytes'],
          'deleted bytes:', report['deleted_bytes'])
    for row in report['artifacts']:
        if row['decision'].startswith('HOLD_'):
            # Do not print attacker-controlled names as workflow commands.
            print('Retained unclassified or ambiguous artifact ID:', row['id'])


if __name__ == '__main__':
    main()
