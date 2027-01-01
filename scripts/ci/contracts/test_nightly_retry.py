import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.validation import nightly_retry as retry

CAPACITY = [{'annotation_level': 'failure', 'message':
             'The job was not acquired by Runner of type hosted even after multiple attempts'}]
TIME = '2026-12-30T15:43:03Z'
BUILD = 'Official-compatible compile, package and independent gates'


def job(name, runner='ubuntu-22.04'):
    return dict(name=name, id=12, labels=[runner], head_sha='abc', run_id=5,
                run_attempt=1, conclusion='success', status='completed',
                steps=[], runner_id=0, runner_name='')


class NightlyRetry(unittest.TestCase):
    def setUp(self):
        self.rows = retry.plan('nightly')['selected']
        self.jobs = [job(retry.PREFIX + name) for name in ('Targets', 'macOS ARM64 bridge')]
        self.jobs.append(job(retry.ANDROID + 'Targets'))
        for row in self.rows:
            p, a, v = (row[k] for k in ('platform', 'arch', 'variant'))
            if p == 'android':
                self.jobs.append(job(retry.ANDROID + f'{a} · {v} / android-{a}-{v}', row['runner']))
            elif p in ('macos', 'linux'):
                self.jobs.append(job(retry.PREFIX + f'{p} · {a} · {v} / {p}-{a}-{v}', row['runner']))
        self.bad = next(j for j in self.jobs if j['name'].endswith('macos-aarch64-sos'))
        self.bad['conclusion'] = 'cancelled'

    def test_single_exact_target_only(self):
        select = lambda jobs: retry.select(self.rows, jobs, 5, 'abc')
        self.assertEqual(select(self.jobs)[0]['runner'], 'macos-26')
        self.assertIsNone(select(self.jobs[1:]))
        self.assertIsNone(select(self.jobs + [self.bad]))
        for change in [dict(run_attempt=2), dict(head_sha='other'), dict(run_id=6),
                       dict(conclusion='failure'), dict(status='queued')]:
            self.assertIsNone(select([dict(self.jobs[0], **change)] + self.jobs[1:]))
        self.bad['labels'] = ['self-hosted']
        self.assertIsNone(select(self.jobs))

    def test_android_single_failure_and_mixed_failures(self):
        android = next(j for j in self.jobs if j['name'].endswith('android-armv7-standard'))
        android['conclusion'] = 'failure'
        self.assertIsNone(retry.select(self.rows, self.jobs, 5, 'abc'))
        self.bad['conclusion'] = 'success'
        row, selected = retry.select(self.rows, self.jobs, 5, 'abc')
        self.assertIs(selected, android)
        self.assertEqual(row['id'], 'android-armv7-standard')

    def test_capacity(self):
        self.assertTrue(retry.eligible(self.bad, CAPACITY, ''))
        self.assertFalse(retry.eligible(self.bad, [], ''))
        self.assertFalse(retry.eligible(dict(self.bad, runner_id=4), CAPACITY, ''))
        self.assertFalse(retry.eligible(self.bad, CAPACITY + [
            dict(annotation_level='failure', message='Cancelled by owner')], ''))

    def test_network_and_container(self):
        step = dict(name=BUILD, conclusion='failure', started_at=TIME, completed_at=TIME)
        bad = dict(self.bad, steps=[step], conclusion='failure', runner_id=6)
        git = TIME + ' fatal: unable to access repo: Connection reset by peer'
        docker = TIME + ' Error response from daemon: failed to pull: 503 Service Unavailable'
        for log in (git, docker):
            self.assertTrue(retry.eligible(bad, [], log))
        for log in ('error: exit 101', 'EOF', 'error: docker exit 1', 'error: test failed',
                    'error: RPC failed', 'error: failed to download: 401 Unauthorized',
                    git.replace('15:43', '15:42'), git + '\n' + TIME + ' error: build broken'):
            self.assertFalse(retry.eligible(bad, [], log))
        for error in ('permission denied', 'checksum mismatch', 'invalid signature',
                      'certificate verify failed', 'error[E0001]', 'operation was canceled'):
            self.assertFalse(retry.eligible(bad, [], error + '\n' + docker))
        for extra in (dict(name=retry.UPLOAD, conclusion='success'), step):
            self.assertFalse(retry.eligible(dict(bad, steps=[step, extra]), [], git))

    def test_bounded_rounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'out'
            for n in (2, 3, 4):
                jobs = self.jobs + ([dict(self.bad, name='Recovery 2 / macos-aarch64-sos')] if n == 3 else [])
                with patch.dict(os.environ, GITHUB_RUN_ID='5', GITHUB_REPOSITORY='test/repo',
                                GITHUB_SHA='abc', FAILED_GROUP='platforms', ROUND=str(n), GITHUB_RUN_ATTEMPT='1',
                                GITHUB_OUTPUT=str(output)), patch.object(retry, 'pages', side_effect=[jobs, CAPACITY]), \
                        patch.object(retry, 'api', return_value={'status': 'in_progress'}), \
                        patch.object(retry.time, 'sleep') as sleep:
                    if n == 4:
                        self.assertRaises(ValueError, retry.main)
                        sleep.assert_not_called()
                        continue
                    retry.main()
                    sleep.assert_called_once_with(15 if n == 2 else 45)
                    self.assertEqual(output.read_text().splitlines(),
                                     ['platform=macos', 'arch=aarch64', 'variant=sos', 'runner=macos-26'])
                    output.unlink()


class HelperDownload(unittest.TestCase):
    def test_transfer_then_success(self):
        from scripts.build import nightly_helper as helper
        from subprocess import CompletedProcess

        def run(args, **kw):
            tree = Path(args[-1])
            tree.mkdir()
            self.assertEqual(args[:-1], ['git', 'clone', '--no-checkout', helper.URL])
            if sleep.call_count == 0:
                (tree / 'partial').touch()
                return CompletedProcess(args, 128, stderr=b'fatal: unable to access URL: Could not resolve host')
            return CompletedProcess(args, 0)

        with tempfile.TemporaryDirectory() as tmp, patch.object(helper.time, 'sleep') as sleep, \
                patch.object(helper.subprocess, 'run', side_effect=run):
            dst = Path(tmp) / 'topmost'
            helper.clone(dst)
            sleep.assert_called_once_with(15)
            self.assertTrue(dst.is_dir())
            self.assertFalse((dst / 'partial').exists())
            self.assertRaises(FileExistsError, helper.clone, dst)

    def test_stop_and_budget(self):
        from scripts.build import nightly_helper as helper
        from subprocess import CompletedProcess
        for suffix, count in [(b'', 3), (b' certificate failure', 1), (b' 403 Forbidden', 1),
                              (b' authentication failed', 1), (b' checksum mismatch', 1)]:
            error = b'error: RPC failed; HTTP 503' + suffix
            with tempfile.TemporaryDirectory() as tmp, patch.object(helper.time, 'sleep') as sleep, \
                    patch.object(helper.subprocess, 'run', return_value=CompletedProcess([], 128, stderr=error)) as run:
                self.assertRaises(SystemExit, helper.clone, Path(tmp) / 'topmost')
                self.assertEqual(run.call_count, count)
                self.assertEqual(sleep.call_count, count - 1)
