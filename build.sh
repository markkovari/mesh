#!/bin/sh
# Builds demo/, pipeline/, kv/ and mesh/ into build/ with the patched Blood in toolchain/, which setup.sh makes.
# ./build.sh tests builds only what build/e2e needs, ./build.sh rest only the rest.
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
# Both halves need this one.
component kv/blood kv kv/wit kv
mv build/kv.wasm build/kv_blood.wasm
if [ "${1:-tests}" = tests ]; then
# The scheduler for wasmCloud hosts, its tests, and the app they use.
component mesh/scheduler/probe probe mesh/scheduler/probe/wit probe
(cd mesh/scheduler && "$root/toolchain/blood" build scheduler.main --release -o "$root/build/scheduler.new")
mv build/scheduler.new build/scheduler
(cd mesh/scheduler/e2e && "$root/toolchain/blood" build e2e.main --release -o "$root/build/e2e.new")
mv build/e2e.new build/e2e
fi
[ "${1:-rest}" = rest ] || exit 0

component demo hello demo/wit app
component pipeline/upper upper pipeline/wit upper-world
component pipeline/app app pipeline/wit app-world
cargo build -q --release --target wasm32-wasip2 --manifest-path pipeline/source/Cargo.toml --target-dir build/target
wac compose pipeline/pipeline.wac -o build/pipeline.wasm \
  -d demo:source=build/target/wasm32-wasip2/release/source.wasm -d demo:upper=build/upper.wasm -d demo:app=build/app.wasm

# Not wasm32-wasip2: its std would add WASI 0.2 imports.
cargo build -q --release --target wasm32-unknown-unknown --manifest-path kv/rust/Cargo.toml --target-dir build/target
wasm-tools component new build/target/wasm32-unknown-unknown/release/kv_rust.wasm -o build/kv_rust.wasm
[ -d kv/ts/node_modules ] || npm install --prefix kv/ts --silent
(cd kv/ts && npx jco componentize kv.ts --wit ../wit --world-name kv --backend quickjs -o ../../build/kv_ts.wasm)

# The mesh: NAME.app.wasm = NATS trigger + app + key-value on NATS, ready for `nats kv put components NAME`.
component kv/store store kv/store/wit kv-store
component mesh/gateway gateway mesh/wit gateway
component mesh/trigger trigger mesh/wit trigger
for n in blood rust ts; do
  wac plug "build/kv_$n.wasm" --plug build/store.wasm -o "build/kv_all_$n.wasm"
  wac plug build/trigger.wasm --plug "build/kv_all_$n.wasm" -o "build/$n.app.wasm"
done
(cd mesh/node && "$root/toolchain/blood" build node.main --release -o "$root/build/mesh.new")
mv build/mesh.new build/mesh
echo "wasmtime run build/hello.wasm; wasmtime run build/pipeline.wasm"
