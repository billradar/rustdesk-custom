"""Plan or explicitly submit one reviewed Mac Intel formal fixture rerun."""

import argparse
import json
import re
import subprocess

from scripts.release.candidate_evidence import TARGETS, expected_name

from scripts.validation.build_reliability import WORKFLOWS, api, classify, gh, pages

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


def inspect(run_id, reviewed_sha, execute_job=None):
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
    if decision['decision'] != 'WOULD_RERUN':
        return decision
    if execute_job is not None:
        if execute_job != decision['job_id']:
            return {'decision': 'TARGET_CHANGED'}
        job = next(job for job in jobs if job.get('id') == execute_job)
        variant = TARGET.fullmatch(job['name'])[1]
        expected = {expected_name(target) for target in TARGETS - {f'macos-x86_64-{variant}'}}
        available = [item['name'] for item in artifacts
                     if item.get('name') in expected and item.get('expired') is False]
        if len(available) != len(expected) or set(available) != expected:
            return {'decision': 'RETAINED_REPORTS_UNAVAILABLE'}
    fresh = api(path)
    fields = ('id', 'head_sha', 'run_attempt', 'status', 'conclusion')
    if any(fresh.get(field) != run.get(field) for field in fields):
        return {'decision': 'STALE_SNAPSHOT'}
    if execute_job is None:
        return decision
    try:
        gh('api', '--method', 'POST', f'repos/{REPO}/actions/jobs/{execute_job}/rerun')
    except subprocess.CalledProcessError:
        # A failed client call does not establish that GitHub rejected the write.
        # Reconcile once and never send a second request from this invocation.
        try:
            observed = api(path)
        except subprocess.CalledProcessError:
            return dict(decision, decision='REQUEST_UNCONFIRMED')
        if (observed.get('head_sha') == reviewed_sha
                and (observed.get('run_attempt') == 2 or observed.get('status') in {'queued', 'in_progress'})):
            return dict(decision, decision='RUN_ADVANCED_AFTER_REQUEST')
        return dict(decision, decision='REQUEST_UNCONFIRMED')
    return dict(decision, decision='REQUESTED')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int)
    parser.add_argument('--reviewed-sha', required=True, help='Exact commit for which the formal dependency graph was audited')
    parser.add_argument('--execute-job', type=int, help='Submit for this exact reviewed job ID only')
    args = parser.parse_args()
    if args.run_id <= 0:
        parser.error('run ID must be positive')
    if args.execute_job is not None and args.execute_job <= 0:
        parser.error('job ID must be positive')
    try:
        result = inspect(args.run_id, args.reviewed_sha, args.execute_job)
    except (subprocess.CalledProcessError, ValueError):
        print(json.dumps({'decision': 'EVIDENCE_UNAVAILABLE'}))
        return 2
    print(json.dumps(result))
    return 2 if args.execute_job is not None and result['decision'] != 'REQUESTED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
