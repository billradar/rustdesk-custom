"""No GitHub calls. Inject failures into native gate code."""
import unittest
from scripts.ci.contracts import test_workflow as workflow


class Faults(unittest.TestCase):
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

