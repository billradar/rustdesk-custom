"""Shared diagnosis only. Each caller owns its recovery permissions."""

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
    return 'BUILD_OR_UNKNOWN'
