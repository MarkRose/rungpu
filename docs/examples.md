# Example: an OpenCL benchmark on a rented NVIDIA card

A complete payload for a self-contained OpenCL program (here called `myapp`, a prebuilt binary) that is timed on one GPU.
The same shape works for any workload: ship a directory, run one script, fetch one results directory.

Things to know first (see [providers.md](providers.md) for the details):

* The pod image is Ubuntu 22.04 (glibc 2.35): ship a binary built against glibc 2.34 or older.
* NVIDIA cards are used through OpenCL's ICD loader, but the `runpod/pytorch` image does not register the driver's
  library. Create the ICD file in your script.
* Programs that refuse to run as root need an override; the command runs as root in `/root`.
* Kernel compilation on NVIDIA can be slow on a cold cache (first runs took many minutes for a long self-test; a warm cache took
  about a minute and a half), so allow generous `--timeout` values for first runs.
* Pre-compress big payloads with `xz -9e` and unpack them in the script.

## 1. The payload

`payload/` holds `myapp` (executable) and `pod-run.sh`:

```bash
#!/usr/bin/env bash
set -uo pipefail
mkdir -p /etc/OpenCL/vendors && echo libnvidia-opencl.so.1 > /etc/OpenCL/vendors/nvidia.icd
OUT=/root/out; mkdir -p "$OUT"; cd /root/payload
{ nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv; ./myapp list-devices; } | tee "$OUT/devices.txt"
./myapp bench --seconds 300 2>&1 | tee "$OUT/bench.txt"
```

## 2. The run

```
rungpu run --prefix rungpu-myapp- --task bench-a6000 --gpu "A6000" --cloud community --max-price 0.50 \
  --image runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04 --wait-for-capacity 7200 \
  --sync ./payload:/root/payload --fetch /root/out \
  --out ./results/a6000-run1 --timeout 1800 -- bash /root/payload/pod-run.sh
```

Run it in the background if you use a long `--wait-for-capacity`: nothing is billed while waiting.

## 3. The results

Read `results/a6000-run1/files/out/*.txt` and `results/a6000-run1/run.json` (GPU, provider, cost, exit code, verification).
Do not leave results only on the machine: if capture fails, rungpu exits 3 and keeps the pod for you to recover from.
