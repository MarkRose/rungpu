# Changelog

## Unreleased

* Vast: `run` and `up` now send `--min-mem` with the offer search, as `gpus` already did. The search returns only the
  cheapest offers, so under a high `--max-price` the small cards filled the result and a named `--gpu` such as an RTX 4090
  was reported as "no candidate" although `gpus` listed it. Pass `--min-mem` to reach the larger cards.
* Vast: when an instance never accepts the ssh login, the "not ready after N s" error now gives the last ssh error (for
  example `Connection refused` from Vast's relay when the instance's sshd never started), or says that the instance never
  ran or had no ssh port.

## 0.1.0 (2026-12-10)

First public release. Rents a GPU machine from RunPod, Vast.ai, DigitalOcean, QuickPod or Amazon EC2, runs one command,
brings the results back with checksum verification, and destroys the machine.

* Providers: RunPod (default), Vast.ai, DigitalOcean GPU droplets, QuickPod, and Amazon EC2 (experimental: Linux CPU
  launch verified, GPU and Windows never launched).
* Safety: `rungpu-` name guard, API-key leak guards, no redirects and no foreign hosts for key-bearing requests, validated
  ssh endpoints, cleanup on Ctrl-C, `SIGTERM`, `SIGHUP` and `SIGQUIT`, results kept (exit 3) when capture fails.
* Output: `command.log`, `files/`, `run.json` and a final `RUNGPU_RESULT` line.
