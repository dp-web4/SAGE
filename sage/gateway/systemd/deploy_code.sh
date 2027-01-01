#!/bin/bash
# A read-only copy of the SAGE code outside the operator's home (SAGE #834, S4 groundwork).
#
# A being with an account of its own is not in the operator's group, so it cannot read a checkout under the
# operator's home. It runs from this copy instead: one committed revision, owned by root, readable by all,
# writable by nobody else. Because the copy is exactly a commit, it can be checked against git at any time.
#
#   sudo bash sage/gateway/systemd/deploy_code.sh                  # dry run: says what it would deploy
#   sudo bash sage/gateway/systemd/deploy_code.sh --apply          # deploy HEAD and point `current` at it
#   sudo bash sage/gateway/systemd/deploy_code.sh --apply <rev>    # deploy a named revision
#   bash sage/gateway/systemd/deploy_code.sh --verify              # compare `current` with its commit
#   sudo bash sage/gateway/systemd/deploy_code.sh --rollback       # point `current` at the previous deploy
#   sudo bash sage/gateway/systemd/deploy_code.sh --prune          # lists the copies it would remove
#   sudo bash sage/gateway/systemd/deploy_code.sh --prune --apply --confirm-quiescent=<what the dry run printed>
#
# Every deploy leaves a whole copy behind. --prune removes every copy that neither `current` nor `previous` points
# at, and any unfinished one; those two are always kept, so --rollback still works after it.
#
# WHAT MAKES A REMOVAL SAFE IS THE OPERATOR'S CONFIRMATION, NOT THE SCAN (NOVA on #1055). A process resolves
# `current` when it starts and keeps the copy that was current then, and nothing this script can read proves that
# no process does: a Python process that has finished importing holds no file of its copy open, and one that put a
# copy on its path through its environment names it nowhere this script looks. So --prune --apply removes nothing
# unless the operator also says --confirm-quiescent: every process that runs SAGE code was started, or restarted
# through its unit, after `current` last moved, and no copy but `current` and `previous` is still wanted (to go
# back to, or for any other use). The dry run prints that moment.
#
# The confirmation names the switch it is about (NOVA on #1055 revision 3, and on #1062): a time is a bucket, not
# an identity, so every switch of `current` is recorded in $ROOT/.switch, under the lock, as a generation that
# only grows and a random nonce: first "pending <gen> <copy> <nonce>" before the link moves, then
# "<gen> <copy> <nonce> <ns>" once it has, where <ns> is read after the move, so it is never earlier than the
# moment `current` became visible. The dry run prints <copy>#<gen>-<nonce>, and --confirm-quiescent=<that> is
# checked against the record after the lock is held. Any later switch, even back to the same copy within the same
# instant, gives a new generation and nonce, and the old confirmation is refused. So is every prune while the
# record is missing (a tree last switched before records were kept: the next --apply or --rollback writes one),
# pending (a switch that did not finish), malformed, not root's, or naming another copy than `current`.
# The scan's cutoff is <ns>, rounded up to the hundredth: a process started at it counts as started before.
#
# The scan is supplemental evidence, and it can only stop a prune, never permit one. It reads each process's
# executable, working directory, root, open and mapped files, and the words of its command line. A process that
# refers to a copy, `current` or `previous` by one of those and started no later than the switch contradicts the
# confirmation: it is named, and nothing is removed even when --confirm-quiescent is given. A copy a process is
# seen in is kept as well. Only the caller's own processes can be read without root, so a prune that removes
# anything needs root unless it is a trial (SAGE_CODE_ROOT set). Each prune that removes copies appends who
# confirmed it, when, what it kept and what it removed to $ROOT/.prune.log.
#
# --apply, --rollback and --prune --apply take one lock, $ROOT/.deploy.lock, and refuse at once while another
# holds it: `current` and `previous` cannot move while a prune decides what they keep.
#
# What is copied: the tracked files under sage/ at that revision, without any instance's own files
# (sage/instances/<name>/...): a being's record is not code. The daemon's release binary is copied to bin/
# when it has been built. Nothing untracked and nothing uncommitted is copied.
# Root for --apply and --rollback. A trial deploy to another place (SAGE_CODE_ROOT set) may be made without
# root; its files stay the caller's, and it says so. SAGE_CODE_REPO names the checkout to deploy from when
# it is not the one this script sits in.
set -euo pipefail

ROOT=${SAGE_CODE_ROOT:-/opt/sage}
here=$(cd "$(dirname "$0")" && pwd)
repo=${SAGE_CODE_REPO:-$(cd "$here/../../.." && pwd)}     # this script sits at sage/gateway/systemd/
mode=dry
rev=HEAD
prune=
quiescent=
for a in "$@"; do
  case "$a" in
    --apply) mode=apply ;;
    --verify) mode=verify ;;
    --rollback) mode=rollback ;;
    --prune) prune=1 ;;
    --confirm-quiescent=?*) quiescent=${a#--confirm-quiescent=} ;;
    --confirm-quiescent|--confirm-quiescent=)
      echo "--confirm-quiescent names the switch it confirms: run --prune and pass the --confirm-quiescent=... it prints" >&2
      exit 2 ;;
    -*) echo "unknown option $a" >&2; exit 2 ;;
    *) rev=$a ;;
  esac
done
[ -z "$quiescent" ] || { [ -n "$prune" ] && [ "$mode" = apply ]; } || { echo "--confirm-quiescent goes only with --prune --apply" >&2; exit 2; }

# One lock for every act that moves `current` or `previous` or removes a copy; refused at once, never waited on.
take_lock() {
  exec 9>>"$ROOT/.deploy.lock"
  flock -n 9 || { echo "another deploy, rollback or prune holds $ROOT/.deploy.lock: nothing changed, try again when it ends" >&2; exit 1; }
}

# The switch record, $ROOT/.switch. read_switch sets rec_state (none, pending, bad or ok), rec_gen, rec_copy,
# rec_nonce and rec_ns. Only ever replaced whole (written beside it, then renamed), and only under the lock.
read_switch() {
  local a= b= c= d= x=
  rec_state=none rec_gen=0 rec_copy= rec_nonce= rec_ns=
  [ -e "$ROOT/.switch" ] || [ -L "$ROOT/.switch" ] || return 0
  rec_state=bad
  [ -f "$ROOT/.switch" ] && [ ! -L "$ROOT/.switch" ] || return 0
  read -r a b c d x < "$ROOT/.switch" || true
  [ -z "$x" ] || return 0
  if [ "$a" = pending ] && [[ "$b" =~ ^[0-9]+$ ]]; then
    rec_state=pending rec_gen=$b rec_copy=$c
  elif [[ "$a" =~ ^[0-9]+$ ]] && [[ "$b" =~ ^[0-9a-f]{12}$ ]] && [[ "$c" =~ ^[0-9a-f]{8}$ ]] && [[ "$d" =~ ^[0-9]+$ ]]; then
    rec_state=ok rec_gen=$a rec_copy=$b rec_nonce=$c rec_ns=$d
  fi
}
write_switch() {
  printf '%s\n' "$1" > "$ROOT/.switch.new" && chmod 0644 "$ROOT/.switch.new" && mv -T "$ROOT/.switch.new" "$ROOT/.switch"
}
# begin_switch <copy> before `current` moves, end_switch after. A switch that stops between the two leaves
# "pending", and no prune goes ahead on it.
begin_switch() {
  local u
  read_switch
  sw_gen=$(( rec_gen + 1 ))
  read -r u < /proc/sys/kernel/random/uuid
  sw_nonce=${u:0:8}
  sw_copy=$1
  write_switch "pending $sw_gen $sw_copy $sw_nonce"
}
end_switch() {
  write_switch "$sw_gen $sw_copy $sw_nonce $(date +%s%N)"
}

# The copy a path lies in (its name under $ROOT), or nothing. `current` and `previous` count as copies.
#   Adds it to `refs`; no subshell, since it runs once for every link and mapped file of every process.
add_ref() {
  local rest=${1#"$ROOT"/} first
  [ "$rest" != "$1" ] || return 0
  first=${rest%%/*}
  first=${first% (deleted)}
  if [[ "$first" =~ ^(current|previous|[0-9a-f]{12}(\.partial)?)$ ]]; then refs="$refs $first"; fi
  return 0
}

# Walks every process except this script itself, its children and the commands that launched it (sudo, a shell).
# Sets used[copy]="pid (command)" for each copy a process is seen in, and `stale` to the processes that refer to
# a copy and started no later than the second `current` last moved.
ppid_of() {        # sets q to the parent of process $1, or empty once it is gone; builtins only
  local k v
  q=
  [ -r "/proc/$1/status" ] || return 0
  while read -r k v; do [ "$k" != PPid: ] || { q=$v; return 0; }; done < "/proc/$1/status" 2>/dev/null || true
}
scan() {
  local up=" " q=$$ p pid t start switched refs comm k v btime=0 hz f
  while [ -n "$q" ] && [ "$q" != 0 ]; do up="$up$q "; ppid_of "$q"; done
  # In hundredths of a second: whole seconds put a process started just after the switch into the switch's second.
  while read -r k v; do [ "$k" != btime ] || btime=$v; done < /proc/stat
  hz=$(getconf CLK_TCK)
  switched=$moved                                           # from the record read under the lock
  stale=
  for p in /proc/[0-9]*; do
    pid=${p#/proc/}
    case "$up" in *" $pid "*) continue ;; esac              # this script, or what launched it
    ppid_of "$pid"
    [ -n "$q" ] || continue                                 # gone already
    while [ -n "$q" ] && [ "$q" -gt 1 ]; do                 # a child of this script (its own find, awk ...)
      [ "$q" != $$ ] || continue 2
      ppid_of "$q"
    done
    refs=
    # One find per process for its executable, working directory, root and open files, one awk for its mapped files.
    while IFS= read -r t; do add_ref "$t"; done < <(find "$p/exe" "$p/cwd" "$p/root" "$p/fd" -maxdepth 1 -type l -printf '%l\n' 2>/dev/null)
    while IFS= read -r t; do add_ref "$t"; done < <(awk '$6 ~ /^\// {print $6}' "$p/maps" 2>/dev/null | sort -u)
    if [ -r "$p/cmdline" ]; then
      while IFS= read -r -d '' t; do add_ref "$t"; done < "$p/cmdline" || true
    fi
    [ -n "$refs" ] || continue
    comm=$(cat "$p/comm" 2>/dev/null) || continue
    for c in $refs; do
      case "$c" in current|previous) c=$(basename "$(readlink -f "$ROOT/$c")") ;; esac
      [ -n "${used[$c]:-}" ] || used[$c]="$pid ($comm)"
    done
    # Field 22 of stat is the start, in ticks since boot; the fields are read after the command's closing paren,
    # since a command name may hold spaces. A process that is gone by now is skipped.
    t=$(cat "$p/stat" 2>/dev/null) || continue
    read -ra f <<< "${t##*) }"
    start=$(( btime * 100 + f[19] * 100 / hz ))
    [ "$start" -gt "$switched" ] || stale="$stale  pid $pid ($comm), started $(date -d "@$(( start / 100 ))" '+%F %T')"$'\n'
  done
}

if [ -n "$prune" ]; then
  [ "$mode" = dry ] || [ "$mode" = apply ] || { echo "--prune goes alone, or with --apply" >&2; exit 2; }
  # Without `current` there is no telling which copy is in use, so nothing is offered for removal.
  [ -L "$ROOT/current" ] && [ -d "$ROOT/current/" ] || { echo "no current deploy at $ROOT: nothing is pruned without one" >&2; exit 1; }
  if [ "$mode" = apply ]; then
    [ "$(id -u)" = 0 ] || [ -n "${SAGE_CODE_ROOT:-}" ] || { echo "run with sudo"; exit 1; }
    if [ -z "$quiescent" ]; then
      echo "a prune removes copies only on the operator's word that every process running SAGE code was started or" >&2
      echo "restarted after current last moved, and that no copy but current and previous is wanted. Not seeing a" >&2
      echo "process use a copy does not prove that none does. Restart them through their units, run --prune, and add" >&2
      echo "the --confirm-quiescent=... it prints. Nothing removed." >&2
      exit 1
    fi
    take_lock
  fi
  [ "$(id -u)" = 0 ] || echo "not root: only $(id -un)'s own processes can be read, so another user's use of a copy is not seen"
  # By where each link ends up, not by how it is written: a link somebody rewrote as a full path still keeps its copy.
  # Read after the lock is held, so neither link can move between this and the last removal; the switch the
  # operator confirmed is checked here too.
  cur=$(basename "$(readlink -f "$ROOT/current")")
  read_switch
  why=
  case "$rec_state" in
    none) why="no switch record at $ROOT/.switch: current was last moved before records were kept. The next --apply or --rollback writes one" ;;
    pending) why="the last switch ($rec_gen, to $rec_copy) did not finish. Finish it with --apply or --rollback" ;;
    bad) why="$ROOT/.switch is not a switch record" ;;
    ok) [ "$rec_copy" = "$cur" ] || why="$ROOT/.switch names $rec_copy, but current is $cur" ;;
  esac
  if [ -z "$why" ] && [ "$(id -u)" = 0 ] && [ -z "${SAGE_CODE_ROOT:-}" ] && [ "$(stat -c %u "$ROOT/.switch")" != 0 ]; then
    why="$ROOT/.switch is not root's"
  fi
  if [ -n "$why" ]; then
    echo "$why. Nothing can be confirmed, so nothing is removed." >&2
    exit 1
  fi
  switch="$cur#$rec_gen-$rec_nonce"
  moved=$(( (rec_ns + 9999999) / 10000000 ))                # hundredths, rounded up: never before it was visible
  switched_at=$(date -d "@$(( moved / 100 ))" '+%F %T')
  if [ "$mode" = apply ] && [ "$quiescent" != "$switch" ]; then
    echo "--confirm-quiescent=$quiescent is not the last switch: current is $switch (moved $switched_at)." >&2
    echo "The confirmation speaks of processes started before the switch it names. Confirm this one. Nothing removed." >&2
    exit 1
  fi
  prev=
  [ ! -L "$ROOT/previous" ] || prev=$(basename "$(readlink -f "$ROOT/previous")")
  keep=" $cur $prev "
  declare -A used=()
  scan
  if [ -n "$stale" ]; then
    echo "started before current last moved ($switched_at), and refers to a copy:"
    printf '%s' "$stale"
    echo "such a process may run code from whichever copy was current when it started. Restart it onto current, then prune."
    if [ "$mode" = apply ]; then echo "nothing removed: the scan contradicts --confirm-quiescent" >&2; exit 1; fi
    echo "(--apply would refuse while it runs)"
  fi
  n=0
  for d in "$ROOT"/*; do
    name=${d##*/}
    # Only what a deploy makes: a directory (never a link) named by twelve hex digits, or its unfinished form.
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    [[ "$name" =~ ^[0-9a-f]{12}(\.partial)?$ ]] || continue
    case "$keep" in *" $name "*) continue ;; esac
    if [ -n "${used[$name]:-}" ]; then echo "in use    $name, by pid ${used[$name]}: kept"; keep="$keep$name "; continue; fi
    # Under the lock nothing moves the links, but the copy they name is checked again just before each removal.
    case " $(basename "$(readlink -f "$ROOT/current")") $(basename "$(readlink -f "$ROOT/previous" 2>/dev/null)" 2>/dev/null) " in
      *" $name "*) echo "now named by current or previous: $name kept"; continue ;;
    esac
    n=$((n+1))
    size=$(du -sh "$d" | cut -f1)
    if [ "$mode" = apply ]; then
      rm -rf -- "$d"
      echo "removed   $name ($size)"
      removed="${removed:-} $name"
    else
      echo "would remove  $name ($size)"
    fi
  done
  echo "kept     $keep"
  if [ -n "${removed:-}" ]; then
    printf '%s confirmed-quiescent-by=%s switch=%s current-moved=%s kept=%s removed=%s\n' "$(date '+%F %T %z')" \
      "${SUDO_USER:-$(id -un)}" "$switch" "$switched_at" "$(echo $keep)" "$(echo $removed)" >> "$ROOT/.prune.log"
  fi
  if [ "$n" = 0 ]; then echo "nothing to prune"
  elif [ "$mode" = dry ]; then
    echo
    echo "dry run: nothing changed. current last moved at $switched_at. Once every process that runs SAGE code was"
    echo "started or restarted after that, and no copy above is still wanted, add (as root):"
    echo "  --apply --confirm-quiescent=$switch"
  fi
  exit 0
fi

# GIT NEVER RUNS AS ROOT HERE (nomad on #878). The checkout's own config belongs to the operator's uid, and
# `git archive` applies attribute filters: a filter command in that config, selected by a .gitattributes line in
# the commit, would run as whoever runs git. So when this script is root, every git command runs as the
# checkout's owner, and root only unpacks the stream it produces. git's own refusal to read another user's
# repository is left on.
owner=$(stat -c %U "$repo")
if [ "$(id -u)" = 0 ] && [ "$owner" != root ]; then
  g() { runuser -u "$owner" -- git -C "$repo" "$@"; }
else
  g() { git -C "$repo" "$@"; }
fi
# File contents, file modes, and where each link points.
manifest() { (cd "$1" && { find sage -type f -print0 | sort -z | xargs -0 sha256sum; find sage \( -type f -o -type l \) -printf '%p %m %l\n' | sort; } | sha256sum | cut -d' ' -f1); }
archive() { g archive "$1" sage ':(exclude)sage/instances/*/*'; }

if [ "$mode" = verify ]; then
  cur=$(readlink -f "$ROOT/current")
  sha=$(cat "$cur/.deployed-rev")
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  archive "$sha" | tar -x -C "$tmp"
  chmod -R u=rwX,go=rX "$tmp"          # the modes a deploy sets, so modes compare like for like
  want=$(manifest "$tmp")
  have=$(manifest "$cur")
  if [ "$want" = "$have" ]; then echo "ok: $cur is commit $sha, file for file"; exit 0; fi
  echo "DIFFERS: $cur is not commit $sha" >&2
  diff -rq "$tmp/sage" "$cur/sage" | head -20 >&2 || true
  exit 1
fi

if [ "$mode" = rollback ]; then
  [ "$(id -u)" = 0 ] || [ -n "${SAGE_CODE_ROOT:-}" ] || { echo "run with sudo"; exit 1; }
  [ -L "$ROOT/previous" ] || { echo "no previous deploy to go back to" >&2; exit 1; }
  take_lock
  prev=$(readlink "$ROOT/previous")
  was=$(readlink "$ROOT/current")
  begin_switch "$(basename "$prev")"
  ln -sfn "$prev" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
  ln -sfn "$was" "$ROOT/previous.new" && mv -T "$ROOT/previous.new" "$ROOT/previous"    # a second rollback returns
  end_switch
  echo "current -> $prev (previous -> $was)"
  exit 0
fi

sha=$(g rev-parse --verify "$rev^{commit}")
dest="$ROOT/${sha:0:12}"
echo "revision  $sha ($(g log -1 --format=%s "$sha" | cut -c1-70))"
echo "to        $dest, then $ROOT/current -> ${sha:0:12}"
echo "files     $(g ls-tree -r --name-only "$sha" -- sage | grep -vcE '^sage/instances/[^/]+/') tracked under sage/, no instance records"
bin="$repo/sage-rs/target/release/sage-daemon"
[ -x "$bin" ] && echo "binary    $bin -> $dest/bin/sage-daemon (a build, not part of the commit: --verify does not cover it)" \
              || echo "binary    none built at $bin: the daemon unit cannot start from this deploy"
if [ "$mode" = dry ]; then echo; echo "dry run: nothing changed. Add --apply (as root)."; exit 0; fi

if [ "$(id -u)" != 0 ]; then
  [ -n "${SAGE_CODE_ROOT:-}" ] || { echo "run with sudo: the deploy is root's, so no entity can change the code it runs"; exit 1; }
  echo "not root: a trial deploy under $ROOT, owned by $(id -un). Not a deploy an entity should run from."
fi
mkdir -p "$ROOT"
take_lock
if [ ! -d "$dest" ]; then
  rm -rf "$dest.partial"               # what an interrupted deploy left is not built on
  mkdir -p "$dest.partial"
  archive "$sha" | tar -x -C "$dest.partial"
  if [ -x "$bin" ]; then mkdir -p "$dest.partial/bin" && install -m 0755 "$bin" "$dest.partial/bin/sage-daemon"; fi
  echo "$sha" > "$dest.partial/.deployed-rev"
  [ "$(id -u)" != 0 ] || chown -R 0:0 "$dest.partial"
  chmod -R u=rwX,go=rX "$dest.partial"
  mv -T "$dest.partial" "$dest"
fi
if [ -L "$ROOT/current" ] && [ "$(readlink "$ROOT/current")" != "${sha:0:12}" ]; then
  ln -sfn "$(readlink "$ROOT/current")" "$ROOT/previous"
fi
begin_switch "${sha:0:12}"
ln -sfn "${sha:0:12}" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
end_switch
echo "deployed: $ROOT/current -> ${sha:0:12}"
