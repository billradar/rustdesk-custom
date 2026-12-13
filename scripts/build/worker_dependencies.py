"""Select the existing channel-specific admission checks before any cache IO."""
import os
import sys

from scripts.build import cd_dependencies
from scripts.ci import bfp_pool, bfp_sdk


def run(mode):
    if mode not in ('plan', 'install', 'pool'):
        raise ValueError('unsupported worker dependency phase')
    env = os.environ
    if env.get('BUILD_CHANNEL') == 'ci':
        if mode == 'pool':
            bfp_pool.ci_pool()
        else:
            bfp_sdk.execute(env, bfp_sdk.context(env), mode, 'bfp-ci-')
    else:
        cd_dependencies.main(mode)


if __name__ == '__main__':
    run(*sys.argv[1:])
