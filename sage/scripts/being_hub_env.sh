#!/usr/bin/env bash
# being_hub_env.sh — write a being's hub drain env (step 2 of being_hub_join.sh's "after admit"), so its beat
# reads ITS OWN hub mailbox and signs its own sends. One command per machine; run by whoever may write it.
#
# Why (2026-10-02): every admitted being except sprout and mcnugget skipped its inbox drain each beat
# ("no being hub env"), so messages to it waited unread, and its outgoing messages were signed by the seat.
# The join script documents this file but deliberately does not write it (it holds a key path).
#
# What it writes: ~/.config/hub-mesh-<being> + the env suffix, mode 600, from
#   - the SEAT's hub-mesh env file:  CHANNEL_CLIENT, HUB_URL (copied as they are);
#   - the being's published identity: sage/gateway/hub/<being>.lct_publish.json -> MY_LCT = document.id;
#   - the being's own seed:          ~/.web4/<being>/channel_key.bin (made by being_hub_join.sh mint) -> MY_KEYPAIR;
#   - HUB_MESH_STATE=~/.local/state/hub-mesh-<being>.
# It never overwrites an existing file, never prints a key, and never reads the mailbox (a read consumes it).
# It REFUSES unless the seed provably derives the published document's key (the same invariant being_hub_join.sh
# enforces at mint): a stale or moved seed would drain one member's mailbox while signing as another key.
#
# A BEING WITH ITS OWN ACCOUNT (SAGE #971). After entity_cutover.py the being's egress drain runs as its account
# and looks for this file in THAT home, not the operator's. `--home <dir>` writes it there, with the seed read
# from <dir>/.web4/<being>/ and the state dir under <dir>; `--owner <account>` gives the file to that account (as
# root). The seat's CHANNEL_CLIENT/HUB_URL still come from the caller's own seat file. Without --home: as before.
#
# usage: being_hub_env.sh <machine>-being [--sage <SAGE checkout>] [--home <dir>] [--owner <account>]
#        e.g.  being_hub_env.sh cbp-being;   sudo being_hub_env.sh thor-being --home /home/thor-being --owner thor-being
set -euo pipefail
USAGE="usage: being_hub_env.sh <machine>-being [--sage <SAGE checkout>] [--home <dir>] [--owner <account>]"
BEING="${1:?$USAGE}"
shift
SAGE_DIR="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
TARGET_HOME="$HOME"
OWNER=""
while [ $# -gt 0 ]; do
  case "$1" in
    --sage)  SAGE_DIR="${2:?--sage needs a path}"; shift 2 ;;
    --home)  TARGET_HOME="${2:?--home needs a directory}"; shift 2 ;;
    --owner) OWNER="${2:?--owner needs an account}"; shift 2 ;;
    *) echo "being_hub_env: unknown argument $1. $USAGE" >&2; exit 2 ;;
  esac
done
SEAT_ENV="${HUB_MESH_ENV:-$HOME/.config/hub-mesh.env}"
OUT="$TARGET_HOME/.config/hub-mesh-$BEING.env"
DOC="$SAGE_DIR/sage/gateway/hub/$BEING.lct_publish.json"
SEED="$TARGET_HOME/.web4/$BEING/channel_key.bin"

fail() { echo "being_hub_env: $*" >&2; exit 1; }
# ROOT NEVER TOUCHES A PATH IN THE ACCOUNT'S HOME (review of #972). That home is the account's to rearrange: a
# `.config` or `.web4` swapped for a link, or the output file swapped between a check and a write, would turn a
# root write or chown into one at a place the account chose. So with --owner every test, read and write under
# TARGET_HOME runs AS the account: a link there reaches only what the account could already reach. Root keeps
# only what is the operator's: the seat file and the published document.
if [ -n "$OWNER" ]; then
  [ "$(id -u)" = 0 ] || fail "--owner needs root (it runs the account's side as that account)."
  id -u "$OWNER" >/dev/null 2>&1 || fail "no account named $OWNER"
  as_target() { runuser -u "$OWNER" -- "$@"; }
else
  as_target() { "$@"; }
fi
as_target test -e "$OUT" && fail "$OUT already exists; not overwriting. (Nothing to do if the beat drains.)"
[ -s "$SEAT_ENV" ] || fail "no seat hub-mesh env at $SEAT_ENV (set HUB_MESH_ENV)."
[ -s "$DOC" ] || fail "no published identity $DOC: was $BEING minted and joined? (being_hub_join.sh)"
as_target test -s "$SEED" || fail "no seed at $SEED: the being's own key. Mint/join it (being_hub_join.sh), or re-key: dp."
LCT="$(python3 -I -c "import json,sys; print(json.load(open(sys.argv[1]))['document']['id'])" "$DOC")"
[ -n "$LCT" ] || fail "no document.id in $DOC"
# THE SEED MUST BE THIS IDENTITY (GPT on #327; same check as being_hub_join.sh seed_matches_doc). The seed is read
# by the account (as_target cat) and handed over a pipe; nothing here prints it.
CHECK='
import json, sys
try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    sys.exit(2)
seed = sys.stdin.buffer.read()
if len(seed) != 32:
    sys.exit(1)
own = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw().hex()
sys.exit(0 if own == json.load(open(sys.argv[1]))["document"]["public_key"]["key"].lower() else 1)
'
rc=0
as_target cat -- "$SEED" | python3 -I -c "$CHECK" "$DOC" || rc=$?
case $rc in
  0) ;;
  2) fail "cannot prove the seed is $BEING's identity: python3 'cryptography' is not installed. Install it, then re-run." ;;
  *) fail "the seed at $SEED does NOT derive the key in $DOC: two different identities. Find out which one is $BEING before touching either (dp)." ;;
esac
# the two shared settings, exactly as the seat's file states them (it is shell-sourced, so source it in a subshell)
mapfile -d '' -t SHARED < <(bash -c 'set -a; source "$1"; printf "%s\0%s\0" "${CHANNEL_CLIENT:-}" "${HUB_URL:-}"' _ "$SEAT_ENV")
CC="${SHARED[0]:-}"; HU="${SHARED[1]:-}"
[ -n "$CC" ] && [ -n "$HU" ] || fail "the seat file has no CHANNEL_CLIENT/HUB_URL"
# written single-quoted, so the file sources to exactly these values; a value we cannot quote that way is refused
q() { case "$1" in *"'"*|*$'\n'*) fail "a value contains a quote or newline; refusing to write it" ;; esac; printf "'%s'" "$1"; }
QCC=$(q "$CC"); QHU=$(q "$HU"); QLCT=$(q "$LCT"); QSEED=$(q "$SEED"); QSTATE=$(q "$TARGET_HOME/.local/state/hub-mesh-$BEING")
# The client path comes from the SEAT's file and may sit in the operator's home. A file the account cannot use
# would only fail later, at the being's first send, as a transport fault; refuse here instead.
if [ -n "$OWNER" ]; then
  as_target test -x "$CC" \
    || fail "CHANNEL_CLIENT ($CC) is not executable by $OWNER; install the client where that account can run it, then re-run."
fi
# Made and written by the target account itself, umask 077: mode 700/600 and its owner without any chown. `set -C`
# opens the file O_EXCL, so a file or link that appeared after the check above is refused, not followed.
as_target sh -c 'umask 077; mkdir -p "$0"' "$TARGET_HOME/.config"
as_target sh -c 'umask 077; set -C; exec cat > "$0"' "$OUT" <<EOF \
  || fail "could not create $OUT (it appeared since the check, or the account cannot write there); nothing overwritten."
# $BEING's own hub identity (being_hub_env.sh, $(date -u +%Y-%m-%dT%H:%M:%SZ)): its beat drains this mailbox.
CHANNEL_CLIENT=$QCC
HUB_URL=$QHU
MY_LCT=$QLCT
MY_KEYPAIR=$QSEED
HUB_MESH_STATE=$QSTATE
EOF
echo "being_hub_env: wrote $OUT (mode 600) for $BEING, MY_LCT=$LCT. The next beat's hub_inbox should show 'fetched'."
