#!/usr/bin/env bash
# test_beat_watchdog.sh: the dead-man's switch for a being's beat (scripts/beat_watchdog.sh), end to end, with
# shims on PATH for systemctl, sudo and the beat-health interpreter, so it needs no systemd and no model.
#
# Pinned: an unnamed being is a failure, never a guess; a quiet-but-recent being is OK; a silent one fires (dry
# run); a wedged model during a beat reads MUTE from ollama's own log; a being on its own account is asked
# through `sudo -n systemctl --user -M <account>@`; with no model named, the probe says so instead of asking.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WATCHDOG="$(cd "$SCRIPT_DIR/.." && pwd)/beat_watchdog.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1 — $2"; FAIL=$((FAIL + 1)); }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/shim" "$T/inst"

# systemctl: is-active answers from $T/active; list-timers and show answer a healthy timer.
cat > "$T/shim/systemctl" <<'EOF'
#!/usr/bin/env bash
echo "systemctl $*" >> "$SHIM_LOG"
for a in "$@"; do
    case "$a" in
        is-active) cat "$SHIM_STATE/active"; exit 0 ;;
        list-timers) printf 'NEXT LEFT\nSat 2026-12-06 01:30:00 UTC 20min left\n'; exit 0 ;;
        show) echo "123456"; exit 0 ;;
        start|restart) exit 0 ;;
    esac
done
exit 0
EOF
# sudo: record the call, then run the rest without -n.
cat > "$T/shim/sudo" <<'EOF'
#!/usr/bin/env bash
echo "sudo $*" >> "$SHIM_LOG"
[ "${1:-}" = "-n" ] && shift
exec "$@"
EOF
# the beat-health interpreter: answers from $T/health (rc on line 1, output after).
cat > "$T/shim/py" <<'EOF'
#!/usr/bin/env bash
rc="$(head -n 1 "$SHIM_STATE/health")"
tail -n +2 "$SHIM_STATE/health"
exit "$rc"
EOF
chmod +x "$T/shim/"*
export PATH="$T/shim:$PATH" SHIM_LOG="$T/calls.log" SHIM_STATE="$T"
export SAGE_PY="$T/shim/py" SAGE_REPO="$T" SAGE_IDLE_S=300 SAGE_WATCHDOG_GRACE=2
printf '0\n' > "$T/health"
: > "$T/calls.log"

run() { bash "$WATCHDOG" > "$T/out" 2>&1; echo $? > "$T/rc"; }

echo "== an unnamed being is a failure, never a guess"
env -u SAGE_INSTANCE bash "$WATCHDOG" > "$T/out" 2>&1; rc=$?
if [ "$rc" -eq 1 ] && grep -q "SAGE_INSTANCE is not set" "$T/out"; then pass "unset SAGE_INSTANCE exits 1 and says so"
else fail "unset SAGE_INSTANCE" "rc=$rc $(cat "$T/out")"; fi

export SAGE_INSTANCE="$T/inst"

echo "== quiet but recent: OK"
echo '{}' > "$T/inst/heartbeats.jsonl"
echo inactive > "$T/active"
run
if [ "$(cat "$T/rc")" -eq 0 ] && grep -q "OK: quiet" "$T/out"; then pass "a recent beat reads OK"
else fail "recent beat" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi

echo "== silent past the limit: fires (dry run)"
touch -d "2 hours ago" "$T/inst/heartbeats.jsonl"
SAGE_WATCHDOG_DRY=1 run
if [ "$(cat "$T/rc")" -eq 3 ] && grep -q "WATCHDOG: the being has done nothing" "$T/out" && grep -q "dry run, not starting" "$T/out"
then pass "silence past GRACE x IDLE fires, exit 3"
else fail "silent being" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi

echo "== a wedged model during a beat reads MUTE from ollama's log"
echo active > "$T/active"
printf '%s\n' '[GIN] 2026/12/05 | 500 |      10m0s | 127.0.0.1 | POST     "/api/chat"' \
              '[GIN] 2026/12/05 | 500 |      10m0s | 127.0.0.1 | POST     "/api/chat"' > "$T/ollama.log"
SAGE_WATCHDOG_DRY=1 SAGE_WATCHDOG_OLLAMA_LOG="$T/ollama.log" run
if [ "$(cat "$T/rc")" -eq 3 ] && grep -q "MUTE: the being's last two model calls both failed" "$T/out"
then pass "two 10-minute 500s in a row during a beat are a mute fault"
else fail "mute during a beat" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi

echo "== a being on its own account is asked through its manager"
: > "$T/calls.log"
SAGE_BEAT_ACCOUNT=being1 run
if grep -q "sudo -n systemctl --user -M being1@ is-active" "$T/calls.log"
then pass "SAGE_BEAT_ACCOUNT asks being1@'s manager through sudo -n"
else fail "account route" "$(cat "$T/calls.log")"; fi
if grep -q "^systemctl --user is-active" "$T/calls.log"
then fail "account route" "also asked the operator's own manager"
else pass "and not the operator's own manager"; fi

echo "== between beats, mute, no model named: the probe says so"
echo inactive > "$T/active"
echo '{}' > "$T/inst/heartbeats.jsonl"
printf '3\nALARM: 4 mute beats in the last 12\n' > "$T/health"
SAGE_WATCHDOG_DRY=1 env -u SAGE_BEAT_MODEL bash "$WATCHDOG" > "$T/out" 2>&1; rc=$?
if [ "$rc" -eq 3 ] && grep -q "probe 'no-model-named'" "$T/out" && grep -q "MUTE: dry run" "$T/out"
then pass "a mute alarm with no model named is reported as unprobeable, and repaired in dry run"
else fail "no model named" "rc=$rc $(cat "$T/out")"; fi

echo
echo "  $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
