"""Stage a data-only promotion for a new official release in the router checkout."""
import json
import os
from pathlib import Path
import subprocess

from scripts.release import compat_proof, stable_router
from scripts.upstream import nightly_snapshot as snapshot
from scripts.upstream.patchset_version import current
from scripts.upstream.patchsets import version_tuple


def lineage(old, new):
    """Never lose a Stable hotfix, even if development reused a revision."""
    history = old['versioning']['history']
    if new['versioning']['history'][:len(history)] != history:
        raise ValueError('Divergent versions: forward-port Stable hotfixes first')
    for field in ('id', 'status', 'baseline', 'derived_from'):
        if new.get(field) != old.get(field):
            raise ValueError('Patch lineage or policy changed')
    return new['revision'] > old['revision']


def candidate(data, root):
    version = data['version']
    if version_tuple(version) <= (1, 5, 5):
        return False
    if data['patchset'] != 'v4' or not data.get('official_release_id'):
        raise ValueError('Unsupported Stable generation or unverified release')
    sha = snapshot.check_sha(data['upstream_sha'])
    revision = snapshot.check_sha(os.environ['GITHUB_SHA'])
    record = root/'metadata'/'promotions'/(version+'.json')
    if record.exists():
        if json.loads(record.read_text())['upstream_sha'] != sha:
            raise ValueError('Previously promoted Stable tag moved')
        return False
    old = current('v4', root)
    # The calling process is disposable. Do not run Stable from this workspace
    # after loading development, even if no files changed.
    if not snapshot.main(baseline=old):
        return False
    new = current('v4', root)
    if not lineage(old, new):
        raise ValueError('Development metadata changed without a new revision')
    source = snapshot.check_sha(os.environ['NIGHTLY_PATCH_SHA'])
    proof = compat_proof.find_or_probe(data, candidate=source)
    if not proof:
        print('Waiting for exact-source candidate dry-run')
        return True
    compat_proof.verify_record(proof, sha, version, revision)
    receipt = dict(version=version, upstream_sha=sha, main_base=revision,
                   previous_hashes=old['hashes'], patch_source_sha=source,
                   patchset_version='v4.'+str(new['revision']), hashes=new['hashes'],
                   proof=proof, release_id=data['official_release_id'])
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(receipt, indent=2, sort_keys=True)+'\n')
    paths = [snapshot.PREFIX, str(record.relative_to(root))]
    subprocess.run(['git','add','-A','--',*paths], cwd=root, check=True)
    delta = snapshot.git(root, 'diff','--cached','--binary','--',*paths)
    out = root/'.work/promotion'
    out.mkdir(parents=True, exist_ok=False)
    (out/'candidate.patch').write_bytes(delta)
    (out/'receipt.json').write_bytes(record.read_bytes())
    print('Candidate ready for review. No branch, signature or release was written.')
    return True


if __name__ == '__main__':
    stable_router.verify_context()
    if os.environ.get('PATCH_PIN') != 'resolve':
        raise ValueError('Expected development resolver')
    hold = candidate(stable_router.discovery(), snapshot.ROOT)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        print('hold='+str(hold).lower(), file=output)
