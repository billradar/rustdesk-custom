"""CI-only retries for immutable dependency fetches. Never replay a build."""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

TRANSIENT = re.compile(r'could not resolve (?:host|hostname)|temporary failure in name resolution|connection (?:timed out|reset)|operation timed out|(?:returned error:|response.*got|HTTP/\S+) (?:429|502|503|504)\b', re.I)
PERMANENT = re.compile(r'checksum|signature|certificate|authentication|permission denied|unauthorized|forbidden|not found|couldn.t find remote ref|lock file|lockfile|failed to select|\b(?:401|403|404)\b', re.I)


# Classification only: these hints must never drive retry or print matched text.
HTTP_STATUS = r'(?:returned error:[ \t]*|\bgot[ \t]+|\bHTTP(?:/[0-9.]+)?[ \t]+)'
CARGO_DIAGNOSTICS = tuple((category, re.compile(pattern, re.I)) for category, pattern in (
    ('CERTIFICATE', r'\b(?:SSL certificate problem|certificate verif(?:y|ication) failed|certificate has expired|self-signed certificate|unable to get local issuer certificate)\b'),
    ('DEPENDENCY_INTEGRITY', r'\b(?:checksum|hash|signature) mismatch\b|\binvalid (?:checksum|signature)\b'),
    ('LOCKFILE', r'\b(?:lock[ -]?file\b[^\n]*needs? to be updated|failed to parse lock[ -]?file|lock[ -]?file version \d+ requires)\b'),
    ('AUTH_OR_PERMISSION', r'\b(?:authentication failed|could not read username|permission denied)\b|' + HTTP_STATUS + r'(?:401|403)\b'),
    ('RATE_LIMIT', r'\btoo many requests\b|' + HTTP_STATUS + r'429\b'),
    ('HTTP_NOT_FOUND', HTTP_STATUS + r'404\b'),
    ('HTTP_SERVER_ERROR', HTTP_STATUS + r'50[0234]\b'),
    ('DNS', r'\bcould not resolve (?:host|hostname|proxy)\b|\btemporary failure in name resolution\b|\bfailed to (?:look up|lookup) address information\b'),
    ('NETWORK_TRANSPORT', r'\b(?:empty reply from server|could not connect to server|failed to connect to|connection (?:timed out|reset|refused)|operation timed out|operation too slow|remote end hung up unexpectedly|early EOF)\b'),
    ('DEPENDENCY_RESOLUTION', r'\bfailed to select a version\b|\brevision [a-f0-9]+ not found\b|\bcouldn.t find remote ref\b'),
))
ANSI_CSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


def cargo_failure_category(log):
    """Return a fixed diagnostic label, never any child output."""
    log = ANSI_CSI.sub('', log)
    return next((category for category, pattern in CARGO_DIAGNOSTICS if pattern.search(log)), 'UNKNOWN')


def run(command, kind, timeout):
    start = time.monotonic()
    deadline = start + timeout
    retries = 0
    for delay in (10, 30, 0):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return 124
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              start_new_session=True) as proc:
            try:
                data = proc.communicate(timeout=remaining)[0]
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate()
                print(f'BRF {kind}: timeout after {timeout}s', file=sys.stderr)
                return 124
        status = proc.returncode
        log = data.decode('utf-8', 'replace')
        # Do not print Git URLs, credentials or raw child diagnostics.
        print(f'BRF {kind}: status={status} retries={retries} elapsed={time.monotonic()-start:.1f}s',
              file=sys.stderr, flush=True)
        if status <= 0 or PERMANENT.search(log) or not TRANSIENT.search(log):
            break
        if not delay or time.monotonic() + delay >= deadline:
            break
        retries += 1
        time.sleep(delay)
    if kind == 'cargo' and status:
        category = cargo_failure_category(log) if status > 0 else 'PROCESS_SIGNAL'
        print(f'BRF cargo fetch diagnostic: {category}', file=sys.stderr, flush=True)
    return status if status >= 0 else 128 - status


def main(args):
    if os.environ.get('BUILD_CHANNEL') != 'ci':
        raise ValueError('CI only')
    if args[0] == 'git':
        _, tree, ref = args
        return run(['git', '-C', tree, 'fetch', '--depth=1', 'origin', ref], 'git', 300)
    if args == ['cargo'] and os.environ.get('PLATFORM_ARCH') == 'x86_64':
        lock = Path('Cargo.lock')
        before = lock.read_bytes()
        status = run(['cargo', 'fetch', '--locked', '--target', 'x86_64-apple-darwin'], 'cargo', 600)
        if lock.read_bytes() != before:
            raise ValueError('Cargo.lock changed during fetch')
        return status
    raise ValueError('unexpected fetch request')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
