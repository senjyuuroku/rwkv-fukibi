#!/bin/bash
# Builds the engine, rwkv-sim, for one target.
#
#   engine/build.sh [target]        default: the machine's own
#
# Fetches the fork's core (JSchoreels/anki at the commit in CORE_COMMIT) into engine/anki,
# applies the patches in engine/patches (each described in engine/README.md; one already
# applied is skipped, one that does not apply stops the build) and builds against it.
# Needs Rust (rustup), protoc on the PATH, and for a
# target that is not the machine's own: pip install ziglang==0.13.0 cargo-zigbuild
# (Linux and Windows targets build on Linux that way; macOS targets need a Mac).
# The result: engine/target/[<target>/]release/rwkv-sim[.exe] ($CARGO_TARGET_DIR for target/)
set -euo pipefail
cd "$(dirname "$0")"
COMMIT=$(cat CORE_COMMIT)
if [ ! -e anki/.git ]; then
  git clone -q https://github.com/JSchoreels/anki anki
fi
if [ "$(git -C anki rev-parse HEAD)" != "$COMMIT" ]; then
  git -C anki checkout -q -- .
  git -C anki clean -fdq
  git -C anki fetch -q origin "$COMMIT" || git -C anki fetch -q origin
  git -C anki checkout -q "$COMMIT"
fi
git -C anki submodule update -q --init --depth 1 ftl/core-repo ftl/qt-repo
for patch in "$PWD"/patches/*.patch; do
  [ -e "$patch" ] || continue
  if git -C anki apply --reverse --check "$patch" 2>/dev/null; then
    echo "already applied: $(basename "$patch")"
  elif git -C anki apply --check "$patch"; then
    git -C anki apply "$patch"
    echo "applied: $(basename "$patch")"
  else
    echo "does not apply to the fork at $COMMIT: $(basename "$patch")" >&2
    exit 1
  fi
done
export PROTOC_BINARY=${PROTOC_BINARY:-$(command -v protoc)}
TARGET=${1:-}
OUT=${CARGO_TARGET_DIR:-target}
if [ -z "$TARGET" ]; then
  cargo build --release
  ls -la "$OUT"/release/rwkv-sim*
elif [[ "$TARGET" == *apple-ios* ]]; then
  rustup target add "$TARGET"
  env -u MACOSX_DEPLOYMENT_TARGET IPHONEOS_DEPLOYMENT_TARGET="${IPHONEOS_DEPLOYMENT_TARGET:-17.0}" \
    cargo build --release --target "$TARGET"
  ls -la "$OUT/$TARGET/release/rwkv-sim"
elif [[ "$TARGET" == *apple* ]]; then
  rustup target add "$TARGET"
  cargo build --release --target "$TARGET"
  ls -la "$OUT/$TARGET/release/rwkv-sim"
else
  rustup target add "$TARGET"
  cargo zigbuild --release --target "$TARGET"
  ls -la "$OUT/$TARGET/release/"rwkv-sim*
fi
