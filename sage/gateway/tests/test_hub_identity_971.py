"""SAGE #971: after the cutover the being's drain signs with an identity file in the ACCOUNT's home, so the cutover
places it and readiness checks it. No real key: a throwaway home, a dummy seed path, a dummy document."""
import json
import os
import tempfile
from pathlib import Path

from sage.gateway import entity_cutover as ec
from sage.gateway import entity_units as eu

ID = "11111111-2222-3333-4444-555555555555"


def _lay(tmp: Path, member="test-being"):
    home, code = tmp / "acct", tmp / "code"
    (code / "sage/gateway/hub").mkdir(parents=True)
    (code / "sage/gateway/hub" / f"{member}.lct_publish.json").write_text(json.dumps({"document": {"id": ID}}))
    home.mkdir()
    return {"home": str(home), "member": member, "name": "acct-971", "uid": os.getuid(), "code": str(code)}


def _write_identity(lay, lct=ID, mode=0o600):
    p = Path(eu.hub_identity_path(lay))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"MY_LCT='{lct}'\n")
    p.chmod(mode)
    return p


def test_absent_identity_is_a_failing_row_that_names_the_fix():
    lay = _lay(Path(tempfile.mkdtemp()))
    r = eu.hub_identity_row(lay)
    assert r["what"] == eu.HUB_ID_ROW and not r["ok"]
    assert "no hub identity file to sign with" in r["why"] and "being_hub_env.sh test-being --home" in r["fix"]


def test_a_file_others_can_read_fails_and_says_chmod():
    lay = _lay(Path(tempfile.mkdtemp()))
    _write_identity(lay, mode=0o644)
    r = eu.hub_identity_row(lay)
    assert not r["ok"] and "mode 644" in r["why"] and r["fix"].startswith("chmod 600")


def test_a_file_that_signs_as_someone_else_fails():
    lay = _lay(Path(tempfile.mkdtemp()))
    _write_identity(lay, lct="99999999-0000-0000-0000-000000000000")
    r = eu.hub_identity_row(lay)
    assert not r["ok"] and "but the being's published identity is" in r["why"]


def test_the_accounts_own_file_signing_as_its_published_identity_passes():
    lay = _lay(Path(tempfile.mkdtemp()))
    _write_identity(lay)
    r = eu.hub_identity_row(lay)
    assert r["ok"] and not r.get("unknown") and r["why"] == ""


def test_a_file_owned_by_another_uid_fails():
    lay = _lay(Path(tempfile.mkdtemp()))
    _write_identity(lay)
    lay["uid"] = os.getuid() + 1
    r = eu.hub_identity_row(lay)
    assert not r["ok"] and "not to the account" in r["why"]


def _operator(tmp: Path, member="test-being", seed=True):
    op = tmp / "op"
    (op / ".config").mkdir(parents=True)
    if seed:
        (op / ".web4" / member).mkdir(parents=True)
        (op / ".web4" / member / "channel_key.bin").write_bytes(b"\0" * 32)
    return str(op)


def test_the_step_is_planned_when_the_operator_holds_the_seed_and_the_account_has_no_file():
    tmp = Path(tempfile.mkdtemp())
    lay, op = _lay(tmp), _operator(tmp)
    s = ec.hub_identity_step(lay, op)
    assert s and s["what"] == ec.HUB_STEP_WHAT
    flat = [" ".join(c) for c in s["do"]]
    assert any(c.startswith("install -m 600 -o acct-971 -g acct-971") and c.endswith("/acct/.web4/test-being/channel_key.bin")
               for c in flat), flat
    assert any("--home " + lay["home"] in c and "--owner acct-971" in c for c in flat), "the identity is GENERATED"
    assert [" ".join(c) for c in s["undo"]] == [f"rm -f {eu.hub_identity_path(lay)}",
                                                f"rm -f {lay['home']}/.web4/test-being/channel_key.bin"]


def test_no_step_when_the_account_already_has_its_file_or_no_seed_exists():
    tmp = Path(tempfile.mkdtemp())
    lay = _lay(tmp)
    assert ec.hub_identity_step(lay, _operator(tmp, seed=False)) is None
    _write_identity(lay)
    tmp2 = Path(tempfile.mkdtemp())
    assert ec.hub_identity_step(lay, _operator(tmp2)) is None


def test_a_seed_the_account_already_holds_is_never_written_over():
    tmp = Path(tempfile.mkdtemp())
    lay, op = _lay(tmp), _operator(tmp)
    own = Path(lay["home"]) / ".web4/test-being/channel_key.bin"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"\1" * 32)
    s = ec.hub_identity_step(lay, op)
    assert not any(c[0] == "install" for c in s["do"]) and len(s["undo"]) == 1, "only the generated file is undone"


def test_the_cutover_exempts_the_row_only_when_it_will_place_the_file():
    lay = _lay(Path(tempfile.mkdtemp()))
    lay.update(instance=os.path.join(lay["home"], "instance"), pending_dir="")
    old = tempfile.mkdtemp()
    row = eu.hub_identity_row(lay)
    args = (lay, old, [row], "inactive", {"matched": 1}, True)
    held = [w for w in ec.refusals(*args) if eu.HUB_ID_ROW in w]
    assert held, "no seed to place: the cutover must refuse and name the fix"
    assert not [w for w in ec.refusals(*args, places_hub_identity=True) if eu.HUB_ID_ROW in w]
