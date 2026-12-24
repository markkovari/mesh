#!/bin/sh
# Deploys build/kv_{blood,rust,ts}.wasm to wasmCloud on a k3d cluster of its own; run again to roll out new builds.
# Needs: docker, k3d, kubectl, helm, wash, nats. Remove everything, stored data included: k3d cluster delete bloodp3
# After losing a host, both replicas stay on the survivor until the next rollout. Spread them again with:
#   kubectl -n kv patch workloaddeployment kv-blood --type merge -p '{"spec":{"template":{"annotations":{"restartedAt":"'$(date +%s)'"}}}}'
set -eu
cd "$(dirname "$0")"
export KUBECONFIG="$PWD/kubeconfig" # never your default context
port=${PORT:-18088}; registry_port=${REGISTRY_PORT:-18055}

k3d cluster get bloodp3 >/dev/null 2>&1 || k3d cluster create bloodp3 --wait --timeout 180s \
  --kubeconfig-update-default=false --kubeconfig-switch-context=false \
  --registry-create "bloodp3-registry:127.0.0.1:$registry_port" -p "127.0.0.1:$port:80@loadbalancer"
(umask 077; k3d kubeconfig get bloodp3 > kubeconfig)

kubectl create namespace kv --dry-run=client -o yaml | kubectl apply -f -
k() { kubectl -n kv "$@"; }
k apply -f nats.yaml
k wait job/kv-bucket --for=condition=Complete --timeout=180s

helm upgrade --install wasmcloud oci://ghcr.io/wasmcloud/charts/runtime-operator --version 2.14.0 \
  --namespace wasmcloud --create-namespace -f values.yaml --wait --timeout 5m

for name in blood rust ts; do
  wasm=../../build/kv_$name.wasm; tag=$(shasum -a 256 "$wasm" | cut -c1-12)
  wash --non-interactive oci push --insecure "127.0.0.1:$registry_port/kv-$name:$tag" "$wasm"
  sed "s#NAME#$name#g; s#IMAGE#bloodp3-registry:5000/kv-$name:$tag#" workload.yaml | k apply -f -
done
k wait workloaddeployment --all --for=condition=Ready --timeout=60s || {
  kubectl -n wasmcloud logs -l wasmcloud.com/name=hostgroup --tail=50 | grep ERROR; exit 1; }
echo "http://{blood,rust,ts}.localhost:$port/{key}"
