"""Negative and positive contracts for explicit Nightly review."""
import unittest
from unittest.mock import patch
from scripts.build import nightly_recipe_review as review
from scripts.build import build_adapter
from scripts.upstream import patchsets


class NightlyRecipeReviewContract(unittest.TestCase):
    def test_exact_source_and_patch_revision(self):
        self.assertEqual(review.source(review.SOURCE),review.SOURCE)
        for sha in ('a'*40,'latest',''):
            with self.assertRaises(ValueError):
                review.source(sha)
        with patch.object(patchsets,'verify',return_value={'revision':3,'hashes':review.PATCH_HASHES}):
            with self.assertRaisesRegex(ValueError,'patch content changed'):
                review.source(review.SOURCE)

    def test_common_review_is_not_production_authority(self):
        p=dict(signature=review.COMMON,upstream_version='1.5.4')
        candidate=dict(source_sha=review.SOURCE,signature=review.COMMON)
        result=review.common(candidate,p)
        self.assertTrue(result['nightly_recipe_reviewed'])
        for key in ('release_eligible','nightly_build_admitted','stable_allowed'):
            self.assertIs(result[key],False)
        with self.assertRaises(ValueError):
            review.common(candidate,dict(p,signature='0'*64))
        with self.assertRaises(ValueError):
            patchsets.profile_for_version('1.5.4','stable',source_sha=review.SOURCE)
        self.assertTrue(patchsets.profile_for_version('1.5.4','nightly',source_sha=review.SOURCE)['compatibility_test_only'])

    def test_platform_matrix_and_drift(self):
        for name,(signature,runners) in review.PLATFORMS.items():
            for arch,runner in runners.items():
                p=dict(candidate_source_sha=review.SOURCE,platform=name,architecture=arch,
                       signature=signature,runner=runner,official_disabled=False)
                self.assertFalse(review.platform(p,name,arch)['nightly_build_admitted'])
                for bad in (dict(p,runner='other'),dict(p,signature='0'*64),
                            dict(p,official_disabled=True),dict(p,candidate_source_sha='f'*40)):
                    with self.assertRaises(ValueError):
                        review.platform(bad,name,arch)
        self.assertEqual(sum(x['targets'] for x in review.AGGREGATES.values()),15)

    def test_review_never_replaces_normal_common_gate(self):
        from pathlib import Path
        p=dict(signature=review.COMMON,upstream_version='1.5.4')
        row=dict(source_sha=review.SOURCE,signature=review.COMMON,id='test-ci-only')
        with patch.object(build_adapter,'inspect',return_value=(p,{})), \
                patch.object(build_adapter,'_ci_candidate',return_value=row):
            for channel in ('nightly','stable'):
                with self.assertRaises(ValueError):
                    build_adapter.check(Path('.'),channel=channel)
            self.assertFalse(build_adapter.check(Path('.'),channel='nightly',recipe_review=True)['release_eligible'])


if __name__=='__main__':
    unittest.main()
