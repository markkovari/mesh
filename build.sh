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
component pipeline/upper upper pipeline/wit upper-world
component pipeline/app app pipeline/wit app-world
cargo build -q --release --target wasm32-wasip2 --manifest-path pipeline/source/Cargo.toml --target-dir build/target
wac compose pipeline/pipeline.wac -o build/pipeline.wasm \
  -d demo:source=build/target/wasm32-wasip2/release/source.wasm -d demo:upper=build/upper.wasm -d demo:app=build/app.wasm

component kv/blood kv kv/wit kv
mv build/kv.wasm build/kv_blood.wasm
# Not wasm32-wasip2: its std would add WASI 0.2 imports.
cargo build -q --release --target wasm32-unknown-unknown --manifest-path kv/rust/Cargo.toml --target-dir build/target
wasm-tools component new build/target/wasm32-unknown-unknown/release/kv_rust.wasm -o build/kv_rust.wasm
[ -d kv/ts/node_modules ] || npm install --prefix kv/ts --silent
(cd kv/ts && npx jco componentize kv.ts --wit ../wit --world-name kv --backend quickjs -o ../../build/kv_ts.wasm)

echo "wasmtime run build/hello.wasm; wasmtime run build/pipeline.wasm"
