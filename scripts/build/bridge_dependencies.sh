#!/usr/bin/env bash
set -euo pipefail
apt_network=(-o Acquire::Retries=1 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30)
packages=(ca-certificates clang cmake curl gcc git g++ libclang-dev libgtk-3-dev
          llvm-dev nasm ninja-build pkg-config wget)
sources=$(mktemp --suffix=.list)
trap 'unlink "$sources"' EXIT
chmod 644 "$sources"
for mirror in runner-default https://archive.ubuntu.com/ubuntu \
              https://mirrors.mit.edu/ubuntu https://mirror.math.princeton.edu/pub/ubuntu; do
  apt_source=()
  if [[ "$mirror" != runner-default ]]; then
    printf 'deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] %s %s main restricted universe multiverse\n' \
      "$mirror" jammy "$mirror" jammy-updates "$mirror" jammy-backports "$mirror" jammy-security > "$sources"
    apt_source=(-o "Dir::Etc::sourcelist=$sources" -o Dir::Etc::sourceparts=-)
  fi
  for attempt in 1 2; do
    echo "Bridge prerequisites: $mirror attempt $attempt/2"
    if sudo timeout --kill-after=10s 4m apt-get "${apt_network[@]}" "${apt_source[@]}" \
         -o APT::Update::Error-Mode=any update &&
       sudo timeout --kill-after=10s 5m apt-get "${apt_network[@]}" "${apt_source[@]}" \
         install -y --download-only "${packages[@]}"; then
      sudo apt-get "${apt_source[@]}" install -y --no-download "${packages[@]}"
      exit 0
    fi
    if [[ "$attempt" == 1 ]]; then sleep 15; fi
  done
done
echo 'Ubuntu Bridge prerequisites unavailable from all configured sources' >&2
exit 1
