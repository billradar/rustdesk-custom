"""Bounded same-attempt recovery for independent Nightly dry-run workers."""
import os
import re
import time

from scripts.ci.brf_reason import reason
from scripts.release.qualification import plan
from scripts.validation.build_reliability import api, gh, pages

PREFIX = '04B · Linux + macOS / '
ANDROID = '04C · Android / '
UPLOAD = 'Upload validated target only'
PERMANENT = re.compile(
    r'RETRY_EXHAUSTED|BRF \w+: status=\d+ retries=2|authentication failed|unauthorized|forbidden|permission denied|access denied|'
    r'certificate (?:verify|verification) failed|invalid signature|BADSIG|NO_PUBKEY|'
    r'checksum mismatch|hash sum mismatch|digest mismatch|does not match|'
    r'\b(?:401|403|404) (?:Unauthorized|Forbidden|Not Found)|'
    r'compilation failed|could not compile|build failed due to|fatal error:|error\[E\d+\]|test result: FAILED|'
    r'lock file .*needs to be updated|revision .*not found|operation was cancell?ed', re.I)
TRANSIENT = re.compile(
    r'(?:fatal: unable to access|fatal: unable to look up|error: RPC failed|'
    r'failed to download|failed to fetch|error response from daemon|failed to resolve reference|'
    r'failed to pull|failed to copy|error pulling image|curl: \((?:6|28|56)\))'
    r'[^\n]*(?:could not resolve host|temporary failure in name resolution|'
    r'connection (?:reset by peer|timed out)|i/o timeout|TLS handshake timeout|'
    r'operation timed out|unexpected disconnect|\b50[234]\b)', re.I)


def eligible(job, annotations, log):
    steps = job['steps']
    if job['conclusion'] not in ('failure', 'cancelled'):
        return False
    messages = '\n'.join(a['message'] for a in annotations)
    if PERMANENT.search(messages + '\n' + log) or re.search(
            r'cancel(?:l)?ed by|user cancel|manual cancellation', messages, re.I):
        return False
    category = reason(job, annotations, log)
    if not steps:
        return (category == 'RUNNER_CAPACITY' and job['runner_id'] == 0
                and not job['runner_name']
                and 'The job was not acquired by Runner of type hosted' in messages)
    if any(s['name'] == UPLOAD and s['conclusion'] != 'skipped' for s in steps):
        return False
    failed = [s for s in steps if s['conclusion'] == 'failure']
    if category == 'RUNNER_COMMUNICATION_LOSS' and not failed and job['conclusion'] == 'failure':
        return True
    if job['conclusion'] != 'failure' or len(failed) != 1:
        return False
    step = failed[0]
    if not step['name'].startswith(('Official-compatible compile, package and independent gates',
                                    'Isolated reviewed parser environment', 'Run dtolnay/rust-toolchain@',
                                    'Run actions/checkout@', 'Run actions/download-artifact@')):
        return False
    if category in ('RUST_TOOLCHAIN_DNS', 'RUNNER_SHUTDOWN'):
        return True
    # Do not match an earlier recovered download in a different step.
    lines = [line for line in log.splitlines()
             if step['started_at'][:19] <= line[:19] <= step['completed_at'][:19]]
    errors = [line for line in lines if re.search(
        r'(?i)(?:##\[error\]|\b(?:fatal|error):|error response from daemon|curl: \()', line)
        and 'Process completed with exit code' not in line]
    return bool(errors and errors[-1] in lines[-20:] and TRANSIENT.search(errors[-1]))


def select(rows, jobs, run, sha):
    expected = {}
    for row in rows:
        p, a, v = (row[k] for k in ('platform', 'arch', 'variant'))
        if p == 'android':
            expected[ANDROID + f'{a} · {v} / android-{a}-{v}'] = row
        elif p in ('linux', 'macos'):
            expected[PREFIX + f'{p} · {a} · {v} / {p}-{a}-{v}'] = row
    workers = [j for j in jobs if j['name'].startswith((PREFIX, ANDROID))]
    names = set(expected) | {ANDROID + 'Targets', PREFIX + 'Targets', PREFIX + 'macOS ARM64 bridge'}
    if len(workers) != len(names) or {j['name'] for j in workers} != names:
        return None
    if any(j['run_id'] != run or j['head_sha'] != sha or j['run_attempt'] != 1
           or j['status'] != 'completed' for j in workers):
        return None
    bad = [j for j in workers if j['conclusion'] != 'success']
    if len(bad) != 1 or bad[0]['name'] not in expected:
        return None
    job = bad[0]
    row = expected[job['name']]
    return (row, job) if job['labels'] == [row['runner']] else None


def main():
    env = os.environ
    run = int(env['GITHUB_RUN_ID'])
    repo = 'repos/' + env['GITHUB_REPOSITORY']
    attempt = int(env['ROUND'])
    if attempt not in (2, 3) or env['GITHUB_RUN_ATTEMPT'] != '1':
        raise ValueError('Unexpected attempt')
    jobs = pages(f'{repo}/actions/runs/{run}/attempts/1/jobs', 'jobs')
    rows = plan('nightly')['selected']
    selected = select(rows, jobs, run, env['GITHUB_SHA'])
    if not selected:
        return
    row, job = selected
    # Require agreement between the Actions job inventory and caller DAG.
    group = 'android' if row['platform'] == 'android' else 'platforms'
    if env['FAILED_GROUP'] != group:
        return
    target = '-'.join(row[k] for k in ('platform', 'arch', 'variant'))
    if attempt == 3:
        previous = [j for j in jobs if j['name'] == 'Recovery 2 / ' + target]
        if (len(previous) != 1 or previous[0]['labels'] != [row['runner']]
                or previous[0]['run_id'] != run or previous[0]['run_attempt'] != 1
                or previous[0]['status'] != 'completed' or previous[0]['head_sha'] != env['GITHUB_SHA']):
            return
        job = previous[0]
    annotations = pages(f"{repo}/check-runs/{job['id']}/annotations")
    log = gh('api', f"{repo}/actions/jobs/{job['id']}/logs") if job['steps'] else ''
    if not eligible(job, annotations, log):
        return
    time.sleep(15 if attempt == 2 else 45)
    if api(f'{repo}/actions/runs/{run}')['status'] != 'in_progress':
        return
    print(f"Eligible infrastructure failure in job {job['id']}, retry {target} ({attempt}/3)")
    with open(env['GITHUB_OUTPUT'], 'a') as out:
        for key in ('platform', 'arch', 'variant', 'runner'):
            print(f'{key}={row[key]}', file=out)


if __name__ == '__main__':
    main()
