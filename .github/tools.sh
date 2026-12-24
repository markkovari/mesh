#!/bin/sh
# Installs what CI needs on x86-64 Linux into ~/tools and ~/.blood/bin: tools.sh build | test | load. Each file is pinned by its SHA-256.
set -eu
to=$HOME/tools; mkdir -p "$to" "$HOME/.blood/bin"; tmp=$(mktemp -d); cd "$tmp"
get() { # sha256 url
  curl -fsSL --retry 3 -o "${2##*/}" "https://github.com/$2"
  echo "$1  ${2##*/}" | sha256sum -c --quiet
}
case $1 in
build)
  get 84c56ebaf9043debfb346ecb1e1463bfe58f95ad533884f2b26b890d7d7d91c7 anomalyco/blood/releases/download/v0.0.20/blood-0.0.20-linux-x86_64.tar.gz
  tar xzf blood-*.tar.gz -C "$HOME/.blood/bin"
  get 655b8df67d54c3ef9b52fc237c4e94bbfbb5f5f43825245cb0940a7002a9ed65 bytecodealliance/wasm-tools/releases/download/v1.262.0/wasm-tools-1.262.0-x86_64-linux.tar.gz
  tar xzf wasm-tools-*.tar.gz --strip-components=1 -C "$to"
  get 44413a0362da713548f4d7e60aa83fc1b8053edfaaf62ddbcff3f26e6c4be308 bytecodealliance/wac/releases/download/v0.12.1/wac-cli-x86_64-unknown-linux-musl
  install wac-cli-* "$to/wac"
  ;;
test)
  get 363fd1d499dd6a17b9acab8650a254f9d3581f115c0d46c8f6ad21fc98743cd1 traefik/traefik/releases/download/v3.8.3/traefik_v3.8.3_linux_amd64.tar.gz
  tar xzf traefik_*.tar.gz -C "$to" traefik
  get f18e89a0646174fef4eae3ba9f6e8bec96f277657f089f1c2e6b51d3f37b9d85 nats-io/nats-server/releases/download/v2.15.4/nats-server-v2.15.4-linux-amd64.tar.gz
  tar xzf nats-server-*.tar.gz --strip-components=1 -C "$to"
  get 89988cb2ace7f571aa284391e04f91c510c3987afb721e2743d52cea7649182c nats-io/natscli/releases/download/v0.2.3/nats-0.2.3-linux-amd64.zip
  unzip -qjo nats-0.2.3-linux-amd64.zip '*/nats' -d "$to"
  get 6b59bc85f92ad82a81390323042b20b6a3c09f8d8ded50c13da1c535d76f12b9 wasmCloud/wasmCloud/releases/download/v2.14.0/wash-x86_64-unknown-linux-gnu
  install wash-* "$to/wash"
  ;;
load)
  get 5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87 grafana/k6/releases/download/v2.4.0/k6-v2.4.0-linux-amd64.tar.gz
  tar xzf k6-*.tar.gz --strip-components=1 -C "$to"
  ;;
esac
rm -r "$tmp"
[ -z "${GITHUB_PATH:-}" ] || echo "$to" >>"$GITHUB_PATH"
