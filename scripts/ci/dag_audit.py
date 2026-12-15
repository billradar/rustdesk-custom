"""Static workflow graph and reusable-call contract checks, without evaluation."""
from collections import Counter
from graphlib import TopologicalSorter
import hashlib
import json
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[2]
LOCAL = './.github/workflows/'
INTEL_CALLER = 'bfp-intel-controller.yml'
INTEL_WORKER = 'bfp-intel-executor.yml'
INTEL_REPO = 'billradar/rustdesk-custom/.github/workflows/'
INTEL_PIN = '45866d784d07d6a6a3450a4c226afd7e2e45a9cb'
INTEL_SHA256 = 'bb72a0e57b938472ca7ba03fc26f51989a0dac270f68f8f2d78c4db8d144b929'


def load():
    paths = {p.name: p for p in sorted((ROOT / '.github/workflows').glob('*.y*ml'))}
    if INTEL_CALLER in paths:
        worker = paths.get(INTEL_WORKER)
        if worker is None or worker.is_symlink() or hashlib.sha256(worker.read_bytes()).hexdigest() != INTEL_SHA256:
            raise ValueError('Intel worker contract does not match the reviewed immutable workflow')
    return {name: yaml.safe_load(path.read_text()) for name, path in paths.items()}


def needs(job):
    raw = job.get('needs', [])
    return [raw] if isinstance(raw, str) else raw


def contract(workflows, job, caller, key):
    ref = job.get('uses', '')
    if (caller, key) == (INTEL_CALLER, 'prepare'):
        # The only remote call admitted by this graph checker. A content check
        # above binds the local interface used by the audit to the pinned file.
        if (ref != INTEL_REPO + INTEL_WORKER + '@' + INTEL_PIN
                or job.get('permissions') != {} or 'secrets' in job):
            raise ValueError('Intel preflight worker must be pinned with no permissions or secrets')
        name = INTEL_WORKER
    elif ref.startswith(LOCAL):
        name = ref[len(LOCAL):]
        if name == INTEL_WORKER:
            raise ValueError('Intel preflight requires the reviewed remote commit, not a local call')
    else:
        if ref.startswith(INTEL_REPO + INTEL_WORKER + '@'):
            raise ValueError('Unexpected caller of the pinned Intel worker')
        return None
    target = workflows[name]
    return name, target.get('on', target.get(True))['workflow_call'] or {}


def audit(workflows):
    counts = Counter(workflows=len(workflows))
    calls = TopologicalSorter()
    for file, workflow in workflows.items():
        jobs = workflow['jobs']
        graph = TopologicalSorter()
        uploads = {}
        downloads = []
        for key, job in jobs.items():
            where = file + '/' + key
            counts['jobs'] += 1
            deps = needs(job)
            if len(deps) != len(set(deps)) or set(deps) - jobs.keys():
                raise ValueError(where + ' invalid needs ' + str(deps))
            graph.add(key, *deps)
            called = contract(workflows, job, file, key)
            if called is not None:
                target, interface = called
                counts['calls'] += 1
                calls.add(file, target)
                for field, provided in [('inputs', job.get('with', {})), ('secrets', job.get('secrets', {}))]:
                    if provided == 'inherit':
                        continue
                    declared = interface.get(field, {})
                    required = {k for k, v in declared.items() if v.get('required') and 'default' not in v}
                    mismatch = (required - provided.keys()) | (provided.keys() - declared.keys())
                    if mismatch:
                        raise ValueError(f'{where} {field} mismatch {sorted(mismatch)}')
            for ref in re.findall(r'\bneeds\[\x27([\w-]+)\x27\]', json.dumps(job)):
                if ref not in deps:
                    raise ValueError(where + ' undeclared dependency ' + ref)
            for dep, output in re.findall(r'\bneeds\.([\w-]+)(?:\.outputs\.([\w-]+))?', json.dumps(job)):
                if dep not in deps:
                    raise ValueError(where + ' missing direct dependency ' + dep)
                if output:
                    producer = jobs[dep]
                    called = contract(workflows, producer, file, dep)
                    if output not in (producer if called is None else called[1]).get('outputs', {}):
                        raise ValueError(f'{where} undeclared output {dep}.{output}')
                    counts['output_refs'] += 1
            for step in job.get('steps', []):
                action = step.get('uses', '').split('@')[0]
                options = step.get('with', {})
                name = options.get('name')
                if action == 'actions/upload-artifact' and name:
                    uploads.setdefault(name, set()).add(key)
                if action == 'actions/download-artifact':
                    counts['downloads'] += 1
                    downloads.append((key, name))
        order = list(graph.static_order())
        ancestors = {}
        for key in order:
            deps = needs(jobs[key])
            ancestors[key] = set(deps).union(*(ancestors[d] for d in deps))
        for key, name in downloads:
            if name and not name.startswith('${{') and name not in uploads:
                if (file, key, name) != ('ci.yml', 'qualification', 'test-bridge-${{ github.run_id }}'):
                    raise ValueError(f'{file}/{key} unknown artifact {name}')
                bridge = workflows['compat-check.yml']['jobs']['bridge']
                if not any(s.get('uses', '').startswith('actions/upload-artifact@')
                           and s['with']['name'].startswith(name) for s in bridge['steps']):
                    raise ValueError('Missing compatibility bridge upload')
            if name in uploads:
                counts['exact_downloads'] += 1
                if not uploads[name] <= ancestors[key] | {key}:
                    raise ValueError(f'{file}/{key} missing artifact dependency for {name}')
    list(calls.static_order())
    return dict(counts)


# Dynamic patterns and reusable inputs cannot be matched by literal upload names.
# These paths depend on the named producer jobs even when a gate runs on failure.
ROUTES = {
    'ci/qualification': 'compatibility',
    'compat-check/validation-report': 'preflight flutter-analyze',
    'dry-run/formal-summary': 'package linux',
    'dry-run/windows-arm64-summary': 'windows-arm64-fixture',
    'build-stable-windows/validate': 'build',
    'build-stable-windows/validate-arm64': 'build-arm64',
    'build/validate': 'build',
    'build/aggregate': 'build platforms android-platforms',
    'wayland/aggregate': 'build',
    'tag/aggregate': 'windows-build platforms-build android-build android-sign',
    'nightly/aggregate': 'windows-build platforms-build android-build android-sign wayland-build',
    'tag/draft': 'aggregate',
    'nightly/draft': 'aggregate',
}


def checks(workflows):
    counts = audit(workflows)
    for route, producers in ROUTES.items():
        file, key = route.split('/')
        job = workflows[file + '.yml']['jobs'][key]
        if not set(producers.split()) <= set(needs(job)):
            raise ValueError(route + ' missing producer')
    for file, key, skip in [('ci.yml', 'cif-required-gate', {'dashboard'}),
                            ('dry-run.yml', 'native-gate', set())]:
        jobs = workflows[file]['jobs']
        gate = jobs[key]
        if (set(needs(gate)) != set(jobs) - {key} - skip or gate.get('continue-on-error')
                or not gate.get('if', '').startswith('always()')
                or 'toJSON(needs)' not in json.dumps(gate)):
            raise ValueError(file + ' incomplete mandatory gate')
    for file in ('tag.yml', 'nightly.yml'):
        jobs = workflows[file]['jobs']
        condition = jobs['aggregate']['if']
        for worker in ('windows-build', 'platforms-build', 'android-build'):
            if f"needs.{worker}.result == 'success'" not in condition:
                raise ValueError(file + ' missing worker success check')
        for key in ('android-sign', 'draft'):
            if "inputs.release_mode != 'dry-run'" not in jobs[key]['if'] and "inputs.release_mode == 'draft'" not in jobs[key]['if']:
                raise ValueError(file + ' dry-run boundary missing for ' + key)
    return counts


if __name__ == '__main__':
    print(json.dumps(checks(load()), sort_keys=True))
