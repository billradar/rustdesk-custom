"""The formal v2 Mac receipt uses the production inventory checks, never release authority."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.build import macos_arm64 as mac, macos_arm64_ci as candidate, recipe_admission, formal_validation as formal
from scripts.source.formal_source_contract import ENV

from scripts.build.recipe_admission_contract import HistoricalRecipeFixture

class FormalMacContract(HistoricalRecipeFixture):
    def test_formal_receipt_inventory_and_release_denial(self):
        self.check_receipt(recipe_admission.BASE)

    def test_ci_candidate_receipt_includes_lockfile_and_denies_release(self):
        self.check_receipt(formal.CANDIDATE)

    def check_receipt(self, sha):
        locked = sha == formal.CANDIDATE
        env = dict(ENV, UPSTREAM_EXPECTED_SHA=sha)
        if locked:
            env.update(GITHUB_EVENT_NAME='pull_request', GITHUB_HEAD_REF='development')
        with patch.dict(os.environ,env,clear=True):
            marker=formal.context(sha)
            tools = dict(candidate.BRIDGE_TOOLS, bridge_flutter='3.44.9') if locked else candidate.BRIDGE_TOOLS
            signature = '4d5e2bbd778390f6a81b66083c193e44b811eab887c5b21424815f1d68150bfc' if locked else candidate.PLATFORM_SIGNATURE
            bridge_signature = formal.candidate_signature(sha) if locked else candidate.BRIDGE_SIGNATURE
            approval = dict(ci_candidate_only=True, release_eligible=False) if locked else recipe_admission.annotations(sha)
            # Independently assert the ordered reviewed inventory; the lockfile
            # is the fifth transform, not the fourth. Historical order is unchanged.
            transforms = list(candidate.TRANSFORMS) + (['flutter/lib/desktop/pages/connection_page.dart', 'flutter/pubspec.lock'] if locked else [])
            self.assertEqual(mac.formal_transform_inputs(sha), transforms)
            inputs = transforms + list(candidate.BRIDGE_FILES)
            p=dict(candidate.TOOLS,**tools,platform='macos',architecture='aarch64',
                   signature=signature,bridge_signature=bridge_signature,
                   candidate_source_sha=sha,stable_allowed=False,macos_flutter344=True,
                   patch_sha256='d'*64,source_workflow_sha256='e'*64,
                   reviewed_transform_inputs=transforms,
                   reviewed_bridge_inputs=list(candidate.BRIDGE_FILES),production_receipt_qualified=False,
                   **approval)
            before={n:'a'*64 for n in inputs}
            after={n:'b'*64 for n in inputs}
            manifest=dict(upstream_sha=sha,patchset='v4',custom_repository=ENV['GITHUB_REPOSITORY'],
                          custom_repository_sha=ENV['GITHUB_SHA'],prepare_workflow_run='123',
                          client_update_identity={'channel':'ci'},formal_validation=marker,variant='standard',
                          build_adapter_signature=bridge_signature,
                          files=dict(before,**{mac.bridge_recipe.PATCH:'d'*64,'.github/workflows/flutter-build.yml':'e'*64}))
            info=dict(upstream_sha=sha,custom_sha=ENV['GITHUB_SHA'],workflow_run='123',
                      flutter=p['bridge_flutter'],patch_sha256=p['patch_sha256'],
                      files={n:after[n] for n in candidate.BRIDGE_FILES})
            r=dict(schema_version=2,formal_validation=marker,release_eligible=False,profile=p,
                   upstream_sha=sha,variant='standard',source_manifest_sha256='f'*64,
                   bridge=info,before=before,after=after)
            self.assertEqual(mac.receipt_checks(r,manifest,'f'*64,formal_validation=True),p)
            with self.assertRaisesRegex(ValueError,'formal validation receipt'):
                mac.receipt_checks(r,manifest,'f'*64)
            for change in ('transform','order','approval','variant','bridge'):
                bad=copy.deepcopy(r)
                if change=='transform':bad['after'].pop(transforms[-1])
                elif change=='order':bad['profile']['reviewed_transform_inputs']=list(reversed(transforms))
                elif change=='approval':bad['release_eligible']=True
                elif change=='variant':bad['variant']='sos'
                else:bad['bridge']['workflow_run']='124'
                with self.subTest(change=change),self.assertRaises(ValueError):
                    mac.receipt_checks(bad,manifest,'f'*64,formal_validation=True)

if __name__=='__main__':
    unittest.main()
