"""End-to-end test of the scheduler and its app files, with real hosts. Needs the same as bench.py: python3 mesh/scheduler/test.py

The part about sleeping apps can run next to the rest: PORTS=100 python3 mesh/scheduler/test.py sleep"""
import concurrent.futures, json, os, pathlib, signal, subprocess, sys, time, urllib.error, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bench
from bench import REGISTRY, ROOT, app, code, put, routed, running, until

failed = 0


def check(what, ok):
    global failed
    failed += not ok
    print("ok  " if ok else "FAIL", what, flush=True)


def soon(what, test, limit=15):
    check(what, until(what, test, limit) is not None)


def steadily(what, test, seconds=7):
    end = time.time() + seconds
    ok = True
    while ok and time.time() < end:
        ok = test()
        time.sleep(0.1)
    check(what, ok)


def text(name, path):
    return urllib.request.urlopen(urllib.request.Request(f"http://{bench.WEB}{path}", headers={"Host": f"{name}.localhost"}), timeout=5).read().decode()


def call(name, path, body=None):
    """The status and body of a GET, or of a PUT when there is a body."""
    r = urllib.request.Request(f"http://{bench.WEB}{path}", headers={"Host": f"{name}.localhost"}, data=body, method="PUT" if body else "GET")
    try:
        with urllib.request.urlopen(r, timeout=35) as a:
            return a.status, a.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except OSError:
        return 0, b""


def ids(name):
    return sorted(k for k in bench.placements() if k.split(".", 1)[1][:-13] == name)


def restart_scheduler(**env):
    running["scheduler"].kill()
    running["scheduler"].wait()
    bench.scheduler(**env)


def tool(*args):
    return subprocess.run([ROOT / "build/scheduler", *args], capture_output=True, text=True)


def denied(user, subject, reply="", body="{}"):
    """Whether NATS refuses to take this message from this user."""
    s = bench.connect(user)
    s.sendall(f"PUB {subject} {reply} {len(body)}\r\n{body}\r\nPING\r\n".encode())
    seen = b""
    while b"PONG" not in seen:
        seen += s.recv(4096)
    s.close()
    return b"Permissions Violation" in seen


def sleeping():
    bench.push("blood:1", ROOT / "build/kv_blood.wasm")
    sleepy = lambda idle=10, **more: put([("sleepy", app("blood:1", copies={"min": 0, "max": 1}, idleSeconds=idle, **more))])
    asleep = lambda: not ids("sleepy") and "sleepy" not in routed()
    sleepy()
    time.sleep(3)
    check("an app that may sleep does not start by itself", asleep())
    body = os.urandom(300_000)
    start = time.time()
    check("a request wakes it and arrives whole", call("sleepy", "/big", body)[0] in (200, 201, 204))
    print(f"     after {time.time() - start:.2f} s")
    check("its answer comes back", call("sleepy", "/big") == (200, body))
    end, good = time.time() + 28, True
    while time.time() < end:
        good = good and call("sleepy", "/big")[0] == 200 and bool(ids("sleepy"))
        time.sleep(1)
    check("it stays awake while it is used", good)
    soon("and sleeps again when it is not", asleep, 40)
    before = (bench.work / "scheduler.log").read_text().count("start sleepy")
    with concurrent.futures.ThreadPoolExecutor(100) as pool:
        got = list(pool.map(lambda _: call("sleepy", "/big") == (200, body), range(100)))
    check("100 requests at once wake it once", all(got) and (bench.work / "scheduler.log").read_text().count("start sleepy") == before + 1)
    running["traefik"].send_signal(signal.SIGSTOP)
    steadily("nothing falls asleep while requests cannot be counted", lambda: bool(ids("sleepy")), 30)
    running["traefik"].send_signal(signal.SIGCONT)
    soon("but it does after that", asleep, 40)
    restart_scheduler()
    check("a request that comes while the scheduler starts waits", until("the door", lambda: call("sleepy", "/big") == (200, body), 10) is not None)
    soon("it sleeps once more", asleep, 40)
    put([("sleepy.copies", "0")])
    soon("0 copies turns it off for good", lambda: call("sleepy", "/big")[0] == 404)
    put([("sleepy", None), ("sleepy.copies", None)])


def everything_else():
    bench.push("probe:1", ROOT / "build/probe.wasm")
    bench.push("blood:1", ROOT / "build/kv_blood.wasm")
    http = ["http"]
    probe = lambda greeting="hi \"you\"", **more: app("probe:1", interfaces=http, environment={"GREETING": greeting, "TARGET": REGISTRY}, **more)

    put([("probe", probe())])
    soon("an app starts", lambda: code("probe", "/env") == 200)
    check("its environment arrives", text("probe", "/env") == 'hi "you"')
    check("it can reach nothing by default", code("probe", "/fetch") == 502)
    put([("probe", probe(allowedHosts=[f"http://{REGISTRY}"]))])
    soon("allowedHosts opens what it names", lambda: code("probe", "/fetch") not in (0, 404, 502))
    put([("probe", probe(allowedHosts=["http://127.0.0.1:1"]))])
    soon("and only that", lambda: code("probe", "/fetch") == 502)

    soon("older versions stop", lambda: len(ids("probe")) == 1)
    before = ids("probe")
    put([("probe", probe(allowedHosts=["http://127.0.0.1:1"], copies={"min": 1, "max": 2}))])
    steadily("changing the limits restarts nothing", lambda: ids("probe") == before and code("probe", "/env") == 200)
    put([("probe.copies", "9")])
    soon("the copy count stays within them", lambda: len(routed()["probe"]) == 2)
    steadily("even later", lambda: len(routed()["probe"]) == 2 and len(ids("probe")) == 2, 3)
    before = ids("probe")

    put([("probe", probe("new").replace("allowed", "alowed").replace('"interfaces"', '"interface"'))])
    steadily("a refused file changes nothing", lambda: code("probe", "/env") == 200 and ids("probe") == before)
    restart_scheduler()
    steadily("not even after the scheduler restarts", lambda: code("probe", "/env") == 200 and ids("probe") == before, 10)
    lost = routed()["probe"][0]
    host = f"host{lost[-1]}"
    running[host].kill()
    running[host].wait()
    soon("and the good version still moves off a dead host", lambda: lost not in routed().get("probe", [lost]) and code("probe", "/env") == 200, 20)
    bench.host(int(lost[-1]))
    put([("probe", probe("fixed"))])
    soon("a corrected file is taken", lambda: all(code("probe", "/env") == 200 and text("probe", "/env") == "fixed" for _ in range(20)))

    put([("aaa", app("blood:1", host="probe.localhost"))])
    steadily("another app cannot take its host name", lambda: text("probe", "/env") == "fixed" and not ids("aaa"))
    put([("other", app("blood:1", host="shop.localhost"))])
    soon("an app can have its own", lambda: code("shop") == 400)
    put([("other", app("blood:1", interfaces=http, host="shop.localhost"))])
    soon("a host refuses an app that uses an interface it does not list", lambda: "matching implementation was not found" in (bench.work / "scheduler.log").read_text())
    steadily("and the version before it keeps serving", lambda: code("shop") == 400, 5)

    where = lambda name: [h[-1] for h in sorted(routed().get(name, []))]
    place = lambda **more: put([("placed", app("blood:1", copies=2, interfaces=["http", "keyvalue"], **more))])
    everywhere = {"environment": "test"}
    place(hostSelector=everywhere, prefer=[{"hostgroup": "group3"}, {"hostgroup": "group1"}])
    soon("copies go to the preferred hosts", lambda: where("placed") == ["1", "3"])
    before = [i for i in ids("placed") if i.startswith("host3")]
    place(hostSelector=everywhere, prefer=[{"hostgroup": "group3"}, {"host": "host2"}])
    soon("and move when the preference does", lambda: where("placed") == ["2", "3"] and len(ids("placed")) == 2)
    check("without restarting what may stay", before and before[0] in ids("placed"))
    running["host3"].kill()
    running["host3"].wait()
    soon("a preference gives way when its host dies", lambda: where("placed") == ["1", "2"], 20)
    bench.host(3)
    soon("and holds again when it is back", lambda: where("placed") == ["2", "3"], 30)
    place(hostSelector={"hostgroup": "group2"})
    soon("a selector is a hard rule, even below the minimum", lambda: where("placed") == ["2"] and len(ids("placed")) == 1)
    place(hostSelector={"hostgroup": "nowhere"})
    steadily("a selector that fits no host stops nothing", lambda: code("placed") == 400 and where("placed") == ["2"])
    check("which is logged", "only 0 hosts will do" in (bench.work / "scheduler.log").read_text())

    # Longer than Traefik's check takes, shorter than the scheduler's: only the proxy can know.
    put([("pair", app("blood:1", copies=2, hostSelector=everywhere))])
    soon("an app runs twice", lambda: len(routed().get("pair", [])) == 2 and code("pair") == 400)
    host = f"host{routed()['pair'][0][-1]}"
    running[host].send_signal(signal.SIGSTOP)
    time.sleep(2.5)
    check("a frozen host gets no more requests", all(code("pair") == 400 for _ in range(20)) and len(routed()["pair"]) == 2)
    running[host].send_signal(signal.SIGCONT)

    check("a deployer cannot command a host", denied("deployer", "runtime.host.host1.workload.start"))
    check("nor have JetStream send a stored file to one", denied("deployer", "$JS.API.DIRECT.GET.KV_apps", "runtime.host.host1.workload.start", '{"last_by_subj":"$KV.apps.probe"}')
          and denied("deployer", "$JS.API.CONSUMER.CREATE.KV_apps"))
    check("nor write where the scheduler keeps its records", denied("deployer", "$KV.placements.host1.x"))
    check("a host can only answer", denied("host", "$KV.apps.x") and denied("host", "runtime.host.host1.workload.start"))
    s = bench.connect(None)
    s.sendall(b"PUB $KV.apps.ghost 2\r\n{}\r\nPING\r\n")
    s.recv(4096)
    s.close()

    key, other = bench.work / "key", bench.work / "other"
    public = tool("key", key).stdout.strip()
    tool("key", other)
    check("a key is private and never overwritten", key.stat().st_mode & 0o777 == 0o600 and tool("key", key).returncode != 0)
    head = urllib.request.Request(f"http://{REGISTRY}/v2/kv/probe/manifests/1", method="HEAD", headers={"Accept": "application/vnd.oci.image.manifest.v1+json"})
    image = "probe@" + urllib.request.urlopen(head).headers["Docker-Content-Digest"]

    def signed(by, name="signed", image=image, **more):
        file = bench.work / f"{name}.json"
        file.write_text(app(image, interfaces=http, **more))
        return tool("sign", by, file).stdout

    # Not "other", whose refused version is dropped now.
    running_now = lambda: [ids(name) for name in ("probe", "placed", "pair")]
    before = running_now()
    restart_scheduler(TRUST=public)
    steadily("what already runs keeps running once only signed files count", lambda: running_now() == before and code("probe", "/env") == 200, 10)
    check("a file without a login ends up elsewhere", "ghost" not in (bench.work / "scheduler.log").read_text())
    good = signed(key)
    put([("signed", good)])
    soon("a signed file is taken", lambda: code("signed", "/fetch") == 502)
    before = ids("signed")
    check("an image by tag is not signed", signed(key, "tagged", "probe:1") == "")
    for what, value in (("an unsigned file", good.split("\n", 1)[1].replace('"copies": 1', '"copies": 2')), ("another key", signed(other, copies=2)), ("a changed file", good.replace('"copies": 1', '"copies": 2'))):
        put([("signed", value)])
        time.sleep(2)
        check(f"{what} is refused", len(routed()["signed"]) == 1 and ids("signed") == before and "signed refused: not signed for signed" in (bench.work / "scheduler.log").read_text().splitlines()[-1])
    put([("elsewhere", good)])
    steadily("a file signed for one app is no good for another", lambda: not ids("elsewhere") and ids("signed") == before, 4)
    put([("signed", None), ("elsewhere", None)])
    restart_scheduler()
    soon("a removed app is gone", lambda: not ids("signed"))

    # NATS looks up at most 1024 keys at once, so a restarted scheduler has to load these in parts.
    idle = [f"idle{i}" for i in range(1500)]
    put([(name, app("blood:1", copies=0)) for name in idle])
    put([("last", app("blood:1"))])
    soon("an app starts next to 1500 idle ones", lambda: code("last") == 400)
    before = sorted(bench.placements())
    restart_scheduler()
    steadily("restarting the scheduler then stops nothing", lambda: code("probe", "/env") == 200 and code("last") == 400 and sorted(bench.placements()) == before, 12)
    put([("last", app("blood:1", copies=2))])
    soon("and it still takes changes", lambda: len(routed().get("last", [])) == 2)

    put([(name, None) for name in idle + ["last"]])
    put([("other", None), ("aaa", None), ("probe", None), ("placed", None), ("pair", None)])
    soon("removed apps are gone", lambda: not bench.placements() and not routed(), 20)


bench.up()
try:
    sleeping() if "sleep" in sys.argv else everything_else()
finally:
    print((bench.work / "scheduler.log").read_text().count("refused"), "refusals logged")
    bench.down()
sys.exit(failed != 0)
