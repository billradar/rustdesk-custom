#!/usr/bin/env bash
set -euo pipefail
sdk=$(dirname "$(dirname "$(command -v flutter)")")
patch="$PWD/${1:?prepared source}/.github/patches/flutter_3.24.4_dropdown_menu_enableFilter.diff"
git -C "$sdk" apply --check "$patch"
git -C "$sdk" apply "$patch"
