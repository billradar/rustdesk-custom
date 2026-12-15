"""Explicit credential-free formal validation context; never authorizes releases."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from scripts.build import recipe_admission
from scripts.ci import bfp_intel_identity

def require(ok,message):
    if not ok:
        raise ValueError('FORMAL_VALIDATION: '+message)

def admission_digest():
    # Git for Windows can materialize tracked JSON with CRLF before the
    # worker disables autocrlf. Bind content, not checkout newline style.
    # Preserve every other byte; a changed policy still invalidates evidence.
    return hashlib.sha256(recipe_admission.POLICY.read_bytes().replace(b'\r\n',b'\n')).hexdigest()


CANDIDATE = '7c980dfa24fedfc700df196adfe2d6db1912a7d8'
STABLE_CANDIDATE = 'c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
CANDIDATE_VERSIONS = {CANDIDATE: '1.5.4', STABLE_CANDIDATE: '1.5.5'}



def candidate_signature(sha):
    from scripts.build.build_adapter import ROOT
    from scripts.upstream.patchsets import profile_for_version
    registry = json.loads((ROOT / 'metadata/build/adapter-ci-candidates.json').read_text())
    rows = [row for row in registry['candidates'] if row['source_sha'] == sha]
    require(sha in CANDIDATE_VERSIONS, 'unknown exact CI candidate')
    selection = profile_for_version(CANDIDATE_VERSIONS[sha], 'ci', source_sha=sha)
    require(len(rows) == 1 and rows[0]['ci_only'] is True and rows[0]['stable_allowed'] is False
            and selection['selected'] == 'v4' and selection['source_match']
            and selection['compatibility_test_only'], 'exact v4 CI candidate required')
    return rows[0]['signature']


def build_profile(tree, sha):
    from scripts.build.build_adapter import check
    if sha in CANDIDATE_VERSIONS:
        context(sha)
        profile = check(tree, channel='ci')
        require(profile.get('candidate_source_sha') == sha, 'candidate source drift')
        return profile
    return check(tree, recipe_review=True)


def platform_profile(profile, platform, arch):
    sha = profile.get('candidate_source_sha')
    if sha in CANDIDATE_VERSIONS:
        context(sha)
        registry = json.loads((Path(__file__).resolve().parents[2] /
                               'metadata/platform/ci-candidates.json').read_text())
        rows = [row for row in registry['candidates'] if row['source_sha'] == sha
                and row['platform'] == platform]
        require(len(rows) == 1 and rows[0]['ci_only'] is True and rows[0]['stable_allowed'] is False
                and profile['platform'] == platform and profile['architecture'] == arch
                and profile['signature'] == rows[0]['signature']
                and profile['runner'] == rows[0]['runners'].get(arch)
                and profile['ci_candidate_only'] is True and profile['stable_allowed'] is False,
                'candidate platform drift')
        return dict(profile, release_eligible=False)
    return recipe_admission.check_platform(profile, platform, arch)


def context(sha):
    from scripts.ci.native_scope import active_context
    cif = active_context()
    intel = bfp_intel_identity.from_env(os.environ)
    if intel:
        require(sha == STABLE_CANDIDATE, 'Intel exact reviewed native candidate required')
        bfp_intel_identity.checkout(intel, Path(__file__).resolve().parents[2])
    require(os.environ.get('GITHUB_ACTIONS')=='true' and
            os.environ.get('GITHUB_REPOSITORY')=='billradar/rustdesk-custom' and
            (os.environ.get('GITHUB_EVENT_NAME') in ('pull_request','workflow_dispatch') or cif) and
            os.environ.get('BUILD_CHANNEL')=='ci' and
            (os.environ.get('BUILD_CONFIGURATION')=='TEST ONLY' or
             (os.environ.get('BUILD_CONFIGURATION')=='CI_PACKAGE_TEST' and
              os.environ.get('FORMAL_VALIDATION')=='true' and os.environ.get('PLATFORM')=='linux')) and
            os.environ.get('PATCHSET')=='v4' and
            os.environ.get('UPSTREAM_EXPECTED_SHA')==sha and
            os.environ.get('CLIENT_RELEASE_IDENTITY','false')=='false' and
            not os.environ.get('CLIENT_PATCH_REVISION') and
            not os.environ.get('BUILD_FLAVOR') and
            re.fullmatch(r'[0-9a-f]{40}',os.environ.get('GITHUB_SHA','')) and
            re.fullmatch(r'[1-9][0-9]*',os.environ.get('GITHUB_RUN_ID','')),
            'isolated CI-only dry-run context required')
    if sha in CANDIDATE_VERSIONS:
        if cif or intel:
            require(sha == STABLE_CANDIDATE, 'CIF exact reviewed native candidate required')
            candidate_signature(sha)
        else:
            _legacy_candidate_context(sha)
    else:
        recipe_admission.source(sha)
    result = {'schema':'formal-prepared-source-v1','release_eligible':False,
            'configuration':'TEST ONLY','upstream_sha':sha,
            'custom_repository_sha':os.environ['GITHUB_SHA'],
            'workflow_run':os.environ['GITHUB_RUN_ID'],
            'admission_sha256':(hashlib.sha256((Path(__file__).resolve().parents[2] /
                'metadata/platform/ci-candidates.json').read_bytes().replace(b'\r\n', b'\n')
                + candidate_signature(sha).encode()).hexdigest()
                if sha in CANDIDATE_VERSIONS else admission_digest())}
    if intel:
        result.update(schema='formal-bfp-intel-source-v1', custom_repository_sha=intel['custom_sha'],
                      intel_experiment=intel)
    return result


def _legacy_candidate_context(sha):
    require(os.environ['GITHUB_EVENT_NAME'] == 'pull_request'
            and os.environ.get('GITHUB_HEAD_REF') in ('development', 'refactor/stable-1.5.5-unified-linux',
                                              'refactor/main-route-compatibility-handoff'),
            'candidate fixture requires a pull request')
    if sha == STABLE_CANDIDATE:
        require(os.environ.get('GITHUB_HEAD_REF') == 'refactor/stable-1.5.5-unified-linux',
                '1.5.5 fixture requires the Stable migration PR')
    if os.environ.get('GITHUB_HEAD_REF') != 'development':
        try:
            event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8-sig'))
            pr = event['pull_request']
            require(pr['head']['repo']['full_name'] == os.environ['GITHUB_REPOSITORY']
                    and pr['head']['ref'] == os.environ['GITHUB_HEAD_REF']
                    and pr['base']['ref'] == 'main',
                    'candidate migration requires same-repository PR to main')
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError('FORMAL_VALIDATION: invalid candidate PR evidence') from exc
    candidate_signature(sha)


def verify_manifest(manifest):
    sha=manifest['upstream_sha']
    expected=context(sha)
    actual=manifest.get('formal_validation')
    require(isinstance(actual,dict),'formal source marker missing')
    require(set(actual)==set(expected),'formal source marker schema mismatch')
    for key,value in expected.items():
        require(type(actual[key]) is type(value) and actual[key]==value,
                'formal source marker mismatch: '+key)
    require(manifest.get('patchset')=='v4' and
            manifest.get('custom_repository')==os.environ['GITHUB_REPOSITORY'] and
            manifest.get('custom_repository_sha')==expected['custom_repository_sha'] and
            manifest.get('prepare_workflow_run')==os.environ['GITHUB_RUN_ID'] and
            manifest.get('client_update_identity',{}).get('channel')=='ci',
            'source manifest does not belong to this formal validation run')
    if expected['schema'] == 'formal-bfp-intel-source-v1':
        bfp_intel_identity.require_marker(actual, expected['intel_experiment'])
        require(manifest.get('variant') == expected['intel_experiment']['variant'], 'Intel variant mismatch')
    require(manifest.get('build_adapter_signature')==(candidate_signature(sha) if sha in CANDIDATE_VERSIONS else recipe_admission.source(sha)['build_signature']),
            'prepared build signature changed')
    return manifest['formal_validation']

def worker_identity(tree, variant=None):
    """Full inventory is verified during unpack; bind later build/report checks to that source manifest."""
    tree=Path(tree).resolve()
    require(os.environ.get('FORMAL_VALIDATION')=='true' and
            tree==Path('.work/native/source').resolve(),
            'explicit isolated formal worker required')
    path=tree/'source-manifest.json'
    require(path.is_file() and not path.is_symlink(),'formal source manifest required')
    manifest=json.loads(path.read_bytes())
    marker=verify_manifest(manifest)
    variant=variant or os.environ.get('VARIANT')
    require(variant in ('standard','sos') and manifest.get('variant')==variant and
            subprocess.check_output(['git','-C',str(tree),'rev-parse','HEAD'],text=True).strip()==marker['upstream_sha'],
            'formal worker source or variant mismatch')
    from scripts.upstream.patchsets import patch_hash
    require(manifest.get('common_patch_hash')==patch_hash('common','v4') and
            manifest.get('sos_patch_hash')==(patch_hash('sos','v4') if variant=='sos' else None),
            'formal worker patch content mismatch')
    return dict(formal_validation=marker,
                source_manifest_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                variant=variant,release_eligible=False)
