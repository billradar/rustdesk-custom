#!/usr/bin/env python3
"""BRF: retry only pod install on a transient CocoaPods CDN lookup failure."""
import os
import re
import subprocess
import sys
import time

DNS = re.compile(rb"(?:could not resolve host: |couldn't resolve host name for https://)cdn\.cocoapods\.org(?=[/\s'\"]|$)", re.I)
DENY = re.compile(rb"checksum|signature|certificate|authentication|permission denied|access denied|unauthorized|forbidden|compatible versions|conflict|invalid podfile|\b(?:401|403|404)\b", re.I)
EXHAUSTED = 'INFRASTRUCTURE: COCOAPODS_DNS_RETRY_EXHAUSTED'


def main(args):
    command = [os.environ['BRF_REAL_POD'], *args]
    if args[:1] != ['install']:
        os.execv(command[0], command)
    # Flutter captures both streams. Preserve them separately and only return
    # the final attempt so an earlier error cannot poison a successful build.
    for attempt, delay in enumerate((10, 30, 0)):
        result = subprocess.run(command, capture_output=True)
        log = result.stdout + b'\n' + result.stderr
        if result.returncode != 1 or not DNS.search(log) or DENY.search(log):
            break
        if not delay:
            print(EXHAUSTED, file=sys.stderr, flush=True)
            break
        print(f'BRF: CocoaPods CDN DNS retry {attempt + 1}/2 in {delay}s', file=sys.stderr, flush=True)
        time.sleep(delay)
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
