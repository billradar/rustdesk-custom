"""Trusted BFP candidate inspection contracts; no remote calls or pilot runs."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import zipfile

from scripts.ci import bfp_candidate as c, workflow
from scripts.ci.planner import digest

ROOT, PARENT, HEAD, MERGE, SOURCE = [ch * 40 for ch in 'abcde']
REPOSITORY = dict(full_name=c.REPO, id=c.REPO_ID)
RUN, WORKFLOW = 7, 8
NOW = datetime(2026, 12, 15, 5, tzinfo=timezone.utc)


def edge(n, head, base, head_sha, base_sha, merge_sha=MERGE):
    return dict(number=n, state='open', draft=True, mergeable=True, merge_commit_sha=merge_sha,
                head=dict(repo=deepcopy(REPOSITORY), ref=head, sha=head_sha),
                base=dict(repo=deepcopy(REPOSITORY), ref=base, sha=base_sha))


def bundle(name, value):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        # Inventory and download independently rebuild the same artifact.
        entry = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
        z.writestr(entry, json.dumps(value), compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()


class Candidate(unittest.TestCase):
    def test_archive_bytes_survive_clock_change(self):
        with patch('time.time', return_value=1700000000):
            inventory = list(self.archives())
        with patch('time.time', return_value=1700000004):
            for index, _, expected in inventory:
                self.assertEqual(self.download(index), expected)

    def setUp(self):
        self.root = dict(name='main', protected=True, commit={'sha': ROOT})
        self.rows = [edge(1, 'stack/one', 'main', PARENT, ROOT), edge(2, 'stack/two', 'stack/one', HEAD, PARENT)]
        self.matrix = workflow.canonical_matrix()
        self.source = dict(version='1.5.5', patchset='v4', sha=SOURCE)
        self.validation = dict(native_source=self.source, full_required_targets=13, full_supplemental_targets=2)
        self.policy = dict(recipe_files=['recipe.txt'], schema='drf-policy-v1', reuse_scope='same-run-only',
                           cross_run_reuse=False, release_reuse=False, release_eligible=False)
        self.files = {'metadata/ci/validation-policy.json': json.dumps(self.validation).encode(),
                      'metadata/ci/dryrun-policy.json': json.dumps(self.policy).encode(),
                      'metadata/platform/matrix.json': json.dumps(self.matrix).encode(), 'recipe.txt': b'recipe\r\n'}
        self.recipe = digest({'recipe.txt': hashlib.sha256(b'recipe\n').hexdigest()})
        self.request = dict(pr=2, cif_run=RUN, head=HEAD, base=PARENT, merge=MERGE, source=SOURCE, recipe_digest=self.recipe)
        self.run = dict(id=RUN, run_number=12, run_attempt=1, workflow_id=WORKFLOW, path=c.CIF,
                        status='completed', conclusion='success', updated_at='2026-12-15T04:01:00Z',
                        event='pull_request', repository=REPOSITORY, head_repository=REPOSITORY,
                        head_branch='stack/two', head_sha=HEAD, pull_requests=[deepcopy(self.rows[1])])
        self.newer = []
        self.parent_set = [PARENT, HEAD]
        self.jobs = dict(total_count=1, jobs=[dict(name='CIF Required Gate', run_id=RUN, run_attempt=1,
                                                status='completed', conclusion='success')])
        root, _, stack = c.topology(self.request, self.get, lambda: self.rows, self.ancestor, self.parents)
        self.seed(stack)

    def seed(self, stack):
        self.plan = workflow.workflow_plan(self.matrix, None, event=self.run['event'], custom_sha=self.request['merge'],
                                           run_id=RUN, attempt=1, stack=stack, force=True)
        self.plan.update(native_source=self.source, policy_digest=digest(self.validation))
        del self.plan['plan_digest']
        self.plan['plan_digest'] = digest(self.plan)
        ids = sorted(r['id'] for r in self.plan['targets'])
        identity = dict(schema='drf-configured-identity-v1', mode='full', entry_kind='cif',
                        upstream_repository='rustdesk/rustdesk', custom_sha=self.request['merge'],
                        upstream_sha=SOURCE, upstream_version='1.5.5', patchset='v4',
                        cif_plan_digest=self.plan['plan_digest'], policy_digest=digest(self.policy),
                        recipe_digest=self.recipe, release_eligible=False,
                        targets={r['id']: r for r in self.plan['targets']})
        self.proof = dict(schema='drf-ci-evidence-v1', identity=identity, identity_digest=digest(identity),
                          run_id=RUN, run_attempt=1, result='PASS', target_ids=ids,
                          completions={i: dict(sha256='b'*64, run_attempt=1) for i in ids},
                          cross_run_reusable=False, production_reusable=False, release_eligible=False)
        self.gate = dict(schema='cif-gate-v1', level='L3', validation_mode='FULL', result='PASS',
                         run_id=RUN, run_attempt=1, custom_sha=self.request['merge'], stack=stack,
                         plan_digest=self.plan['plan_digest'], drf_evidence_digest=digest(self.proof),
                         target_ids=ids, release_eligible=False)
        self.overrides = {}

    def ancestor(self, left, right):
        return (left, right) in [(ROOT, PARENT), (PARENT, HEAD)]

    def parents(self, merge):
        self.assertEqual(merge, self.request['merge'])
        return list(self.parent_set)

    def file(self, commit, path):
        self.assertEqual(commit, self.request['merge'])
        return self.files[path]

    def archives(self):
        data = {
            'cif-plan': self.plan,
            'cif-gate': self.gate,
            'drf-ci-evidence': self.proof,
        }
        for i, (k,v) in enumerate(data.items(), start=10):
            name = f'{k}-{RUN}-attempt-1'
            blob = bundle(k + '.json', v)
            yield i, name, self.overrides.get(name, blob)

    def get(self, url):
        path = urlsplit(url).path
        query = parse_qs(urlsplit(url).query)
        if path == '/branches/main':
            return deepcopy(self.root)
        if path.startswith('/pulls/'):
            return deepcopy(next(r for r in self.rows if str(r['number']) == path.split('/')[-1]))
        if path == '/actions/workflows/ci.yml':
            return dict(id=WORKFLOW, path=c.CIF, state='active')
        if path == f'/actions/workflows/{WORKFLOW}/runs':
            self.assertEqual(query['branch'], [self.run['head_branch']])
            return {'workflow_runs': deepcopy([*self.newer, self.run])}
        if path == f'/actions/runs/{RUN}':
            return deepcopy(self.run)
        if path == f'/actions/runs/{RUN}/attempts/1/jobs':
            return deepcopy(self.jobs)
        if path == f'/actions/runs/{RUN}/artifacts':
            artifacts = [dict(name=name, id=i, expired=False, size_in_bytes=len(blob),
                              digest='sha256:' + hashlib.sha256(blob).hexdigest(),
                              workflow_run=dict(id=RUN, head_branch=self.run['head_branch'], head_sha=self.run['head_sha'],
                                                repository_id=c.REPO_ID, head_repository_id=c.REPO_ID))
                         for i, name, blob in self.archives() if query['name'] == [name]]
            return dict(total_count=len(artifacts), artifacts=artifacts)
        raise AssertionError(path)

    def download(self, index):
        return next(b for i, _, b in self.archives() if i == index)

    def resolve(self):
        return c.resolve(self.request, self.get, lambda: deepcopy(self.rows), self.download,
                         ancestor=self.ancestor, read_parents=self.parents, read_file=self.file, clock=lambda: NOW)

    def test_valid_tip_keeps_ci_only_boundaries(self):
        result = self.resolve()
        self.assertEqual((result['schema'], result['head'], result['cif_attempt']), ('bfp-pilot-candidate-v1', HEAD, 1))
        for key in ('execution_authorized', 'release_eligible', 'cross_run_reusable', 'production_reusable'):
            self.assertIs(result[key], False)
        self.assertEqual(result['drf_evidence_digest'], digest(self.proof))

    def test_protected_main_can_be_inspected_but_not_minted(self):
        self.request.update(pr=0, head=ROOT, base=ROOT, merge=ROOT)
        self.run.update(event='push', head_branch='main', head_sha=ROOT, pull_requests=[])
        self.seed(None)
        self.assertEqual(self.resolve()['branch'], 'main')
        self.root['protected'] = False
        with self.assertRaisesRegex(ValueError, 'protected main'):
            self.resolve()

    def test_deny_fork_non_tip_main_moved_wrong_merge_and_newer_run(self):
        with patch.dict(self.rows[1]['head']['repo'], id=77):
            with self.assertRaisesRegex(ValueError, 'forked'):
                self.resolve()
        with patch.dict(self.root['commit'], sha='f'*40):
            with self.assertRaisesRegex(ValueError, 'linear draft stack'):
                self.resolve()
        with patch.object(self, 'parent_set', [ROOT, HEAD]):
            with self.assertRaisesRegex(ValueError, 'linear draft stack'):
                self.resolve()
        with patch.dict(self.request, pr=1, head=PARENT, base=ROOT):
            with self.assertRaisesRegex(ValueError, 'linear draft stack'):
                self.resolve()
        self.newer.append(dict(self.run, id=RUN+1, run_number=13, status='queued'))
        with self.assertRaisesRegex(ValueError, 'newest exact'):
            self.resolve()

    def test_deny_changed_at_finish_and_stale_age(self):
        identities = deepcopy(self.rows)
        def moving_inventory():
            if moving_inventory.seen:
                moved = deepcopy(identities)
                moved[1]['head']['sha'] = '8'*40
                return moved
            moving_inventory.seen = True
            return identities
        moving_inventory.seen = False
        with self.assertRaisesRegex(ValueError, 'stale event'):
            c.resolve(self.request, self.get, moving_inventory, self.download, ancestor=self.ancestor,
                      read_parents=self.parents, read_file=self.file, clock=lambda: NOW)
        with patch.dict(self.run, updated_at='2026-12-01T00:00:00Z'):
            with self.assertRaisesRegex(ValueError, 'seven days'):
                self.resolve()

    def test_deny_missing_failed_gate_wrong_source_and_recipe(self):
        with patch.dict(self.gate, result='FAIL'):
            with self.assertRaisesRegex(ValueError, 'successful L3 CIF gate'):
                self.resolve()
        with patch.dict(self.jobs['jobs'][0], conclusion='skipped'):
            with self.assertRaisesRegex(ValueError, 'Required Gate did not pass'):
                self.resolve()
        with patch.dict(self.request, source='f'*40):
            with self.assertRaisesRegex(ValueError, 'exact L3 CIF plan'):
                self.resolve()
        with patch.dict(self.files, {'recipe.txt': b'drifted recipe'}):
            with self.assertRaisesRegex(ValueError, 'recipe digest'):
                self.resolve()

    def test_deny_wrong_archive_bytes_path_and_expanded_size(self):
        actual = self.download
        with patch.object(self, 'download', side_effect=lambda i: b'bad' if i == 12 else actual(i)):
            with self.assertRaisesRegex(ValueError, 'archive digest'):
                self.resolve()
        key = f'drf-ci-evidence-{RUN}-attempt-1'
        for name,value in (('../drf-ci-evidence.json', {}), ('drf-ci-evidence.json', 'x' * c.LIMIT)):
            with self.subTest(name=name):
                self.overrides[key] = bundle(name, value)
                with self.assertRaisesRegex(ValueError, 'unexpected DRF'):
                    self.resolve()

    def test_git_blob_read_does_not_execute_or_follow_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            def git(*args):
                return subprocess.check_output(['git', '-C', tmp, *args], stderr=subprocess.DEVNULL)
            git('init')
            (p / 'file').write_bytes(b'literal')
            (p / 'link').symlink_to('file')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'fixture')
            sha = git('rev-parse', 'HEAD').decode().strip()
            (p / 'file').write_bytes(b'worktree mismatch')
            with patch.object(c, 'git', side_effect=git):
                self.assertEqual(c.git_file(sha, 'file'), b'literal')
                for bad in ('link', '../file', '/file'):
                    with self.assertRaises(ValueError):
                        c.git_file(sha, bad)


if __name__ == '__main__':
    unittest.main()
