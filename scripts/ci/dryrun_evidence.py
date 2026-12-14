"""DRF configured build identity for verified same-run CI-only receipts.

This is deliberately NOT a cache key for production or cross-run reuse. The
actual worker observations are partial and not a compiler attestation. A digest
here binds reviewed inputs, not an assertion that package bytes were retained
or independently downloaded from a historical run.
"""
from __future__ import annotations
import hashlib
import json
import re
from scripts.ci.planner import ROOT, digest
from scripts.build.formal_validation import candidate_signature
from scripts.upstream import patchsets

POLICY = ROOT / 'metadata/ci/dryrun-policy.json'


def require(ok, message):
    if not ok:
        raise ValueError('DRF_EVIDENCE: ' + message)


def sha256(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{64}', value))


def policy():
    p = json.loads(POLICY.read_text())
    require(p.get('schema') == 'drf-policy-v1'
            and p.get('ci_mode') == {'L2':'scoped', 'L3':'full'}
            and p.get('reuse_scope') == 'same-run-only'
            and p.get('cross_run_reuse') is False and p.get('release_reuse') is False
            and p.get('release_eligible') is False
            and p.get('configuration') == 'TEST ONLY'
            and p.get('linux_configuration') == 'CI_PACKAGE_TEST'
            and p.get('toolchain_observation') == 'PARTIAL_WORKER_OBSERVATIONS', 'unsupported policy')
    files = p.get('recipe_files')
    require(isinstance(files, list) and len(files) == len(set(files)) and files,
            'invalid recipe inventory')
    return p


def recipe_digest(p):
    files = {}
    for name in p['recipe_files']:
        path = ROOT / name
        require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT.resolve()),
                'missing or unsafe recipe input: ' + name)
        files[name] = hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
    return digest(files)


def configured_identity(plan):
    p = policy()
    require(plan.get('release_eligible') is False and plan.get('level') in p['ci_mode'],
            'CI native plan required')
    source = plan['native_source']
    require(source.get('patchset') == 'v4', 'unreviewed native patchset')
    patch = patchsets.verify(source['patchset'])
    common = candidate_signature(source['sha'])
    registry = json.loads((ROOT/'metadata/platform/ci-candidates.json').read_text())['candidates']
    targets = {}
    for row in plan['targets']:
        platform, arch, variant = (row[k] for k in ('platform','arch','variant'))
        key = row['id']
        require(key not in targets and key == '-'.join((platform,arch,variant)), 'invalid target identity')
        matches = [r for r in registry if r['source_sha'] == source['sha'] and r['platform'] == platform]
        require(len(matches) == 1, 'unknown platform recipe: ' + key)
        r = matches[0]
        # The ARM64 Windows fixture verifies its separate native recipe/receipt.
        # Its standard platform candidate registry only lists x86_64.
        if (platform, arch) == ('windows','aarch64'):
            from scripts.build.windows_arm64_fixture import IDENTITY
            require(row['runner'] == IDENTITY['runner'], 'supplemental runner drift')
            supplemental = dict(IDENTITY)
        else:
            require(r['runners'].get(arch) == row['runner'] and arch in r['architectures'],
                    'runner or architecture drift: ' + key)
            supplemental = None
        require(r.get('ci_only') is True and r.get('stable_allowed') is False
                and sha256(r.get('signature')), 'invalid CI-only platform recipe')
        targets[key] = dict(platform=platform, arch=arch, variant=variant, runner=row['runner'],
                            configuration=p['linux_configuration'] if platform=='linux' else p['configuration'],
                            platform_signature=r['signature'], supplemental_recipe=supplemental)
    require(bool(targets), 'empty target identity')
    return dict(schema='drf-configured-identity-v1', mode=p['ci_mode'][plan['level']],
                purpose='ci-native', entry_kind=plan.get('entry_kind','cif'),
                release_eligible=False, upstream_repository='rustdesk/rustdesk',
                upstream_sha=source['sha'], upstream_version=source['version'], custom_sha=plan['custom_sha'],
                patchset=source['patchset'], patch_revision=patch['revision'], patch_hashes=patch['hashes'],
                build_adapter_signature=common, targets=targets, policy_digest=digest(p),
                recipe_digest=recipe_digest(p), cif_plan_digest=plan['plan_digest'],
                toolchain_observation=p['toolchain_observation'], reuse_scope=p['reuse_scope'],
                **({'bfp_trial':plan['bfp_trial']} if 'bfp_trial' in plan else {}))


def receipt(plan, native):
    identity = configured_identity(plan)
    ids = sorted(identity['targets'])
    require(native.get('result') == 'PASS' and native.get('release_eligible') is False
            and native.get('custom_sha') == identity['custom_sha']
            and native.get('upstream_sha') == identity['upstream_sha']
            and native.get('plan_digest') == identity['cif_plan_digest']
            and native.get('run_id') == plan['run_id'] and native.get('target_ids') == ids
            and type(native.get('run_attempt')) is int
            and native['run_attempt'] >= plan['planning_attempt'], 'native receipt identity mismatch')
    variants = native.get('variant_manifest_sha256', {})
    reports = native.get('reports', {})
    expected_variants = {r['variant'] for r in identity['targets'].values()}
    expected_reports = set()
    if any(not (r['platform']=='windows' and r['arch']=='aarch64') for r in identity['targets'].values()):
        expected_reports.add('formal-summary')
    if any(r['platform']=='windows' and r['arch']=='aarch64' for r in identity['targets'].values()):
        expected_reports.add('windows-arm64-summary')
    require(set(variants) == expected_variants and all(sha256(x) for x in variants.values())
            and len(set(variants.values())) == len(variants), 'variant evidence incomplete or shared')
    require(set(reports) == expected_reports and all(sha256(x) for x in reports.values()),
            'aggregate evidence incomplete')
    completions = native.get('completions', {})
    require(set(completions) == set(ids) and all(isinstance(c,dict) and set(c)=={'sha256','run_attempt'}
            and sha256(c['sha256']) and type(c['run_attempt']) is int
            and plan['planning_attempt'] <= c['run_attempt'] <= native['run_attempt']
            for c in completions.values()), 'completion coverage or attempt mismatch')
    return dict(schema='drf-ci-evidence-v1', identity=identity, identity_digest=digest(identity),
                run_id=native['run_id'], run_attempt=native['run_attempt'], result='PASS',
                variant_manifest_sha256=variants, aggregate_report_sha256=reports,
                target_ids=ids, completions=completions, release_eligible=False, cross_run_reusable=False,
                production_reusable=False)


def verify(plan, native):
    expected = receipt(plan, native)
    actual = native.get('drf_evidence')
    require(actual == expected and native.get('drf_evidence_digest') == digest(expected),
            'DRF evidence missing or mismatched')
    return expected
