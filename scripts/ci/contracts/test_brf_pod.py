import io
import subprocess
import unittest
from unittest.mock import patch

from scripts.build import brf_pod as pod
from scripts.ci.brf_reason import reason

DNS = b"fatal: unable to access 'https://cdn.cocoapods.org/': Could not resolve host: cdn.cocoapods.org"


class PodRecovery(unittest.TestCase):
    def invoke(self, *responses):
        self.err = io.TextIOWrapper(io.BytesIO())
        with patch.dict('os.environ', BRF_REAL_POD='/path with spaces/pod'), \
             patch.object(pod.subprocess, 'run', side_effect=[
                 subprocess.CompletedProcess([], code, b'', msg) for code, msg in responses
             ]) as run, patch.object(pod.time, 'sleep') as sleep, \
             patch('sys.stderr', self.err), patch('sys.stdout', io.TextIOWrapper(io.BytesIO())):
            code = pod.main(['install', '--verbose'])
        self.assertEqual(run.call_args.args[0], ['/path with spaces/pod', 'install', '--verbose'])
        return code, run.call_count, sleep.call_count

    def test_success(self):
        self.assertEqual(self.invoke((1, DNS), (0, b'')), (0, 2, 1))
        self.assertNotIn(DNS, self.err.buffer.getvalue())

    def test_exhaustion(self):
        self.assertEqual(self.invoke(*[(1, DNS)] * 3), (1, 3, 2))
        log = self.err.buffer.getvalue().decode()
        job = dict(name='native / macos · x86_64 · standard', conclusion='failure')
        self.assertEqual(reason(job, [], log), 'COCOAPODS_DNS_EXHAUSTED')
        job['conclusion'] = 'cancelled'
        self.assertEqual(reason(job, [], log), 'BUILD_OR_UNKNOWN')

    def test_permanent_and_mixed_errors(self):
        for msg in (b'compile failure', DNS + b'\nchecksum mismatch', DNS + b'\n403',
                    DNS + b'\nInvalid Podfile', DNS + b'.example.org'):
            self.assertEqual(self.invoke((1, msg)), (1, 1, 0))
        self.assertEqual(self.invoke((130, DNS)), (130, 1, 0))

    def test_passthrough(self):
        with patch.dict('os.environ', BRF_REAL_POD='/bin/pod'), \
             patch.object(pod.os, 'execv', side_effect=SystemExit) as execute, self.assertRaises(SystemExit):
            pod.main(['--version'])
        execute.assert_called_once_with('/bin/pod', ['/bin/pod', '--version'])
