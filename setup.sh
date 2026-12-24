#!/bin/sh
# Builds the patched Blood compiler into toolchain/; run once, before build.sh. Needs git, `blood` (https://github.com/anomalyco/blood) and llvm@22.
set -eu
cd "$(dirname "$0")"; root=$PWD
base=fc123b77 # what patches/ is against
[ ! -d /opt/homebrew/opt/llvm@22/bin ] || PATH=/opt/homebrew/opt/llvm@22/bin:$PATH
PATH=$PATH:$HOME/.blood/bin
command -v blood >/dev/null || { echo "blood is not installed"; exit 1; }
if [ ! -d blood ]; then
  git clone -q --filter=blob:none --no-checkout https://github.com/anomalyco/blood blood.new
  git -C blood.new checkout -q --detach $base
  git -C blood.new apply "$root/patches/blood-wasm-component-names.patch"
  mv blood.new blood
fi
[ ! -e toolchain ] || { echo "toolchain/ is there already; remove it to build it again"; exit 0; }
rm -rf toolchain.new; mkdir toolchain.new
(cd blood && blood build blood.drive.main -o "$root/toolchain.new/blood")
(cd blood && BLOOD_TOOLCHAIN=local BLOOD_STD_STORE=0 "$root/toolchain.new/blood" build --std-store "$root/toolchain.new/std-store")
mv toolchain.new toolchain
