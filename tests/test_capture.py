import importlib.machinery, importlib.util, json, os, sys, types, shutil

S = __import__("os").environ.get("RUNGPU_TEST_TMP") or __import__("sys").exit(
    "run the tests through tests/run.sh: it sets up a fake HOME and a temp dir"
)
os.environ["PATH"] = S + "/bin:" + os.environ["PATH"]
os.environ["RUNGPU_REMOTE_TMP"] = S + "/remote"
l = importlib.machinery.SourceFileLoader(
    "rungpu",
    __import__("os").environ.get("RUNGPU")
    or str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rungpu"),
)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", l))
l.exec_module(rungpu)
_real = rungpu.time.sleep
rungpu.time.sleep = lambda s: _real(0.2)
EP = {"host": "h", "port": 1, "username": "u", "command": "x"}
events = []
rungpu.create_pod = lambda a: {
    "id": "pod1",
    "name": "rungpu-t-x",
    "ep": EP,
    "gpu": "FAKE",
    "hourly": 0.12,
    "cloud": "community",
    "transport": "direct",
    "provider": "runpod",
}
rungpu.terminate = lambda pid, name: events.append("terminate")


def go(label, command, fetch, timeout=30, expect_rc=None, expect_term=None, discard=False, tamper=None):
    events.clear()
    out = f"{S}/out-{label}"
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(f"{S}/remote/work", ignore_errors=True)
    shutil.rmtree(f"{S}/remote/res", ignore_errors=True)
    a = types.SimpleNamespace(
        command=command,
        out=out,
        sync=[f"{S}/src:{S}/remote/work"],
        fetch=fetch,
        exclude=[],
        timeout=timeout,
        discard_on_fail=discard,
        max_life=None,
        env=[],
    )
    try:
        rungpu.cmd_run(a)
        rc = None
    except SystemExit as e:
        rc = e.code
    m = json.load(open(out + "/run.json"))
    ok = (rc == expect_rc) and (("terminate" in events) == expect_term)
    print(
        f"{label:14} rc={rc!r:4} terminated={'terminate' in events!s:5} captured={m['captured']!s:5} "
        f"log_ok={m.get('log_verified')!s:5} {'OK' if ok else 'FAIL <<<<<'}"
    )
    return out


W = S + "/remote/work"
R = S + "/remote/res"
o = go(
    "success",
    [
        "bash",
        "-c",
        f"ls {W} > /dev/null && mkdir -p {R} && echo result-1 > {R}/r.txt && seq 1 2000 > {R}/big.txt && echo stdout-line && echo stderr-line >&2",
    ],
    [R],
    expect_rc=0,
    expect_term=True,
)
print(
    "   synced files:",
    sorted(os.listdir(W)) if os.path.isdir(W) else "missing",
    "(expect a.txt .gitignore new.txt; NOT ignored.bin)",
)
print(
    "   fetched:",
    sorted(os.listdir(o + "/files/res")),
    "| log has both streams:",
    open(o + "/command.log").read().split(),
)
go("cmd-fails", ["bash", "-c", f"mkdir -p {R} && echo partial > {R}/r.txt; exit 3"], [R], expect_rc=3, expect_term=True)
go("missing-file", ["bash", "-c", "echo hi"], [R + "/nope.txt"], expect_rc=3, expect_term=False)
go("missing+discard", ["bash", "-c", "echo hi"], [R + "/nope.txt"], expect_rc=3, expect_term=True, discard=True)
go(
    "timeout",
    ["bash", "-c", f"mkdir -p {R}; echo started > {R}/r.txt; sleep 60"],
    [R],
    timeout=2,
    expect_rc=124,
    expect_term=True,
)
