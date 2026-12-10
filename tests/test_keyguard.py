import importlib.machinery, importlib.util, io, os, shutil, subprocess, sys, types, contextlib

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
FAKE = "rpa_FAKEFAKEFAKE0123456789abcdefghijklmnopqrstuv"  # NOT a real key
kf = S + "/fakekey"
open(kf, "w").write(FAKE + "\n")
os.chmod(kf, 0o600)
rungpu.KEY_FILE = kf
ok_all = True


def refused(label, fn, must_mention=None):
    global ok_all
    err = io.StringIO()
    code = None
    with contextlib.redirect_stderr(err):
        try:
            fn()
        except SystemExit as e:
            code = e.code
    msg = err.getvalue()
    good = code == 1 and FAKE not in msg and (must_mention is None or must_mention in msg)
    ok_all &= good
    print(f"{label:62} {'OK' if good else 'FAIL <<<<'}  [{msg.strip()[:96]}]")


def allowed(label, fn):
    global ok_all
    err = io.StringIO()
    code = "none"
    with contextlib.redirect_stderr(err):
        try:
            fn()
        except SystemExit as e:
            code = e.code
    ok_all &= code == "none"
    print(f"{label:62} {'OK' if code == 'none' else 'FAIL <<<< exit ' + str(code)}")


EP = {"host": "h", "port": 1, "username": "u", "command": "x", "kind": "direct"}
# 1-2: strings sent to a pod
refused("remote command containing the key", lambda: rungpu.rssh(EP, f"echo {FAKE}"), "a remote command")
refused("remote stdin containing the key", lambda: rungpu.rssh(EP, "cat", input=FAKE.encode()), "a remote command")
allowed("harmless remote text passes the guard", lambda: rungpu.refuse_key_leak("x", "echo hello", b"data"))
# 3: pod creation settings
refused(
    "pod creation env containing the key",
    lambda: rungpu.refuse_key_leak(
        "the pod creation request (image/env/name)", rungpu.json.dumps({"env": {"X": FAKE}})
    ),
    "pod creation",
)
# 4-6: synced files (git tree, plain dir, key straddling the 1 MB read boundary)
gt = S + "/kg-git"
shutil.rmtree(gt, ignore_errors=True)
os.makedirs(gt)
subprocess.run("git init -q . && git config user.email t@t && git config user.name t", shell=True, cwd=gt)
open(gt + "/clean.txt", "w").write("nothing secret\n")
open(gt + "/notes.md", "w").write("token: " + FAKE + "\n")
subprocess.run("git add . && git commit -qm i", shell=True, cwd=gt)
refused("git tree with a file containing the key", lambda: rungpu.refuse_key_in_tree(gt), "notes.md")
pd = S + "/kg-dir"
shutil.rmtree(pd, ignore_errors=True)
os.makedirs(pd + "/sub")
open(pd + "/sub/cfg.ini", "w").write("a=1\nkey=" + FAKE + "\n")
refused("plain dir with a nested file containing the key", lambda: rungpu.refuse_key_in_tree(pd), "cfg.ini")
bd = S + "/kg-big"
shutil.rmtree(bd, ignore_errors=True)
os.makedirs(bd)
open(bd + "/big.bin", "wb").write(b"A" * ((1 << 20) - 10) + FAKE.encode() + b"B" * 5000)
refused("key straddling the 1 MB read boundary is still found", lambda: rungpu.refuse_key_in_tree(bd), "big.bin")
cd = S + "/kg-clean"
shutil.rmtree(cd, ignore_errors=True)
os.makedirs(cd)
open(cd + "/a.txt", "w").write("hello\n")
open(cd + "/b.bin", "wb").write(os.urandom(300000))
allowed("clean tree passes the scan", lambda: rungpu.refuse_key_in_tree(cd))
open(cd + "/.git", "w").write("gitdir: x")  # a .git entry must not be scanned/trusted as a file to skip the rest
# 7: cmd_run refuses before renting any pod
rented = []
rungpu.create_pod = lambda a: rented.append(1) or sys.exit(9)
a = types.SimpleNamespace(command=["echo", FAKE], env=[], sync=[], out=S + "/kg-out1", timeout=5, discard_on_fail=False)
refused("cmd_run: command containing the key (no pod rented)", lambda: rungpu.cmd_run(a), "the command to run")
a = types.SimpleNamespace(
    command=["true"], env=["TOKEN=" + FAKE], sync=[], out=S + "/kg-out2", timeout=5, discard_on_fail=False
)
refused("cmd_run: --env containing the key (no pod rented)", lambda: rungpu.cmd_run(a), "--env")
a = types.SimpleNamespace(
    command=["true"], env=[], sync=[f"{gt}:/root/w"], out=S + "/kg-out3", timeout=5, discard_on_fail=False
)
refused("cmd_run: --sync tree containing the key (no pod rented)", lambda: rungpu.cmd_run(a), "notes.md")
ok_all &= not rented
print(f"{'no pod was rented by any refused run':62} {'OK' if not rented else 'FAIL <<<<'}")
# 8: symlinked key file refused
lk = S + "/keylink"
if os.path.lexists(lk):
    os.remove(lk)
os.symlink(kf, lk)
rungpu.KEY_FILE = lk
rungpu._SECRETS = None
rungpu.VAST_KEY_FILE = "/nonexistent/vast-key"
refused("symlinked key file is refused", lambda: rungpu.load_key(), "symlink")
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
