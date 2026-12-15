"""Shared diagnosis only. Each caller owns its recovery permissions."""

def unfinished_step(job):
    """Return explicit last in-progress metadata, not an inferred step failure."""
    if job.get('conclusion') not in ('failure', 'cancelled', 'timed_out', 'startup_failure'):
        return {}
    active = [s for s in job.get('steps') or []
              if s.get('status') == 'in_progress' and s.get('started_at')
              and not s.get('completed_at') and not s.get('conclusion')]
    return active[0] if len(active) == 1 else {}


def reason(job, annotations, log):
    if job.get('conclusion') not in ('failure','cancelled'):
        return 'NOT_FAILED'
    msgs = '\n'.join(a.get('message','') for a in annotations if a.get('annotation_level') == 'failure')
    if not job.get('steps') and ('Due to capacity constraints' in msgs or 'The job was not acquired by Runner of type hosted' in msgs):
        return 'RUNNER_CAPACITY'
    if 'The hosted runner lost communication with the server' in msgs:
        return 'RUNNER_COMMUNICATION_LOSS'
    if job['conclusion']=='failure' and 'The runner has received a shutdown signal.' in log:
        return 'RUNNER_SHUTDOWN'
    if job['conclusion']=='failure' and any(s.get('name')=='Android official host dependencies' and s.get('conclusion')=='failure' for s in job.get('steps',[])) and 'INFRASTRUCTURE: SDK_INSTALL_RETRY_EXHAUSTED' in log:
        return 'SDK_DOWNLOAD'
    if (job['conclusion'] == 'failure' and 'macos' in job.get('name', '').lower()
            and 'INFRASTRUCTURE: COCOAPODS_DNS_RETRY_EXHAUSTED' in log):
        return 'COCOAPODS_DNS_EXHAUSTED'
    return dependency_reason(job, log)


def dependency_reason(job, log):
    """Only diagnose a single failed dependency step, never a generic exit code."""
    import re
    failed = [s.get('name', '') for s in job.get('steps') or [] if s.get('conclusion') == 'failure']
    if job.get('conclusion') != 'failure' or len(failed) != 1:
        return 'BUILD_OR_UNKNOWN'
    if re.search(r'NO_PUBKEY|BADSIG|EXPKEYSIG|invalid signature|signatures? (?:were|could)|hash sum mismatch|checksum mismatch|certificate verification failed|authentication failed|unmet dependencies|unable to locate package|permission denied|fatal error:|error\[E\d+\]', log, re.I):
        return 'BUILD_OR_UNKNOWN'
    if 'dtolnay/rust-toolchain@' in failed[0]:
        if re.search(r"error: could not download file from 'https://static\.rust-lang\.org/dist/[^'\n]+' .*dns error: failed to lookup address information", log):
            return 'RUST_TOOLCHAIN_DNS'
    if failed[0] == 'Android official host dependencies':
        lines = log.splitlines()
        errors = [i for i, line in enumerate(lines) if re.search(r'Err:\d+ |E: Failed to fetch ', line)]
        if not errors or re.search(r'\b(?:401 Unauthorized|404 Not Found)|is not signed|invalid credentials', log, re.I):
            return 'BUILD_OR_UNKNOWN'
        for i in errors:
            line = lines[i]
            if not re.search(r'https?://(?:(?:[a-z]{2}\.)?archive\.ubuntu\.com|security\.ubuntu\.com|ports\.ubuntu\.com|packages\.microsoft\.com)/', line):
                return 'BUILD_OR_UNKNOWN'
            detail = line
            if i+1 < len(lines) and re.match(r'^(?:\S+Z )?\s+', lines[i+1]):
                detail += ' ' + lines[i+1]
            if '403 Forbidden' in detail:
                if not re.search(r'https://packages\.microsoft\.com/ubuntu/24\.04/prod(?:/dists/| )noble[/ ]InRelease\b', line):
                    return 'BUILD_OR_UNKNOWN'
            elif not re.search(r'\b(?:429 Too Many Requests|50[0234] [A-Z])|Connection timed out|Temporary failure resolving', detail):
                return 'BUILD_OR_UNKNOWN'
        return 'APT_REPOSITORY_FAILURE'
    return 'BUILD_OR_UNKNOWN'
