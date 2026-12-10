"""Record and authority boundary for the Stable 1.5.5 recipe review."""
import copy
import unittest
from unittest.mock import patch
from scripts.build import stable_recipe_review as review
from scripts.upstream import patchsets


class StableRecipeReviewContract(unittest.TestCase):
    def test_record_and_candidate_boundary(self):
        record = review.read()
        self.assertEqual(len(record['evidence']['targets']), 15)
        self.assertEqual(sum(a['targets'] for a in record['evidence']['aggregates'].values()), 15)
        self.assertFalse(record['release_eligible'])
        self.assertFalse(record['stable_allowed'])
        with self.assertRaises(ValueError):
            patchsets.require_selection('1.5.5', 'v4', channel='stable', source_sha=review.SOURCE)

    def test_source_and_content_drift(self):
        for sha in ('a'*40, 'latest', ''):
            with self.assertRaises(ValueError):
                review.source(sha)
        with patch.object(patchsets, 'verify', return_value={'revision': 3, 'hashes': review.PATCH_HASHES}):
            with self.assertRaisesRegex(ValueError, 'patch content drift'):
                review.source(review.SOURCE)

    def test_evidence_mismatch(self):
        original = review.read()
        for key in ('stable_allowed', 'release_eligible'):
            record = copy.deepcopy(original)
            record[key] = True
            with self.assertRaises(ValueError):
                review.validate_record(record)
        for field, value in [('run_attempt', 1), ('custom_head_sha', 'a'*40)]:
            record = copy.deepcopy(original)
            record['evidence'][field] = value
            with self.assertRaises(ValueError):
                review.validate_record(record)
        record = copy.deepcopy(original)
        del record['evidence']['targets']['windows-aarch64-sos']
        with self.assertRaises(ValueError):
            review.validate_record(record)
        record = copy.deepcopy(original)
        record['evidence']['targets']['linux-aarch64-standard']['runner'] = 'wrong-runner'
        with self.assertRaises(ValueError):
            review.validate_record(record)
        record = copy.deepcopy(original)
        record['evidence']['aggregates']['base']['artifact']['digest'] = 'sha256:' + '0'*64
        with self.assertRaises(ValueError):
            review.validate_record(record)


if __name__ == '__main__':
    unittest.main()
