"""Local inventory comparison after independent release attestation checks."""
import argparse
import json
from scripts.release.attestation import verify_local


def compare(left, right):
    a, b = verify_local(left), verify_local(right)
    if a['build_run'] == b['build_run']:
        raise ValueError('Two independent build runs are required')
    for key in ('channel', 'custom_repository_sha', 'upstream_sha', 'patchset_version',
                'common_patch_hash', 'sos_patch_hash', 'wayland_included',
                'wayland_policy_sha256', 'android_signing_enabled', 'android_production_signed'):
        if a[key] != b[key]:
            raise ValueError('Incomparable inputs: ' + key)
    def inventory(value):
        return {row['name']: (row['size'], row['sha256']) for row in value['assets']}
    first, second = inventory(a), inventory(b)
    changes = sorted(name for name in first.keys() | second.keys() if first.get(name) != second.get(name))
    return dict(runs=[a['build_run'], b['build_run']], byte_identical=not changes, differences=changes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('first')
    parser.add_argument('second')
    args = parser.parse_args()
    result = compare(args.first, args.second)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['byte_identical'] else 1)
