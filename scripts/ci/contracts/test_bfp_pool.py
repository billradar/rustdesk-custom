import tempfile
from pathlib import Path
import unittest
import yaml

from scripts.ci import bfp_pool as pool
from scripts.ci.workflow import canonical_matrix
from scripts.ci.planner import ROOT, enabled_targets


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.tree = self.root/'source';self.tree.mkdir()
        (self.tree/'Cargo.lock').write_text('crate lock')
        (self.tree/'vcpkg.json').write_text('{"dependencies":["ffmpeg"]}')

    def key(self, p, a, v='a'*40):
        return pool.keys(self.tree,p,a,*pool.HOSTS[p,a],v)

    def test_all_targets_and_native_arch_isolation(self):
        keys = {}
        for target in enabled_targets(canonical_matrix()):
            p,a = target['platform'],target['arch']
            key = self.key(p,a)
            self.assertTrue(key[1]);self.assertEqual(bool(key[0]),p!='linux')
            self.assertEqual(keys.setdefault((p,a),key),key)
        self.assertEqual(len({k[1] for k in keys.values()}),9)
        self.assertEqual(len({keys['android',a][0] for a in ('aarch64','armv7','x86_64')}),1)
        self.assertNotEqual(keys['windows','aarch64'][0],keys['windows','x86_64'][0])

    def test_manifest_and_lock_invalidate_without_manual_tool_versions(self):
        before = self.key('windows','x86_64')
        (self.tree/'vcpkg.json').write_text('{"dependencies":["opus"]}')
        after = self.key('windows','x86_64')
        self.assertEqual(before[0],after[0]);self.assertNotEqual(before[1],after[1])
        (self.tree/'Cargo.lock').write_text('new crate lock')
        self.assertNotEqual(after[0],self.key('windows','x86_64')[0])
        self.assertNotEqual(after[1],self.key('windows','x86_64','b'*40)[1])
        with self.assertRaises(ValueError):pool.keys(self.tree,'windows','aarch64','Windows','X64','a'*40)
        with self.assertRaises(ValueError):self.key('windows','x86_64','latest')

    def test_paired_native_archive_cache_and_fallback(self):
        d=self.root/'pair'
        self.assertEqual(pool.paired_sources(self.tree,d,'sos'),'clear')
        first=pool.paired_sources(self.tree,d,'standard')
        self.assertEqual(first,pool.paired_sources(self.tree,d,'sos'))
        self.assertTrue(first.startswith('clear;files,'));self.assertTrue(first.endswith(',readwrite'))
        with self.assertRaises(FileExistsError):pool.paired_sources(self.tree,d,'standard')
        (self.tree/'vcpkg.json').write_text('{"dependencies":["opus"]}')
        self.assertEqual(pool.paired_sources(self.tree,d,'sos'),'clear')

    def test_gradle_only_portable_dependency_configuration(self):
        self.assertEqual(pool.gradle_key(self.tree),'')
        root=self.tree/'flutter/android';root.mkdir(parents=True)
        (root/'build.gradle').write_text('dependencies {}')
        (root/'gradle.properties').write_text('android.useAndroidX=true')
        key=pool.gradle_key(self.tree)
        self.assertTrue(key.startswith('bfp-ci-gradle-downloads-v1-Linux-X64-'))
        (root/'local.properties').write_text('sdk.dir=/tmp/host')
        self.assertEqual(pool.gradle_key(self.tree),key)
        (root/'build.gradle').write_text('dependencies { /* changed */ }')
        self.assertNotEqual(pool.gradle_key(self.tree),key)

    def test_only_safe_native_ci_worker_paths(self):
        for file,jobs in [('dry-run.yml',('package','windows-arm64-fixture')),('build-validation-linux.yml',('native',))]:
            w=yaml.safe_load((ROOT/'.github/workflows'/file).read_text())
            for job in jobs:
                steps=w['jobs'][job]['steps'];plan=next(s for s in steps if s.get('id')=='worker-pool')
                self.assertIn("vars.CIF_BFP_CACHE != 'off'",plan['if'])
                self.assertEqual(plan['uses'],'./.github/actions/worker-pool')
                steps=yaml.safe_load((ROOT/'.github/actions/worker-pool/action.yml').read_text())['runs']['steps']
                self.assertIn("env.PLATFORM == 'android'",steps[-1]['if'])
                caches=[s for s in steps if s.get('uses','').startswith('actions/cache@')]
                expected={'${{ steps.bfp-pool.outputs.cargo_path }}','${{ steps.bfp-pool.outputs.vcpkg_path }}'}
                expected.add('${{ steps.bfp-pool.outputs.gradle_path }}')
                self.assertEqual(len(caches),len(expected))
                self.assertTrue(all(s['continue-on-error'] is True for s in caches))
                self.assertEqual({s['with']['path'] for s in caches},expected)
        for f in ('build-platform.yml','build-stable-windows.yml','build-stable-android.yml','tag.yml','nightly.yml'):
            self.assertNotIn('scripts.ci.bfp_pool',(ROOT/'.github/workflows'/f).read_text())
