import importlib.machinery, importlib.util, json, os, shutil, sys, types

S = __import__("os").environ.get("RUNGPU_TEST_TMP") or __import__("sys").exit(
    "run the tests through tests/run.sh: it sets up a fake HOME and a temp dir"
)
l = importlib.machinery.SourceFileLoader(
    "rungpu",
    __import__("os").environ.get("RUNGPU")
    or str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rungpu"),
)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", l))
l.exec_module(rungpu)
_real = rungpu.time.sleep
rungpu.time.sleep = lambda s: _real(0.05)
EP = {"host": "h", "port": 1, "username": "u", "command": "ssh x"}


def scenario(label, seq, wait, expect):
    """seq: list of events consumed per poll: 'none' (catalog NONE), 'taken' (catalog LOW but POST 400), 'ok'"""
    seq = list(seq)
    log = []

    def fake_api(method, path, body=None, query=None, ok=None, soft=False):
        if path == "/catalog/gpus":
            ev = seq[0] if seq else "none"
            return {
                "gpus": [
                    {
                        "id": "NVIDIA GeForce RTX 4090",
                        "availability": "NONE" if ev == "none" else "LOW",
                        "price": {"community": 0.34},
                    }
                ]
            }
        if method == "POST" and path == "/pods":
            ev = seq.pop(0)
            if ev == "taken":
                raise rungpu.ApiError(400, '{"detail":"There are no longer any instances available"}')
            log.append("created")
            return {"id": "p1"}
        if method == "GET" and path == "/pods/p1":
            return {"status": "RUNNING", "ssh": {"direct": EP}}
        if method == "POST":
            log.append("terminate")
            return None
        return None

    if seq and seq[0] == "none":
        pass
    # advance 'none' events once per catalog poll
    orig = fake_api

    def api(*a, **k):
        r = orig(*a, **k)
        if a[1] == "/catalog/gpus" and seq and seq[0] == "none":
            seq.pop(0)
        return r

    rungpu.api = api
    rungpu.ssh_ready = lambda ep: True
    args = types.SimpleNamespace(
        prefix="rungpu-t-",
        task="t",
        gpu="4090",
        image="i",
        max_price=0.5,
        count=1,
        cloud="community",
        disk=10,
        min_cuda=None,
        env=[],
        wait=5,
        keep=False,
        wait_for_capacity=wait,
        poll_interval=1,
        ssh_grace=0,
        host_retries=2,
        transport="direct",
        fallback_any=False,
        vendor="nvidia",
        min_mem=0,
        avoid=None,
        no_watchdog=True,
        max_life=1,
    )
    try:
        p = rungpu.create_pod(args)
        res = "created:" + p["id"]
    except SystemExit as e:
        res = f"exit{e.code}"
    print(f"{label:34} -> {res:11} {'OK' if res == expect else 'FAIL <<<<'}")


scenario("in stock immediately", ["ok"], 0, "created:p1")
scenario("out of stock, no waiting", ["none"] * 5, 0, "exit4")
scenario("out of stock x3 then available", ["none", "none", "none", "ok"], 30, "created:p1")
scenario("listed in stock but create refused", ["taken", "taken", "ok"], 30, "exit4")
scenario("never available, gives up", ["none"] * 500, 1, "exit4")


# host without direct ssh is dropped and another host is tried
def nodirect(label, hosts, expect):
    """hosts: per created pod, whether it exposes direct ssh"""
    hosts = list(hosts)
    made = []
    term = []

    def api(method, path, body=None, query=None, ok=None, soft=False):
        if path == "/catalog/gpus":
            return {"gpus": [{"id": "NVIDIA GeForce RTX 4090", "availability": "LOW", "price": {"community": 0.34}}]}
        if method == "POST" and path == "/pods":
            made.append(f"p{len(made)}")
            return {"id": made[-1]}
        if method == "GET" and path.startswith("/pods/"):
            i = int(path.split("/p")[-1])
            return {"status": "RUNNING", "ssh": {"direct": EP if hosts[i] else None}}
        if method == "POST":
            term.append(path)
            return None

    rungpu.api = api
    rungpu.ssh_ready = lambda ep: True
    args = types.SimpleNamespace(
        prefix="rungpu-t-",
        task="t",
        gpu="4090",
        image="i",
        max_price=0.5,
        count=1,
        cloud="community",
        disk=10,
        min_cuda=None,
        env=[],
        wait=5,
        keep=False,
        wait_for_capacity=0,
        poll_interval=1,
        ssh_grace=0,
        host_retries=2,
        transport="direct",
        fallback_any=False,
        vendor="nvidia",
        min_mem=0,
        avoid=None,
        no_watchdog=True,
        max_life=1,
    )
    try:
        p = rungpu.create_pod(args)
        res = f"ok:{p['id']}"
    except SystemExit as e:
        res = f"exit{e.code}"
    res += f" made={len(made)} terminated={len(term)}"
    print(f"{label:34} -> {res:34} {'OK' if res == expect else 'FAIL <<<<'}")


nodirect("2nd host has direct ssh", [False, True], "ok:p1 made=2 terminated=1")
nodirect("every host lacks direct ssh", [False, False, False, False], "exit4 made=3 terminated=3")
