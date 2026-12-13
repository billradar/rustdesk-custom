"""Read-only historical ACF inventory; no historical artifact downloads."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlencode

from scripts.ci import artifact_cleanup as acf

MAX_RUNS = 20
MAX_METADATA = 4 * 1024**2


def parse_ids(value):
    if not value:
        return []
    ids = value.split(',')
    acf.require(len(ids) <= MAX_RUNS and all(re.fullmatch('[1-9][0-9]{0,19}', i) for i in ids)
                and len(set(ids)) == len(ids), 'INVALID_RUN_IDS')
    return [int(i) for i in ids]


def discover(get, limit):
    """Bounded recent scan, not a claim of complete historical coverage."""
    acf.require(type(limit) is int and 1 <= limit <= MAX_RUNS, 'INVALID_SCAN_LIMIT')
    rows = {}
    for path in acf.policy()['workflows']:
        stem = path.rsplit('/', 1)[-1]
        data = get('/actions/workflows/' + stem + '/runs?' + urlencode(
            dict(status='completed', event='workflow_dispatch', per_page=limit)))
        batch = data['workflow_runs']
        acf.require(isinstance(batch, list) and len(batch) <= limit, 'INVALID_RUN_PAGE')
        for row in batch:
            rid = row['id']
            acf.require(acf.positive(rid) and rid not in rows, 'DUPLICATE_RUN')
            rows[rid] = row['created_at']
    return sorted(rows, key=lambda rid: (rows[rid], rid), reverse=True)[:limit]


def snapshot(rid, directory, get=acf.api):
    report = acf.clean(rid, None, directory / 'preview.json', get=get)
    root = '/actions/runs/' + str(rid)
    run = get(root)
    identity = list(acf.run_identity(run, rid, acf.policy()))
    rows = acf.inventory(root + '/artifacts', 'artifacts', get)
    items = {a['id']: a for a in rows}
    acf.require(set(items) == {a['id'] for a in report['artifacts']}
                and run['run_attempt'] == report['run_attempt']
                and run['head_sha'] == report['head_sha'], 'PREVIEW_CHANGED')
    entries = []
    for item in report['artifacts']:
        a = items[item['id']]
        ident = list(acf.artifact_identity(a, run))
        acf.require(ident[:3] == [item['id'], item['name'], item['size']], 'PREVIEW_CHANGED')
        entries.append(dict(identity=ident, decision=item['decision'], expired=a['expired']))
    acf.require(list(acf.run_identity(get(root), rid, acf.policy())) == identity, 'RUN_CHANGED')
    return dict(run=identity, artifacts=sorted(entries, key=lambda a: a['identity'][0]))


def prepare(ids, directory, *, get=acf.api):
    """Create a bounded JSON inventory only. Never read historical ZIP files."""
    acf.require(0 < len(ids) <= MAX_RUNS and len(set(ids)) == len(ids)
                and all(acf.positive(rid) for rid in ids), 'INVALID_RUN_IDS')
    directory.mkdir(parents=True, exist_ok=False)
    plan = dict(schema='acf-history-plan-v2', runs=[], failures=[])
    with tempfile.TemporaryDirectory(prefix='acf-preview-') as tmp:
        for rid in ids:
            try:
                plan['runs'].append(snapshot(rid, Path(tmp), get))
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
                plan['failures'].append(dict(run_id=rid, error=type(exc).__name__))
    raw = (json.dumps(plan, sort_keys=True, indent=2) + '\n').encode()
    acf.require(len(raw) <= MAX_METADATA, 'PLAN_TOO_LARGE')
    (directory / 'plan.json').write_bytes(raw)
    return plan
