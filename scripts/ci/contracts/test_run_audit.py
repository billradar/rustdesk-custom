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

    def test_pair_and_retry(self):
        run = dict(path='ci.yml', id=9, run_attempt=2, head_sha='d'*40)
        a, b, c = ['2026-12-13T00:'+m+':00Z' for m in ('00', '10', '15')]
        job = dict(name='native / windows · x86_64 · Standard + SOS', id=1,
                   run_attempt=1, started_at=a, completed_at=b, conclusion='success',
                   steps=[dict(name='compile', started_at=a, completed_at=b)])
        other = dict(job, id=2, name='build/windows-aarch64-standard',
                     started_at=b, completed_at=c, steps=[])
        retry = dict(other, id=3, run_attempt=2, name='native / macos · x86_64 · sos')
        unknown = dict(other, id=4, name='android · armv7 · standard', completed_at=None)
        data = audit(run, [job, other, retry, unknown], [])['timing']
        self.assertEqual(data['observed_by_attempt']['1'], dict(peak=1, span_s=900, worker_s=900))
        self.assertEqual(data['observed_by_attempt']['2']['worker_s'], 300)
        self.assertEqual([s['job'] for s in data['slow_steps']], [1])
        self.assertIsNone(data['workers'][-1]['seconds'])
        for variant in ('standard', 'sos'):
            self.assertEqual(data['target_jobs']['windows-x86_64-'+variant], [1])
        self.assertEqual(data['target_jobs']['linux-x86_64-sos'], [])
