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


def G(id, mem, price, avail, vendor="NVIDIA"):
    return {"id": id, "memory": mem, "availability": avail, "manufacturer": vendor, "price": {"community": price}}


CAT = [
    G("NVIDIA GeForce RTX 4090", 24, 0.34, "HIGH"),
    G("NVIDIA GeForce RTX 3090", 24, 0.22, "LOW"),
    G("NVIDIA RTX A4500", 20, 0.19, "LOW"),
    G("NVIDIA RTX A2000", 6, 0.12, "LOW"),
    G("NVIDIA RTX PRO 6000 Blackwell MIG 1g.24gb", 24, 0.30, "LOW"),
    G("NVIDIA H100 80GB HBM3", 80, 2.69, "LOW"),
    G("AMD Instinct MI300X", 192, 0.50, "LOW", "AMD"),
    G("NVIDIA A40", 48, 0.35, "NONE"),
]


def case(label, gpus, refuse=(), fallback=False, min_mem=0, cap=0.5, wait=0, expect=None, avail=None):
    made = []
    cat = [dict(g, availability=(avail or {}).get(g["id"], g["availability"])) for g in CAT]

    def api(method, path, body=None, query=None, ok=None, soft=False):
        if path == "/catalog/gpus":
            return {"gpus": cat}
        if method == "POST" and path == "/pods":
            gid = body["gpu"]["id"]
            if gid in refuse:
                raise rungpu.ApiError(400, '{"detail":"There are no longer any instances available"}')
            made.append(gid)
            return {"id": "p1"}

    rungpu.api = api
    a = types.SimpleNamespace(
        prefix="rungpu-t-",
        task="t",
        gpu=gpus,
        image="i",
        max_price=cap,
        count=1,
        cloud="community",
        disk=10,
        min_cuda=None,
        env=[],
        fallback_any=fallback,
        vendor="nvidia",
        min_mem=min_mem,
        avoid=None,
        wait_for_capacity=wait,
        poll_interval=1,
    )
    try:
        pod, g, name, hourly = rungpu.acquire(a, rungpu.time.time(), rungpu.time.time() + wait)
        res = g["id"].replace("NVIDIA ", "")
    except SystemExit as e:
        res = f"exit{e.code}"
    print(f"{label:46} -> {res:26} {'OK' if res == expect else 'FAIL <<<< expected ' + str(expect)}")


case("single choice in stock", ["4090"], expect="GeForce RTX 4090")
case("single choice refused -> immediate exit4", ["4090"], refuse={"NVIDIA GeForce RTX 4090"}, expect="exit4")
case(
    "ordered choices: first refused, second used",
    ["4090", "3090"],
    refuse={"NVIDIA GeForce RTX 4090"},
    expect="GeForce RTX 3090",
)
case(
    "fallback-any: cheapest suitable (>=24GB, no MIG)",
    ["4090"],
    refuse={"NVIDIA GeForce RTX 4090"},
    fallback=True,
    min_mem=24,
    expect="GeForce RTX 3090",
)
case(
    "fallback-any skips AMD/over-cap/MIG/small",
    ["4090"],
    refuse={"NVIDIA GeForce RTX 4090", "NVIDIA GeForce RTX 3090"},
    fallback=True,
    min_mem=24,
    expect="exit4",
)
case(
    "fallback-any without VRAM floor picks cheapest",
    ["4090"],
    refuse={"NVIDIA GeForce RTX 4090"},
    fallback=True,
    expect="RTX A2000",
)
case("nothing in stock, no wait -> exit4", ["A40"], expect="exit4")
case("choice over --max-price, no fallback -> exit1", ["H100"], expect="exit1")
case("choice over cap but fallback finds one", ["H100"], fallback=True, min_mem=24, expect="GeForce RTX 3090")
case(
    "waits when nothing in stock then rents",
    ["3090"],
    avail={"NVIDIA GeForce RTX 3090": "NONE"},
    wait=1,
    expect="exit4",
)
