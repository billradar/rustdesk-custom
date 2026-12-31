"""Offline test data only. Never substitute this snapshot in release code."""
import hashlib
from pathlib import Path
import shutil
from unittest.mock import patch
import zipfile

from scripts.upstream import patchsets, patchset_version


# git archive --format=zip 993cc7fe65414aa8afca2941d632e708e623ea76 patchsets/v4
ARCHIVE = Path(__file__).with_name('fixtures') / 'stable-v42.zip'
SHA256 = '344569874780c23b6525a118e39c2ad3a830b071fc9009a4652ce0dd75095a61'


def use_stable_snapshot(case, root):
    """Redirect only patch inputs; keep live profile policy and real hash checks."""
    with ARCHIVE.open('rb') as stream:
        case.assertEqual(hashlib.sha256(stream.read()).hexdigest(), SHA256)
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            archive.extractall(root)
    registry = Path('metadata/patch-profiles.json')
    (root / 'metadata').mkdir()
    shutil.copyfile(patchsets.ROOT / registry, root / registry)
    case.assertEqual(patchset_version.current('v4', root)['revision'], 2)
    ctx = patch.object(patchsets, 'ROOT', root)
    ctx.start()
    case.addCleanup(ctx.stop)
