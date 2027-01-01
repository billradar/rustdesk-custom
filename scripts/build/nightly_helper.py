"""Retry only transport failures before the pinned Windows helper checkout."""
from pathlib import Path
import re
import subprocess
import tempfile
import time

URL = 'https://github.com/rustdesk-org/RustDeskTempTopMostWindow'
STOP = re.compile(r'authenticat|permission denied|access denied|certificate|checksum|'
                  r'bad signature|corrupt|not found|cancel|\b(?:401|403|404|429)\b', re.I)
NETWORK = re.compile(r'(?:fatal: unable to access|error: RPC failed)[^\n]*'
                     r'(?:could not resolve host|connection reset by peer|connection timed out|'
                     r'operation timed out|HTTP (?:code )?50[234]\b|returned error: 50[234]\b)', re.I)


def clone(destination):
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    for attempt, delay in enumerate((15, 45, None), 1):
        with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
            tree = Path(directory) / 'helper'
            result = subprocess.run(['git', 'clone', '--no-checkout', URL, str(tree)],
                                    capture_output=True, timeout=180)
            if result.returncode == 0:
                tree.rename(destination)
                return
            detail = result.stderr.decode('utf-8', errors='replace')
            if (result.returncode != 128 or delay is None or STOP.search(detail)
                    or not NETWORK.search(detail)):
                raise SystemExit(result.returncode)
        print(f'Windows helper transfer interrupted ({attempt}/3), waiting {delay}s', flush=True)
        time.sleep(delay)


if __name__ == '__main__':
    clone(Path('.work/topmost'))
