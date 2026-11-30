"""SAGE #834 S4: the body's directory moves out of the operator's home, and an entity is granted reach by ACL.

The move is run for real between two temporary directories (it needs no privilege there). The grant's commands
are only composed and checked: writing an ACL for another account is root's.
"""
import os
import subprocess

from sage.gateway import body_move as bm
from sage.gateway import entity_cutover as ec


def _ids():
    return f"{os.getuid()}:{os.getgid()}"


def _body(tmp_path):
    src = tmp_path / "home" / ".sprout"
    (src / "models").mkdir(parents=True)
    (src / "perception.json").write_text('{"at": 1}')
    return src


def test_the_move_leaves_a_link_and_everything_reads_as_before(tmp_path):
    src, dst = _body(tmp_path), tmp_path / "var" / "sage" / "body"
    os.chmod(src, 0o755)
    assert bm.move_refusals(str(src), str(dst), nothing_writes=True) == []
    assert "no --stop" in bm.move_refusals(str(src), str(dst))[0]         # the gap is not harmless: say which
    assert bm.move_refusals(str(src), str(dst), stop_units=["cortex.service"]) == []
    todo = bm.move_steps(str(src), str(dst), _ids(), "op", [], was_mode="0755")
    assert ec.run_steps(todo, lambda a: subprocess.run(a, check=True), say=lambda s: None) is None
    assert src.is_symlink() and os.readlink(src) == str(dst) and dst.is_dir() and not dst.is_symlink()
    assert (src / "perception.json").read_text() == '{"at": 1}'           # the old path still reads
    (src / "gaze.json").write_text("{}")                                  # and a write through it lands in the new place
    assert (dst / "gaze.json").exists() and (dst / "models").is_dir()
    assert oct(dst.stat().st_mode & 0o777) == "0o750" and oct(dst.parent.stat().st_mode & 0o777) == "0o755"

    assert bm.move_refusals(str(src), str(dst), undo=True) == []          # and back
    assert ec.run_steps(list(reversed(todo)), lambda a: subprocess.run(a, check=True), key="undo", say=lambda s: None) is None
    assert src.is_dir() and not src.is_symlink() and not dst.exists()
    assert (src / "gaze.json").exists()
    assert oct(src.stat().st_mode & 0o777) == "0o755"                     # its mode before the move is back


def test_only_directories_the_tool_makes_get_a_mode(tmp_path):
    """nomad on #880: `--to /tmp/body` must not turn /tmp from 1777 to 0755."""
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o1777)
    src = _body(tmp_path)
    dst = shared / "body"
    assert bm.missing_ancestors(str(dst)) == []
    todo = bm.move_steps(str(src), str(dst), _ids(), "op", [])
    assert not any("chmod 0755" in " ".join(c) or c[0] == "mkdir" for st in todo for c in st["do"])
    assert ec.run_steps(todo, lambda a: subprocess.run(a, check=True), say=lambda s: None) is None
    assert oct(shared.stat().st_mode & 0o7777) == "0o1777"
    deep = tmp_path / "new1" / "new2" / "body"
    assert bm.missing_ancestors(str(deep)) == [str(tmp_path / "new1"), str(tmp_path / "new1" / "new2")]


def test_a_writer_that_recreates_the_old_path_fails_the_link_and_the_move_is_put_back(tmp_path):
    """nomad on #880: every writer makes the directory if it is missing. Plain `ln -s` would then nest the link
    inside it and report success, leaving two copies."""
    src, dst = _body(tmp_path), tmp_path / "var" / "body"
    todo = bm.move_steps(str(src), str(dst), _ids(), "op", [])

    def run(argv):
        if argv[0] == "ln":
            os.makedirs(src, exist_ok=True)                               # a writer got in first
        subprocess.run(argv, check=True, capture_output=True)
    failed = ec.run_steps(todo, run, say=lambda s: None)
    assert failed == f"leave {src} as a link to it"
    assert not (src / "body").exists()                                    # nothing was nested
    assert not src.is_symlink()


def test_the_writers_are_stopped_first_and_started_last(tmp_path):
    todo = bm.move_steps("/h/.sprout", "/var/lib/sage/body", "2002:2002", "op", ["cortex.service", "presence.service"])
    flat = [" ".join(c) for st in todo for c in st["do"]]
    assert flat[0] == "systemctl --user -M op@ stop cortex.service presence.service"
    assert flat[-1] == "systemctl --user -M op@ start cortex.service presence.service"
    assert flat.index("mv -T /h/.sprout /var/lib/sage/body") < flat.index("ln -sT /var/lib/sage/body /h/.sprout")
    assert "chown 2002:2002 /var/lib/sage/body" in flat and "chmod 0750 /var/lib/sage/body" in flat
    assert not any("-R" in c for c in flat)                               # nothing inside changes owner or mode


def test_a_failure_after_the_rename_puts_the_directory_back(tmp_path):
    src, dst = _body(tmp_path), tmp_path / "var" / "body"
    todo = bm.move_steps(str(src), str(dst), _ids(), "op", [])

    def run(argv):
        if argv[0] == "ln":
            raise subprocess.CalledProcessError(1, argv)
        subprocess.run(argv, check=True)
    said = []
    assert ec.run_steps(todo, run, say=said.append) == f"leave {src} as a link to it"
    assert src.is_dir() and not src.is_symlink() and (src / "perception.json").exists() and not dst.exists()


def test_the_move_refuses_what_it_should_not_touch(tmp_path, monkeypatch):
    src, dst = _body(tmp_path), tmp_path / "var" / "body"
    assert "not a real directory" in bm.move_refusals(str(tmp_path / "absent"), str(dst), nothing_writes=True)[0]
    dst.mkdir(parents=True)
    assert "will not be written over" in bm.move_refusals(str(src), str(dst), nothing_writes=True)[0]
    dst.rmdir()
    real = bm._device
    monkeypatch.setattr(bm, "_device", lambda p: real(p) + (1 if p == str(src) else 0))
    assert "different filesystems" in bm.move_refusals(str(src), str(dst), nothing_writes=True)[0]
    monkeypatch.setattr(bm, "_device", real)
    assert any("not a link" in w for w in bm.move_refusals(str(src), str(dst), undo=True))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    dst.mkdir(parents=True)
    os.symlink(elsewhere, tmp_path / "home" / "linked")
    assert any("not to" in w for w in bm.move_refusals(str(tmp_path / "home" / "linked"), str(dst), undo=True))


def test_the_grant_is_an_acl_for_one_account_with_a_default_and_its_exact_undo():
    todo = bm.grant_steps("/var/lib/sage/body", "sage-01", "dp")
    do = [" ".join(c) for st in todo for c in st["do"]]
    # The default names BOTH accounts (hub on #880): the being's files are new files it owns, and without the
    # operator's entry the cortex could not read the gaze the being writes. And on every directory (nomad).
    assert do == ["setfacl -R -m u:sage-01:rwX,m::rwX /var/lib/sage/body",
                  "setfacl -R -d -m u:sage-01:rwX,u:dp:rwX,m::rwX /var/lib/sage/body"]
    undo = [" ".join(c) for st in todo for c in st["undo"]]
    assert undo == ["setfacl -R -x u:sage-01 /var/lib/sage/body", "setfacl -R -d -x u:sage-01,u:dp /var/lib/sage/body"]
    assert not any("usermod" in c or "chgrp" in c or "chown" in c for c in do)      # no group of the operator's


def test_the_grant_refuses_a_link_an_unknown_account_and_a_directory_behind_a_closed_one(tmp_path):
    import pwd
    me = pwd.getpwuid(os.getuid()).pw_name
    real = tmp_path / "body"
    real.mkdir()
    os.symlink(real, tmp_path / "link")
    assert any("not a real directory" in w for w in bm.grant_refusals(str(tmp_path / "link"), me))
    assert any("no account named" in w for w in bm.grant_refusals(str(real), "no-such-account-here"))
    assert any("no account named no-such-operator" in w for w in bm.grant_refusals(str(real), me, "no-such-operator"))
    os.chmod(tmp_path, 0o750)                                             # an ancestor closed to others
    for have_setfacl in ("/usr/bin/setfacl", None):                       # the check does not depend on the tool
        import shutil
        real_which = shutil.which
        shutil.which = lambda name, _h=have_setfacl: _h
        try:
            why = bm.grant_refusals(str(real), me)
        finally:
            shutil.which = real_which
        assert any("is closed to others" in w and "Move the directory out" in w for w in why)
        assert any("setfacl is not installed" in w for w in why) == (have_setfacl is None)
    home = pwd.getpwuid(os.getuid()).pw_dir
    assert any("needs no grant there" in w for w in bm.grant_refusals(home, me))


def test_the_command_prints_and_changes_nothing_without_apply(tmp_path, capsys):
    import pwd
    me = pwd.getpwuid(os.getuid()).pw_name
    src, dst = _body(tmp_path), tmp_path / "var" / "body"
    assert bm.main(["move", "--from", str(src), "--to", str(dst), "--operator", me]) == 1      # no --stop
    assert "no --stop" in capsys.readouterr().out
    assert bm.main(["move", "--from", str(src), "--to", str(dst), "--operator", me, "--nothing-writes-it"]) == 0
    out = capsys.readouterr().out
    assert "Dry run: nothing changed" in out and f"mv -T {src} {dst}" in out and f"ln -sT {dst} {src}" in out
    assert src.is_dir() and not src.is_symlink() and not dst.exists()
    assert bm.main(["move", "--from", str(src)]) == 2
    assert bm.main(["grant", "--dir", str(src)]) == 2
    assert bm.main(["grant", "--dir", str(src), "--entity", me, "--operator", ""]) == 2      # the cortex's account is needed
    assert bm.main(["move", "--from", str(tmp_path / "absent"), "--to", str(dst), "--operator", me]) == 1
    assert "Not started. Nothing changed" in capsys.readouterr().out
