"""Dry-run admission is exact, explicit, and never a Draft approval."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.build import nightly_admission as a, nightly_recipe_review as r
from scripts.release import nightly
from scripts.upstream import patchsets


class NightlyAdmissionContract(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.event=Path(tmp.name)/'event.json'
        self.inputs={'release_mode':'dry-run','expected_sha':a.SOURCE,'official_run_id':'123',
                     'formal_source_sha':'','include_wayland':'false','force_retry':'false'}
        self.write()
        env=patch.dict(os.environ,{'GITHUB_REPOSITORY':a.REPOSITORY,'GITHUB_REF':'refs/heads/main',
            'GITHUB_WORKFLOW_REF':a.REPOSITORY+'/.github/workflows/nightly.yml@refs/heads/main',
            'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_SHA':'b'*40,'GITHUB_RUN_ID':'99',
            'GITHUB_EVENT_PATH':str(self.event),'UPSTREAM_EXPECTED_SHA':a.SOURCE,
            'BUILD_CHANNEL':'nightly','RELEASE_MODE':'dry-run','FORMAL_VALIDATION':'false'})
        env.start();self.addCleanup(env.stop)

    def write(self,**changes):
        self.event.write_text(json.dumps({'inputs':dict(self.inputs,**changes)}))

    def test_exact_context_and_no_draft(self):
        self.assertEqual(a.require_context(a.SOURCE),'123')
        d=dict(upstream_sha=a.SOURCE,upstream_version='1.5.4',patchset='v4',official_run_id='123')
        self.assertTrue(nightly.require_nightly_build_profile(d,allow_dry_run=True)['compatibility_test_only'])
        with self.assertRaises(ValueError):nightly.require_nightly_build_profile(d)
        with self.assertRaises(ValueError):nightly.require_nightly_build_profile(dict(d,official_run_id='124'),allow_dry_run=True)
        with self.assertRaises(ValueError):patchsets.profile_for_version('1.5.4','stable',source_sha=a.SOURCE)
        for change in ({'release_mode':'draft'},{'expected_sha':'a'*40},{'official_run_id':''},
                       {'formal_source_sha':a.SOURCE},{'include_wayland':'true'},{'force_retry':'true'}):
            self.write(**change)
            self.assertFalse(a.enabled())
        self.write()
        for env in ({'GITHUB_REF':'refs/heads/development'},{'GITHUB_EVENT_NAME':'pull_request'},
                    {'GITHUB_WORKFLOW_REF':'other'},{'BUILD_CHANNEL':'stable'},
                    {'RELEASE_MODE':'draft'},{'FORMAL_VALIDATION':'true'}):
            with patch.dict(os.environ,env):self.assertFalse(a.enabled())

    def test_common_and_platform_binding(self):
        p=a.common(dict(source_sha=a.SOURCE,signature=r.COMMON),dict(upstream_version='1.5.4',signature=r.COMMON))
        self.assertTrue(p['nightly_dry_run_admitted'])
        self.assertFalse(p['release_eligible'])
        self.assertFalse(p['stable_allowed'])
        self.assertFalse(p['ci_candidate_only'])
        for name,(signature,runners) in r.PLATFORMS.items():
            for arch,runner in runners.items():
                self.assertFalse(a.platform(dict(candidate_source_sha=a.SOURCE,platform=name,architecture=arch,
                    signature=signature,runner=runner,official_disabled=False),name,arch)['release_eligible'])
        with self.assertRaises(ValueError):a.require_context('a'*40)

    def test_manifest_does_not_accept_fixture_or_cross_run(self):
        m=dict(upstream_sha=a.SOURCE,upstream_version='1.5.4',patchset='v4',build_adapter_signature=r.COMMON,
               client_update_identity={'channel':'nightly'},custom_repository_sha='b'*40,prepare_workflow_run='99',
               variant='standard',common_patch_hash=r.PATCH_HASHES['common'],sos_patch_hash=None)
        info=dict(configuration='PRODUCTION',channel='nightly',variant='standard',platform='linux',
                  architecture='aarch64',platform_adapter_signature=r.PLATFORMS['linux'][0])
        a.validate_manifest(m,info)
        for bad in (dict(m,formal_validation={}),dict(m,prepare_workflow_run='98'),
                    dict(m,build_adapter_signature='0'*64),dict(m,client_update_identity={'channel':'ci'})):
            with self.assertRaises(ValueError):a.validate_manifest(bad,info)
        for bad in (dict(info,configuration='TEST ONLY'),dict(info,platform_adapter_signature='0'*64)):
            with self.assertRaises(ValueError):a.validate_manifest(m,bad)


if __name__=='__main__':
    unittest.main()
