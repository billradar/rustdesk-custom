"""Read-only planning for one reviewed Mac Intel formal fixture rerun."""

import argparse
import json
import re

from scripts.validation.build_reliability import WORKFLOWS, api, classify, pages

REPO = 'billradar/rustdesk-custom'
PREFIX = 'Run all 13 admitted v4 targets without release credentials / '
AGGREGATE = PREFIX + 'Verify all thirteen same-run package reports (no release authority)'
GATE = 'Validate explicit formal v4 dry-run boundary'
TARGET = re.compile(re.escape(PREFIX) + r'Fixture macos x86_64 (standard|sos) \(no publication\)')


def plan(run, jobs, artifacts, annotations, reviewed_sha):
    """Return a candidate for review. The caller must have audited the exact SHA's DAG."""
    if (not re.fullmatch(r'[0-9a-f]{40}', reviewed_sha)
            or run.get('head_sha') != reviewed_sha
            or run.get('repository', {}).get('full_name') != REPO
            or run.get('head_repository', {}).get('full_name') != REPO
            or run.get('event') != 'workflow_dispatch'
            or not run.get('head_branch') or run['head_branch'] == 'main'
            or run.get('path') not in WORKFLOWS
            or run.get('status') != 'completed' or run.get('conclusion') != 'failure'
            or run.get('run_attempt') != 1
            or not re.search(r' / dry-run / wayland=false / android-signing=(?:true|false) / formal-v4-test-only$',
                             run.get('display_title', ''))):
        return {'decision': 'INELIGIBLE_RUN'}

    failed = [job for job in jobs if job.get('name') != AGGREGATE and job.get('conclusion') == 'failure']
    gates = [job for job in jobs if job.get('name') == GATE]
    aggregates = [job for job in jobs if job.get('name') == AGGREGATE]
    if (len(failed) != 1 or len(gates) != 1 or gates[0].get('conclusion') != 'success'
            or len(aggregates) != 1 or aggregates[0].get('conclusion') != 'failure'
            or not any(step.get('name') == 'Reject incomplete target execution' and step.get('conclusion') == 'failure'
                       for step in aggregates[0].get('steps', []))
            or any(job.get('status') != 'completed' or job.get('conclusion') not in {'success', 'failure', 'skipped'}
                   or (not job.get('name', '').startswith(PREFIX) and job.get('name') != GATE
                       and job.get('conclusion') != 'skipped')
                   for job in jobs)):
        return {'decision': 'INELIGIBLE_JOBS'}

    job = failed[0]
    target = TARGET.fullmatch(job.get('name', ''))
    if (not target or type(job.get('id')) is not int or job['id'] <= 0
            or job.get('run_id') != run.get('id') or job.get('run_attempt') != 1
            or classify(job, annotations.get(job['id'], []), '') != 'RUNNER_COMMUNICATION_LOST'):
        return {'decision': 'INELIGIBLE_TARGET'}
    report_name = f'v4-fixture-macos-x86_64-{target[1]}-report'
    if any(item.get('name') == report_name for item in artifacts):
        return {'decision': 'TARGET_REPORT_EXISTS'}
    return {'decision': 'WOULD_RERUN', 'job_id': job['id'], 'run_id': run['id'], 'attempt': 1}


def inspect(run_id, reviewed_sha):
    path = f'repos/{REPO}/actions/runs/{run_id}'
    run = api(path)
    jobs = pages(path + '/jobs?filter=latest', 'jobs')
    artifacts = pages(path + '/artifacts', 'artifacts')
    annotations = {}
    for job in jobs:
        check = re.fullmatch(re.escape(f'https://api.github.com/repos/{REPO}/check-runs/') + r'([1-9][0-9]*)',
                             job.get('check_run_url') or '')
        if check and job.get('conclusion') == 'failure' and TARGET.fullmatch(job.get('name', '')):
            annotations[job['id']] = pages(f'repos/{REPO}/check-runs/{check[1]}/annotations')
    decision = plan(run, jobs, artifacts, annotations, reviewed_sha)
    if decision['decision'] == 'WOULD_RERUN':
        fresh = api(path)
        fields = ('id', 'head_sha', 'run_attempt', 'status', 'conclusion')
        if any(fresh.get(field) != run.get(field) for field in fields):
            return {'decision': 'STALE_SNAPSHOT'}
    return decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int)
    parser.add_argument('--reviewed-sha', required=True, help='Exact commit for which the formal dependency graph was audited')
    args = parser.parse_args()
    if args.run_id <= 0:
        parser.error('run ID must be positive')
    print(json.dumps(inspect(args.run_id, args.reviewed_sha)))


if __name__ == '__main__':
    main()
