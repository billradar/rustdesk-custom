"""Historical ACF staging tests: no real downloads or deletions."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from scripts.ci import artifact_history as history
from scripts.ci.contracts.test_artifact_cleanup import Fixture


def bundle(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return buffer.getvalue()


class HistoryTests(unittest.TestCase):
    def test_parse_ids_and_bounded_discovery(self):
        self.assertEqual(history.parse_ids('42,43'), [42,43])
        for value in ('42,42', '0', '1;2', '42,', '../1', '1, 2'):
            with self.assertRaises(ValueError):
                history.parse_ids(value)
        seq = iter((1, 2, 3))
        def get(path):
            n = next(seq)
            return dict(workflow_runs=[dict(id=n, created_at=f'2026-12-0{n}T00:00:00Z')])
        self.assertEqual(history.discover(get, 2), [3,2])

    def test_preview_only_and_classification(self):
        f = Fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'preview'
            plan = history.prepare([42], root, get=f.get)
            self.assertEqual(len(plan['runs']), 1)
            self.assertEqual(plan['schema'], 'acf-history-plan-v2')
            entries = {e['identity'][1]: e['decision'] for e in plan['runs'][0]['artifacts']}
            self.assertEqual(entries['platform-aggregate-42-attempt-1'], 'DELETE_TRANSIENT')
            self.assertEqual(entries['stable-build-lock-42-1'], 'KEEP_METADATA')
            self.assertEqual(entries['unknown-future-artifact'], 'HOLD_UNKNOWN')
            self.assertEqual(list(root.iterdir()), [root/'plan.json'])
            self.assertEqual(f.removed, [])

    def test_report_only_legacy_names_are_preserved(self):
        cfg = history.acf.policy()
        run = Fixture().run
        self.assertEqual(history.acf.classify('channel-validation-42',42,cfg,run), 'DELETE_TRANSIENT')
        nightly = dict(run,path='.github/workflows/nightly.yml')
        self.assertEqual(history.acf.classify('channel-validation-42',42,cfg,nightly), 'KEEP_METADATA')
        self.assertEqual(history.acf.classify('nightly-qualification-42-attempt-1',42,cfg,nightly), 'HOLD_UNKNOWN')
        nightly['display_title'] = 'Nightly latest / draft / android-signing=true'
        self.assertEqual(history.acf.classify('nightly-qualification-42-attempt-1',42,cfg,nightly), 'DELETE_TRANSIENT')
