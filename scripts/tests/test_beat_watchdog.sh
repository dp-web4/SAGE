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
        start) exit 0 ;;
        restart) [ -f "$SHIM_STATE/restart_sleep" ] && sleep "$(cat "$SHIM_STATE/restart_sleep")"; exit 0 ;;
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
# curl: honours -m like the real one. "silent" sleeps the whole allowance and reports 000 (exit 28, a timeout);
# "ok" answers 200 at once.
cat > "$T/shim/curl" <<'EOF'
#!/usr/bin/env bash
m=0
while [ $# -gt 0 ]; do [ "$1" = "-m" ] && { m="$2"; shift; }; shift; done
echo "curl -m $m" >> "$SHIM_LOG"
if [ "$(cat "$SHIM_STATE/curl_mode")" = "silent" ]; then sleep "$m"; printf '000'; exit 28; fi
printf '200'
EOF
echo ok > "$T/curl_mode"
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

echo "== between beats, gate down: said, faulted, and the model is NOT restarted (#1057 follow-up)"
echo inactive > "$T/active"
echo '{}' > "$T/inst/heartbeats.jsonl"
printf '3\nALARM: 3 gate_down beat(s) in a row, newest 2026-12-31T07:00:00Z\n' > "$T/health"
: > "$T/calls.log"
run
if [ "$(cat "$T/rc")" -eq 3 ] && grep -q "^.*GATE: ALARM: 3 gate_down" "$T/out" && grep -q "an operator's to fix" "$T/out"
then pass "a gate_down alarm is said and exits 3"
else fail "gate down" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi
if grep -qE "systemctl restart|curl -m" "$T/calls.log"
then fail "gate down" "probed or restarted the model: $(cat "$T/calls.log")"
else pass "and the model is neither probed nor restarted"; fi

echo "== between beats, a stuck streak is shown but is not the watchdog's fault"
printf '3\nALARM: 3 stuck beat(s) in a row, newest 2026-12-31T07:00:00Z\n' > "$T/health"
: > "$T/calls.log"
run
if [ "$(cat "$T/rc")" -eq 0 ] && grep -q "HEALTH: ALARM: 3 stuck" "$T/out" && ! grep -q "systemctl restart" "$T/calls.log"
then pass "a stuck alarm is shown, exit 0, no restart"
else fail "stuck shown" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi

# COMPOSED (Sprout/Nova HOLD on #1059): the two cases above feed the watchdog a preselected ALARM line. Here the
# REAL beat_health reads a real record. In the common gate outage every beat tries 3+ acts and the gate refuses
# them all, so each beat is CLASS stuck and FLAG gate_down. Until the producer's precedence fix, that read as
# "ALARM: 3 stuck", and the watchdog printed HEALTH and exited 0 through the whole outage.
REAL_REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
beats_refused() {  # $1 = the rule every act was refused under
    for i in 0 1 2; do
        printf '{"ts":"2026-12-31T0%s:00:00Z","explore":{"reply":"","trace":[' "$i"
        for j in 0 1 2; do
            [ "$j" -gt 0 ] && printf ','
            printf '{"effector":"memory_write","args":{},"ok":false,"refused":true,"error":"x","rule":"%s"}' "$1"
        done
        printf ']},"reflect":null,"answer":null}\n'
    done
}
real_run() { SAGE_PY=python3 SAGE_REPO="$REAL_REPO" bash "$WATCHDOG" > "$T/out" 2>&1; echo $? > "$T/rc"; }

echo "== composed: a gate outage whose beats are all stuck is said as GATE by the real producer"
beats_refused gate.unreachable > "$T/inst/heartbeats.jsonl"
: > "$T/calls.log"
real_run
if [ "$(cat "$T/rc")" -eq 3 ] && grep -q "GATE: ALARM: 3 gate_down" "$T/out" && ! grep -q "HEALTH:" "$T/out"
then pass "three gate-refused stuck beats: GATE line, exit 3"
else fail "composed gate down" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi
if grep -qE "systemctl restart|curl -m" "$T/calls.log"
then fail "composed gate down" "probed or restarted the model: $(cat "$T/calls.log")"
else pass "and the model is neither probed nor restarted"; fi

echo "== composed control: the same beats refused by LAW are still stuck, shown, exit 0"
beats_refused mrh.path > "$T/inst/heartbeats.jsonl"
: > "$T/calls.log"
real_run
if [ "$(cat "$T/rc")" -eq 0 ] && grep -q "HEALTH: ALARM: 3 stuck" "$T/out" && ! grep -q "GATE:" "$T/out"
then pass "three law-refused stuck beats: HEALTH line, exit 0"
else fail "composed stuck" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi
echo '{}' > "$T/inst/heartbeats.jsonl"
printf '0\n' > "$T/health"

echo "== the deadline (Nova, HOLD on #962): a model that never answers still gets its restart"
UNIT="$(cd "$SCRIPT_DIR/.." && pwd)/beat-watchdog.service"
unit_timeout="$(sed -n 's/^TimeoutStartSec=\([0-9]*\)$/\1/p' "$UNIT")"
budget_default="$(sed -n 's/^BUDGET_S="\${SAGE_WATCHDOG_BUDGET_S:-\([0-9]*\)}"$/\1/p' "$WATCHDOG")"
if [ -n "$unit_timeout" ] && [ -n "$budget_default" ] && [ "$unit_timeout" -gt "$budget_default" ]
then pass "the unit's TimeoutStartSec ($unit_timeout) is above the script's whole budget ($budget_default)"
else fail "unit deadline" "TimeoutStartSec='$unit_timeout' budget='$budget_default'"; fi

export SAGE_BEAT_MODEL=test-model SAGE_WATCHDOG_BUDGET_S=12 SAGE_WATCHDOG_PROBE_S=3 \
       SAGE_WATCHDOG_RESTART_RESERVE_S=4 SAGE_WATCHDOG_SETTLE_S=0
echo inactive > "$T/active"
echo '{}' > "$T/inst/heartbeats.jsonl"
printf '3\nALARM: 4 mute beats in the last 12\n' > "$T/health"
echo silent > "$T/curl_mode"
: > "$T/calls.log"
t0=$(date +%s); run; took=$(( $(date +%s) - t0 ))
if grep -q "sudo -n systemctl restart ollama.service" "$T/calls.log" && grep -q "MUTE: restarted; probe 000" "$T/out" \
   && [ "$(cat "$T/rc")" -eq 3 ]
then pass "silent model, not a dry run: restart requested, the after-probe reported, exit 3"
else fail "silent model" "rc=$(cat "$T/rc") calls=$(tr '\n' '|' < "$T/calls.log") out=$(cat "$T/out")"; fi
if [ "$took" -le 12 ]; then pass "and the whole run stayed inside its ${SAGE_WATCHDOG_BUDGET_S}s budget (${took}s)"
else fail "budget" "took ${took}s of ${SAGE_WATCHDOG_BUDGET_S}s"; fi
first_m="$(sed -n 's/^curl -m //p' "$T/calls.log" | head -n 1)"
if [ "${first_m:-99}" -le 3 ]; then pass "the first probe asked for at most its allowance (-m $first_m)"
else fail "probe allowance" "first probe -m ${first_m}"; fi

echo "== the healthy control: no restart"
echo ok > "$T/curl_mode"
: > "$T/calls.log"
run
if ! grep -q "systemctl restart" "$T/calls.log" && grep -q "the model answers now" "$T/out" && [ "$(cat "$T/rc")" -eq 0 ]
then pass "a model that answers is left alone, exit 0"
else fail "healthy control" "rc=$(cat "$T/rc") $(cat "$T/out")"; fi

echo "== a restart that never returns is cut off inside the budget"
echo silent > "$T/curl_mode"
echo 30 > "$T/restart_sleep"
t0=$(date +%s); run; took=$(( $(date +%s) - t0 ))
rm -f "$T/restart_sleep"
if grep -q "could not restart" "$T/out" && [ "$took" -le 12 ]
then pass "a hung restart is reported as such, ${took}s into a 12s budget"
else fail "hung restart" "took ${took}s; $(cat "$T/out")"; fi

echo
echo "  $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
