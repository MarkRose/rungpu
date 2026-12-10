import os as _os
import importlib.machinery, importlib.util, types

l = importlib.machinery.SourceFileLoader(
    "rungpu",
    __import__("os").environ.get("RUNGPU")
    or str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rungpu"),
)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", l))
l.exec_module(rungpu)
_real = rungpu.time.sleep
rungpu.time.sleep = lambda s: _real(0.02)


def G(id, mem, price, cloud, avail):
    return {"id": id, "memory": mem, "availability": avail, "manufacturer": "NVIDIA", "price": {cloud: price}}


CAT = {
    "community": [
        G("NVIDIA GeForce RTX 4090", 24, 0.34, "community", "NONE"),
        G("NVIDIA GeForce RTX 3090", 24, 0.22, "community", "LOW"),
        G("NVIDIA RTX A4500", 20, 0.19, "community", "NONE"),
    ],
    "secure": [
        G("NVIDIA GeForce RTX 4090", 24, 0.89, "secure", "HIGH"),
        G("NVIDIA GeForce RTX 3090", 24, 0.50, "secure", "LOW"),
        G("NVIDIA RTX A4500", 20, 0.25, "secure", "LOW"),
    ],
}
EP = {"host": "h", "port": 1, "username": "u", "command": "x"}


def run(label, fn, expect):
    res = fn()
    print(f"{label:60} -> {res:34} {'OK' if res == expect else 'FAIL <<<< expected ' + expect}")


TRANSPORT = "direct"


def mk(gpus, cloud="any", cap=0.5, fallback=False, min_mem=0, refuse=(), wait=0, nodirect=()):
    log = {"bodies": [], "term": 0, "gets": 0}

    def api(method, path, body=None, query=None, ok=None, soft=False):
        if path == "/catalog/gpus":
            return {"gpus": CAT[query["cloud"].lower()]}
        if method == "POST" and path == "/pods":
            log["bodies"].append((body["gpu"]["id"].replace("NVIDIA ", ""), body["cloud"]))
            if (body["gpu"]["id"], body["cloud"]) in refuse:
                raise rungpu.ApiError(400, "There are no longer any instances available")
            return {"id": f"p{len(log['bodies']) - 1}"}
        if method == "GET" and path.startswith("/pods/"):
            i = int(path.split("/p")[-1])
            return {"status": "RUNNING", "ssh": {"direct": None if i in nodirect else EP}}
        if method == "POST":
            log["term"] += 1

    rungpu.api = api
    rungpu.ssh_ready = lambda ep: True
    a = types.SimpleNamespace(
        prefix="rungpu-t-",
        task="t",
        gpu=gpus,
        image="i",
        max_price=cap,
        count=1,
        cloud=cloud,
        disk=10,
        min_cuda=None,
        max_cuda=None,
        env=[],
        fallback_any=fallback,
        vendor="nvidia",
        min_mem=min_mem,
        avoid=None,
        wait_for_capacity=wait,
        poll_interval=1,
        wait=5,
        keep=False,
        ssh_grace=0,
        host_retries=2,
        no_watchdog=True,
        max_life=1,
        transport=TRANSPORT,
    )
    return a, log


def acq(a, log):
    try:
        pod, g, name, hourly = rungpu.acquire(a, rungpu.time.time(), rungpu.time.time() + a.wait_for_capacity)
        return f"{g['id'].replace('NVIDIA ','')} on {g['_cloud']} ${hourly:.2f}"
    except SystemExit as e:
        return f"exit{e.code}"


a, l = mk(["3090"])
run("any: 3090 -> cheaper cloud first (community)", lambda: acq(a, l), "GeForce RTX 3090 on community $0.22")
a, l = mk(["3090"], refuse={("NVIDIA GeForce RTX 3090", "COMMUNITY")})
run("any: community refuses -> falls to secure", lambda: acq(a, l), "GeForce RTX 3090 on secure $0.50")
a, l = mk(["4090"])
run("any: 4090 community none, secure over cap -> waits/exit4", lambda: acq(a, l), "exit4")
a, l = mk(["4090"], cap=1.0)
run("any: 4090 cap $1.00 -> rents it on secure", lambda: acq(a, l), "GeForce RTX 4090 on secure $0.89")
a, l = mk(["4090"], fallback=True, min_mem=20)
run("any + fallback-any: cheapest suitable across clouds", lambda: acq(a, l), "GeForce RTX 3090 on community $0.22")
a, l = mk(["4090"], fallback=True, min_mem=20, refuse={("NVIDIA GeForce RTX 3090", "COMMUNITY")})
run("any + fallback: then next cheapest (A4500 secure $0.25)", lambda: acq(a, l), "RTX A4500 on secure $0.25")
a, l = mk(["3090"], cloud="community")
run("cloud=community still community only", lambda: acq(a, l), "GeForce RTX 3090 on community $0.22")
a, l = mk(["3090"], cloud="secure")
run("cloud=secure still secure only", lambda: acq(a, l), "GeForce RTX 3090 on secure $0.50")
# community host with no public ip -> terminate, then use secure for the rest of the run
a, l = mk(["3090"], nodirect={0})


def cp():
    try:
        p = rungpu.create_pod(a)
        return f"{p['cloud']} {p['id']} bodies={[b[1] for b in l['bodies']]} term={l['term']}"
    except SystemExit as e:
        return f"exit{e.code}"


run("any: community host has no ip -> terminate, then secure", cp, "secure p1 bodies=['COMMUNITY', 'SECURE'] term=1")
# default transport (auto): a community host with no public ip is KEPT and used through the proxy
TRANSPORT = "auto"
a, l = mk(["3090"], nodirect={0})
import copy

orig_api = rungpu.api


def api2(method, path, body=None, query=None, ok=None, soft=False):
    r = orig_api(method, path, body, query, ok, soft)
    if method == "GET" and path.startswith("/pods/") and isinstance(r, dict):
        r["ssh"]["proxy"] = {"host": "ssh.runpod.io", "port": 22, "username": "u-1", "command": "ssh u-1@ssh.runpod.io"}
    return r


rungpu.api = api2
run(
    "auto: community host with no ip -> proxy transport, no terminate",
    lambda: (lambda p: f"{p['cloud']} {p['transport']} bodies={[b[1] for b in l['bodies']]} term={l['term']}")(
        rungpu.create_pod(a)
    ),
    "community proxy bodies=['COMMUNITY'] term=0",
)
