"""End-to-end test of the scheduler and its app files, with real hosts. Needs the same as bench.py: python3 mesh/scheduler/test.py"""
import json, pathlib, signal, sys, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bench
from bench import NATS, REGISTRY, ROOT, app, code, put, routed, routes, running, until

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


def ids(name):
    return sorted(k for k in bench.placements() if k.split(".", 1)[1][:-13] == name)


def restart_scheduler():
    running["scheduler"].kill()
    running["scheduler"].wait()
    bench.spawn("scheduler", ROOT / "build/scheduler", NATS_ADDR=f"127.0.0.1:{NATS}", ROUTES=str(routes))


bench.up()
try:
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
    soon("a corrected file is taken", lambda: code("probe", "/env") == 200 and text("probe", "/env") == "fixed")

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
finally:
    print((bench.work / "scheduler.log").read_text().count("refused"), "refusals logged")
    bench.down()
sys.exit(failed != 0)
