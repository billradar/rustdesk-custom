"""Release pair isolation and regressions from PR 319."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts.build import cd_pair as pair, nasm_download as nasm
from scripts.ci import native_scope
from scripts.release.qualification import plan


class PairTests(unittest.TestCase):
    def test_target_equivalence(self):
        for channel in ('stable', 'nightly'):
            rows = [r for r in plan(channel, False)['selected'] if r['platform'] in ('macos','linux')]
            self.assertEqual(pair.schedule(rows, False), rows)
            result = pair.schedule(rows, True)
            self.assertTrue(any(row.get('paired') for row in result))
            expanded = [(r['platform'], r['arch'], v) for r in result
                        for v in (['standard','sos'] if r.get('paired') else [r['variant']])]
            self.assertCountEqual(expanded, [(r['platform'],r['arch'],r['variant']) for r in rows])
            one = rows[:1]
            self.assertEqual(pair.schedule(one, True), one)
            mismatched = [one[0],dict(one[0], runner='other',variant='sos')]
            self.assertEqual(pair.schedule(mismatched, True), mismatched)

    def test_workflow_order(self):
        for file, jobs in [('build-platform',['platform-build']),('build-stable-windows',['build','build-arm64'])]:
            doc = yaml.safe_load((pair.ROOT/'.github/workflows'/(file+'.yml')).read_text())
            for name in jobs:
                job = doc['jobs'][name]
                if name.startswith('build'):
                    self.assertIn('CD_BFP_PAIR',job['strategy']['matrix']['variant'])
                steps = job['steps']
                upload = [i for i,s in enumerate(steps) if s.get('uses','').startswith('actions/upload-artifact@')]
                switch = next(i for i,s in enumerate(steps) if 'cd_pair second' in s.get('run',''))
                self.assertLess(upload[0],switch)
                self.assertLess(switch,upload[1])
                self.assertIn('sos',steps[upload[1]]['with']['name'])
                self.assertTrue(all('CD_PAIR' in s.get('if','') for s in steps[switch:upload[1]+1]))

    def test_linux_pair_switch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            work = root/'.work'
            first, second = work/'prepared-input', work/'pair-sos'
            for target in (first,second):
                (target/'source').mkdir(parents=True)
                (target/'source/Cargo.lock').write_text('locked')
            (root/'artifacts').mkdir()
            (root/'artifacts/standard').touch()
            (second/'source/sos').touch()
            env = dict(PLATFORM='linux', PLATFORM_ARCH='x86_64', VARIANT='standard',
                       CD_PAIR='true', RUNNER_OS='Linux', RUNNER_ARCH='X64',
                       GITHUB_SHA='a'*40, GITHUB_RUN_ID='88', PATCHSET='v4',
                       UPSTREAM_EXPECTED_SHA='b'*40, BFP_VCPKG='c'*40,
                       VCPKG_ROOT='/opt/artifacts/vcpkg', GITHUB_ENV=str(root/'env'))
            with (patch.multiple(pair, ROOT=root, WORK=work, FIRST=first, SECOND=second),
                  patch.dict(os.environ,env), patch.object(pair,'namespace'),
                  patch('scripts.source.prepared_source.unpack'),
                  patch('scripts.source.prepared_source.verify_tree') as verify,
                  patch.object(pair.bfp_desktop,'remove_native_dependencies') as reset):
                (second/'source/Cargo.lock').write_text('drift')
                with self.assertRaisesRegex(ValueError,'recipes differ'):
                    pair.pair('first')
                (second/'source/Cargo.lock').write_text('locked')
                pair.pair('first')
                pair.pair('second')
                verify.assert_called_once_with(second/'source','sos','b'*40,'v4','a'*40,'88')
                reset.assert_called_once()
                self.assertTrue((first/'source/sos').exists())
                self.assertFalse((root/'artifacts').exists())
                self.assertTrue((work/'standard-artifacts/standard').exists())

    def test_utf8_event(self):
        repo = 'billradar/rustdesk-custom'
        ref = 'refs/pull/319/merge'
        event = dict(number=319,pull_request=dict(title='构建依赖与故障分类',base=dict(ref='main'),
                     head=dict(repo=dict(full_name=repo),ref='development')))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'event.json'
            path.write_text(json.dumps(event,ensure_ascii=False),encoding='utf-8-sig')
            with patch.dict(os.environ,dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=repo,
                    GITHUB_REF=ref,GITHUB_EVENT_NAME='pull_request',GITHUB_EVENT_PATH=str(path),
                    GITHUB_WORKFLOW_REF=repo+'/.github/workflows/ci.yml@'+ref,GITHUB_HEAD_REF='development',
                    BUILD_CHANNEL='ci',BUILD_CONFIGURATION='TEST ONLY',PATCHSET='v4'),clear=True):
                self.assertTrue(native_scope.active_context())
                os.environ['GITHUB_HEAD_REF']='other'
                self.assertFalse(native_scope.active_context())

    def test_nasm_fallback_and_corruption(self):
        import hashlib
        digest = hashlib.sha256(b'good').hexdigest()
        original = 'wget https://www.nasm.us'+nasm.PATH+'\necho "'+digest+'  '+nasm.ARCHIVE+'" | shasum -a 256 -c -'
        with patch.object(nasm,'SHA',digest), tempfile.TemporaryDirectory() as temp:
            script = nasm.resilient(original)
            with self.assertRaises(ValueError):
                nasm.resilient(original.replace(digest,'0'*64))
            shell = """set -euo pipefail
curl() {
  [[ "$*" != *www.nasm.us* ]] || return 6
  printf %s "$PAYLOAD" > "${!#}"
}
"""
            for data in ('bad','good'):
                result = subprocess.run(['bash','-c',shell+script],cwd=temp,env=dict(os.environ,PAYLOAD=data),
                                        text=True,capture_output=True)
                self.assertEqual(result.returncode==0,data=='good',result.stderr)
                self.assertEqual((Path(temp)/nasm.ARCHIVE).exists(),data=='good')
