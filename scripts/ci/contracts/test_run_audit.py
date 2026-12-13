import unittest
from scripts.ci.run_audit import audit, route


class Audit(unittest.TestCase):
    def test_routes(self):
        for name in ('tag', 'nightly'):
            run = dict(path=name+'.yml', display_title='v / dry-run / x / formal-v4-test-only')
            self.assertTrue(route(run).endswith('-Formal'))
            run['display_title'] = 'v / dry-run / x'
            self.assertTrue(route(run).endswith('-dry-run'))
            run['display_title'] = 'draft'
            self.assertEqual(route(run), 'other')

    def test_no_stale_gate(self):
        run = dict(path='ci.yml', id=4, run_attempt=2, head_sha='a'*40, conclusion='failure')
        a = dict(name='cif-gate-4-attempt-1', expired=False, workflow_run=run)
        job = dict(name='native / native-gate', id=3, run_attempt=2, conclusion='success',
                   prior_failure=dict(attempt=1, result='failure'))
        result = audit(run, [job], [a])
        self.assertEqual(len(result['expected_targets']), 15)
        self.assertFalse(result['gate_artifact_present'])
        self.assertFalse(result['release_eligible'])
        self.assertEqual(result['recovery'][0]['attempt'], 2)
        self.assertEqual(result['conclusion'], 'failure')

    def test_inventory(self):
        run = dict(path='dry-run-manual.yml', id=7, run_attempt=1, head_sha='b'*40)
        name = 'v4-fixture-macos-x86_64-sos-report'
        artifact = dict(name=name, expired=False, workflow_run=run)
        key = 'macos-x86_64-sos'
        for count in (0, 1, 2):
            result = audit(run, [], [artifact]*count + [dict(artifact, expired=True)])
            self.assertEqual(key in result['missing_or_duplicate'], count != 1)
