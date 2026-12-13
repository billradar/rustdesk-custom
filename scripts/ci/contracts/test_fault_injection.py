"""No GitHub calls. Inject failures into real BRF and native gate code."""
import unittest
from unittest.mock import patch

from scripts.ci import brf_recovery as brf, cd_recovery as cd
from scripts.ci.contracts import test_workflow as workflow
from scripts.ci.contracts.test_brf_recovery import Fixture
from scripts.validation.build_reliability import target_job


class Faults(unittest.TestCase):
    def test_each_transient_leaf_and_collision(self):
        targets = Fixture().plan['targets']
        names, _ = brf.worker_names(brf.DRF, targets)
        self.assertEqual(len(names), 15)
        with patch.object(brf, 'gh', side_effect=AssertionError('unexpected network')):
            for tid, artifact in names.values():
                with self.subTest(target=tid):
                    f = Fixture(failed_target=tid)
                    self.assertEqual(f.execute()['result'], 'REQUEST_ACCEPTED')
                    self.assertEqual(f.posts, [f.failure['id']])
                    f = Fixture(failed_target=tid)
                    f.artifact(artifact)
                    self.assertIsNone(f.execute().get('candidate_job_id'))
                    self.assertEqual(f.posts, [])

    def test_every_cd_target_has_unique_recovery_identity(self):
        for channel, wayland in [('stable', False), ('nightly', False), ('nightly', True)]:
            rows = cd.planned_targets(channel, wayland)
            leaves = [cd.leaf(row) for row in rows]
            self.assertEqual(len(set(leaves)), len(rows))
            self.assertGreaterEqual(len(rows), 15)
            for failed in range(len(rows)):
                jobs = [dict(name='04A · Windows / '+name, id=i+1,
                             conclusion='failure' if i == failed else 'success') for i, name in enumerate(leaves)]
                self.assertTrue(all(target_job(job) for job in jobs))
                kept = []
                args = (rows, jobs, [failed+1], channel, '1.5.5', 'a'*40)
                cd.coverage(*args, [], kept.append)
                self.assertEqual(len(set(kept)), len(rows)-1)
                collision = cd.output(rows[failed], channel, '1.5.5', 'a'*40)
                with self.assertRaisesRegex(ValueError, 'COLLISION'):
                    cd.coverage(*args, [dict(name=collision)], kept.append)

    def test_native_gate_rejects_missing_or_swapped_lanes(self):
        fixture = workflow.WorkflowTests()
        plan = fixture.plan(None)
        needs = fixture.native_results(plan)
        for key in needs:
            for result in ('skipped', 'failure', 'cancelled'):
                with self.subTest(key=key, result=result), self.assertRaises(ValueError):
                    changed = {**needs, key: dict(needs[key], result=result)}
                    workflow.native_gate(plan, changed, **workflow.IDENTITY)
        left, right = [needs[k]['outputs'] for k in ('formal-summary', 'windows-arm64-summary')]
        left['cif_evidence'], right['cif_evidence'] = right['cif_evidence'], left['cif_evidence']
        with self.assertRaisesRegex(ValueError, 'wrong report lane'):
            workflow.native_gate(plan, needs, **workflow.IDENTITY)

    def test_incomplete_api_and_ambiguous_post(self):
        for case in ('truncated', 'duplicate', 'timeout'):
            f = Fixture()
            def api(path):
                data = f.api(path)
                if 'jobs' in data:
                    if case == 'truncated':
                        data['total_count'] += 1
                    elif case == 'duplicate':
                        data['jobs'][1] = data['jobs'][0]
                return data
            def post(jid):
                f.posts.append(jid)
                raise TimeoutError('injected connection loss')
            report = f.execute(api=api, post=post)
            self.assertEqual(report['result'], 'REQUEST_UNCONFIRMED' if case == 'timeout' else 'NOT_ADMITTED')
            self.assertEqual(f.posts, [f.failure['id']] if case == 'timeout' else [])
