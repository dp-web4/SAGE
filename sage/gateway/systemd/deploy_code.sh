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
#   sudo bash sage/gateway/systemd/deploy_code.sh --prune --apply  # removes them
#
# Every deploy leaves a whole copy behind. --prune removes every copy that neither `current` nor `previous` points
# at, and any unfinished one; those two are always kept, so --rollback still works after it. A copy a running
# process still uses is kept too, and the process is named: a daemon started before later deploys runs from the
# copy that was `current` when it started (the link is resolved at exec), not from today's. "Uses" means its
# executable, working directory, root, a mapped file or an open file lies in the copy. A Python process that has
# finished reading a module holds none of those, so one started before a deploy can still be missed: restart such
# a process onto `current` before pruning. Without root only the caller's own processes can be seen, and it says so.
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
for a in "$@"; do
  case "$a" in
    --apply) mode=apply ;;
    --verify) mode=verify ;;
    --rollback) mode=rollback ;;
    --prune) prune=1 ;;
    -*) echo "unknown option $a" >&2; exit 2 ;;
    *) rev=$a ;;
  esac
done

# The first process found using a copy, as "pid (command)"; nothing when none is.
user_of() {
  local d=$1 p l t
  for p in /proc/[0-9]*; do
    for l in "$p/exe" "$p/cwd" "$p/root" "$p"/fd/*; do
      t=$(readlink "$l" 2>/dev/null) || continue
      case "$t" in "$d"|"$d"/*|"$d (deleted)") echo "${p#/proc/} ($(cat "$p/comm" 2>/dev/null))"; return 0 ;; esac
    done
    if grep -qsF " $d/" "$p/maps"; then echo "${p#/proc/} ($(cat "$p/comm" 2>/dev/null))"; return 0; fi
  done
  return 0
}

if [ -n "$prune" ]; then
  [ "$mode" = dry ] || [ "$mode" = apply ] || { echo "--prune goes alone, or with --apply" >&2; exit 2; }
  # Without `current` there is no telling which copy is in use, so nothing is offered for removal.
  [ -L "$ROOT/current" ] && [ -d "$ROOT/current/" ] || { echo "no current deploy at $ROOT: nothing is pruned without one" >&2; exit 1; }
  # By where each link ends up, not by how it is written: a link somebody rewrote as a full path still keeps its copy.
  keep=" $(basename "$(readlink -f "$ROOT/current")") "
  [ ! -L "$ROOT/previous" ] || keep="$keep$(basename "$(readlink -f "$ROOT/previous")") "
  if [ "$mode" = apply ]; then
    [ "$(id -u)" = 0 ] || [ -n "${SAGE_CODE_ROOT:-}" ] || { echo "run with sudo"; exit 1; }
  fi
  [ "$(id -u)" = 0 ] || echo "not root: only $(id -un)'s own processes can be seen, so a copy another user's process runs from looks unused"
  n=0
  for d in "$ROOT"/*; do
    name=${d##*/}
    # Only what a deploy makes: a directory (never a link) named by twelve hex digits, or its unfinished form.
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    [[ "$name" =~ ^[0-9a-f]{12}(\.partial)?$ ]] || continue
    case "$keep" in *" $name "*) continue ;; esac
    by=$(user_of "$(readlink -f "$d")")
    if [ -n "$by" ]; then echo "in use    $name, by pid $by: kept"; keep="$keep$name "; continue; fi
    n=$((n+1))
    size=$(du -sh "$d" | cut -f1)
    if [ "$mode" = apply ]; then
      rm -rf -- "$d"
      echo "removed   $name ($size)"
    else
      echo "would remove  $name ($size)"
    fi
  done
  echo "kept     $keep"
  if [ "$n" = 0 ]; then echo "nothing to prune"; elif [ "$mode" = dry ]; then echo; echo "dry run: nothing changed. Add --apply (as root)."; fi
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
  prev=$(readlink "$ROOT/previous")
  was=$(readlink "$ROOT/current")
  ln -sfn "$prev" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
  ln -sfn "$was" "$ROOT/previous.new" && mv -T "$ROOT/previous.new" "$ROOT/previous"    # a second rollback returns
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
ln -sfn "${sha:0:12}" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
echo "deployed: $ROOT/current -> ${sha:0:12}"
