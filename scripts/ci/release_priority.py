"""Contract for native release admission. No runner-side polling."""
import yaml


def verify(root):
    group = 'rustdesk-production-v1'
    for file, key in [('ci', 'classify'), ('dry-run', 'matrix-plan'), ('tag', 'resolve'),
                      ('nightly', 'resolve'), ('publish-stable', None)]:
        wf = yaml.safe_load((root / '.github/workflows' / (file + '.yml')).read_text())
        def check(queue):
            if queue.get('queue') != 'max' or queue.get('cancel-in-progress') or group not in queue['group']:
                raise ValueError('Invalid admission queue in ' + file)
        if key:
            gate = wf['jobs'][key]['concurrency']
            check(gate)
            if "vars.RELEASE_PRIORITY != 'off'" not in gate['group']:
                raise ValueError('Missing queue bypass in ' + file)
        if key in (None, 'resolve'):
            check(wf['concurrency'])
        if key == 'resolve':
            if ("inputs.release_mode == 'dry-run'" not in gate['group']
                    or "inputs.release_mode == 'draft' && inputs.formal_source_sha == ''" not in wf['concurrency']['group']):
                raise ValueError('Release must never wait on its own admission group')
