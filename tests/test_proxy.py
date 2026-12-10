import os as _os
import importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, types

S = __import__("os").environ.get("RUNGPU_TEST_TMP") or __import__("sys").exit(
    "run the tests through tests/run.sh: it sets up a fake HOME and a temp dir"
)
os.environ["PATH"] = S + "/binp:" + os.environ["PATH"]
os.environ["RUNGPU_REMOTE_TMP"] = S + "/remote"
os.makedirs(S + "/remote", exist_ok=True)
l = importlib.machinery.SourceFileLoader(
    "rungpu",
    __import__("os").environ.get("RUNGPU")
    or str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rungpu"),
)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", l))
l.exec_module(rungpu)
EP = {"host": "ssh.runpod.io", "port": 22, "username": "u-1234", "command": "ssh u-1234@ssh.runpod.io", "kind": "proxy"}
ok_all = True


def check(label, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"{label:62} {'OK' if cond else 'FAIL <<<<'} {extra}")


# 1. rssh over the proxy: rc, stdout, stderr kept apart, binary safe
r = rungpu.rssh(EP, "echo out-line; echo err-line >&2; printf '\\000\\377\\n\\r\\t'; exit 7")
check(
    "rssh: exit code, stdout, stderr separate",
    r.returncode == 7 and r.stdout == b"out-line\n\x00\xff\n\r\t" and r.stderr == b"err-line\n",
    repr(r.stdout[:20]),
)
# 2. script with quotes, $, backticks, ! and a tab
r = rungpu.rssh(
    EP, "x='a b'; echo \"$x\" `echo bt` $((2+3)) ! 'q\"q'\n\tif [ ! -f /nonexistent ]; then echo nofile; fi"
)
check("rssh: quoting / $ / backtick / ! / tab", r.stdout == b"a b bt 5 ! q\"q\nnofile\n", repr(r.stdout))
# 3. stdin via input=
r = rungpu.rssh(EP, "cat | tr a-z A-Z", input=b"hello\nbinary\x00ok\n")
check("rssh: input= becomes the script's stdin", r.stdout == b"HELLO\nBINARY\x00OK\n", repr(r.stdout))
# 4. refused without PTY (documents the real proxy behaviour the fake mimics)
r = subprocess.run(["ssh", "-p", "22", "u@h", "echo hi"], capture_output=True, text=True)
check("fake proxy refuses exec like the real one", "doesn't support PTY" in r.stdout)
# 5. push_tree over the proxy: git tree, multi-chunk
src = S + "/ptree"
shutil.rmtree(src, ignore_errors=True)
os.makedirs(src)
subprocess.run("git init -q . && git config user.email t@t && git config user.name t", shell=True, cwd=src)
open(src + "/a.txt", "w").write("tracked\n")
open(src + "/.gitignore", "w").write("*.bin\n")
open(src + "/ign.bin", "w").write("x")
os.makedirs(src + "/d")
open(src + "/d/big.dat", "wb").write(os.urandom(700_000))
open(src + "/untracked.txt", "w").write("u\n")
subprocess.run("git add a.txt .gitignore && git commit -qm i", shell=True, cwd=src)
dest = S + "/remote/work-p"
shutil.rmtree(dest, ignore_errors=True)
orig_push = rungpu.proxy_push
rungpu.proxy_push = lambda ep, tar, d, chunk=64 * 1024: orig_push(ep, tar, d, chunk)  # force several chunks
okp = rungpu.push_tree(EP, src, dest)
files = sorted(os.path.relpath(os.path.join(r, f), dest) for r, _, fs in os.walk(dest) for f in fs)
same = os.path.exists(dest + "/d/big.dat") and rungpu.sha256_file(dest + "/d/big.dat") == rungpu.sha256_file(
    src + "/d/big.dat"
)
check(
    "push_tree over proxy (chunked, .gitignore honoured)",
    okp and files == ['.gitignore', 'a.txt', 'd/big.dat', 'untracked.txt'] and same,
    str(files),
)
# 6. pull_path over the proxy, multi-chunk, sha-verified against the pod's manifest
rem = S + "/remote/res-p"
shutil.rmtree(rem, ignore_errors=True)
os.makedirs(rem + "/sub")
open(rem + "/r.txt", "w").write("result\n" * 100)
open(rem + "/sub/b.bin", "wb").write(os.urandom(900_000))
loc = S + "/pulled-p"
shutil.rmtree(loc, ignore_errors=True)
orig_pull = rungpu.proxy_pull
rungpu.proxy_pull = lambda ep, par, base, local, chunk=200 * 1024: orig_pull(ep, par, base, local, chunk)
ok, n, why = rungpu.pull_path(EP, rem, loc, tries=1)
check(
    "pull_path over proxy (chunked, per-file sha verified)",
    ok and n == 2 and rungpu.sha256_file(loc + "/res-p/sub/b.bin") == rungpu.sha256_file(rem + "/sub/b.bin"),
    f"{n} files {why}",
)
ok, n, why = rungpu.pull_path(EP, S + "/remote/does-not-exist", S + "/pulled-x", tries=1)
check("pull_path over proxy: missing path is reported", not ok and "missing" in why, why[:60])
# 7. run_detached over the proxy
os.makedirs(S + "/out-p", exist_ok=True)
rc, logok = rungpu.run_detached(
    EP,
    ["bash", "-c", "echo line1; echo line2 >&2; sleep 1; echo line3; exit 3"],
    60,
    S + "/out-p/cmd.log",
    "px-" + os.urandom(3).hex(),
)
log = open(S + "/out-p/cmd.log").read().split()
check(
    "run_detached over proxy: rc, merged log, hash verified",
    rc == 3 and logok and log == ["line1", "line2", "line3"],
    f"rc={rc} {log}",
)
rc, logok = rungpu.run_detached(
    EP, ["bash", "-c", "echo started; sleep 60"], 4, S + "/out-p/cmd2.log", "px-" + os.urandom(3).hex()
)
check(
    "run_detached over proxy: --timeout kills it (124)",
    rc == 124 and "started" in open(S + "/out-p/cmd2.log").read(),
    f"rc={rc}",
)
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
