"""Exercise a complete, offline same-run CD retry inventory."""
import hashlib
import io
import json
import os
import unittest
from unittest.mock import patch
import zipfile

from scripts.build import stable_dryrun_admission as admission
from scripts.ci import cd_recovery as cd
from scripts.validation.build_reliability import target_job


class Recovery(unittest.TestCase):
    def setUp(self):
        self.head = 'b'*40
        self.run = dict(id=42, head_branch='main', head_sha=self.head, run_attempt=1,
                        path='.github/workflows/tag.yml',display_title='Stable 1.5.5 / dry-run / wayland=false / android-signing=true')
        self.jobs, self.files, self.blobs = [], [], {}
        self.rows = cd.planned_targets('stable', False)
        sha = admission.SOURCE
        hashes = cd.patchsets.verify('v4')['hashes']
        lock = dict(channel='stable', upstream_sha=sha, version='1.5.5', patchset='v4',
                    common_patch_hash=hashes['common'], sos_patch_hash=hashes['sos'],
                    workflow_run='42', custom_repository_sha=self.head, wayland_included=False,
                    dry_run_admission=admission.marker_fields(dict(custom_sha=self.head,run_id=42)))
        raw = json.dumps(lock).encode()
        self.add('stable-build-lock-42-1','stable-lock.json',raw)
        plan = dict(schema='drf-release-plan-v1', result='PLAN_READY',channel='stable',
                    repository=cd.brf.REPO, custom_sha=self.head,run_id=42,run_attempt=1,
                    upstream_sha=sha, upstream_version='1.5.5', patchset='v4',patch_hashes=hashes,
                    targets=self.rows,separate_wayland=False,release_eligible=False,
                    resolved_identity_sha256=hashlib.sha256(raw).hexdigest())
        self.add('drf-release-plan-42-attempt-1','drf-release-plan.json',
                 json.dumps(dict(plan,plan_digest=cd.digest(plan))).encode())
        for tag in ('target-plan-android','target-plan-platforms','windows-helper','windows-arm64-bridge'):
            self.add(tag+'-42')
        for variant,kind in [('standard','common'),('sos','sos')]:
            self.add(f'prepared-{variant}-{sha}-{hashes[kind]}')
        for n,row in enumerate(self.rows,1):
            self.jobs.append(dict(name='windows-build / '+cd.leaf(row),run_id=42,run_attempt=1,id=n,
                                  status='completed',head_sha=self.head,conclusion='success' if n>1 else 'failure'))
            if n>1:
                self.add(cd.output(row,'stable','1.5.5',sha))
        self.latest=42

    def add(self,name,filename=None,data=b''):
        i=len(self.files)+1
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr(filename or 'unused',data)
        blob=buf.getvalue()
        self.blobs[f'/actions/artifacts/{i}/zip']=blob
        self.files.append(dict(id=i,name=name,size_in_bytes=len(blob),expired=False,
            digest='sha256:'+hashlib.sha256(blob).hexdigest(),expires_at='2099-01-01T00:00:00Z',
            workflow_run=self.run))

    def api(self,path):
        if 'workflows/' in path:return dict(workflow_runs=[dict(id=self.latest)])
        if 'git/ref/' in path:return dict(object=dict(sha=self.head))
        if '/jobs?' in path:return dict(total_count=len(self.jobs),jobs=self.jobs)
        if '/artifacts?' in path:return dict(total_count=len(self.files),artifacts=self.files)
        self.fail(path)

    def snapshot(self):
        with (patch.dict(os.environ,GITHUB_SHA=self.head),
              patch.object(cd.subprocess,'check_output',return_value=self.head),
              patch.object(cd.brf,'gh',side_effect=self.blobs.__getitem__)):
            return cd.audit(cd.brf.REPO,self.run,self.jobs,[1],self.api,target_job)

    def test_complete_and_superseded(self):
        self.assertEqual(len(self.snapshot()),64)
        self.latest=43
        with self.assertRaisesRegex(ValueError,'SUPERSEDED'): self.snapshot()

    def test_conflict_and_missing(self):
        self.add(cd.output(self.rows[0],'stable','1.5.5',admission.SOURCE))
        with self.assertRaisesRegex(ValueError,'COLLISION'): self.snapshot()
        self.files.pop()
        self.files.pop()
        with self.assertRaisesRegex(ValueError,'MISSING'): self.snapshot()

    def test_expiry_and_plan_digest(self):
        self.files[-1]['expired']=True
        with self.assertRaisesRegex(ValueError,'EXPIRED'): self.snapshot()
        self.files[-1]['expired']=False
        self.files[1]['digest']='sha256:'+'a'*64
        with self.assertRaisesRegex(ValueError,'BAD_RECEIPT'): self.snapshot()

    def test_missing_target(self):
        self.jobs.pop()
        with self.assertRaises(ValueError): self.snapshot()
