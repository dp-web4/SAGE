#!/bin/bash
# A read-only copy of the memory server (membot) outside the operator's home (SAGE #834).
#
# An entity's own memory server runs under the entity's account, which cannot read a checkout or a virtual
# environment under the operator's home. It runs from this copy instead: one committed revision of the membot
# checkout plus the environment it runs in, owned by root, readable by all. The server writes nothing here: the
# entity's unit sets MEMBOT_DATA_DIR to a directory in the entity's home.
#
#   sudo bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout>            # dry run
#   sudo bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout> --apply    # deploy HEAD
#   bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout> --verify        # compare with its commit
#   sudo bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout> --rollback
#   sudo bash sage/gateway/systemd/deploy_membot.sh --prune            # lists the copies it would remove
#   sudo bash sage/gateway/systemd/deploy_membot.sh --prune --apply    # removes them
#
# What is copied: every tracked file at that revision, and the checkout's virtual environment (venv/ or .venv/,
# or the one named by --venv) as .venv/. The environment is a build, not part of the commit: --verify covers the
# tracked files only. It is COPIED, not rebuilt, so nothing is downloaded or installed as root; a copy works
# because the environment's interpreter is a link to the machine's own and its packages do not name their path.
# It can be large (several GB when it holds a GPU framework). Nothing untracked besides it is copied.
# A copy is named by its commit alone: deploying the same commit again keeps the copy and its environment as they
# are, and says so. To pick up a changed environment, deploy a new commit or remove that copy first.
# Every deploy leaves a whole copy behind, environment included. --prune removes every copy that neither `current`
# nor `previous` points at, and any unfinished one; those two are always kept, so --rollback still works after it.
# Root for --apply, --rollback and --prune --apply. A trial deploy to another place (SAGE_MEMBOT_ROOT set) may be made without
# root; its files stay the caller's, and it says so.
set -euo pipefail

ROOT=${SAGE_MEMBOT_ROOT:-/opt/sage/membot}
mode=dry
rev=HEAD
repo=
venv=
prune=
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) mode=apply ;;
    --verify) mode=verify ;;
    --rollback) mode=rollback ;;
    --prune) prune=1 ;;
    --repo) repo=$2; shift ;;
    --venv) venv=$2; shift ;;
    -*) echo "unknown option $1" >&2; exit 2 ;;
    *) rev=$1 ;;
  esac
  shift
done

if [ -n "$prune" ]; then
  [ "$mode" = dry ] || [ "$mode" = apply ] || { echo "--prune goes alone, or with --apply" >&2; exit 2; }
  # Without `current` there is no telling which copy is in use, so nothing is offered for removal.
  [ -L "$ROOT/current" ] && [ -d "$ROOT/current/" ] || { echo "no current deploy at $ROOT: nothing is pruned without one" >&2; exit 1; }
  # By where each link ends up, not by how it is written: a link somebody rewrote as a full path still keeps its copy.
  keep=" $(basename "$(readlink -f "$ROOT/current")") "
  [ ! -L "$ROOT/previous" ] || keep="$keep$(basename "$(readlink -f "$ROOT/previous")") "
  if [ "$mode" = apply ]; then
    [ "$(id -u)" = 0 ] || [ -n "${SAGE_MEMBOT_ROOT:-}" ] || { echo "run with sudo"; exit 1; }
  fi
  n=0
  for d in "$ROOT"/*; do
    name=${d##*/}
    # Only what a deploy makes: a directory (never a link) named by twelve hex digits, or its unfinished form.
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    [[ "$name" =~ ^[0-9a-f]{12}(\.partial)?$ ]] || continue
    case "$keep" in *" $name "*) continue ;; esac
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

if [ "$mode" = rollback ]; then
  [ "$(id -u)" = 0 ] || [ -n "${SAGE_MEMBOT_ROOT:-}" ] || { echo "run with sudo"; exit 1; }
  [ -L "$ROOT/previous" ] || { echo "no previous deploy to go back to" >&2; exit 1; }
  [ -L "$ROOT/current" ] || { echo "no current deploy at $ROOT: nothing to go back from" >&2; exit 1; }
  prev=$(readlink "$ROOT/previous")
  was=$(readlink "$ROOT/current")
  ln -sfn "$prev" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
  ln -sfn "$was" "$ROOT/previous.new" && mv -T "$ROOT/previous.new" "$ROOT/previous"
  echo "current -> $prev (previous -> $was)"
  exit 0
fi

[ -n "$repo" ] && [ -e "$repo/.git" ] || { echo "--repo <membot checkout> is required (a git checkout)" >&2; exit 2; }
repo=$(cd "$repo" && pwd)
# Git never runs as root here, for the reason deploy_code.sh gives: the checkout's config is the operator's.
owner=$(stat -c %U "$repo")
if [ "$(id -u)" = 0 ] && [ "$owner" != root ]; then
  g() { runuser -u "$owner" -- git -C "$repo" "$@"; }
else
  g() { git -C "$repo" "$@"; }
fi
# File contents, file modes and link targets of the tracked files; the environment and the stamp are left out.
manifest() { (cd "$1" && { find . -path ./.venv -prune -o -type f ! -name .deployed-rev -print0 | sort -z | xargs -0 sha256sum; find . -path ./.venv -prune -o \( -type f -o -type l \) ! -name .deployed-rev -printf '%p %m %l\n' | sort; } | sha256sum | cut -d' ' -f1); }

if [ "$mode" = verify ]; then
  [ -L "$ROOT/current" ] && [ -f "$ROOT/current/.deployed-rev" ] || { echo "no deploy at $ROOT to check" >&2; exit 1; }
  cur=$(readlink -f "$ROOT/current")
  sha=$(cat "$cur/.deployed-rev")
  # Whoever owns or can write a file can change it later, whatever its bytes are today. This covers the
  # environment too, which the comparison with the commit does not.
  loose=$(find "$cur" ! -type l -perm /022 -print -quit)
  [ -z "$loose" ] || { echo "DIFFERS: $loose can be written by others than its owner" >&2; exit 1; }
  if [ -z "${SAGE_MEMBOT_ROOT:-}" ]; then
    notroot=$(find "$cur" ! -user 0 -print -quit)
    [ -z "$notroot" ] || { echo "DIFFERS: $notroot is not owned by root" >&2; exit 1; }
  fi
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  g archive "$sha" | tar -x -C "$tmp"
  chmod -R u=rwX,go=rX "$tmp"
  if [ "$(manifest "$tmp")" = "$(manifest "$cur")" ]; then
    echo "ok: $cur is commit $sha, file for file (its .venv is a build: its content is not checked, only who owns it and who can write it)"; exit 0
  fi
  echo "DIFFERS: $cur is not commit $sha" >&2
  diff -rq -x .venv -x .deployed-rev "$tmp" "$cur" | head -20 >&2 || true
  exit 1
fi

if [ -n "$venv" ] && [ ! -x "$venv/bin/python" ]; then
  echo "--venv $venv is not a virtual environment (no executable bin/python in it)" >&2; exit 2
fi
if [ -z "$venv" ]; then
  for v in "$repo/.venv" "$repo/venv"; do [ -x "$v/bin/python" ] && venv=$v && break; done
fi
sha=$(g rev-parse --verify "$rev^{commit}")
dest="$ROOT/${sha:0:12}"
echo "revision  $sha ($(g log -1 --format=%s "$sha" | cut -c1-70))"
echo "to        $dest, then $ROOT/current -> ${sha:0:12}"
echo "files     $(g ls-tree -r --name-only "$sha" | wc -l) tracked"
if [ -n "$venv" ] && [ -x "$venv/bin/python" ]; then
  echo "env       $venv -> $dest/.venv ($(du -sh "$venv" | cut -f1); a build, not part of the commit)"
  [ -L "$venv/bin/python" ] || [ -L "$venv/bin/python3" ] || echo "          WARNING: its interpreter is not a link to the machine's own; a copy may not run"
  # A link is not enough: an interpreter that lives in somebody's home (pyenv, uv) cannot be read by an entity.
  interp=$(readlink -f "$venv/bin/python")
  case "$interp" in
    /home/*|/root/*|"$repo"/*) echo "          WARNING: its interpreter is $interp, inside a home or the checkout; an entity's account may not be able to read it" ;;
  esac
  # An editable install leaves a path file naming the checkout, which the copy would still point at.
  if grep -l -s -F "$repo" "$venv"/lib/*/site-packages/*.pth >/dev/null 2>&1; then
    echo "          WARNING: a path file in the environment names $repo (an editable install); the copy would still import from there"
  fi
else
  echo "env       none found (looked for .venv and venv in the checkout; name one with --venv): the unit cannot start from this deploy"
fi
if [ "$mode" = dry ]; then echo; echo "dry run: nothing changed. Add --apply (as root)."; exit 0; fi

if [ "$(id -u)" != 0 ]; then
  [ -n "${SAGE_MEMBOT_ROOT:-}" ] || { echo "run with sudo: the deploy is root's, so no entity can change the code it runs"; exit 1; }
  echo "not root: a trial deploy under $ROOT, owned by $(id -un). Not a deploy an entity should run from."
fi
# A copy without an environment cannot start the server, so current is never pointed at one.
if [ -z "$venv" ]; then
  echo "refused: no environment to copy, and the unit cannot start without one. Name one with --venv." >&2; exit 1
fi
if [ -d "$dest" ] && [ ! -x "$dest/.venv/bin/python" ]; then
  echo "refused: $dest is already there without an environment. Remove it, then deploy again." >&2; exit 1
fi
if [ ! -d "$dest" ]; then
  rm -rf "$dest.partial"
  mkdir -p "$dest.partial"
  g archive "$sha" | tar -x -C "$dest.partial"
  echo "$sha" > "$dest.partial/.deployed-rev"
  cp -a "$venv" "$dest.partial/.venv"
  [ "$(id -u)" != 0 ] || chown -R -h 0:0 "$dest.partial"
  chmod -R u=rwX,go=rX "$dest.partial"
  mv -T "$dest.partial" "$dest"
else
  echo "already there: $dest is kept as it is. Its environment is NOT copied again, even if the checkout's has changed since."
fi
if [ -L "$ROOT/current" ] && [ "$(readlink "$ROOT/current")" != "${sha:0:12}" ]; then
  ln -sfn "$(readlink "$ROOT/current")" "$ROOT/previous"
fi
ln -sfn "${sha:0:12}" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
echo "deployed: $ROOT/current -> ${sha:0:12}"
