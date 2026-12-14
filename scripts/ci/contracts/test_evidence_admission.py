import copy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import unittest
import zipfile
import yaml
from scripts.ci import evidence_admission as e
from scripts.ci.planner import digest


class EvidenceAdmission(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,12,tzinfo=timezone.utc)
        self.run=dict(id=42,run_attempt=2,repository={'full_name':e.REPO},head_repository={'full_name':e.REPO},head_branch='main',head_sha='a'*40,path='.github/workflows/ci.yml',event='push',status='completed',conclusion='success',created_at='2026-12-11T01:00:00Z',updated_at='2026-12-11T03:00:00Z')
        self.ident=dict(schema='drf-configured-identity-v1',custom_sha='a'*40,upstream_sha='b'*40,release_eligible=False,purpose='ci-native',targets={'linux-x86_64-standard':{}})
        self.receipt=dict(schema='drf-ci-evidence-v1',result='PASS',run_id=42,run_attempt=2,release_eligible=False,cross_run_reusable=False,production_reusable=False,identity=self.ident,identity_digest=digest(self.ident),target_ids=list(self.ident['targets']),completions={'linux-x86_64-standard':{'sha256':'d'*64,'run_attempt':1}})

    def blob(self,name='drf-ci-evidence.json'):
        f=io.BytesIO()
        with zipfile.ZipFile(f,'w') as z:z.writestr(name,json.dumps(self.receipt))
        return f.getvalue()

    def artifact(self,blob):
        return dict(id=8,name='drf-ci-evidence-42-attempt-2',size_in_bytes=len(blob),expired=False,digest='sha256:'+hashlib.sha256(blob).hexdigest(),workflow_run={'id':42,'head_sha':'a'*40,'head_branch':'main'},created_at='2026-12-11T02:55:00Z',expires_at='2026-12-25T02:55:00Z')

    def check(self,run=None,artifact=None,blob=None,duplicate=False):
        blob=self.blob() if blob is None else blob
        artifact=self.artifact(blob) if artifact is None else artifact
        r=e.audit(self.run if run is None else run,[artifact]*(2 if duplicate else 1),lambda aid:blob,repo=e.REPO,run_id=42,now=self.now)
        self.assertFalse(r['reuse_authorized']);self.assertFalse(r['release_eligible']);self.assertEqual(r['skip_targets'],[])
        return r['result']

    def test_valid_observation_never_grants_reuse(self):
        self.assertEqual(self.check(),'OBSERVED_METADATA_ONLY')

    def test_untrusted_run(self):
        for changes in ({'head_branch':'development'},{'event':'pull_request'},{'head_repository':{'full_name':'other/repo'}},{'conclusion':'failure'},{'status':'in_progress'}):
            self.assertEqual(self.check(run=dict(self.run,**changes)),'NOT_ADMITTED')

    def test_missing_stale_and_duplicate_artifact(self):
        a=self.artifact(self.blob())
        for changes in ({'name':'drf-ci-evidence-42-attempt-1'},{'expired':True},{'expires_at':'2026-12-11T23:00:00Z'},{'digest':None},{'workflow_run':{'id':43,'head_sha':'a'*40,'head_branch':'main'}}):
            self.assertEqual(self.check(artifact=dict(a,**changes)),'NOT_ADMITTED')
        self.assertEqual(self.check(duplicate=True),'NOT_ADMITTED')

    def test_archive_tamper_or_unexpected_name(self):
        self.assertEqual(self.check(artifact=self.artifact(self.blob()),blob=self.blob()+b'changed'),'NOT_ADMITTED')
        self.assertEqual(self.check(blob=self.blob('../drf-ci-evidence.json')),'NOT_ADMITTED')

    def test_receipt_authority_or_identity_tampering(self):
        original=copy.deepcopy(self.receipt)
        for changes in ({'cross_run_reusable':True},{'run_attempt':1},{'identity_digest':'c'*64},{'completions':{}}):
            self.receipt=dict(original,**changes)
            self.assertEqual(self.check(),'NOT_ADMITTED')

    def test_ordinary_release_receipt_stays_observation_only(self):
        self.run.update(path='.github/workflows/tag.yml',event='workflow_dispatch')
        self.receipt=dict(schema='drf-release-completion-v1',result='PASS',purpose='ordinary-cd-dry-run-completion',repository=e.REPO,channel='stable',custom_sha='a'*40,upstream_sha='b'*40,run_id=42,run_attempt=2,release_eligible=False,cross_run_reusable=False,production_reusable=False,toolchain_attested=False,producer_attempt_verified=False,targets=[dict(target_id='linux-x86_64-standard',build_info_sha256='c'*64,source_manifest_sha256='d'*64,packages=[dict(sha256='e'*64,size=123)])])
        self.receipt['completion_digest']=digest(self.receipt)
        blob=self.blob('drf-release-completion.json')
        a=dict(self.artifact(blob),name='drf-release-completion-42-attempt-2')
        self.assertEqual(self.check(artifact=a,blob=blob),'OBSERVED_METADATA_ONLY')
        self.receipt['channel']='nightly'
        self.receipt['completion_digest']=digest({k:v for k,v in self.receipt.items() if k!='completion_digest'})
        blob=self.blob('drf-release-completion.json')
        self.assertEqual(self.check(artifact=dict(self.artifact(blob),name=a['name']),blob=blob),'NOT_ADMITTED')

    def test_workflow_read_only_and_trusted_checkout(self):
        w=yaml.safe_load(Path('.github/workflows/build-reliability.yml').read_text())
        j=w['jobs']['drf-observe']
        self.assertEqual(j['permissions'],{'contents':'read','actions':'read'})
        self.assertEqual(j['steps'][0]['with'],{'ref':'main','persist-credentials':False})
        self.assertNotIn("workflow_run.name != 'Unified Dry-run (native CI only)'",w['jobs']['observe']['if'])
