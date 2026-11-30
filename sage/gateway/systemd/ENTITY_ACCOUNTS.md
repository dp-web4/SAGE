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
