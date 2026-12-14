import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts.upstream import nightly_snapshot as ns


class Snapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)/'repo'
        self.out = Path(tmp.name)/'out'
        for root in (self.repo, self.out):
            shutil.copytree(ns.ROOT/ns.PREFIX, root/ns.PREFIX)
        ns.git(self.repo, 'init', '-q')
        (self.repo/'evil.py').write_text('raise SystemExit(1)')
        self.sha = self.commit()

    def commit(self):
        ns.git(self.repo, 'add', '.')
        ns.git(self.repo, '-c', 'user.email=test@example.org', '-c', 'user.name=test',
               'commit', '-qm', 'fixture')
        return ns.git(self.repo, 'rev-parse', 'HEAD').decode().strip()

    def test_pin_and_content(self):
        p = next((self.repo/ns.PREFIX/'common').glob('*.patch'))
        p.write_text('changed')
        bad = self.commit()
        with self.assertRaises(ValueError):
            ns.install(self.repo, bad, self.out)
        self.assertEqual(ns.current('v4', self.out), ns.install(self.repo, self.sha, self.out))
        self.assertFalse((self.out/'evil.py').exists())

    def test_snapshot_changelog_uses_utf8_independent_of_locale(self):
        from scripts.upstream import patchset_version as pv
        original = Path.read_text
        def windows_default(path, *args, **kwargs):
            if path.name == 'CHANGELOG.md' and not args and not kwargs.get('encoding'):
                return original(path, encoding='cp1252')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', windows_default):
            data = ns.install(self.repo, self.sha, self.out)
            self.assertEqual(pv.current('v4', self.out), data)
        path = self.out/ns.PREFIX/'CHANGELOG.md'
        path.write_bytes(path.read_bytes()+b'\nchanged')
        with self.assertRaisesRegex(ValueError, 'stale generated Changelog'):
            pv.current('v4', self.out)

    def test_unexpected_file(self):
        (self.repo/ns.PREFIX/'run.sh').write_text('exit 1')
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            ns.install(self.repo, self.commit(), self.out)

    def test_ref_and_context(self):
        for ref in ('development', 'HEAD', '0'*39, '-f'):
            with self.assertRaises(ValueError):
                ns.check_sha(ref)
        with patch.dict(os.environ, GITHUB_REPOSITORY=ns.REPO, GITHUB_REF='refs/heads/main',
                        GITHUB_WORKFLOW_REF=ns.REPO+'/.github/workflows/tag.yml@refs/heads/main'):
            with self.assertRaises(ValueError):
                ns.main()

class Wiring(unittest.TestCase):
    def test_channels(self):
        import yaml
        def jobs(name):
            return yaml.safe_load((ns.ROOT/'.github/workflows'/(name+'.yml')).read_text())['jobs']
        nightly = jobs('nightly')
        stable = jobs('tag')
        for name in ('prepare','windows-build','platforms-build','android-build','release-execution'):
            self.assertEqual(nightly[name]['with']['patch_pin'], '${{ needs.resolve.outputs.patch_pin }}')
        self.assertNotIn('patch_pin', str(stable))
        self.assertNotIn('nightly_snapshot', str(nightly['android-sign']))
        for name in ('aggregate','draft'):
            self.assertIn('needs.resolve.outputs.patch_pin', str(nightly[name]))
        for name in ('build-stable-platforms', 'build-stable-android'):
            for job in jobs(name).values():
                if job.get('uses','').endswith('build-platform.yml'):
                    self.assertEqual(job['with']['patch_pin'], '${{ inputs.patch_pin }}')


class Promotion(unittest.TestCase):
    def test_history_guard(self):
        import copy
        from scripts.release.patch_promotion import lineage
        old = ns.current('v4')
        self.assertFalse(lineage(old, old))
        new = copy.deepcopy(old)
        new['revision'] += 1
        new['versioning']['history'].append({'revision': new['revision']})
        self.assertTrue(lineage(old, new))
        new['versioning']['history'][0]['reason'] = 'diverged'
        with self.assertRaises(ValueError):
            lineage(old, new)

    def test_probe_pin(self):
        from scripts.release import compat_proof as proof
        data = dict(upstream_sha='a'*40, version='1.5.6', upstream_tag='1.5.6')
        with patch.dict(os.environ, GITHUB_SHA='b'*40, COORDINATED_HEAD=''), \
                patch.object(proof,'history',return_value=[]), patch('subprocess.run') as launch:
            self.assertIsNone(proof.find_or_probe(data, candidate='c'*40))
        args = launch.call_args.args[0]
        for item in ('candidate_pin='+'c'*40, 'release_mode=dry-run', 'stable_probe=1.5.6'):
            self.assertIn(item, args)

    def test_no_stable_drift(self):
        from scripts.release.patch_promotion import candidate
        with patch.object(ns, 'main') as resolve:
            self.assertFalse(candidate(dict(version='1.5.5'), ns.ROOT))
            resolve.assert_not_called()
