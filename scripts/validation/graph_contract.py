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
        self.assertEqual(native['windows-arm64-fixture']['needs'], ['matrix-plan', 'compatibility', 'formal-prepare'])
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
        self.assertEqual([row['id'] for row in history], [7, 6, 5, 4, 3])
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
