#!/usr/bin/env python3
"""Release provenance, discovery, production-input and publication safety contracts."""
#!/usr/bin/env python3
"""Regression tests for discovery/dedup and the release provenance/security gate."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import scripts.upstream.resolve as upstream
import scripts.release.github as release

class PreparedSourceCredentialTests(unittest.TestCase):
    def test_public_fixture_requires_exact_source_path_and_digest(self):
        from scripts.source import prepared_source as source
        from scripts.signing.production_config import scan_bytes
        data=b'-----BEGIN PRIVATE KEY-----\npublic synthetic test material\n'
        path='libs/hbb_common/tests/data/websocket-key.pem'
        policy={path:hashlib.sha256(data).hexdigest()}
        with tempfile.TemporaryDirectory() as td,patch.object(source,'PUBLIC_UPSTREAM_TEST_FIXTURES',policy):
            root=Path(td);p=root/path;p.parent.mkdir(parents=True);p.write_bytes(data)
            source.scan_prepared_source(root)
            # The global payload/input scanner never receives this exception.
            with self.assertRaises(ValueError):scan_bytes(data)
            for value in [data+b'changed',data+b'ghp_'+b'a'*36]:
                p.write_bytes(value)
                with self.assertRaisesRegex(ValueError,'value withheld'):source.scan_prepared_source(root)
            p.unlink();(root/'other.pem').write_bytes(data)
            with self.assertRaises(ValueError):source.scan_prepared_source(root)

    def test_ascii_and_utf16_tokens_outside_fixture_still_block(self):
        from scripts.source import prepared_source as source
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for encoding in ['utf-8','utf-16-le']:
                (root/'credentials.txt').write_bytes(('ghp_'+'a'*36).encode(encoding))
                with self.assertRaisesRegex(ValueError,'credentials.txt'):source.scan_prepared_source(root)

    def test_reviewed_fixture_allowlist_is_narrow(self):
        from scripts.source.prepared_source import PUBLIC_UPSTREAM_TEST_FIXTURES
        self.assertEqual(PUBLIC_UPSTREAM_TEST_FIXTURES,{
            'libs/hbb_common/tests/data/websocket-key.pem':
                '95cf7a0a6890435c98bb3f644678d4fd20d80ff4a296d438a515802e233c6ec9'})


class DiscoveryTests(unittest.TestCase):
    def test_official_release_metadata_controls_stability(self):
        rows = [dict(id=5, tag_name='1.5.3', draft=False, prerelease=False, body='# Historical release'),
                dict(id=1, tag_name='1.5.5', draft=False, prerelease=False, body='# Changelog\n\n- test change'),
                dict(id=2, tag_name='1.5.0', draft=False, prerelease=True, body='# Changelog\n\n- prerelease'),
                dict(id=3, tag_name='nightly', draft=False, prerelease=False, body='# Changelog'),
                dict(id=4, tag_name='1.6.0', draft=True, prerelease=False, body='# Changelog')]
        with patch.object(upstream, 'api', return_value=rows), patch.object(upstream, 'resolve_ref', return_value='a'*40):
            self.assertEqual(upstream.choose_stable()['upstream_tag'], '1.5.5')
            with self.assertRaisesRegex(ValueError, '1.5.5 or newer'): upstream.choose_stable('1.5.3')
            with self.assertRaises(ValueError): upstream.choose_stable('1.5.0')
            with self.assertRaises(ValueError): upstream.choose_stable('a'*40)

    def discovery(self, completed=True, force=False):
        def api(path, missing=False):
            if '/releases/tags/' in path:
                if not completed: return None
                sos = '-sos-' in path
                return dict(prerelease=True, draft=False,
                    body=f'Patch Set: v3\nUpstream SHA: {"a"*40}\nCommon Patch Hash: {upstream.patch_hash("common", "v3")}\nSOS Patch Hash: {upstream.patch_hash("sos", "v3") if sos else "N/A"}\nAutomation-State: complete',
                    assets=[{'name': n} for n in ('client.zip','build-info.json','SHA256SUMS')])
            raise AssertionError(path)
        with tempfile.TemporaryDirectory() as tmp, patch.object(upstream, 'api', side_effect=api), patch.object(upstream, 'mapped', return_value='v3'), \
             patch.object(upstream, 'choose_stable', return_value=dict(upstream_tag='1.5.3', version='1.5.3', upstream_sha='a'*40, official_release_id=1)), \
             patch.object(sys, 'argv', ['upstream.py', 'stable'] + (['--force'] if force else [])), \
             patch.dict(os.environ, {'GITHUB_OUTPUT': ''}), contextlib.redirect_stdout(io.StringIO()):
            previous=Path.cwd()
            try:
                os.chdir(tmp); upstream.main()
                return json.loads(Path('.work/discovery.json').read_text())
            finally: os.chdir(previous)

    def test_no_new_version_is_clean_no_build_no_publish(self):
        data=self.discovery(); self.assertFalse(data['build_needed']); self.assertFalse(data['publish_needed'])
    def test_new_stable_requests_build_and_publish(self):
        data=self.discovery(False); self.assertTrue(data['build_needed']); self.assertTrue(data['publish_needed'])
    def test_forced_existing_revision_never_overwrites_release(self):
        data=self.discovery(force=True); self.assertTrue(data['build_needed']); self.assertFalse(data['publish_needed'])

class ReleaseGateTests(unittest.TestCase):
    def payload(self, folder, variant):
        (folder/'rustdesk').mkdir(parents=True)
        pe=bytearray(128); pe[:2]=b'MZ'; struct.pack_into('<I',pe,0x3c,64); pe[64:68]=b'PE\0\0'; struct.pack_into('<H',pe,68,0x8664)
        (folder/'rustdesk/rustdesk.exe').write_bytes(pe)
        from scripts.build.windows_printer import DRIVER_FILES
        for name in DRIVER_FILES:
            path=folder/'rustdesk/drivers/RustDeskPrinterDriver'/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b'printer test fixture')
        (folder/'rustdesk/printer_driver_adapter.dll').write_bytes(pe)
        packages = folder / 'packages'
        packages.mkdir(parents=True)
        (packages / f'rustdesk-1.5.3{("-sos" if variant == "sos" else "")}-windows-x86_64.exe').write_bytes(pe)
        (packages / f'rustdesk-1.5.3{("-sos" if variant == "sos" else "")}-windows-x86_64.msi').write_bytes(bytes.fromhex('D0CF11E0A1B11AE1'))
        info=dict(patchset='v3',variant=variant, platform='windows-x86_64', upstream_sha='a'*40, upstream_tag='1.5.3',
                  custom_repository_sha='b'*40, common_patch_hash=upstream.patch_hash('common', 'v3'),
                  sos_patch_hash=upstream.patch_hash('sos', 'v3') if variant=='sos' else None,
                  workflow_run='42', patch_revision='1', signed=False, configuration='TEST ONLY',
                  runtime_ui_validation='SKIPPED BY USER',real_remote_session_validation='NOT TESTED')
        (folder/'build-info.json').write_text(json.dumps(info))
        self.sums(folder); return info
    def sums(self, folder):
        (folder/'SHA256SUMS').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.relative_to(folder).as_posix()+'\n' for p in sorted(folder.rglob('*')) if p.is_file() and p.name!='SHA256SUMS'))
    def test_pair_requires_matching_source_and_both_variants(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PATCHSET':'v3','GITHUB_RUN_ID':'','UPSTREAM_EXPECTED_SHA':'','UPSTREAM_TAG':'','GITHUB_SHA':''}):
            root=Path(tmp); self.payload(root/'standard','standard')
            with self.assertRaises(ValueError): release.collect(root)
            info=self.payload(root/'sos','sos'); release.collect(root)
            info['upstream_sha']='c'*40; (root/'sos/build-info.json').write_text(json.dumps(info)); self.sums(root/'sos')
            with self.assertRaises(ValueError): release.collect(root)
    def test_checksum_architecture_and_runtime_lies_block(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PATCHSET':'v3','GITHUB_RUN_ID':'','UPSTREAM_EXPECTED_SHA':'','UPSTREAM_TAG':'','GITHUB_SHA':''}):
            folder=Path(tmp); info=self.payload(folder,'standard'); release.validate(folder)
            exe=folder/'rustdesk/rustdesk.exe'; data=bytearray(exe.read_bytes()); data[68:70]=b'\x4c\x01'; exe.write_bytes(data)
            with self.assertRaises(ValueError): release.validate(folder)
            self.sums(folder)
            with self.assertRaises(ValueError): release.validate(folder)
            info['runtime_ui_validation']='PASS'; (folder/'build-info.json').write_text(json.dumps(info)); self.sums(folder)
            with self.assertRaises(ValueError): release.validate(folder)


class GenerationTests(unittest.TestCase):
    def test_static_version_boundary_selection(self):
        from scripts.upstream.patchsets import patchset_for_version
        self.assertEqual(patchset_for_version('1.5.3'), 'v3')
        self.assertEqual(patchset_for_version('1.5.39'), 'v3')
        with self.assertRaisesRegex(ValueError, 'Retired'): patchset_for_version('1.5.0')
        with self.assertRaisesRegex(ValueError, 'Retired'): patchset_for_version('1.5.1')
        self.assertEqual(patchset_for_version('2.0.0'), 'v3')

    def test_selection_uses_directories_and_ignores_sha_and_hashes(self):
        from scripts.upstream import patchsets
        with patch.object(patchsets, 'patch_hash', side_effect=AssertionError('hash must not be used for selection')), \
             patch.object(patchsets, 'verify', side_effect=AssertionError('verify must not be used for selection')):
            self.assertEqual(
                patchsets.select('0' * 40, Path('/nonexistent/source'), upstream_ref='1.5.3'),
                'v3',
            )

    def test_missing_selected_directory_fails_closed(self):
        from scripts.upstream import patchsets
        with tempfile.TemporaryDirectory() as tmp, patch.object(patchsets, 'ROOT', Path(tmp)):
            import shutil
            (Path(tmp) / 'metadata').mkdir()
            shutil.copyfile(Path(__file__).resolve().parents[2] / 'metadata/patch-profiles.json', Path(tmp) / 'metadata/patch-profiles.json')
            (Path(tmp) / 'patchsets' / 'v3' / 'common').mkdir(parents=True)
            (Path(tmp) / 'patchsets' / 'v3' / 'sos').mkdir(parents=True)
            self.assertEqual(patchsets.patchset_for_version('1.5.3'), 'v3')
            (Path(tmp) / 'patchsets' / 'v3' / 'sos').rmdir()
            with self.assertRaisesRegex(RuntimeError, 'incomplete'):
                patchsets.patchset_for_version('1.5.3')

    def test_non_numeric_version_is_rejected(self):
        from scripts.upstream.patchsets import patchset_for_version
        for value in ('main', 'nightly', '', '1.5'):
            with self.assertRaises(ValueError):
                patchset_for_version(value)


import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import scripts.release.production as production
import scripts.signing.production_config as config
import scripts.upstream.resolve as upstream
import scripts.release.github as release

class PatchRevisionTests(unittest.TestCase):
    def test_patch_scoped_revision_is_checked_against_preflight_output(self):
        info = {'patchset': 'v2', 'patch_revision': 'v2.1'}
        with patch.dict(os.environ, {'PATCH_REVISION': 'v2.1'}):
            production.validate_patch_revision(info)

    def test_patch_revision_mismatch_and_missing_expected_value_fail_closed(self):
        info = {'patchset': 'v2', 'patch_revision': 'v2.1'}
        with patch.dict(os.environ, {'PATCH_REVISION': 'v2.2'}), self.assertRaisesRegex(ValueError, 'Artifact patch revision mismatch'):
            production.validate_patch_revision(info)
        with patch.dict(os.environ, {'PATCH_REVISION': 'v1.1'}), self.assertRaisesRegex(ValueError, 'selected patchset'):
            production.validate_patch_revision(info)
        with patch.dict(os.environ, {'PATCH_REVISION': ''}), self.assertRaisesRegex(ValueError, 'Expected patch revision required'):
            production.validate_patch_revision(info)


class ProductionInputTests(unittest.TestCase):
    def values(self):
        return dict(RUSTDESK_ID_SERVER='id.example.com', RUSTDESK_RELAY_SERVER='relay.example.com',
                    RUSTDESK_API_SERVER='https://api.example.com', RUSTDESK_KEY='AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=',
                    RUSTDESK_PASSWORD='UNIT-TEST-PASSWORD-NOT-A-PRODUCTION-CREDENTIAL')

    def test_missing_or_empty_relay_is_optional_for_upstream_discovery(self):
        for relay in ('', None):
            values = self.values()
            if relay is None:
                values.pop('RUSTDESK_RELAY_SERVER')
            else:
                values['RUSTDESK_RELAY_SERVER'] = relay
            with patch.dict(os.environ, values, clear=True), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(config.configured()['RUSTDESK_RELAY_SERVER'], '')
                self.assertEqual(len(config.server_fingerprint()), 64)

    def test_input_never_prints_values(self):
        out = io.StringIO()
        with patch.dict(os.environ, self.values()), contextlib.redirect_stdout(out):
            config.configured()
        for value in self.values().values():
            self.assertNotIn(value, out.getvalue())

    def test_missing_fixture_and_credential_inputs_block(self):
        for change in ({'RUSTDESK_PASSWORD':''}, {'RUSTDESK_ID_SERVER':'test.invalid'},
                       {'RUSTDESK_PASSWORD':'ghp_'+'a'*36}, {'RUSTDESK_KEY':'-----BEGIN PRIVATE KEY-----'},
                       {'RUSTDESK_API_SERVER':'https://user:password@api.example.com'},
                       {'RUSTDESK_PASSWORD':'bad\nvalue'}):
            with patch.dict(os.environ, self.values() | change), self.assertRaises(ValueError):
                config.configured()

    def test_binary_credential_scan_covers_ascii_and_utf16(self):
        for value in ['ghp_'+'z'*36, '-----BEGIN OPENSSH PRIVATE KEY-----']:
            for encoding in ('utf-8', 'utf-16-le'):
                with self.assertRaises(ValueError): config.scan_bytes(value.encode(encoding))

class ProductionGateTests(ReleaseGateTests):
    def setUp(self):
        self.policy = patch.dict(os.environ, {"BUILD_CONFIGURATION":"PRODUCTION"})
        self.policy.start()
        self.addCleanup(self.policy.stop)

    def payload(self, folder, variant):
        info = super().payload(folder, variant)
        info.update(configuration='PRODUCTION', configuration_validation='PASS',
                    custom_repository='billradar/rustdesk-custom', architecture='x86_64',
                    server_config_fingerprint='e'*64,
                    password_configuration_validation='PASS',
                    password_validation_method='built-dll-native-bridge')
        (folder/'rustdesk/librustdesk.dll').write_bytes((folder/'rustdesk/rustdesk.exe').read_bytes())
        (folder/'build-info.json').write_text(json.dumps(info)); self.sums(folder)
        return info

    def test_production_payload_and_shared_server_gate(self):
        env = {'BUILD_CONFIGURATION':'PRODUCTION','PATCHSET':'v3','GITHUB_RUN_ID':'',
               'UPSTREAM_EXPECTED_SHA':'','UPSTREAM_TAG':'','GITHUB_SHA':''}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
            root=Path(tmp); self.payload(root/'standard','standard'); info=self.payload(root/'sos','sos')
            release.collect(root)
            info['server_config_fingerprint']='f'*64
            (root/'sos/build-info.json').write_text(json.dumps(info)); self.sums(root/'sos')
            with self.assertRaisesRegex(ValueError,'configuration mismatch'):release.collect(root)

    def test_fictional_marker_and_private_key_block_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);self.payload(folder,'standard')
            for marker in (b'test.invalid', b'FICTIONAL-TEST-ONLY-Password-149', b'-----BEGIN PRIVATE KEY-----'):
                (folder/'rustdesk/leak.txt').write_bytes(marker)
                with self.assertRaises(ValueError):config.payload(folder)

class ProductionDiscoveryTests(unittest.TestCase):
    def discovery(self, existing=False, force=False, dry_run=False, partial=False):
        sha='6c578292e8ebbbec708b76986ba8c4bc7c509747'
        def api(path, missing=False):
            if '/git/ref/' in path: return None
            if not existing:return None
            names=['SHA256SUMS',
                   'rustdesk-1.5.3-standard-windows-x86_64.zip','rustdesk-1.5.3-sos-windows-x86_64.zip']
            if partial:names.pop()
            return {'draft':False,'prerelease':False,'body':f'Upstream SHA: {sha}\nPatch Set: v3\nCommon Patch Hash: {upstream.patch_hash("common", "v3")}\nSOS Patch Hash: {upstream.patch_hash("sos", "v3")}\nAutomation-State: complete',
                    'assets':[{'name':x,'state':'uploaded'} for x in names]}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'GITHUB_REPOSITORY':production.REPOSITORY,'GITHUB_OUTPUT':''}), \
             patch.object(production,'choose_stable',return_value={'upstream_tag':'1.5.3','version':'1.5.3','upstream_sha':sha}), \
             patch.object(production,'api',side_effect=api),contextlib.redirect_stdout(io.StringIO()):
            prev=Path.cwd()
            try:
                os.chdir(tmp);return production.discover('1.5.3',force,dry_run)
            finally:os.chdir(prev)

    def test_new_stable_dryrun_cannot_publish(self):
        d=self.discovery(dry_run=True);self.assertTrue(d['build_needed']);self.assertFalse(d['publish_needed'])
    def test_public_release_asset_contract_is_binary_only(self):
        source=Path(production.__file__).read_text()
        self.assertNotIn("build-info-{variant}.json",source)
        self.assertNotIn("source-",source)
        self.assertIn("p.suffix.lower() != '.json'",source)
        public_assets=['SHA256SUMS',
                       'rustdesk-1.5.3-standard-windows-x86_64.zip',
                       'rustdesk-1.5.3-sos-windows-x86_64.zip']
        self.assertFalse(any(name.lower().endswith('.json') or name.startswith('source-') or name.startswith('build-info-')
                             for name in public_assets))

    def test_sha256sums_contract_excludes_json_metadata(self):
        import scripts.release.production as production
        source=Path(production.__file__).read_text()
        sums_block=source[source.index("release_files = sorted(p for p in directory.iterdir() if p.suffix.lower() != '.json')"):source.index("release_files = sorted(p for p in directory.iterdir() if p.suffix.lower() != '.json')", source.index("release_files = sorted(p for p in directory.iterdir() if p.suffix.lower() != '.json')")+1)]
        self.assertIn("p.suffix.lower() != '.json'", sums_block)
        self.assertIn("hashlib.sha256(p.read_bytes())", sums_block)
        self.assertNotIn("build-info-", sums_block)

    def test_existing_complete_release_skips_build(self):
        d=self.discovery(existing=True);self.assertFalse(d['build_needed']);self.assertFalse(d['publish_needed'])
    def test_force_never_overwrites(self):
        d=self.discovery(existing=True,force=True);self.assertTrue(d['build_needed']);self.assertFalse(d['publish_needed'])
    def test_incomplete_release_fails_closed(self):
        with self.assertRaises(ValueError):self.discovery(existing=True,partial=True)
    def test_wrong_repository_never_writes(self):
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':'billradar/rustdesk'}), self.assertRaises(ValueError):
            production.publish(Path('.'), '')
    def test_first_release_without_dryrun_cannot_write(self):
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':production.REPOSITORY}),patch.object(production,'api',return_value=[]), \
             patch.object(production,'request') as writes,self.assertRaisesRegex(ValueError,'First production release'):
            production.publish(Path('.'), '')
        writes.assert_not_called()

    def test_completed_log_credential_blocks_before_publication(self):
        def api(path, **kwargs):
            if '/actions/runs/' in path:
                return {'jobs':[{'id':12,'status':'completed','conclusion':'success'}]}
            return [{'draft':False,'prerelease':False,'tag_name':'v1.5.3-custom.1',
                     'body':'Automation-State: complete'}]
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':production.REPOSITORY,'GITHUB_RUN_ID':'43'}), \
             patch.object(production,'api',side_effect=api),patch.object(production,'gh',return_value='ghp_'+'a'*36), \
             patch.object(production,'request') as writes, self.assertRaisesRegex(ValueError,'credential'):
            production.publish(Path('.'), '')
        writes.assert_not_called()

class JobLogScanTests(unittest.TestCase):
    def test_ansi_logs_are_captured_and_scanned_without_output(self):
        out=io.StringIO()
        with patch.object(production,'gh',return_value='\x1b[32mFinished\x1b[0m'), contextlib.redirect_stdout(out) as output:
            production.scan_job_log(12)
            production.gh.assert_called_once_with('api','--allow-escape-sequences',f'repos/{production.REPOSITORY}/actions/jobs/12/logs')
        self.assertEqual(output.getvalue(),'')
    def test_color_split_credential_still_blocks(self):
        token='ghp_'+'a'*36
        formatted=token[:10]+'\x1b[32m'+token[10:]+'\x1b[0m'
        with patch.object(production,'gh',return_value=formatted), self.assertRaisesRegex(ValueError,'credential'):
            production.scan_job_log(12)
    def test_unreadable_log_blocks(self):
        import subprocess
        with patch.object(production,'gh',side_effect=subprocess.CalledProcessError(1,['gh','api'])), self.assertRaises(subprocess.CalledProcessError):
            production.scan_job_log(12)

class ReleaseAppContractTests(unittest.TestCase):
    def test_configuration_rejects_missing_values_without_exposing_them(self):
        from scripts.release.app_credentials import require_configuration
        require_configuration('Iv1.example', 'true')
        for client,key in [('', 'true'),('  ','true'),('Iv1.example','false'),('Iv1.example','')]:
            with self.subTest(client=client,key=key),self.assertRaisesRegex(ValueError,'Release App configuration missing'):
                require_configuration(client,key)

    def test_token_is_short_lived_repo_scoped_and_node24_pinned(self):
        import yaml
        root=Path(__file__).resolve().parents[2]
        action=yaml.safe_load((root/'.github/actions/release-app-token/action.yml').read_text())
        steps=action['runs']['steps']
        self.assertEqual(len(steps),1)
        self.assertEqual(steps[0]['uses'],'actions/create-github-app-token@bcd2ba49218906704ab6c1aa796996da409d3eb1')
        inputs=steps[0]['with']
        self.assertEqual(inputs['owner'],'${{ github.repository_owner }}')
        self.assertEqual(inputs['repositories'],'${{ github.event.repository.name }}')
        self.assertEqual({k:v for k,v in inputs.items() if k.startswith('permission-')},
                         {'permission-contents':'write','permission-workflows':'write','permission-actions':'read'})
        self.assertNotIn('skip-token-revoke',inputs)

    def test_app_credentials_only_reach_gated_release_steps(self):
        import yaml
        root=Path(__file__).resolve().parents[2]
        allowed={('tag.yml','draft'),('nightly.yml','draft')}
        found=set()
        for path in (root/'.github/workflows').glob('*.yml'):
            workflow=yaml.safe_load(path.read_text())
            for name,job in workflow['jobs'].items():
                steps=job.get('steps',[])
                token_steps=[(i,x) for i,x in enumerate(steps) if x.get('uses')=='./.github/actions/release-app-token']
                if token_steps:
                    found.add((path.name,name))
                    self.assertIn((path.name,name),allowed)
                    self.assertIn('workflow_dispatch',job['if'])
                    self.assertIn('refs/heads/main',job['if'])
                    self.assertEqual(len(token_steps),1)
                    index,step=token_steps[0]
                    self.assertEqual(step['with']['private-key'],'${{ secrets.RELEASE_APP_PRIVATE_KEY }}')
                    self.assertEqual(index,len(steps)-2)
                    self.assertEqual(steps[-1]['env']['GH_TOKEN'],'${{ steps.release-app.outputs.token }}')
                    self.assertNotIn('release-app.outputs.token',str(job.get('env',{})))
                for step in steps:
                    if '${{ secrets.RELEASE_APP_PRIVATE_KEY }}' in str(step):
                        if path.name=='publish-stable.yml':
                            self.assertEqual(name,'publish')
                            self.assertIn("github.ref == 'refs/heads/main'",job['if'])
                            self.assertIn('workflow_dispatch',job['if'])
                            self.assertEqual(step.get('uses'),'actions/create-github-app-token@bcd2ba49218906704ab6c1aa796996da409d3eb1')
                            self.assertEqual(step['with']['permission-administration'],'read')
                            self.assertNotIn('permission-workflows',step['with'])
                        else:self.assertEqual(step.get('uses'),'./.github/actions/release-app-token')
            if path.name in ('tag.yml','nightly.yml'):
                steps=workflow['jobs']['resolve']['steps']
                check=next(x for x in steps if 'app_credentials.py' in x.get('run',''))
                self.assertEqual(check['if'],"inputs.release_mode != 'dry-run'")
                self.assertEqual(check['env']['RELEASE_APP_KEY_PRESENT'],"${{ secrets.RELEASE_APP_PRIVATE_KEY != '' }}")
        self.assertEqual(found,allowed)


if __name__ == "__main__": unittest.main()

class StaticPatchsetSelectionTests(unittest.TestCase):
    def test_version_boundary_is_the_only_selection_rule(self):
        from scripts.upstream.patchsets import patchset_for_version, select
        self.assertEqual(patchset_for_version('1.5.3'), 'v3')
        with self.assertRaisesRegex(ValueError, 'Retired'): patchset_for_version('1.5.0')
        self.assertEqual(patchset_for_version('1.6.0'), 'v3')
        self.assertEqual(select('0' * 40, Path('/does/not/exist'), upstream_ref='1.5.3'), 'v3')

    def test_selection_does_not_call_hash_or_verify(self):
        from scripts.upstream import patchsets
        with patch.object(patchsets, 'patch_hash', side_effect=AssertionError('hash must not select patchset')), patch.object(patchsets, 'verify', side_effect=AssertionError('verify must not select patchset')):
            self.assertEqual(patchsets.select('f' * 40, Path('/missing'), upstream_ref='1.5.3'), 'v3')

    def test_missing_selected_directory_fails_closed(self):
        from scripts.upstream import patchsets
        with tempfile.TemporaryDirectory() as tmp, patch.object(patchsets, 'ROOT', Path(tmp)):
            import shutil
            (Path(tmp) / 'metadata').mkdir()
            shutil.copyfile(Path(__file__).resolve().parents[2] / 'metadata/patch-profiles.json', Path(tmp) / 'metadata/patch-profiles.json')
            (Path(tmp) / 'patchsets' / 'v3' / 'common').mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, 'incomplete'):
                patchsets.patchset_for_version('1.5.3')
