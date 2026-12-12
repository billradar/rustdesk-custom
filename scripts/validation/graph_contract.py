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
