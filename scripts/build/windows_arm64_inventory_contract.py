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

    def test_stable_proof_draft_uses_locked_production_build(self):
        import json
        import os
        import tempfile
        from pathlib import Path
        from scripts.build import windows_arm64_native as native
        from scripts.build import stable_dryrun_admission
        from scripts.release.compat_proof import REPO
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp)
            event=tree/'event.json'
            event.write_text(json.dumps({'inputs':dict(release_mode='draft',
                upstream_ref='1.5.5',proof='123:2:'+arm.CI_STABLE_SOURCE)}))
            env=dict(BUILD_CHANNEL='stable',BUILD_CONFIGURATION='PRODUCTION',
                     RUNNER_OS='Windows',RUNNER_ARCH='ARM64',WINDOWS_ARCH='aarch64',
                     UPSTREAM_EXPECTED_SHA=arm.CI_STABLE_SOURCE,GITHUB_SHA='b'*40,
                     GITHUB_RUN_ID='456',GITHUB_REPOSITORY=REPO,
                     GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='workflow_dispatch',
                     GITHUB_WORKFLOW_REF=REPO+'/.github/workflows/tag.yml@refs/heads/main',
                     GITHUB_EVENT_PATH=str(event))
            profile={'nightly_head':True,'signature':'c'*64}
            for variant in ('standard','sos'):
                manifest=dict(upstream_sha=arm.CI_STABLE_SOURCE,custom_repository_sha='b'*40,
                              prepare_workflow_run='456',client_update_identity={'channel':'stable'},
                              build_adapter_signature='c'*64,variant=variant)
                (tree/'source-manifest.json').write_text(json.dumps(manifest))
                expected={'flutter/pubspec.lock':'a'*64}
                (tree/'windows-arm64-transform.json').write_text(json.dumps({'after':expected}))
                with self.subTest(variant=variant),patch.dict(os.environ,env,clear=True), \
                        patch.object(arm,'verify_transform',return_value=profile) as gate, \
                        patch.object(native,'build') as build, \
                        patch.object(stable_dryrun_admission,'manifest_context',
                                     side_effect=AssertionError('Draft is not dry-run-only admission')):
                    arm.build_locked(tree)
                    self.assertEqual(gate.call_count,2)
                    build.assert_called_once_with(tree.resolve(),manifest,expected)
                    for key,value in [('GITHUB_RUN_ID','457'),('RUNNER_ARCH','X64'),
                                      ('BUILD_CONFIGURATION','TEST ONLY'),
                                      ('UPSTREAM_EXPECTED_SHA','d'*40)]:
                        with patch.dict(os.environ,{key:value}), self.assertRaises(ValueError):
                            arm.build_locked(tree)
                    gate.return_value=dict(profile,signature='e'*64)
                    with self.assertRaisesRegex(ValueError,'live recipe provenance'):
                        arm.build_locked(tree)
                    self.assertEqual(build.call_count,1)

    def test_live_nightly_uses_same_locked_sequence_for_new_source(self):
        import json
        import os
        import tempfile
        from pathlib import Path
        from scripts.build import windows_arm64_native as native
        from scripts.release.compat_proof import REPO
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp)
            source='f'*40
            event=tree/'event.json'
            event.write_text(json.dumps({'inputs':{'release_mode':'draft','expected_sha':source}}))
            manifest=dict(upstream_sha=source,custom_repository_sha='b'*40,
                          prepare_workflow_run='456',client_update_identity={'channel':'nightly'},
                          build_adapter_signature='c'*64)
            (tree/'source-manifest.json').write_text(json.dumps(manifest))
            expected={'flutter/pubspec.lock':'a'*64}
            (tree/'windows-arm64-transform.json').write_text(json.dumps({'after':expected}))
            env=dict(BUILD_CHANNEL='nightly',BUILD_CONFIGURATION='PRODUCTION',
                     RUNNER_OS='Windows',RUNNER_ARCH='ARM64',WINDOWS_ARCH='aarch64',
                     UPSTREAM_EXPECTED_SHA=source,GITHUB_SHA='b'*40,GITHUB_RUN_ID='456',
                     GITHUB_REPOSITORY=REPO,GITHUB_REF='refs/heads/main',
                     GITHUB_EVENT_NAME='workflow_dispatch',
                     GITHUB_WORKFLOW_REF=REPO+'/.github/workflows/nightly.yml@refs/heads/main',
                     GITHUB_EVENT_PATH=str(event))
            with patch.dict(os.environ,env,clear=True), \
                    patch.object(arm,'verify_transform',return_value={'nightly_head':True,'signature':'c'*64}), \
                    patch.object(native,'build') as build:
                arm.build_locked(tree)
                build.assert_called_once_with(tree.resolve(),manifest,expected,live_recipe=True)
                with patch.dict(os.environ,{'GITHUB_EVENT_NAME':'pull_request'}), self.assertRaises(ValueError):
                    arm.build_locked(tree)
                self.assertEqual(build.call_count,1)

    def test_shell_lock_resolution_matches_build_route(self):
        import os
        import subprocess
        import tempfile
        from pathlib import Path
        script=(arm.ROOT/'scripts/build/windows.sh').read_text()
        # Execute the actual routing/command block with inert command stubs.
        block=script[script.index('head_arm=false'):script.index('python3 "$root/scripts/release/package.py" package')]
        stub=r'''
python3() {
    if [[ "$1" == -c ]]; then printf '%s\n' "$LIVE"; else printf 'python3 %s\n' "$*"; fi
}
flutter() { printf 'flutter %s\n' "$*"; }
'''
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp)
            (tree/'flutter').mkdir()
            cases=[
                ('stable','aarch64',arm.CI_STABLE_SOURCE,'true','build-locked',True),
                ('stable','aarch64',arm.CI_STABLE_SOURCE,'false','build-locked',True),
                ('nightly','aarch64','f'*40,'true','build-locked',True),
                ('nightly','aarch64',arm.LOCKED_SOURCE,'false','build-locked',True),
                ('ci','aarch64',arm.CI_STABLE_SOURCE,'false','windows_arm64_fixture build',True),
                ('stable','aarch64','f'*40,'false','build.py',False),
                ('stable','x86_64',arm.CI_STABLE_SOURCE,'true','build.py',False),
            ]
            for channel,arch,source,live,wanted,locked in cases:
                with self.subTest(channel=channel,arch=arch,source=source,live=live):
                    env=dict(os.environ,BUILD_CHANNEL=channel,WINDOWS_ARCH=arch,
                             UPSTREAM_EXPECTED_SHA=source,LIVE=live,workspace=str(tree),
                             RUSTDESK_ARM64_BRIDGE_DIR=str(tree))
                    out=subprocess.run(['bash','-eu','-c',stub+'\n'+block],env=env,
                                       text=True,capture_output=True,check=True).stdout
                    self.assertIn(wanted,out)
                    self.assertEqual('flutter pub get --enforce-lockfile' in out,locked)
                    if locked:
                        self.assertNotIn('python3 build.py',out)

    def test_live_native_script_digest_and_sequence_are_enforced(self):
        import tempfile
        from pathlib import Path
        from scripts.build import windows_arm64_native as native
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp)
            script=tree/'build.py'
            # This fake upstream script performs no real builds.
            script.write_text("import os\n"
                              "def system2(command): pass\n"
                              "def main():\n"
                              "    os.chdir('libs/virtual_display/dylib')\n"
                              "    system2('cargo build --locked --release')\n"
                              "    os.chdir('../../..')\n"
                              "    system2('cargo build --locked --features hwcodec,flutter --lib --release')\n"
                              "    os.chdir('flutter')\n"
                              "    system2('flutter build windows --release')\n")
            (tree/'libs/virtual_display/dylib').mkdir(parents=True)
            (tree/'flutter').mkdir()
            lock=tree/'flutter/pubspec.lock'
            lock.write_bytes(b'locked')
            manifest={'files':{'build.py':native.sha(script)}}
            expected={'flutter/pubspec.lock':native.sha(lock)}
            native.build(tree,manifest,expected,live_recipe=True)
            with self.assertRaisesRegex(ValueError,'unreviewed upstream build script'):
                native.build(tree,manifest,expected)
            script.write_text(script.read_text().replace('flutter build windows --release','flutter build windows --debug'))
            with self.assertRaisesRegex(ValueError,'unreviewed upstream build script'):
                native.build(tree,manifest,expected,live_recipe=True)
            manifest['files']['build.py']=native.sha(script)
            with self.assertRaisesRegex(ValueError,'unexpected Flutter command'):
                native.build(tree,manifest,expected,live_recipe=True)

    def test_legacy_inventory_is_not_silently_expanded(self):
        sha = 'f'*40
        self.assertEqual(arm.transform_inputs(sha), arm.TRANSFORMS)
        arm.receipt_inventory(self.fixture(sha), sha)
        with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
            arm.receipt_inventory(self.fixture(sha), arm.LOCKED_SOURCE)


if __name__ == '__main__':
    unittest.main()
