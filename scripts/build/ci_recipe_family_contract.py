"""Offline contracts for interface-family matching without native/release admission."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.build import ci_recipe_family as family
from scripts.build import build_adapter
from scripts.platform import platform_adapter


class RecipeFamilyContract(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[2]
        self.registry = json.loads((self.root/'metadata/build/ci-recipe-families.json').read_text())
        self.row = self.registry['families'][0]
        self.common = dict(signature=self.row['common_signature'], upstream_version='1.5.5')
        self.sha = 'a'*40

    def observation(self, tree, platform, arch):
        return dict(signature=self.row['platform_signatures'][platform],
                    runner=platform_adapter.CI_PLATFORM_RUNNERS[platform][arch],
                    official_disabled=False), {}

    def match(self, registry=None, observation=None, common=None, meta=None):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root/'metadata/build/ci-recipe-families.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(registry or self.registry))
            with patch.object(family.patchsets, 'require_selection',
                              return_value=dict(compatibility_test_only=True, stable_allowed=False)), \
                    patch.object(family.patchsets, 'verify',
                                 return_value=meta or dict(revision=self.row['patch_revision'], hashes=self.row['patch_hashes'])), \
                    patch.object(platform_adapter, 'inspect', side_effect=observation or self.observation):
                return family.match(root, common or self.common, self.sha, root)

    def test_matches_new_sha_without_release_approval(self):
        result = self.match()
        self.assertEqual(result['source_sha'], self.sha)
        self.assertEqual(result['reviewed_reference_sha'], self.row['reviewed_reference_sha'])
        self.assertTrue(result['ci_only'])
        self.assertFalse(result['stable_allowed'])

    def test_drift_fails_closed(self):
        with self.assertRaisesRegex(ValueError, 'common interface drift'):
            self.match(common=dict(self.common, signature='0'*64))
        def drift(tree, platform, arch):
            observed, job = self.observation(tree, platform, arch)
            if platform == 'android':
                observed['signature'] = '0'*64
            return observed, job
        with self.assertRaisesRegex(ValueError, 'platform interface drift'):
            self.match(observation=drift)
        with self.assertRaisesRegex(ValueError, 'patch policy drift'):
            self.match(meta=dict(revision=999, hashes=self.row['patch_hashes']))
        bad = copy.deepcopy(self.registry)
        bad['families'][0]['nightly_build_admitted'] = True
        with self.assertRaisesRegex(ValueError, 'invalid policy'):
            self.match(registry=bad)

    def test_not_used_by_production_adapter(self):
        with patch.object(build_adapter, 'inspect', return_value=(self.common.copy(), {})), \
                patch.object(build_adapter, 'ROOT', self.root), \
                patch.object(build_adapter, '_official_sha', return_value=self.sha), \
                patch.object(family, 'match', return_value=dict(id='test', source_sha=self.sha,
                    ci_family='test', reviewed_reference_sha='b'*40)) as fn:
            p = build_adapter.check(Path('.'), channel='ci')
            self.assertTrue(p['ci_candidate_only'])
            self.assertFalse(p['stable_allowed'])
            self.assertEqual(p['candidate_source_sha'], self.sha)
            fn.assert_called_once()
            for channel in ('stable', 'nightly'):
                with self.assertRaisesRegex(ValueError, 'unknown critical'):
                    build_adapter.check(Path('.'), channel=channel)
            fn.assert_called_once()


if __name__ == '__main__':
    unittest.main()
