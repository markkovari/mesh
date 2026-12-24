# mesh

Runs small WebAssembly components on whichever machines join a [NATS](https://nats.io) server, without Kubernetes.
You store one JSON file per app in NATS; a small scheduler keeps the right number of copies running on
[wasmCloud](https://wasmcloud.com) hosts and tells [Traefik](https://traefik.io) where they are.

The scheduler and most of the example components are written in [Blood](https://github.com/anomalyco/blood). The
components use WASI 0.3 directly, without adapters: the key-value example is 20 kB in Blood, 93 kB in Rust and 1.7 MB in
TypeScript.

**This is an experiment.** It has only been tested on two Macs and in Linux containers. Read [the limits](#limits) first.

## What it does

- Deploys, updates, rolls back and removes apps by writing to a NATS key-value bucket.
- Moves apps off a dead host, in about 6 seconds. With two copies or more, Traefik skips a frozen host after 1 to 2.
- Places copies by host labels, as a hard rule or a preference.
- Stops idle apps and starts them again on the next request; a small app then answers in about 55 ms.
- Optionally runs only files signed with a key you trust.
- Any number of schedulers may run; they need no leader.

## Build

Needs macOS on Apple silicon or x86-64 Linux (see [ci.yml](.github/workflows/ci.yml)), `git`, [`blood`](https://github.com/anomalyco/blood),
LLVM 22, `wasm-ld`, `wasm-tools`, `wac`, `npm`, and `cargo` with the targets `wasm32-wasip2` and `wasm32-unknown-unknown`.

```sh
./setup.sh   # once: builds a patched Blood compiler into toolchain/
./build.sh   # everything else, into build/
```

The patch lets Blood import and export the names that WASI 0.3 components need.

## Try it on one machine

Also needs `nats-server`, `nats`, [`wash`](https://github.com/wasmCloud/wasmCloud) 2.14, `traefik` 3.8 and Docker.
There are no logins here, so keep it on your own machine.

```sh
docker run -d --rm --name mesh-registry -p 127.0.0.1:5001:5000 registry:2
nats-server -a 127.0.0.1 -js -sd build/nats &
sleep 2
nats kv add bench    # the bucket the example app keeps its data in
wash oci push --insecure 127.0.0.1:5001/kv/blood:1 build/kv_blood.wasm

wash host --non-interactive --host-id host1 --host-name 127.0.0.1 --http-addr 127.0.0.1:8081 \
  --user-config mesh/scheduler/host.yaml --allow-insecure-registries --allow-host-loopback \
  --scheduler-nats-url nats://127.0.0.1:4222 --data-nats-url nats://127.0.0.1:4222 &

mkdir -p build/routes
traefik --entrypoints.web.address=127.0.0.1:8080 --entrypoints.metrics.address=127.0.0.1:8082 \
  --metrics.prometheus.entrypoint=metrics \
  --providers.file.directory=build/routes --providers.providersThrottleDuration=100ms &

ROUTES=build/routes/apps.yaml WAKE=127.0.0.1:8083 METRICS=127.0.0.1:8082 build/scheduler &
sleep 10
```

Deploy an app and use it:

```sh
cat > build/shop.json <<'JSON'
{
  "image": "127.0.0.1:5001/kv/blood:1",
  "copies": { "min": 0, "max": 1 },
  "idleSeconds": 60,
  "interfaces": ["http", "keyvalue"]
}
JSON
build/scheduler check build/shop.json
nats kv put apps shop < build/shop.json
sleep 3
curl -X PUT -d hello -H 'Host: shop.localhost' http://127.0.0.1:8080/greeting
curl -H 'Host: shop.localhost' http://127.0.0.1:8080/greeting
```

## Working with apps

| | |
|---|---|
| Deploy or update | `nats kv put apps NAME < NAME.json` |
| Check files, for CI | `scheduler check NAME.json ..` |
| Remove | `nats kv del apps NAME` |
| See the last 10 versions | `nats kv history apps NAME` |
| Roll back | `nats kv revert apps NAME REVISION` |
| Change the number of copies for now | `nats kv put apps NAME.copies 2` |

Only `image` is required in a file. By default an app gets one copy, HTTP only, and no outgoing network access. All
fields are described in [app.blood](mesh/scheduler/app.blood). A file with a mistake is refused, and the last good version
keeps running. Use a new tag or a digest for each version.

## Signed files

Without this, whoever can write to `apps` can run anything on your hosts.

```sh
scheduler key deploy.key                       # prints the public key
scheduler sign deploy.key shop.json > shop.signed
```

Start the scheduler with `TRUST=PUBLIC_KEY` and deploy `shop.signed` instead. Signed files must name their image by
`@sha256:`. This only helps if nobody else can command the hosts, so use the separate logins in
[nats.conf](mesh/scheduler/nats.conf).

## Limits

- **Open data:** the key-value plugin cannot log in to NATS. Whoever reaches the NATS port can read and change all apps' data.
- **Shared data:** apps are not limited to a bucket of their own.
- **No TLS** in the example configuration.
- **Deployers** can remove apps and put back older signed files.
- **Sleeping apps:** `idleSeconds` must be longer than the longest request, and a sleeping app refuses bodies over 10 MB.
- **Sleeping with several schedulers** needs clocks that agree to within a few seconds, and all schedulers of the same version. It is tested with two of them on one machine. A request that comes 2 to 6 seconds after an app fell asleep may wait a few seconds.
- **Copies do not grow with load** by themselves.

## Tests

```sh
build/e2e                      # with real hosts; needs what "Try it" needs
build/e2e places trust         # only these parts; PORTS=100 lets another run go on at the same time
build/e2e scheduler            # benchmark of the scheduler
build/e2e load history.csv     # a short load test, compared with earlier ones in the file; also needs k6
build/e2e apps out.csv         # also needs k6
```

## What is where

| | |
|---|---|
| `mesh/scheduler` | The scheduler, its tests and benchmarks |
| `mesh/place` | Which hosts get an app |
| `kv` | The same key-value app in Blood, Rust and TypeScript, and a Kubernetes deployment of it |
| `nats`, `wasi` | A small NATS client, and WASI 0.3 for Blood |
| `demo`, `pipeline` | Smaller examples, one of them streaming between Rust and Blood components |
| `mesh/node`, `mesh/gateway`, `mesh/trigger` | An earlier version that runs components in plain Wasmtime |
| `patches` | The change to the Blood compiler |

## License

[Apache-2.0](LICENSE), except for these parts of other projects:

- `patches/` contains code from [Blood](https://github.com/anomalyco/blood), copyright (c) 2026 Anomaly, under the MIT license.
- `wit/deps/wasmcloud-*` comes from [wasmCloud](https://github.com/wasmCloud/wasmCloud), under Apache-2.0.
- `wit/deps/wasi-*` comes from the [WASI specification](https://github.com/WebAssembly/WASI), copyright its contributors,
  under the [W3C Community Contributor License Agreement](https://www.w3.org/community/about/agreements/cla/).
