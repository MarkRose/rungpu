# Providers

How each provider behaves under `rungpu`, what has been verified against the real service, and what has not. Dates are
when something was checked (UTC; prices and stock drift).

Ids: RunPod pods are bare ids, Vast `vast:<n>`, DigitalOcean `do:<n>`, QuickPod `qp:<uuid>`, EC2
`ec2:<region>:<instance-id>`. `ls`, `down`, `reap`, `ssh` and `sync` work on all of them, and every provider is limited
to machines whose name starts with `rungpu-`.

Every HTTP call to a provider API sends `User-Agent: RunGPU/<version>` (for example `RunGPU/0.1.0`). Some Cloudflare-fronted APIs (QuickPod) reject the default
`Python-urllib` user-agent with HTTP 403 (error 1010). EC2 goes through boto3 and keeps its own.

## RunPod

The default provider, via its REST API v2 (`https://api.runpod.io/v2`; see [api-specs.md](api-specs.md)). Key: `~/.config/rungpu/runpod/key`, sent only to
`api.runpod.io`.

**Catalog scope.** The catalog's availability defaults to the secure cloud, count 1 and no CUDA floor. rungpu passes your
`--cloud`, `--count` and `--min-cuda` to the catalog, so "in stock" means stock for what you will actually request. Check
real stock with `rungpu gpus --cloud community --min-cuda 12.8 [--min-mem N]`. A create RunPod refuses with "no longer any
instances" fails immediately (exit 4, "try a different GPU type"): the stock flags on community cards are often wrong, so give it
alternatives or `--fallback-any`.

**Clouds.** `--cloud any` tries the cheaper cloud first for each `--gpu`, and `--fallback-any` ranks every suitable card on
either cloud by price. `--max-price` applies to the cloud that is picked. If a community host has no public IP, rungpu uses
the secure cloud for the rest of that run. The default stays `--cloud secure`; `rungpu gpus --cloud any` shows both tiers.

**GPU notes (community cloud, 2026-11-05).** A6000 48 GB about $0.33, RTX 4090 24 GB $0.34, RTX 5080 16 GB $0.39, Tesla V100
16 GB $0.19-0.23, RTX A2000 6 GB $0.12, RTX A5000 $0.16. The 5080 (Blackwell) needs a CUDA 12.8+ image: use
`--min-cuda 12.8`. A 4090 (Ada, sm_89) does not need 12.8: use a 12.4 image with `--fallback-any --avoid Blackwell`.
RunPod's catalog (48 types, checked 2026-11-07) has no Turing or Pascal GPUs at all; Vast is the source for those.

**Hosts without direct ssh (SSH-proxy transport, verified live 2026-11-05).** Some community hosts have no public IP, so a
pod has no `ssh.direct`, only RunPod's SSH proxy, which refuses commands, scp, sftp and rsync and gives an interactive PTY
shell. `--transport auto` (default) uses direct ssh when it appears and, after `--ssh-grace` seconds (default 60) without
it, falls back to the proxy. `--transport direct` instead drops such hosts and retries another (`--host-retries`), and
`--transport proxy` forces the proxy. The same `--sync`, `--fetch`, detached run, log capture and hash verification work
over it: rungpu feeds the proxy shell a base64 here-doc program and ships xz-compressed tar in sha256-verified chunks
(512 KB up, 768 KB down; each chunk retried and the whole checked), and records `"transport": "proxy"` in `run.json`.
Measured on real pods: a 4.45 MB payload pushed in about 80 s, a 3 MB incompressible result pulled in about 27 s, each
proxy call costs about 2.8 s of overhead, and the proxy refuses a session instantly about 1 time in 50 (rungpu retries
after a pause). Prefer small or pre-compressed payloads. RunPod's S3 API needs a network volume in one of its supported
data centers and cannot reach community pods, so it only helps on the secure cloud.

**No in-pod timer.** RunPod puts a pod-scoped `RUNPOD_API_KEY` in every pod's environment; rungpu never uses it (see the
README's safety model).

**Status.** Verified live on real pods: create, ssh (direct and proxy), sync, run, fetch, terminate. Re-verified after the
multi-provider rewrite on 2026-12-10 with a complete `run` on a community Tesla V100 ($0.23/hr, about $0.002).

### The `runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04` image (checked 2026-11-05)

* Ubuntu 22.04, **glibc 2.35**: binaries built on a newer distribution will not run there; build against glibc 2.34 or older.
* Has gcc, g++, make, git, curl, tar, sha256sum, setsid, python3, xz (`tar -xJf` works), bzip2, base64, the CUDA 12.4 toolkit.
  Pre-compress big payloads with `xz -9e` and unpack in your own script (xz output does not recompress in rungpu's tar+gzip).
* Missing: rsync, cmake, rust/cargo, clang, clinfo, zstd, pv, `/usr/bin/time`, `file`. `nvcc` is `/usr/local/cuda/bin/nvcc`,
  not on `PATH`.
* OpenCL: `libnvidia-opencl.so.1` and `libOpenCL.so.1` exist but no ICD is registered. In your script:
  `mkdir -p /etc/OpenCL/vendors && echo libnvidia-opencl.so.1 > /etc/OpenCL/vendors/nvidia.icd`.
* `RUNPOD_*` variables are not in ssh sessions (they are in `/proc/1/environ`).

## Vast.ai

Marketplace of individually operated hosts. Key: `~/.config/rungpu/vast/key`, sent only to `console.vast.ai`.
Verified live 2026-11-07 on several consumer cards (create, ssh, sync, run, fetch, destroy), roughly $0.004 per smoke test, and
re-verified after the multi-provider rewrite on 2026-12-10 (RTX 3060 community host: about 3 minutes in `loading` while the image
pulled, then ssh as root, `nvidia-smi -L`, destroyed; about $0.009).

**Setup.** Create an account, add a small balance and an API key; save the key as `~/.config/rungpu/vast/key` (one line,
`chmod 600`). `rungpu vast-setup` registers your ssh public key with the account and shows the funds (Vast reports prepaid
funds as `credit` and card-billed funds as `balance`; either pays). Then try `rungpu gpus --provider vast --max-price 0.5`
and a tiny `rungpu run --provider vast ... -- nvidia-smi -L --timeout 120`, followed by `rungpu ls` (must be empty).

**Using it.** `--cloud secure` means datacenter hosts only, `community` the non-datacenter hosts, `any` both. Vast-only
knobs: `--min-reliability` (default 0.95) and `--min-inet-down` (default 50). `--min-cuda` and `--max-cuda` filter on the
host driver's max CUDA version (`cuda_max_good`). An offer someone else rents first is skipped and the next tried (up to 6
per poll). The search reads up to 200 rows and Vast has a daily row quota (HTTP 429 `search_quota_exceeded`): while waiting
for capacity rungpu reuses the last result for `--vast-poll-interval` seconds (default 120) when the query is identical, and
stays off Vast until its own `retry_after` has passed.

**Differences to know about.**
* Hosts are third parties (verified, but individuals): use `--cloud secure` for anything you would not hand to a stranger.
* A stopped Vast instance still bills its disk, so rungpu always destroys. After a hard kill, `rungpu reap` is the backstop.
* Vast injects its own per-instance variables and key into containers, and its create response contains an
  `instance_api_key`. rungpu never reads, stores, prints or uses either (tested).
* The image runs with Vast's ssh setup (`runtype ssh_direct`). The RunPod pytorch image works; the image facts above were
  not all re-checked on Vast. `tar` and `sha256sum` must exist in the image.
* Vast enforces a minimum interval per endpoint (HTTP 429 with a text body); rungpu waits 5 s between create attempts and
  treats 429 as transient.
* ssh: rungpu tries the host's public ip plus the mapped 22/tcp port, then Vast's ssh relay, and accepts the first where a
  real `ssh ... true` succeeds.

**Host quirks (observed 2026-11-07).**
* Hosts differ. One GTX 1080 host had no `/etc/OpenCL/vendors/nvidia.icd` (OpenCL saw no platforms) although
  `libnvidia-opencl.so.1` was installed. Create it in your script if missing:
  `[ -e /etc/OpenCL/vendors/nvidia.icd ] || { mkdir -p /etc/OpenCL/vendors; echo libnvidia-opencl.so.1 > /etc/OpenCL/vendors/nvidia.icd; }`
* A host can fail to become ready: one never started within `--wait 600`; rungpu destroyed it (no cost) and a retry on another
  host was ready in about 4 minutes. Startup on a good host is 1-4 minutes.
* The image's CUDA 12.4 `ptxas` cannot assemble PTX from newer drivers (.version 9.0/9.2, drivers 580/595): do that work
  locally with a CUDA 13 toolkit.

## DigitalOcean GPU Droplets

Full VMs, not containers. `--provider digitalocean`, or `--provider any`. Key: `~/.config/rungpu/digitalocean/key`, sent only
to `api.digitalocean.com`. Read-only calls verified live 2026-11-07; a CPU droplet exercised the whole create / tag /
ssh / run / capture / destroy path, but the first GPU create was refused with 422 "will exceed your GPU limit" (the account's
GPU quota was 0; request an increase from DigitalOcean).

**Token scopes.** Required (a create is refused with 403 without them): `droplet:create`, `droplet:read`, `droplet:delete`,
`ssh_key:read`, `tag:create` (every droplet is tagged `rungpu`), `sizes:read`, `regions:read`, `image:read`. Optional:
`ssh_key:create` (so `do-setup` can register your key), `account:read`, `billing:read`. A token's scopes cannot be edited
later: make a new token.

**ssh key.** Droplets are created with your public key referenced by fingerprint (`--pubkey`, default `~/.ssh/id_rsa.pub`); it
must already be registered (Settings > Security > SSH keys). rungpu sends no `user_data` and no secrets. If the key is missing
the create fails at once with 422 "invalid SSH Key" (nothing billed). `rungpu do-setup` checks this and creates nothing.

**What is different.**
* No stock query: sizes say nothing about capacity and GPU sizes report no regions, so rungpu tries every available region in
  turn (atl1, tor1, nyc2, ... 0.3 s apart) until one accepts; if all refuse it is the usual exit 4. You do not choose a
  region. `gpus` shows `any region`, which is not a stock signal.
* Prices (2026-11-07): RTX 4000 Ada $0.76, L40S and RTX 6000 Ada $1.57, MI300X $2.59, MI325X $3.80, H100 $4.41. Billing is per
  second with a 5-minute minimum (`est_cost_usd` applies it). A powered-off droplet still bills, so rungpu always destroys.
* `--image` is a Docker image elsewhere and is **ignored** here; the droplet image is `gpu-amd-base` ("AMD AI/ML Ready",
  ROCm) for AMD sizes or `gpu-h100x1-base` for NVIDIA, overridable with `--do-image SLUG`. Commands run as root directly on
  the Ubuntu VM, so the RunPod image facts do not apply (a base Ubuntu image has no gcc or make; GPU images untested).
  `--disk` is fixed by the size and ignored.
* Dropped from a search: `--cloud community` (datacenter-only, counted as `secure`), anything with `--env` (no env
  injection; put variables in the command), and NVIDIA sizes when `--min-cuda`/`--max-cuda` is set (CUDA cannot be verified).
  Spot sizes are never used (they can be reclaimed mid-run). `--count N` needs a size with exactly N GPUs (1 or 8).
* The account may hold other droplets: `ls`, `down` and `reap` only touch droplets that carry the `rungpu` tag **and** a
  `rungpu-` name, and a delete re-checks that first.

## QuickPod

`--provider quickpod`; explicit only, never part of `any` (it is the one provider that needs an ssh-mode template and a key added in a console first). Key:
`~/.config/rungpu/quickpod/key`, a secure API key (`qpk_...`) with scopes `pods:read` and `pods:write`, sent only as
`X-API-Key` to `api.quickpod.org`. Verified live 2026-12-10: `quickpod-setup`, `ls`, `gpus`, and a complete `run` (RTX A4000, `ubuntu:22.04`: create from the ssh-mode
template, ssh as root, `nvidia-smi -L`, capture, destroy; about $0.001).

* Offers come from the public `GET /rentable` (no key sent) and are filtered client-side: on-demand only, not occupied,
  on a job, paused or interruptible-only, Linux hosts only (some hosts run Windows), `--qp-min-reliability` (percent, default
  80; real hosts showed 79-93), `--min-inet-down`, disk and CUDA range. `--cloud secure` means hosts flagged `secure_host`.
* Pods: `POST /update/api/createpod {offers_id, disk_size, image, altname, env}`; listed by `GET /update/api/gpu_pods` (name is
  `altname`); destroyed by `GET /update/api/destroypod?pod_uuid=`. rungpu always destroys: a stopped pod still bills its disk.
* ssh is direct but closed to every address until `POST /update/api/pod_ports/allow`. rungpu allows this machine's IPv4
  address (and re-allows it while waiting), then reads host, port and user from the `ssh` object of
  `GET /update/api/pod_ports`. Your ssh **public** key must be added in the QuickPod console (Settings > Keys): the API cannot
  do it with an API key. Pods also get a generated private key in the listing, which rungpu never reads.
* A pod needs credit for its first 30 minutes. Insufficient credit stops the run with a clear message.
* **Launch modes.** QuickPod runs a pod in one of two modes. In `ssh` mode QuickPod itself provides sshd (with the keys saved
  on your account) and keeps the container alive. A bare `image` in the create request runs in plain `docker` mode instead:
  the image's own entrypoint, no QuickPod ssh. A plain `nvidia/cuda:*-base` image then exits within seconds (pod state
  `exited`), and an image such as `runpod/pytorch` starts but refuses your key. So rungpu looks up the public (non-community)
  templates and, when one runs your `--image` in `ssh` mode (for example `ubuntu:22.04`,
  `nvidia/cuda:12.6.2-cudnn-devel-ubuntu22.04`, `pytorch/pytorch:latest`), creates the pod from that template's UUID. Any
  other image is started as a plain container (with a warning). `--qp-template UUID` forces a template.
* **ssh keys.** QuickPod copies the keys saved in the console (Settings > Keys) into a pod **when it is created**; adding a key later does
  not help an existing pod. rungpu connects non-interactively, so a passphrase-protected private key must be loaded in your
  ssh-agent (`ssh-add`); otherwise the server says it accepts the key but the login still fails with `Permission denied`.
* The listing identifies a pod by an integer `id`; its UUID is the `Names` field and also the ssh user name, which is how
  rungpu finds it. `state` stays empty until the container is up. Large images take several minutes to pull.
* Still unverified: the wording of "offer taken" errors (any refusal other than credit, auth or a transient error is
  treated as "offer taken", shown, and the next offer tried), billing versus the listed `hourly_cost`, and images that have
  no ssh-mode template.

## Amazon EC2

Linux and Windows GPU VMs. Used only with an explicit `--provider ec2`, never in `any`.

**Verified live 2026-12-10 (Linux, CPU only):** a `t4g.small` (Graviton) with the Ubuntu 26.04 arm64 image in `us-east-2` was launched, reached over ssh as
`ubuntu`, ran a command, and was terminated (root volume deleted with it), for under a cent. Created by `ec2-setup --create`: key
pair `rungpu` and security group `rungpu-ssh` (tcp/22 from the address you pass with `--ssh-cidr`; pass your own /32 instead of the default
0.0.0.0/0). The test used a hand-made candidate in a throwaway script, because EC2 searches list GPU instance types only. GPU instances
(`g4dn` and others) and Windows have never been launched, and GPU vCPU quotas are 0 on a new account.

**State: launching is enabled, but only a Linux CPU instance has been launched.** `up` and `run --provider ec2` launch real
instances. GPU instance types (`g4dn` and others) were never launched: a new account's GPU vCPU quotas are 0, so a create is
refused until you raise them (rungpu then exits 4 with the quota message). Apart from the CPU test above, AWS calls have been
tested only against a fake client (`tests/test_ec2.py`), and the Windows remote side (PowerShell, `tar.exe`, WMI-detached runs)
has never run on a real Windows host. To make every create a DryRun (AWS validates the request and your permissions,
nothing is launched or billed), set `EC2_LAUNCH_ENABLED = False` in the source.

**Credentials** come only from the AWS SDK's chain (`boto3.Session`: `AWS_*` variables, `~/.aws`, SSO). The profile is configurable: `--ec2-profile NAME`, then `RUNGPU_EC2_PROFILE`, then the profile saved by `ec2-setup --enable`, then the SDK's own default (`AWS_PROFILE`). rungpu never reads,
prints or stores them and adds them to the key guard so they cannot reach an instance. No instance profile is attached.

**Opt-in for ls/down/reap.** EC2 is swept only once `~/.config/rungpu/ec2/config` exists (non-secret JSON: profile and
regions), written by `rungpu ec2-setup --region R --enable`. Regions rungpu ever launches in are also recorded in
`~/.config/rungpu/ec2/regions-used` before each launch, so `ls` and `reap` always sweep them.

**Setup.** `rungpu ec2-setup --region us-east-1 [--profile P]` reads and checks the caller identity, the on-demand G/P vCPU
quotas (a new account often has 0: request an increase), the default VPC, the key pair, the security group, the default AMIs
and per-type prices. `--create` imports your public key as key pair `rungpu` and creates the security group
`rungpu-ssh` (tcp/22 from `--ssh-cidr`, default 0.0.0.0/0; key-only login). `--enable` writes the config.

**Choosing.** `--region R` (repeatable; default the config, else the SDK's region). `--gpu` takes a GPU name (`T4`, `A10G`,
`L4`, `L40S`, `V100`, `Radeon Pro V520`) or an instance type (`g4dn.xlarge`). Types are 1-GPU only: g4dn, g4ad, g5, g6, g6e
`.xlarge`, and `p3.2xlarge`. Prices come from the AWS Price List API per region and OS (Linux us-east-1 falls back to a small
built-in table; Windows is skipped without it). Capacity is only known when launching: a refusal moves on to the next
type or region, and exit 4 applies. `--min-cuda`/`--max-cuda`, `--env`, `--count` above 1 and `--cloud community` drop EC2;
`--image` is ignored. Only instances tagged `rungpu-owner=rungpu` with a `rungpu-` Name are ever listed or terminated. The root
volume is deleted on termination, and shutdown from inside terminates.

**Linux** (`--ec2-os linux`, default): the AWS Deep Learning Base OSS NVIDIA Driver AMI (Ubuntu 22.04, from its public SSM
parameter), user `ubuntu`, the same bash transport as the other providers.

**Windows** (`--ec2-os windows`): user `Administrator`, ssh via OpenSSH; no RDP, no password fetched.
* AMI: the newest Amazon-owned `Windows_Server-2025/2022*NVIDIA*Gaming*` image, else `*GRID*`, else `*Tesla*` (an assumption;
  check `ec2-setup`'s "default AMI" line, or override with `--ec2-ami ami-...` or `--ec2-ami 'name:GLOB'`). Gaming/GRID run the
  card in WDDM mode, so Windows' TDR watchdog applies; Tesla usually comes up in TCC. rungpu never installs a driver.
* User data (EC2Launch v2, public data only): the `enableOpenSsh` task, then a script that installs OpenSSH.Server if missing,
  writes your public key(s) to `C:\ProgramData\ssh\administrators_authorized_keys` with Administrators+SYSTEM-only ACLs,
  opens tcp/22 and starts sshd. First boot takes 5-10 minutes: pass `--wait 1200`. The root volume is at least 30 GB.
* Remote paths are absolute Windows paths: `--sync ~/x:C:/work/x`, `--fetch C:/work/out`. The command is a cmd.exe line built
  from the argv; its output goes to `C:\ProgramData\rungpu\rungpu-<id>\log`, it is started detached through WMI (so it survives ssh
  drops) and killed with `taskkill /T` on `--timeout`. Sync and fetch use the built-in `tar.exe`, and fetched files are
  sha256-checked with `Get-FileHash`.
