"""Tests for the DigitalOcean provider in rungpu against a fake DO server (no network, no real token)."""

import base64, contextlib, hashlib, importlib.machinery, importlib.util, io, json, os, re, shutil, sys, threading, types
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

FAKEKEY = "FAKE-DO-TOKEN-not-a-real-token-0123456789abcdef0123456789abcdef"  # NOT a real token
PUB_BODY = base64.b64encode(b"fake-ssh-key-bytes-for-the-test").decode()
FP = ":".join(hashlib.md5(base64.b64decode(PUB_BODY)).hexdigest()[i : i + 2] for i in range(0, 32, 2))
ST = {
    "refuse_regions": set(),
    "bad_images": set(),
    "known_fps": None,
    "droplets": {},
    "log": [],
    "keys_mode": "403",
    "keys": [],
}
GI = lambda n, model, gib: {"count": n, "model": model, "vram": {"amount": gib, "unit": "gib"}}
SIZES = [
    {
        "slug": "gpu-4000adax1-20gb",
        "price_hourly": 0.76,
        "gpu_info": GI(1, "nvidia_rtx4000_ada", 20),
        "regions": [],
        "available": True,
    },
    {
        "slug": "gpu-l40sx1-48gb",
        "price_hourly": 1.57,
        "gpu_info": GI(1, "nvidia_l40s", 48),
        "regions": [],
        "available": True,
    },
    {
        "slug": "gpu-mi300x1-192gb",
        "price_hourly": 2.59,
        "gpu_info": GI(1, "amd_mi300x", 192),
        "regions": [],
        "available": True,
    },
    {
        "slug": "gpu-mi350x1-288gb-spot",
        "price_hourly": 3.0,
        "gpu_info": GI(1, "amd_mi350x", 288),
        "regions": ["ric1"],
        "available": True,
    },
    {
        "slug": "gpu-h100x1-80gb",
        "price_hourly": 4.41,
        "gpu_info": GI(1, "nvidia_h100", 80),
        "regions": [],
        "available": True,
    },
    {
        "slug": "gpu-h200x1-141gb",
        "price_hourly": 4.47,
        "gpu_info": GI(1, "nvidia_h200", 141),
        "regions": [],
        "available": False,
    },
    {
        "slug": "gpu-mi300x8-1536gb",
        "price_hourly": 20.72,
        "gpu_info": GI(8, "amd_mi300x", 1536),
        "regions": [],
        "available": True,
    },
]
REGIONS = [
    {"slug": s, "available": a}
    for s, a in (("nyc1", True), ("sfo1", False), ("tor1", True), ("atl1", True), ("ric1", True))
]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj=None):
        raw = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {FAKEKEY}":
            self._send(401, {"id": "unauthorized", "message": "Unable to authenticate you"})
            return False
        return True

    def do_POST(self):
        if not self._auth():
            return
        b = self._body()
        ST["log"].append(("POST", self.path, b))
        if self.path == "/v2/account/keys":
            ST["keys"].append(b["public_key"])
            return self._send(201, {"ssh_key": {"id": 1}})
        if self.path != "/v2/droplets":
            return self._send(404, {"id": "not_found"})
        if b["region"] in ST["refuse_regions"]:
            return self._send(422, {"id": "unprocessable_entity", "message": "Size is not available in this region."})
        if b["image"] in ST["bad_images"]:
            return self._send(
                422, {"id": "unprocessable_entity", "message": "You specified an invalid image for Droplet creation."}
            )
        if ST["known_fps"] is not None and b["ssh_keys"][0] not in ST["known_fps"]:
            return self._send(422, {"id": "unprocessable_entity", "message": "You specified an invalid SSH Key."})
        n = 8000 + len(ST["droplets"]) + 1
        ST["droplets"][n] = {
            "id": n,
            "name": b["name"],
            "tags": b["tags"],
            "polls": 0,
            "destroyed": False,
            "created_at": "2026-11-07T19:00:00Z",
            "region": b["region"],
        }
        self._send(202, {"droplet": {"id": n, "name": b["name"], "status": "new"}})

    def do_DELETE(self):
        if not self._auth():
            return
        ST["log"].append(("DELETE", self.path, None))
        m = re.match(r"/v2/droplets/(\d+)$", self.path)
        if m and int(m.group(1)) in ST["droplets"]:
            ST["droplets"][int(m.group(1))]["destroyed"] = True
            return self._send(204)
        self._send(404, {"id": "not_found", "message": "not found"})

    def do_GET(self):
        if not self._auth():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        ST["log"].append(("GET", self.path, None))
        if u.path == "/v2/sizes":
            return self._send(200, {"sizes": SIZES, "meta": {"total": len(SIZES)}})
        if u.path == "/v2/regions":
            return self._send(200, {"regions": REGIONS})
        if u.path.startswith("/v2/images/"):
            return self._send(200, {"image": {"slug": u.path.rsplit("/", 1)[1]}})
        if u.path == "/v2/account/keys":
            if ST["keys_mode"] == "403":
                return self._send(
                    403, {"id": "Forbidden", "message": "You are not authorized to perform this operation"}
                )
            return self._send(200, {"ssh_keys": [{"fingerprint": FP}] if ST["keys"] else []})
        if u.path in ("/v2/account", "/v2/customers/my/balance"):
            return self._send(403, {"id": "Forbidden", "message": "You are not authorized to perform this operation"})
        m = re.match(r"/v2/droplets/(\d+)$", u.path)
        if m:
            d = ST["droplets"].get(int(m.group(1)))
            if not d or d["destroyed"]:
                return self._send(404, {"id": "not_found", "message": "not found"})
            d["polls"] += 1
            v = dict(d, status="new" if d["polls"] == 1 else "active", networks={"v4": []})
            if d["polls"] > 1:
                v["networks"] = {
                    "v4": [{"ip_address": "10.0.0.5", "type": "private"}, {"ip_address": "127.0.0.1", "type": "public"}]
                }
            return self._send(200, {"droplet": v})
        if u.path == "/v2/droplets":
            items = [
                dict(d, status="active", networks={"v4": [{"ip_address": "127.0.0.1", "type": "public"}]})
                for d in ST["droplets"].values()
                if not d["destroyed"]
            ]
            if q.get("tag_name") == ["rungpu"]:
                items = [d for d in items if "rungpu" in d["tags"]]
            return self._send(200, {"droplets": items})
        self._send(404, {"id": "not_found"})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
rungpu.DO_ROOT = f"http://127.0.0.1:{srv.server_address[1]}"
kf = S + "/dokey"
open(kf, "w").write(FAKEKEY + "\n")
os.chmod(kf, 0o600)
rungpu.DO_KEY_FILE = kf
rungpu.KEY_FILE = "/nonexistent/runpod-key"
rungpu.VAST_KEY_FILE = "/nonexistent/vast-key"
rungpu._SECRETS = None
PUB = S + "/do_test_key.pub"
open(PUB, "w").write(f"ssh-ed25519 {PUB_BODY} user@laptop\n")


def A(**kw):
    d = dict(
        prefix="rungpu-d-",
        task="t",
        gpu=["MI300X"],
        image="runpod/pytorch:2.4.0",
        max_price=3.0,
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
        provider="digitalocean",
        min_reliability=0.95,
        min_inet_down=50,
        pubkey=PUB,
    )
    d.update(kw)
    return types.SimpleNamespace(**d)


ok_all = True


def check(label, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"{label:70} {'OK' if cond else 'FAIL <<<<'} {extra}")


def run(f, *args, **kw):
    """-> (result, exit code or None, stdout, stderr)"""
    o, e, code, res = io.StringIO(), io.StringIO(), None, None
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        try:
            res = f(*args, **kw)
        except SystemExit as x:
            code = x.code
    return res, code, o.getvalue(), e.getvalue()


# ---- 1. candidates
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["RTX 4000 Ada"]))
check(
    "spec 'RTX 4000 Ada' matches the RTX4000 ADA size",
    len(c) == 1
    and c[0]["_slug"] == "gpu-4000adax1-20gb"
    and abs(c[0]["price"]["secure"] - 0.76) < 1e-9
    and c[0]["_spec"] == 0,
    str([x["_slug"] for x in c]),
)
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["MI300X"]))
check(
    "MI300X picks the 1-GPU size only (not the 8-GPU one, not a spot size)",
    [x["_slug"] for x in c] == ["gpu-mi300x1-192gb"] and c[0]["manufacturer"] == "AMD" and c[0]["memory"] == 192,
    str([x["_slug"] for x in c]),
)
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["MI300X"], count=8, max_price=30))
check(
    "--count 8 picks the 8-GPU size, priced per GPU",
    [x["_slug"] for x in c] == ["gpu-mi300x8-1536gb"] and abs(c[0]["price"]["secure"] * 8 - 20.72) < 1e-6,
)
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["H200"]))
check("a size marked unavailable is skipped", c == [])
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["MI300X"], cloud="community"))
check("--cloud community never matches DigitalOcean", c == [])
c, _, _, err = run(rungpu.do_candidates, A(gpu=["MI300X"], env=["X=1"]))
check("--env makes DigitalOcean drop out, with a note", c == [] and "no --env" in err)
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["H100"], min_cuda="12.4"))
c2, _, _, _ = run(rungpu.do_candidates, A(gpu=["MI300X"], min_cuda="12.4"))
check("--min-cuda drops NVIDIA sizes (unverifiable) but not AMD", c == [] and len(c2) == 1)
c, _, _, _ = run(
    rungpu.do_candidates, A(gpu=["nothing"], fallback_any=True, vendor="nvidia", min_mem=40, max_price=2.0)
)
check(
    "--fallback-any: vendor, min-mem and price cap applied", [x["id"] for x in c] == ["L40S"], str([x["id"] for x in c])
)
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["nothing"], fallback_any=True, vendor="amd", max_price=3.5))
check("--fallback-any AMD excludes spot sizes", [x["_slug"] for x in c] == ["gpu-mi300x1-192gb"])
c, _, _, _ = run(rungpu.do_candidates, A(gpu=["H100", "L40S"]))
check("specs keep the order given", [x["id"] for x in c] == ["H100", "L40S"] and [x["_spec"] for x in c] == [0, 1])

# ---- 2. create: regions tried in turn, body contents
g = run(rungpu.do_candidates, A(gpu=["MI300X"]))[0][0]
ST["log"].clear()
ST["refuse_regions"] = {"atl1", "tor1"}
res, code, _, _ = run(rungpu.do_create, A(), g, "rungpu-do_t-20261107T190000")
posts = [b for m, p, b in ST["log"] if m == "POST" and p == "/v2/droplets"]
check(
    "regions tried in preference order until one accepts",
    res and res["region"] == "nyc1" and [b["region"] for b in posts] == ["atl1", "tor1", "nyc1"],
    str([b["region"] for b in posts]),
)
b = posts[-1]
check("unavailable region (sfo1) never tried", all(x["region"] != "sfo1" for x in posts))
check(
    "body: size, AMD image, tag, ssh key by fingerprint, sanitized name",
    b["size"] == "gpu-mi300x1-192gb"
    and b["image"] == "gpu-amd-base"
    and b["tags"] == ["rungpu"]
    and b["ssh_keys"] == [FP]
    and b["name"] == "rungpu-do-t-20261107T190000",
    json.dumps(b)[:160],
)
check("no user_data, no env, nothing secret in the body", "user_data" not in b and FAKEKEY not in json.dumps(posts))
gn = run(rungpu.do_candidates, A(gpu=["H100"]))[0][0]
run(rungpu.do_create, A(), gn, "rungpu-do-n")
check(
    "NVIDIA size gets the NVIDIA AI/ML image",
    [b2["image"] for m, p, b2 in ST["log"] if m == "POST" and p == "/v2/droplets"][-1] == "gpu-h100x1-base",
)
run(rungpu.do_create, A(do_image="amd-rocm71software"), g, "rungpu-do-n2")
check(
    "--do-image overrides the default image",
    [b2["image"] for m, p, b2 in ST["log"] if m == "POST" and p == "/v2/droplets"][-1] == "amd-rocm71software",
)

# ---- 3. every region refuses -> exit 4, nothing billed; polling wording
ST["refuse_regions"] = {"atl1", "tor1", "nyc1", "ric1"}
_, code, _, err = run(rungpu.acquire, A(), rungpu.time.time(), rungpu.time.time())
check(
    "all regions refuse -> exit 4 'nothing was created or billed'",
    code == 4 and "refused every region" in err and "nothing was created or billed" in err,
    err.strip()[:90],
)
ST["refuse_regions"] = set()
# ---- 4. other 422s are request errors: fail at once with a hint
ST["bad_images"] = {"gpu-amd-base"}
_, code, _, err = run(rungpu.acquire, A(), rungpu.time.time(), rungpu.time.time())
check(
    "invalid image -> immediate error with token/key hint (not 'no capacity')",
    code == 1 and "HTTP 422" in err and "do-setup" in err,
    err.strip()[:100],
)
ST["bad_images"] = set()
ST["known_fps"] = ["00:00"]
_, code, _, err = run(rungpu.acquire, A(), rungpu.time.time(), rungpu.time.time())
check(
    "unregistered ssh key -> immediate error naming rungpu do-setup",
    code == 1 and "invalid SSH Key" in err and "do-setup" in err,
    err.strip()[:100],
)
ST["known_fps"] = None
# ---- 5. a successful acquire
res, code, _, err = run(rungpu.acquire, A(), rungpu.time.time(), rungpu.time.time())
check(
    "acquire rents the first candidate and reports provider/region/price",
    code is None
    and res[0]["id"].startswith("do:")
    and res[0]["region"] == "atl1"
    and abs(res[3] - 2.59) < 1e-9
    and "digitalocean/secure/atl1" in err,
    err.strip()[:100],
)

# ---- 6. list / get / destroy only ever touch droplets that are ours
ST["droplets"].clear()
ST["log"].clear()
ST["droplets"].update(
    {
        1: {
            "id": 1,
            "name": "my-web-server",
            "tags": ["web"],
            "polls": 5,
            "destroyed": False,
            "created_at": "2013-06-01T00:00:00Z",
        },
        2: {
            "id": 2,
            "name": "rungpu-untagged",
            "tags": [],
            "polls": 5,
            "destroyed": False,
            "created_at": "2026-11-07T10:00:00Z",
        },
        3: {
            "id": 3,
            "name": "other-but-tagged",
            "tags": ["rungpu"],
            "polls": 5,
            "destroyed": False,
            "created_at": "2026-11-07T10:00:00Z",
        },
        4: {
            "id": 4,
            "name": "rungpu-d-ours",
            "tags": ["rungpu"],
            "polls": 5,
            "destroyed": False,
            "created_at": "2026-11-07T10:00:00Z",
        },
        5: {
            "id": 5,
            "name": "rungpu-d-old",
            "tags": ["rungpu"],
            "polls": 5,
            "destroyed": False,
            "created_at": "2020-01-01T00:00:00Z",
        },
    }
)
pods, _, _, _ = run(rungpu.list_pods)
check(
    "list: only droplets with the rungpu tag AND a rungpu- name",
    sorted(p["id"] for p in pods) == ["do:4", "do:5"],
    str(sorted(p["id"] for p in pods)),
)
check(
    "list: status mapped, ssh endpoint from the public ip",
    pods[0]["status"] == "RUNNING" and pods[0]["ssh"]["direct"]["host"] == "127.0.0.1",
)
for pid in ("do:1", "do:2", "do:3"):
    ST["log"].clear()
    _, code, _, err = run(rungpu.terminate_id, pid)
    check(
        f"destroy {pid} refused (not ours), no DELETE sent",
        code == 1 and "refusing to delete" in err and not any(m == "DELETE" for m, p, b in ST["log"]),
        err.strip()[:70],
    )
_, code, _, err = run(rungpu.get_pod, "do:1")
check("get_pod refuses a foreign droplet", code == 1)
ST["log"].clear()
_, code, _, _ = run(rungpu.terminate_id, "do:4")
check(
    "destroy ours -> DELETE /v2/droplets/4",
    code is None and ("DELETE", "/v2/droplets/4", None) in ST["log"] and ST["droplets"][4]["destroyed"],
)
_, code, _, _ = run(rungpu.terminate_id, "do:4")
check("destroying an already-gone droplet is not an error", code is None)
r, code, o, _ = run(rungpu.cmd_reap, types.SimpleNamespace(older_than=60, dry_run=False))
check(
    "reap destroys only the old rungpu droplet",
    ST["droplets"][5]["destroyed"] and not ST["droplets"][1]["destroyed"] and not ST["droplets"][3]["destroyed"],
    o.strip()[:60],
)
r, code, o, _ = run(rungpu.cmd_ls, types.SimpleNamespace(prefix=None))
check("ls shows no foreign droplets", "my-web-server" not in o and "other-but-tagged" not in o)

# ---- 7. await: new -> active with a public ip, then ssh
ST["droplets"].clear()
n = 8801
ST["droplets"][n] = {
    "id": n,
    "name": "rungpu-d-x",
    "tags": ["rungpu"],
    "polls": 0,
    "destroyed": False,
    "created_at": "2026-11-07T19:00:00Z",
}
real_ready = rungpu.ssh_ready
rungpu.ssh_ready = lambda ep: True
ep, code, _, err = run(rungpu.do_await_ssh, A(), f"do:{n}")
check(
    "await: waits through 'new', returns the public ip on port 22 (private ip ignored)",
    ep and ep["host"] == "127.0.0.1" and ep["port"] == 22 and ep["kind"] == "direct" and "new" in err,
    str(ep),
)
rungpu.ssh_ready = real_ready

# ---- 8. provider any skips a provider whose key file is missing
ST["log"].clear()
rungpu.DO_KEY_FILE = "/nonexistent/do-key"
rungpu._SECRETS = None
cm, _, _, _ = run(rungpu.candidates_all, A(provider="any"))
check(
    "provider any, no DigitalOcean key file: no DO request is made",
    cm == [] and not any(p.startswith("/v2/") for m, p, b in ST["log"]),
    str(ST["log"][:2]),
)
rungpu.DO_KEY_FILE = kf
rungpu._SECRETS = None
cm, _, _, _ = run(rungpu.candidates_all, A(provider="any"))
check("provider any with only the DO key file: DO candidates", cm and all(g["_provider"] == "digitalocean" for g in cm))
cm, _, _, _ = run(rungpu.candidates_all, A(provider="any", cloud="community"))
check("provider any --cloud community: DigitalOcean left out", cm == [])

# ---- 9. key guards
ST["log"].clear()
_, code, _, err = run(rungpu.do_create, A(), g, "rungpu-" + FAKEKEY)
check(
    "a token in the droplet name is refused before any request (even though names get sanitized)",
    code == 1 and FAKEKEY not in err and not any(m == "POST" for m, p, b in ST["log"]),
)
_, code, _, err = run(rungpu.refuse_key_leak, "a remote command", f"echo {FAKEKEY}")
check("key guard covers the DigitalOcean token", code == 1 and FAKEKEY not in err)
rungpu.DO_ROOT_SAVED = rungpu.DO_ROOT
rungpu.DO_ROOT = "https://evil.example.com"
_, code, _, err = run(rungpu.dapi, "GET", "/sizes")
rungpu.DO_ROOT = rungpu.DO_ROOT_SAVED
check(
    "dapi refuses to send the token to any other host", code == 1 and "refusing to send the DigitalOcean token" in err
)

# ---- 10. full cmd_run on DigitalOcean (fake ssh executes locally)
shutil.rmtree(S + "/remote", ignore_errors=True)
os.makedirs(S + "/remote")
ST["droplets"].clear()
ST["log"].clear()
outdir = S + "/do-run-out"
shutil.rmtree(outdir, ignore_errors=True)
R = S + "/remote/res"
a = A(
    gpu=["RTX 4000 Ada"],
    command=["bash", "-c", f"mkdir -p {R}; echo do-result > {R}/r.txt; echo console-line"],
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
    print("detail, run.json:", {k: meta.get(k) for k in ("captured", "exit_code", "error", "pod_terminated")})
check(
    "cmd_run on DigitalOcean: exit 0, captured, droplet destroyed",
    rc == 0
    and meta["captured"]
    and meta["pod_terminated"]
    and all(d["destroyed"] for d in ST["droplets"].values())
    and len(ST["droplets"]) == 1,
    f"rc={rc}",
)
check(
    "run.json records provider digitalocean and the do: id",
    meta["pod"]["provider"] == "digitalocean" and meta["pod"]["id"].startswith("do:"),
    json.dumps(meta["pod"])[:100],
)
check("results fetched and verified", open(outdir + "/files/res/r.txt").read() == "do-result\n")
check(
    "cost uses the 5-minute minimum ($0.76/hr x 300 s = $0.063)",
    abs(meta["est_cost_usd"] - round(0.76 * 300 / 3600, 3)) < 1e-9,
    str(meta["est_cost_usd"]),
)
alltext = (
    cap_out.buffer.getvalue().decode(errors="replace")
    + cap_err.getvalue()
    + json.dumps(meta)
    + open(outdir + "/command.log").read()
)
check("the token appears in no output, run.json or log", FAKEKEY not in alltext)
check(
    "the token only ever travelled as the Authorization header",
    all(FAKEKEY not in json.dumps(b) for _, _, b in ST["log"]),
)

# ---- 11. gpus listing
_, code, o, _ = run(
    rungpu.cmd_gpus,
    types.SimpleNamespace(
        provider="digitalocean",
        cloud="secure",
        vendor=None,
        min_mem=0,
        min_cuda=None,
        max_cuda=None,
        max_price=3.0,
        min_reliability=0.95,
        min_inet_down=50,
    ),
)
lines = o.strip().splitlines()
check(
    "gpus --provider digitalocean: header, cheapest first, under the cap, no spot",
    lines[0].split()[0] == "$/hr"
    and all("do:secure" in l for l in lines[1:])
    and [float(l.split()[0]) for l in lines[1:]] == sorted(float(l.split()[0]) for l in lines[1:])
    and len(lines) == 4
    and "MI350X" not in o,
    "; ".join(l.split(None, 1)[1][:36] for l in lines[1:]),
)
_, code, o, _ = run(
    rungpu.cmd_gpus,
    types.SimpleNamespace(
        provider="digitalocean",
        cloud="community",
        vendor=None,
        min_mem=0,
        min_cuda=None,
        max_cuda=None,
        max_price=None,
        min_reliability=0.95,
        min_inet_down=50,
    ),
)
check("gpus --cloud community lists no DigitalOcean rows", len(o.strip().splitlines()) == 1)

# ---- 12. do-setup: scoped token (403s) prints guidance and no secrets; registers the key when allowed
ST["log"].clear()
ST["keys_mode"] = "403"
_, code, o, _ = run(rungpu.cmd_do_setup, types.SimpleNamespace(pubkey=PUB))
check(
    "do-setup with a narrow token: fingerprint, ssh_key:read hint, 'no droplet was created'",
    FP in o and "ssh_key:read" in o and "no droplet was created" in o and code is None,
    o.strip().splitlines()[1][:80],
)
check(
    "do-setup checks both default images and creates nothing",
    "image gpu-amd-base: present" in o
    and "image gpu-h100x1-base: present" in o
    and not any(m == "POST" for m, p, b in ST["log"]),
)
check("do-setup prints no token", FAKEKEY not in o)
ST["keys_mode"] = "ok"
ST["keys"] = []
ST["log"].clear()
_, code, o1, _ = run(rungpu.cmd_do_setup, types.SimpleNamespace(pubkey=PUB))
_, code, o2, _ = run(rungpu.cmd_do_setup, types.SimpleNamespace(pubkey=PUB))
check(
    "do-setup registers the public key once when the token allows it",
    "registered with DigitalOcean" in o1
    and "is registered" in o2
    and len(ST["keys"]) == 1
    and ST["keys"][0].startswith("ssh-ed25519 "),
)
# ---- a failing provider must not abort `ls`: it is reported, skipped, and flagged INCOMPLETE
import io, contextlib


def _boom():
    rungpu.die("GET digitalocean /droplets -> HTTP 401: Unauthorized")


_saved = rungpu.list_do_pods, rungpu.list_runpod_pods, rungpu.list_vast_pods, rungpu.have_key
try:
    rungpu.list_do_pods = _boom
    rungpu.list_runpod_pods = lambda: [{"id": "r1", "name": "rungpu-x", "status": "RUNNING"}]
    rungpu.list_vast_pods = lambda: []
    rungpu.have_key = lambda p: True
    rungpu.LIST_FAILED.clear()
    out, err = io.StringIO(), io.StringIO()
    ls_code = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rungpu.cmd_ls(types.SimpleNamespace(prefix=None, provider=None))
        except SystemExit as e:
            ls_code = e.code
    check(
        "ls skips a failing provider, lists the rest, says INCOMPLETE and exits 1",
        "r1" in out.getvalue()
        and "INCOMPLETE: not listed: digitalocean" in out.getvalue()
        and "digitalocean NOT listed" in err.getvalue()
        and ls_code == 1,
    )
    rungpu.LIST_FAILED.clear()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rungpu.cmd_ls(types.SimpleNamespace(prefix=None, provider="runpod"))
    check(
        "ls --provider limits the listing (failing provider not touched)",
        "INCOMPLETE" not in out.getvalue() and not rungpu.LIST_FAILED,
    )
    rungpu.have_key = lambda p: p == "digitalocean"
    try:
        rungpu.list_pods()
        fatal = False
    except SystemExit:
        fatal = True
    check("listing is fatal only when no provider could be listed", fatal)
finally:
    rungpu.list_do_pods, rungpu.list_runpod_pods, rungpu.list_vast_pods, rungpu.have_key = _saved
    rungpu.LIST_FAILED.clear()
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
