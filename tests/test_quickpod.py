"""Tests for the QuickPod provider in rungpu against a fake QuickPod server (no network, no real key)."""

import contextlib, importlib.machinery, importlib.util, io, json, os, re, shutil, sys, threading, types
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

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

FAKEKEY = "qpk_FAKEprefix0.0123456789abcdefghijklmnopqrstuvwx"  # NOT a real key
LEAK = "SECRET-POD-SSH-PRIVATE-KEY-MUST-NEVER-APPEAR-ANYWHERE"
TEMPLATES = [
    {"template_uuid": "tpl-ubuntu-2204", "image_path": "ubuntu:22.04", "launch_mode": "ssh", "is_community": False},
    {"template_uuid": "tpl-community", "image_path": "evil/img:1", "launch_mode": "ssh", "is_community": True},
    {"template_uuid": "tpl-docker", "image_path": "quickpod/jupyter:1", "launch_mode": "docker", "is_community": False},
]
ST = {"agents": [], "offers": [], "refuse": {}, "pods": {}, "log": [], "allowed": set(), "polls": {}}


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

    def _log(self, body=None):
        ST["agents"].append(self.headers.get("User-Agent"))
        ST["log"].append(
            (self.command, self.path, body, self.headers.get("X-API-Key"), self.headers.get("Authorization"))
        )

    def _auth(self):
        if self.headers.get("X-API-Key") != FAKEKEY:
            self._send(401, {"error": "unauthorized"})
            return False
        return True

    def do_POST(self):
        b = self._body()
        self._log(b)
        if not self._auth():
            return
        if self.path == "/update/api/createpod":
            oid = b["offers_id"]
            if oid in ST["refuse"]:
                return self._send(ST["refuse"][oid][0], {"error": ST["refuse"][oid][1]})
            u = f"pod-{len(ST['pods']) + 1:04d}-uuid"
            ST["pods"][u] = {
                "pod_uuid": u,
                "altname": b["altname"],
                "destroyed": False,
                "created_at": 1796800000000,
                "hourly_cost": 0.2,
                "ssh_private_key": LEAK,
                "body": b,
            }
            return self._send(
                200,
                {
                    "pod_uuid": u,
                    "public_ipaddress": "203.0.113.9",
                    "open_port_start": 42700,
                    "open_port_end": 42719,
                    "template_uuid": "",
                },
            )
        if self.path == "/update/api/pod_ports/allow":
            ST["allowed"].add(b["pod_uuid"])
            return self._send(200, {"result": "ok", "address": "198.51.100.1", "applied": True})
        self._send(404, {"error": "nope"})

    def do_GET(self):
        self._log()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/rentable":
            return self._send(200, ST["offers"])
        if u.path == "/public_templates":
            return self._send(200, TEMPLATES)
        if not self._auth():
            return
        if u.path == "/update/api/gpu_pods":
            return self._send(200, [{k: v for k, v in p.items() if k != "body"} for p in ST["pods"].values()])
        if u.path == "/update/api/pod_ports":
            p = ST["pods"].get(q["pod_uuid"][0])
            if not p or p["destroyed"]:
                return self._send(404, {"error": "no such pod"})
            n = ST["polls"][p["pod_uuid"]] = ST["polls"].get(p["pod_uuid"], 0) + 1
            state = "starting" if n == 1 else ("running" if n >= 2 else "x")
            r = {
                "pod_uuid": p["pod_uuid"],
                "state": state,
                "default": "private",
                "ports": [],
                "allowed_addresses": [],
                "your_address": "198.51.100.1",
            }
            if state == "running":
                r["ssh"] = {
                    "host": "203.0.113.9",
                    "port": 42701,
                    "user": "root",
                    "command": "ssh -i key.pem -p 42701 root@203.0.113.9",
                    "open": p["pod_uuid"] in ST["allowed"],
                }
            return self._send(200, r)
        if u.path == "/update/api/destroypod":
            p = ST["pods"].get(q["pod_uuid"][0])
            if not p:
                return self._send(400, {"error": "unknown pod"})
            p["destroyed"] = True
            return self._send(200, {"result": "ok"})
        self._send(404, {"error": "nope"})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
rungpu.QP_ROOT = f"http://127.0.0.1:{srv.server_address[1]}"
kf = S + "/qpkey"
open(kf, "w").write(FAKEKEY + "\n")
os.chmod(kf, 0o600)
rungpu.QP_KEY_FILE = kf
rungpu.KEY_FILE = "/nonexistent/runpod-key"
rungpu.VAST_KEY_FILE = "/nonexistent/vast-key"
rungpu.DO_KEY_FILE = "/nonexistent/do-key"
rungpu._SECRETS = None


def O(
    id,
    name,
    price,
    vram=24000,
    n=1,
    occ=False,
    job=False,
    win=False,
    rel=90.0,
    secure=False,
    cuda="13.2",
    disk=200,
    **kw,
):
    o = {
        "id": id,
        "machines_id": id + 9000,
        "gpu_type": name,
        "num_gpus": n,
        "hourly_cost": price,
        "gpu_vram": vram,
        "occupied": occ,
        "onjob": job,
        "paused": False,
        "interruptible_only": False,
        "rent_mode": "on_demand",
        "current": True,
        "max_disk_size": disk,
        "offer_type": "GPU",
        "_machines": {
            "id": id + 9000,
            "os_release": "windows" if win else "noble",
            "reliability": rel,
            "secure_host": secure,
            "max_cuda": cuda,
            "online": True,
            "banned": False,
            "port_open": True,
            "inet_down": 900.0,
            "geolocation": "US",
        },
    }
    o.update(kw)
    return o


def A(**kw):
    d = dict(
        prefix="rungpu-q-",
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
        provider="quickpod",
        min_reliability=0.95,
        min_inet_down=50,
        qp_min_reliability=80.0,
    )
    d.update(kw)
    return types.SimpleNamespace(**d)


ok_all = True


def check(label, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"{label:70} {'OK' if cond else 'FAIL <<<<'} {extra}")


ST["offers"] = [
    O(201, "NVIDIA GeForce RTX 3090 Ti", 0.30),
    O(202, "NVIDIA GeForce RTX 3090", 0.22),
    O(203, "NVIDIA GeForce RTX 3090", 0.25),
    O(204, "NVIDIA GeForce RTX 4090", 0.34, cuda="13.5"),
    O(205, "NVIDIA GeForce RTX 4090", 0.40, secure=True),
    O(206, "NVIDIA RTX A4000", 0.12, 16000),
    O(207, "NVIDIA GeForce RTX 3090", 0.10, occ=True),
    O(208, "NVIDIA GeForce RTX 3090", 0.11, job=True),
    O(209, "NVIDIA GeForce RTX 3090", 0.13, win=True),
    O(210, "NVIDIA GeForce RTX 3090", 0.14, rel=60.0),
    O(211, "NVIDIA GeForce RTX 3090", 0.15, disk=10),
    O(212, "NVIDIA GeForce RTX 3090", 0.16, rent_mode="reserved"),
    O(213, "NVIDIA GeForce RTX 3090", 0.17, interruptible_only=True),
    O(214, "NVIDIA GeForce RTX 5060 Ti", 0.15, 16000, n=2),
    O(215, "AMD Instinct MI300X", 0.45, 192000),
    O(216, "NVIDIA GeForce RTX 5090", 0.20),
]
# ---- 1. offers: public search sends no key; filters; candidate ordering
ST["log"].clear()
c = rungpu.qp_candidates(A(cloud="community", gpu=["RTX 3090"], fallback_any=True, min_mem=16))
ids = [(g["id"], g["_offer"]) for g in c]
check(
    "every QuickPod request identifies itself as RunGPU/<version> (not urllib's default)",
    ST["agents"] and set(ST["agents"]) == {"RunGPU/" + rungpu.__version__},
    str(set(ST["agents"])),
)
check(
    "offers search is a public GET /rentable with NO key header",
    ST["log"][0][:2] == ("GET", "/rentable") and ST["log"][0][3] is None and ST["log"][0][4] is None,
    str(ST["log"][0][3:]),
)
check(
    "spec first (exact RTX 3090, cheapest first), then fallback by price",
    [i[1] for i in ids[:2]] == [202, 203]
    and ids[2][1] in (201, 216, 206)
    and [g["price"][g["_cloud"]] for g in c[2:]] == sorted(g["price"][g["_cloud"]] for g in c[2:]),
    str(ids),
)
bad = {207, 208, 209, 210, 211, 212, 213, 214, 215}
check(
    "occupied/onjob/windows/low-reliability/small-disk/reserved/interruptible/multi-GPU/AMD never offered",
    not (bad & {i[1] for i in ids}),
    str(ids),
)
check(
    "community excludes secure_host machines",
    all(g["_offer"] != 205 for g in c) and all(g["_cloud"] == "community" for g in c),
)
cs = rungpu.qp_candidates(A(cloud="secure", gpu=["RTX 4090"]))
check("--cloud secure keeps only secure_host machines", [g["_offer"] for g in cs] == [205])
cc = rungpu.qp_candidates(A(cloud="community", gpu=["RTX 4090"], min_cuda="13.4"))
check("--min-cuda uses the host's max_cuda", [g["_offer"] for g in cc] == [204])
cc = rungpu.qp_candidates(A(cloud="community", gpu=["RTX 4090"], max_cuda="13.3"))
check("--max-cuda drops hosts above the ceiling", cc == [])
c2 = rungpu.qp_candidates(A(count=2, gpu=["RTX 5060 Ti"]))
check(
    "--count 2 uses 2-GPU offers; price is per GPU",
    len(c2) == 1 and abs(c2[0]["price"][c2[0]["_cloud"]] - 0.075) < 1e-9,
)
check(
    "hourly price per GPU shapes like RunPod candidates",
    all(g["_provider"] == "quickpod" and g["availability"] == "LOW" for g in c),
)
# ---- 2. acquire: refused offer skipped, next rented; create body; secrets never surface
err, out = io.StringIO(), io.StringIO()
ST["refuse"] = {202: (406, "offer is busy")}
ST["log"].clear()
with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
    pod, g, name, hourly = rungpu.acquire(
        A(env=["TOKEN=abc"], cloud="community"), rungpu.time.time(), rungpu.time.time()
    )
post = next(
    b for m, pth, b, k, au in ST["log"] if m == "POST" and pth == "/update/api/createpod" and b["offers_id"] == 203
)
check(
    "refused offer (406) skipped with its reason shown; next offer rented",
    pod["id"].startswith("qp:") and g["_offer"] == 203 and "offer is busy" in err.getvalue(),
    pod["id"],
)
check(
    "create body: offers_id/disk_size(str)/altname/env, and the image's public ssh-mode TEMPLATE instead of a bare image",
    post["disk_size"] == "20"
    and post["template_uuid"] == "tpl-ubuntu-2204"
    and "image" not in post
    and post["altname"].startswith("rungpu-q-t-")
    and post["env"] == {"TOKEN": "abc"},
    json.dumps(post)[:120],
)
check(
    "template lookup is a public GET (no key)",
    any(p == "/public_templates" and k is None and au is None for m, p, b, k, au in ST["log"]),
)
err = io.StringIO()
ST["log"].clear()
with contextlib.redirect_stderr(err):
    rungpu.qp_create(A(image="some/unknown:1"), g, "rungpu-q-plain")
    rungpu.qp_create(A(image="evil/img:1"), g, "rungpu-q-plain2")
    rungpu.qp_create(A(image="quickpod/jupyter:1"), g, "rungpu-q-plain3")
    rungpu.qp_create(A(image="ubuntu:22.04", qp_template="my-tpl"), g, "rungpu-q-forced")
bodies = [b for m, p, b, k, au in ST["log"] if p == "/update/api/createpod"]
check(
    "image with no public ssh template -> plain image + one warning; community or docker-mode templates are never used",
    bodies[0].get("image") == "some/unknown:1"
    and "template_uuid" not in bodies[0]
    and bodies[1].get("image") == "evil/img:1"
    and bodies[2].get("image") == "quickpod/jupyter:1"
    and err.getvalue().count("plain container") == 1,
    err.getvalue().strip()[:60],
)
check("--qp-template forces that template", bodies[3].get("template_uuid") == "my-tpl" and "image" not in bodies[3])
check(
    "create request carries the key only in X-API-Key",
    all(k == FAKEKEY and au is None for m, pth, b, k, au in ST["log"] if pth == "/update/api/createpod"),
)
check("the pod's ssh_private_key never printed", LEAK not in err.getvalue() + out.getvalue())
check("hourly price computed per requested GPU", abs(hourly - 0.25) < 1e-9)
# ---- 3. everything refused, no waiting -> exit 4 with a clear message; funds error -> immediate stop
ST["refuse"] = {202: (409, "taken"), 203: (409, "taken"), 201: (409, "taken"), 216: (409, "taken"), 206: (409, "taken")}
err = io.StringIO()
code = None
with contextlib.redirect_stderr(err):
    try:
        rungpu.acquire(A(cloud="community"), rungpu.time.time(), rungpu.time.time())
    except SystemExit as e:
        code = e.code
check(
    "all offers refused -> exit 4 'nothing was created or billed'",
    code == 4 and "nothing was created or billed" in err.getvalue(),
    err.getvalue().strip()[-90:],
)
ST["refuse"] = {202: (400, "Insufficient credit for 30 minutes")}
err = io.StringIO()
code = None
with contextlib.redirect_stderr(err):
    try:
        rungpu.acquire(A(cloud="community"), rungpu.time.time(), rungpu.time.time())
    except SystemExit as e:
        code = e.code
check(
    "insufficient credit -> stops at once with a clear message",
    code == 1 and "credit" in err.getvalue().lower(),
    err.getvalue().strip()[:90],
)
ST["refuse"] = {}
err = io.StringIO()
code = None
with contextlib.redirect_stderr(err):
    try:
        rungpu.acquire(A(gpu=["H100"], max_price=0.3), rungpu.time.time(), rungpu.time.time())
    except SystemExit as e:
        code = e.code
check(
    "no offer under --max-price / no such GPU -> clear error",
    code == 1 and "fits --max-price" in err.getvalue(),
    err.getvalue().strip()[:80],
)
# ---- 4. await: starting -> running; address allowed first; endpoint from the ssh object
ST["pods"].clear()
ST["polls"].clear()
ST["allowed"].clear()
ST["log"].clear()
ST["pods"]["pod-await-uuid"] = {
    "pod_uuid": "pod-await-uuid",
    "altname": "rungpu-q-await",
    "destroyed": False,
    "created_at": 1796800000000,
}
real_ready = rungpu.ssh_ready
tried = []
rungpu.ssh_ready = lambda ep: (tried.append(ep), True)[1]
with contextlib.redirect_stderr(io.StringIO()):
    ep = rungpu.qp_await_ssh(A(), "qp:pod-await-uuid")
check(
    "await: waits through 'starting', returns host/port/user from the ssh object",
    ep["host"] == "203.0.113.9" and ep["port"] == 42701 and ep["username"] == "root" and ep["kind"] == "direct",
    f"{ep['username']}@{ep['host']}:{ep['port']}",
)
check("await: this machine was allowed (POST pod_ports/allow) before ssh was tried", "pod-await-uuid" in ST["allowed"])
check(
    "status/allow calls use X-API-Key and the pod_uuid",
    all(k == FAKEKEY for m, pth, b, k, au in ST["log"] if pth.startswith("/update/")),
)
import socket as _s

check("nothing patches the process-wide resolver (IPv4 is chosen per request)", _s.getaddrinfo.__module__ == "socket")
ep2 = rungpu.qp_endpoint({"ssh": {"command": "ssh -i k.pem -p 4242 pod-name@198.51.100.7"}})
check(
    "endpoint also parsed from the ssh command text alone",
    ep2 and (ep2["host"], ep2["port"], ep2["username"]) == ("198.51.100.7", 4242, "pod-name"),
)
check("no ssh info -> no endpoint", rungpu.qp_endpoint({"ssh": {}}) is None and rungpu.qp_endpoint({}) is None)


def _denied(ep):
    rungpu.SSH_LAST_ERR = "ubuntu@203.0.113.9: Permission denied (publickey)."
    return False


rungpu.ssh_ready = _denied
rungpu.QP_DENIED_GRACE = 0.05
ST["polls"].clear()
err = None
with contextlib.redirect_stderr(io.StringIO()):
    try:
        rungpu.qp_await_ssh(A(wait=30), "qp:pod-await-uuid")
    except RuntimeError as e:
        err = str(e)
check(
    "await: a RUNNING pod that keeps refusing the key fails with a clear message (key saved before creation, ssh template)",
    err and "Settings > Keys" in err and "CREATED" in err and "--qp-template" in err,
    str(err)[:70],
)
ST["polls"].clear()
seen = {"n": 0}


def _later(ep):
    seen["n"] += 1
    rungpu.SSH_LAST_ERR = "Permission denied (publickey)."
    return seen["n"] > 3


rungpu.ssh_ready = _later
rungpu.QP_DENIED_GRACE = 90
with contextlib.redirect_stderr(io.StringIO()):
    ep = rungpu.qp_await_ssh(A(wait=30), "qp:pod-await-uuid")
check(
    "await: 'Permission denied' while the pod is still starting/just started is waited out, not fatal",
    ep["port"] == 42701 and seen["n"] > 3,
)
rungpu.ssh_ready = real_ready
# ---- 5. list / resolve / terminate
ST["pods"].clear()
ST["polls"].clear()
for i, nm in enumerate(["rungpu-q-keep", "rungpu-q-two", "somebody-elses-pod"]):
    ST["pods"][f"u{i}"] = {
        "pod_uuid": f"u{i}",
        "altname": nm,
        "destroyed": False,
        "created_at": 1796800000000,
        "ssh_private_key": LEAK,
    }
ST["pods"]["u9"] = {"pod_uuid": "u9", "altname": "rungpu-q-gone", "destroyed": True, "created_at": 1}
ST["pods"]["u8"] = {"altname": "rungpu-q-no-uuid", "destroyed": False}
ST["pods"]["u7"] = {
    "id": 4100001,
    "altname": "rungpu-q-live-shape",
    "destroyed": False,
    "created_at": 1796800000000,
    "State": "",
    "Status": "",
    "intended_state": "running",
    "Names": "11111111-2222-4333-8444-555555555555",
    "ssh_username": "11111111-2222-4333-8444-555555555555",
}
err = io.StringIO()
with contextlib.redirect_stderr(err):
    pods = rungpu.list_pods()
check(
    "list: only live rungpu-* pods; others, destroyed and uuid-less are dropped (uuid-less warned)",
    sorted(p["id"] for p in pods) == ["qp:11111111-2222-4333-8444-555555555555", "qp:u0", "qp:u1"]
    and "no pod_uuid" in err.getvalue(),
    str([p["id"] for p in pods]),
)
check(
    "list: a pod seen live (integer id, UUID only in Names/ssh_username) is found by that UUID, still starting",
    any(p["id"] == "qp:11111111-2222-4333-8444-555555555555" and p["status"] == "STARTING" for p in pods),
    str([(p["id"], p["status"]) for p in pods]),
)
check(
    "list: names/age/status mapped",
    pods[0]["name"].startswith("rungpu-q-") and pods[0]["createdAt"] and pods[0]["status"] == "STARTING",
)
rungpu.ssh_ready = lambda ep: True
ST["polls"]["u1"] = 5
view = rungpu.resolve("rungpu-q-two")
check(
    "resolve by name prefix returns an ssh-able view once running",
    view["id"] == "qp:u1" and view["status"] == "RUNNING" and view["ssh"]["direct"]["port"] == 42701,
)
ST["log"].clear()
rungpu.terminate_id("qp:u0")
check(
    "terminate_id -> GET /update/api/destroypod?pod_uuid=",
    any(m == "GET" and p == "/update/api/destroypod?pod_uuid=u0" for m, p, *_ in ST["log"])
    and ST["pods"]["u0"]["destroyed"],
)
# ---- 6. provider any never includes QuickPod, even with a key file; ls --provider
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
    "provider any: QuickPod is left out (explicit --provider quickpod only)",
    cm and all(g["_provider"] != "quickpod" for g in cm),
)
rungpu.api = real_api
os.remove(rungpu.KEY_FILE)
rungpu._SECRETS = None
# ---- 7. the key guard covers the QuickPod key
code = None
err = io.StringIO()
with contextlib.redirect_stderr(err):
    try:
        rungpu.refuse_key_leak("a remote command", f"echo {FAKEKEY}")
    except SystemExit as e:
        code = e.code
check(
    "key guard refuses the QuickPod key text too (and does not print it)", code == 1 and FAKEKEY not in err.getvalue()
)
open(S + "/loose", "w").write("x")
os.chmod(S + "/loose", 0o644)
sav = rungpu.QP_KEY_FILE
rungpu.QP_KEY_FILE = S + "/loose"
code = None
with contextlib.redirect_stderr(io.StringIO()):
    try:
        rungpu.qapi("GET", "/update/api/gpu_pods")
    except SystemExit as e:
        code = e.code
check("a group/world-readable key file is refused (no request sent)", code == 1)
rungpu.QP_KEY_FILE = sav
# ---- 8. full cmd_run on QuickPod: create / await / run / fetch / destroy against the fake server
shutil.rmtree(S + "/remote", ignore_errors=True)
os.makedirs(S + "/remote")
ST["pods"].clear()
ST["polls"].clear()
ST["allowed"].clear()
ST["log"].clear()
ST["refuse"] = {}
outdir = S + "/qp-run-out"
shutil.rmtree(outdir, ignore_errors=True)
R = S + "/remote/res"
a = A(
    cloud="community",
    gpu=["RTX 3090"],
    command=["bash", "-c", f"mkdir -p {R}; echo qp-result > {R}/r.txt; echo console-line"],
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
destroyed = [p for p in ST["pods"].values() if p["destroyed"]]
check(
    "cmd_run on QuickPod: exit 0, captured, pod destroyed afterwards",
    rc == 0 and meta["captured"] and len(destroyed) == 1 and meta["pod_terminated"],
    f"rc={rc}",
)
check(
    "run.json records provider quickpod",
    meta["pod"]["provider"] == "quickpod" and meta["pod"]["id"].startswith("qp:"),
    json.dumps(meta["pod"])[:100],
)
check("results fetched and verified", open(outdir + "/files/res/r.txt").read() == "qp-result\n")
alltext = (
    cap_out.buffer.getvalue().decode(errors="replace")
    + cap_err.getvalue()
    + json.dumps(meta)
    + open(outdir + "/command.log").read()
)
check(
    "neither the pod's ssh key nor the QuickPod key appears in any output or run.json",
    LEAK not in alltext and FAKEKEY not in alltext,
)
check(
    "the fake QuickPod key never appears in any request body",
    all(FAKEKEY not in json.dumps(b) for m, p, b, k, au in ST["log"]),
)
# ---- 9. gpus / ls / reap / down / quickpod-setup
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_gpus(
        types.SimpleNamespace(
            provider="quickpod",
            cloud="community",
            vendor="nvidia",
            min_mem=16,
            min_cuda=None,
            max_cuda=None,
            max_price=0.5,
            qp_min_reliability=80.0,
            min_inet_down=50,
        )
    )
lines = o.getvalue().strip().splitlines()
check(
    "rungpu gpus --provider quickpod: header, qp: rows, cheapest first, >=16GB, one row per type",
    lines[0].split()[0] == "$/hr"
    and len(lines) > 2
    and all("qp:" in l for l in lines[1:])
    and not any("A4000" in l and "16" not in l for l in lines)
    and [float(l.split()[0]) for l in lines[1:]] == sorted(float(l.split()[0]) for l in lines[1:]),
    "; ".join(l.split(None, 1)[1][:40] for l in lines[1:4]),
)
ST["pods"].clear()
ST["pods"].update(
    {
        "o1": {"pod_uuid": "o1", "altname": "rungpu-q-old", "destroyed": False, "created_at": 1000},
        "o2": {
            "pod_uuid": "o2",
            "altname": "rungpu-q-new",
            "destroyed": False,
            "created_at": int(rungpu.time.time() * 1000) - 60000,
        },
    }
)
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_ls(types.SimpleNamespace(prefix=None, provider="quickpod"))
check(
    "rungpu ls lists QuickPod pods with age",
    "qp:o1" in o.getvalue() and "qp:o2" in o.getvalue(),
    o.getvalue().strip().splitlines()[0][:80],
)
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_reap(types.SimpleNamespace(older_than=60, dry_run=True))
check("rungpu reap --dry-run only picks the old QuickPod pod", "qp:o1" in o.getvalue() and "qp:o2" not in o.getvalue())
with contextlib.redirect_stdout(io.StringIO()):
    rungpu.cmd_reap(types.SimpleNamespace(older_than=60, dry_run=False))
check("rungpu reap destroys it", ST["pods"]["o1"]["destroyed"] and not ST["pods"]["o2"]["destroyed"])
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_down(types.SimpleNamespace(pods=["qp:o2"], all_prefix=None))
check("rungpu down qp:<uuid> destroys the pod", ST["pods"]["o2"]["destroyed"], o.getvalue().strip())
ST["pods"].clear()
o = io.StringIO()
with contextlib.redirect_stdout(o):
    rungpu.cmd_quickpod_setup(types.SimpleNamespace())
check(
    "quickpod-setup: key accepted, offers counted, console reminder, nothing created",
    "key accepted" in o.getvalue()
    and "rentable" in o.getvalue()
    and "console" in o.getvalue()
    and not any(m == "POST" for m, *_ in ST["log"][-4:]),
    o.getvalue().splitlines()[0][:70],
)
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
