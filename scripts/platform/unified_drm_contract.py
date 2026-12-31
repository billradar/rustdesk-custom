"""Exact-source unified Linux build and package gate contracts."""
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from scripts.platform import unified_drm as drm


class UnifiedDrmContract(unittest.TestCase):
    def test_exact_source_only(self):
        self.assertTrue(drm.enabled(drm.SOURCE))
        self.assertFalse(drm.enabled('51f94394ce61e1f3d26229565c326b2862cbdd1f'))
        self.assertFalse(drm.enabled('a'*40))

    def test_both_rpm_recipes_and_deb_remain_with_drm_tests(self):
        raw='\n'.join([
            'export DRMTAP_PREBUILT_DIR=/workspace/third_party/libdrmtap/build-pkg',
            drm.NATIVE,drm.PACKAGING,'# rpm package','check_rpm_drm "$name"',
            '# rpm suse package','check_rpm_drm "$name"'])
        result=drm.adapt(raw)
        self.assertIn('cargo build --locked --lib $JOBS --features "$FEATURES" --release',result)
        self.assertIn(drm.PACKAGING+' --hwcodec --unix-file-copy-paste',result)
        self.assertNotIn('--no-drm',result)
        self.assertEqual(result.count('check_rpm_drm "$name"'),2)
        self.assertEqual(result.count('run_drm_tests cargo test'),12)
        drm.verify_rendered_recipe(result)
        for stale in (raw,result+' --no-drm',
                      result.replace('drm,drm-wake','drm',1),
                      result.replace('run_drm_tests cargo test','true # skipped',1)):
            with self.assertRaisesRegex(ValueError,'rendered unified DRM worker recipe mismatch'):
                drm.verify_rendered_recipe(stale)
        for drift in (raw.replace(drm.NATIVE,'cargo build'),
                      raw.replace('# rpm suse package','# changed'),
                      raw.replace('check_rpm_drm "$name"','true',1)):
            with self.assertRaisesRegex(ValueError,'recipe drift'):
                drm.adapt(drift)

    def test_report_requires_new_drm_evidence(self):
        report={'drm':{'mode':'UNIFIED_DRM','libdrmtap_sha':drm.PIN,
                       'libdrmtap_version':drm.VERSION,'test_groups':12,'test_count':12},
                'packages':[{'libdrmtap_sha256':c*64} for c in 'abc']}
        drm.verify_report(report)
        for invalid in ({},dict(report,drm=dict(report['drm'],test_count=0)),
                        dict(report,drm=dict(report['drm'],libdrmtap_sha='x')),
                        dict(report,packages=report['packages'][:2])):
            with self.assertRaises(ValueError):
                drm.verify_report(invalid)

    def test_production_source_binding_and_legacy_routing(self):
        from scripts.release.nightly import separate_wayland
        self.assertFalse(separate_wayland(drm.SOURCE,True))
        self.assertFalse(separate_wayland(drm.SOURCE,False))
        from scripts.release import nightly
        with patch.object(nightly,'api',return_value=dict(status='behind',ahead_by=0,behind_by=12,
                base_commit={'sha':drm.SOURCE},merge_base_commit={'sha':'a'*40})):
            self.assertTrue(separate_wayland('a'*40,True))
            self.assertFalse(separate_wayland('a'*40,False))
        with self.assertRaises(ValueError):
            separate_wayland('latest',True)
        m={'upstream_sha':drm.SOURCE,'files':{'build.py':drm.BUILD_SHA256}}
        i={'upstream_sha':drm.SOURCE,'platform_adapter_signature':drm.PLATFORM_SIGNATURE,
           'drm':{'mode':'UNIFIED_DRM','libdrmtap_sha':drm.PIN,
                  'libdrmtap_version':drm.VERSION,'test_groups':12,'test_count':12}}
        drm.validate_source_evidence(i,m)
        for bad in (dict(i,drm={}),dict(i,build_flavor='unattended-wayland'),
                    dict(i,platform_adapter_signature='x')):
            with self.assertRaises(ValueError):
                drm.validate_source_evidence(bad,m)
        with self.assertRaises(ValueError):
            drm.validate_source_evidence(i,dict(m,files={'build.py':'x'}))

    def test_ancestry_routes_future_sources_without_approving_them(self):
        from scripts.release import nightly
        successor='c'*40
        response=dict(status='ahead',ahead_by=5,behind_by=0,
                      base_commit={'sha':drm.SOURCE},merge_base_commit={'sha':drm.SOURCE})
        with patch.object(nightly,'api',return_value=response) as api:
            self.assertEqual(nightly.wayland_generation(successor),'UNIFIED')
            api.assert_called_once_with('repos/rustdesk/rustdesk/compare/'+drm.SOURCE+'...'+successor+'?per_page=1')
            self.assertFalse(nightly.separate_wayland(successor,True))
            with self.assertRaisesRegex(ValueError,'exact-source DRM recipe review'):
                nightly.require_reviewed_wayland_generation(successor)
        with patch.object(nightly,'api') as api:
            self.assertEqual(nightly.require_reviewed_wayland_generation(drm.SOURCE),'UNIFIED')
            api.assert_not_called()
        for bad in ({},None,dict(response,status='diverged',behind_by=1),
                    dict(response,merge_base_commit={'sha':'d'*40}),
                    dict(response,ahead_by=True),dict(response,base_commit={'sha':'d'*40})):
            with patch.object(nightly,'api',return_value=bad),self.assertRaises(ValueError):
                nightly.separate_wayland(successor,True)
        with patch.object(nightly,'api',side_effect=OSError('unavailable')),self.assertRaises(OSError):
            nightly.separate_wayland(successor,False)

    def test_host_dependency_precedes_crate_type_mutation(self):
        builder=(Path(drm.__file__).resolve().parents[2]/'scripts/build/linux.sh').read_text()
        self.assertLess(builder.index('python3 -m scripts.platform.unified_drm'),
                        builder.index('p.write_text(s.replace(old'))
        self.assertIn("reviewed['signature']==current['signature'] and",
                      Path(drm.__file__).read_text())

    def test_hdr_backport(self):
        self.assertEqual(drm.version_for(drm.target_pin(drm.CI_STABLE_SOURCE)), '0.6.3')
        self.assertEqual(drm.version_for(drm.target_pin(drm.SOURCE)), '0.6.1')
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'build.py'
            p.write_text(drm.PIN)
            with self.assertRaises(ValueError):
                drm.backport_hdr(td)
            with patch.object(drm,'BUILD_SHA256',drm.sha(p)):
                drm.backport_hdr(td)
            self.assertEqual(p.read_text(),drm.HDR_PIN)

    def test_head_pin_bound_to_manifest(self):
        with tempfile.TemporaryDirectory() as td, patch.object(drm.nightly_head,'active',return_value=True):
            p=Path(td)/'build.py'
            p.write_text("LIBDRMTAP_SHA_PINNED = '"+'e'*40+"'\n")
            self.assertEqual(drm.dependency_pin(td),'e'*40)
            p.write_text(p.read_text()*2)
            with self.assertRaises(ValueError):
                drm.dependency_pin(td)
            self.assertIsNone(drm.dependency_pin(td,optional=True))

    def test_live_version_declaration_and_future_versions(self):
        for version in ('0.6.4','0.6.5','0.7.0'):
            text="project('libdrmtap', 'c',\n    version: '"+version+"',\n)\n"
            self.assertEqual(drm.meson_version(text),version)
        for bad in ("project('other', 'c',\n version: '0.6.4',\n)\n",
                    "project('libdrmtap', 'c',\n version: '1.0.0',\n)\n",
                    "project('libdrmtap', 'c',\n version: '0.6.4',\n version: '0.6.5',\n)\n",
                    "project('libdrmtap', 'c',\n version: unknown,\n)\n"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                drm.meson_version(bad)

    def test_local_version_requires_exact_commit_and_clean_declaration(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            tree=Path(td)
            subprocess.run(['git','init','-q',td],check=True)
            f=tree/'meson.build'
            f.write_bytes(b"project('libdrmtap', 'c',\n version: '0.6.4',\n)\n")
            subprocess.run(['git','-C',td,'add','meson.build'],check=True)
            subprocess.run(['git','-C',td,'-c','user.name=Fixture','-c',
                            'user.email=fixture@example.invalid','commit','-qm','fixture'],check=True)
            pin=drm.source(tree)
            self.assertEqual(drm.version_for(pin,tree),'0.6.4')
            with self.assertRaisesRegex(ValueError,'source drift'):
                drm.version_for('f'*40,tree)
            f.write_bytes(f.read_bytes().replace(b'0.6.4',b'0.6.5'))
            with self.assertRaisesRegex(ValueError,'version file drift'):
                drm.version_for(pin,tree)

    def test_remote_resolution_is_pinned_and_fail_closed(self):
        pin='bea9bafe4a87a2aa6b9b80c3e0eceb5e8ae5da3b'
        text="project('libdrmtap', 'c',\n version: '0.6.4',\n)\n"
        commands=[]
        def git(tree,*args):
            commands.append(args)
            if args==('rev-parse','FETCH_HEAD'):return pin+'\n'
            if args==('ls-tree',pin,'--','meson.build'):
                return '100644 blob '+'a'*40+'\tmeson.build\n'
            if args==('show',pin+':meson.build'):return text
            return ''
        drm.remote_version.cache_clear()
        self.addCleanup(drm.remote_version.cache_clear)
        with patch.object(drm,'git_text',side_effect=git):
            self.assertEqual(drm.version_for(pin),'0.6.4')
            self.assertEqual(drm.version_for(pin),'0.6.4')
        self.assertEqual(commands.count(('fetch','--quiet','--depth=1','--no-tags',drm.REPOSITORY,pin)),1)
        drm.remote_version.cache_clear()
        with patch.object(drm,'git_text',side_effect=['','','f'*40]):
            with self.assertRaisesRegex(ValueError,'fetch drift'):
                drm.version_for(pin)
        with patch.object(drm,'git_text',side_effect=['','',pin,'120000 blob '+'a'*40+'\tmeson.build']):
            with self.assertRaisesRegex(ValueError,'unsafe libdrmtap'):
                drm.version_for(pin)
        with patch.object(drm,'remote_version') as fetch:
            for invalid in ('HEAD','latest','--help',None):
                with self.assertRaises(ValueError):drm.version_for(invalid)
            self.assertEqual(drm.version_for(drm.PIN),'0.6.1')
            self.assertEqual(drm.version_for(drm.HDR_PIN),'0.6.3')
            fetch.assert_not_called()

    def test_live_manifest_evidence_and_package_version_agree(self):
        import os
        pin='bea9bafe4a87a2aa6b9b80c3e0eceb5e8ae5da3b'
        source='db75331268219adedc271704aab150f109ed751c'
        m=dict(upstream_sha=source,libdrmtap_sha=pin,
               client_update_identity={'channel':'nightly'})
        d=dict(mode='UNIFIED_DRM',libdrmtap_sha=pin,libdrmtap_version='0.6.4',
               test_groups=len(drm.TEST_GROUPS)+1,test_count=len(drm.TEST_GROUPS)+1)
        i=dict(upstream_sha=source,channel='nightly',drm=d)
        with patch.dict(os.environ,{'BUILD_CHANNEL':'nightly'}), \
             patch.object(drm.nightly_head,'unified',return_value=True), \
             patch.object(drm,'remote_version',return_value='0.6.4'):
            drm.validate_source_evidence(i,m)
            for bad in (dict(d,libdrmtap_version='0.6.1'),
                        dict(d,libdrmtap_sha='f'*40),dict(d,test_count=0)):
                with self.assertRaises(ValueError):drm.validate_source_evidence(dict(i,drm=bad),m)
            with self.assertRaisesRegex(ValueError,'missing prepared DRM pin'):
                drm.validate_source_evidence(i,dict(m,libdrmtap_sha=None))
            with tempfile.TemporaryDirectory() as td, \
                 patch('scripts.platform.platform_package.architecture'):
                root=Path(td)
                directory=root/'usr/lib/rustdesk'
                directory.mkdir(parents=True)
                (root/'librustdesk.so').write_bytes(b'/usr/lib/rustdesk/libdrmtap.so.0 enable-drm-display-wake')
                real=directory/'libdrmtap.so.0.6.4'
                real.write_bytes(b'libEGL.so.1 eglCreateImageKHR')
                link=directory/'libdrmtap.so.0'
                link.symlink_to(real.name)
                self.assertEqual(drm.payload(root,'x86_64',pin),drm.sha(real))
                link.unlink()
                link.symlink_to('libdrmtap.so.0.6.1')
                with self.assertRaisesRegex(ValueError,'SONAME inventory'):
                    drm.payload(root,'x86_64',pin)

    def test_missing_native_payload_fails(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(ValueError,'ambiguous native library'):
                drm.payload(Path(td),'x86_64')


if __name__=='__main__':
    unittest.main()
