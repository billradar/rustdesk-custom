"""Match reviewed interface families for compatibility CI only.

The immutable source SHA remains provenance. This is not a native worker,
production recipe or release admission. Exact-source policies take priority.
"""
import json
import re
from pathlib import Path

from scripts.upstream import patchsets


def match(tree, common, source_sha, root):
    path = Path(root)/'metadata/build/ci-recipe-families.json'
    if not path.is_file():
        return None
    registry = json.loads(path.read_text())
    if registry.get('schema') != 'ci-recipe-families-v1':
        raise ValueError('Invalid CI recipe family registry')
    if not re.fullmatch('[0-9a-f]{40}', source_sha):
        raise ValueError('Invalid CI recipe family source')
    rows = [r for r in registry['families'] if r['upstream_version'] == common['upstream_version']]
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError('Ambiguous CI recipe family')
    row = rows[0]
    if (row['ci_only'] is not True or row['stable_allowed'] is not False
            or row['nightly_build_admitted'] is not False
            or row['common_signature'] != common['signature']
            or not re.fullmatch('[0-9a-f]{40}', row['reviewed_reference_sha'])):
        raise ValueError('CI recipe family common interface drift or invalid policy')
    selection = patchsets.require_selection(common['upstream_version'], row['patchset'],
                                            channel='ci', source_sha=source_sha)
    meta = patchsets.verify(row['patchset'])
    if (not selection['compatibility_test_only'] or selection['stable_allowed']
            or meta['revision'] != row['patch_revision'] or meta['hashes'] != row['patch_hashes']):
        raise ValueError('CI recipe family patch policy drift')
    from scripts.platform import platform_adapter
    if set(row['platform_signatures']) != set(platform_adapter.CI_PLATFORM_RUNNERS):
        raise ValueError('Incomplete CI recipe family platform coverage')
    for platform, runners in platform_adapter.CI_PLATFORM_RUNNERS.items():
        for arch, runner in runners.items():
            observed, _ = platform_adapter.inspect(tree, platform, arch)
            if (observed['signature'] != row['platform_signatures'][platform]
                    or observed['runner'] != runner or observed['official_disabled']):
                raise ValueError('CI recipe family platform interface drift: ' + platform + '/' + arch)
    return dict(id=row['id'], ci_family=row['id'],
                reviewed_reference_sha=row['reviewed_reference_sha'],
                source_sha=source_sha, upstream_version=common['upstream_version'],
                signature=common['signature'], ci_only=True, stable_allowed=False)
