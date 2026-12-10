"""Regression tests for the pre-release security review: key handling, tar excludes, ssh endpoints,
argument validation, and what run.json says about the machine. No network except 127.0.0.1 fake servers."""

import contextlib
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import types

S = os.environ.get("RUNGPU_TEST_TMP")
if not S:
    sys.exit("run these tests through tests/run.sh (it sets up a fake HOME and temp dir)")
SCRIPT = os.environ.get("RUNGPU") or str(pathlib.Path(__file__).resolve().parent.parent / "rungpu")
loader = importlib.machinery.SourceFileLoader("rungpu", SCRIPT)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", loader))
loader.exec_module(rungpu)

os.environ["PATH"] = S + "/bin:" + os.environ["PATH"]  # run.sh's fake ssh, for the last cases
FAKE_KEY = "FAKE-TEST-KEY-not-a-real-token-0123456789"
ok_all = True


def check(label, cond, detail=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"{label:78} {'OK' if cond else 'FAIL <<<<'}  {'' if cond else detail}")


def dies(fn):
    """-> (exit code or None, stderr text)"""
    err, code = io.StringIO(), None
    with contextlib.redirect_stderr(err):
        try:
            fn()
        except SystemExit as e:
            code = e.code
    return code, err.getvalue()


# ---- B1: a redirect is never followed, so a key can not be re-sent to another host
seen = {"target_headers": None, "target_hit": False}


class Target(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen["target_hit"] = True
        seen["target_headers"] = dict(self.headers)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


target = http.server.HTTPServer(("127.0.0.1", 0), Target)


class Redirector(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", f"http://127.0.0.1:{target.server_address[1]}/stolen")
        self.end_headers()

    def log_message(self, *a):
        pass


redirector = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
for srv in (target, redirector):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{redirector.server_address[1]}/start"
for hdr in (None, "X-API-Key"):
    try:
        rungpu._http("GET", url, FAKE_KEY, None, (200,), True, "t", header=hdr)
        got = "no error"
    except rungpu.ApiError as e:
        got = e
    check(
        f"a 302 is an error and the key never reaches the redirect target (header={hdr})",
        isinstance(got, rungpu.ApiError) and got.status == 302 and not seen["target_hit"],
        str(got),
    )
check("the redirect error text does not quote the key", FAKE_KEY not in str(got))

# ---- key-bearing requests may only go to the provider hosts (https), or the 127.0.0.1 test servers
for bad in (
    "https://evil.example/x",
    "http://api.runpod.io/x",
    "https://api.runpod.io.evil.example/x",
    "https://console.vast.ai@evil.example/x",
):
    code, err = dies(lambda: rungpu._http("GET", bad, FAKE_KEY, None, (200,), False, "t"))
    check(f"refused to send a key to {bad}", code == 1 and "refusing to send an API key" in err and FAKE_KEY not in err)
rungpu.VAST_ROOT = "https://console.vast.ai.evil.example"
code, err = dies(lambda: rungpu.vapi("GET", "/x"))
check(
    "vapi refuses a look-alike host (prefix match is not enough)",
    code == 1 and "refusing to send the Vast key" in err,
    err,
)

# ---- B3: --exclude must reach tar BEFORE the file operands, and really keep the file out
src = pathlib.Path(S) / "ex-src"
shutil.rmtree(src, ignore_errors=True)
(src / "sub").mkdir(parents=True)
for name in ("keep.txt", ".env", "sub/also.txt", "sub/skip.log"):
    (src / name).write_text("x")
captured = {}


def fake_proxy_push(ep, tar, dest):
    tar = list(tar)
    if "-T" in tar:  # the file list is a temp file that vanishes after push_tree
        keep = S + "/ex-list"
        shutil.copy(tar[tar.index("-T") + 1], keep)
        tar[tar.index("-T") + 1] = keep
    captured["tar"] = tar
    return True


rungpu.proxy_push = fake_proxy_push
rungpu.push_tree({"kind": "proxy"}, str(src), "/x", excludes=[".env", "*.log"])
tar = captured["tar"]
last_ex = max(i for i, t in enumerate(tar) if t.startswith("--exclude="))
check("every --exclude comes before the '.' operand", last_ex < tar.index("."), str(tar))
names = subprocess.run(tar, capture_output=True)  # the real tar, writing the archive to stdout
listing = subprocess.run(["tar", "-tzf", "-"], input=names.stdout, capture_output=True).stdout.decode().split()
check(
    "the excluded files are not in the archive, the rest are",
    "./keep.txt" in listing
    and "./sub/also.txt" in listing
    and "./.env" not in listing
    and "./sub/skip.log" not in listing,
    str(listing),
)
(src / ".git").mkdir()  # git tree: the file list goes through -T
subprocess.run(["git", "init", "-q", str(src)], check=True)
subprocess.run(["git", "-C", str(src), "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"], check=True)
captured.clear()
rungpu.push_tree({"kind": "proxy"}, str(src), "/x", excludes=[".env"])
tar = captured["tar"]
check(
    "git tree: the exclude comes before -T",
    "--exclude=.env" in tar and tar.index("--exclude=.env") < tar.index("-T"),
    str(tar),
)
arch = subprocess.run(tar, capture_output=True)
listing = subprocess.run(["tar", "-tzf", "-"], input=arch.stdout, capture_output=True).stdout.decode().split()
check("git tree: .env is not archived", "keep.txt" in listing and ".env" not in listing, str(listing))

# ---- S2: user and host from a provider API are validated before they reach an ssh command line
for user, host in (
    ("-oProxyCommand=touch /tmp/pwned", "1.2.3.4"),
    ("root", "-oProxyCommand=x"),
    ("", "h"),
    ("root", "host name"),
    ("root", "h;rm"),
    ("a b", "h"),
):
    code, err = dies(lambda: rungpu.ep_target({"username": user, "host": host, "port": 22}))
    check(f"ssh endpoint refused: {user!r}@{host!r}", code == 1 and "odd-looking endpoint" in err, err)
for port in (0, 70000, "x", None):
    code, _ = dies(lambda: rungpu.ep_target({"username": "root", "host": "1.2.3.4", "port": port}))
    check(f"ssh endpoint refused: port {port!r}", code == 1)
good = [
    ("root", "203.0.113.5", 22),
    ("ubuntu", "ec2-1-2-3-4.compute-1.amazonaws.com", "2222"),
    ("b616919e-aaaa-bbbb-cccc-0123456789ab", "198.51.100.7", 43000),
    ("root", "2001:db8::1", 22),
]
for user, host, port in good:
    check(
        f"ssh endpoint accepted: {user}@{host}:{port}",
        rungpu.ep_target({"username": user, "host": host, "port": port}) == f"{user}@{host}",
    )
cmd = rungpu.ssh_cmd({"username": "root", "host": "203.0.113.5", "port": 22})
check(
    "ssh_cmd is non-interactive and forwards nothing",
    all(o in cmd for o in ("BatchMode=yes", "ForwardAgent=no", "ForwardX11=no", "ServerAliveInterval=15")),
    str(cmd),
)


# ---- S3: arguments are checked before any machine is rented
def va(**kw):
    ns = dict(env=[], sync=[], fetch=[], min_cuda=None, max_cuda=None, provider="runpod", image="img")
    ns.update(kw)
    return types.SimpleNamespace(**ns)


for label, kw in (
    ("--env without '='", dict(env=["FOO"])),
    ("--env with a bad name", dict(env=["1X=y"])),
    ("--sync without ':'", dict(sync=["/tmp"])),
    ("--sync with a relative remote dir", dict(sync=[f"{S}:work"])),
    ("--sync of a missing dir", dict(sync=["/nonexistent-dir-xyz:/w"])),
    ("--min-cuda that is not a version", dict(min_cuda="twelve")),
    ("--max-cuda that is not a version", dict(max_cuda="12.4.1.x")),
    ("two --fetch paths with the same name", dict(fetch=["/a/out", "/b/out"])),
    ("a missing --image on RunPod", dict(image=None)),
    ("--env value with a space on Vast", dict(env=["A=b c"], provider="vast")),
):
    code, err = dies(lambda: rungpu.validate_args(va(**kw)))
    check(f"validate_args refuses {label}", code == 1 and err.startswith("rungpu:"), err)
code, err = dies(
    lambda: rungpu.validate_args(
        va(env=["A=b c", "TOKEN=x=y"], sync=[f"{S}:/w"], fetch=["/a/out", "/a/other/"], min_cuda="12.4", max_cuda="13")
    )
)
check("validate_args accepts good arguments", code is None, err)
code, err = dies(lambda: rungpu.validate_args(va(image=None, provider="digitalocean")))
check("--image is optional where it is ignored (DigitalOcean)", code is None, err)

# ---- S8: --env values never reach run.json
check(
    "redact_argv hides --env values (both spellings), keeps names and the command after --",
    rungpu.redact_argv(
        ["rungpu", "run", "--env", "TOKEN=hunter2", "--env=B=s3cret", "--gpu", "x", "--", "echo", "--env", "K=V"]
    )
    == ["rungpu", "run", "--env", "TOKEN=<redacted>", "--env=B=<redacted>", "--gpu", "x", "--", "echo", "--env", "K=V"],
    str(rungpu.redact_argv(["rungpu", "run", "--env", "TOKEN=hunter2", "--env=B=s3cret"])),
)

# ---- S5: a hostile machine can not drive the terminal
check(
    "control characters are dropped before output reaches a terminal",
    rungpu._tty_safe(b"ok\n\x1b]0;pwned\x07\x1b[2Jtext\ttab\r\n") == b"ok\n?]0;pwned??[2Jtext\ttab\r\n",
)

# ---- S6: reap says so when it can not tell how old a machine is, and fails when a listing was incomplete
rungpu.list_pods = lambda providers=None: [{"id": "p1", "name": "rungpu-x", "status": "RUNNING"}]
rungpu.terminate_id = lambda pid: (_ for _ in ()).throw(AssertionError("reaped a machine of unknown age"))
code, err = dies(lambda: rungpu.cmd_reap(types.SimpleNamespace(older_than=1, dry_run=False)))
check("reap skips a machine of unknown age and names it", code is None and "age unknown, NOT reaped: p1" in err, err)
rungpu.LIST_FAILED[:] = ["vast"]
code, err = dies(lambda: rungpu.cmd_reap(types.SimpleNamespace(older_than=1, dry_run=True)))
check("reap exits 1 when a provider could not be listed", code == 1 and "INCOMPLETE" in err, err)
code, _ = dies(lambda: rungpu.cmd_ls(types.SimpleNamespace(provider=None, prefix=None)))
check("ls exits 1 when a provider could not be listed", code == 1)
rungpu.LIST_FAILED[:] = []

# ---- S10: a missing ssh key is a clear message, and another common key is used when id_rsa.pub is absent
home = pathlib.Path(os.environ["HOME"])
shutil.rmtree(home / ".ssh", ignore_errors=True)
code, err = dies(lambda: rungpu.resolve_pubkey(None))
check("no ssh public key at all: clean message, no traceback", code == 1 and "ssh-keygen" in err, err)
(home / ".ssh").mkdir()
(home / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAAFAKE test\n")
check("falls back to id_ed25519.pub", rungpu.resolve_pubkey(None) == str(home / ".ssh" / "id_ed25519.pub"))
(home / ".ssh" / "id_rsa.pub").write_text("ssh-rsa AAAAFAKE test\n")
check("id_rsa.pub stays the default when it exists", rungpu.resolve_pubkey(None) == str(home / ".ssh" / "id_rsa.pub"))
check(
    "--pubkey is used as given", rungpu.resolve_pubkey(str(home / ".ssh" / "id_ed25519.pub")).endswith("id_ed25519.pub")
)
shutil.rmtree(home / ".ssh", ignore_errors=True)

# ---- remote temp dir overrides are pasted into shell lines, so they must be plain paths
os.environ["RUNGPU_REMOTE_TMP"] = "/tmp/x; touch /tmp/pwned"
code, err = dies(lambda: rungpu.rtmp())
check("RUNGPU_REMOTE_TMP with shell characters is refused", code == 1 and "RUNGPU_REMOTE_TMP" in err, err)
os.environ["RUNGPU_REMOTE_TMP"] = "/tmp/ok-dir_1.2"
check("a plain RUNGPU_REMOTE_TMP is accepted", rungpu.rtmp() == "/tmp/ok-dir_1.2")
del os.environ["RUNGPU_REMOTE_TMP"]

# ---- S4: run.json and RUNGPU_RESULT tell the truth about the machine
EP = {"host": "203.0.113.9", "port": 22, "username": "root", "command": "x"}
POD = {
    "id": "pod1",
    "name": "rungpu-t-x",
    "ep": EP,
    "gpu": "FAKE",
    "hourly": 0.12,
    "cloud": "community",
    "transport": "direct",
    "provider": "runpod",
}


def run_once(label, create, terminate, sync=None):
    out = f"{S}/sec-{label}"
    shutil.rmtree(out, ignore_errors=True)
    rungpu.create_pod, rungpu.terminate = create, terminate
    a = types.SimpleNamespace(
        command=["true"],
        out=out,
        sync=sync or [],
        fetch=[],
        exclude=[],
        timeout=30,
        discard_on_fail=False,
        env=[],
        keep=False,
    )
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        try:
            rungpu.cmd_run(a)
            code = None
        except SystemExit as e:
            code = e.code
    meta = json.load(open(out + "/run.json"))
    last = [ln for ln in buf.getvalue().splitlines() if ln.startswith("RUNGPU_RESULT ")]
    return code, meta, (json.loads(last[-1].split(" ", 1)[1]) if last else None)


def terminate_fails(pid, name):
    print(f"rungpu: FAILED to terminate {pid}", file=sys.stderr)
    sys.exit(1)


code, meta, res = run_once("termfail", lambda a: dict(POD), terminate_fails, sync=["/nonexistent:/w"])
check(
    "a failed terminate: exit 1, run.json and RUNGPU_RESULT say the machine is NOT terminated",
    code == 1
    and meta["pod_terminated"] is False
    and meta.get("error") == "terminate_failed"
    and res
    and res["pod_terminated"] is False,
    f"{code} {meta.get('pod_terminated')} {res}",
)
check("nothing was synced or run: captured is False, not True", meta["captured"] is False, str(meta.get("captured")))


def create_fails_keeping(a):
    a.pod_left_running = True
    sys.exit(1)


code, meta, res = run_once("createfail-left", create_fails_keeping, lambda p, n: None)
check(
    "create failed but the machine is still running: pod_terminated is False",
    meta["pod_terminated"] is False and res and res["pod_terminated"] is False,
    str(meta),
)


def create_fails_clean(a):
    a.pod_left_running = False
    sys.exit(1)


code, meta, res = run_once("createfail-clean", create_fails_clean, lambda p, n: None)
check("create failed and nothing is running: pod_terminated is True", meta["pod_terminated"] is True, str(meta))
os.environ["RUNGPU_REMOTE_TMP"] = S + "/remote"
code, meta, res = run_once("ok", lambda a: dict(POD), lambda p, n: None, sync=[f"{S}/src:{S}/remote/sec-work"])
check(
    "a good run still reports pod_terminated true and captured true",
    code == 0 and meta["pod_terminated"] is True and meta["captured"] is True and res["pod_terminated"] is True,
    str(meta),
)

# ---- QuickPod needs the API call to come from the IPv4 address ssh will use: chosen per request, not by patching the resolver
import socket

try:

    class Dual(http.server.HTTPServer):
        address_family = socket.AF_INET6

    seen_peer = []

    class Peer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen_peer.append(self.client_address[0])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    dual = Dual(("::", 0), Peer)  # listens on IPv6 and (dual-stack) IPv4
    threading.Thread(target=dual.serve_forever, daemon=True).start()
    u = f"http://localhost:{dual.server_address[1]}/x"
    rungpu._http("GET", u, None, None, (200,), False, "t")
    rungpu._http("GET", u, None, None, (200,), False, "t", ipv4=True)
    check(
        "ipv4=True connects over IPv4 even when 'localhost' also resolves to ::1",
        len(seen_peer) == 2 and seen_peer[1].endswith("127.0.0.1"),
        str(seen_peer),
    )
except OSError as e:
    print(f"skipped the IPv4 test: no IPv6 on this host ({e}); ALL OK")

# ---- B2: closing the terminal (SIGHUP) or `kill` (SIGTERM) is handled like Ctrl-C: cleanup runs, exit 130
import signal
import time

for signame in ("SIGHUP", "SIGTERM", "SIGQUIT"):

    def send(a, signame=signame):
        os.kill(os.getpid(), getattr(signal, signame))
        time.sleep(2)  # the handler raises before this ends

    rungpu.cmd_ls = send
    sys.argv = ["rungpu", "ls"]
    code, err = dies(rungpu.main)
    check(
        f"{signame} during a command: exit 130 and a pointer to `rungpu ls`",
        code == 130 and "rungpu ls" in err,
        f"{code} {err}",
    )
rungpu.cmd_ls = lambda a: None
sys.argv = ["rungpu", "--version"]
code, _ = dies(rungpu.main)
check("--version works", code == 0)
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
