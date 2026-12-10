# Changelog

## 0.1.0 (unreleased)

First public release. Rents a GPU machine from RunPod, Vast.ai, DigitalOcean, QuickPod or Amazon EC2, runs one command,
brings the results back with checksum verification, and destroys the machine.

* Providers: RunPod (default), Vast.ai, DigitalOcean GPU droplets, QuickPod, and Amazon EC2 (experimental: Linux CPU
  launch verified, GPU and Windows never launched).
* Safety: `rungpu-` name guard, API-key leak guards, no redirects and no foreign hosts for key-bearing requests, validated
  ssh endpoints, cleanup on Ctrl-C, `SIGTERM`, `SIGHUP` and `SIGQUIT`, results kept (exit 3) when capture fails.
* Output: `command.log`, `files/`, `run.json` and a final `RUNGPU_RESULT` line.
