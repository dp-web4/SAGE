#!/usr/bin/env bash
# The dead-man's switch for the being's beat.
#
# dp, 2026-09-09: "i am thinking of a beat like a watchdog timer, where activity resets it.
# rather than a timed interrupt."
#
# The beat timer is already that: OnUnitInactiveSec counts from when a beat ENDED, so
# working pushes the next one out and there is no cadence to interrupt anything. What that
# leaves open is the failure this machine produced twice today — the timer itself stopping
# while everything still reads healthy:
#
#   * 2026-09-09 05:00 UTC: sage-heartbeat.timer sat `active (running)` with `Trigger: n/a`
#     and NextElapseUSecMonotonic=infinity. The being would never have woken again.
#   * the beat now checks that a next wake is armed before it exits — but THAT CHECK LIVES
#     INSIDE THE THING IT WATCHES. If no beat runs, nothing checks.
#
# So this runs on its own timer, reads nothing but a file mtime, and fires a beat when the
# being has been quiet for longer than it should be. A watchdog whose only health check is
# performed by the process it is watching is not a watchdog.
#
# ACTIVITY, precisely: the newest mtime of heartbeats.jsonl (written at beat end) and
# heartbeat.partial.jsonl (written per generate, so a long beat keeps kicking it). That
# makes "activity" mean the being doing something, not merely a beat having completed —
# which is what lets a two-hour beat run without this firing underneath it.
set -uo pipefail
START_S="$(date +%s)"   # the run's clock starts with the unit's: every slow step draws on BUDGET_S from here

# WHICH BEING. Named by the unit, never guessed: the switch runs in the operator's manager, and a default instance
# would watch one machine's being on every machine. (Legion's carrier had its own path here until 2026-12-05.)
INSTANCE="${SAGE_INSTANCE:-}"
if [ -z "$INSTANCE" ]; then
    printf '%s FAILED: SAGE_INSTANCE is not set; the switch does not know which being to watch\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    exit 1
fi
UNIT="${SAGE_BEAT_UNIT:-sage-heartbeat.service}"
TIMER="${SAGE_BEAT_TIMER:-sage-heartbeat.timer}"
IDLE_S="${SAGE_IDLE_S:-1800}"           # the beat interval the timer is set to
GRACE="${SAGE_WATCHDOG_GRACE:-2}"       # fire after this many idle intervals of silence
DRY="${SAGE_WATCHDOG_DRY:-0}"
# WHOSE MANAGER HOLDS THE BEAT. A being on its own account (SAGE #834; Legion since 2026-12-04) has
# its beat unit and timer in that account's user manager, and `systemctl --user` here reaches only the
# operator's, where the old copy of the unit is guarded and never starts. Name the account and every
# ask goes to its manager, through `sudo -n` (the operator's sudo; refused, it says so). Unset: as before.
BEAT_ACCOUNT="${SAGE_BEAT_ACCOUNT:-}"
beatctl() {
    if [ -n "$BEAT_ACCOUNT" ]; then sudo -n systemctl --user -M "${BEAT_ACCOUNT}@" "$@"; else systemctl --user "$@"; fi
}

say() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

newest=0
for f in "$INSTANCE/heartbeats.jsonl" "$INSTANCE/heartbeat.partial.jsonl"; do
    if [ -f "$f" ]; then
        m="$(stat -c %Y "$f" 2>/dev/null || echo 0)"
        [ "$m" -gt "$newest" ] && newest="$m"
    fi
done
if [ "$newest" -eq 0 ]; then
    say "FAILED: no beat record under $INSTANCE — cannot tell whether the being is alive"
    exit 1
fi

now="$(date +%s)"
quiet=$(( now - newest ))
limit=$(( IDLE_S * GRACE ))
running="$(beatctl is-active "$UNIT" 2>/dev/null)"
next="$(beatctl list-timers "$TIMER" --no-pager 2>/dev/null | sed -n 2p | cut -c1-28)"

# MUTE beats: woken on time, and the model never answered. 2026-11-02 → 11-09 the lid closed mid-inference,
# the ollama runner resumed wedged, and 163 beats in a row recorded "[OllamaIRP: Error: timed out]" in every
# phase while this switch said OK every ten minutes — it only asked whether the being was WOKEN. The being
# cannot repair this (what is broken is what it thinks with), so the switch does, by two signals:
#
#   * DURING a beat: ollama's own log. Two /api/chat calls in a row that end "500 | 10m0s" (the client gave
#     up) with no success between mean the runner is wedged. Beats run back to back — in the outage each
#     one lasted 4,202s of a ~4,245s spacing — so a check that waits for a gap between beats would land in
#     one about 7% of the time. Measured over ollama's log 10-17 → 11-09: 1,066 such pairs inside the
#     outage, 0 outside it.
#   * BETWEEN beats: when the newest beat record is mute (beat_health), ask the model for ten tokens.
#
# Either one restarts ollama through its unit (never by hand), and says so loudly.
# The code beat_health runs from: the deployed copy since the being moved to its own account (SAGE #834).
REPO="${SAGE_REPO:-/opt/sage/current}"
MODEL="${SAGE_BEAT_MODEL:-}"              # only the between-beats probe needs it; unset, the probe says so
OLLAMA="${OLLAMA_URL:-http://localhost:11434}"
OLLAMA_UNIT="${OLLAMA_UNIT:-ollama.service}"
PY="${SAGE_PY:-python3}"
mute_fault=0
gate_fault=0   # a gate-down streak: not this script's to repair, but a fault all the same

# ONE BUDGET FOR THE WHOLE RUN (Nova, HOLD on #962). The unit is a oneshot with a start timeout, and the
# repair it exists for comes LAST: probe, restart, wait, probe again. With a 120 s probe inside a 120 s unit,
# a model that never answers ran the clock out before the restart was ever asked for: the one case the repair
# is for. Every slow step now takes its allowance from what is left of BUDGET_S, keeping RESTART_RESERVE_S back
# for the restart itself; the unit's TimeoutStartSec sits above BUDGET_S (pinned by the test).
BUDGET_S="${SAGE_WATCHDOG_BUDGET_S:-360}"
PROBE_S="${SAGE_WATCHDOG_PROBE_S:-90}"
RESTART_RESERVE_S="${SAGE_WATCHDOG_RESTART_RESERVE_S:-100}"
SETTLE_S="${SAGE_WATCHDOG_SETTLE_S:-5}"
remaining() { echo $(( BUDGET_S - ($(date +%s) - START_S) )); }
# allowance KEEP: up to PROBE_S seconds, leaving KEEP seconds of the budget untouched; 0 when there is no room.
allowance() {
    local left=$(( $(remaining) - $1 ))
    [ "$left" -gt "$PROBE_S" ] && left="$PROBE_S"
    [ "$left" -lt 1 ] && left=0
    echo "$left"
}

# probe KEEP: ask the model for ten tokens within its allowance; prints the HTTP code, or why it did not ask.
probe() {
    if [ -z "$MODEL" ]; then
        echo "no-model-named"   # SAGE_BEAT_MODEL unset: nothing to ask, and saying so is the answer
        return
    fi
    local m
    m="$(allowance "${1:-0}")"
    if [ "$m" -lt 1 ]; then
        echo "no-time-left"
        return
    fi
    curl -s -m "$m" -o /dev/null -w '%{http_code}' "$OLLAMA/api/generate" \
        -d "{\"model\":\"$MODEL\",\"prompt\":\"ok\",\"stream\":false,\"think\":false,\"keep_alive\":-1,\"options\":{\"num_predict\":10}}"
}
# repair WHY POST_PROBE: restart the model's unit, optionally probe after, notify, mark the fault.
repair() {
    mute_fault=1
    if [ "$DRY" = "1" ]; then
        say "MUTE: dry run, not restarting ${OLLAMA_UNIT}"
        return
    fi
    say "MUTE: restarting ${OLLAMA_UNIT} ($(remaining)s of the run's budget left)"
    local after="not probed (a beat is running; its next call will tell)"
    local limit=$(( $(remaining) - 5 ))
    [ "$limit" -lt 1 ] && limit=1
    if timeout "$limit" sudo -n systemctl restart "$OLLAMA_UNIT" 2>/dev/null; then
        if [ "$2" = "probe" ]; then
            sleep "$SETTLE_S"
            after="probe $(probe 5)"
        fi
        say "MUTE: restarted; ${after}"
    else
        after="could not restart (sudo -n refused, or no answer within ${limit}s) — an operator must"
        say "MUTE: ${after}"
    fi
    command -v notify-send >/dev/null && notify-send -u critical "$(basename "$INSTANCE") is MUTE" "$1 — ${after}" 2>/dev/null
}
if [ "$running" = "active" ] || [ "$running" = "activating" ]; then
    # SAGE_WATCHDOG_OLLAMA_LOG: a file standing in for the journal (tests, and replaying a past outage).
    if [ -n "${SAGE_WATCHDOG_OLLAMA_LOG:-}" ]; then
        ollama_log() { cat "$SAGE_WATCHDOG_OLLAMA_LOG"; }
    else
        ollama_log() { journalctl -u "$OLLAMA_UNIT" --since "-30min" -o cat --no-pager 2>/dev/null; }
    fi
    last2="$(ollama_log | grep -E 'POST +"/api/chat"' | tail -2)"
    if [ "$(printf '%s\n' "$last2" | grep -cE '\| 500 \| +10m0s \|')" -eq 2 ]; then
        say "MUTE: the being's last two model calls both failed at the 10-minute timeout (ollama log):"
        printf '%s\n' "$last2" | while IFS= read -r l; do say "MUTE:   $l"; done
        repair "two model calls in a row timed out at 10m during a beat" running
    fi
else
    health="$(cd "$REPO" && "$PY" -m sage.gateway.beat_health --instance "$INSTANCE" --last 12 --check 2>&1)"
    hrc=$?
    if [ "$hrc" -eq 3 ] && printf '%s' "$health" | grep -q '^ALARM: [0-9]* mute'; then
        alarm="$(printf '%s' "$health" | grep '^ALARM')"
        say "MUTE: ${alarm}"
        code="$(probe "$RESTART_RESERVE_S")"   # leave room for the restart this probe may call for
        if [ "$code" = "200" ]; then
            say "MUTE: the model answers now (probe 200) — the outage has cleared; the next beat should speak"
        else
            say "MUTE: the model does not answer (probe '${code}')"
            repair "${alarm}; probe ${code}" probe
        fi
    elif [ "$hrc" -eq 3 ] && printf '%s' "$health" | grep -q '^ALARM: [0-9]* gate_down'; then
        # GATE DOWN (SAGE #1057): the being's acts were refused because the gate could not judge them.
        # The model is fine, so a restart here would only cost the being its warm model: say it, notify, and
        # fault. Until #1057's follow-up this rc-3 answer fell through both branches and the run exited 0.
        alarm="$(printf '%s' "$health" | grep '^ALARM')"
        say "GATE: ${alarm}"
        say "GATE: the gate could not judge the being's acts; restarting the model will not help. The gate (hestia) must come back: an operator's to fix"
        gate_fault=1
        command -v notify-send >/dev/null && notify-send -u critical "$(basename "$INSTANCE") gate is DOWN" "$alarm" 2>/dev/null
    elif [ "$hrc" -eq 3 ]; then
        # stuck / looped: the being's own conduct, not the machine's. Shown, not repaired, not a fault here.
        say "HEALTH: $(printf '%s' "$health" | grep '^ALARM') (not the watchdog's to repair)"
    elif [ "$hrc" -ne 0 ]; then
        say "MUTE: could not read beat health (rc ${hrc}): $(printf '%s' "$health" | tail -1)"
    fi
fi

if [ "$running" = "active" ] || [ "$running" = "activating" ]; then
    say "OK: a beat is running now (quiet ${quiet}s; the being is working)"
    exit $(( mute_fault || gate_fault ? 3 : 0 ))
fi
if [ "$quiet" -lt "$limit" ]; then
    say "OK: quiet ${quiet}s, under the ${limit}s limit; next wake: ${next:-unknown}"
    # A mute repair is a fault even when the wake schedule is fine: exiting 0 would make it a diary.
    exit $(( mute_fault || gate_fault ? 3 : 0 ))
fi

# Silent too long. Say everything an operator needs before doing anything about it.
say "WATCHDOG: the being has done nothing for ${quiet}s (limit ${limit}s = ${GRACE} x ${IDLE_S}s)."
say "WATCHDOG: beat unit is '${running:-unknown}'; timer's next wake reads: ${next:-NONE}"
mono="$(beatctl show "$TIMER" -p NextElapseUSecMonotonic --value 2>/dev/null)"
real="$(beatctl show "$TIMER" -p NextElapseUSecRealtime --value 2>/dev/null)"
say "WATCHDOG: NextElapse monotonic='${mono}' realtime='${real}'"
if [ "$mono" = "infinity" ] || { [ -z "$real" ] && [ -z "$mono" ]; }; then
    say "WATCHDOG: the timer has STOPPED SCHEDULING — this is the 2026-09-09 failure exactly."
fi

if [ "$DRY" = "1" ]; then
    say "WATCHDOG: dry run, not starting a beat"
    exit 3
fi
say "WATCHDOG: starting a beat now"
beatctl start --no-block "$UNIT" || say "WATCHDOG: could not start $UNIT"
# Re-arm the primary timer too: if it had stopped scheduling, a beat alone does not fix it
# for next time (the beat's own arm_next_wake will, but only once it reaches its end).
beatctl restart "$TIMER" 2>/dev/null && say "WATCHDOG: primary timer restarted"
say "WATCHDOG: next wake now reads: $(beatctl list-timers "$TIMER" --no-pager 2>/dev/null | sed -n 2p | cut -c1-28)"
# Non-zero on purpose: having to intervene is a fault, and a fault that exits 0 is a diary.
exit 3
