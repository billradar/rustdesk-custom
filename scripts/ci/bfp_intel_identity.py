"""Route-local dual SHA contract, not an admission decision.

The trusted controller must first prove the immutable workflow, tree and exact
CIF/DRF receipt. An environment envelope is only structural binding for the
reviewed worker's subprocesses. It cannot authorize a build or production use.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

REPO = 'billradar/rustdesk-custom'
REPOSITORY_ID = '1399548376'
OWNER_ID = '56966687'
CALLER = '.github/workflows/bfp-intel-controller.yml'
EXECUTOR = '.github/workflows/bfp-intel-executor.yml'
RUNNER = 'macos-26-intel'
SOURCE = 'c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
VERSION = '1.5.5'
ENV = 'BFP_INTEL_IDENTITY'
KEYS = {'controller_sha', 'executor_sha', 'custom_sha', 'upstream_sha',
        'tree', 'recipe_digest', 'proof_digest', 'bridge_manifest_sha256', 'head', 'base',
        'run_id', 'attempt', 'cif_run', 'profile', 'variant'}
SHAS = {'controller_sha', 'executor_sha', 'custom_sha', 'upstream_sha', 'tree', 'head', 'base'}


def require(ok, msg):
    if not ok:
        raise ValueError('BFP_INTEL_IDENTITY: ' + msg)


def shape(value):
    require(isinstance(value, dict) and set(value) == KEYS
            and all(isinstance(value[k], str) and re.fullmatch(r'[0-9a-f]{40}', value[k]) for k in SHAS)
            and all(isinstance(value[k], str) and re.fullmatch(r'[0-9a-f]{64}', value[k])
                    for k in ('recipe_digest','proof_digest','bridge_manifest_sha256'))
            and all(type(value[k]) is int and 0 < value[k] < 10**19 for k in ('run_id','cif_run'))
            and type(value['attempt']) is int and value['attempt'] == 1
            and value['upstream_sha'] == SOURCE and value['profile'] == 'off'
            and value['variant'] == 'standard', 'invalid worker envelope')
    return value


def requested(env):
    ref = env.get('GITHUB_WORKFLOW_REF', '').split('@', 1)[0]
    return ENV in env or ref == f'{REPO}/{CALLER}'


def from_env(env):
    if not requested(env):
        return None
    ref = 'refs/heads/main'
    workflow = f'{REPO}/{CALLER}@{ref}'
    require(ENV in env, 'Intel caller requires an explicit dual-SHA envelope')
    def unique(rows):
        require(len(rows) == len(dict(rows)), 'duplicate identity field')
        return dict(rows)
    require(isinstance(env[ENV], str) and 0 < len(env[ENV]) < 4096, 'invalid identity length')
    try:
        value = json.loads(env[ENV], object_pairs_hook=unique)
    except (TypeError, ValueError) as exc:
        raise ValueError('BFP_INTEL_IDENTITY: invalid JSON') from exc
    value = shape(value)
    exact = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=REPO, GITHUB_REF=ref,
                 GITHUB_REPOSITORY_ID=REPOSITORY_ID, GITHUB_REPOSITORY_OWNER_ID=OWNER_ID,
                 GITHUB_REF_PROTECTED='true', GITHUB_EVENT_NAME='workflow_dispatch',
                 GITHUB_WORKFLOW_REF=workflow, GITHUB_JOB='intel', RUNNER_OS='macOS',
                 RUNNER_ARCH='X64', RUNNER_ENVIRONMENT='github-hosted',
                 EXPECTED_RUNNER=RUNNER, PLATFORM='macos', PLATFORM_ARCH='x86_64',
                 BUILD_CHANNEL='ci', BUILD_CONFIGURATION='TEST ONLY', FORMAL_VALIDATION='true',
                 PATCHSET='v4', UPSTREAM_EXPECTED_SHA=SOURCE, UPSTREAM_VERSION=VERSION,
                 ARTIFACT_IDENTITY=VERSION, GITHUB_SHA=value['controller_sha'],
                 GITHUB_WORKFLOW_SHA=value['controller_sha'], GITHUB_RUN_ID=str(value['run_id']),
                 GITHUB_RUN_ATTEMPT='1', VARIANT=value['variant'], BFP_PARALLELISM=value['profile'])
    require(all(env.get(k) == expected for k, expected in exact.items())
            and env.get('CLIENT_RELEASE_IDENTITY', 'false') == 'false'
            and not any(env.get(k) for k in ('CLIENT_PATCH_REVISION','BUILD_FLAVOR','NIGHTLY_PATCH_SHA',
                        'CIF_STACK_TOKEN','GH_TOKEN','GITHUB_TOKEN','RELEASE_APP_PRIVATE_KEY',
                        'ACTIONS_RUNTIME_TOKEN','GITHUB_ENV','GITHUB_PATH','GITHUB_OUTPUT')),
            'not an isolated Intel fixture subprocess')
    return value


def checkout(value, repo):
    repo = Path(repo)
    require(repo.resolve() == repo, 'unexpected checkout path')
    out = subprocess.check_output(
        ['git', '--no-replace-objects', '-C', str(repo), 'rev-parse', '--show-toplevel', 'HEAD', 'HEAD^{tree}'],
        text=True, stderr=subprocess.DEVNULL, timeout=20).splitlines()
    require(out == [str(repo), value['custom_sha'], value['tree']], 'candidate checkout identity changed')


def require_marker(marker, value):
    require(marker.get('schema') == 'formal-bfp-intel-source-v1'
            and shape(marker.get('intel_experiment')) == value
            and marker.get('configuration') == 'TEST ONLY' and marker.get('release_eligible') is False
            and marker.get('custom_repository_sha') == value['custom_sha']
            and marker.get('upstream_sha') == value['upstream_sha']
            and marker.get('workflow_run') == str(value['run_id']), 'wrong Intel source marker')
