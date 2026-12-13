"""Official archive lookup, verified cache reads, and untouched fallback path."""
import shutil
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml
import zipfile

from scripts.ci import bfp_sdk as sdk
from scripts.ci.planner import ROOT


class SDKTests(unittest.TestCase):
    def fixture(self,host='Windows',arch='x64',payload=b'official archive'):
        row=dict(channel='stable',version='3.24.5',dart_sdk_arch=arch,
                 archive=f'stable/{sdk.OS[host]}/flutter_{sdk.OS[host]}_3.24.5-stable.zip',sha256=hashlib.sha256(payload).hexdigest())
        manifest=dict(base_url=sdk.ORIGIN.rstrip('/'),releases=[row])
        return manifest,row

    def test_windows_extracts_verified_sdk_with_explicit_unzip(self):
        with tempfile.TemporaryDirectory() as tmp:
            env=dict(RUSTDESK_UNZIP=shutil.which('unzip'), RUNNER_TEMP=tmp, BFP_FLUTTER_VERSION='3.24.5', LOCALAPPDATA=tmp,
                     GITHUB_ENV=str(Path(tmp)/'env'), GITHUB_PATH=str(Path(tmp)/'path'))
            root=sdk.workspace(env)
            (root/'downloads').mkdir(parents=True)
            archive=root/'downloads/flutter_windows_3.24.5-stable.zip'
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('flutter/bin/flutter',b'fixture')
            manifest,_=self.fixture(payload=archive.read_bytes())
            identity=sdk.select(manifest,'3.24.5','Windows','x64')
            (root/'identity.json').write_text(json.dumps(identity))
            with patch.dict('os.environ',PATH=''), patch.object(sdk,'write_output'):
                sdk.execute(env,('Windows','x64'),'install','bfp-cd-stable-')
            self.assertEqual((root/'sdk/flutter/bin/flutter').read_bytes(),b'fixture')

    def test_official_manifest_and_exact_arch(self):
        for host,arch in (('Windows','x64'),('macOS','arm64'),('Linux','x64')):
            m,r=self.fixture(host,arch);i=sdk.select(m,'3.24.5',host,arch)
            self.assertEqual(i['sha256'],r['sha256']);self.assertEqual(i['sdk_arch'],arch)
            with self.assertRaises(ValueError):sdk.select(m,'3.24.6',host,arch)
            with self.assertRaises(ValueError):sdk.select(dict(m,releases=[r,r]),'3.24.5',host,arch)
            with self.assertRaises(ValueError):sdk.select(dict(m,base_url='https://untrusted.invalid'),'3.24.5',host,arch)
            for path in ('../flutter.zip','stable/windows/../flutter.zip','https://untrusted.invalid/flutter.zip','stable/windows/flutter_foo.exe'):
                with self.assertRaises(ValueError):sdk.select(dict(m,releases=[dict(r,archive=path)]),'3.24.5',host,arch)

    def test_corrupt_cache_is_replaced_only_after_verification(self):
        payload=b'official archive';m,_=self.fixture(payload=payload);i=sdk.select(m,'3.24.5','Windows','x64')
        with tempfile.TemporaryDirectory() as tmp:
            archive=Path(tmp)/'flutter.zip';archive.write_bytes(b'bad')
            calls=[]
            def open_url(url,timeout):
                calls.append(url);return io.BytesIO(payload)
            self.assertFalse(sdk.ensure_archive(i,archive,opener=open_url))
            self.assertEqual(archive.read_bytes(),payload)
            self.assertTrue(sdk.ensure_archive(i,archive,opener=open_url))
            self.assertEqual(calls,[sdk.ORIGIN+i['archive']])
            archive.write_bytes(b'corrupt')
            with patch.object(sdk.time,'sleep'),self.assertRaisesRegex(ValueError,'checksum'):
                sdk.ensure_archive(i,archive,opener=lambda *a,**k:io.BytesIO(b'wrong'))
            self.assertEqual(archive.read_bytes(),b'corrupt')
            self.assertFalse(archive.with_suffix('.zip.part').exists())

    def test_sdk_context_host_and_android_arches(self):
        env=dict(RUNNER_ENVIRONMENT='github-hosted',PLATFORM='android',RUNNER_OS='Linux',RUNNER_ARCH='X64')
        with patch.object(sdk,'active_context',return_value=True):
            for a in ('armv7','aarch64','x86_64'):
                self.assertEqual(sdk.context(dict(env,PLATFORM_ARCH=a)),('Linux','x64'))
            self.assertEqual(sdk.context(dict(env,PLATFORM='windows',PLATFORM_ARCH='aarch64',RUNNER_OS='Windows',RUNNER_ARCH='ARM64')),('Windows','x64'))
            for changes in ({'RUNNER_ENVIRONMENT':'self-hosted'},{'GH_TOKEN':'fixture'},{'RUNNER_ARCH':'ARM64'}):
                with self.assertRaises(ValueError):sdk.context(dict(env,PLATFORM_ARCH='aarch64',**changes))

    def test_archive_saved_before_project_mutation_and_fallback(self):
        w=yaml.safe_load((ROOT/'.github/workflows/dry-run.yml').read_text())
        for job in ('package','windows-arm64-fixture'):
            caller=w['jobs'][job]['steps']
            worker=next(i for i,s in enumerate(caller) if s.get('uses')=='./.github/actions/worker-sdk')
            steps=yaml.safe_load((ROOT/'.github/actions/worker-sdk/action.yml').read_text())['runs']['steps']
            plan=next(i for i,s in enumerate(steps) if s.get('id')=='bfp-sdk-plan')
            install=next(i for i,s in enumerate(steps) if s.get('id')=='bfp-sdk-install')
            save=next(i for i,s in enumerate(steps) if s.get('uses','').startswith('actions/cache/save@'))
            fallback=next(i for i,s in enumerate(caller) if s.get('uses','').startswith('subosito/flutter-action@'))
            self.assertLess(plan,install);self.assertLess(install,save);self.assertLess(worker,fallback)
            self.assertEqual(steps[save]['with']['path'],'${{ steps.bfp-sdk-plan.outputs.path }}')
            self.assertIn("steps.bfp-sdk-install.outcome == 'success'",steps[save]['if'])
            self.assertEqual(caller[fallback]['if'],"steps.worker-sdk.outputs.sdk != 'success'")
            self.assertTrue(steps[install]['continue-on-error'])
        ndk=next(s for s in w['jobs']['package']['steps'] if s.get('id')=='ndk')
        self.assertIs(ndk['with']['local-cache'],False)
        steps=w['jobs']['package']['steps']
        verify=next(s for s in steps if s.get('name')=='Verify Android NDK compiler interface')
        self.assertLess(steps.index(ndk),steps.index(verify))
        self.assertLess(steps.index(verify),next(i for i,s in enumerate(steps) if s.get('uses','').startswith('lukka/run-vcpkg@')))
        self.assertIn('steps.ndk.outputs.ndk-path',verify['env']['NDK_PATH'])
        self.assertIn('test -x "$toolchain/clang" && test -x "$toolchain/clang++"',(ROOT/'scripts/build/ndk_compilers.sh').read_text())
