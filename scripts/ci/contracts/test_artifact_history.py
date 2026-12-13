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

    def test_extract_only_reports_and_reject_unsafe_or_incomplete(self):
        checksum = b'a'*64 + b'  packages/example.exe\n'
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'old.zip'
            p.write_bytes(bundle({'aggregate.json': b'{"result":"PASS"}',
                                  'SHA256SUMS': checksum, 'assets/example.exe': b'MZ'}))
            self.assertEqual(set(history.metadata('platform-aggregate-42-attempt-1', p)),
                             {'aggregate.json','SHA256SUMS'})
            for files in ({'aggregate.json': b'{}'}, {'aggregate.json': b'[]','SHA256SUMS':checksum},
                          {'aggregate.json':b'{}','SHA256SUMS':checksum,'../bad':b'bad'}):
                p.write_bytes(bundle(files))
                with self.assertRaises(ValueError):
                    history.metadata('platform-aggregate-42-attempt-1', p)

    def test_preview_then_migrate_never_removes(self):
        f = Fixture()
        def download(artifact, dest):
            dest.write_bytes(bundle({'aggregate.json': b'{"result":"PASS"}',
                                     'SHA256SUMS': b'a'*64+b'  packages/example.exe\n',
                                     'assets/example.exe':b'MZ'}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            preview = history.prepare([42],root/'preview',get=f.get,
                                      download=lambda *a: self.fail('preview downloaded an archive'))
            self.assertEqual(len(preview['runs']),1)
            plan = history.prepare([42],root/'migrate',migrate=True,get=f.get,download=download)
            self.assertFalse(plan['failures'])
            entry = next(e for e in plan['runs'][0]['artifacts'] if e['decision']=='HOLD_LEGACY_MIXED')
            self.assertEqual(len(entry['migration']),2)
            for relative,digest in entry['migration'].items():
                self.assertEqual(history.sha((root/'migrate'/relative).read_bytes()),digest)
            self.assertFalse(list((root/'migrate').rglob('*.exe')))
            self.assertEqual(f.removed,[])

    def test_failed_migration_remains_hold(self):
        f = Fixture()
        with tempfile.TemporaryDirectory() as tmp:
            def broken(artifact,destination):
                raise ValueError('ARCHIVE_DIGEST_MISMATCH')
            plan=history.prepare([42],Path(tmp)/'plan',migrate=True,get=f.get,download=broken)
            entry=next(e for e in plan['runs'][0]['artifacts'] if e['decision']=='HOLD_LEGACY_MIXED')
            self.assertNotIn('migration',entry)
            self.assertIn('migration_error',entry)
            self.assertEqual(f.removed,[])
