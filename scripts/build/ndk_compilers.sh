#!/usr/bin/env bash
set -euo pipefail
test -n "$NDK_PATH"
toolchain="$NDK_PATH/toolchains/llvm/prebuilt/linux-x86_64/bin"
test -x "$toolchain/clang" && test -x "$toolchain/clang++"
"$toolchain/clang" --version
"$toolchain/clang++" --version
