"""Retry only the reviewed NASM ZIP download. Preserve upstream digest and install."""

ARCHIVE = "nasm-2.16.03-macosx.zip"
PATH = "/pub/nasm/releasebuilds/2.16.03/macosx/" + ARCHIVE
SHA = "0d29bcd8a5fc617333f4549c7c1f93d1866a4a0915c40359e0a8585bb1a5aa75"


def resilient(script):
    original = "wget https://www.nasm.us" + PATH
    if original not in script.splitlines():
        return script
    check = f'echo "{SHA}  {ARCHIVE}" | shasum -a 256 -c -'
    if check not in script.splitlines() or script.count(original) != 1:
        raise ValueError("NASM archive verification changed")
    fetch = f"""(
  set -eu
  archive={ARCHIVE}
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  for host in www.nasm.us nasm.us; do
    if curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 --retry-all-errors \\
        --connect-timeout 12 --max-time 60 "https://$host{PATH}" -o "$tmp"; then
      echo "{SHA}  $tmp" | shasum -a 256 -c -
      mv "$tmp" "$archive"
      exit 0
    fi
  done
  echo 'INFRASTRUCTURE: NASM download unavailable' >&2
  exit 1
)"""
    return script.replace(original, fetch)
