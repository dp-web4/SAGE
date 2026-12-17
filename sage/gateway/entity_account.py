#!/usr/bin/env python3
"""An OS account for an entity, made for its LCT (SAGE #834, S2).

The LCT is the identity; the account name is a local handle for it. This file resolves the name, picks the uid,
and, run as root by the operator, creates or disables the account. It imports only the standard library, so root
runs it with the system python and no venv.

    sudo python3 sage/gateway/entity_account.py --instance <dir> --alias sage-01            # dry run: prints the plan
    sudo python3 sage/gateway/entity_account.py --instance <dir> --alias sage-01 --apply
    sudo python3 sage/gateway/entity_account.py --instance <dir> --undo --apply             # disable; the uid stays retired

What it writes: one passwd entry (nologin, locked, no supplementary groups), the home at 0750, and one row in the
machine's entity registry (REGISTRY: lct, name, uid, state). With --hestia-home and --member, the uid is also put in
hestia's caller map, so a socket caller of that uid may connect only as that member.

Three things here differ from the plan's first wording, because the machine refused it:
  - The passwd comment field cannot hold ':' (it is the field separator), and an LCT has several. The account
    carries `lct=<sha256 of the LCT string>` there; the registry maps that digest back to the LCT.
  - An LCT id is not hex on every machine (a being's here is a URI). The conflict suffix is therefore a prefix of
    that same digest, which is hex and unique whatever the id looks like.
  - Undo never deletes the passwd entry. A uid that still has an entry cannot be handed to a new account, so an
    old file can never come to belong to a new entity. Undo locks and expires the account and marks it retired.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

REGISTRY = Path("/etc/sage/entities.json")
NAME_MAX = 24
SUFFIX_MIN = 4
UID_RANGE = (3000, 3999)          # a machine's own choice; kept in its registry once written
NOLOGIN = "/usr/sbin/nologin"
_NAME = re.compile(r"^[a-z][a-z0-9-]*$")
_GECOS = re.compile(r"\blct=([0-9a-f]{64})\b")


def lct_digest(lct: str) -> str:
    """The hex an account carries for an LCT: sha256 of the LCT string, exactly as written."""
    if not lct or not lct.strip():
        raise ValueError("no LCT given: the account is made for an LCT, never the other way")
    return hashlib.sha256(lct.strip().encode("utf-8")).hexdigest()


def instance_lct(instance_dir) -> str:
    """The LCT an instance's own record names: identity.json's, else instance.json's lct_id."""
    d = Path(instance_dir)
    for name, keys in (("identity.json", ("identity", "lct")), ("instance.json", ("lct_id",))):
        try:
            v = json.loads((d / name).read_text())
            for k in keys:
                v = v[k]
            if isinstance(v, str) and v.strip():
                return v.strip()
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return ""


def normalize(alias: str) -> str:
    """An alias as an account name: lowercase [a-z][a-z0-9-]*, at most NAME_MAX. Empty if nothing usable is left."""
    s = re.sub(r"[^a-z0-9-]+", "-", (alias or "").strip().lower())
    s = re.sub(r"-{2,}", "-", s).strip("-")
    s = re.sub(r"^[0-9-]+", "", s)
    return s[:NAME_MAX].rstrip("-")


def resolve_name(alias: str, digest: str, taken: Iterable[str], entities: List[dict], prefix: str = "") -> str:
    """The account name for `digest`, given the names this machine already uses.

    `taken` is every name that cannot be given out (accounts, groups, the hostname). `entities` is the registry,
    live and retired. An entity already in the registry keeps the name it has: nobody is renamed, and a second run
    is the same answer. A free alias is used as it is. Otherwise the alias gets '-' plus the shortest prefix of the
    digest, at least SUFFIX_MIN digits, that no other entity's digest shares; the alias is cut first so the whole
    name fits. `prefix` is the machine's convention (a kind prefix, or macOS's '_') and sits outside the cut.
    """
    for e in entities:
        if e.get("digest") == digest:
            return e["name"]
    base = normalize(alias)
    if not base:
        raise ValueError(f"alias {alias!r} leaves no usable account name (lowercase letters, digits, '-')")
    used = set(taken) | {e["name"] for e in entities}
    room = NAME_MAX - len(prefix)
    name = prefix + base[:room].rstrip("-")
    if name not in used:
        return name
    others = [e["digest"] for e in entities if e.get("digest")]
    for n in range(SUFFIX_MIN, len(digest) + 1):
        sfx = digest[:n]
        if any(o.startswith(sfx) for o in others):
            continue
        name = prefix + base[:room - n - 1].rstrip("-") + "-" + sfx
        if name not in used:
            return name
    raise ValueError(f"no free name for {alias!r}")     # a sha256 collision; not reachable in practice


def next_uid(entities: List[dict], passwd_uids: Iterable[int], uid_range: Tuple[int, int],
             group_gids: Iterable[int] = ()) -> int:
    """The lowest uid in the range that no account has, no entity, live or retired, ever had, and no group uses
    as its gid. The account's own group takes the same number (useradd is told so), and useradd would pick
    another gid if that one were taken (legion on #876)."""
    spent = set(passwd_uids) | set(group_gids) | {int(e["uid"]) for e in entities if "uid" in e}
    for u in range(uid_range[0], uid_range[1] + 1):
        if u not in spent:
            return u
    raise ValueError(f"the uid range {uid_range[0]}-{uid_range[1]} is used up")


def gecos(digest: str) -> str:
    return f"lct={digest}"


def gecos_digest(comment: str) -> str:
    m = _GECOS.search(comment or "")
    return m.group(1) if m else ""


def find_account(lct: str, passwd=None):
    """The passwd entry made for this LCT, or None. Looked up by the digest in the comment field, never by name."""
    if not lct:
        return None
    try:
        import pwd
    except ImportError:
        return None
    want = lct_digest(lct)
    for p in (passwd if passwd is not None else pwd.getpwall()):
        if gecos_digest(p.pw_gecos) == want:
            return p
    return None


def can_reach(path: str, uid: int, gids: Iterable[int], want: int = os.R_OK, below: str = "") -> Tuple[bool, str]:
    """Whether (uid, gids) can open `path` with `want`, from each ancestor's mode bits. (ok, the component that refuses).

    Computed, not tried: the account may not exist yet, and os.access would answer for whoever runs this, who
    usually reaches more. Where the mode bits refuse, a named-user ACL entry for the uid is read (acl_bits), since
    a grant outside an entity's home is written as one. `below` names a directory whose own ancestors are taken
    as reachable; the check starts with what is inside it.

    Links are followed one hop at a time: when a part of `path` is a link, the path it names is walked as well,
    and so on to the end of the chain, since the account has to cross the ancestors of every hop (an interpreter
    linked into somebody's home is not reachable however open the link's own directory is, and neither is one
    whose chain passes through a closed directory on the way to an open one). `below` covers a hop only when the
    hop lies inside it.
    """
    gids = set(gids)
    ok, why = _walk(path, uid, gids, want, below)
    if not ok:
        return ok, why
    hop = os.path.abspath(path)
    # `below` as written and as it resolves: a hop that leaves the first by a link in `below`'s own ancestry is
    # still inside the second.
    belows = [b for b in dict.fromkeys([below, os.path.realpath(below)] if below else [])]
    for _ in range(40):                                  # the kernel gives up on a chain at about this length
        hop = _next_hop(hop)
        if hop is None:
            return True, ""
        covered = next((b for b in belows if Path(b) in Path(hop).parents), "")
        ok, why = _walk(hop, uid, gids, want, covered)
        if not ok:
            return False, f"{why}, where {path} leads"
    return False, f"{path} (too many links)"


def _next_hop(path: str):
    """`path` with its first link replaced by what that link names, or None when no part of it is a link."""
    parts = Path(path).parts
    for i in range(1, len(parts) + 1):
        head = os.path.join(*parts[:i])
        if os.path.islink(head):
            target = os.path.normpath(os.path.join(os.path.dirname(head), os.readlink(head)))
            return os.path.join(target, *parts[i:])
    return None


def _walk(path: str, uid: int, gids: set, want: int, below: str) -> Tuple[bool, str]:
    p = Path(path)
    chain = [c for c in list(reversed(p.parents)) + [p] if not below or Path(below) in c.parents]
    for i, part in enumerate(chain):
        try:
            st = os.stat(part)
        except OSError as e:
            return False, f"{part} ({e.strerror or e})"
        need = want if i == len(chain) - 1 else os.X_OK
        if stat.S_ISDIR(st.st_mode) and i == len(chain) - 1:
            need |= os.X_OK
        if uid == 0:
            continue
        bits = (st.st_mode >> 6) & 7 if st.st_uid == uid else (st.st_mode >> 3) & 7 if st.st_gid in gids else st.st_mode & 7
        if bits & need != need and st.st_uid != uid:
            bits = acl_bits(str(part), uid)
        if bits & need != need:
            return False, f"{part} (mode {stat.S_IMODE(st.st_mode):04o}, owner uid {st.st_uid})"
    return True, ""


def acl_bits(path: str, uid: int, getfacl=None) -> int:
    """The effective rwx bits a named-user ACL entry gives `uid` on `path`: the entry cut by the mask. 0 when there
    is no such entry, no ACL, or no getfacl on this machine (then a path granted only by ACL reads as refused)."""
    try:
        text = getfacl(path) if getfacl else subprocess.run(
            ["getfacl", "--absolute-names", "--numeric", "--omit-header", path],
            capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    entry = mask = None
    for line in text.splitlines():
        f = line.split("#")[0].strip().split(":")
        if len(f) != 3:
            continue
        if f[0] == "user" and f[1] == str(uid):
            entry = f[2]
        elif f[0] == "mask":
            mask = f[2]
    if entry is None:
        return 0
    val = lambda r: sum(b for ch, b in zip(r, (4, 2, 1)) if ch != "-")
    return val(entry) & (val(mask) if mask is not None else 7)


def load_registry(path: Path = REGISTRY) -> dict:
    try:
        reg = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return {"uid_range": list(UID_RANGE), "entities": []}
    if not isinstance(reg, dict) or not isinstance(reg.get("entities"), list):
        raise ValueError(f"{path} is not an entity registry; refusing to write over it")
    reg.setdefault("uid_range", list(UID_RANGE))
    return reg


def _write_json(path: Path, obj: dict, mode: int = 0o644, owner: Optional[Tuple[int, int]] = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
            f.write("\n")
        os.chmod(tmp, mode)
        if owner is not None:
            os.chown(tmp, *owner)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def plan(lct: str, alias: str, registry: dict, passwd, group_names: Iterable[str], hostname: str,
         prefix: str = "", reach: Iterable[str] = (), group_gids: Iterable[int] = ()) -> dict:
    """What creating the account for `lct` would do on this machine. Reads only; changes nothing."""
    digest = lct_digest(lct)
    ents = registry["entities"]
    known = next((e for e in ents if e.get("digest") == digest), None)
    by_gecos = next((p for p in passwd if gecos_digest(p.pw_gecos) == digest), None)
    if known is None and by_gecos is not None:      # an account for this LCT that the registry lost
        known = {"digest": digest, "lct": lct, "name": by_gecos.pw_name, "uid": by_gecos.pw_uid, "state": "live"}
        ents = ents + [known]
    taken = {p.pw_name for p in passwd} | set(group_names) | {hostname}
    if known:
        taken.discard(known["name"])
    name = resolve_name(alias, digest, taken, ents, prefix=prefix)
    uid = int(known["uid"]) if known else next_uid(ents, [p.pw_uid for p in passwd], tuple(registry["uid_range"]),
                                                   group_gids)
    exists = next((p for p in passwd if p.pw_name == name), None)
    if exists is not None and gecos_digest(exists.pw_gecos) != digest:
        raise ValueError(f"an account named {name} exists and is not this LCT's; nothing changed")
    out = {"lct": lct, "digest": digest, "alias": alias, "name": name, "uid": uid, "home": f"/home/{name}",
           "shell": NOLOGIN, "gecos": gecos(digest), "exists": exists is not None,
           "state": (known or {}).get("state", "new"), "renamed": bool(normalize(alias)) and name != prefix + normalize(alias),
           "reach": []}
    for path in reach:
        ok, why = can_reach(path, uid, {uid})
        out["reach"].append({"path": path, "ok": ok, "refused_at": why})
    return out


def describe(p: dict) -> str:
    lines = [f"LCT      {p['lct']}",
             f"digest   {p['digest']}",
             f"account  {p['name']}" + (f"   (alias {p['alias']!r} was taken or reserved; suffix is the digest's prefix)" if p["renamed"] else ""),
             f"uid/gid  {p['uid']}   (its own group, no others)",
             f"home     {p['home']}   0750",
             f"shell    {p['shell']}   password locked; no sudo rule is written",
             f"comment  {p['gecos']}",
             f"state    {'exists already: nothing to create' if p['exists'] else 'would be created'}"
             + (" (retired: --apply re-enables it)" if p["state"] == "retired" else "")]
    for r in p["reach"]:
        lines.append(f"reach    {r['path']}: " + ("readable by the new uid" if r["ok"] else f"NOT readable by the new uid, refused at {r['refused_at']}"))
    return "\n".join(lines)


def _run(argv: List[str]) -> None:
    subprocess.run(argv, check=True)


def _hestia_map(hestia_home: Path, uid: int, member: Optional[str]) -> None:
    """Put (or with member None, remove) one uid in hestia's caller map, keeping the file's owner."""
    path = Path(hestia_home) / "caller-uids.json"
    try:
        cur = json.loads(path.read_text())
    except FileNotFoundError:
        cur = {}
    if not isinstance(cur, dict) or not isinstance(cur.setdefault("uids", {}), dict):
        raise ValueError(f"{path} is not a caller map; refusing to write over it")
    if member is None:
        cur["uids"].pop(str(uid), None)
    else:
        cur["uids"][str(uid)] = member
    st = os.stat(hestia_home)
    _write_json(path, cur, 0o644, (st.st_uid, st.st_gid))


def apply(p: dict, registry: dict, registry_path: Path = REGISTRY, run: Callable[[List[str]], None] = _run,
          reader: str = "", hestia_home: str = "", member: str = "", now: Optional[float] = None) -> List[str]:
    """Create (or re-enable) the account the plan names, then record it. Returns what was done, one line each."""
    did = []
    if not p["exists"]:
        run(["groupadd", "--gid", str(p["uid"]), p["name"]])            # its group has its number, ensured
        run(["useradd", "--uid", str(p["uid"]), "--gid", str(p["uid"]), "--home-dir", p["home"], "--create-home",
             "--shell", p["shell"], "--comment", p["gecos"], p["name"]])
        did.append(f"created account {p['name']} (uid and gid {p['uid']})")
    else:
        # Always, not only when the registry says retired: a registry lost and rebuilt from the comment field
        # calls the account live while it is still expired from an undo (legion on #876). Clearing is idempotent.
        run(["usermod", "--expiredate", "", p["name"]])
        if p["state"] == "retired":
            did.append(f"re-enabled account {p['name']}")
    run(["passwd", "--lock", "--quiet", p["name"]])
    run(["chmod", "0750", p["home"]])
    if reader:
        run(["usermod", "--append", "--groups", p["name"], reader])
        did.append(f"{reader} joined group {p['name']}: read on the home, and write where the entity's own units "
                   f"open a place to its group (its wake door, its seat runner's socket). A process of {reader}'s "
                   f"has the group only once started after this, so a running user manager needs a restart")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    row = {"lct": p["lct"], "digest": p["digest"], "name": p["name"], "uid": p["uid"], "state": "live", "created": stamp}
    ents = [e for e in registry["entities"] if e.get("digest") != p["digest"]]
    old = next((e for e in registry["entities"] if e.get("digest") == p["digest"]), None)
    if old:
        row["created"] = old.get("created", stamp)
    if member:
        row["member"] = member
    registry["entities"] = ents + [row]
    _write_json(registry_path, registry)
    did.append(f"recorded in {registry_path}")
    if hestia_home and member:
        _hestia_map(Path(hestia_home), p["uid"], member)
        did.append(f"hestia caller map: uid {p['uid']} is {member}")
    return did


def undo(lct: str, registry: dict, registry_path: Path = REGISTRY, run: Callable[[List[str]], None] = _run,
         hestia_home: str = "", now: Optional[float] = None, dry: bool = False) -> List[str]:
    """Disable the account for `lct`. Its passwd entry, home and uid stay: the uid is retired, never reused."""
    digest = lct_digest(lct)
    row = next((e for e in registry["entities"] if e.get("digest") == digest), None)
    if row is None:
        return [f"no account is recorded for {lct}: nothing to undo"]
    steps = [f"lock and expire account {row['name']} (uid {row['uid']}); its entry, home and uid stay",
             f"mark it retired in {registry_path}"] + ([f"remove uid {row['uid']} from hestia's caller map"] if hestia_home else [])
    if dry:
        return ["would " + s for s in steps]
    run(["usermod", "--lock", "--expiredate", "1", row["name"]])
    row["state"] = "retired"
    row["retired"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    _write_json(registry_path, registry)
    if hestia_home:
        _hestia_map(Path(hestia_home), int(row["uid"]), None)
    return steps


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Create or disable an entity's OS account, for its LCT (SAGE #834 S2).")
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--lct", help="the entity's LCT, exactly as recorded")
    who.add_argument("--instance", help="a SAGE instance directory; its own record names the LCT")
    ap.add_argument("--alias", default="", help="the name the entity goes by (required to create)")
    ap.add_argument("--prefix", default="", help="this machine's convention prefix for the entity's kind, if any")
    ap.add_argument("--reader", default="", help="an account to add to the entity's group: read on its home, and write where its own "
                                                  "units open a place to the group (wake door, seat runner)")
    ap.add_argument("--hestia-home", default="", help="hestia's home; the uid is added to its caller map")
    ap.add_argument("--member", default="", help="the entity's hestia member id, for the caller map")
    ap.add_argument("--reach", action="append", default=[], help="a path the new uid must be able to read (repeatable)")
    ap.add_argument("--registry", default=str(REGISTRY))
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--apply", action="store_true", help="make the change; without it, only the plan is printed")
    a = ap.parse_args(argv)
    import grp
    import pwd
    import socket
    lct = a.lct or instance_lct(a.instance)
    if not lct:
        print(f"no LCT found in {a.instance}", file=sys.stderr)
        return 2
    if a.hestia_home and not a.member and not a.undo:
        print("--hestia-home needs --member: the map is uid to member id", file=sys.stderr)
        return 2
    reg_path = Path(a.registry)
    try:
        reg = load_registry(reg_path)
        if a.undo:
            if a.apply and os.geteuid() != 0:
                print("run with sudo: disabling an account is root's act", file=sys.stderr)
                return 1
            print("\n".join(undo(lct, reg, reg_path, hestia_home=a.hestia_home, dry=not a.apply)))
            return 0
        if not a.alias:
            print("--alias is required to create: the name the entity goes by", file=sys.stderr)
            return 2
        p = plan(lct, a.alias, reg, pwd.getpwall(), [g.gr_name for g in grp.getgrall()], socket.gethostname(),
                 prefix=a.prefix, reach=a.reach, group_gids=[g.gr_gid for g in grp.getgrall()])
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(describe(p))
    if not a.apply:
        print("\ndry run: nothing changed. Add --apply (as root) to do this.")
        return 0
    if os.geteuid() != 0:
        print("run with sudo: creating an account is root's act", file=sys.stderr)
        return 1
    for line in apply(p, reg, reg_path, reader=a.reader, hestia_home=a.hestia_home, member=a.member):
        print("done: " + line)
    print(subprocess.run(["getent", "passwd", p["name"]], capture_output=True, text=True).stdout.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
