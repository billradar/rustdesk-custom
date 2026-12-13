"""Read-only correlation of accepted BRF requests with the next attempt."""
import json
import os
from pathlib import Path

from scripts.validation import summary as ui
from scripts.validation.summary_dashboard import api, pages, read_artifact


def correlate(run, jobs, report):
    attempt = run['run_attempt']
    if (report.get('run_id') != run['id'] or report.get('attempt') != attempt - 1
            or report.get('custom_sha') != run['head_sha']):
        return None
    if run['path'] == '.github/workflows/dry-run-manual.yml':
        if report.get('schema') != 'brf-ci-recovery-v1' or report.get('result') != 'REQUEST_ACCEPTED':
            return None
        selected = report.get('candidate_job_id')
        reasons = [x['reason'] for x in report['failed_targets'] if x['job_id'] == selected]
    elif run['path'] in ('.github/workflows/nightly.yml', '.github/workflows/tag.yml'):
        if report.get('schema') != 'build-reliability-v1' or report.get('recovery') != 'REQUESTED':
            return None
        selected = report.get('retry_job_id')
        reasons = [x['reason'] for x in report['jobs'] if x['id'] == selected]
    else:
        return None
    old = [j for j in jobs if j['id'] == selected and j.get('run_attempt') == attempt - 1
           and j['conclusion'] in ('failure', 'cancelled')]
    if len(old) != 1 or len(reasons) != 1:
        return None
    new = [j for j in jobs if j.get('run_attempt') == attempt and j['name'] == old[0]['name']]
    if len(new) != 1 or new[0].get('conclusion') not in ('success', 'failure', 'cancelled', 'timed_out'):
        return None
    return [('Target', old[0]['name']), ('Diagnosis', reasons[0]), ('Previous job', selected),
            ('Next job', new[0]['id']), ('Target outcome', new[0]['conclusion']),
            ('Workflow outcome', run['conclusion']),
            ('Elapsed including queue', ui.duration(old[0].get('completed_at'), new[0].get('completed_at')))]


def previous(repo, run):
    rid, attempt = run['id'], run['run_attempt'] - 1
    drf = run['path'] == '.github/workflows/dry-run-manual.yml'
    prefix = f'brf-drf-recovery-{rid}-attempt-{attempt}-' if drf else f'build-reliability-{rid}-{attempt}-'
    path = f'repos/{repo}/actions'
    for page in range(1, 4):
        rows = api(f'{path}/artifacts?per_page=100&page={page}')['artifacts']
        for row in rows:
            observer = row['workflow_run']['id']
            if row['expired'] or row['name'] != prefix + str(observer):
                continue
            source = api(f'{path}/runs/{observer}')
            if (source.get('event') == 'workflow_run' and source.get('head_branch') == 'main'
                    and source.get('path') == '.github/workflows/build-reliability.yml'
                    and (source.get('head_repository') or {}).get('full_name') == repo):
                return read_artifact(repo, observer, row['name'], 'report.json')
        if len(rows) < 100:
            break
    return {}


def main():
    run = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())['workflow_run']
    repo = os.environ['GITHUB_REPOSITORY']
    if run['run_attempt'] < 2 or run['head_repository']['full_name'] != repo:
        return
    report = previous(repo, run)
    rows = None
    if report:
        jobs = pages(f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=all", 'jobs')
        rows = correlate(run, jobs, report)
    ui.publish('retry-outcome', ui.card, 'BRF request follow-up',
               rows or [('Attribution', 'Unconfirmed. No matching accepted request and job pair.')])


if __name__ == '__main__':
    main()
