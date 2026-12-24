"""Benchmarks the mesh: deployments x body size x direction, then copies x clients, then Blood vs Rust.

Starts its own NATS server and three nodes on this machine, and stops them again.
Needs ./build.sh to have run, and nats-server, nats, k6 and wasmtime (or WASMTIME=path).
Usage: python3 mesh/bench.py OUT.csv
"""
import concurrent.futures, csv, json, os, pathlib, signal, statistics, subprocess, sys, tempfile, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
NATS, HTTP = "127.0.0.1:14250", "127.0.0.1:18050"
DEPLOYMENTS, SIZES, ROUNDS, TIME = [1, 10, 25, 50], [100, 10_000, 100_000, 500_000], 3, "1500ms"
work = pathlib.Path(tempfile.mkdtemp(prefix="mesh-bench-"))
rows = []


def nats(*args, stdin=None):
    subprocess.run(["nats", "-s", NATS, *args], stdin=stdin, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def deploy(name, app, copies):
    nats("kv", "put", "components", f"{name}.copies", str(copies))
    with open(ROOT / f"build/{app}.app.wasm", "rb") as f:
        nats("kv", "put", "components", name, stdin=f)


def status(name):
    request = urllib.request.Request(f"http://{HTTP}/", headers={"Host": f"{name}.localhost"})
    try:
        return urllib.request.urlopen(request, timeout=2).status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def wait_for(names):
    """An app that runs answers a request without a key with 400."""
    left, end = set(names), time.time() + 60
    while left:
        left = {n for n in left if status(n) != 400}
        if time.time() > end:
            sys.exit(f"not serving: {sorted(left)}")
        time.sleep(0.02)


def deploy_all(names, app, copies=1):
    start = time.time()
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: deploy(n, app, copies), names))
    wait_for(names)
    return time.time() - start


def processes():
    """pid -> (MB, CPU seconds) of every app process of this mesh."""
    found = {}
    for line in subprocess.check_output(["ps", "-axo", "pid=,rss=,time=,command="], text=True).splitlines():
        pid, rss, cpu, command = line.split(None, 3)
        if str(work) in command and " run " in command:
            minutes, seconds = cpu.rsplit(":", 1)
            found[pid] = (int(rss) / 1024, sum(int(p) * 60 ** (i + 1) for i, p in enumerate(reversed(minutes.split(":")))) + float(seconds))
    return found


def cell(table, app, names, size, op, vus, copies):
    env = dict(os.environ, APPS=",".join(names), SIZE=str(size), OP=op, VUS=str(vus), TIME=TIME, BASE=HTTP)
    run = subprocess.run(["k6", "run", "-q", str(ROOT / "mesh/bench.js")], env=env, capture_output=True, text=True)
    try:
        r = json.loads(run.stdout)
    except ValueError:
        sys.exit(f"k6 failed: {run.stderr[-1500:]}")
    if r["failed"]:
        print(f"  {r['failed']} of {r['total']} failed: {table} {app} {len(names)} apps, {op} {size} B, {vus} clients: {run.stderr[:400]}", flush=True)
    rows.append(dict(table=table, app=app, deployments=len(names), copies=copies, clients=vus, op=op, size=size, **r))


def main(out):
    children = [subprocess.Popen(["nats-server", "-a", "127.0.0.1", "-p", NATS.split(":")[1], "-js", "-sd", str(work / "js")], stderr=open(work / "nats.log", "w"))]
    try:
        time.sleep(1)
        nats("kv", "add", "bench")
        for n in range(3):
            env = dict(os.environ, NATS_ADDR=NATS, MESH_DIR=str(work / f"node{n}"), **({"HTTP": HTTP} if n == 0 else {}))
            children.append(subprocess.Popen([ROOT / "build/mesh"], env=env, stdout=subprocess.DEVNULL, stderr=open(work / f"node{n}.log", "w")))
        time.sleep(3)
        with open(ROOT / "build/gateway.wasm", "rb") as f:
            nats("kv", "put", "components", "gateway", stdin=f)

        names = []
        for count in DEPLOYMENTS:
            new = [f"a{i}" for i in range(len(names), count)]
            took = deploy_all(new, "blood")
            names += new
            time.sleep(1)
            before = processes()
            time.sleep(5)
            after = processes()
            idle = sum(after[p][1] - before[p][1] for p in after if p in before) / 5 * 100
            print(f"{count} deployments: {len(new)} new serving after {took:.1f}s, {len(after)} processes, "
                  f"{statistics.mean(m for m, _ in after.values()):.1f} MB each before load, idle CPU {idle:.1f}% of one core", flush=True)
            for _ in range(ROUNDS):
                for size in SIZES:
                    for op in ("get", "put"):
                        cell("size", "blood", names, size, op, 32, 1)
            print(f"  after load: {sum(m for m, _ in processes().values()):.0f} MB in total", flush=True)

        # Does load on many apps differ from load on one of many? Also shows drift against the first table.
        for _ in range(ROUNDS):
            cell("one-of-50", "blood", ["a0"], 100, "get", 32, 1)

        for name in names[10:]:
            nats("kv", "del", "components", name, "-f")
        deploy_all([f"r{i}" for i in range(10)], "rust")
        time.sleep(6)
        for _ in range(ROUNDS):
            for size in SIZES:
                for op in ("get", "put"):
                    for app, prefix in (("blood", "a"), ("rust", "r")):
                        cell("language", app, [f"{prefix}{i}" for i in range(10)], size, op, 32, 1)

        for copies in (1, 2, 3):
            nats("kv", "put", "components", "a0.copies", str(copies))
            time.sleep(6)
            for _ in range(ROUNDS):
                for vus in (1, 8, 32, 128):
                    cell("copies", "blood", ["a0"], 100, "get", vus, copies)
    finally:
        for child in reversed(children):
            child.send_signal(signal.SIGTERM)
            child.wait(20)
        if rows:
            with open(out, "w", newline="") as f:
                w = csv.DictWriter(f, rows[0].keys())
                w.writeheader()
                w.writerows(rows)
        print(f"logs in {work}")


main(sys.argv[1])
