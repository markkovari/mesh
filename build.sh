#!/bin/sh
# Builds demo/, pipeline/, kv/ and mesh/ into build/ with the patched Blood in toolchain/.
# Needs: wasm-ld (`brew install lld`, or BLOOD_WASM_LD), a clang with the wasm backend, wasm-tools, wac, npm,
# cargo with the wasm32-wasip2 and wasm32-unknown-unknown targets.
set -eu
cd "$(dirname "$0")"; root=$PWD; mkdir -p build
export BLOOD_TOOLCHAIN=local BLOOD_STD_STORE="$root/toolchain/std-store"
[ ! -d /opt/homebrew/opt/llvm@22/bin ] || PATH=/opt/homebrew/opt/llvm@22/bin:$PATH

component() { # package-dir entry wit-dir world
  (cd "$1" && "$root/toolchain/blood" build "$2" --release --target wasm32-unknown-unknown --emit cdylib -o "$root/build/$2.core.wasm")
  wasm-tools component embed "$3" --world "$4" "build/$2.core.wasm" -o "build/$2.embed.wasm"
  wasm-tools component new "build/$2.embed.wasm" -o "build/$2.wasm"
  rm "build/$2.embed.wasm"
}
component demo hello demo/wit app
echo "wasmtime run build/hello.wasm; wasmtime run build/pipeline.wasm"
