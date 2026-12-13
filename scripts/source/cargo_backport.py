"""Exact RustDesk 1.5.5 lockfile overlay, applied before shared v4 patches."""
import hashlib
from pathlib import Path
import subprocess
import sys

PATCH = Path(__file__).with_name("1.5.5-cargo.patch")
BEFORE = "27ac74a513a53266d41cb1b763c78e3a49f28048baa3680987291e30422572cc"
AFTER = "e5653c24d99c8500ca58267fa4af585f6d9fc2ad6ae619278af0d5c451d9642f"


def apply(tree):
    lock = Path(tree) / "Cargo.lock"
    def check(expected):
        if hashlib.sha256(lock.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != expected:
            raise ValueError("1.5.5 Cargo.lock digest mismatch")
    check(BEFORE)
    subprocess.run(["git", "-C", str(tree), "apply", str(PATCH)], check=True)
    check(AFTER)


if __name__ == "__main__":
    apply(sys.argv[1])
