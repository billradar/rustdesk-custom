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
