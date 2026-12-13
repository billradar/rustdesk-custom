"""Synthetic post-qualification contracts; no production artifact or release operation."""
import copy
import json
import os
from pathlib import Path
import unittest
import yaml
from scripts.ci import release_completion as completion, release_dryrun as drf
from scripts.ci.planner import ROOT
from scripts.ci.contracts import test_release_dryrun as fixtures


class ReleaseCompletionTests(unittest.TestCase):
    setUp=fixtures.ReleasePlanTests.setUp
    caller=fixtures.ReleasePlanTests.caller
    stable=fixtures.ReleasePlanTests.stable
    nightly=fixtures.ReleasePlanTests.nightly

    def batch(self, channel, separate=False):
        if channel=='stable':self.stable()
        else:self.nightly(separate=separate)
        plan=drf.make_plan(channel,self.path,self.event)
        report=dict(result='PASS',required_gate='PASS',errors=[],channel=channel,upstream_sha=plan['upstream_sha'],patchset=plan['patchset'],custom_repository_sha=plan['custom_sha'],build_run=str(plan['run_id']),targets={})
        root=self.path.parent/'batch';root.mkdir()
        if separate:report['wayland']=dict(result='PASS',publication_authorized=False,channel=channel,custom_sha=plan['custom_sha'],upstream_sha=plan['upstream_sha'],patchset=plan['patchset'],workflow_run=str(plan['run_id']),targets={})
        for row in plan['targets']:
            key=row['id'];v=row.get('source_variant',row['variant']);folder=root/key;folder.mkdir();(folder/'packages').mkdir()
            info=dict(platform='windows-'+row['arch'] if row['platform']=='windows' else row['platform'],architecture=row['arch'],variant=v,channel=channel,upstream_sha=plan['upstream_sha'],upstream_version=plan['upstream_version'],patchset=plan['patchset'],common_patch_hash=plan['patch_hashes']['common'],sos_patch_hash=plan['patch_hashes']['sos'] if v=='sos' else None,custom_repository_sha=plan['custom_sha'],build_run=str(plan['run_id']),configuration='PRODUCTION',configuration_validation='PASS',signed_status='TEST SIGNED / NOT PRODUCTION SIGNED' if row['platform']=='android' else 'NOT ENABLED')
            if row['platform']=='windows':info.update(password_configuration_validation='PASS',signed=False)
            else:info.update(package_validation='PASS',architecture_validation='PASS',credential_scan='PASS')
            if row.get('build_flavor'):info['build_flavor']=row['build_flavor']
            (folder/'build-info.json').write_text(json.dumps(info));(folder/'source-manifest.json').write_text('{}');(folder/'packages'/'fixture.bin').write_bytes(key.encode())
            (folder/'SHA256SUMS').write_text(''.join(completion.sha(p)+'  '+p.relative_to(folder).as_posix()+'\n' for p in sorted(folder.rglob('*')) if p.is_file()))
            if row.get('build_flavor'):report['wayland']['targets'][v+'-'+row['arch']]=dict(build_info_sha256=completion.sha(folder/'build-info.json'),packages={'fixture.bin':completion.sha(folder/'packages'/'fixture.bin')})
            else:report['targets'][key]=dict(result='PASS')
        self.aggregate_checksums=self.path.parent/'aggregate-checksums.txt'
        self.aggregate_checksums.write_text(''.join(completion.sha(f)+'  '+f.relative_to(root).as_posix()+'\n' for key in report['targets'] for f in sorted((root/key).rglob('*')) if f.is_file()))
        return plan,report,root

    def complete(self, plan, report, roots, *, attempt):
        return completion.complete(plan,report,roots,attempt=attempt,aggregate_checksums=self.aggregate_checksums)

    def test_acceptance(self):
        from scripts.ci.matrix_acceptance import check
        p, r, root = self.batch('nightly', True)
        receipt = self.complete(p, r, [root], attempt=1)
        env = dict(GITHUB_RUN_ID=p['run_id'], GITHUB_RUN_ATTEMPT=1,
                   GITHUB_SHA=p['custom_sha'], GITHUB_WORKFLOW_REF='.github/workflows/nightly.yml@refs/heads/main')
        self.assertEqual(check(receipt, env, 'nightly', True)['targets'], 19)
        with self.assertRaises(ValueError):
            check(receipt, env, 'nightly', False)

    def test_complete_stable(self):
        p,r,root=self.batch('stable');value=self.complete(p,r,[root],attempt=2)
        self.assertEqual(len(value['targets']),15);self.assertEqual(value['run_attempt'],2)
        self.assertEqual(value['result'],'PASS')
        for k in ('release_eligible','production_reusable','cross_run_reusable','toolchain_attested','producer_attempt_verified'):self.assertIs(value[k],False)
        self.assertNotIn('server_config_fingerprint',json.dumps(value))

    def test_complete_legacy_nightly(self):
        p,r,root=self.batch('nightly',True);self.assertEqual(len(self.complete(p,r,[root],attempt=1)['targets']),19)
        r['wayland']['targets'].pop(next(iter(r['wayland']['targets'])))
        with self.assertRaisesRegex(ValueError,'legacy qualification'):self.complete(p,r,[root],attempt=1)

    def test_missing_or_failed_target(self):
        p,r,root=self.batch('stable')
        for changes in ({'result':'PARTIAL'},{'required_gate':'FAIL'},{'build_run':'43'},{'targets':{}},{'custom_repository_sha':'b'*40}):
            with self.subTest(change=changes),self.assertRaises(ValueError):self.complete(p,dict(r,**changes),[root],attempt=1)
        next(root.rglob('build-info.json')).unlink()
        with self.assertRaisesRegex(ValueError,'missing planned'):self.complete(p,r,[root],attempt=1)

    def test_tampered_package_or_metadata(self):
        p,r,root=self.batch('nightly');file=next(root.rglob('fixture.bin'));raw=file.read_bytes();file.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'package checksum'):self.complete(p,r,[root],attempt=1)
        file.write_bytes(raw);info=next(root.rglob('build-info.json'));info.write_text(info.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'metadata checksum'):self.complete(p,r,[root],attempt=1)

    def test_replaced_package_and_checksum(self):
        p,r,root=self.batch('stable');folder=root/next(iter(r['targets']));file=folder/'packages'/'fixture.bin'
        file.write_bytes(b'replaced');checks=folder/'SHA256SUMS'
        checks.write_text(''.join(completion.sha(f)+'  '+f.relative_to(folder).as_posix()+'\n' for f in sorted(folder.rglob('*')) if f.is_file() and f!=checks))
        with self.assertRaisesRegex(ValueError,'aggregate checksum'):self.complete(p,r,[root],attempt=1)

    def test_no_duplicate_or_future_attempt(self):
        p,r,root=self.batch('stable')
        with self.assertRaisesRegex(ValueError,'duplicate'):self.complete(p,r,[root,root],attempt=1)
        with self.assertRaisesRegex(ValueError,'invalid attempt'):self.complete(p,r,[root],attempt=0)

    def test_workflows_metadata_only_after_existing_qualification(self):
        for channel,name in drf.CALLERS.items():
            steps=yaml.safe_load((ROOT/'.github/workflows'/name).read_text())['jobs']['aggregate']['steps']
            i=next(i for i,s in enumerate(steps) if 'scripts.ci.release_completion' in s.get('run',''))
            self.assertTrue(any('qualification.py aggregate' in s.get('run','') or 'nightly.py aggregate' in s.get('run','') for s in steps[:i]))
            self.assertEqual(steps[i]['if'],"inputs.release_mode == 'dry-run'")
            self.assertNotIn('secrets.',json.dumps(steps[i]));self.assertEqual(steps[i+1]['with']['path'],'.work/drf-release-completion.json')
            self.assertEqual(steps[i+1]['if'],steps[i]['if'])


if __name__=='__main__':unittest.main()
