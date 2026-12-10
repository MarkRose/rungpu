#!/usr/bin/env bash
# Run rungpu's test suites. No network, no real API key, no pods: everything uses fake ssh
# binaries, fake provider HTTP servers on 127.0.0.1, and fake key files with made-up tokens.
# Needs: bash, python3, git, GNU tar (and boto3 for the EC2 suite, which is skipped without it).
#
#   tests/run.sh [path-to-rungpu]   default: ../rungpu
#
# Fixtures are built under $TMPDIR/rungpu-tests/ (default /tmp) and removed afterwards.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNGPU_BIN="${1:-$HERE/../rungpu}"
RUNGPU_BIN="$(cd "$(dirname "$RUNGPU_BIN")" && pwd)/$(basename "$RUNGPU_BIN")"
[ -f "$RUNGPU_BIN" ] || { echo "no rungpu found" >&2; exit 2; }
BASE="${TMPDIR:-/tmp}/rungpu-tests"; mkdir -p "$BASE"
T="$(mktemp -d "$BASE/run.XXXXXX")"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/binp" "$T/remote" "$T/src" "$T/home"

# fake "direct" ssh: skip -p N / -o X / user@host and run the remote command locally
cat > "$T/bin/ssh" <<'EOF'
#!/bin/bash
while [ $# -gt 0 ]; do case "$1" in -p|-o) shift 2;; *@*) shift; break;; *) shift;; esac; done
exec bash -c "$1"
EOF
# fake RunPod SSH proxy: an interactive shell on stdin only; refuses commands and sessions without -tt
cat > "$T/binp/ssh" <<'EOF'
#!/bin/bash
tt=0
while [ $# -gt 0 ]; do case "$1" in -tt) tt=1; shift;; -p|-o) shift 2;; *@*) shift; break;; *) shift;; esac; done
if [ "$tt" != 1 ] || [ $# -gt 0 ]; then echo "Error: Your SSH client doesn't support PTY"; exit 0; fi
printf '\033[?2004hwelcome to the fake proxy\r\n'
exec bash --noprofile --norc
EOF
chmod +x "$T/bin/ssh" "$T/binp/ssh"
( cd "$T/src" && git init -q . && git config user.email t@t && git config user.name t \
  && echo tracked > a.txt && echo secret-build > ignored.bin && echo '*.bin' > .gitignore \
  && git add a.txt .gitignore && git commit -qm init && echo untracked > new.txt )

pass=0; fail=0
for f in "$HERE"/test_*.py; do
  n="$(basename "$f" .py)"
  # HOME is an empty fake directory: no real key file, AWS profile or ssh key can ever be found, so a test
  # can never reach a real provider account even if it forgets to override a path.
  out="$(cd "$T" && HOME="$T/home" RUNGPU="$RUNGPU_BIN" RUNGPU_TEST_TMP="$T" python3 -B -I "$f" 2>&1)"; rc=$?
  oks=$(printf '%s\n' "$out" | grep -c -E ' OK( |$)|ALL OK')
  if [ "$rc" -ne 0 ] || printf '%s\n' "$out" | grep -q -E '<<<<|Traceback|SOME FAILED' || [ "$oks" -eq 0 ]; then
    fail=$((fail+1)); printf 'FAIL  %-22s (%s ok lines, exit status %s)\n' "$n" "$oks" "$rc"; printf '%s\n' "$out" | grep -E '<<<<|Traceback|Error|SOME FAILED' | head -8 | sed 's/^/        /'; printf '%s\n' "$out" | tail -3 | cut -c1-200 | sed 's/^/    | /'
  else
    pass=$((pass+1)); printf 'ok    %-22s (%s ok lines)\n' "$n" "$oks"
  fi
done
echo "suites passed: $pass, failed: $fail   (rungpu under test: $RUNGPU_BIN)"
[ "$fail" -eq 0 ]
