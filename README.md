# rungpu

One-shot GPU test runs on rented machines. `rungpu run` rents a GPU from a cloud provider, copies your files over,
runs **one** command, brings the results back, verifies them, and destroys the machine, so a quick benchmark or test on
hardware you do not own costs cents instead of a forgotten instance.

It is a single Python file with no dependencies beyond the standard library (Amazon EC2 also needs `boto3`).
Version 0.1.0: it works, it has been exercised against every provider below, and it is young. Read the
[safety model](#safety-model) and [cost warning](#cost-warning) before pointing it at an account with a real balance.

| Provider | `--provider` | Status |
|---|---|---|
| [RunPod](https://www.runpod.io) (REST v2) | `runpod` (default) | verified live (create, ssh, sync, run, fetch, terminate) |
| [Vast.ai](https://vast.ai) | `vast` | verified live |
| [DigitalOcean](https://www.digitalocean.com) GPU Droplets | `digitalocean` | verified live on a CPU droplet; a GPU droplet has never been created (account quota was 0) |
| [QuickPod](https://quickpod.io) | `quickpod` | verified live (create from an ssh-mode template, ssh, run, destroy); never part of `any` |
| Amazon EC2 (Linux and Windows) | `ec2` | **experimental**: Linux launch, ssh, run and terminate verified on one CPU instance; GPU and Windows instances never launched (new accounts have a GPU quota of 0); never part of `any` |

`--provider any` merges RunPod, Vast and DigitalOcean (those with a key file) and ranks the offers by price.
Per-provider details, quirks and what exactly was verified are in [docs/providers.md](docs/providers.md).

rungpu is an independent project. It is not affiliated with, or endorsed by, RunPod, Vast.ai, DigitalOcean, QuickPod or
Amazon Web Services; those names are used only to say which services it talks to.

## Cost warning

This tool spends real money, and a machine bills until it is destroyed.

* `rungpu run` destroys what it creates, including on Ctrl-C, `SIGTERM`, `SIGHUP` (closing the terminal) and `SIGQUIT`, and
  when startup fails. It cannot do that if it is killed with `SIGKILL`, the computer loses power or sleeps, or the
  network is down when it tries.
* `rungpu up` and `--keep` create machines that **nothing will ever destroy**. There is no in-machine timer, by design
  (see the safety model). Destroy them with `rungpu down`.
* After any interrupted or crashed run, check: `rungpu ls` must show nothing. `rungpu reap --older-than MIN` destroys
  stragglers (a machine whose age the provider did not report is listed, not reaped).
* `--max-price` (a hard $/hr cap) and `--timeout` (seconds) are required, so a run cannot be unbounded. Some providers
  bill a minimum (DigitalOcean 5 minutes, EC2 1 minute) and rungpu's cost estimate accounts for it. The estimate is an
  estimate: check your provider's billing page.

## Requirements

* **Python 3.11 or newer** (the test suites pass on 3.11, 3.12, 3.13 and 3.14). `boto3` only for EC2 (`pip install boto3`).
* An **OpenSSH client** (`ssh`), **GNU `tar`**, and `git` (to `--sync` a git checkout). `xz` for RunPod's SSH-proxy
  transport. The machines need only `tar` and a shell.
* **Linux** is what it is developed and tested on. It uses GNU tar options and a POSIX shell; macOS (with GNU tar) and
  WSL may work, and have not been tried.
* An account and an API key at one or more providers, and an ssh key pair (`ssh-keygen -t ed25519`). rungpu runs ssh
  without prompting, so a passphrase-protected private key must be loaded in your ssh-agent (`ssh-add`).

## Quick start

```
git clone <the URL you got this from> && cd rungpu     # or just copy the one file `rungpu` somewhere on your PATH
./rungpu --version
mkdir -p -m 700 ~/.config/rungpu/runpod
# put the RunPod API key on one line in ~/.config/rungpu/runpod/key and chmod 600 it (never paste a key into a command line)
# add your ssh PUBLIC key in the RunPod console (the machines accept the keys saved in your account)

./rungpu ls                                           # read-only: lists your rungpu-* machines (none yet)
./rungpu gpus --cloud community --max-price 0.40      # read-only: what is available, cheapest first
./rungpu run \
  --prefix rungpu-demo-  --task smoke \
  --gpu "RTX A4000" --cloud community --max-price 0.40 \
  --image runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04 \
  --out ./results/smoke --timeout 300 \
  -- nvidia-smi -L
./rungpu ls                                           # must show nothing when you are done
```

The `run` command rents a machine (a few cents for this one) and destroys it when the command finishes. Everything
before it is read-only. Other providers need a key file too; see below and [docs/providers.md](docs/providers.md).

## Configuration

Everything lives under `~/.config/rungpu/` (directory mode 700), one directory per provider:

```
~/.config/rungpu/runpod/key         RunPod API key
~/.config/rungpu/vast/key           Vast.ai API key
~/.config/rungpu/digitalocean/key   DigitalOcean token
~/.config/rungpu/quickpod/key       QuickPod secure API key (scopes pods:read + pods:write)
~/.config/rungpu/ec2/config         EC2 opt-in (non-secret JSON); written by `rungpu ec2-setup --enable`
~/.config/rungpu/ec2/regions-used   EC2 regions rungpu ever launched in (non-secret)
```

A key file holds one line, has mode 600 and must be a plain file: symlinks and group/world-readable files are refused
(the mode of the directories is not checked).

**EC2** credentials are not stored here: the AWS SDK finds them in its usual places (environment, `~/.aws`, SSO,
`aws login`). To pick an AWS profile use, most specific first: `--ec2-profile NAME` (on `gpus`, `ls`, `up`, `run`, `down`,
`reap`; `--profile` on `ec2-setup`), the `RUNGPU_EC2_PROFILE` environment variable, the profile saved by
`rungpu ec2-setup --enable`, then the SDK's own default (`AWS_PROFILE`, else the default profile).

**How you log in to the machines.** Your ssh *public* key must be known to the provider before the machine is created:

| Provider | Where your public key goes |
|---|---|
| RunPod | saved in the RunPod console (account settings) |
| Vast.ai | `rungpu vast-setup` registers it (or the Vast console) |
| DigitalOcean | `rungpu do-setup` registers it; `--pubkey` selects the file |
| QuickPod | the QuickPod console (Settings > Keys), **before** you create the machine: it is copied in at creation |
| EC2 | `rungpu ec2-setup --create` imports it as the key pair `rungpu` (Windows instances also take it from `--pubkey`) |

`--pubkey` is read only by DigitalOcean, EC2 and the setup commands; its default is `~/.ssh/id_rsa.pub`, else
`~/.ssh/id_ed25519.pub`. The `*-setup` commands check or help with setup and none of them creates a machine.

**Environment variables** (all optional): `RUNGPU_EC2_PROFILE` (AWS profile, see above); `RUNGPU_REMOTE_TMP` (scratch
directory on Linux machines, default `/tmp`; an absolute path of letters, digits and `_ . / -`) and `RUNGPU_WIN_TMP`
(the same on Windows machines, default `C:\ProgramData\rungpu`); both are checked because they are pasted into remote
shell lines.

## Safety model

* **Name guard.** Every machine rungpu creates is named `<prefix><task>-<timestamp>` and `--prefix` must start with
  `rungpu-` (for example `rungpu-myproject-`). Everything that lists, connects to or destroys machines ignores any
  machine whose name does not start with `rungpu-` (DigitalOcean and EC2 additionally require a tag), so the other
  machines in your account are never touched. This is a convention rungpu enforces on itself, not a provider feature:
  other tools that use that prefix are not protected from it.
* **API keys never leave their API.** A key is sent in exactly one place: the authentication header of requests to its own
  provider's API. Requests that carry a key are refused unless they go to one of the four provider API hosts over `https`,
  and HTTP redirects are never followed (a redirect would re-send the key). A key is not put in any machine's environment, command, script,
  synced file, `run.json`, log or message. Guards enforce that: rungpu aborts (naming the place, never the key) if a key's
  text appears in the command, `--env`, the machine-creation request, a remote script, or any file a `--sync` would send.
  Refused runs rent nothing. The check is a literal text match: a key that you re-encode yourself would not be recognised.
  Do not build `curl` pipelines around your keys; use rungpu for API calls.
* **No credential is used from inside a machine.** Some providers inject their own variable into every container (RunPod
  puts `RUNPOD_API_KEY`, visible in `/proc/1/environ`, into every pod). rungpu never reads or uses it, and an earlier
  design that used it for an in-pod auto-terminate timer was removed on purpose: anything running on a community host
  could read it. Treat every rented machine, especially marketplace hosts, as able to see what you put on it, and keep
  confidential code on `--cloud secure`. Values you pass with `--env` go to the provider and onto the machine.
* **ssh does not authenticate the machine.** Machines are new each time and there is no trusted channel to learn their
  host key, so rungpu runs ssh with `StrictHostKeyChecking=no` and `UserKnownHostsFile=/dev/null`. Someone who can
  intercept your network path to a machine could impersonate it, read what you sync and forge what you fetch. rungpu also
  turns off agent and X11 forwarding, and gives up on a dead connection after about a minute. Do not sync secrets you
  would not give to the machine's host.
* **Results are never lost.** If capturing results fails, the machine is deliberately kept (exit 3) so you can recover
  them by hand; nothing is destroyed until the results are verified locally. "Verified" means every file matches the
  SHA-256 taken on the machine, i.e. the transfer was intact. It does not make the content trustworthy: it comes from a
  machine you do not control, and files are unpacked without ownership or special permissions.
* **What is recorded.** `run.json` holds your command, the `rungpu` command line (the *values* of `--env` options are
  replaced with `<redacted>`; anything you put in the command itself is recorded as typed), absolute local paths of the
  synced trees and their git HEAD, timings and cost. Keep that in mind before sharing a results directory. On a terminal,
  control characters in the command's output are replaced by `?` (`command.log` keeps the exact bytes).
* **Arguments are checked before anything is rented.** A bad `--sync`, `--env`, `--fetch`, CUDA version or missing
  `--image` is an error before any machine exists; ssh user names and hosts that come back from a provider are validated
  before they reach an ssh command line.

## `rungpu run`

```
rungpu run --prefix rungpu-<project>- --task <name> --gpu <type> --max-price <$/hr> --image <docker image> \
  --out DIR --timeout SEC [--sync LOCAL:/abs/REMOTE]... [--fetch /abs/REMOTE]... -- <command...>
```

* `--max-price` is a hard $/hr cap; rungpu refuses to start above it. `--timeout SEC` is required: the command is killed
  after this long (exit 124) but its output is still captured.
* The command is an argument list, not a shell line. To use pipes, `&&`, variables or `cd`, start a shell yourself:
  `-- bash -c 'cd /work && make test'`. It runs detached on the machine, in `/root` as `root` (EC2 Linux: user `ubuntu`;
  EC2 Windows: `Administrator`), and its stdout and stderr stream to your terminal.
* `--gpu` is a type id or unique substring (`"RTX 4090"`, `"A6000"`, `"V100-SXM2"`). A name that is a prefix of another
  ("RTX 3090" vs "RTX 3090 Ti") resolves to the one ending in exactly that name. Repeat `--gpu` for alternatives, tried in
  order. `rungpu gpus` lists types, price and stock (cheapest first); prices drift.
* `--fallback-any` (with `--min-mem GB`, `--vendor nvidia`, `--avoid SUBSTR`; MIG slices are skipped by default) accepts
  any other GPU that fits `--max-price` after your `--gpu` choices, cheapest first.
* `--cloud secure|community|any` (default `secure`). On RunPod these are its two clouds. On Vast and QuickPod `secure` means
  datacenter or secure-flagged hosts and `community` the individually operated ones. `any` searches both and ranks by price;
  `run.json` (`pod.cloud`) records which was used.
* `--wait-for-capacity SEC`: while no candidate is in stock, poll every `--poll-interval` (default 10 s) until one appears
  (up to SEC), then run. Nothing is billed while waiting. Cheap community cards sell out in seconds, so use a long wait
  and run rungpu in the background. If a card is listed in stock but the provider refuses to place it, rungpu exits 4 at
  once with "try a different GPU type" (give it alternatives or `--fallback-any`).
* `--min-cuda X.Y` / `--max-cuda X.Y` restrict the host's CUDA version to a range; the floor is a hard filter, not a
  preference. Community hosts mostly offer CUDA 12.4-12.6 (checked November 2026), so a CUDA 12.8 image needs
  `--min-cuda 12.8`, which leaves expensive cards or the secure cloud. Use a ceiling to stay off CUDA 13 hosts (they dropped
  Pascal and Volta) or to match an old toolchain. On RunPod the ceiling is implemented by sending the list of in-range
  versions that currently have capacity (`allowedCudaVersions`).
* `--sync LOCAL:/abs/REMOTE` (repeatable): a git checkout sends exactly the tracked and untracked-not-ignored files; a plain
  directory sends everything except `.git`. REMOTE must be an absolute path. `--exclude PATTERN` (repeatable, a `tar`
  pattern) keeps more out. Needs only `tar` on the machine.
* `--fetch /abs/REMOTE` (repeatable): a file or directory to bring back into `OUT/files/<name>/`, every file SHA-256
  verified. Two paths with the same final name are refused (fetch their parent instead).
* `--env K=V` (repeatable) sets container environment variables when the machine is created (RunPod, Vast, QuickPod;
  DigitalOcean and EC2 do not support it). Whether a command started over ssh sees them depends on the provider's image
  and shell setup: check with `-- env`, or put `VAR=value` in the command itself, which always works.
* `--disk GB`, `--count N` (GPUs), `--wait SEC` (for ssh), `--keep` (do not destroy if startup fails; the machine is then
  yours to destroy) and `--discard-on-fail` are also available; see `rungpu run --help`.

### Results

```
OUT/command.log    full stdout+stderr (hash-checked against the machine's copy)
OUT/files/<name>/  each --fetch path, sha256-verified
OUT/run.json       command, GPU, provider, $/hr, git HEAD + dirty count of each synced tree, exit code, verification, cost
```

The **last line on stdout** is machine-readable, for scripts and agents that call rungpu (take the *last* line that
starts with `RUNGPU_RESULT`; the command's own output could contain such text):

```
RUNGPU_RESULT {"rungpu_exit":0,"command_exit":0,"captured":true,"error":null,"out":"results/smoke","gpu":"...","pod_terminated":true,"est_cost_usd":0.002}
```

| field | meaning |
|---|---|
| `rungpu_exit` | the process exit status (table below) |
| `command_exit` | your command's own exit status, or `null` if it never ran or was killed |
| `captured` | the log and every `--fetch` path were brought back and verified |
| `error` | `null`, `"no_capacity"`, `"setup_failed"` or `"terminate_failed"` |
| `pod_terminated` | the provider confirmed the machine is gone (`false` means it may still be billing) |
| `out`, `gpu`, `est_cost_usd` | results directory, GPU name, estimated cost in USD |

The line is printed once a run has started; a command-line mistake or a missing key stops earlier with only a message on
stderr and exit status 1.

| exit | meaning |
|---|---|
| 0..N | your command's own exit code; results captured; machine destroyed |
| 124 | `--timeout` hit; output captured; machine destroyed |
| 3 | **results not fully captured**: the machine is deliberately left running. `rungpu ssh <id>` to recover by hand, then `rungpu down <id>`. `--discard-on-fail` destroys it anyway |
| 4 | no GPU could be rented: none in stock within `--wait-for-capacity`, every candidate refused, or every host lacked direct ssh. Nothing was created or billed |
| 1 / 130 | setup failed (or the machine could not be destroyed: see `error` and `pod_terminated`) / interrupted |

Your command may itself exit with 1, 3, 4, 124 or 130, so a script that needs to tell the two apart should read
`rungpu_exit`, `command_exit` and `error` from the result line instead of the status alone.

### Other commands

| | |
|---|---|
| `rungpu gpus` | list GPU types, price and availability (cheapest first); `--provider`, `--cloud`, `--max-price`, `--min-mem`, CUDA range |
| `rungpu ls` | list `rungpu-*` machines at every provider that has a key; exits 1 and says INCOMPLETE if a provider could not be listed |
| `rungpu down <id\|name-prefix>` | destroy machines (`--all-prefix rungpu-x-` for many) |
| `rungpu reap --older-than MIN [--dry-run]` | destroy `rungpu-*` machines older than MIN minutes |
| `rungpu up ...` | create only, print JSON with the ssh command. **Nothing destroys the machine: `rungpu down` it** |
| `rungpu ssh <id> [cmd]`, `rungpu sync <id> <src> <dest>` | log in / copy files (tar over ssh) |
| `rungpu vast-setup`, `do-setup`, `ec2-setup`, `quickpod-setup` | provider checks and one-time setup; none of them creates a machine, but `vast-setup` and `do-setup` register your public ssh key and `ec2-setup --create` creates a key pair and a security group |

Machine ids are `<provider>:<id>` (`vast:123`, `do:456`, `ec2:<region>:<instance>`, `qp:<uuid>`); RunPod ids are bare.

## Removing everything rungpu created

Machines: `rungpu ls`, then `rungpu down --all-prefix rungpu-`. Besides machines, the setup commands leave a few small,
free things behind; delete them in the provider's console or CLI when you stop using rungpu:

* **Amazon EC2** (per region you used): the key pair `rungpu` and the security group `rungpu-ssh`
  (`aws ec2 delete-key-pair --key-name rungpu --region R`, `aws ec2 delete-security-group --group-name rungpu-ssh --region R`).
  The security group allows ssh from the address you gave `--ssh-cidr` (default **0.0.0.0/0**: pass your own `/32`).
* **DigitalOcean**: the ssh key named `rungpu` (Settings > Security) and the tag `rungpu`.
* **Vast.ai**: the ssh key registered by `vast-setup` (account keys in the console).
* **RunPod, QuickPod**: nothing besides keys you added yourself.
* **On this computer**: `~/.config/rungpu/` and the results directories you chose with `--out`.

## Tests

```
tests/run.sh [path-to-rungpu]
```

Runs every suite with no network, no real keys and no machines (fake ssh binaries, fake provider servers on 127.0.0.1,
made-up key tokens, an empty fake `HOME`), in about 30 seconds. The EC2 suite is skipped if `boto3` is not installed.
Re-run it after any change. Set `TMPDIR` to choose where the throwaway fixtures go.

## More

* [docs/providers.md](docs/providers.md): RunPod, Vast.ai, DigitalOcean, QuickPod and EC2 in detail (what is verified,
  prices, quirks, ssh transports, images).
* [docs/examples.md](docs/examples.md): a worked example (an OpenCL workload on NVIDIA cards).
* [docs/api-specs.md](docs/api-specs.md): where the provider API specs come from (they are not stored in this repository).
* [SECURITY.md](SECURITY.md): reporting a vulnerability. [CHANGELOG.md](CHANGELOG.md): what changed.

## Licence

MIT; see [LICENSE](LICENSE).
