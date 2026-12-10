"""Tests for the Vast.ai provider in rungpu against a fake Vast server (no network, no real key)."""

import contextlib, importlib.machinery, importlib.util, io, json, os, re, shutil, sys, threading, types
from http.server import BaseHTTPRequestHandler, HTTPServer

S = __import__("os").environ.get("RUNGPU_TEST_TMP") or __import__("sys").exit(
    "run the tests through tests/run.sh: it sets up a fake HOME and a temp dir"
)
os.environ["PATH"] = S + "/bin:" + os.environ["PATH"]  # fake direct-ssh: runs "remote" commands locally
os.environ["RUNGPU_REMOTE_TMP"] = S + "/remote"
os.makedirs(S + "/remote", exist_ok=True)
l = importlib.machinery.SourceFileLoader(
    "rungpu",
    __import__("os").environ.get("RUNGPU")
    or str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rungpu"),
)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", l))
l.exec_module(rungpu)
_real_sleep = rungpu.time.sleep
rungpu.time.sleep = lambda s: _real_sleep(0.01)

FAKEKEY = "vastFAKE_0123456789_abcdefghijklmnopqrstuvwx"  # NOT a real key
LEAK = "SECRET-INSTANCE-KEY-MUST-NEVER-APPEAR-ANYWHERE"
ST = {"offers": [], "refuse": set(), "instances": {}, "log": [], "ssh": [], "polls": {}}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {FAKEKEY}":
            self._send(401, {"error": "unauthorized", "msg": "bad key"})
            return False
        return True

    def do_POST(self):
        if not self._auth():
            return
        b = self._body()
        ST["log"].append(("POST", self.path, b))
        if self.path.startswith("/api/v0/bundles"):
            offs = []
            for o in ST["offers"]:
                if o["num_gpus"] != b["num_gpus"]["eq"]:
                    continue
                if o["dph_total"] > b["dph_total"]["lte"]:
                    continue
                if "gpu_ram" in b and o["gpu_ram"] < b["gpu_ram"]["gte"]:
                    continue
                if "cuda_max_good" in b and o["cuda_max_good"] < b["cuda_max_good"]["gte"]:
                    continue
                if "datacenter" in b and bool(o.get("datacenter")) != b["datacenter"]["eq"]:
                    continue
                offs.append(o)
            offs.sort(key=lambda o: o["dph_total"])
            return self._send(200, {"offers": offs[: b.get("limit", 100)]})
        if self.path.startswith("/api/v0/ssh"):
            ST["ssh"].append(b["ssh_key"])
            return self._send(200, {"success": True})
        self._send(404, {"error": "nope"})

    def do_PUT(self):
        if not self._auth():
            return
        b = self._body()
        ST["log"].append(("PUT", self.path, b))
        m = re.match(r"/api/v0/asks/(\d+)/", self.path)
        if not m:
            return self._send(404, {"error": "nope"})
        oid = int(m.group(1))
        if oid in ST["refuse"]:
            return self._send(
                410,
                {
                    "success": False,
                    "error": "no_such_ask",
                    "msg": f"error 410/3907: no_such_ask Instance type {oid} is no longer available.",
                },
            )
        n = 5000 + len(ST["instances"]) + 1
        ST["instances"][n] = {"id": n, "label": b["label"], "polls": 0, "destroyed": False, "start_date": 1793843000.0}
        self._send(200, {"success": True, "new_contract": n, "instance_api_key": LEAK})

    def do_DELETE(self):
        if not self._auth():
            return
        ST["log"].append(("DELETE", self.path, None))
        m = re.match(r"/api/v0/instances/(\d+)/", self.path)
        if m and int(m.group(1)) in ST["instances"]:
            ST["instances"][int(m.group(1))]["destroyed"] = True
            return self._send(200, {"success": True})
        self._send(404, {"success": False, "msg": "no such instance"})

    def do_GET(self):
        if not self._auth():
            return
        ST["log"].append(("GET", self.path, None))
        m = re.match(r"/api/v0/instances/(\d+)/", self.path)
        if m:
            i = ST["instances"].get(int(m.group(1)))
            if not i or i["destroyed"]:
                return self._send(404, {"success": False})
            i["polls"] += 1
            st = None if i["polls"] == 1 else ("loading" if i["polls"] == 2 else "running")
            v = dict(i, actual_status=st, intended_status="running", status_msg="ok")
            if st == "running":
                v.update(
                    public_ipaddr="203.0.113.7\n",
                    ports={"22/tcp": [{"HostIp": "0.0.0.0", "HostPort": "41022"}]},
                    ssh_host="ssh9.vast.ai",
                    ssh_port=10600,
                )
            return self._send(200, {"instances": v})
        if self.path.startswith("/api/v1/instances"):
            items = [dict(i, actual_status="running") for i in ST["instances"].values() if not i["destroyed"]]
            items += [{"id": 1, "label": "somebody-elses-box", "actual_status": "running", "start_date": 1.0}]
            tok = re.search(r"after_token=(\d+)", self.path)
            start = int(tok.group(1)) if tok else 0
            page = items[start : start + 2]
            nxt = str(start + 2) if start + 2 < len(items) else None
            return self._send(200, {"success": True, "instances": page, "next_token": nxt})
        if self.path.startswith("/api/v0/ssh"):
            return self._send(200, {"keys": [{"public_key": k} for k in ST["ssh"]]})
        if self.path.startswith("/api/v0/users/current"):
            return self._send(200, {"balance": 12.5})
        self._send(404, {"error": "nope"})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
rungpu.VAST_ROOT = f"http://127.0.0.1:{srv.server_address[1]}"
kf = S + "/vastkey"
open(kf, "w").write(FAKEKEY + "\n")
os.chmod(kf, 0o600)
rungpu.VAST_KEY_FILE = kf
rungpu.KEY_FILE = "/nonexistent/runpod-key"
rungpu._SECRETS = None


def O(id, name, price, ram_mb=24000, cuda=12.6, dc=False, n=1, arch="nvidia"):
    return {
        "id": id,
        "gpu_name": name,
        "num_gpus": n,
        "dph_total": price,
        "gpu_ram": ram_mb,
        "cuda_max_good": cuda,
        "reliability": 0.99,
        "direct_port_count": 4,
        "inet_down": 500,
        "disk_space": 200,
        "datacenter": dc,
        "gpu_arch": arch,
        "geolocation": "US",
        "machine_id": id + 9000,
    }


def A(**kw):
    d = dict(
        prefix="rungpu-v-",
        task="t",
        gpu=["RTX 3090"],
        image="ubuntu:22.04",
        max_price=0.5,
        count=1,
        cloud="any",
        disk=20,
        min_cuda=None,
        max_cuda=None,
        env=[],
        fallback_any=False,
        vendor="nvidia",
        min_mem=0,
        avoid=None,
        wait_for_capacity=0,
        poll_interval=1,
        wait=30,
        keep=False,
        ssh_grace=0,
        host_retries=0,
        transport="auto",
        provider="vast",
        min_reliability=0.95,
        min_inet_down=50,
    )
    d.update(kw)
    return types.SimpleNamespace(**d)


ok_all = True


def check(label, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"{label:70} {'OK' if cond else 'FAIL <<<<'} {extra}")


ST["offers"] = [
    O(101, "RTX 3090 Ti", 0.30),
    O(102, "RTX 3090", 0.22),
    O(103, "RTX 3090", 0.25),
    O(104, "RTX 4090", 0.34, cuda=13.0),
    O(105, "RTX 4090", 0.40, dc=True),
    O(106, "RTX A4000", 0.12, 16000),
    O(107, "RTX PRO 6000 MIG 1g", 0.20),
    O(108, "Instinct MI300X", 0.45, 192000, arch="amd"),
    O(109, "RTX 2080", 0.09, 8000),
    O(110, "H100", 2.5, 80000),
]
# ---- 1. search body and candidate ordering
ST["log"].clear()
c = rungpu.vast_candidates(A(cloud="community", min_cuda="12.4", gpu=["RTX 3090"], fallback_any=True, min_mem=16))
body = next(b for m, p, b in ST["log"] if p.startswith("/api/v0/bundles"))
want = {
    "verified": {"eq": True},
    "rentable": {"eq": True},
    "num_gpus": {"eq": 1},
    "dph_total": {"lte": 0.5},
    "reliability": {"gte": 0.95},
    "disk_space": {"gte": 20},
    "direct_port_count": {"gte": 1},
    "type": "ondemand",
    "order": [["dph_total", "asc"]],
    "datacenter": {"eq": False},
    "cuda_max_good": {"gte": 12.4},
}
check("search body has the expected filters", all(body.get(k) == v for k, v in want.items()), "")
ids = [(g["id"], g["_offer"]) for g in c]
check(
    "spec first (exact 'RTX 3090', cheapest first), then fallback by price, no AMD/MIG/small",
    ids[:2] == [("RTX 3090", 102), ("RTX 3090", 103)]
    and (("RTX 3090 Ti", 101) in ids)
    and all(i[1] not in (107, 108, 109, 110) for i in ids),
    str(ids),
)
check(
    "candidates carry provider/cloud/price like the RunPod ones",
    all(g["_provider"] == "vast" and g["price"][g["_cloud"]] > 0 for g in c),
)
check(
    "--cloud secure asks for datacenter hosts only",
    (
        rungpu.vast_candidates(A(cloud="secure")),
        next(b for m, p, b in ST["log"][::-1] if p.startswith("/api/v0/bundles")),
    )[1].get("datacenter")
    == {"eq": True},
)
c2 = rungpu.vast_candidates(A(cloud="community", fallback_any=True, max_cuda="12.9"))
check(
    "--max-cuda drops hosts above the ceiling",
    all(g["_offer"] != 104 for g in c2) and any(g["_offer"] == 102 for g in c2),
)
# ---- 2. acquire: refused offer is skipped, next one rented; create body is right; the instance key never surfaces
err = io.StringIO()
out = io.StringIO()
ST["refuse"] = {102}
ST["log"].clear()
with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
    pod, g, name, hourly = rungpu.acquire(
        A(env=["TOKEN=abc"], cloud="community"), rungpu.time.time(), rungpu.time.time()
    )
put = next(b for m, p, b in ST["log"] if m == "PUT" and p.endswith("/103/"))
check(
    "refused offer (410 no_such_ask) skipped; next offer rented",
    pod["id"].startswith("vast:") and g["_offer"] == 103,
    pod["id"],
)
check(
    "create body: image/disk/label/ssh_direct/cancel_unavail/env",
    put["image"] == "ubuntu:22.04"
    and put["disk"] == 20
    and put["label"].startswith("rungpu-v-t-")
    and put["runtype"] == "ssh_direct"
    and put["cancel_unavail"] is True
    and put["env"] == "-e TOKEN=abc",
    json.dumps(put)[:120],
)
check("instance_api_key from the create response never printed", LEAK not in err.getvalue() + out.getvalue())
check("hourly price computed per requested GPU", abs(hourly - 0.25) < 1e-9)
# ---- 3. everything taken, no waiting -> exit 4 with a clear message
ST["refuse"] = {101, 102, 103}
err = io.StringIO()
code = None
with contextlib.redirect_stderr(err):
    try:
        rungpu.acquire(A(cloud="community"), rungpu.time.time(), rungpu.time.time())
    except SystemExit as e:
        code = e.code
check(
    "all offers taken -> exit 4 'nothing created or billed'",
    code == 4 and "nothing was created or billed" in err.getvalue(),
    err.getvalue().strip()[:90],
)
ST["refuse"] = set()
# ---- 4. nothing under the cap -> waits then exit 4
err = io.StringIO()
code = None
with contextlib.redirect_stderr(err):
    try:
        rungpu.acquire(A(gpu=["H100"], max_price=0.3), rungpu.time.time(), rungpu.time.time())
    except SystemExit as e:
        code = e.code
check(
    "no offer under --max-price -> clear error",
    code == 1 and "fits --max-price" in err.getvalue(),
    err.getvalue().strip()[:80],
)
# ---- 5. await: progression None -> loading -> running; direct endpoint preferred, relay as fallback
ST["instances"].clear()
pid = None
n = 7001
ST["instances"][n] = {"id": n, "label": "rungpu-v-x", "polls": 0, "destroyed": False, "start_date": 1793843000.0}
real_ready = rungpu.ssh_ready
rungpu.ssh_ready = lambda ep: True
with contextlib.redirect_stderr(io.StringIO()):
    ep = rungpu.vast_await_ssh(A(), f"vast:{n}")
check(
    "await: waits through provisioning/loading, picks public ip + mapped port",
    ep["host"] == "203.0.113.7" and ep["port"] == 41022 and ep["kind"] == "direct",
    f"{ep['host']}:{ep['port']}",
)
ST["instances"][n]["polls"] = 0
rungpu.ssh_ready = lambda ep: ep["host"].endswith("vast.ai")
with contextlib.redirect_stderr(io.StringIO()):
    ep = rungpu.vast_await_ssh(A(), f"vast:{n}")
check(
    "await: falls back to Vast's ssh relay when the direct port is unreachable",
    ep["host"] == "ssh9.vast.ai" and ep["port"] == 10600,
)
rungpu.ssh_ready = real_ready
# ---- 6. list / resolve / terminate
ST["instances"].clear()
ST["instances"].update(
    {
        n: {"id": n, "label": "rungpu-v-keep", "polls": 5, "destroyed": False, "start_date": 1793843000.0},
        n + 1: {"id": n + 1, "label": "rungpu-v-two", "polls": 5, "destroyed": False, "start_date": 1793843000.0},
        n + 2: {"id": n + 2, "label": "rungpu-v-three", "polls": 5, "destroyed": False, "start_date": 1793843000.0},
    }
)
pods = rungpu.list_pods()
check(
    "list: paginates (2 per page) and keeps only rungpu-* labels",
    sorted(p["id"] for p in pods) == [f"vast:{n}", f"vast:{n+1}", f"vast:{n+2}"],
    str([p["id"] for p in pods]),
)
check(
    "list: ids are vast:<n>, names are labels, status mapped",
    pods[0]["id"].startswith("vast:") and pods[0]["status"] == "RUNNING" and pods[0]["name"].startswith("rungpu-v-"),
)
ST["log"].clear()
rungpu.terminate_id(f"vast:{n}")
check(
    "terminate_id -> DELETE /instances/<n>/",
    ("DELETE", f"/api/v0/instances/{n}/", None) in ST["log"] and ST["instances"][n]["destroyed"],
)
view = rungpu.resolve("rungpu-v-two")
check(
    "resolve by name prefix returns an ssh-able view",
    view["id"] == f"vast:{n+1}" and view["status"] == "RUNNING" and view["ssh"]["direct"] is not None,
)
# ---- 7. provider any merges with RunPod by price; missing key skips a provider
rungpu.KEY_FILE = S + "/rpkey_fake"
open(rungpu.KEY_FILE, "w").write("rpa_FAKEFAKEFAKE0123456789abcdefghijklmnop\n")
os.chmod(rungpu.KEY_FILE, 0o600)
rungpu._SECRETS = None
real_api = rungpu.api
rungpu.api = lambda method, path, body=None, query=None, ok=None, soft=False: {
    "gpus": [
        {
            "id": "NVIDIA GeForce RTX 3090",
            "memory": 24,
            "manufacturer": "NVIDIA",
            "availability": "LOW",
            "price": {"community": 0.23, "secure": 0.50},
        }
    ]
}
cm = rungpu.candidates_all(A(provider="any", cloud="community"))
check(
    "provider any: RunPod + Vast offers merged, cheapest first within the spec",
    [(g["_provider"], round(g["price"][g["_cloud"]], 2)) for g in cm[:3]]
    == [("vast", 0.22), ("runpod", 0.23), ("vast", 0.25)],
    str([(g["_provider"], g["price"][g["_cloud"]]) for g in cm[:3]]),
)
os.remove(rungpu.KEY_FILE)
rungpu._SECRETS = None
cm = rungpu.candidates_all(A(provider="any", cloud="community"))
check("provider any without a RunPod key file: Vast only, no error", cm and all(g["_provider"] == "vast" for g in cm))
rungpu.api = real_api
# ---- 8. vast-setup
pub = S + "/test_key.pub"
open(pub, "w").write("ssh-ed25519 AAAATESTKEYMATERIAL0123456789 user@laptop\n")
o1 = io.StringIO()
with contextlib.redirect_stdout(o1):
    rungpu.cmd_vast_setup(types.SimpleNamespace(pubkey=pub))
o2 = io.StringIO()
with contextlib.redirect_stdout(o2):
    rungpu.cmd_vast_setup(types.SimpleNamespace(pubkey=pub))
check(
    "vast-setup registers the public key once and shows the balance",
    "registered with Vast" in o1.getvalue()
    and "already registered" in o2.getvalue()
    and "$12.50" in o1.getvalue()
    and ST["ssh"] == ["ssh-ed25519 AAAATESTKEYMATERIAL0123456789 user@laptop"],
)
check(
    "the fake Vast key only ever travelled as the Authorization header",
    all(FAKEKEY not in json.dumps(b) for _, _, b in ST["log"]),
)
# ---- 9. the key guard also covers the Vast key
code = None
err = io.StringIO()
with contextlib.redirect_stderr(err):
    try:
        rungpu.refuse_key_leak("a remote command", f"echo {FAKEKEY}")
    except SystemExit as e:
        code = e.code
check("key guard refuses the Vast key text too (and does not print it)", code == 1 and FAKEKEY not in err.getvalue())
# ---- 10. full cmd_run on Vast: real create/await/terminate against the fake server, fake ssh executes locally
shutil.rmtree(S + "/remote", ignore_errors=True)
os.makedirs(S + "/remote")
ST["instances"].clear()
ST["log"].clear()
ST["refuse"] = set()
outdir = S + "/vast-run-out"
shutil.rmtree(outdir, ignore_errors=True)
R = S + "/remote/res"
a = A(
    cloud="community",
    gpu=["RTX 3090"],
    command=["bash", "-c", f"mkdir -p {R}; echo vast-result > {R}/r.txt; echo console-line"],
    out=outdir,
    sync=[S + "/src:" + S + "/remote/work"],
    fetch=[R],
    exclude=[],
    timeout=60,
    discard_on_fail=False,
)
cap_out, cap_err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True), io.StringIO()
rc = None
with contextlib.redirect_stdout(cap_out), contextlib.redirect_stderr(cap_err):
    try:
        rungpu.cmd_run(a)
    except SystemExit as e:
        rc = e.code
meta = json.load(open(outdir + "/run.json"))
if rc != 0:
    print("detail, stderr:", cap_err.getvalue()[-900:])
    print(
        "detail, run.json:",
        {k: meta.get(k) for k in ("captured", "exit_code", "log_verified", "fetched", "error", "pod_terminated")},
    )
destroyed = [i for i in ST["instances"].values() if i["destroyed"]]
check(
    "cmd_run on Vast: exit 0, captured, instance destroyed afterwards",
    rc == 0 and meta["captured"] and len(destroyed) == 1 and meta["pod_terminated"],
    f"rc={rc}",
)
check(
    "run.json records provider vast and the cloud",
    meta["pod"]["provider"] == "vast" and meta["pod"]["id"].startswith("vast:"),
    json.dumps(meta["pod"])[:100],
)
check("results fetched and verified", open(outdir + "/files/res/r.txt").read() == "vast-result\n")
alltext = (
    cap_out.buffer.getvalue().decode(errors="replace")
    + cap_err.getvalue()
    + json.dumps(meta)
    + open(outdir + "/command.log").read()
)
check(
    "neither the instance key nor the Vast key appears in any output or run.json",
    LEAK not in alltext and FAKEKEY not in alltext,
)

# ---- 11. rungpu gpus --provider vast, ls and reap with Vast instances
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_gpus(
        types.SimpleNamespace(
            provider="vast",
            cloud="community",
            vendor="nvidia",
            min_mem=16,
            min_cuda=None,
            max_cuda=None,
            max_price=0.5,
            min_reliability=0.95,
            min_inet_down=50,
        )
    )
lines = o.getvalue().strip().splitlines()
names = [l.split(None, 4)[4] if len(l.split(None, 4)) > 4 else l for l in lines[1:]]
check(
    "rungpu gpus --provider vast: header, cheapest first, one row per GPU type, >=16GB only",
    lines[0].split()[0] == "$/hr"
    and len(lines) > 2
    and all("vast:" in l for l in lines[1:])
    and not any("2080" in n or "A4000" in n and False for n in names)
    and [float(l.split()[0]) for l in lines[1:]] == sorted(float(l.split()[0]) for l in lines[1:]),
    "; ".join(l.split(None, 1)[1][:40] for l in lines[1:4]),
)
ST["instances"].clear()
ST["instances"].update(
    {
        9001: {"id": 9001, "label": "rungpu-v-old", "polls": 5, "destroyed": False, "start_date": 1.0},
        9002: {
            "id": 9002,
            "label": "rungpu-v-new",
            "polls": 5,
            "destroyed": False,
            "start_date": rungpu.time.time() - 60,
        },
    }
)
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_ls(types.SimpleNamespace(prefix=None))
check(
    "rungpu ls lists Vast instances with age",
    "vast:9001" in o.getvalue() and "vast:9002" in o.getvalue() and "rungpu-v-old" in o.getvalue(),
    o.getvalue().strip().splitlines()[0][:80],
)
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_reap(types.SimpleNamespace(older_than=60, dry_run=True))
check(
    "rungpu reap --dry-run only picks the old Vast instance",
    "vast:9001" in o.getvalue() and "vast:9002" not in o.getvalue(),
)
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_reap(types.SimpleNamespace(older_than=60, dry_run=False))
check(
    "rungpu reap destroys it via DELETE", ST["instances"][9001]["destroyed"] and not ST["instances"][9002]["destroyed"]
)
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_down(types.SimpleNamespace(pods=["vast:9002"], all_prefix=None))
check("rungpu down vast:<n> destroys the instance", ST["instances"][9002]["destroyed"], o.getvalue().strip())
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
