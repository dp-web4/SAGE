#!/usr/bin/env python3
"""backup_being.sh against a FAKE drive: a temp dir behind a `findmnt` shim, and fake instance, cartridge and
HESTIA_HOME dirs. It never touches the real drive or ~/.hestia.

The 2026-10-31 measurement this pins: the drive filled at 2026-10-25T01:07Z, ~52 runs died mid-copy, and each left a
partial snapshot (no manifest.json). Rows:
  1. 3 complete snapshots, 5 newer partials, KEEP=3: the run removes the partials, links against the newest COMPLETE
     snapshot, and prune keeps complete snapshots (the old script kept the partials and deleted the good ones).
  2. the regression gate reads the newest complete snapshot: a shrunk count past 5 partials is SUSPECT (exit 3).
  3. a run whose own files (instance) fail dies and leaves no partial directory behind.
  4. a hestia file that does not fit (10:07Z: witness.db, 656 MB free): the snapshot is kept with the being's
     files, the manifest names what is missing, nothing is pruned, it is verified (PARTIAL), exit 4.
  5. the same, but the being's cartridge is missing: verify says NOT SOUND and the run fails (exit 2).
  6-8. 2026-12-01, the enclosure dropped off USB and came back unmounted: a present drive is mounted by one
     udisksctl call and backed up; a mount that fails fails the run with udisksctl's own words; an absent drive
     is never mounted at.
Run: python3 scripts/backup_being_test.py [script]   (default: the script beside this file)"""
import json
import os

import numpy as np
import pathlib
import subprocess
import sys
import tempfile

SCRIPT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).with_name("backup_being.sh"))
UUID = "00000000-test-test-test-000000000000"
bad = []


def check(name, cond, detail=""):
    print(f"{'ok  ' if cond else 'FAIL'} {name}{'' if cond else ' — ' + detail}")
    if not cond:
        bad.append(name)


def world(tmp, partials=5, prev_beats=3, rsync_fails_on=None, cartridge=True, unmounted=None):
    t = pathlib.Path(tmp)
    mount = t / "drive"
    snaps = mount / "home/dp/being-backups/legion-being/snapshots"
    snaps.mkdir(parents=True)
    for i, stamp in enumerate(["20261024T160700Z", "20261024T190700Z", "20261024T220700Z"]):
        d = snaps / stamp
        (d / "instance").mkdir(parents=True)
        (d / "instance/heartbeats.jsonl").write_text("{}\n" * prev_beats)
        (d / "manifest.json").write_text(json.dumps({"counts": {"memories": 0, "beats": prev_beats, "turns": 0,
                                                                  "journal_bytes": 0}}))
    for i in range(partials):
        (snaps / f"20261025T{i:02d}0700Z" / "instance").mkdir(parents=True)   # no manifest: died mid-copy
    inst = t / "instance"
    (inst / "conversations").mkdir(parents=True)
    (inst / "heartbeats.jsonl").write_text("{}\n" * 3)
    for rel in ("entrustment.md", "journal.md", "todo.md", "long_term_memory_recovered.jsonl"):
        (inst / rel).write_text("x\n")
    (inst / "conversations" / "dp.jsonl").write_text("{}\n")
    (t / "cart").mkdir()
    if cartridge:   # a cartridge verify can LOAD, with the count its manifest claims
        np.savez(t / "cart" / "legion-being.cart.npz",
                 passages=np.array(["a memory long enough to be a memory and not a stub"] * 2, dtype=object),
                 embeddings=np.ones((2, 8), dtype=np.float32))
        (t / "cart" / "legion-being.cart_manifest.json").write_text(json.dumps({"count": 2}))
    hh = t / "hestia"
    hh.mkdir()
    (hh / "witness.db").write_text("chain\n")
    (hh / "vault.enc").write_bytes(b"v" * 64)
    bin_ = t / "bin"
    bin_.mkdir()
    (bin_ / "findmnt").write_text(f"#!/bin/sh\necho {mount}\n")
    (bin_ / "findmnt").chmod(0o755)
    extra = {}
    if unmounted:   # "present": the device is there; "stuck": and the mount fails; "absent": no device
        (bin_ / "findmnt").write_text(f"#!/bin/sh\n[ -e {t}/mounted ] && echo {mount}\nexit 0\n")
        (bin_ / "udisksctl").write_text(
            f"#!/bin/sh\necho \"$@\" >> {t}/udisks.calls\n"
            + ("echo 'Error mounting: not authorized' >&2; exit 1\n" if unmounted == "stuck"
               else f"touch {t}/mounted\necho Mounted at {mount}\n"))
        (bin_ / "udisksctl").chmod(0o755)
        if unmounted != "absent":
            (t / "dev").write_text("")
        extra = {"BEING_BACKUP_DEV": str(t / "dev")}
    if rsync_fails_on:
        real = subprocess.check_output(["which", "rsync"], text=True).strip()
        (bin_ / "rsync").write_text(
            "#!/bin/sh\nfor a in \"$@\"; do case \"$a\" in *" + rsync_fails_on + "*) "
            "echo 'No space left on device (28)' >&2; exit 11;; esac; done\nexec " + real + " \"$@\"\n")
        (bin_ / "rsync").chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", BEING_BACKUP_UUID=UUID, BEING_BACKUP_KEEP="3",
               SAGE_INSTANCE=str(inst), MEMBOT_CARTRIDGES=str(t / "cart"), HESTIA_HOME=str(hh),
               BEING_WORKTREE=str(t / "no-worktree"), BEING_BACKUP_PYTHON=sys.executable, **extra)
    return snaps, env


def run(env):
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=120)


def listing(snaps):
    return sorted((d.name, (d / "manifest.json").is_file()) for d in snaps.iterdir() if d.is_dir())


with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp)
    r = run(env)
    after = listing(snaps)
    complete = [n for n, m in after if m]
    check("row 1: the run succeeds", r.returncode == 0, f"rc={r.returncode}\n{r.stdout[-900:]}{r.stderr[-400:]}")
    check("row 1: no partial survives", all(m for _, m in after), str(after))
    check("row 1: links against the newest COMPLETE snapshot", "previous=20261024T220700Z" in r.stdout,
          r.stdout[:400])
    check("row 1: prune keeps KEEP complete snapshots, the two newest good ones among them",
          len(complete) == 3 and "20261024T190700Z" in complete and "20261024T220700Z" in complete, str(complete))

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, prev_beats=10)          # live has 3 beats, the newest complete snapshot 10
    r = run(env)
    check("row 2: a shrink past 5 partials is SUSPECT (exit 3)", r.returncode == 3 and "SUSPECT" in r.stdout,
          f"rc={r.returncode}\n{r.stdout[-600:]}")
    check("row 2: a suspect run prunes no complete snapshot",
          sum(1 for _, m in listing(snaps) if m) == 4, str(listing(snaps)))

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, partials=0, rsync_fails_on="instance")
    r = run(env)
    check("row 3: a run whose OWN files fail exits non-zero", r.returncode not in (0, 4), f"rc={r.returncode}")
    check("row 3: and leaves no partial directory", all(m for _, m in listing(snaps)), str(listing(snaps)))

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, partials=0, rsync_fails_on="witness.db")
    r = run(env)
    after = listing(snaps)
    newest = snaps / max(n for n, _ in after)
    man = json.loads((newest / "manifest.json").read_text()) if (newest / "manifest.json").is_file() else {}
    check("row 4: a hestia file that does not fit keeps the snapshot (exit 4)", r.returncode == 4,
          f"rc={r.returncode}\n{r.stdout[-700:]}")
    check("row 4: the manifest names what is missing", man.get("missing") == ["hestia/witness.db"], str(man.get("missing")))
    check("row 4: the being's own files are in THIS run's snapshot",
          newest.name > "20261025" and (newest / "instance/heartbeats.jsonl").is_file(), newest.name)
    check("row 4: and verified as PARTIAL", "PARTIAL" in r.stdout, r.stdout[-400:])
    check("row 4: nothing is pruned (older snapshots hold the only copies)",
          sum(1 for _, m in after if m) == 4 and "prune " not in r.stdout, str(after))

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, partials=0, rsync_fails_on="witness.db", cartridge=False)
    r = run(env)
    check("row 5: a kept incomplete snapshot that does not verify fails the run (exit 2)",
          r.returncode == 2 and "did not verify" in r.stdout, f"rc={r.returncode}\n{r.stdout[-500:]}")

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, partials=0, unmounted="present")
    r = run(env)
    calls = (pathlib.Path(tmp) / "udisks.calls").read_text() if (pathlib.Path(tmp) / "udisks.calls").is_file() else ""
    check("row 6: a present, unmounted drive is mounted and the run succeeds", r.returncode == 0,
          f"rc={r.returncode}\n{r.stdout[-700:]}{r.stderr[-300:]}")
    check("row 6: by one udisksctl mount of the device", calls.strip() == f"mount -b {tmp}/dev", calls)
    check("row 6: and this run's snapshot is complete", any(n > "20261025" and m for n, m in listing(snaps)),
          str(listing(snaps)))

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, partials=0, unmounted="stuck")
    r = run(env)
    check("row 7: a mount that fails fails the run and says why",
          r.returncode == 1 and "could not be mounted" in r.stdout and "not authorized" in r.stdout,
          f"rc={r.returncode}\n{r.stdout[-500:]}")
    check("row 7: and writes nothing", sum(1 for _ in listing(snaps)) == 3, str(listing(snaps)))

with tempfile.TemporaryDirectory() as tmp:
    snaps, env = world(tmp, partials=0, unmounted="absent")
    r = run(env)
    check("row 8: an absent drive is not mounted at, and the run fails as before",
          r.returncode == 1 and "is not mounted" in r.stdout and not (pathlib.Path(tmp) / "udisks.calls").exists(),
          f"rc={r.returncode}\n{r.stdout[-500:]}")

print("FAIL:", bad) if bad else print("PASS - partials are never snapshots")
sys.exit(1 if bad else 0)
