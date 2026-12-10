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


def G(id, price, cv):  # cv: {version: available}
    avail = "LOW" if any(cv.values()) else "NONE"
    return {
        "id": id,
        "memory": 24,
        "availability": avail,
        "manufacturer": "NVIDIA",
        "price": {"community": price},
        "cudaVersions": [{"version": v, "available": b} for v, b in cv.items()],
    }


CAT = [
    G("NVIDIA OLD", 0.20, {"12.4": True, "12.6": True}),
    G("NVIDIA NEWONLY", 0.25, {"13.0": True, "13.2": True}),
    G("NVIDIA MID", 0.30, {"12.4": False, "12.8": True}),
    G("NVIDIA NOCV", 0.15, {}),
]


def case(label, gpu, min_cuda=None, max_cuda=None, fallback=False, expect=None, expect_body=None):
    seen = {}

    def api(method, path, body=None, query=None, ok=None, soft=False):
        if path == "/catalog/gpus":
            return {"gpus": CAT}
        if method == "POST" and path == "/pods":
            seen.update(body["gpu"])
            return {"id": "p1"}

    rungpu.api = api
    a = types.SimpleNamespace(
        prefix="rungpu-t-",
        task="t",
        gpu=gpu,
        image="i",
        max_price=0.5,
        count=1,
        cloud="community",
        disk=10,
        min_cuda=min_cuda,
        max_cuda=max_cuda,
        env=[],
        fallback_any=fallback,
        vendor="nvidia",
        min_mem=0,
        avoid=None,
        wait_for_capacity=0,
        poll_interval=1,
    )
    try:
        pod, g, name, hourly = rungpu.acquire(a, rungpu.time.time(), rungpu.time.time())
        res = g["id"].replace("NVIDIA ", "")
    except SystemExit as e:
        res = f"exit{e.code}"
    body_ok = expect_body is None or {k: v for k, v in seen.items() if k != "id" and k != "count"} == expect_body
    print(
        f"{label:52} -> {res:8} body={ {k:v for k,v in seen.items() if k not in ('id','count')} }  {'OK' if res == expect and body_ok else 'FAIL <<<<'}"
    )


case("no ceiling: NEWONLY rentable, no cuda fields sent", ["NEWONLY"], expect="NEWONLY", expect_body={})
case(
    "max 12.6: OLD ok, allowed=[12.4,12.6]",
    ["OLD"],
    max_cuda="12.6",
    expect="OLD",
    expect_body={"allowedCudaVersions": ["12.4", "12.6"]},
)
case("max 12.6: NEWONLY has no capacity in range -> exit4", ["NEWONLY"], max_cuda="12.6", expect="exit4")
case(
    "min 12.8 max 12.9: MID, allowed=[12.8]",
    ["MID"],
    min_cuda="12.8",
    max_cuda="12.9",
    expect="MID",
    expect_body={"allowedCudaVersions": ["12.8"]},
)
case(
    "min only: sends minCudaVersion, not allowed list",
    ["OLD"],
    min_cuda="12.4",
    expect="OLD",
    expect_body={"minCudaVersion": "12.4"},
)
case(
    "fallback-any honours the ceiling (picks OLD, skips NEWONLY)",
    ["NEWONLY"],
    max_cuda="12.6",
    fallback=True,
    expect="OLD",
    expect_body={"allowedCudaVersions": ["12.4", "12.6"]},
)
case("ceiling excludes type with no CUDA info (NOCV)", ["NOCV"], max_cuda="12.6", expect="exit4")
