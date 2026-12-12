#!/usr/bin/env bash
# Shared official Flutter 3.44 Bridge generator; callers own admission/receipts.
set -euo pipefail
: "${UPSTREAM_EXPECTED_SHA:?}" "${CARGO_EXPAND:?}" "${FRB:?}" "${BRIDGE_FLUTTER:?}"
[[ "$UPSTREAM_EXPECTED_SHA" =~ ^[0-9a-f]{40}$ && "$(git rev-parse HEAD)" == "$UPSTREAM_EXPECTED_SHA" ]] || { echo 'Bridge source mismatch' >&2; exit 1; }
[[ "$CARGO_EXPAND" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$FRB" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 1
flutter --version --machine | python3 -c 'import json,os,sys; actual=json.load(sys.stdin)["frameworkVersion"]; sys.exit(0 if actual==os.environ["BRIDGE_FLUTTER"] else "Bridge Flutter SDK mismatch")'
# Validate the exact helper and lock diff again immediately before execution,
# independently of the calling worker's earlier recipe review.
if [[ "$UPSTREAM_EXPECTED_SHA" == 7c980dfa24fedfc700df196adfe2d6db1912a7d8 || ( "$UPSTREAM_EXPECTED_SHA" == c8fcee54fa301850cbe22190e0c2dc38ba4f67bf && ( "${BUILD_CHANNEL:-}" == ci || "${BUILD_CHANNEL:-}" == stable ) ) ]]; then
  PYTHONPATH="${GITHUB_WORKSPACE:?}" python3 -c 'from pathlib import Path; from scripts.build.windows_arm64 import locked_inputs; import os; locked_inputs(Path.cwd(),os.environ["UPSTREAM_EXPECTED_SHA"])'
fi
cargo install cargo-expand --version "$CARGO_EXPAND" --locked
cargo install flutter_rust_bridge_codegen --version "$FRB" --features uuid --locked
bash .github/patches/apply_flutter_3.44_source_patches.sh
if [[ "$UPSTREAM_EXPECTED_SHA" == 7c980dfa24fedfc700df196adfe2d6db1912a7d8 || ( "$UPSTREAM_EXPECTED_SHA" == c8fcee54fa301850cbe22190e0c2dc38ba4f67bf && ( "${BUILD_CHANNEL:-}" == ci || "${BUILD_CHANNEL:-}" == stable ) ) ]]; then
  (cd flutter && flutter pub get --enforce-lockfile)
else
  (cd flutter && flutter pub get)
fi
flutter_rust_bridge_codegen --rust-input ./src/flutter_ffi.rs --dart-output ./flutter/lib/generated_bridge.dart --c-output ./flutter/macos/Runner/bridge_generated.h
cp flutter/macos/Runner/bridge_generated.h flutter/ios/Runner/bridge_generated.h
