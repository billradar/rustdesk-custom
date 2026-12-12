#!/usr/bin/env python3
import copy, contextlib, io, json, os, sys, tarfile, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import scripts.build.build_adapter as build_adapter
import scripts.source.prepared_source as prepared_source
import scripts.release.channel as channel
import scripts.release.qualification as qualification
from scripts.release.naming import native_package_name, windows_installer_name
ROOT = Path(__file__).resolve().parents[2]
CURRENT_V3 = "v3." + str(json.loads((ROOT / "patchsets/v3/patchset.json").read_text())["revision"])
import yaml

class RealPatchsetRevisionContract(unittest.TestCase):
    def test_reviewed_manifest_controls_current_custom_revision(self):
        self.assertEqual(channel.next_patch_revision('1.5.3','v3'),'v3.' + str(channel.current('v3')['revision']))
        with self.assertRaisesRegex(ValueError, 'Stable'):
            channel.next_patch_revision('1.5.2','v2')
        with self.assertRaisesRegex(ValueError, 'Retired'):
            channel.next_patch_revision('1.4.9','v1')
        with self.assertRaises(ValueError):
            channel.next_patch_revision('1.5.1','v999999')


class StablePatchsetNotesContract(unittest.TestCase):
    def test_stable_draft_contains_reviewed_notes(self):
        from scripts.release.content import notes as patchset_notes
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            destination=Path(directory)
            asset=destination/'client.apk'
            asset.write_bytes(b'validated test asset')
            info=dict(channel='stable',upstream_tag='v1.5.3',
                      upstream_version='1.5.3',upstream_sha='95cca3f661f635b3cc85c04935fe8d96d8f432ef',
                      patchset='v3',patch_revision=CURRENT_V3,
                      common_patch_hash=channel.patch_hash('common','v3'),
                      custom_repository_sha='b'*40,
                      upstream_changelog='# Official upstream notes')
            sos=dict(info,variant='sos',sos_patch_hash=channel.patch_hash('sos','v3'))
            captured=[]
            def fake_api(path,missing=False):
                if '/releases/tags/' in path or '/git/ref/tags/' in path:
                    return None
                if path.endswith('releases?per_page=100'):
                    return []
                if path.endswith('/releases/7/assets'):
                    return [dict(name=asset.name,size=asset.stat().st_size,state='uploaded')]
                raise AssertionError(path)
            def fake_request(method,path,payload):
                captured.append((method,payload))
                return {'id':7,'draft':True,'prerelease':False,'tag_name':payload['tag_name']}
            with patch.dict(os.environ, {'GITHUB_REPOSITORY':channel.REPOSITORY,
                                         'REQUIRE_ANDROID_PRODUCTION_SIGNING':'false'}), \
                 patch.object(channel,'collect',return_value=({'standard':info,'sos':sos},{})), \
                 patch.object(channel,'validate_prepared'), \
                 patch.object(channel,'assets',return_value=(None,destination)), \
                 patch.object(channel,'wayland_identity',return_value=(False,'')), \
                 patch.object(channel,'api',side_effect=fake_api), \
                 patch.object(channel,'request',side_effect=fake_request), \
                 patch.object(channel,'gh'), \
                 patch('scripts.release.stable_tag.ensure'), \
                 patch('scripts.release.attestation.attach'), \
                 patch('scripts.release.content.policy_digest',side_effect=AssertionError('Policy hash must not allocate notes')):
                channel.draft(destination)
            body=captured[0][1]['body']
            self.assertTrue(body.startswith('# Official upstream notes'))
            self.assertIn('## Patchset ' + CURRENT_V3,body)
            self.assertIn('Current included customizations',body)
            self.assertNotIn('Known limitations:',body)
            self.assertNotIn('Patchset Version:',body)
            self.assertIn(patchset_notes('v3'),body)
            self.assertNotIn('<!-- rustdesk-custom-release-metadata',body)
            self.assertEqual(body,captured[-1][1]['body'])
            self.assertEqual(captured[-1][1]['tag_name'],'v1.5.3-custom.' + CURRENT_V3)
            self.assertEqual(captured[-1][1]['target_commitish'],'b'*40)
            self.assertIs(captured[-1][1]['draft'],True)
            self.assertIs(captured[-1][1]['prerelease'],False)


class BuildInterfaceTests(unittest.TestCase):
    def test_unreviewed_build_definition_blocks(self):
        unknown={'signature':'0'*64}
        with patch.object(build_adapter,'inspect',return_value=(unknown,{})),self.assertRaisesRegex(ValueError,'BUILD_COMPATIBILITY=FAIL'):
            build_adapter.check(Path('.'))
    def test_known_profile_is_accepted_without_version_inference(self):
        approved=json.loads((ROOT/'metadata/build/adapter-profiles.json').read_text())['profiles'][0]
        profile={'signature':approved['signature'],'upstream_version':'9.8.7'}
        with patch.object(build_adapter,'inspect',return_value=(profile,{})):
            self.assertEqual(build_adapter.check(Path('.'))['upstream_version'],'9.8.7')

class SourceBoundaryTests(unittest.TestCase):
    def test_checksum_failure_happens_before_extraction(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);bundle=root/'bundle';bundle.mkdir();(bundle/'source.tar.gz').write_bytes(b'wrong');(bundle/'SHA256SUMS').write_text('0'*64+'  source.tar.gz\n')
            with self.assertRaisesRegex(ValueError,'checksum'):prepared_source.unpack(bundle,root/'output','standard','a'*40,'v999999')
            self.assertFalse((root/'output').exists())
    def test_path_traversal_is_blocked(self):
        import hashlib
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);bundle=root/'bundle';bundle.mkdir();archive=bundle/'source.tar.gz'
            with tarfile.open(archive,'w:gz') as tar:
                item=tarfile.TarInfo('source/../../escape');item.size=3;tar.addfile(item,io.BytesIO(b'bad'))
            (bundle/'SHA256SUMS').write_text(hashlib.sha256(archive.read_bytes()).hexdigest()+'  source.tar.gz\n')
            with self.assertRaisesRegex(ValueError,'Unsafe archive'):prepared_source.unpack(bundle,root/'output','standard','a'*40,'v1')
            self.assertFalse((root/'escape').exists())
    def test_changed_source_inventory_blocks(self):
        m=dict(variant='standard',upstream_sha='a'*40,patchset='v999999',custom_repository_sha='b'*40,
               prepare_workflow_run='3',upstream_repository='rustdesk/rustdesk',common_patch_hash='c'*64,sos_patch_hash=None,files={'main.rs':'unchanged'})
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);(root/'source-manifest.json').write_text(json.dumps(m));(root/'main.rs').write_text('modified')
            with patch.object(prepared_source,'git',return_value='a'*40),patch.object(prepared_source,'patch_hash',return_value='c'*64),self.assertRaisesRegex(ValueError,'inventory'):
                prepared_source.verify_tree(root,'standard','a'*40,'v999999','b'*40,3)

class ChannelPolicyTests(unittest.TestCase):
    def setUp(self):
        # Synthetic patchsets in these contracts are stand-ins for the
        # reviewed content manifest; production uses current() validation.
        self._reader=patch('scripts.release.attestation.read_release',side_effect=self.read_verified)
        self._reader.start();self.addCleanup(self._reader.stop)
        self._commit=patch('scripts.release.stable_tag.commit_of',side_effect=lambda repo,ref:ref.get('target_commitish','b'*40))
        self._commit.start();self.addCleanup(self._commit.stop)
        self._selection=patch.object(channel, 'require_selection', return_value={})
        self._selection.start();self.addCleanup(self._selection.stop)
        self._content=patch.object(channel, 'current', side_effect=lambda name: {
            'id':name, 'revision': 2 if name=='v1' else 8 if name=='v2' else 1})
        self._content.start();self.addCleanup(self._content.stop)
        self._env=patch.dict(os.environ,GITHUB_SHA='b'*40,INCLUDE_WAYLAND='false');self._env.start()
        self._verify=patch.object(channel,'verify',return_value=True);self._verify.start()
        self._hash=patch.object(channel,'patch_hash',return_value='c'*64);self._hash.start()
        self._assets=patch.object(channel,'verify_release_asset_attestation',return_value=True);self._assets.start()
        self.addCleanup(self._verify.stop);self.addCleanup(self._hash.stop);self.addCleanup(self._assets.stop);self.addCleanup(self._env.stop)
    def discovery(self, patchset='v999999'):
        return dict(channel='stable',version='1.4.9',upstream_tag='1.4.9',upstream_ref='1.4.9',upstream_sha='a'*40,patchset=patchset)

    def read_verified(self, release, channel_name, expected_identity=None, tag=None):
        value=release.get('_verified')
        if not value:raise ValueError('No attested JSON manifest; body has no authority')
        for key,wanted in (expected_identity or {}).items():
            if value.get(key)!=wanted:raise ValueError('Attested JSON identity mismatch: '+key)
        if any(not a.get('digest') for a in release['assets']):raise ValueError('Incomplete asset digest')
        return value

    def draft_fixture(self, patchset='v999999', revision='1'):
        tag=f'v1.4.9-custom.{patchset}.{revision}'
        included,policy=channel.wayland_identity()
        value=dict(upstream_version='1.4.9',upstream_tag='1.4.9',upstream_sha='a'*40,
                   custom_repository_sha='b'*40,patchset=patchset,patch_revision=f'{patchset}.{revision}',
                   patchset_version=f'{patchset}.{revision}',common_patch_hash='c'*64,sos_patch_hash='c'*64,
                   wayland_included=included,wayland_policy_sha256=policy,android_signing_enabled=False,
                   build_identity=channel.build_identity('a'*40,patchset,'c'*64,'c'*64,None,included,policy))
        return dict(id=7,name=tag,tag_name='untagged-123',draft=True,prerelease=False,
                    target_commitish='b'*40,body='Human notes only',_verified=value,
                    assets=[dict(name='update-manifest.json',digest='sha256:'+'a'*64)])

    def test_existing_release_cannot_gain_wayland_without_new_identity(self):
        old=self.draft_fixture()
        with patch.dict(os.environ,INCLUDE_WAYLAND='true'),patch.object(channel,'api',return_value=old):
            with self.assertRaisesRegex(ValueError,'identity mismatch'):
                channel.release_preflight(self.discovery())

    def test_missing_attested_json_cannot_be_replaced_by_body_markers(self):
        old=self.draft_fixture();old.pop('_verified');old['body']='automation_state=complete\nwayland_included=true'
        with patch.object(channel,'api',return_value=old),self.assertRaisesRegex(ValueError,'body has no authority'):
            channel.release_preflight(self.discovery())

    def test_discovery_only_does_not_query_drafts_or_resolve_sha_again(self):
        with patch.object(channel,'choose_stable',return_value={'version':'1.4.9','upstream_tag':'1.4.9','upstream_sha':'a'*40}),patch.object(channel,'api') as api,patch.object(channel,'outputs') as out:
            channel.resolve('stable',discovery_only=True)
            api.assert_not_called();self.assertNotIn('build_needed',out.call_args.args[0])

    def test_custom_revision_is_manifest_content_version_not_release_count(self):
        rows=[{'name':'v1.4.9-custom.v1.1'}, {'name':'v1.4.9-custom.v1.2'},
              {'name':'v1.4.9-custom.v2.1'}]
        with patch.object(channel,'release_rows',return_value=rows) as releases:
            self.assertEqual(channel.next_patch_revision('1.4.9','v1'),'v1.2')
            self.assertEqual(channel.next_patch_revision('1.5.0','v2'),'v2.8')
            self.assertEqual(channel.next_patch_revision('1.4.9','v3'),'v3.1')
        releases.assert_not_called()


    def test_dry_run_preflight_never_queries_releases_or_claims_a_draft(self):
        data=self.discovery('v1')
        with patch.object(channel,'api',side_effect=AssertionError('Release queried')) as lookup, \
             patch.object(channel,'matching_drafts',side_effect=AssertionError('Draft queried')) as drafts:
            result=channel.release_preflight(data, dry_run=True)
        lookup.assert_not_called()
        drafts.assert_not_called()
        self.assertTrue(result['build_needed'])
        self.assertFalse(result['draft_needed'])
        self.assertFalse(result['publish_existing'])
        self.assertEqual(result['patch_revision'],'v1.2')
        self.assertEqual(result['rebuild_reason'],'DRY_RUN_VALIDATION_ONLY')
        with self.assertRaisesRegex(ValueError,'Locked Patchset content revision drift'):
            channel.release_preflight(dict(self.discovery('v1'),patch_revision='v1.1'),dry_run=True)

    def test_same_build_identity_reuses_existing_patch_revision(self):
        existing=self.draft_fixture('v1','2')
        with patch.object(channel,'release_rows',return_value=[existing]),patch.object(channel,'api',return_value=existing):
            data=channel.release_preflight(self.discovery('v1'))
            self.assertFalse(data['build_needed'])
            self.assertFalse(data['draft_needed'])
            self.assertEqual(data['patch_revision'],'v1.2')
            self.assertEqual(data['release_tag'],'v1.4.9-custom.v1.2')

    def test_legacy_same_shaped_tag_is_never_reinterpreted(self):
        old=self.draft_fixture();old.pop('_verified')
        with patch.object(channel,'api',return_value=old),self.assertRaises(ValueError):
            channel.release_preflight(self.discovery())

    def test_same_tag_different_content_is_immutable_collision(self):
        old=self.draft_fixture();old['_verified']['common_patch_hash']='d'*64
        with patch.object(channel,'api',return_value=old),self.assertRaisesRegex(ValueError,'identity mismatch'):
            channel.release_preflight(self.discovery())

    def test_preflight_rejects_stale_locked_content_revision(self):
        data=self.discovery('v2')
        data['patch_revision']='v2.7'
        with self.assertRaisesRegex(ValueError,'Locked Patchset content revision drift'):
            channel.release_preflight(data)

    def test_body_cannot_override_attested_identity(self):
        old=self.draft_fixture();old['body']='upstream_sha='+'d'*40+'\nautomation_state=incomplete'
        with patch.object(channel,'api',return_value=old):
            self.assertFalse(channel.release_preflight(self.discovery())['build_needed'])

    def test_reused_draft_keeps_recorded_custom_commit_provenance(self):
        existing=self.draft_fixture('v1','2')
        existing['_verified']['custom_repository_sha']='c'*40
        existing['target_commitish']='c'*40
        with patch.object(channel,'release_rows',return_value=[existing]),patch.object(channel,'api',return_value=existing):
            data=channel.release_preflight(self.discovery('v1'))
        self.assertEqual(data['custom_repository_sha'], 'c' * 40)

    def test_matching_draft_requires_exact_remote_asset_digests(self):
        existing=self.draft_fixture('v1','2')
        existing['assets'][0]['digest']=''
        with patch.object(channel,'release_rows',return_value=[existing]),patch.object(channel,'api',return_value=existing):
            with self.assertRaisesRegex(ValueError,'Incomplete asset digest'):
                channel.release_preflight(self.discovery('v1'))

    def test_published_same_identity_is_idempotently_skipped(self):
        existing=self.draft_fixture('v1','2')
        existing.update(draft=False)
        existing['body']=existing['body'].replace('Automation-State: complete','automation_state=published')
        with patch.object(channel,'release_rows',return_value=[existing]),patch.object(channel,'api',return_value=existing):
            data=channel.release_preflight(self.discovery('v1'))
            self.assertFalse(data['build_needed'])
            self.assertFalse(data['draft_needed'])
            self.assertFalse(data['publish_existing'])

    def test_attestation_wrapper_binds_tag_and_delegates_to_strict_verifier(self):
        self._assets.stop()
        try:
            with patch('scripts.release.attestation.verify_remote',return_value=True) as verify:
                self.assertTrue(channel.verify_release_asset_attestation('v1.4.9-custom.v1.1',[]))
                verify.assert_called_once_with('v1.4.9-custom.v1.1',[],None)
            with patch('scripts.release.attestation.verify_remote') as verify:
                with self.assertRaises(ValueError):channel.verify_release_asset_attestation('bad/tag',[])
                verify.assert_not_called()
        finally:self._assets.start()

    def test_untagged_draft_verifies_manifest_by_exact_id_and_build_proof_via_api(self):
        from scripts.release import attestation as a
        import hashlib
        self._assets.stop();self._reader.stop()
        try:
            with tempfile.TemporaryDirectory() as td:
                root=Path(td);existing=self.draft_fixture('v1','2');entries=[]
                for variant in ('standard','sos'):
                    for extension in ('exe','msi'):
                        p=root/windows_installer_name('1.4.9',variant,extension);p.write_bytes(b'package')
                        entries.append(a.entry(p,dict(platform='windows-x86_64',architecture='x86_64',variant=variant)))
                info=dict(upstream_version='1.4.9',upstream_sha='a'*40,custom_repository_sha='b'*40,patchset='v1',patch_revision='v1.2',common_patch_hash='c'*64,sos_patch_hash='c'*64)
                with patch.dict(os.environ,GITHUB_REPOSITORY=a.REPOSITORY,GITHUB_RUN_ID='9'):
                    a.write(root,'stable',entries,info,{'result':'PASS'})
                files=sorted(root.iterdir());content={700+i:p.read_bytes() for i,p in enumerate(files)}
                existing['assets']=[dict(id=700+i,name=p.name,state='uploaded',size=p.stat().st_size,digest='sha256:'+hashlib.sha256(p.read_bytes()).hexdigest()) for i,p in enumerate(files)]
                lines=existing['body'].splitlines()
                existing['body']='\n'.join('Asset Inventory: '+json.dumps([p.name for p in files]) if line.startswith('Asset Inventory: ') else line for line in lines)
                def api(path,missing=False):
                    if '/releases/tags/' in path:return None
                    if '/releases?per_page=' in path:return [existing]
                    if '/git/ref/tags/' in path:return {'target_commitish':'b'*40}
                    self.fail('Unexpected API '+path)
                def download(args,**kwargs):
                    self.assertEqual(args[:2],['gh','api'])
                    self.assertTrue(args[2].startswith('repos/'+a.REPOSITORY+'/releases/assets/'))
                    kwargs['stdout'].write(content[int(args[2].rsplit('/',1)[1])])
                with patch.object(channel,'release_rows',return_value=[existing]),patch.object(channel,'api',side_effect=api),patch.object(a.subprocess,'run',side_effect=download) as command,patch.object(a,'verify_signature') as signature:
                    result=channel.release_preflight(self.discovery('v1'))
                self.assertEqual(command.call_count,1);signature.assert_called_once()
                self.assertEqual(existing['tag_name'],'untagged-123')
                self.assertFalse(result['build_needed']);self.assertTrue(result['publish_existing'])
        finally:self._assets.start();self._reader.start()

    def test_legacy_checksum_only_release_cannot_be_reused(self):
        existing=self.draft_fixture('v1','2')
        existing['body']=existing['body'].replace('update-manifest.json','SHA256SUMS').replace(', "release-attestation.json"','')
        existing.pop('_verified')
        existing['assets']=[dict(a,name='SHA256SUMS') if a['name']=='update-manifest.json' else a for a in existing['assets'] if a['name']!='release-attestation.json']
        with patch.object(channel,'release_rows',return_value=[existing]),patch.object(channel,'api',return_value=existing):
            with self.assertRaises(ValueError):channel.release_preflight(self.discovery('v1'))


    def test_custom_commit_does_not_change_identity_but_wayland_does(self):
        base=self.discovery('v1')
        with patch.object(channel,'release_rows',return_value=[]),patch.object(channel,'api',return_value=None):
            first=channel.release_preflight(base)
        with patch.dict(os.environ,GITHUB_SHA='d'*40),patch.object(channel,'release_rows',return_value=[]),patch.object(channel,'api',return_value=None):
            changed_commit=channel.release_preflight(self.discovery('v1'))
        with patch.dict(os.environ,INCLUDE_WAYLAND='true'),patch.object(channel,'release_rows',return_value=[]),patch.object(channel,'api',return_value=None):
            changed_wayland=channel.release_preflight(self.discovery('v1'))
        self.assertEqual(first['build_identity'],changed_commit['build_identity'])
        self.assertNotEqual(first['build_identity'],changed_wayland['build_identity'])

    def test_signing_toggle_changes_stable_build_identity(self):
        args=('a'*40,'v1','c'*64,'d'*64,'b'*40,False)
        self.assertNotEqual(channel.build_identity(*args,android_signing_enabled=False),
                            channel.build_identity(*args,android_signing_enabled=True))

    def test_switching_patchset_allocates_its_own_counter(self):
        existing_v1=self.draft_fixture('v1','2')
        rows=[existing_v1]
        with patch.object(channel,'release_rows',return_value=rows),patch.object(channel,'api',return_value=None):
            data=channel.release_preflight(self.discovery('v2'))
            self.assertTrue(data['build_needed'])
            self.assertTrue(data['draft_needed'])
            self.assertEqual(data['patch_revision'],'v2.8')
            self.assertEqual(data['release_tag'],'v1.4.9-custom.v2.8')

    def test_missing_body_completion_marker_does_not_block_verified_json(self):
        old=self.draft_fixture();old['body']=''
        with patch.object(channel,'api',return_value=old):
            self.assertTrue(channel.release_preflight(self.discovery())['publish_existing'])

    def test_incomplete_or_mismatched_draft_blocks_before_build(self):
        old=self.draft_fixture();old['_verified']['build_identity']='0'*64
        with patch.object(channel,'api',return_value=old),self.assertRaises(ValueError):
            channel.release_preflight(self.discovery())

    def test_release_preflight_workflow_permissions_and_gate(self):
        jobs=yaml.safe_load((ROOT/'.github/workflows/tag.yml').read_text())['jobs']
        self.assertNotIn('queue', jobs['android-sign'].get('concurrency', {}))
        self.assertEqual({n for n,j in jobs.items() if j.get('permissions',{}).get('contents')=='write'},{'draft-preflight','draft'})
        self.assertNotIn('qualification',jobs)
        self.assertNotIn('stable-ci-qualification',jobs)
        self.assertEqual(jobs['draft-preflight']['needs'],'resolve')
        self.assertIn('wayland_included',jobs['draft-preflight']['outputs'])
        self.assertNotIn('publish-existing',jobs)
        self.assertNotIn('release',jobs)
        self.assertEqual(yaml.safe_load((ROOT/'.github/workflows/tag.yml').read_text())['concurrency'], {'group':'rustdesk-custom-global-v1','queue':'max','cancel-in-progress':False})
        self.assertEqual(set(jobs['prepare']['needs']),{'resolve','draft-preflight','release-execution'})
        self.assertIn('needs.aggregate.outputs.draft_needed',jobs['draft']['if'])
        self.assertEqual(jobs['windows-build']['uses'],'./.github/workflows/build-stable-windows.yml')
        self.assertEqual(jobs['platforms-build']['uses'],'./.github/workflows/build-stable-platforms.yml')
        self.assertEqual(jobs['android-build']['uses'],'./.github/workflows/build-stable-android.yml')
        for name in ('windows-build','platforms-build','android-build'):
            self.assertNotIn('windows_only',jobs[name].get('with',{}))
            self.assertNotIn('other_platforms_only',jobs[name].get('with',{}))
            self.assertNotIn('android_only',jobs[name].get('with',{}))
        self.assertEqual(jobs['draft']['needs'],'aggregate')
        self.assertEqual(jobs['aggregate']['needs'],['resolve','draft-preflight','windows-build','platforms-build','android-build','android-sign'])
        self.assertIn('--discovery-only',next(s for s in jobs['resolve']['steps'] if s.get('id')=='resolve')['run'])
        for name in ('windows-build','platforms-build','android-build','android-sign','aggregate','draft'):
            self.assertNotIn('qualification',str(jobs[name].get('needs',[])))

    def test_windows_validation_receives_preflight_patch_revision(self):
        workflow=yaml.safe_load((ROOT/'.github/workflows/build-stable-windows.yml').read_text())
        validate_env=workflow['jobs']['validate']['env']
        self.assertEqual(validate_env['PATCH_REVISION'], '${{ inputs.revision }}')

    def test_stable_concurrency_and_ci_contract(self):
        tag=yaml.safe_load((ROOT/'.github/workflows/tag.yml').read_text())
        self.assertEqual(tag['concurrency'], {'group':'rustdesk-custom-global-v1','queue':'max','cancel-in-progress':False})
        inputs=tag['on']
        self.assertEqual(set(inputs['workflow_dispatch']['inputs']), {'upstream_ref', 'release_mode', 'force_retry', 'formal_source_sha'})
        formal = inputs['workflow_dispatch']['inputs']['formal_source_sha']
        self.assertEqual(formal['type'], 'string')
        self.assertEqual(formal['default'], '')
        # A nonempty formal input must never enter the ordinary release graph.
        for name in ('resolve', 'android-sign', 'aggregate', 'draft'):
            self.assertIn("inputs.formal_source_sha == ''", tag['jobs'][name]['if'])
        self.assertEqual(tag['jobs']['formal-dry-run']['needs'], 'formal-gate')
        self.assertNotIn('secrets', tag['jobs']['formal-dry-run'])
        self.assertEqual(inputs['workflow_dispatch']['inputs']['force_retry']['type'], 'boolean')
        self.assertIs(inputs['workflow_dispatch']['inputs']['force_retry']['default'], False)
        self.assertNotIn('inputs.include_wayland',tag['concurrency']['group'])
        self.assertFalse(tag['concurrency']['cancel-in-progress'])
        ci=yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text())
        concurrency=ci['concurrency']
        self.assertEqual(concurrency, tag['concurrency'])
        self.assertIn("inputs.automation_source == 'upstream-stable-router'",ci['run-name'])
        self.assertIn('CIF exact-upstream compatibility',ci['run-name'])
        self.assertIn('CIF branch {0}',ci['run-name'])
        control=yaml.safe_load((ROOT/'.github/workflows/cgs-control.yml').read_text())
        self.assertNotEqual(control['concurrency']['group'],concurrency['group'])
        self.assertIn('workflow_dispatch',ci['on'])
        self.assertIn('automation_source',ci['on']['workflow_dispatch']['inputs'])
        self.assertNotIn('qualification_mode',ci['on']['workflow_dispatch']['inputs'])
        self.assertNotIn('stable_owner_run_id',ci['on']['workflow_dispatch']['inputs'])
        self.assertNotIn('stable_custom_sha',ci['on']['workflow_dispatch']['inputs'])
        self.assertNotIn('stable_upstream_sha',ci['on']['workflow_dispatch']['inputs'])
        qual=ci['jobs']['qualification']
        steps='\n'.join(st.get('name','')+'\n'+st.get('run','') for st in qual['steps'] if isinstance(st,dict))
        self.assertIn('Create exact CI qualification record',steps)
        self.assertNotIn('Validate Stable qualification ownership and source',steps)
    def test_ci_cd_isolation_contract(self):
        ci=yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text())
        stable=yaml.safe_load((ROOT/'.github/workflows/upstream-stable.yml').read_text())
        tag=(ROOT/'.github/workflows/tag.yml').read_text()
        ci_text=(ROOT/'.github/workflows/ci.yml').read_text()
        self.assertNotIn('promote_stable',ci['on']['workflow_dispatch']['inputs'])
        self.assertNotIn('gh workflow run tag.yml',ci_text)
        stable_run=stable['jobs']['route']['steps'][-1].get('run','')
        self.assertEqual(stable_run,'python3 -m scripts.release.stable_router')
        router=(ROOT/'scripts/release/stable_router.py').read_text()
        self.assertNotIn('ci-qualification-',router)
        self.assertNotIn('workflow run ci.yml',router)
        self.assertIn("'gh', 'workflow', 'run', WORKFLOW",router)
        self.assertIn("'release_mode=draft'",router)
        self.assertNotIn("'include_wayland=true'",router)
        self.assertIn('release_preflight(data)',router)
        self.assertNotIn("row.get('head_sha') == custom_sha",router)
        self.assertNotIn('latest_completed_version()',router)
        self.assertNotIn("version_tuple(data['version']) <= version_tuple(completed_version)",router)
        self.assertIn("lite_identity(data['upstream_sha']",router)
        self.assertIn('wayland=false',tag)
        self.assertNotIn('compat-check.yml',tag)
        self.assertNotIn('verify_source.py',tag)
        # Verify the actual SHA handoff, not merely the human-facing step name.
        tag_workflow=yaml.safe_load(tag)
        selection=next(s for s in tag_workflow['jobs']['resolve']['steps'] if s.get('id')=='patchset')
        self.assertEqual(selection['env']['UPSTREAM_VERSION'], '${{ steps.resolve.outputs.version }}')
        self.assertEqual(selection['env']['UPSTREAM_SHA'], '${{ steps.resolve.outputs.upstream_sha }}')
        self.assertEqual(selection['run'], 'python3 scripts/upstream/patchsets.py --version "$UPSTREAM_VERSION" --channel stable "$UPSTREAM_SHA"')
        self.assertNotIn('--exact',tag)
        self.assertNotIn('ci-qualification',tag)
        self.assertTrue((ROOT/'.github/workflows/nightly.yml').exists())
        self.assertTrue((ROOT/'.github/workflows/upstream-nightly.yml').exists())

    def test_qualification_identity_and_lookup_semantics(self):
        common='c'*64; sos='d'*64
        def record(custom='a'*40, upstream='b'*40, ref='v2', patchset='v2', common_hash=common, sos_hash=sos, mode='manual'):
            return {
                'schema':'ci-qualification-v1','qualified':True,'workflow_run_id':101,
                'event':'workflow_dispatch','custom_repository_sha':custom,
                'upstream_repository':'rustdesk/rustdesk','upstream_sha':upstream,
                'upstream_ref':ref,'patchset':patchset,
                'common_patch_hash':common_hash,'sos_patch_hash':sos_hash,
                'qualification_mode':mode
            }
        with patch.object(qualification,'patch_hash',side_effect=lambda folder,name: common if folder=='common' else sos), \
             patch.object(qualification,'_workflow_dispatch_success_runs',return_value=[{'id':101,'head_branch':'main','head_sha':'a'*40}]), \
             patch.object(qualification,'gh_json',return_value={'artifacts':[{'name':'ci-qualification-'+'a'*40,'expired':False}]}), \
             patch.object(qualification,'_download_qualification',return_value=record()):
            result=qualification.lookup_ci_qualification('repo','a'*40,'b'*40,'v2','v2')
            self.assertEqual(result['status'],'FOUND')
        with patch.object(qualification,'_workflow_dispatch_success_runs',return_value=[]):
            result=qualification.lookup_ci_qualification('repo','a'*40,'b'*40,'v2','v2')
            self.assertEqual(result['status'],'MISSING')
        bad_upstream=record(upstream='e'*40)
        with patch.object(qualification,'patch_hash',side_effect=lambda folder,name: common if folder=='common' else sos), \
             patch.object(qualification,'_workflow_dispatch_success_runs',return_value=[{'id':101,'head_branch':'main','head_sha':'a'*40}]), \
             patch.object(qualification,'gh_json',return_value={'artifacts':[{'name':'ci-qualification-'+'a'*40,'expired':False}]}), \
             patch.object(qualification,'_download_qualification',return_value=bad_upstream):
            self.assertEqual(qualification.lookup_ci_qualification('repo','a'*40,'b'*40,'v2','v2')['status'],'INVALID')
        bad_patchset=record(patchset='v888888')
        with patch.object(qualification,'patch_hash',side_effect=lambda folder,name: common if folder=='common' else sos), \
             patch.object(qualification,'_workflow_dispatch_success_runs',return_value=[{'id':101,'head_branch':'main','head_sha':'f'*40}]), \
             patch.object(qualification,'gh_json',return_value={'artifacts':[{'name':'ci-qualification-'+'f'*40,'expired':False}]}), \
             patch.object(qualification,'_download_qualification',return_value=bad_patchset):
            self.assertEqual(qualification.lookup_ci_qualification('repo','a'*40,'b'*40,'v2','v2')['status'],'INVALID')
        bad_hash=record(common_hash='0'*64)
        with patch.object(qualification,'patch_hash',side_effect=lambda folder,name: common if folder=='common' else sos), \
             patch.object(qualification,'_workflow_dispatch_success_runs',return_value=[{'id':101,'head_branch':'main','head_sha':'a'*40}]), \
             patch.object(qualification,'gh_json',return_value={'artifacts':[{'name':'ci-qualification-'+'a'*40,'expired':False}]}), \
             patch.object(qualification,'_download_qualification',return_value=bad_hash):
            self.assertEqual(qualification.lookup_ci_qualification('repo','a'*40,'b'*40,'v2','v2')['status'],'INVALID')
        reused=record(custom='f'*40)
        with patch.object(qualification,'patch_hash',side_effect=lambda folder,name: common if folder=='common' else sos), \
             patch.object(qualification,'_workflow_dispatch_success_runs',return_value=[{'id':101,'head_branch':'main','head_sha':'f'*40}]), \
             patch.object(qualification,'gh_json',return_value={'artifacts':[{'name':'ci-qualification-'+'f'*40,'expired':False}]}), \
             patch.object(qualification,'_download_qualification',return_value=reused):
            self.assertEqual(qualification.lookup_ci_qualification('repo','a'*40,'b'*40,'v2','v2')['status'],'FOUND')

    def test_nightly_channel_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'verified official-run Nightly resolver'):
            channel.resolve('nightly')

    def test_public_release_assets_allow_only_binaries_and_attestation_json(self):
        source=(ROOT/'scripts/release/qualification.py').read_text()
        self.assertNotIn("source-'+name+'.zip",source)
        self.assertNotIn("build-info-'+name+'.json",source)
        self.assertNotIn("shutil.copy2(folder/'build-info.json',assets/metadata_name)",source)
        self.assertIn("package.suffix.lower() not in allowed_suffixes",source)
        self.assertIn("allowed_suffixes={'android': {'.apk'}, 'linux': {'.deb', '.rpm'}, 'macos': {'.dmg'}}",source)
        self.assertIn("name.startswith('source-')",source)
        self.assertIn("name.startswith('build-info-')",source)
        names=['update-manifest.json','release-attestation.json',
               windows_installer_name('1.4.9','standard','exe'),
               windows_installer_name('1.4.9','standard','msi'),
               windows_installer_name('1.4.9','sos','exe'),
               windows_installer_name('1.4.9','sos','msi'),
               native_package_name('1.4.9','standard','linux','x86_64','standard-rustdesk-1.4.9-x86_64.deb'),
               native_package_name('1.4.9','standard','macos','x86_64','standard-rustdesk-1.4.9-x86_64.dmg')]
        forbidden=[n for n in names if (n.lower().endswith('.json') and n not in ('update-manifest.json','release-attestation.json')) or n.startswith('source-') or n.startswith('build-info-')]
        self.assertEqual(forbidden,[])
        qualification=source
        self.assertIn("packages_dir=folder/'packages'", qualification)
        self.assertIn("Windows release requires exactly one EXE and one MSI", qualification)
        self.assertNotIn("windows-x86_64.zip", qualification)

    def test_canonical_variant_naming(self):
        self.assertEqual(windows_installer_name('1.4.9','standard','exe'), 'rustdesk-1.4.9-windows-x86_64.exe')
        self.assertEqual(windows_installer_name('1.4.9','sos','msi'), 'rustdesk-1.4.9-sos-windows-x86_64.msi')
        self.assertEqual(native_package_name('1.4.9','standard','android','aarch64','standard-rustdesk-1.4.9-aarch64.apk'), 'rustdesk-1.4.9-android-aarch64.apk')
        self.assertEqual(native_package_name('1.4.9','sos','linux','x86_64','sos-rustdesk-1.4.9-x86_64.deb'), 'rustdesk-1.4.9-sos-linux-x86_64.deb')
        self.assertEqual(native_package_name('1.4.9','standard','macos','aarch64','standard-rustdesk-1.4.9-aarch64-unsigned.dmg'), 'rustdesk-1.4.9-macos-aarch64-unsigned.dmg')

    def test_body_free_release_is_accepted(self):
        old=self.draft_fixture();old.pop('body')
        with patch.object(channel,'api',return_value=old):
            self.assertTrue(channel.release_preflight(self.discovery())['publish_existing'])

    def test_changed_patch_allocates_new_scoped_revision(self):
        sha='a'*40
        with patch.object(channel,'release_rows',return_value=[{'name':'v1.4.9-custom.v999999.1'}]),patch.object(channel,'api',return_value=None):
            data=channel.release_preflight(self.discovery('v888888'))
            self.assertTrue(data['build_needed'])
            self.assertTrue(data['draft_needed'])
            self.assertEqual(data['patch_revision'],'v888888.1')
            self.assertEqual(data['release_tag'],'v1.4.9-custom.v888888.1')
            self.assertEqual(data['rebuild_reason'],'NEW_CONTENT_VERSION_TARGET')

    def test_upstream_main_compatibility_workflow_is_the_single_main_probe(self):
        path=ROOT/'.github/workflows/upstream-main-compatibility.yml'
        self.assertTrue(path.is_file())
        workflow=yaml.safe_load(path.read_text())
        self.assertIn('schedule',workflow['on'])
        self.assertIn('workflow_dispatch',workflow['on'])
        self.assertEqual(workflow['concurrency'], {'group':'rustdesk-custom-global-v1','queue':'max','cancel-in-progress':False})
        jobs=workflow['jobs']
        self.assertEqual(jobs['compatibility']['uses'],'./.github/workflows/compat-check.yml')
        self.assertEqual(jobs['compatibility']['with']['upstream_repository'],'rustdesk/rustdesk')
        self.assertEqual(jobs['compatibility']['with']['channel'],'ci')
        resolve=jobs['resolve']
        resolve_text=str(resolve)
        self.assertIn('repos/rustdesk/rustdesk',resolve_text)
        self.assertIn('default_branch',resolve_text)
        self.assertIn('commits/',resolve_text)
        self.assertIn('40',resolve_text)
        self.assertNotIn('gh workflow run tag.yml',path.read_text())
        self.assertFalse((ROOT/'.github/workflows/upstream-main-sync.yml').exists())

    def test_entry_and_release_permissions(self):
        docs={p.name:yaml.safe_load(p.read_text()) for p in (ROOT/'.github/workflows').glob('*.yml')}
        self.assertIn('nightly.yml',docs)
        self.assertIn('upstream-nightly.yml',docs)
        self.assertTrue(all(j.get('permissions',{}).get('contents')!='write' for j in docs['ci.yml']['jobs'].values()))
        matrix=docs['build.yml']['jobs']['build']['strategy']['matrix']['include']
        self.assertEqual({(r['platform'],r['arch'],r['variant']) for r in matrix},{('windows','x86_64','standard'),('windows','x86_64','sos')})
        planned=json.loads((ROOT/'metadata/platform/matrix.json').read_text())['entries']
        self.assertFalse(any(r['variant']=='sos' and r['platform'] in ('android','ios','web') for r in planned))
    def test_no_auto_publish_calls(self):
        import ast
        for path in (ROOT/'scripts/release/production.py',ROOT/'scripts/release/channel.py'):
            tree=ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node,ast.Dict):
                    for key,value in zip(node.keys,node.values):
                        if isinstance(key,ast.Constant) and key.value=='draft':
                            self.assertIsInstance(value,ast.Constant);self.assertIs(value.value,True)

if __name__ == "__main__": unittest.main()
