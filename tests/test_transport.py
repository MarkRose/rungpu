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
rungpu.time.sleep = lambda s: _real(0.01)
D = {"host": "192.0.2.4", "port": 99, "username": "root", "command": "ssh root@192.0.2.4 -p 99"}
P = {"host": "ssh.runpod.io", "port": 22, "username": "id-abc", "command": "ssh id-abc@ssh.runpod.io"}


def case(label, mode, has_direct, expect, proxy_ready=True, grace=0):
    pod = {"status": "RUNNING", "ssh": {"direct": D if has_direct else None, "proxy": P}}
    rungpu.api = lambda *a, **k: pod
    rungpu.ssh_ready = lambda ep: proxy_ready if ep["kind"] == "proxy" else True
    a = types.SimpleNamespace(transport=mode, wait=3, ssh_grace=grace)
    try:
        res = rungpu.await_ssh(a, "p1")["kind"]
    except rungpu.NoDirectSsh:
        res = "NoDirectSsh"
    except RuntimeError as e:
        res = "timeout"
    print(f"{label:58} -> {res:12} {'OK' if res == expect else 'FAIL <<<< expected ' + expect}")


case("auto, direct present -> direct", "auto", True, "direct")
case("auto, no direct (after grace) -> proxy", "auto", False, "proxy")
case("direct mode, no direct -> NoDirectSsh (drop the host)", "direct", False, "NoDirectSsh")
case("direct mode, direct present -> direct", "direct", True, "direct")
case("proxy mode forces proxy even when direct exists", "proxy", True, "proxy")
case("auto, no direct, proxy not ready -> keeps waiting, times out", "auto", False, "timeout", proxy_ready=False)
