import unittest
from pathlib import Path

import yaml

from scripts.validation import summary


class GraphContract(unittest.TestCase):
    def test_dependencies(self):
        root = Path(__file__).resolve().parents[2] / '.github/workflows'
        jobs = yaml.safe_load((root / 'ci.yml').read_text())['jobs']
        self.assertEqual(jobs['dashboard']['needs'], ['classify', 'cif-required-gate'])
        self.assertNotIn('dashboard', jobs['cif-required-gate']['needs'])
        native = yaml.safe_load((root / 'dry-run.yml').read_text())['jobs']
        producers = native['macos-arm64-bridge']['steps']
        uploads = {step['with']['name'] for step in producers
                   if step.get('uses', '').startswith('actions/upload-artifact@')}
        bridge = 'macos-arm64-formal-bridge-${{ github.run_id }}'
        self.assertIn(bridge, uploads)
        consumers = {key for key, job in native.items() for step in job.get('steps', [])
                     if step.get('uses', '').startswith('actions/download-artifact@')
                     and step.get('with', {}).get('name') == bridge}
        self.assertTrue({'package', 'windows-arm64-fixture'} <= consumers)
        for key in consumers:
            self.assertIn('macos-arm64-bridge', native[key]['needs'], key)
        for key in ('package', 'native-gate'):
            self.assertIn('macos-arm64-bridge', native[key]['needs'])

    def test_workers(self):
        for label in ('native / Linux / DEB + RPM · x86_64 · sos',
                      'native / windows · aarch64 · Standard + SOS',
                      '04A · Windows / build/windows-standard',
                      'Targets / macos-aarch64-sos', 'android-armv7-standard',
                      'unattended-wayland-sos-x86_64'):
            self.assertTrue(summary.worker_label(label))
        self.assertFalse(summary.worker_label('Verify Windows ARM64'))
        self.assertEqual(summary.worker_table([]), '')
        rows = summary.worker_table([dict(name='android-armv7-standard', conclusion='failure',
                                          started_at='2026-01-01T00:00:00Z', completed_at='2026-01-01T00:03:09Z')])
        self.assertIn('3m 9s', rows)
        self.assertIn('failure', rows)

    def test_history_scope(self):
        import json
        from unittest.mock import patch
        from scripts.validation import summary_dashboard as collector
        run = dict(id=20, workflow_id=7, head_branch='stack/test', event='push', status='completed',
                   conclusion='success', run_attempt=1, head_repository={'full_name': 'owner/repo'},
                   created_at='2026-01-01T00:00:00Z', updated_at='2026-01-01T00:01:00Z')
        rows = [dict(run, id=i) for i in range(1, 8)]
        rows.extend([run, dict(run, id=19, run_attempt=2), dict(run, id=18, head_branch='main'),
                     dict(run, id=17, head_repository=None), dict(run, id=16, updated_at=None)])
        with patch.object(collector.subprocess, 'run') as request:
            request.return_value.stdout = json.dumps(dict(workflow_runs=rows))
            history = collector.history('owner/repo', run)
            request.assert_called_once()
        self.assertEqual([row['id'] for row in history], [7, 6, 5, 4, 3, 2, 1])
        self.assertIn('Median 60 s', summary.insights(run, [], None, history, 'owner/repo'))
        self.assertNotIn('vs median', summary.insights(dict(run, run_attempt=2), [], None, history, 'owner/repo'))

    def test_failure_details(self):
        job = dict(id=7, name='<unsafe>', conclusion='failure', created_at='2026-01-01T00:00:00Z',
                   started_at='2026-01-01T00:00:12Z', steps=[dict(name='compile', conclusion='failure')])
        report = dict(jobs=[dict(id=7, reason='BUILD_OR_UNKNOWN')])
        result = summary.insights(dict(id=42), [job], report, [], 'owner/repo')
        self.assertIn('/runs/42/job/7', result)
        self.assertIn('compile', result)
        self.assertIn('BUILD', result)
        self.assertIn('| 12 |', result)
        self.assertNotIn('<unsafe>', result)
        self.assertIsNone(summary.interval(job['started_at'], job['created_at']))

    def test_matching_and_warning(self):
        import json
        from unittest.mock import patch
        from scripts.validation import summary_dashboard as collector
        jobs = [dict(name='worker', conclusion='success')]
        samples = [dict(id=i, seconds=600) for i in range(1, 4)]
        with patch.object(collector.subprocess, 'run') as request:
            request.return_value.stdout = json.dumps(dict(total_count=1, jobs=jobs))
            self.assertEqual(collector.same_scope('a/b', jobs, samples), samples)
            self.assertEqual(collector.same_scope('a/b', [dict(name='other')], samples), [])
            request.return_value.stdout = json.dumps(dict(total_count=2, jobs=jobs))
            self.assertEqual(collector.same_scope('a/b', jobs, samples), [])
        run = dict(status='completed', conclusion='success', run_attempt=1,
                   created_at='2026-01-01T00:00:00Z', updated_at='2026-01-01T00:15:00Z')
        self.assertIn('Timing warning', summary.insights(run, jobs, None, samples, 'a/b'))
        self.assertNotIn('Timing warning', summary.insights(run, jobs, None, samples[:2], 'a/b'))

    def test_retry_and_matrix(self):
        from unittest.mock import patch
        from scripts.validation import summary_dashboard as collector
        run = dict(id=5, repository=dict(full_name='a/b'))
        name = 'native / windows · aarch64 · Standard + SOS'
        rows = [dict(id=1, name=name, run_attempt=1, conclusion='failure'),
                dict(id=2, name=name, run_attempt=2, conclusion='success')]
        with patch.object(collector, 'api', return_value=run), patch.object(collector, 'pages', return_value=rows):
            _, jobs = collector.snapshot('a/b', 5)
        self.assertEqual(len(jobs), 1)
        self.assertIn('1/1 recovered', summary.insights(run, jobs, None, [], 'a/b'))
        matrix = summary.worker_table(jobs)
        self.assertIn('Paired', matrix)
        self.assertEqual(matrix.count('success'), 1)
        self.assertIn('Release stages', summary.insights(run, [dict(name='07 · Stable draft', conclusion='skipped')], None, [], 'a/b'))

    def test_p90_and_brf(self):
        from scripts.validation.retry_outcomes import correlate
        data = [dict(id=i, seconds=i) for i in range(1, 21)]
        self.assertIn('P90 18 s', summary.insights({}, [], None, data, 'a/b'))
        run = dict(id=42, head_sha='a'*40, run_attempt=2, path='.github/workflows/tag.yml', conclusion='failure')
        jobs = [dict(id=5, name='worker', run_attempt=1, conclusion='failure'),
                dict(id=6, name='worker', run_attempt=2, conclusion='success')]
        report = dict(run_id=42, attempt=1, custom_sha='a'*40, schema='build-reliability-v1',
                      retry_job_id=5, recovery='REQUESTED', jobs=[dict(id=5, reason='RUNNER_CAPACITY')])
        rows = dict(correlate(run, jobs, report))
        self.assertEqual(rows['Target outcome'], 'success')
        self.assertEqual(rows['Workflow outcome'], 'failure')
        for override in (dict(run_id=41), dict(attempt=2), dict(custom_sha='b'*40),
                         dict(recovery='REQUEST_UNCONFIRMED'), dict(retry_job_id=6)):
            self.assertIsNone(correlate(run, jobs, dict(report, **override)))
        self.assertIsNone(correlate(run, jobs + jobs, report))
        run['path'] = '.github/workflows/dry-run-manual.yml'
        report.update(schema='brf-ci-recovery-v1', candidate_job_id=5, result='REQUEST_ACCEPTED',
                      failed_targets=[dict(job_id=5, reason='RUNNER_CAPACITY')])
        self.assertEqual(dict(correlate(run, jobs, report))['Next job'], 6)
