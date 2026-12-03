# An OS account for an entity (#834, S2)

Each agentic entity on a machine (a being, a seat, a guest instance, a hub role) can have an unprivileged account
of its own. The entity's LCT is its identity. The account name is a local handle for that LCT, and each machine
chooses its own names.

This slice only makes the account. Nothing runs as it yet: the being's beats and runs move to it in S4.

## What the script does

`setup_entity_user.sh` runs `sage/gateway/entity_account.py` with the system python.

- **Name.** The alias the entity goes by, lowercased to `[a-z][a-z0-9-]*`, at most 24 characters. If that name is
  an account, a group, the hostname, or another entity's (live or retired), the name gets `-` plus the shortest
  prefix of the LCT's digest that no other entity shares, at least 4 digits. An entity already on the machine is
  never renamed.
- **The LCT on the account.** The comment field holds `lct=<sha256 of the LCT string>`. It cannot hold the LCT
  itself, because `:` separates passwd fields. The registry maps the digest back to the LCT.
- **uid.** The lowest in the machine's range (default 3000–3999, kept in the registry) that no account has and no
  entity ever had.
- **Account.** Its own group and no others, shell `nologin`, password locked, home `/home/<name>` at `0750`. No
  sudo rule is written, and linger is not enabled.
- **Registry.** `/etc/sage/entities.json`, root-owned and world-readable: LCT, digest, name, uid, state.
- **hestia's caller map** (optional, `--hestia-home` with `--member`): the uid is added to
  `<hestia home>/caller-uids.json`, so a unix-socket caller of that uid can connect only as that member.
  **hestia must not run as a sandboxed `systemd --user` unit** for this to work (hestia #1784). A user manager can
  only apply `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=` or `ReadWritePaths=` inside a user namespace where
  only the owner's uid is mapped, so every other account reaches the socket as uid 65534 and is refused
  `hestia.caller.unmapped`, map or no map. Run it as a system unit with `User=<operator>` (the same sandbox works
  there), as Sprout does since 2026-12-03. The beat reads the daemon's log and unit from whichever manager has it.
- **What the group grants.** Beyond read on the home, the entity's own units open two places to its group: the
  wake door and the seat runner's socket. So the reader is also the account that can wake the being and hand
  it approved runs. A process has a new group only if it started after the change: a long-running user manager
  (where the presence feeder lives) needs a restart before its knocks are accepted.
- **A reader** (optional, `--reader <account>`): that account joins the entity's group, which gives it read on the
  home. The entity never joins anyone else's group.

## Use (operator, from the SAGE checkout root)

Dry run. It prints the name, uid, home and whether the new uid could read the paths given with `--reach`, and
changes nothing:

    sudo bash sage/gateway/systemd/setup_entity_user.sh --instance sage/instances/<being> --alias <name> --reach "$PWD/sage/gateway/heartbeat.py"

Create:

    sudo bash sage/gateway/systemd/setup_entity_user.sh --instance sage/instances/<being> --alias <name> --apply

## Check

    getent passwd <name>          # the comment field shows lct=<digest>; the shell is nologin
    id <name>                     # one group, its own
    sudo -l -U <name>             # not allowed to run sudo

## Undo

    sudo bash sage/gateway/systemd/setup_entity_user.sh --instance sage/instances/<being> --undo --apply

Undo locks and expires the account and marks it retired. It does not delete the passwd entry, the home or the
uid. A uid that still has an entry cannot be given to a new account, so an old file can never come to belong to a
new entity. Running the create line again re-enables the same account.

## What the being is told

Before the account exists, the beat and the run note say it is planned. Once the passwd entry carries the being's
LCT digest, both say instead that the account exists, its name, uid and home, and which account the beat is
running as at that moment. The account is found by the digest, never by a name written in the code.

# Running as the account (#834, S4 groundwork)

These pieces are in place ahead of the cutover. None of them moves the being or starts anything.

## The code, read-only, outside the operator's home

An entity is not in the operator's group, so it cannot read a checkout under the operator's home. It runs from a
root-owned copy of one commit:

    sudo bash sage/gateway/systemd/deploy_code.sh            # dry run
    sudo bash sage/gateway/systemd/deploy_code.sh --apply    # /opt/sage/<commit>, and /opt/sage/current -> it
    bash sage/gateway/systemd/deploy_code.sh --verify        # is `current` still that commit, file for file?
    sudo bash sage/gateway/systemd/deploy_code.sh --rollback # `current` back to the previous deploy

The copy holds the tracked files under `sage/` and no instance's own files. The daemon's release binary is copied
to `bin/` when it has been built; `--verify` covers the commit's files (contents, modes and links), not that
binary.

Git never runs as root in this script. The checkout's config belongs to the operator's uid, and `git archive`
runs filter commands that config names. Under `sudo`, every git command runs as the checkout's owner, and root
only unpacks the stream.

### The memory server's copy

An entity's own memory server (membot) runs under the entity's account too, so its code and its Python
environment cannot stay in the operator's home either:

    sudo bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout>            # dry run
    sudo bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout> --apply    # /opt/sage/membot/<commit>, and current -> it
    bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout> --verify
    sudo bash sage/gateway/systemd/deploy_membot.sh --repo <membot checkout> --rollback
    sudo bash sage/gateway/systemd/deploy_membot.sh --prune [--apply]                   # drop copies nothing points at

- Every deploy leaves a whole copy behind, environment included. `--prune` lists, and with `--apply` removes,
  every copy that neither `current` nor `previous` ends at, and any unfinished one. Those two are always kept,
  so `--rollback` still works afterwards. It touches only directories a deploy makes (twelve hex digits), never
  a link, and does nothing when there is no `current` to judge by.
- It copies the tracked files of one commit, and the checkout's virtual environment (`venv/` or `.venv/`, or
  `--venv <dir>`) as `.venv/`. The environment is copied, not rebuilt: nothing is downloaded or installed as
  root. It is a build, so `--verify` compares the tracked files with the commit and, for the environment, checks
  only who owns it and who can write it; it says so. It can be several GB.
- A copy is named by its commit alone. Deploying the same commit again keeps the copy and its environment as
  they are, and says so; `--apply` refuses when there is no environment to copy.
- The environment's interpreter must be one the entity can reach. One linked into the operator's home (pyenv,
  conda, uv) is not: the dry run warns, and readiness refuses "the memory server's environment", because it
  follows the link.
- The copies live under `/opt/sage/membot`, inside the directory that holds the SAGE code copies. Anything that
  later prunes old code copies there must leave `membot` alone.
- The being's `membot.service` runs `/opt/sage/membot/current` and sets `MEMBOT_DATA_DIR` to `<home>/membot`,
  so its cartridges and its log are its own and the copy is only read. That variable needs a membot that has
  it (membot #15); an older one tries to write its log beside its code and does not start from a read-only copy.
- The readiness check has a line for the code and a line for the environment's interpreter.

## Is the account ready to run a beat?

    python3 sage/gateway/entity_units.py check --instance sage/instances/<being> --member <id> --model <model> --body-dir <dir>

One line per thing a beat needs (code, interpreter, daemon binary, its instance directory, the body's directory,
the memory server, hestia's socket, the model server). Each says whether the account's uid can reach it, where it
is refused, and what would fix that. File reach is computed for the account's uid from mode bits, and from a
named-user ACL entry where the mode bits refuse, so the answer is the being's and not the operator's. Exit 1
while anything is blocked. Before the account exists, add `--alias <name>` and it answers for the account the
setup script would make.

### A machine that is not the first one

The defaults are the first machine's measurements and layout. A second machine's facts are arguments to
`check`, `render` and `install`, so none of them is edited into the code; with none given, every line is as before.

- `--no-body`: the machine has no cortex and no voice. No body directory or speak socket is named or checked;
  the check prints the two lines as `(none on this machine: ...)`, so the body reads as declared absent, not
  forgotten. It cannot be combined with `--body-dir` (or `SAGE_BODY_DIR`) or `--speak-socket`, and one of
  `--body-dir` and `--no-body` must be given.
- `--python <path>`: the interpreter the beat, the wake door and the seat runner run, and the one "the
  interpreter" line checks. The memory server keeps its own environment's.
- `--beat-arg=<arg>` (repeatable, in order): the beat's arguments after member, model and instance, in place of
  `--max-steps 8`. Written with `=`, one argument each, because they start with dashes:
  `--beat-arg=--max-steps --beat-arg=0`.
- `--beat-timeout <seconds|infinity>`: how long one beat may run before systemd kills it, in place of 1500. A
  machine that runs its beats without a step cap gives `infinity`, or a beat past 25 minutes dies mid-work; the
  beat is then told of no bound (`SAGE_BEAT_TIMEOUT_S` is left out). Unset is not neutral everywhere:
  `activity.py` then falls back to 1500+90 s, so the state display reads "rest" during any one phase longer than
  about 26 minutes while the beat is still awake. That is what such a machine shows today, not a regression.
- `--cap <unit>=<high>:<max>` (repeatable; MiB; `sage-heartbeat`, `sage-daemon`, `membot`): that unit's measured
  `MemoryHigh` and `MemoryMax`. The slice cap is summed again from the result. A beat that peaks above its
  `MemoryMax` is killed, so measure first: one machine's beat peaked at a median 2.8 GB with spikes to 13.2 GB
  (n=89, page cache included), far above the default 1200M.

`install` runs as root over the being's home, and is run again whenever a cap or argument changes. It follows no
symlink there: a link on any directory between the home and a file it writes (a unit, `entity.conf`, the door,
the pending directory or its lock) stops it with the link's path. It opens each file without following a link,
writes only a regular file, and sets owner and mode on what it opened. Remove the link and run it again.

With `--no-body` the units set no `SAGE_BODY_DIR`, as the beat's unit on such a machine does today. The beat
then looks for a body under its own `~/.sprout`: nothing in `body.py` creates that directory, and with no cortex
nothing writes a reading there. Its pending set is a different matter. It defaults to
`~/.sprout/pending_events.json`, and every beat creates that directory when it claims the set. Under the being's
own account that is the being's `~`, while a waker of another account still writes the operator's: two sets,
and events written to one are never read.

So with `--no-body` the units name one set, beside the wake door:
`<home>/.local/state/sage/pending/pending_events.json`. `render` writes it into the environment file as
`SAGE_PENDING_EVENTS`. `install` makes the directory as it makes the door (the being's, mode `2770`, group
traverse on each directory above it) and the set's lock file in it (the being's, `0660`), so that no waker's
umask decides who can open the lock. `check` holds a row for the directory for the being's uid and one for each
`--seat-uid` as a member of the being's group; both are blocked until `install` has run. The waker's side is
given the same path (see "Waking a being that runs as its own account").

`--pending-events PATH` names another place instead. Then nothing is made: the directory, a lock file both
accounts can open, and both accounts' reach are the operator's to arrange, and the same two rows ask about it.

Two limits on such a machine:
- A waker whose umask hides its files from its group (`077`) writes a set the beat cannot read, and the beat
  reads an unreadable set as an empty one. The usual `022` or `002` is fine.
- The wake marker (`beat_wake.json`, who woke this beat) is read from the body's directory, which is still each
  account's own `~/.sprout` here. A waker of another account writes one the beat never sees, so the beat's
  record says it was woken by its timer. The event itself is in the pending set and is not lost.

## The body's directory

The cortex and the beat share one directory (perception, gaze, presence log, wake marker). By default it is
`~/.sprout`, inside the operator's home, which an entity's account cannot enter. Before a cutover it moves to a
place of the machine's, and the old path stays as a link:

    sudo python3 sage/gateway/body_move.py move --from ~/.sprout --to /var/lib/sage/body --operator <you> --stop <cortex unit> --stop <presence unit>
    sudo python3 sage/gateway/body_move.py grant --dir /var/lib/sage/body --entity <name> --operator <you>

Both print their steps and change nothing without `--apply`, and both take `--undo`.

- **`move`** renames the directory (same filesystem only, so open files stay the same files), keeps it the
  operator's at `0750`, and leaves a link at the old path. Everything the operator's account runs keeps working
  through the link, so none of its units change. `--stop` names the units that write the directory; they are
  stopped for the moment between the rename and the link. A move with no `--stop` is refused unless you pass
  `--nothing-writes-it`: a writer that runs in that moment recreates the old path, the link step then fails,
  and the move is put back.
- **`grant`** gives one entity's account read, write and traverse by ACL. Default entries on every directory
  name both the entity and the operator, so a file either side creates later is readable by the other. (The
  being writes by temp file and replace, so its files are new files it owns.) The entity joins no group of the operator's. It refuses a directory that still sits under
  one closed to others, since the entity could not reach it there.
- The being's units are then rendered with `--body-dir /var/lib/sage/body`.
- A gate grant that names the old path by its spelling (for example a seat's `~/.sprout`) resolves to the new
  place after the move and needs to name it.

- On the first real run, check both directions: the entity reads a file the cortex wrote, and the operator
  reads a file the entity wrote. For the first, read `perception.json` as the entity, wait a second, and read it
  again: the cortex replaces that file four times a second, so one read right after the grant proves nothing
  about the files that follow. The cortex must be running the code from this change (restart it after
  deploying), or its new files carry no entry for the entity.

Both sides read `SAGE_BODY_DIR`; with it unset every path is where it was.

### Making a gap between beats

The move, and the cutover below, need the beat unit at rest. Do not wait for that: on a being that is woken by
sound and by seat replies, a wake is always pending when a beat ends, and the next beat starts within the same
second. On the pilot machine a watcher polling every two seconds found no gap in nine hours. Make the gap:

1. Pause the mesh wakes that answer the being. A pause covers one seat's conversation with one being, and the
   script takes both from the environment (it has no `--instance`; with no conversation named it pauses
   `cbp-claude`'s). Name them on the command, once for each seat whose wakes answer this being:

       SAGE_INSTANCE=sage/instances/<being> SAGE_SEAT_CONV=<seat> python3 sage/scripts/seat_run_requests.py pause --minutes 60 --reason "<why>"

   It prints `wakes paused for <seat>` and a `SEAT_PAUSE_TOKEN`. Check that the seat it names is the one you
   meant before going on, and keep the token: `resume` is refused without it.
2. Stop the unit that feeds wakes from the senses (the presence feeder). The being hears nothing until it is
   started again, so keep this short.
3. Wait until `systemctl --user is-active sage-heartbeat.service` has said `inactive` for several seconds in a
   row. A beat already running finishes first, and one queued wake may start one more. Other things can still
   wake the being (its timer, a message from another being, a seat that was not paused), which is why this
   step waits on the unit itself. Only the cutover checks the beat again on its own, before it changes anything
   and once more after the operator's units are stopped. `body_move.py` does not look at the beat at all: it
   stops the units named by `--stop` and renames. So for the move, look at the unit once more right before
   you run it, and run it at once.
4. Do the move (it restarts the units named by `--stop`), then start the feeder if it is not running, and
   hand each paused conversation back with the same two names and its token:

       SAGE_INSTANCE=sage/instances/<being> SAGE_SEAT_CONV=<seat> SEAT_PAUSE_TOKEN=<token> python3 sage/scripts/seat_run_requests.py resume

If no gap comes, start the feeder and resume anyway, and change nothing.

## Its units

    python3 sage/gateway/entity_units.py render  ...          # prints them
    sudo python3 sage/gateway/entity_units.py install ... --apply

`install` writes, owned by the account, `~/.config/sage/entity.conf` (the settings its units share) and its user
units (beat, timer, daemon, memory server) under `~/.config/systemd/user`. As root's file it writes the cap on
`user-<uid>.slice`, which is the sum of the units' measured caps. It does not enable linger, move the being's
files, or stop the operator's units. `render` and `install` take the same machine arguments as the check
(`--no-body`, `--python`, `--beat-arg=`, `--cap`, `--pending-events`; see "A machine that is not the first
one"). With `--no-body`, `install` also makes the pending set's directory.

Undo: delete the files it printed, then `sudo systemctl daemon-reload`.

## The cutover (`entity_cutover.py`)

    sudo python3 sage/gateway/entity_cutover.py --instance sage/instances/<being> --member <id> --model <model> \
        --body-dir <dir> --hestia-socket <path> --operator <you> --stop sage-heartbeat.timer --stop sage-daemon.service --stop <memory unit>

Without `--apply` it prints the steps and every reason it would refuse. With `--apply`, as root, it stops the
operator's units for the being, moves its directory to `<home>/instance`, gives it to the account, leaves a link
at the old path, enables linger, and starts the being's own units. If a step fails, the earlier steps are put
back in reverse order. `--undo --apply` reverses a finished cutover.

It refuses, before changing anything, unless the beat unit is at rest (a state it cannot read counts as
running), while any readiness line is blocked, until the operator confirms hestia's home grant names the new
path (`--grant-moved`), and until the operator acknowledges that the being's record is still in its directory
(`--record-still-in-home`). After the operator's units are stopped it asks about the beat once more, and a beat
found running stops the cutover before anything has moved.

What undo does not restore: every file comes back owned by the operator's uid and primary group, so a file
that had another owner before the cutover loses it, and the group-write bit the cutover added stays. The unit
files written into the being's home stay too; nothing starts them.

On a machine that is not the first one, the cutover takes the machine arguments the check takes, and the units
it installs are the ones `render` prints for them: `--no-body` in place of `--body-dir` (one of the two must be
given), `--python`, `--beat-arg=`, `--cap` and `--pending-events`. With none given, the plan and the units are
as before.

    sudo python3 sage/gateway/entity_cutover.py --instance sage/instances/<being> --member <id> --model <model> \
        --no-body --python <path> --cap sage-heartbeat=<high>:<max> --hestia-socket <path> --operator <you> --stop sage-heartbeat.timer ...

With `--no-body` the plan ends with the two settings the operator's wakers need afterwards (`SAGE_WAKE_DOOR`
and `SAGE_PENDING_EVENTS`), and the pending set's rows do not hold the cutover back when the set is the one
`install` makes. After `--undo`, take both settings away from the wakers again: they would knock on a door
nothing watches and write a set the operator's beat does not read.

## Seat-approved runs execute as the account

When a being asks a seat to run one of its files, the seat still reads the file and decides. Once the being's
account has its runner up (`sage-seat-runner.service`, one of its own units), `seat_run_requests.py run` hands
the approved file to it over a unix socket in the being's home, and the code runs as the being's uid.

- The kernel names the caller on that socket. Only the seat uids the unit lists are served, and the being's own
  uid is always refused, so it cannot approve its own request.
- The seat sends the hash of the bytes it read. If the file has changed, nothing runs.
- Only a regular file inside the being's directory can be named.
- The runner reads the file once into a sealed in-memory copy, hashes that, and runs that. A swap of the file
  after the read changes nothing that runs.
- **Which path a run takes is decided by who owns the being's directory.** If the directory belongs to another
  account, the run goes through that account's runner. If the runner refuses, is not listening, or cannot be
  found, the seat's command stops with that reason. It never falls back to running the file as the seat. The
  being cannot change who owns its directory, so it cannot send a run down the old path.
- With `--scope` (the unit sets it) each run is its own systemd scope, stopped when the run ends, so a child
  that detached ends with it.

The rule all of this rests on: **no directory the operator owns is writable by a being.** The seat's own run
path is taken only for a directory the seat's account owns, reached without a link at the instance path, and
only for a file that account owns. If a being could write into an operator-owned directory, it could place a
file there for the seat to run. The cutover's `chmod g+rwX` applies only inside the being's directory.

Limits to know:
- **The hash covers the approved file only.** The being's directory is on the import path, so the file can
  import other modules from it that the seat never read. That was already so when the seat ran the file.
- **The reply is the account's word.** The exit code and output come from a process of the being's account.
  The seat did not watch the run.
- **One run at a time.** A long run holds every other request until it ends, and a caller that connects and
  sends nothing holds the line for ten seconds.

The receipt the being gets says the run was "as your own account (<name>)".

## To check by hand on the first real run

No test executes under a second uid or calls systemd, so these are unproven until done once on a real machine:
- the runner's sealed in-memory file still opens inside `systemd-run --user --scope` (the interpreter is given
  `/proc/self/fd/N`);
- `deploy_code.sh --apply` under `sudo`, where git runs as the checkout's owner through `runuser`;
- `ps -u <name>` shows the beat, the daemon, the memory server and a seat-approved run under the being's uid.

## Waking a being that runs as its own account

A beat is started by asking the user manager that owns the beat unit. After the cutover that is the being's
manager, and `systemctl --user` reaches only the caller's own. The presence feeder and a seat run as the
machine's account, so they can no longer start a beat by asking.

They knock instead. The being's units include `sage-heartbeat-wake.path`, which watches a directory in its
home (`~/.local/state/sage/wake`, mode `2770`, so its group can write). A waker of another account is given
`SAGE_WAKE_DOOR=<that directory>`, and waking becomes creating an empty file there. The being's manager then
runs `sage.gateway.wake_door`, which empties the door and starts a beat, or queues one behind a running beat.

A knock carries no words, sender or authority. What happened is recorded in the pending set as before. The
being's units are given `SAGE_PENDING_EVENTS=<body dir>/pending_events.json`; give the machine's side the same
value, or the two keep separate sets and events written to one are never read. Its default is unchanged.

On a machine with no body (`--no-body`) there is no body directory to hold it. The being's units are given
`SAGE_PENDING_EVENTS=<home>/.local/state/sage/pending/pending_events.json`, a directory beside the door that
`install` makes and opens to the being's group the same way. Give the machine's side that value together with
`SAGE_WAKE_DOOR`: one without the other either wakes a beat that finds nothing or records an event no beat is
woken for. The cutover's dry run prints both lines.

The door is made by `install`, with group traverse on each directory from the home down to it. The being's
side removes everything it finds there, not only knocks, so a stray file cannot keep it firing. If the watcher
ever fails, the door is shut and looks the same as a quiet one from outside:
`systemctl --user -M <name>@ status sage-heartbeat-wake.path` shows it.

The cutover's last step does the operator's side. It sets `SAGE_WAKE_DOOR` and `SAGE_PENDING_EVENTS` in the
operator's user manager (for what it starts next) and in `~/.config/environment.d/60-sage-wake-door-<name>.conf`
(for after a reboot). A waker that was already running, such as the presence feeder, knocks only after a restart,
and a seat session started before the cutover needs the two variables in its own environment. They are never set
for the being's own units. Unset, waking is exactly as it was. Undo removes both.

The same step guards the operator's old copies: each service named with `--stop`, and the beat unit, gets a
drop-in, `90-moved-to-<name>.conf`, whose `ExecCondition` skips the unit while the old instance path is the
cutover's link. Without it, a reboot starts the operator's enabled daemon and memory server again, and a waker
that was not told about the door starts the operator's beat unit: a second being, as the operator, beside the
one in its own account. Undo makes the path a directory again, so the guard holds only while the cutover does.

## The body's voice

Sound is played through the audio session of the account the desktop and the cortex run as. A being's account
cannot reach that session, so on a machine where a being has its own account the voice is a service of the
machine:

    python3 -m sage.embodiment.speak_service serve --socket <body dir>/speak.sock --allow-uid <the being's uid>

It runs as the machine's account (a user unit beside the cortex; `sage-speak.service.example`). The being's units
get `SAGE_SPEAK_SOCKET` (pass `--speak-socket` to `entity_units.py` and the cutover), and its `speak` then hands
the words to the service, which plays them as before: the chosen voice, the required speaker, the ear muted for
its own voice. The kernel names the caller; only the uids listed are served. With the socket named there is no
local fallback: an unreachable service means the body cannot speak now, and the being is told that.

Unset, `speak` is exactly as it was.

## Still ahead before the cutover can run

- hestia's unix socket (hestia #1751) and the gate client connecting through it.
- The being's files moved to `<home>/instance` and given to the account, in a gap between beats.
- The body's directory moved out of the operator's home, with an ACL entry for the account.
