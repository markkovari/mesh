"""Benchmarks the scheduler with three wasmCloud hosts and Traefik, all on this machine.

    python3 mesh/scheduler/bench.py scheduler [N ...]   how it copes with N apps
    python3 mesh/scheduler/bench.py apps OUT.csv        requests through the whole setup

Needs ./build.sh to have run, and nats-server, nats, k6, docker (for a registry), and wash and traefik (or WASH, TRAEFIK).
"""
import csv, hashlib, json, os, pathlib, signal, socket, statistics, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
WASH, TRAEFIK = os.environ.get("WASH", "wash"), os.environ.get("TRAEFIK", "traefik")
PORTS = int(os.environ.get("PORTS", "0"))  # added to every port, to run two at once
NATS, MONITOR = 14270 + PORTS, 14271 + PORTS
WEB, REGISTRY, WAKE, METRICS = (f"127.0.0.1:{port + PORTS}" for port in (18080, 18056, 18081, 18082))
work = pathlib.Path(tempfile.mkdtemp(prefix="sched-bench-"))
routes = work / "routes/apps.yaml"
running, hosts = {}, {}
password = lambda user: f"{user}-test"


def spawn(name, *args, **env):
    log = open(work / f"{name}.log", "a")
    running[name] = subprocess.Popen([str(a) for a in args], env=dict(os.environ, **env), stdout=log, stderr=log)


def host(n):
    home = work / f"host{n}"
    home.mkdir(exist_ok=True)
    url = f"nats://127.0.0.1:{NATS}"
    spawn(f"host{n}", WASH, "host", "--non-interactive", "--host-id", f"host{n}", "--host-name", "127.0.0.1", "--host-group", f"group{n}", "--environment", "test", "--user-config", work / "host.yaml",
          "--http-addr", f"127.0.0.1:{18090 + PORTS + n}", "--allow-insecure-registries", "--allow-host-loopback", "--scheduler-nats-url", url, "--scheduler-nats-user", "host", "--scheduler-nats-password-file", work / "host.password", "--data-nats-url", url, HOME=str(home))


def scheduler(**env):
    spawn("scheduler", ROOT / "build/scheduler", NATS_ADDR=f"127.0.0.1:{NATS}", NATS_USER="scheduler", NATS_PASSWORD=password("scheduler"), **dict(dict(ROUTES=str(routes), WAKE=WAKE, METRICS=METRICS), **env))


def up():
    (work / "routes").mkdir()
    config = (ROOT / "mesh/scheduler/host.yaml").read_text().replace("4222", str(NATS))
    (work / "host.yaml").write_text(config)
    subprocess.run(["docker", "run", "-d", "--rm", "--name", f"sched-bench-registry-{PORTS}", "-p", f"{REGISTRY}:5000", "registry:2"], check=True, stdout=subprocess.DEVNULL)
    (work / "host.password").write_text(password("host"))
    spawn("nats", "nats-server", "-c", ROOT / "mesh/scheduler/nats.conf", "-a", "127.0.0.1", "-p", NATS, "-m", MONITOR, "-sd", work / "js",
          **{f"{u.upper()}_PASSWORD": password(u) for u in ("deployer", "scheduler", "host", "operator", "apps")})
    time.sleep(1.5)
    subprocess.run(["nats", "-s", f"127.0.0.1:{NATS}", "kv", "add", "bench"], check=True, stdout=subprocess.DEVNULL)
    spawn("traefik", TRAEFIK, f"--entrypoints.web.address={WEB}", f"--providers.file.directory={work}/routes", "--providers.providersThrottleDuration=100ms", "--log.level=ERROR",
          f"--entrypoints.metrics.address={METRICS}", "--metrics.prometheus.entrypoint=metrics")
    scheduler()
    time.sleep(1.5)
    for n in (1, 2, 3):
        host(n)
    time.sleep(5)


def down():
    for name in reversed(list(running)):
        running[name].terminate()
        try:
            running[name].wait(15)
        except subprocess.TimeoutExpired:
            running[name].kill()
    subprocess.run(["docker", "rm", "-f", f"sched-bench-registry-{PORTS}"], stdout=subprocess.DEVNULL)
    print(f"logs in {work}")


def push(tag, wasm):
    subprocess.run([WASH, "oci", "push", "--insecure", f"{REGISTRY}/kv/{tag}", str(wasm)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def app(image, copies=1, interfaces=("http", "keyvalue"), **more):
    """The file for one app."""
    return json.dumps(dict(image=f"{REGISTRY}/kv/{image}", copies=copies, interfaces=interfaces, **more))


def connect(user="deployer"):
    s = socket.create_connection(("127.0.0.1", NATS))
    s.sendall(b"CONNECT " + json.dumps(dict(headers=True, verbose=False, **(dict(user=user, **{"pass": password(user)}) if user else {}))).encode() + b"\r\n")
    return s


def put(entries):
    """Many keys at once, over one connection; a value of None deletes."""
    s = connect()
    for key, value in entries:
        if value is None:
            head = b"NATS/1.0\r\nKV-Operation: DEL\r\n\r\n"
            s.sendall(f"HPUB $KV.apps.{key} {len(head)} {len(head)}\r\n".encode() + head + b"\r\n")
        else:
            s.sendall(f"PUB $KV.apps.{key} {len(value)}\r\n{value}\r\n".encode())
    s.sendall(b"PING\r\n")
    seen = b""
    while b"PONG" not in seen:
        seen += s.recv(4096)
    s.close()


def routed():
    """App name to the hosts it is routed to."""
    try:
        services = json.loads(routes.read_text()).get("http", {}).get("services", {})
    except (FileNotFoundError, ValueError):
        return {}
    return {name: [u["url"] for u in s["loadBalancer"]["servers"]] for name, s in services.items() if "loadBalancer" in s and "." not in name}


def until(what, test, limit=90):
    start = time.time()
    while not test():
        if time.time() - start > limit:
            print(f"  gave up waiting for {what} after {limit}s", flush=True)
            return None
        time.sleep(0.02)
    return time.time() - start


def code(name, path="/"):
    try:
        return urllib.request.urlopen(urllib.request.Request(f"http://{WEB}{path}", headers={"Host": f"{name}.localhost"}), timeout=2).status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def usage(name):
    out = subprocess.check_output(["ps", "-o", "rss=,time=", "-p", str(running[name].pid)], text=True).split()
    seconds = sum(float(p) * 60 ** i for i, p in enumerate(reversed(out[1].split(":"))))
    return int(out[0]) / 1024, seconds


def messages():
    return json.load(urllib.request.urlopen(f"http://127.0.0.1:{MONITOR}/varz"))["in_msgs"]


def placements():
    # An empty bucket is a sentence, not a key.
    return [w for w in subprocess.run(["nats", "-s", f"127.0.0.1:{NATS}", "--user", "operator", "--password", password("operator"), "kv", "ls", "placements"], capture_output=True, text=True).stdout.split() if "." in w]


def show(seconds):
    return "failed" if seconds is None else f"{seconds:.1f}s"


def bench_scheduler(counts):
    push("blood:1", ROOT / "build/kv_blood.wasm")
    push("blood:2", ROOT / "build/kv_rust.wasm")
    image = lambda tag: app(f"blood:{tag}")
    have = 0
    for n in counts:
        put([(f"a{i}", image(1)) for i in range(have, n)])
        deploy = until("deploy", lambda: len(routed()) == n)
        have = n
        time.sleep(4)
        cpu, sent, start = usage("scheduler")[1], messages(), time.time()
        time.sleep(6)
        took = time.time() - start
        idle, traffic = (usage("scheduler")[1] - cpu) / took * 100, (messages() - sent) / took
        ones = []
        for i in range(5):
            start = time.time()
            put([(f"one{i}", image(1))])
            until("one", lambda: code(f"one{i}") == 400)
            ones.append(time.time() - start)
        put([(f"one{i}", None) for i in range(5)])
        until("one removed", lambda: len(routed()) == n)
        time.sleep(4)
        moved = sum(f"http://127.0.0.1:{18093 + PORTS}" in urls for urls in routed().values())
        running["host3"].kill()
        running["host3"].wait()
        failover = until("failover", lambda: len(r := routed()) == n and not any(f"http://127.0.0.1:{18093 + PORTS}" in urls for urls in r.values()))
        host(3)
        back = until("rebalance", lambda: sum(f"http://127.0.0.1:{18093 + PORTS}" in u and len(u) == 1 for u in routed().values()) == moved)
        time.sleep(4)
        print(f"{n} apps: {show(deploy)} to deploy the last {n - (counts[counts.index(n) - 1] if counts.index(n) else 0)}; one more app answers after "
              f"{statistics.median(ones):.2f}s (max {max(ones):.2f}); host lost with {moved} apps, rerouted after {show(failover)}, back in place after {show(back)}; "
              f"idle scheduler {idle:.1f}% of a core, {usage('scheduler')[0]:.0f} MB, {traffic:.0f} NATS msg/s; hosts {[round(usage(f'host{h}')[0]) for h in (1, 2, 3)]} MB", flush=True)
    old = set(placements())
    put([(f"a{i}", image(2)) for i in range(have)])
    updated = until("update", lambda: len(p := placements()) == have and not old & set(p))
    print(f"all {have} apps updated, old versions gone after {show(updated)}", flush=True)
    put([(f"a{i}", None) for i in range(have)])
    print(f"all removed after {show(until('removal', lambda: not routed()))}", flush=True)


def bench_apps(out):
    rows = []

    def cell(table, label, names, size, op, vus, base=WEB):
        env = dict(os.environ, APPS=",".join(names), SIZE=str(size), OP=op, VUS=str(vus), TIME="1500ms", BASE=base)
        run = subprocess.run(["k6", "run", "-q", str(ROOT / "mesh/bench.js")], env=env, capture_output=True, text=True)
        try:
            rows.append(dict(table=table, label=label, clients=vus, op=op, size=size, **json.loads(run.stdout)))
        except ValueError:
            sys.exit(f"k6 failed: {run.stderr[-1000:]}")

    def deploy(names, image, copies=1):
        put([(n, app(image, copies)) for n in names])
        until("deploy", lambda: all(len(routed().get(n, [])) == copies for n in names))
        time.sleep(1)

    memory = lambda: sum(usage(f"host{h}")[0] for h in (1, 2, 3))
    for lang in ("blood", "rust", "ts"):
        push(f"{lang}:1", ROOT / f"build/kv_{lang}.wasm")
    try:
        # Real apps differ; the same component 50 times shares its compiled code.
        base = memory()
        names = [f"m{i}" for i in range(50)]
        deploy(names, "blood:1")
        print(f"hosts: {base:.0f} MB empty, {memory():.0f} MB with 50 copies of one component", end="", flush=True)
        put([(n, None) for n in names])
        until("removal", lambda: not routed())
        wasm = (ROOT / "build/kv_blood.wasm").read_bytes()
        for i in range(50):
            file = work / "unique.wasm"
            section = b"\x04uniq" + hashlib.sha256(str(i).encode()).digest()
            file.write_bytes(wasm + b"\x00" + bytes([len(section)]) + section)
            push(f"unique{i}:1", file)
        for h in (1, 2, 3):
            running[f"host{h}"].terminate()
            running[f"host{h}"].wait(15)
            host(h)
        time.sleep(5)
        base = memory()
        put([(n, app(f"unique{i}:1")) for i, n in enumerate(names)])
        until("deploy", lambda: len(routed()) == 50)
        print(f"; {base:.0f} MB empty, {memory():.0f} MB with 50 different ones", flush=True)
        put([(n, None) for n in names])
        until("removal", lambda: not routed())

        names = []
        for count in (1, 10, 50):
            new = [f"a{i}" for i in range(len(names), count)]
            deploy(new, "blood:1")
            names += new
            for _ in range(3):
                for size in (100, 100_000, 500_000):
                    for op in ("get", "put"):
                        cell("size", f"{count} apps", names, size, op, 32)

        for lang in ("rust", "ts"):
            deploy([f"{lang}{i}" for i in range(10)], f"{lang}:1")
        for _ in range(3):
            for size in (100, 100_000):
                for op in ("get", "put"):
                    for lang, prefix in (("blood", "a"), ("rust", "rust"), ("ts", "ts")):
                        cell("language", lang, [f"{prefix}{i}" for i in range(10)], size, op, 32)

        for copies in (1, 2, 3):
            deploy(["a0"], "blood:1", copies)
            if copies == 1:
                direct = routed()["a0"][0].removeprefix("http://") if hasattr(str, "removeprefix") else routed()["a0"][0][7:]
            for _ in range(3):
                for vus in (1, 8, 32, 128):
                    cell("copies", f"{copies} copies", ["a0"], 100, "get", vus)
                if copies == 1:
                    for vus in (1, 32):
                        cell("copies", "1 copy, no proxy", ["a0"], 100, "get", vus, direct)
    finally:
        if rows:
            with open(out, "w", newline="") as f:
                w = csv.DictWriter(f, rows[0].keys())
                w.writeheader()
                w.writerows(rows)
    cells = {}
    for r in rows:
        cells.setdefault((r["table"], r["label"], r["clients"], r["op"], r["size"]), []).append(r)
    for key, rs in cells.items():
        print(*key, "|", round(statistics.median(r["rps"] for r in rs)), "rps", [round(r["rps"]) for r in rs],
              f"median {statistics.median(r['med'] for r in rs):.2f} ms, p99 {statistics.median(r['p99'] for r in rs):.1f} ms, failed {sum(r['failed'] for r in rs)}/{sum(r['total'] for r in rs)}")


if __name__ == "__main__":
    up()
    try:
        if sys.argv[1] == "scheduler":
            bench_scheduler([int(n) for n in sys.argv[2:]] or [10, 100, 300, 900])
        else:
            bench_apps(sys.argv[2])
    finally:
        down()
