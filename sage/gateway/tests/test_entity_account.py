"""SAGE #834 S2: an entity's account is made for its LCT; the name is a local handle that never collides.

Nothing here creates an account: the commands the script would run as root are captured, and the registry and
hestia map are written under tmp_path. That the passwd entry really appears is the operator's `getent` line.
"""
import json
import os
import sys
import pwd
from collections import namedtuple

import pytest

from sage.gateway import being_settled as st
from sage.gateway import entity_account as ea

PW = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")
LCT = "lct://sage:widget:agent@raising"


def _pw(name, uid, gecos=""):
    return PW(name, uid, gecos, f"/home/{name}")


def _reg(*ents):
    return {"uid_range": [3000, 3003], "entities": list(ents)}


def _ent(lct, name, uid, state="live"):
    return {"lct": lct, "digest": ea.lct_digest(lct), "name": name, "uid": uid, "state": state}


def test_the_digest_is_of_the_lct_as_written_and_fits_the_comment_field():
    d = ea.lct_digest(LCT)
    assert len(d) == 64 and d == ea.lct_digest(LCT + "\n")
    assert ":" not in ea.gecos(d) and "," not in ea.gecos(d)       # ':' ends the passwd field, ',' a subfield
    assert ea.gecos_digest("Some Name,,," + ea.gecos(d)) == d
    assert ea.gecos_digest("lct=abc") == ""
    with pytest.raises(ValueError):
        ea.lct_digest("  ")


def test_an_alias_is_normalized_to_the_machines_rules():
    assert ea.normalize("Sage_01") == "sage-01"
    assert ea.normalize("  -9lives--Being ") == "lives-being"
    assert len(ea.normalize("a" * 40)) == ea.NAME_MAX
    assert ea.normalize("42") == ""
    with pytest.raises(ValueError):
        ea.resolve_name("42", ea.lct_digest(LCT), [], [])


def test_a_free_alias_is_used_as_it_is_and_a_taken_one_gets_the_digests_prefix():
    d = ea.lct_digest(LCT)
    assert ea.resolve_name("sage-01", d, ["dp", "ollama"], []) == "sage-01"
    assert ea.resolve_name("sprout", d, ["dp", "sprout"], []) == "sprout-" + d[:4]        # the hostname is taken
    held = _ent("lct://other", "sage-01", 3000, state="retired")                          # a retired entity holds it still
    assert ea.resolve_name("sage-01", d, [], [held]) == "sage-01-" + d[:4]


def test_the_suffix_grows_only_for_the_newcomer_and_the_name_stays_within_the_limit():
    d = ea.lct_digest(LCT)
    twin = dict(_ent("lct://twin", "other", 3000), digest=d[:5] + "0" * 59)               # shares 5 leading digits
    name = ea.resolve_name("x" * 30, d, ["x" * ea.NAME_MAX], [twin])
    assert name.endswith("-" + d[:6]) and len(name) <= ea.NAME_MAX
    assert ea.resolve_name("_whatever", d, [], [_ent(LCT, "kept-name", 3001)]) == "kept-name"   # nobody is renamed
    pre = ea.resolve_name("visitor", d, ["guest-visitor"], [], prefix="guest-")
    assert pre == "guest-visitor-" + d[:4]


def test_a_uid_is_never_reused_not_even_a_retired_ones():
    ents = [_ent("lct://a", "a", 3000, state="retired"), _ent("lct://b", "b", 3001)]
    assert ea.next_uid(ents, [3002, 1000], (3000, 3003)) == 3003
    assert ea.next_uid([], [], (3000, 3003), group_gids=[3000, 3001]) == 3002      # a group already has that number
    with pytest.raises(ValueError):
        ea.next_uid(ents, [3002, 3003], (3000, 3003))


def test_the_plan_reads_only_and_a_second_plan_is_the_same_answer(tmp_path):
    passwd = [_pw("dp", 1000), _pw("widget", 1001)]
    p = ea.plan(LCT, "widget", _reg(), passwd, ["dp", "widget", "video"], "host")
    d = ea.lct_digest(LCT)
    assert (p["name"], p["uid"], p["exists"], p["renamed"]) == ("widget-" + d[:4], 3000, False, True)
    assert p["home"] == "/home/widget-" + d[:4] and p["shell"].endswith("nologin")
    made = passwd + [_pw(p["name"], p["uid"], p["gecos"])]
    again = ea.plan(LCT, "widget", _reg(_ent(LCT, p["name"], 3000)), made, ["dp", p["name"]], "host")
    assert (again["name"], again["uid"], again["exists"]) == (p["name"], 3000, True)
    lost = ea.plan(LCT, "anything", _reg(), made, [], "host")            # the registry lost; the comment field still says
    assert (lost["name"], lost["uid"], lost["exists"]) == (p["name"], 3000, True)
    assert "would be created" in ea.describe(p) and "nothing to create" in ea.describe(again)
    assert not list(tmp_path.iterdir())


def test_a_name_held_by_an_account_that_is_not_this_lcts_is_refused():
    reg = _reg(_ent(LCT, "widget", 3000))
    with pytest.raises(ValueError, match="not this LCT's"):
        ea.plan(LCT, "widget", reg, [_pw("widget", 1001, "someone else")], [], "host")


def test_reach_is_computed_for_the_new_uid_not_tried_as_the_caller(tmp_path):
    shut = tmp_path / "shut"
    shut.mkdir(mode=0o750)
    f = shut / "code.py"
    f.write_text("x")
    os.chmod(f, 0o644)
    me = os.getuid()
    t = str(tmp_path)                                                  # pytest's own tmp root is 0700
    assert ea.can_reach(str(f), me, {os.getgid()}) == (True, "")
    ok, why = ea.can_reach(str(f), 3000, {3000}, below=t)             # another uid stops at the 0750 directory
    assert not ok and str(shut) in why and "0750" in why
    assert ea.can_reach(str(f), 3000, {3000, os.stat(shut).st_gid}, below=t)[0]      # its group opens it
    os.chmod(shut, 0o755)
    assert ea.can_reach(str(f), 3000, {3000}, below=t)[0]
    os.chmod(f, 0o600)
    assert str(f) in ea.can_reach(str(f), 3000, {3000}, below=t)[1]
    assert not ea.can_reach(str(tmp_path / "absent"), me, set())[0]
    p = ea.plan(LCT, "widget", _reg(), [], [], "host", reach=[str(f)])
    assert p["reach"][0]["ok"] is False and "NOT readable by the new uid" in ea.describe(p)


def test_apply_creates_a_locked_nologin_account_with_no_other_groups_and_records_it(tmp_path):
    ran = []
    reg, reg_path, hh = _reg(), tmp_path / "etc" / "entities.json", tmp_path / "hestia"
    hh.mkdir()
    p = ea.plan(LCT, "widget", reg, [], [], "host")
    did = ea.apply(p, reg, reg_path, run=ran.append, hestia_home=str(hh), member="widget-being", now=0)
    assert ran[0] == ["groupadd", "--gid", "3000", "widget"]                       # its group's number is ensured
    add = ran[1]
    assert add[0] == "useradd" and add[-1] == "widget" and add[add.index("--gid") + 1] == "3000"
    assert add[add.index("--shell") + 1].endswith("nologin") and add[add.index("--comment") + 1] == p["gecos"]
    assert not any(a in ("--groups", "-G", "--system") for a in add)
    assert ["passwd", "--lock", "--quiet", "widget"] in ran and ["chmod", "0750", "/home/widget"] in ran
    assert not any(c[0] in ("visudo", "loginctl") or "sudoers" in " ".join(c) for c in ran)
    row = json.loads(reg_path.read_text())["entities"][0]
    assert (row["name"], row["uid"], row["state"], row["lct"], row["member"]) == ("widget", 3000, "live", LCT, "widget-being")
    assert json.loads((hh / "caller-uids.json").read_text()) == {"uids": {"3000": "widget-being"}}
    assert any("created account widget" in d for d in did)

    ran.clear()                                                        # a second apply creates nothing
    p2 = ea.plan(LCT, "widget", reg, [_pw("widget", 3000, p["gecos"])], [], "host")
    ea.apply(p2, reg, reg_path, run=ran.append, now=5)
    assert not any(c[0] in ("useradd", "groupadd") for c in ran)
    assert ["usermod", "--expiredate", "", "widget"] in ran            # cleared whenever it exists, whatever the registry says
    assert json.loads(reg_path.read_text())["entities"][0]["created"] == "1970-01-01T00:00:00Z"


def test_the_caller_map_keeps_other_uids_and_refuses_a_file_that_is_not_a_map(tmp_path):
    (tmp_path / "caller-uids.json").write_text('{"uids": {"1001": "other-being"}}')
    ea._hestia_map(tmp_path, 3000, "widget-being")
    assert json.loads((tmp_path / "caller-uids.json").read_text())["uids"] == {"1001": "other-being", "3000": "widget-being"}
    ea._hestia_map(tmp_path, 3000, None)
    assert json.loads((tmp_path / "caller-uids.json").read_text())["uids"] == {"1001": "other-being"}
    (tmp_path / "caller-uids.json").write_text('["not a map"]')
    with pytest.raises(ValueError):
        ea._hestia_map(tmp_path, 3000, "widget-being")


def test_undo_disables_and_retires_and_the_uid_is_not_given_out_again(tmp_path):
    ran, reg_path = [], tmp_path / "entities.json"
    reg = _reg(_ent(LCT, "widget", 3000))
    assert ea.undo(LCT, reg, reg_path, run=ran.append, dry=True)[0].startswith("would lock and expire")
    assert not ran and not reg_path.exists()
    ea.undo(LCT, reg, reg_path, run=ran.append, now=0)
    assert ran == [["usermod", "--lock", "--expiredate", "1", "widget"]]          # no userdel: the entry holds the uid
    row = json.loads(reg_path.read_text())["entities"][0]
    assert row["state"] == "retired" and row["uid"] == 3000
    assert ea.next_uid(reg["entities"], [], (3000, 3003)) == 3001
    assert "nothing to undo" in ea.undo("lct://unknown", reg, reg_path, run=ran.append)[0]

    back = ea.plan(LCT, "widget", reg, [_pw("widget", 3000, ea.gecos(ea.lct_digest(LCT)))], [], "host")
    ran.clear()
    ea.apply(back, reg, reg_path, run=ran.append)
    assert ["usermod", "--expiredate", "", "widget"] in ran
    assert json.loads(reg_path.read_text())["entities"][0]["state"] == "live"


def test_a_registry_that_is_not_one_is_not_written_over(tmp_path):
    bad = tmp_path / "entities.json"
    bad.write_text("[]")
    with pytest.raises(ValueError):
        ea.load_registry(bad)
    assert ea.load_registry(tmp_path / "absent.json") == {"uid_range": list(ea.UID_RANGE), "entities": []}


def test_the_dry_run_command_changes_nothing_and_says_so(tmp_path, capsys):
    inst = tmp_path / "widget-being"
    inst.mkdir()
    (inst / "identity.json").write_text(json.dumps({"identity": {"lct": LCT}}))
    reg = tmp_path / "entities.json"
    assert ea.main(["--instance", str(inst), "--alias", "widget-test-acct", "--registry", str(reg)]) == 0
    out = capsys.readouterr().out
    assert LCT in out and "dry run: nothing changed" in out and not reg.exists()
    assert ea.main(["--instance", str(tmp_path), "--alias", "x", "--registry", str(reg)]) == 2      # no LCT there
    assert ea.main(["--instance", str(inst), "--registry", str(reg)]) == 2                           # no alias
    if os.geteuid() != 0:
        assert ea.main(["--instance", str(inst), "--alias", "widget-test-acct", "--registry", str(reg), "--apply"]) == 1
        assert not reg.exists()


def test_the_instances_lct_is_its_own_records(tmp_path):
    assert ea.instance_lct(tmp_path) == ""
    (tmp_path / "instance.json").write_text(json.dumps({"lct_id": "widget_lct"}))
    assert ea.instance_lct(tmp_path) == "widget_lct"
    (tmp_path / "identity.json").write_text(json.dumps({"identity": {"lct": LCT}}))
    assert ea.instance_lct(tmp_path) == LCT


# --- what the being is told, before and after the account is made --------------------------------------------

def _home(tmp_path):
    h = tmp_path / "widget-being"
    h.mkdir()
    (h / "identity.json").write_text(json.dumps({"identity": {"lct": LCT}}))
    return h


def test_until_the_account_is_made_the_state_is_the_plan(tmp_path):
    h = _home(tmp_path)
    assert st.account_state(h) == st.ACCOUNT_PLANNED
    assert st.account_state(None) == st.ACCOUNT_PLANNED


def test_once_made_the_fact_replaces_the_plan_and_says_what_runs_as_it(tmp_path, monkeypatch):
    h = _home(tmp_path)
    me = pwd.getpwuid(os.geteuid())
    made = _pw("sage-77", 3000, ea.gecos(ea.lct_digest(LCT)))
    monkeypatch.setattr(st, "_own_account", lambda instance: made if instance else None)
    said = st.account_state(h)
    assert "sage-77, UID 3000, home /home/sage-77" in said and "planned" not in said
    assert f"Nothing of yours runs as it yet: this beat and your runs are running as {me.pw_name} (UID {me.pw_uid})" in said
    assert "no sudo or root" in said and "still goes through the gate" in said
    mine = _pw(me.pw_name, me.pw_uid, made.pw_gecos)                 # S4's state: the beat is the account
    monkeypatch.setattr(st, "_own_account", lambda instance: mine)
    assert "This beat is running as it." in st.account_state(h) and "Nothing of yours" not in st.account_state(h)


def test_the_made_account_is_found_by_its_lct_whatever_it_is_named(tmp_path):
    h = _home(tmp_path)
    d = ea.lct_digest(LCT)
    assert ea.find_account(LCT, [_pw("dp", 1000), _pw("unrelated-name", 3000, ea.gecos(d))]).pw_name == "unrelated-name"
    assert ea.find_account(LCT, [_pw("widget", 3000, "Widget")]) is None            # a name alone is not the account
    assert ea.find_account("", [_pw("x", 1, ea.gecos(d))]) is None
    assert st._own_account(h) is None                                               # no such account on this machine


def test_a_settled_entry_naming_its_made_account_gets_the_fact_not_the_plan(tmp_path, monkeypatch):
    h = _home(tmp_path)
    me = pwd.getpwuid(os.geteuid())
    mine = _pw(me.pw_name, me.pw_uid, ea.gecos(ea.lct_digest(LCT)))
    monkeypatch.setattr(st, "_own_account", lambda instance: mine if instance else None)
    names, _ = st._accounts_named(h, f"the {me.pw_name} account is mine")
    assert me.pw_name.lower() in names
    fact = st._account_fact([me.pw_name], [], instance=h)
    assert f"an account named {me.pw_name} exists" in fact and "An account of your own exists" in fact
    assert st.ACCOUNT_PLANNED not in fact
    asked = st._account_fact(["widget"], [], instance=h)             # it asks by the name it expected
    assert "no account named widget exists" in asked and "An account of your own exists" in asked
    assert st.ACCOUNT_PLANNED not in asked
    assert "An account of your own" not in st._account_fact([me.pw_name], [])     # another reader's account


def test_a_run_reaching_for_the_account_list_is_told_the_made_accounts_fact(tmp_path, monkeypatch):
    from sage.gateway.hestia_dispatch import _run_note
    h = _home(tmp_path)
    assert st.ACCOUNT_PLANNED in _run_note(0, "", ["acct.py"], "uid=65534(nobody)", instance=str(h))
    made = _pw("sage-77", 3000, ea.gecos(ea.lct_digest(LCT)))
    monkeypatch.setattr(st, "_own_account", lambda instance: made)
    note = _run_note(0, "", ["acct.py"], "uid=65534(nobody)", instance=str(h))
    assert "sage-77, UID 3000" in note and st.ACCOUNT_PLANNED not in note
    assert "sage-77" not in _run_note(0, "", ["plot.py"], "saved True", instance=str(h))


def test_a_registry_rebuilt_from_the_comment_field_still_clears_an_old_expiry(tmp_path):
    """legion on #876: the registry lost, the account retired by an earlier undo. The plan calls it live, so only
    an unconditional clear re-enables it."""
    ran = []
    reg = _reg()
    p = ea.plan(LCT, "widget", reg, [_pw("widget", 3000, ea.gecos(ea.lct_digest(LCT)))], [], "host")
    assert p["exists"] and p["state"] == "live"
    ea.apply(p, reg, tmp_path / "entities.json", run=ran.append)
    assert ["usermod", "--expiredate", "", "widget"] in ran


def test_the_account_fact_holds_when_the_running_uid_has_no_entry(tmp_path, monkeypatch):
    h = _home(tmp_path)
    made = _pw("sage-77", 3000, ea.gecos(ea.lct_digest(LCT)))
    monkeypatch.setattr(st, "_own_account", lambda instance: made)

    def gone(uid):
        raise KeyError(uid)
    monkeypatch.setattr(pwd, "getpwuid", gone)
    said = st.account_state(h)
    assert "sage-77, UID 3000" in said and f"running as UID {os.geteuid()}." in said and "planned" not in said


def test_a_named_user_acl_entry_counts_cut_by_the_mask():
    acl = "user::rwx\nuser:3000:rwx\ngroup::r-x\nmask::r-x\nother::---\n"
    assert ea.acl_bits("/x", 3000, getfacl=lambda p: acl) == 5                 # rwx cut to r-x by the mask
    assert ea.acl_bits("/x", 3001, getfacl=lambda p: acl) == 0                 # another uid has no entry
    assert ea.acl_bits("/x", 3000, getfacl=lambda p: "user::rwx\ngroup::r-x\nother::---\n") == 0
    assert ea.acl_bits("/x", 3000, getfacl=lambda p: "user:3000:rw-   #effective:r--\nmask::r--\n") == 4

    def missing(p):
        raise OSError("no getfacl here")
    assert ea.acl_bits("/x", 3000, getfacl=missing) == 0


def test_a_link_into_a_closed_directory_is_not_reachable(tmp_path):
    """A link's own directory can be open while the place it leads to is not: an environment's interpreter linked
    to one in somebody's home. The walk follows the link, at the last part of the path or earlier in it."""
    t = str(tmp_path)
    priv, pub = tmp_path / "priv", tmp_path / "pub"
    (priv / "bin").mkdir(parents=True)
    pub.mkdir()
    (priv / "bin" / "python").write_text("x")
    for d in (priv / "bin", pub):
        os.chmod(d, 0o755)
    os.chmod(priv / "bin" / "python", 0o755)
    os.chmod(priv, 0o700)
    os.symlink(priv / "bin" / "python", pub / "python")              # the last part is the link
    os.symlink(priv / "bin", pub / "bin")                            # a part before the last is the link
    for path in (pub / "python", pub / "bin" / "python"):
        ok, why = ea.can_reach(str(path), 3000, {3000}, below=t)
        assert not ok and str(priv) in why and str(path) in why, why
    os.chmod(priv, 0o755)                                            # opened: both are reachable
    assert ea.can_reach(str(pub / "python"), 3000, {3000}, below=t) == (True, "")
    assert ea.can_reach(str(pub / "bin" / "python"), 3000, {3000}, below=t) == (True, "")
    area = tmp_path / "area"                                         # `below` does not cover a place outside it:
    area.mkdir()                                                     # that place is walked from the root
    os.symlink(priv / "bin" / "python", area / "python")
    ok, why = ea.can_reach(str(area / "python"), 3000, {3000}, below=str(area))
    refused_at = why.split(" (")[0]
    assert not ok and not refused_at.startswith(str(area)), why      # refused somewhere outside `area`
    os.symlink(sys.executable, area / "real")                        # and a place every account reaches passes
    if ea.can_reach(sys.executable, 3000, {3000})[0]:
        assert ea.can_reach(str(area / "real"), 3000, {3000}, below=str(area)) == (True, "")


def test_every_hop_of_a_link_chain_is_walked(tmp_path):
    """A chain that passes through a closed directory on its way to an open file cannot be followed by the
    account, though both ends are open."""
    t = str(tmp_path)
    pub, closed, opened = tmp_path / "pub", tmp_path / "closed", tmp_path / "open"
    for d in (pub, closed, opened):
        d.mkdir()
        os.chmod(d, 0o755)
    (opened / "python").write_text("x")
    os.chmod(opened / "python", 0o755)
    os.symlink(opened / "python", closed / "python")
    os.symlink(closed / "python", pub / "python")
    assert ea.can_reach(str(pub / "python"), 3000, {3000}, below=t) == (True, "")
    os.chmod(closed, 0o700)
    ok, why = ea.can_reach(str(pub / "python"), 3000, {3000}, below=t)
    assert not ok and str(closed) in why and str(pub / "python") in why, why
    os.chmod(closed, 0o755)
    os.symlink("../pub/loop", pub / "loop")                          # a link to itself ends, and is refused
    assert not ea.can_reach(str(pub / "loop"), 3000, {3000}, below=t)[0]
    os.symlink("../open/python", pub / "relative")                   # a relative target is read from its own directory
    assert ea.can_reach(str(pub / "relative"), 3000, {3000}, below=t) == (True, "")


def test_below_named_through_a_link_still_covers_what_is_inside_it(tmp_path):
    """`below` may itself be reached by a link (a home named through one). The first hop then leaves `below` as
    written, and is still inside the place it resolves to."""
    shut = tmp_path / "shut"
    (shut / "realhome").mkdir(parents=True)
    os.chmod(shut / "realhome", 0o755)
    (shut / "realhome" / "x").write_text("x")
    os.chmod(shut / "realhome" / "x", 0o644)
    os.symlink(shut / "realhome", shut / "home")
    os.chmod(shut, 0o700)
    try:
        assert ea.can_reach(str(shut / "home" / "x"), 3000, {3000}, below=str(shut / "home")) == (True, "")
        os.chmod(shut / "realhome" / "x", 0o600)                     # and what is inside it is still judged
        assert not ea.can_reach(str(shut / "home" / "x"), 3000, {3000}, below=str(shut / "home"))[0]
    finally:
        os.chmod(shut, 0o755)


def test_a_path_closed_by_mode_and_opened_by_acl_is_reachable(tmp_path, monkeypatch):
    shut = tmp_path / "body"
    shut.mkdir(mode=0o750)
    (shut / "gaze.json").write_text("{}")
    os.chmod(shut / "gaze.json", 0o640)
    t = str(tmp_path)
    assert not ea.can_reach(str(shut / "gaze.json"), 3000, {3000}, os.R_OK | os.W_OK, below=t)[0]
    monkeypatch.setattr(ea, "acl_bits", lambda path, uid, getfacl=None: 7 if path == str(shut) else 6)
    assert ea.can_reach(str(shut / "gaze.json"), 3000, {3000}, os.R_OK | os.W_OK, below=t)[0]
    monkeypatch.setattr(ea, "acl_bits", lambda path, uid, getfacl=None: 7 if path == str(shut) else 4)
    assert not ea.can_reach(str(shut / "gaze.json"), 3000, {3000}, os.R_OK | os.W_OK, below=t)[0]   # read-only entry
