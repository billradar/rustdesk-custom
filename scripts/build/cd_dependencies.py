"""Separate release worker admission for shared BFP dependency functions."""
import os
import sys

from scripts.ci import bfp_pool, bfp_sdk
from scripts.release.coordinator_lite import verify_worker_context


def namespace():
    verify_worker_context()
    env = os.environ
    if (env.get('GITHUB_REPOSITORY') != 'billradar/rustdesk-custom'
            or env.get('BUILD_CONFIGURATION') != 'PRODUCTION'
            or env.get('RUNNER_ENVIRONMENT') != 'github-hosted'
            or any(env.get(k) for k in ('GH_TOKEN', 'GITHUB_TOKEN', 'RELEASE_APP_PRIVATE_KEY',
                                        'FORMAL_VALIDATION', 'BFP_DESKTOP_PAIR'))):
        raise ValueError('CD dependencies require an isolated hosted build worker')
    return 'bfp-cd-' + env['BUILD_CHANNEL'] + '-'


def main(mode):
    prefix = namespace()
    if mode == 'pool':
        bfp_pool.configure(os.environ, bfp_pool.ROOT/'.work/prepared-input/source', prefix)
    elif mode in ('plan', 'install'):
        bfp_sdk.execute(os.environ, bfp_sdk.worker(os.environ), mode, prefix)
    else:
        raise ValueError('unexpected CD dependency operation')


if __name__ == '__main__':
    main(*sys.argv[1:])
