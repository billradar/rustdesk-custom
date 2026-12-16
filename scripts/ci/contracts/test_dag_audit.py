"""Mutate real workflow definitions in memory. Never dispatch or publish."""
import copy
from graphlib import CycleError
import unittest

from scripts.ci import dag_audit as dag


class Graph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflows = dag.load()

    def test_repository(self):
        print('Workflow inventory', dag.checks(self.workflows))

    def test_damage(self):
        for case in ('cycle', 'wrong-input', 'missing-output', 'bridge', 'gate', 'draft', 'wildcard'):
            with self.subTest(case=case):
                files = copy.deepcopy(self.workflows)
                ci = files['ci.yml']['jobs']
                native = files['dry-run.yml']['jobs']
                if case == 'cycle':
                    ci['classify']['needs'] = 'fast'
                elif case == 'wrong-input':
                    ci['native']['with']['unknown'] = True
                elif case == 'missing-output':
                    del ci['classify']['outputs']['plan']
                elif case == 'bridge':
                    native['windows-arm64-fixture']['needs'].remove('macos-arm64-bridge')
                elif case == 'gate':
                    native['native-gate']['if'] = 'success()'
                elif case == 'draft':
                    files['tag.yml']['jobs']['draft']['if'] = 'always()'
                else:
                    files['wayland.yml']['jobs']['aggregate']['needs'] = []
                with self.assertRaises((CycleError, ValueError)):
                    dag.checks(files)


    def test_immutable_intel_call_rejects_scope_drift(self):
        if dag.INTEL_CALLER not in self.workflows:
            self.skipTest('source controller not registered')
        for change in ('moving-pin', 'local-worker', 'secret', 'permissions', 'wrong-caller', 'missing-output'):
            with self.subTest(change=change), self.assertRaises(ValueError):
                files = copy.deepcopy(self.workflows)
                jobs = files[dag.INTEL_CALLER]['jobs']
                call = jobs['prepare']
                if change == 'moving-pin':
                    call['uses'] = call['uses'].rsplit('@', 1)[0] + '@main'
                elif change == 'local-worker':
                    call['uses'] = dag.LOCAL + dag.INTEL_WORKER
                elif change == 'secret':
                    call['secrets'] = 'inherit'
                elif change == 'permissions':
                    call['permissions'] = {'contents':'read'}
                elif change == 'wrong-caller':
                    files['ci.yml']['jobs']['unexpected-intel'] = call
                else:
                    del files[dag.INTEL_WORKER]['on']['workflow_call']['outputs']['receipt']
                dag.audit(files)
