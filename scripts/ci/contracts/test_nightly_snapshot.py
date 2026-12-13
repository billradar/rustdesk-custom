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
