"""Explicit native-only DRF callers; never grants release or CIF qualification."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
from scripts.ci.planner import digest
from scripts.ci.workflow import POLICY, canonical_matrix, read, workflow_plan, write_output

REPO = 'billradar/rustdesk-custom'
MANUAL = 'dry-run-manual.yml'
FORMAL = {'tag.yml': 'stable-formal', 'nightly.yml': 'nightly-formal'}
PURPOSE = 'native-dry-run-only'
KINDS = {'manual', *FORMAL.values()}


def false_input(value):
    return value is False or value == 'false'


def dispatch_kind(env, event):
    """Validate real caller and dispatch payload, not caller-provided mode flags."""
    ref = env.get('GITHUB_REF', '')
    if (env.get('GITHUB_ACTIONS') != 'true' or env.get('GITHUB_REPOSITORY') != REPO
            or env.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or not ref.startswith('refs/heads/') or not ref.removeprefix('refs/heads/')
            or not isinstance(event, dict)):
        return None
    inputs = event.get('inputs')
    if not isinstance(inputs, dict):
        return None
    sha = read(POLICY)['native_source']['sha']
    caller = env.get('GITHUB_WORKFLOW_REF', '')
    if caller == f'{REPO}/.github/workflows/{MANUAL}@{ref}':
        return 'manual' if inputs == {'source_sha': sha} else None
    # Formal CD entry is a separate, non-main, credential-free test route.
    # Historical recipe approvals remain immutable and are not consulted here.
    if (ref == 'refs/heads/main' or inputs.get('formal_source_sha') != sha
            or inputs.get('release_mode') != 'dry-run'
            or not false_input(inputs.get('force_retry', False))):
        return None
    common = {'formal_source_sha', 'release_mode', 'force_retry'}
    if caller == f'{REPO}/.github/workflows/tag.yml@{ref}':
        if set(inputs) <= common | {'upstream_ref','proof','nightly_proof'} and not (inputs.get('proof') or inputs.get('nightly_proof')) and inputs.get('upstream_ref', '') == '':
            return FORMAL['tag.yml']
    elif caller == f'{REPO}/.github/workflows/nightly.yml@{ref}':
        routes = {'main_route_plan', 'display_label', 'official_run_id', 'expected_sha','stable_probe'}
        if (set(inputs) <= common | routes | {'include_wayland'}
                and all(inputs.get(k, '') == '' for k in routes)
                and false_input(inputs.get('include_wayland', False))):
            return FORMAL['nightly.yml']
    return None


def make_plan(env, event, *, planning_attempt=None):
    kind = dispatch_kind(env, event)
    if kind not in KINDS:
        raise ValueError('DRF_ENTRY: exact reviewed CI-only source and explicit manual context required; historical recipe approval is not renewed')
    attempt = int(env['GITHUB_RUN_ATTEMPT'])
    if planning_attempt is None:
        planning_attempt = attempt
    if type(planning_attempt) is not int or not 1 <= planning_attempt <= attempt:
        raise ValueError('DRF_ENTRY: invalid planning attempt')
    p = workflow_plan(canonical_matrix(), None, event='workflow_dispatch',
                      custom_sha=env['GITHUB_SHA'], run_id=int(env['GITHUB_RUN_ID']),
                      attempt=planning_attempt, full_validation=True)
    # This is a native-only plan, not a CI execution plan; never mint CIF gate.
    del p['jobs']
    p['required'] = ['native-gate'] + ['target:' + r['id'] for r in p['targets']]
    p['purpose'] = PURPOSE
    p['entry_kind'] = kind
    p.pop('plan_digest')
    p['plan_digest'] = digest(p)
    return p


def verify_caller_plan(p, env, event):
    from scripts.ci import bfp_trial
    if bfp_trial.context(env, event):
        if p != bfp_trial.make_plan(env, event):
            raise ValueError('BFP_TRIAL: native-only plan identity mismatch')
        return
    kind = dispatch_kind(env, event)
    if kind is None:
        if 'entry_kind' in p or 'purpose' in p or 'bfp_trial' in p:
            raise ValueError('DRF_ENTRY: native-only plan is not a CIF plan')
        return
    if p != make_plan(env, event, planning_attempt=p.get('planning_attempt')):
        raise ValueError('DRF_ENTRY: caller or native-only plan identity mismatch')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    p = make_plan(os.environ, json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()))
    write_output('plan', p)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(p, indent=2, sort_keys=True) + '\n')
    print(json.dumps(p, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
