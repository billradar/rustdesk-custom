#!/usr/bin/env python3
"""Record every target's scheduling evidence and selectively recover infrastructure failures."""
from scripts.ci.brf_reason import reason as brf_reason

import json
import os
from pathlib import Path
import re
import subprocess
import zipfile
from datetime import datetime, timezone

WORKFLOWS = {'.github/workflows/tag.yml', '.github/workflows/nightly.yml'}
MAX_ATTEMPTS = 3


def gh(*args):
    return subprocess.run(['gh', *args], check=True, capture_output=True, text=True).stdout


def api(path):
    return json.loads(gh('api', path))


def pages(path, key=None):
    rows = []
    for page in range(1, 101):
        batch = api(path + ('&' if '?' in path else '?') + f'per_page=100&page={page}')
        batch = batch[key] if key else batch
        rows.extend(batch)
        if len(batch) < 100:
            return rows
    raise ValueError('Reliability evidence pagination limit reached')


def latest_jobs(rows):
    """Keep each logical job's newest execution, including prior successful targets."""
    found = {}
    for row in rows:
        key = row['name']
        order = lambda job: (job.get('run_attempt', 0), job.get('created_at') or '', job['id'])
        if key not in found or order(row) > order(found[key]):
            found[key] = row
    return list(found.values())


def seconds(start, end):
    if not start or not end:
        return None
    return max(0, int((datetime.fromisoformat(end.replace('Z', '+00:00')) -
                       datetime.fromisoformat(start.replace('Z', '+00:00'))).total_seconds()))


def target_job(job):
    # Only leaf compilation jobs; never source preparation, aggregate, signing or publication.
    return bool(re.search(r' / (?:android|linux|macos)-(?:x86_64|aarch64|armv7)-(?:standard|sos)$', job['name'])
                or re.search(r' / unattended-wayland-(?:standard|sos)-(?:x86_64|aarch64)$', job['name'])
                or re.search(r'^(?:windows-build|04A · Windows|04A · Build Stable Windows targets) / build/windows-(?:standard|sos|aarch64-standard|aarch64-sos)$', job['name']))


def classify(job, annotations, log):
    if job.get('conclusion') == 'success':
        return 'PASS'
    if job.get('conclusion') == 'skipped':
        return 'SKIPPED'
    if job.get('conclusion') not in ('failure', 'cancelled'):
        return 'UNKNOWN'
    shared = brf_reason(job, annotations, log)
    if shared != 'BUILD_OR_UNKNOWN':
        return shared
    # Older CD annotations can omit annotation_level.
    messages = '\n'.join(a.get('message', '') for a in annotations)
    if not job.get('steps') and ('Due to capacity constraints' in messages or
            'The job was not acquired by Runner of type hosted' in messages):
        return 'RUNNER_CAPACITY'
    # Specific SDK installer evidence, not a generic compiler/Gradle exception.
    if ('INFRASTRUCTURE: SDK_INSTALL_RETRY_EXHAUSTED' in log or
            ('Archive is not a ZIP archive' in log and
             'Install Android SDK Platform' in log and 'Failed to install the following SDK components' in log)):
        return 'SDK_DOWNLOAD'
    return 'BUILD_OR_UNKNOWN'


def report_job(job, reason):
    executed = bool(job.get('steps'))
    failed = next((step for step in job.get('steps') or []
                   if step.get('conclusion') in ('failure','timed_out')), {})
    return dict(failed_step=failed.get('name'), failed_step_number=failed.get('number'), id=job['id'], name=job['name'], conclusion=job.get('conclusion'),
                runner_labels=job.get('labels', []), runner_name=job.get('runner_name', ''),
                created_at=job.get('created_at'), started_at=job.get('started_at'),
                completed_at=job.get('completed_at'), executed_steps=executed,
                queue_seconds=seconds(job.get('created_at'), job.get('started_at')) if executed else None,
                unassigned_seconds=seconds(job.get('created_at'), job.get('completed_at')) if not executed and reason == 'RUNNER_CAPACITY' else None,
                execution_seconds=seconds(job.get('started_at'), job.get('completed_at')) if executed else None,
                reason=reason, retry_eligible=target_job(job) and reason in ('RUNNER_CAPACITY', 'RUNNER_SHUTDOWN', 'RUNNER_COMMUNICATION_LOSS', 'SDK_DOWNLOAD')
                and not any(s.get('conclusion') == 'success' and s.get('name', '').startswith('Upload ') for s in job.get('steps', [])))


def verify_run(run, repo):
    if (run.get('repository', {}).get('full_name') != repo
            or run.get('head_repository', {}).get('full_name') != repo
            or run.get('event') != 'workflow_dispatch' or run.get('head_branch') != 'main'
            or run.get('path', '').split('@')[0] not in WORKFLOWS
            or run.get('status') != 'completed'
            or not re.fullmatch(r'[0-9a-f]{40}', run.get('head_sha', ''))):
        raise ValueError('Untrusted build recovery context')
    # Publication mode must always be explicitly handled by a human.
    title = run.get('display_title', '')
    policy = 'true|false|auto' if run['path'].split('@')[0] == '.github/workflows/nightly.yml' else 'true|false'
    return bool(re.search(r' / (?:dry-run|draft)(?: / wayland=(?:' + policy + r'))? / android-signing=(?:true|false)(?: / identity=(?:auto|manual|[0-9a-f]{64}))?$', title))


def recovery_snapshot(repo, run, jobs, candidates):
    from scripts.ci.cd_recovery import audit
    return audit(repo, run, jobs, [j['id'] for j in candidates], api, target_job)


def process(event, repo, output):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError('Invalid repository')
    incoming = event['workflow_run']
    run_id = int(incoming['id'])
    run = api(f'repos/{repo}/actions/runs/{run_id}')
    retry_mode = verify_run(dict(run, status='completed'), repo)
    if (run.get('status') != 'completed' or run.get('run_attempt') != incoming.get('run_attempt')
            or run['head_sha'] != incoming['head_sha']):
        report = dict(schema='build-reliability-v1', run_id=run_id,
                      event_attempt=incoming.get('run_attempt'), current_attempt=run.get('run_attempt'),
                      recovery='SKIPPED_STALE_EVENT')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + '\n')
        return report
    jobs = latest_jobs(pages(f'repos/{repo}/actions/runs/{run_id}/jobs?filter=all', 'jobs'))
    report = dict(schema='build-reliability-v1', run_id=run_id, attempt=run['run_attempt'],
                  custom_sha=run['head_sha'], workflow=run['path'], created_at=run['created_at'],
                  observed_at=datetime.now(timezone.utc).isoformat(), jobs=[], recovery='NOT_NEEDED')
    for job in jobs:
        annotations, log = [], ''
        if job.get('conclusion') in ('failure', 'cancelled'):
            check = re.fullmatch(r'https://api.github.com/repos/' + re.escape(repo) + r'/check-runs/([1-9][0-9]*)', job.get('check_run_url', ''))
            if check:
                annotations = pages(f'repos/{repo}/check-runs/{check.group(1)}/annotations')
            if target_job(job) and job.get('steps'):
                try:
                    log = gh('api', f'repos/{repo}/actions/jobs/{job["id"]}/logs')
                except subprocess.CalledProcessError:
                    pass  # Unknown is not retryable; no raw log output/persistence.
        reason = classify(job, annotations, log)
        report['jobs'].append(report_job(job, reason))
    # Older pre-Lite jobs retain read-only diagnostics, never retry authority.
    legacy_admission = any(j['name'].startswith('Coordinate ') and j['name'].endswith('build admission') for j in jobs)
    report['retired_admission_review'] = legacy_admission
    candidates = [j for j in report['jobs'] if j['retry_eligible']]
    blockers = [j['id'] for j in report['jobs']
                if j['conclusion'] not in ('success', 'skipped') and not j['retry_eligible']]
    report['blocking_job_ids'] = blockers
    output.parent.mkdir(parents=True, exist_ok=True)
    # Save evidence before any mutation, and update it even when the API rejects a retry.
    try:
        if candidates:
            report['recovery'] = 'RETIRED_ADMISSION_REVIEW' if legacy_admission else 'MANUAL_REVIEW'
            if (not blockers and not legacy_admission and retry_mode and run['conclusion'] == 'failure' and run['run_attempt'] < MAX_ATTEMPTS
                    and os.environ.get('BUILD_INFRA_AUTO_RETRY_ENABLED', 'true') == 'true'):
                # A historical ancestor cannot regain release worker privileges.
                comparison = api(f'repos/{repo}/compare/{run["head_sha"]}...main')
                if comparison['status'] not in ('ahead', 'identical'):
                    raise ValueError('Recovery source is not in main history')
                if comparison['status'] != 'identical':
                    report['recovery_reason'] = 'STALE_MAIN'
                    return report
                try:
                    evidence = recovery_snapshot(repo, run, jobs, candidates)
                    report['evidence_digest'] = evidence
                    if recovery_snapshot(repo, run, jobs, candidates) != evidence:
                        report['recovery_reason'] = 'RECOVERY_STATE_CHANGED'
                        return report
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
                    code = str(exc)
                    report['recovery_reason'] = code if re.fullmatch('[A-Z_]{3,64}',code) else 'INVALID_EVIDENCE'
                    return report
                fresh = api(f'repos/{repo}/actions/runs/{run_id}')
                if (not verify_run(fresh, repo) or any(fresh.get(k) != run.get(k) for k in
                        ('id', 'run_attempt', 'head_sha', 'path', 'display_title', 'conclusion'))):
                    raise ValueError('Run changed while selecting recovery')
                chosen = candidates[0]
                report.update(recovery='REQUESTING', retry_job_id=chosen['id'])
                output.write_text(json.dumps(report, indent=2) + '\n')
                try:
                    gh('api', '--method', 'POST', f'repos/{repo}/actions/jobs/{chosen["id"]}/rerun')
                except (OSError, subprocess.SubprocessError):
                    report['recovery'] = 'REQUEST_UNCONFIRMED'
                    raise
                report['recovery'] = 'REQUESTED'
        return report
    finally:
        output.write_text(json.dumps(report, indent=2) + '\n')
        from scripts.validation.summary import publish, dashboard
        publish('dashboard', dashboard, run=run, jobs=jobs, recovery=report,
                maximum=MAX_ATTEMPTS, evidence=report)


def main():
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    result = process(event, os.environ['GITHUB_REPOSITORY'], Path('.work/build-reliability/report.json'))
    if result.get('recovery') != 'SKIPPED_STALE_EVENT':
        from scripts.validation.summary_dashboard import publish_run
        publish_run(os.environ['GITHUB_REPOSITORY'], event['workflow_run']['id'], result, MAX_ATTEMPTS,
                    Path('.work/build-reliability/dashboard-evidence.json'))


if __name__ == '__main__':
    main()
