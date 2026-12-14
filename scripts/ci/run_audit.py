"""Read-only post-run observations. No release or build-skip authority."""
import argparse
import json
from pathlib import Path
from scripts.ci.worker_labels import CI, worker_names
from scripts.ci.planner import enabled_targets
from scripts.ci.workflow import canonical_matrix
from scripts.ci.worker_timing import timing
from scripts.validation.summary_dashboard import snapshot, pages

REPO = 'billradar/rustdesk-custom'


def route(run):
    path = run['path'].split('@')[0].rsplit('/', 1)[-1]
    if path == 'ci.yml':
        return 'CIF'
    if path == 'dry-run-manual.yml':
        return 'manual-DRF'
    if path not in ('tag.yml', 'nightly.yml'):
        return 'unknown'
    channel = 'Stable' if path == 'tag.yml' else 'Nightly'
    title = run.get('display_title', '')
    if title.endswith(' / formal-v4-test-only'):
        return channel + '-Formal'
    if ' / dry-run / ' in title:
        return channel + '-dry-run'
    return 'other'


def audit(run, jobs, artifacts):
    rid, attempt = run['id'], run['run_attempt']
    kind = route(run)
    names = [a['name'] for a in artifacts if a.get('expired') is False and
             a.get('workflow_run', {}).get('id') == rid and
             a['workflow_run'].get('head_sha') == run['head_sha']]
    suffix = f'{rid}-attempt-{attempt}'
    receipt = 'release-completion' if kind.endswith('-dry-run') else 'ci-evidence'
    result = dict(schema='ci-observation-v1', run=rid, attempt=attempt, sha=run['head_sha'],
                  route=kind, conclusion=run.get('conclusion'), release_eligible=False,
                  skip_targets=[], receipt_present=names.count(f'drf-{receipt}-{suffix}') == 1,
                  gate_artifact_present=names.count('cif-gate-'+suffix) == 1)
    for key, label in [('required_gate','CIF Required Gate'), ('native_gate','native-gate')]:
        matches = [j for j in jobs if j['name'].split(' / ')[-1] == label]
        result[key] = [dict(id=j['id'], attempt=j.get('run_attempt'), result=j.get('conclusion'))
                       for j in matches]
    result['recovery'] = [dict(job=j['id'], prior=j['prior_failure'], attempt=j['run_attempt'],
                               result=j.get('conclusion')) for j in jobs if j.get('prior_failure')]
    targets = list(enabled_targets(canonical_matrix()))
    result["timing"] = timing(jobs, targets)
    entries, _ = worker_names(CI, targets)
    result['expected_targets'] = sorted(tid for tid, _ in entries.values())
    # Fixture names are run-scoped. A rerun may inherit earlier reports.
    result['fixture_reports'] = {
        tid: dict(name=name, matches=names.count(name)) for tid, name in entries.values()
    }
    result['missing_or_duplicate'] = sorted(
        tid for tid, report in result['fixture_reports'].items() if report['matches'] != 1
    )
    return result


def collect(rid):
    run, jobs = snapshot(REPO, rid)
    artifacts = pages(f'repos/{REPO}/actions/runs/{rid}/artifacts', 'artifacts')
    return audit(run, jobs, artifacts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', nargs='+', type=int)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    data = [collect(rid) for rid in args.runs]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2)+'\n')


if __name__ == '__main__':
    main()
