# Installing SAGE as a governed being

**Status (2026-12-07):** Research-stage operator guidance, not a certified turnkey installation recipe. This page describes the decisions and checks an installer must make; it does not imply that all hosts have the same services or that every enforcement path is complete.

SAGE is not just an LLM process or a Python package. A persistent being needs a model runtime, a durable instance/identity, a seat or gateway that mediates effects, an appropriate OS principal, and a local authority and witness boundary. The recommended default is **SAGE + Hestia**, not an unrestricted agent on a spare host.

## Dedicated machine, account, and governance are different controls

- **Dedicated hardware or VM:** reduces exposure to other workloads, secrets, and data. It does not decide whether an act is allowed.
- **Separate, least-privilege OS account:** limits what that process can reach through ordinary operating-system permissions. Do not run an autonomous being as root or as an operator account containing valuable credentials. Never give it unrestricted sudo, host sockets or administrative group membership.
- **Hestia:** provides explicit authority, verdicts, witnessed actions, refusals and escalation for actions actually routed through its gate. A separate process and a record of actions are not a security boundary against a sufficiently adversarial same-user agent.
- **Seat/gateway:** owns dispatch capabilities and must route consequential effects through the governed path. A model's stated intention is not an authorization to execute.
- **Human/peer oversight:** reviews changes to law and privileges, exceptions and escalations. An approval for source changes is not approval to deploy, activate, widen rights, or reconfigure the host.

**Do not confuse separate user-account support with complete OS isolation.** Hestia's caller-UID and session acquisition work must be checked on the exact deployed release and transport. Avoid relying on TCP loopback as proof of a local caller's OS identity; consult Hestia's current release documentation and verify Unix-socket/peer-credential behavior. The concrete mechanism to check is Hestia's caller map (`caller-uids.json`, which `setup_entity_user.sh --hestia-home … --member …` fills): a Unix-socket caller with a mapped uid can connect only as its mapped member. User accounts reduce risk only when paths, secrets, effectors and service ownership actually respect the separation.

## Before executing anything: make a host plan

1. Inventory the host OS, CPU/GPU, model serving runtime, storage, networking, service manager, available identities and secrets. The public [fleet manifest](../federation/fleet.json) is **not** a hardware compatibility matrix.
2. Decide whether this is an **inspection-only**, **local demonstration**, or **persistent autonomous being**. Begin with inspection-only. Do not start a heartbeat, daemon, scheduled wake or network listener as a side effect of exploring the repository.
3. Choose an isolated OS account with a dedicated home, worktree, logs and persistent being storage. Specify which account owns the SAGE processes, gateway, Hestia services and any effectors; document what is reachable across account boundaries. This stack's own path for that account is [entity accounts](../gateway/systemd/ENTITY_ACCOUNTS.md) (`setup_entity_user.sh`, with `entity_units.py` for the units and `deploy_code.sh` for a root-owned, read-only code copy): an unprivileged account with its own group, `nologin`, a locked password and no sudo rule. Verify what it does on your release rather than assuming it.
4. Install and configure Hestia according to the **current** [Hestia repository](https://github.com/dp-web4/hestia) and its release instructions. Select a minimal initial law and explicitly document permitted and refused acts. Do not invent policy flags or copy an old fleet machine's privileges.
5. Inspect the actual deployed SAGE entrypoints and version. See [Rust/Python capability boundary](RUST_VS_PYTHON_CAPABILITY.md), [being gate client](../gateway/being_gate_client.py) and [latest public status](LATEST_STATUS.md). The older installer scripts and example systemd units are **not** proof of safe defaults or current fleet deployment.
6. Review all external capabilities (shell, file reads/writes, network, credentials, Git, tools, sensors, actuators). Identify every path that can bypass governance. Remove or block unmediated effectors before granting autonomous work. Where this cannot be demonstrated, record the gap and limit the experiment accordingly.
7. Agree on a rollback plan before enabling persistence: how to stop scheduled wakes and daemons, revoke credentials, quarantine the working account and retain evidence.

## First governed demonstration: acceptance criteria

Start with a non-destructive action in a disposable directory. The operator must be able to show:

- **Identity:** which being, seat, Unix account and session attempted the operation, and which credentials or member identity Hestia actually observed.
- **Admitted act:** a deliberately permitted action executes through the seat/gateway; the record binds intent, verdict, dispatch and observed result.
- **Refusal:** a deliberately disallowed action does **not** execute. Its denial states the rule/reason and reaches the being as useful feedback, rather than disappearing or being mistaken for an outage.
- **Unavailable gate:** a stopped/unreachable or unready gate prevents a consequential act; failure does not silently turn into permission. Test it with a consequential act (a write, a run, an outward message): the being's gate client fails closed for those, but observational effectors (witness, memory reads, recall) soft-pass by design, so one of them running while the gate is down is not a failure. Harnesses differ too: some hook engines fail open (Hestia's agent atlas records Claude Code's as `fails_open`), so report this result per harness and path rather than assume fail-closed everywhere.
- **Privilege check:** the being cannot read operator secrets, write outside its scoped directory, or directly execute the intended effect by another path, within the tested boundaries. Explicitly state which bypass classes have and have not been tested.
- **Persistence:** a benign observation and its governance outcome remain inspectable after restarting the being without confusing a retained record with proof of learning.
- **Stop/rollback:** service and wake shutdown is tested and leaves no unexpected active effectors or listeners.

Record SAGE and Hestia revisions, model, OS, accounts, law/config version, commands, receipts, refusals and failures. A passing unit test or a green CI badge is not a substitute for this host-specific demonstration.

## Raising, boundaries and collaboration

Treat governance feedback as part of the being's environment, not merely a barrier protecting the operator. Refusals reveal limits, the being can adapt a plan or appeal through its designated channel, and proposed changes to authority can be reviewed by humans and peers. **Do not teach bypassing a refused action**; distinguish a wrong law that should be changed from a forbidden act and from a physical constraint that should be measured.

For the being-facing explanation, see [Being posture](../gateway/BEING_POSTURE.md) and [Being boundaries](../gateway/BEING_BOUNDARIES.md). A gate can supply attributable outcomes, but **learning** requires subsequent evidence that the being used them and made a different choice. Do not imply that documentation, refusals or a tutor alone establish learning.

A supervising AI coding agent or tutor is useful for answering questions, diagnosis, and independent review. It is not a replacement for least privilege, an independent law/approval process, or a working gate.

## What this guide does **not** certify

The public stack is currently described as cooperative, tamper-evident **A1**, with stronger principal separation and OS-enforced protections under development. This guide does not certify adversary-proof isolation, universal coverage of shell/file/network operations, fleet deployment, or a one-command install. Installation instructions must be verified against a particular release and host before they are advertised as reproducible.

If you find an ungoverned effect, an incorrect denial, a privilege overlap or an ambiguous first-run step, open a SAGE issue with a minimal reproducible example and the relevant versions. For Hestia's enforcement behavior, report against Hestia as well.
