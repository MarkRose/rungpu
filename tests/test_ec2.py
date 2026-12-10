"""Tests for the EC2 provider in rungpu with a FAKE AWS client (no network, no real credentials:
the AWS SDK is pointed at made-up env credentials and nonexistent config files, IMDS is off)."""

import base64, contextlib, importlib.machinery, importlib.util, io, json, os, sys, types
from datetime import datetime, timezone

S = __import__("os").environ.get("RUNGPU_TEST_TMP") or __import__("sys").exit(
    "run the tests through tests/run.sh: it sets up a fake HOME and a temp dir"
)
os.environ["PATH"] = S + "/bin:" + os.environ["PATH"]  # fake direct-ssh: runs "remote" commands locally
os.environ["RUNGPU_REMOTE_TMP"] = S + "/remote"
os.makedirs(S + "/remote", exist_ok=True)
for k in list(os.environ):
    if k.startswith("AWS_"):
        del os.environ[k]
FAKE_AKID, FAKE_SECRET = "FAKE-AKID-NOT-REAL-0000", "fake/secret/NOT/real/0123456789abcdefghijk"  # NOT real
os.environ.update(
    AWS_ACCESS_KEY_ID=FAKE_AKID,
    AWS_SECRET_ACCESS_KEY=FAKE_SECRET,
    AWS_SHARED_CREDENTIALS_FILE=S + "/no-aws-credentials",
    AWS_CONFIG_FILE=S + "/no-aws-config",
    AWS_EC2_METADATA_DISABLED="true",
    AWS_DEFAULT_REGION="us-east-1",
)
l = importlib.machinery.SourceFileLoader(
    "rungpu",
    __import__("os").environ.get("RUNGPU")
    or str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rungpu"),
)
rungpu = importlib.util.module_from_spec(importlib.util.spec_from_loader("rungpu", l))
l.exec_module(rungpu)
_real_sleep = rungpu.time.sleep
rungpu.time.sleep = lambda s: _real_sleep(0.01)
try:
    from botocore.exceptions import ClientError
except ImportError:  # the EC2 provider is optional (needs boto3)
    print("skipped: boto3 is not installed (pip install boto3); ALL OK")
    sys.exit(0)

rungpu.KEY_FILE = "/nonexistent/runpod-key"
rungpu.VAST_KEY_FILE = "/nonexistent/vast-key"
rungpu.DO_KEY_FILE = "/nonexistent/do-key"
rungpu._SECRETS = None
rungpu.EC2_CONF = S + "/ec2/config"
rungpu.EC2_REGIONS_USED = S + "/ec2/regions-used"
for f in (rungpu.EC2_CONF, rungpu.EC2_REGIONS_USED):
    if os.path.exists(f):
        os.remove(f)
PUB = S + "/ec2_test_key.pub"
open(PUB, "w").write("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFAKE user@laptop\n")

ok_all = True


def check(label, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"{label:74} {'OK' if cond else 'FAIL <<<<'} {extra}")


def run(f, *args, **kw):
    o, e = (io.TextIOWrapper(io.BytesIO(), write_through=True) for _ in "oe")
    code = res = None
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        try:
            res = f(*args, **kw)
        except SystemExit as x:
            code = x.code
    return res, code, o.buffer.getvalue().decode(errors="replace"), e.buffer.getvalue().decode(errors="replace")


def cerr(code, msg="", status=400):
    return ClientError({"Error": {"Code": code, "Message": msg}, "ResponseMetadata": {"HTTPStatusCode": status}}, "op")


# ---------------------------------------------------------------- fake AWS
PRICES = {
    ("g4dn.xlarge", "us-east-1", "Linux"): 0.526,
    ("g4dn.xlarge", "us-east-1", "Windows"): 0.71,
    ("g5.xlarge", "us-east-1", "Linux"): 1.006,
    ("g6.xlarge", "us-east-1", "Linux"): 0.8048,
    ("g4dn.xlarge", "us-west-2", "Linux"): 0.526,
    ("g4dn.xlarge", "us-west-2", "Windows"): 0.71,
}
OFFERED = {"us-east-1": ["g4dn.xlarge", "g5.xlarge", "g6.xlarge", "g4ad.xlarge"], "us-west-2": ["g4dn.xlarge"]}
IMAGES = [
    {
        "ImageId": "ami-win-tesla",
        "Name": "Windows_Server-2022-English-Full-NVIDIA-Tesla-2026.10.01",
        "Platform": "windows",
        "CreationDate": "2026-10-01",
        "RootDeviceName": "/dev/sda1",
    },
    {
        "ImageId": "ami-win-gaming-old",
        "Name": "Windows_Server-2022-English-Full-NVIDIA-Gaming-2026.01.01",
        "Platform": "windows",
        "CreationDate": "2026-01-01",
        "RootDeviceName": "/dev/sda1",
    },
    {
        "ImageId": "ami-win-gaming",
        "Name": "Windows_Server-2022-English-Full-NVIDIA-Gaming-2026.10.01",
        "Platform": "windows",
        "CreationDate": "2026-10-01",
        "RootDeviceName": "/dev/sda1",
    },
    {
        "ImageId": "ami-dlami",
        "Name": "Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04)",
        "CreationDate": "2026-10-01",
        "RootDeviceName": "/dev/sda1",
    },
]
ST = {"calls": [], "insts": {}, "no_capacity": set(), "quota": False, "keypair": True, "sg": True, "n": 0, "lag": 0}


def glob_match(pat, name):
    import fnmatch

    return fnmatch.fnmatchcase(name, pat)


class Fake:
    def __init__(self, region, service):
        self.region, self.service = region, service

    def __getattr__(self, name):
        def call(**kw):
            ST["calls"].append((self.service, self.region, name, kw))
            return getattr(self, "_" + name)(**kw)

        return call

    def _get_products(self, Filters, **kw):
        f = {x["Field"]: x["Value"] for x in Filters}
        p = PRICES.get((f["instanceType"], f["regionCode"], f["operatingSystem"]))
        if p is None:
            return {"PriceList": []}
        return {
            "PriceList": [
                json.dumps(
                    {"terms": {"OnDemand": {"X": {"priceDimensions": {"Y": {"pricePerUnit": {"USD": str(p)}}}}}}}
                )
            ]
        }

    def _describe_instance_type_offerings(self, **kw):
        return {"InstanceTypeOfferings": [{"InstanceType": t} for t in OFFERED.get(self.region, [])]}

    def _get_parameter(self, Name):
        if "deeplearning" in Name:
            return {"Parameter": {"Value": "ami-dlami"}}
        raise cerr("ParameterNotFound", Name)

    def _describe_images(self, ImageIds=None, Owners=None, Filters=None):
        if ImageIds:
            return {"Images": [i for i in IMAGES if i["ImageId"] in ImageIds]}
        pats = next(x["Values"] for x in Filters if x["Name"] == "name")
        win = any(x["Name"] == "platform" for x in Filters)
        return {
            "Images": [
                i
                for i in IMAGES
                if any(glob_match(p, i["Name"]) for p in pats) and (not win or i.get("Platform") == "windows")
            ]
        }

    def _describe_key_pairs(self, KeyNames):
        if not ST["keypair"]:
            raise cerr("InvalidKeyPair.NotFound", "no key")
        return {"KeyPairs": [{"KeyName": KeyNames[0]}]}

    def _describe_security_groups(self, Filters):
        return {"SecurityGroups": [{"GroupId": "sg-123"}] if ST["sg"] else []}

    def _run_instances(self, DryRun=False, **kw):
        if self.region in ST["no_capacity"]:
            raise cerr("InsufficientInstanceCapacity", "We currently do not have sufficient capacity")
        if ST["quota"]:
            raise cerr("VcpuLimitExceeded", "You have requested more vCPU capacity than your current vCPU limit of 0")
        if DryRun:
            raise cerr("DryRunOperation", "Request would have succeeded, but DryRun flag is set.", 412)
        ST["n"] += 1
        iid = f"i-{ST['n']:017x}"
        plat = "windows" if kw["ImageId"].startswith("ami-win") else None
        ST["insts"][iid] = {
            "InstanceId": iid,
            "Tags": kw["TagSpecifications"][0]["Tags"],
            "Platform": plat,
            "region": self.region,
            "polls": 0,
            "state": "pending",
            "LaunchTime": datetime(2026, 11, 9, tzinfo=timezone.utc),
        }
        return {"Instances": [{"InstanceId": iid}]}

    def _view(self, i):
        v = {k: i[k] for k in ("InstanceId", "Tags", "LaunchTime")}
        if i["Platform"]:
            v["Platform"] = i["Platform"]
        v["State"] = {"Name": i["state"]}
        if i["state"] == "running":
            v["PublicIpAddress"] = "127.0.0.1"
        return v

    def _describe_instances(self, Filters=(), InstanceIds=None, **kw):
        out = []
        for i in ST["insts"].values():
            if i["region"] != self.region:
                continue
            if InstanceIds and i["InstanceId"] not in InstanceIds:
                continue
            if InstanceIds:
                i["polls"] += 1
                if i["state"] == "pending" and i["polls"] > 1:
                    i["state"] = "running"
            tagf = [f for f in Filters if f["Name"].startswith("tag:")]
            tags = {t["Key"]: t["Value"] for t in i["Tags"]}
            if any(tags.get(f["Name"][4:]) not in f["Values"] for f in tagf):
                continue
            sf = [f for f in Filters if f["Name"] == "instance-state-name"]
            if sf and i["state"] not in sf[0]["Values"]:
                continue
            out.append(self._view(i))
        if InstanceIds and not out:
            raise cerr("InvalidInstanceID.NotFound", "nope")
        return {"Reservations": [{"Instances": out}] if out else []}

    def _terminate_instances(self, InstanceIds):
        if ST["lag"] > 0:
            ST["lag"] -= 1
            raise cerr("InvalidInstanceID.NotFound", "The instance ID does not exist")
        for x in InstanceIds:
            ST["insts"][x]["state"] = "terminated"
        return {}


rungpu.ec2_client = lambda region, service="ec2": Fake(region, service)


def A(**kw):
    d = dict(
        prefix="rungpu-e-",
        task="t",
        gpu=["T4"],
        image="ignored",
        max_price=1.0,
        count=1,
        cloud="secure",
        disk=50,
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
        provider="ec2",
        region=["us-east-1"],
        ec2_os="linux",
        ec2_ami=None,
        pubkey=PUB,
        min_reliability=0.95,
        min_inet_down=50,
    )
    d.update(kw)
    return types.SimpleNamespace(**d)


# ---- 1. opt-in: nothing EC2 happens unless asked
check("no ~/.config/rungpu/ec2/config: have_key('ec2') is false (ls/reap skip EC2)", not rungpu.have_key("ec2"))
ST["calls"].clear()
res, code, _, _ = run(rungpu.candidates_all, A(provider="any"))
check("--provider any never consults EC2", not ST["calls"], str(ST["calls"][:2]))
check("the SDK session is not even created for other providers", rungpu._EC2_SESSION is None)

# ---- 2. credentials come from the AWS SDK and join the leak guard
s, code, _, _ = run(rungpu.ec2_session)
check("boto3 Session found the (fake env) credentials", code is None and s is not None)
check(
    "AWS secret and access key id are now in the key guard",
    FAKE_SECRET.encode() in rungpu.secrets() and FAKE_AKID.encode() in rungpu.secrets(),
)
_, code, _, err = run(rungpu.refuse_key_leak, "a test", f"echo {FAKE_SECRET}")
check("a command containing the AWS secret is refused", code == 1 and "refusing" in err)
saved = rungpu._EC2_SESSION
rungpu._EC2_SESSION = None
for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
    os.environ.pop(k)
_, code, _, err = run(rungpu.ec2_session)
check("no credentials anywhere: clear error, no crash", code == 1 and "found no credentials" in err, err.strip()[:80])
os.environ.update(AWS_ACCESS_KEY_ID=FAKE_AKID, AWS_SECRET_ACCESS_KEY=FAKE_SECRET)
rungpu._EC2_SESSION = saved

# ---- 3. regions
check("--region wins", rungpu.ec2_regions(A(region=["eu-west-1", "us-east-1"])) == ["eu-west-1", "us-east-1"])
check(
    "no --region and no config: the SDK default region (AWS_DEFAULT_REGION)",
    rungpu.ec2_regions(A(region=None)) == ["us-east-1"],
)
check("ids carry the region", rungpu.ec2_split("ec2:us-west-2:i-0abc") == ("us-west-2", "i-0abc"))

# ---- 4. candidates and prices
c, _, _, _ = run(rungpu.ec2_candidates, A(gpu=["T4"]))
check(
    "--gpu T4 -> g4dn.xlarge at the Price List API's Linux price",
    [(x["_type"], x["price"]["secure"]) for x in c] == [("g4dn.xlarge", 0.526)],
)
c, _, _, _ = run(rungpu.ec2_candidates, A(gpu=["g5.xlarge"]))
check("--gpu can name the instance type", [x["_type"] for x in c] == ["g5.xlarge"] and c[0]["id"] == "A10G")
c, _, _, _ = run(rungpu.ec2_candidates, A(gpu=["T4"], ec2_os="windows", region=["us-west-2", "us-east-1"]))
check(
    "Windows uses the Windows price; equal prices keep --region order",
    [(x["_region"], x["price"]["secure"]) for x in c] == [("us-west-2", 0.71), ("us-east-1", 0.71)],
)
c, _, _, _ = run(rungpu.ec2_candidates, A(gpu=["A10G"], ec2_os="windows"))
check("a Windows type with no readable price is skipped (never treated as cheap)", c == [])
c, _, _, _ = run(rungpu.ec2_candidates, A(gpu=["nothing"], fallback_any=True, max_price=0.9))
check(
    "--fallback-any: NVIDIA types under --max-price, cheapest first (AMD g4ad left out)",
    [x["_type"] for x in c] == ["g4dn.xlarge", "g6.xlarge"],
    str([x["_type"] for x in c]),
)
c, _, _, err = run(rungpu.ec2_candidates, A(env=["X=1"]))
check("--env makes EC2 drop out, with a note", c == [] and "no --env" in err)
c, _, _, _ = run(rungpu.ec2_candidates, A(min_cuda="12.4"))
check("--min-cuda drops EC2 (host CUDA cannot be checked before launch)", c == [])

# ---- 5. AMIs
ami, root, nm = rungpu.ec2_ami(A(), "us-east-1", "linux", "NVIDIA")
check("Linux default AMI from the DLAMI SSM parameter", ami == "ami-dlami")
ami, root, nm = rungpu.ec2_ami(A(), "us-east-1", "windows", "NVIDIA")
check("Windows default: newest NVIDIA *Gaming* image preferred over Tesla", ami == "ami-win-gaming", nm)
ami, _, _ = rungpu.ec2_ami(A(ec2_ami="name:*Tesla*"), "us-east-1", "windows", "NVIDIA")
check("--ec2-ami name:GLOB picks by name", ami == "ami-win-tesla")
_, code, _, err = run(rungpu.ec2_ami, A(ec2_ami="ami-dlami"), "us-east-1", "windows", "NVIDIA")
check("a Linux AMI with --ec2-os windows is refused", code == 1 and "is linux" in err)

# ---- 6. with the EC2_LAUNCH_ENABLED switch off, a create is a DryRun only
check("launching is enabled by default", rungpu.EC2_LAUNCH_ENABLED is True)
rungpu.EC2_LAUNCH_ENABLED = False
ST["calls"].clear()
g = run(rungpu.ec2_candidates, A(ec2_os="windows"))[0][0]
_, code, _, err = run(rungpu.ec2_create, A(ec2_os="windows"), g, "rungpu-e-t-20261109T000000")
ri = [c for c in ST["calls"] if c[2] == "run_instances"]
check(
    "create sends ONE run_instances, with DryRun=True, then stops",
    len(ri) == 1
    and ri[0][3].get("DryRun") is True
    and code == 1
    and "dry run OK" in err
    and "nothing was created" in err,
    err.strip()[-120:],
)
check("no instance exists afterwards", not ST["insts"])
kw = ri[0][3]
tags = {t["Key"]: t["Value"] for t in kw["TagSpecifications"][0]["Tags"]}
check(
    "instance and volume tagged rungpu-owner=rungpu + rungpu- Name",
    tags.get("rungpu-owner") == "rungpu"
    and tags["Name"].startswith("rungpu-")
    and [t["ResourceType"] for t in kw["TagSpecifications"]] == ["instance", "volume"],
)
check(
    "root volume deleted on termination; shutdown terminates; IMDSv2",
    kw["BlockDeviceMappings"][0]["Ebs"]["DeleteOnTermination"]
    and kw["InstanceInitiatedShutdownBehavior"] == "terminate"
    and kw["MetadataOptions"]["HttpTokens"] == "required",
)
check("no instance profile (no AWS credentials on the instance)", "IamInstanceProfile" not in kw)
check(
    "Windows: Gaming AMI, Administrator, user data enables OpenSSH + our PUBLIC key + ACLs",
    kw["ImageId"] == "ami-win-gaming"
    and tags["rungpu-user"] == "Administrator"
    and "enableOpenSsh" in kw["UserData"]
    and "AAAAC3NzaC1lZDI1NTE5AAAAIFAKE" in kw["UserData"]
    and "icacls" in kw["UserData"],
)
check("Windows root volume is at least 30 GB", kw["BlockDeviceMappings"][0]["Ebs"]["VolumeSize"] >= 30)
check("nothing secret in the request", FAKE_SECRET not in json.dumps(kw) and FAKE_AKID not in json.dumps(kw))
ST["calls"].clear()
_, code, _, err = run(rungpu.ec2_create, A(), run(rungpu.ec2_candidates, A())[0][0], "rungpu-e-t-1")
kw = [c for c in ST["calls"] if c[2] == "run_instances"][0][3]
check("Linux: DLAMI, no user data", kw["ImageId"] == "ami-dlami" and "UserData" not in kw)
_, code, _, err = run(rungpu.ec2_create, A(), g, f"rungpu-e-{FAKE_SECRET}")
check("an AWS secret in the instance name is refused before any call", code == 1 and "refusing" in err)
ST["keypair"] = False
_, code, _, err = run(rungpu.ec2_create, A(), g, "rungpu-e-t-1")
check("missing key pair: points at ec2-setup --create", code == 1 and "ec2-setup" in err)
ST["keypair"] = True
_, code, _, err = run(rungpu.create_pod, A(ec2_os="windows"))
check(
    "rungpu up --provider ec2 ends at the dry run (exit 1), nothing created",
    code == 1 and "dry run OK" in err and not ST["insts"],
)
check("no region was recorded by a dry run", not os.path.exists(rungpu.EC2_REGIONS_USED))

# ---- 7. the live path (EC2_LAUNCH_ENABLED switched on HERE ONLY, against the fake): Linux end to end
rungpu.EC2_LAUNCH_ENABLED = True
ST["no_capacity"] = {"us-east-1"}
out = S + "/ec2-run1"
import shutil

shutil.rmtree(out, ignore_errors=True)
a = A(
    region=["us-east-1", "us-west-2"],
    out=out,
    sync=[],
    fetch=[S + "/remote/ec2res"],
    exclude=[],
    discard_on_fail=False,
    timeout=60,
    command=["bash", "-c", f"mkdir -p {S}/remote/ec2res && echo hi > {S}/remote/ec2res/r.txt && echo ran-ok"],
)
_, code, so, err = run(rungpu.cmd_run, a)
meta = json.load(open(out + "/run.json"))
check(
    "no capacity in us-east-1 -> launched in us-west-2",
    meta["pod"]["id"].startswith("ec2:us-west-2:i-"),
    meta["pod"]["id"],
)
check(
    "command ran, result fetched and verified, exit 0",
    code == 0 and meta["captured"] and "ran-ok" in open(out + "/command.log").read(),
    err[-300:],
)
iid = meta["pod"]["id"].split(":")[2]
check("instance terminated after the run", ST["insts"][iid]["state"] == "terminated")
check(
    "every region tried is recorded before the attempt (for ls/reap)",
    open(rungpu.EC2_REGIONS_USED).read().split() == ["us-east-1", "us-west-2"],
)
ST["no_capacity"] = {"us-east-1", "us-west-2"}
_, code, _, err = run(rungpu.create_pod, A(region=["us-east-1", "us-west-2"]))
check(
    "no capacity anywhere -> exit 4, nothing billed",
    code == rungpu.NO_CAPACITY and "EC2 had no capacity" in err,
    err.strip()[-100:],
)
ST["no_capacity"] = set()
ST["quota"] = True
_, code, _, err = run(rungpu.create_pod, A())
check("GPU vCPU quota 0 -> clear message, exit 1", code == 1 and "quota" in err)
ST["quota"] = False

p, code, _, _ = run(rungpu.create_pod, A())
pods, code2, _, _ = run(rungpu.list_pods, ["ec2"])
check(
    "launched WITHOUT ~/.config/rungpu/ec2/config: ls still finds it (regions-used)",
    not os.path.exists(rungpu.EC2_CONF) and rungpu.have_key("ec2") and [x["id"] for x in pods] == [p["id"]],
    str(code2),
)
ST["lag"] = 2
_, code, _, err = run(rungpu.terminate_id, p["id"])
check(
    "terminate right after launch retries through NotFound (eventual consistency)",
    code is None and ST["insts"][p["id"].split(":")[2]]["state"] == "terminated" and ST["lag"] == 0,
    err[-100:],
)
os.makedirs(os.path.dirname(rungpu.EC2_CONF), exist_ok=True)
json.dump({"regions": ["eu-west-1"]}, open(rungpu.EC2_CONF, "w"))
check(
    "config rewritten to other regions: launched-in regions are still swept",
    set(rungpu.ec2_list_regions()) == {"eu-west-1", "us-east-1", "us-west-2"},
    str(rungpu.ec2_list_regions()),
)
os.remove(rungpu.EC2_CONF)

# ---- 8. ls / down guards
os.makedirs(os.path.dirname(rungpu.EC2_CONF), exist_ok=True)
json.dump({"regions": ["us-east-1"]}, open(rungpu.EC2_CONF, "w"))
check("config present: have_key('ec2')", rungpu.have_key("ec2"))
p, code, _, _ = run(rungpu.create_pod, A(keep=False))
ST["insts"]["i-foreign"] = {
    "InstanceId": "i-foreign",
    "Tags": [{"Key": "Name", "Value": "prod-db"}, {"Key": "rungpu-owner", "Value": "rungpu"}],
    "Platform": None,
    "region": "us-east-1",
    "polls": 9,
    "state": "running",
    "LaunchTime": datetime(2026, 1, 1, tzinfo=timezone.utc),
}
pods, code, _, _ = run(rungpu.list_pods, ["ec2"])
check(
    "ls sweeps config + recorded regions, lists only rungpu-* ones",
    code is None and [x["id"] for x in pods] == [p["id"]],
    str([x["id"] for x in pods]),
)
_, code, _, err = run(rungpu.terminate_id, "ec2:us-east-1:i-foreign")
check(
    "terminating a non-rungpu- instance is refused",
    code == 1 and "refusing" in err and ST["insts"]["i-foreign"]["state"] == "running",
)
run(rungpu.terminate_id, p["id"])
check("terminating ours works", ST["insts"][p["id"].split(":")[2]]["state"] == "terminated")
_, code, _, _ = run(rungpu.terminate_id, "ec2:us-east-1:i-00000000000000bad")
check("terminating something already gone is fine", code is None)
rungpu.EC2_LAUNCH_ENABLED = False

# ---- 9. Windows remote scripts (generation only; NOT executed: no Windows here)
cmd = rungpu.win_ps("Write-Output 'x'")
enc = cmd.rsplit(" ", 1)[1]
check(
    "win_ps: one cmd.exe/PowerShell-safe command line, UTF-16LE base64",
    cmd.startswith("powershell -NoProfile") and base64.b64decode(enc).decode("utf-16-le").endswith("Write-Output 'x'"),
)
_, code, _, err = run(rungpu.win_ps, f"echo {FAKE_SECRET}")
check("win_ps checks the plain script for keys (before encoding hides them)", code == 1 and "refusing" in err)
check(
    "win_split C:/work/out -> (C:\\work, out); C:/x -> (C:\\, x)",
    rungpu.win_split("C:/work/out") == ("C:\\work", "out") and rungpu.win_split("C:/x") == ("C:\\", "x"),
)
_, code, _, _ = run(rungpu.win_path, "/tmp/x")
check("non-Windows remote path refused for a Windows instance", code == 1)
rc = rungpu.win_run_cmd(["myapp.exe", "-tf", "1 2"], "C:\\ProgramData\\rungpu\\rungpu-1")
check(
    "run.cmd: quoted argv, log redirect, rc via rc.tmp+move",
    '"1 2"' in rc and '\\log" 2>&1' in rc and '> "C:\\ProgramData\\rungpu\\rungpu-1\\rc.tmp" echo %ERRORLEVEL%' in rc,
)
check(
    "tar commands parse in cmd.exe and PowerShell (no && / quoting tricks)",
    "&&" not in rungpu.win_untar_cmd("C:/w") and rungpu.win_untar_cmd("C:/w") == 'tar -xzf - -C "C:\\w"',
)
par, base = rungpu.win_split("C:/x")
check(
    "drive root never ends in a backslash before a quote: C:\\.",
    rungpu.win_q(par) == '"C:\\."' and rungpu.win_untar_cmd("C:/") == 'tar -xzf - -C "C:\\."',
    rungpu.win_q(par),
)
_, code, _, err = run(rungpu.win_ps, "Write-Output '" + "x" * 5000 + "'")
check("a PowerShell command over the cmd.exe line limit is refused clearly", code == 1 and "too long" in err)

# ---- AWS profile selection is configurable: flag > RUNGPU_EC2_PROFILE > saved config > None (the SDK's own chain)
os.makedirs(os.path.dirname(rungpu.EC2_CONF), exist_ok=True)
if os.path.exists(rungpu.EC2_CONF):
    os.remove(rungpu.EC2_CONF)
_old_env, _old_arg = os.environ.pop("RUNGPU_EC2_PROFILE", None), rungpu.EC2_PROFILE_ARG
rungpu.EC2_PROFILE_ARG = None
check("profile: nothing configured -> None (the SDK's chain / AWS_PROFILE decides)", rungpu.ec2_profile_pref() is None)
json.dump({"profile": "from-config", "regions": ["us-east-1"]}, open(rungpu.EC2_CONF, "w"))
check("profile: the saved config is used", rungpu.ec2_profile_pref() == "from-config")
os.environ["RUNGPU_EC2_PROFILE"] = "from-env"
check("profile: RUNGPU_EC2_PROFILE beats the saved config", rungpu.ec2_profile_pref() == "from-env")
rungpu.EC2_PROFILE_ARG = "from-flag"
check("profile: --ec2-profile beats the environment variable", rungpu.ec2_profile_pref() == "from-flag")
check(
    "profile: an explicit argument (ec2-setup --profile) beats everything",
    rungpu.ec2_profile_pref("explicit") == "explicit",
)
os.remove(rungpu.EC2_CONF)
os.environ.pop("RUNGPU_EC2_PROFILE", None)
rungpu.EC2_PROFILE_ARG = _old_arg
if _old_env is not None:
    os.environ["RUNGPU_EC2_PROFILE"] = _old_env
print("ALL OK" if ok_all else "SOME FAILED")
sys.exit(0 if ok_all else 1)
