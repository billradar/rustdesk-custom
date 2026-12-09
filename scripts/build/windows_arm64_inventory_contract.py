"""Regression coverage for Windows ARM64 receipt inventory; no production approval."""
import unittest
from unittest.mock import patch
from scripts.build import windows_arm64 as arm
from scripts.build import macos_arm64 as mac


class WindowsArm64InventoryContract(unittest.TestCase):
    def fixture(self, sha):
        names = arm.transform_inputs(sha) + arm.BRIDGE_FILES
        return {'before': {n: 'a'*64 for n in names},
                'after': {n: 'b'*64 for n in names}}

    def test_new_source_has_complete_shared_inventory(self):
        self.assertEqual(set(arm.transform_inputs(arm.LOCKED_SOURCE)), {
            'flutter/lib/common.dart', 'flutter/pubspec.yaml',
            'flutter/lib/common/widgets/dialog.dart',
            'flutter/lib/desktop/pages/connection_page.dart', 'flutter/pubspec.lock'})
        self.assertEqual(set(mac.formal_transform_inputs(arm.LOCKED_SOURCE)),
                         set(arm.transform_inputs(arm.LOCKED_SOURCE)))
        self.assertEqual(len(arm.receipt_inventory(self.fixture(arm.LOCKED_SOURCE),
                                                   arm.LOCKED_SOURCE)), 11)

    def test_missing_extra_or_unchanged_files_are_rejected(self):
        for n in arm.transform_inputs(arm.LOCKED_SOURCE):
            r = self.fixture(arm.LOCKED_SOURCE)
            del r['after'][n]
            with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
                arm.receipt_inventory(r, arm.LOCKED_SOURCE)
            r = self.fixture(arm.LOCKED_SOURCE)
            r['after'][n] = r['before'][n]
            with self.assertRaisesRegex(ValueError, 'incomplete locked transformation'):
                arm.receipt_inventory(r, arm.LOCKED_SOURCE)
        r = self.fixture(arm.LOCKED_SOURCE)
        r['before']['unreviewed.dart'] = 'a'*64
        with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
            arm.receipt_inventory(r, arm.LOCKED_SOURCE)

    def test_legacy_recipe_inspection_does_not_need_git_checkout(self):
        import json
        from pathlib import Path
        policy = json.loads((arm.ROOT/'metadata/build/windows-arm64-policy.json').read_text())
        identity = policy['profiles'][0]
        with patch.object(arm, 'inspect', return_value=(dict(identity), identity)), \
                patch.object(arm, 'source_sha', side_effect=AssertionError('legacy recipe must not query Git')):
            self.assertEqual(arm.check(Path('scratch-recipe')), identity)

    def test_supplemental_context_never_accepts_production_or_wrong_runner(self):
        import os
        from scripts.build import windows_arm64_fixture as fixture
        env = dict(FORMAL_VALIDATION='true', GITHUB_JOB='windows-arm64-fixture',
                   PLATFORM='windows', PLATFORM_ARCH='aarch64', WINDOWS_ARCH='aarch64',
                   RUNNER_OS='Windows', RUNNER_ARCH='ARM64', RUSTDESK_ID_SERVER='test.invalid',
                   VARIANT='standard')
        with patch.object(fixture.formal, 'context', return_value={'release_eligible':False}), \
                patch.dict(os.environ, env, clear=True):
            self.assertFalse(fixture.job_context()['release_eligible'])
            for key, value in [('FORMAL_VALIDATION','false'), ('GITHUB_JOB','release'),
                               ('RUNNER_ARCH','X64'), ('VARIANT','unknown'),
                               ('RUSTDESK_ID_SERVER','production.invalid')]:
                with self.subTest(key=key), patch.dict(os.environ,{key:value}), self.assertRaises(ValueError):
                    fixture.job_context()
        with patch.object(fixture.formal, 'context', side_effect=ValueError('production forbidden')), \
                self.assertRaisesRegex(ValueError,'production forbidden'):
            fixture.job_context()

    def test_locked_flutter_build_and_precise_drift_diagnostics(self):
        from scripts.build import windows_arm64_fixture as fixture
        from pathlib import Path
        import tempfile
        self.assertEqual(fixture.locked_flutter_command('flutter build windows --release'),
                         'flutter build windows --release --no-pub')
        self.assertEqual(fixture.locked_flutter_command('cargo build --locked'),'cargo build --locked')
        with tempfile.TemporaryDirectory() as td:
            tree=Path(td)
            (tree/'pubspec.lock').write_bytes(b'locked')
            expected={'pubspec.lock':fixture.sha(tree/'pubspec.lock')}
            fixture.verify_after(tree,expected,'before Flutter')
            (tree/'pubspec.lock').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'after Flutter source drift: pubspec.lock'):
                fixture.verify_after(tree,expected,'after Flutter')

    def test_exact_upstream_three_stage_windows_build(self):
        from scripts.build import windows_arm64_fixture as fixture
        from pathlib import Path
        import tempfile
        import os
        with tempfile.TemporaryDirectory() as td:
            tree=Path(td).resolve()
            (tree/'libs/virtual_display/dylib').mkdir(parents=True)
            (tree/'flutter').mkdir()
            (tree/'flutter/pubspec.lock').write_bytes(b'locked')
            expected={'flutter/pubspec.lock':fixture.sha(tree/'flutter/pubspec.lock')}
            original_cwd=Path.cwd()
            calls=[]
            seen=[]
            try:
                os.chdir(tree)
                with self.assertRaisesRegex(ValueError,'unexpected virtual display Cargo'):
                    fixture.checked_native_command(tree,expected,seen,
                        'cargo build --locked --release',calls.append)
                os.chdir(tree/'libs/virtual_display/dylib')
                fixture.checked_native_command(tree,expected,seen,
                    'cargo build --locked --release',calls.append)
                os.chdir(tree)
                fixture.checked_native_command(tree,expected,seen,
                    'cargo build --locked --features hwcodec,flutter --lib --release',calls.append)
                os.chdir(tree/'flutter')
                fixture.checked_native_command(tree,expected,seen,
                    'flutter build windows --release',calls.append)
                self.assertEqual(seen,['virtual display Cargo','main Cargo','Flutter'])
                self.assertEqual(calls,['cargo build --locked --release',
                    'cargo build --locked --features hwcodec,flutter --lib --release',
                    'flutter build windows --release --no-pub'])
                with self.assertRaisesRegex(ValueError,'extra native build command'):
                    fixture.checked_native_command(tree,expected,seen,
                        'flutter build windows --release',calls.append)
            finally:
                os.chdir(original_cwd)

    def test_production_locked_build_uses_separate_receipt_and_gate(self):
        import json
        import os
        import tempfile
        from pathlib import Path
        from scripts.build import windows_arm64_native as native
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp)
            manifest=dict(upstream_sha=arm.LOCKED_SOURCE,custom_repository_sha='b'*40,
                          prepare_workflow_run='123',client_update_identity={'channel':'nightly'})
            (tree/'source-manifest.json').write_text(json.dumps(manifest))
            (tree/'windows-arm64-transform.json').write_text(json.dumps({'after':{'x':'a'*64}}))
            env=dict(BUILD_CHANNEL='nightly',BUILD_CONFIGURATION='PRODUCTION',RUNNER_OS='Windows',
                     RUNNER_ARCH='ARM64',WINDOWS_ARCH='aarch64',UPSTREAM_EXPECTED_SHA=arm.LOCKED_SOURCE,
                     GITHUB_SHA='b'*40,GITHUB_RUN_ID='123')
            with patch.dict(os.environ,env,clear=True), \
                    patch.object(arm,'verify_transform') as gate,patch.object(native,'build') as build:
                arm.build_locked(tree)
                self.assertEqual(gate.call_count,2)
                build.assert_called_once_with(tree.resolve(),manifest,{'x':'a'*64})
                for key,value in [('BUILD_CHANNEL','stable'),('BUILD_CONFIGURATION','TEST ONLY'),
                                  ('RUNNER_ARCH','X64'),('GITHUB_RUN_ID','124')]:
                    with patch.dict(os.environ,{key:value}),self.assertRaises(ValueError):
                        arm.build_locked(tree)
                (tree/'source-manifest.json').write_text(json.dumps(dict(manifest,formal_validation={})))
                with self.assertRaises(ValueError):
                    arm.build_locked(tree)
                self.assertEqual(build.call_count,1)
            (tree/'source-manifest.json').write_text(json.dumps(manifest))
            with patch.dict(os.environ,env,clear=True), \
                    patch.object(arm,'verify_transform',side_effect=ValueError('recipe denied')), \
                    patch.object(native,'build') as build:
                with self.assertRaisesRegex(ValueError,'recipe denied'):
                    arm.build_locked(tree)
                build.assert_not_called()

    def test_legacy_inventory_is_not_silently_expanded(self):
        sha = 'f'*40
        self.assertEqual(arm.transform_inputs(sha), arm.TRANSFORMS)
        arm.receipt_inventory(self.fixture(sha), sha)
        with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
            arm.receipt_inventory(self.fixture(sha), arm.LOCKED_SOURCE)


if __name__ == '__main__':
    unittest.main()
