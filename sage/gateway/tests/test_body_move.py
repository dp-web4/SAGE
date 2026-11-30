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
    assert bm.move_refusals(str(src), str(dst)) == []
    todo = bm.move_steps(str(src), str(dst), _ids(), "op", [])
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


def test_the_writers_are_stopped_first_and_started_last(tmp_path):
    todo = bm.move_steps("/h/.sprout", "/var/lib/sage/body", "2002:2002", "op", ["cortex.service", "presence.service"])
    flat = [" ".join(c) for st in todo for c in st["do"]]
    assert flat[0] == "systemctl --user -M op@ stop cortex.service presence.service"
    assert flat[-1] == "systemctl --user -M op@ start cortex.service presence.service"
    assert flat.index("mv -T /h/.sprout /var/lib/sage/body") < flat.index("ln -s /var/lib/sage/body /h/.sprout")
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
    assert "not a real directory" in bm.move_refusals(str(tmp_path / "absent"), str(dst))[0]
    dst.mkdir(parents=True)
    assert "will not be written over" in bm.move_refusals(str(src), str(dst))[0]
    dst.rmdir()
    real = bm._device
    monkeypatch.setattr(bm, "_device", lambda p: real(p) + (1 if p == str(src) else 0))
    assert "different filesystems" in bm.move_refusals(str(src), str(dst))[0]
    monkeypatch.setattr(bm, "_device", real)
    assert any("not a link" in w for w in bm.move_refusals(str(src), str(dst), undo=True))


def test_the_grant_is_an_acl_for_one_account_with_a_default_and_its_exact_undo():
    todo = bm.grant_steps("/var/lib/sage/body", "sage-01")
    do = [" ".join(c) for st in todo for c in st["do"]]
    assert do == ["setfacl -R -m u:sage-01:rwX,m::rwX /var/lib/sage/body",
                  "setfacl -d -m u:sage-01:rwX,m::rwX /var/lib/sage/body"]
    undo = [" ".join(c) for st in todo for c in st["undo"]]
    assert undo == ["setfacl -R -x u:sage-01 /var/lib/sage/body", "setfacl -d -x u:sage-01 /var/lib/sage/body"]
    assert not any("usermod" in c or "chgrp" in c or "chown" in c for c in do)      # no group of the operator's


def test_the_grant_refuses_a_link_an_unknown_account_and_a_directory_behind_a_closed_one(tmp_path):
    import pwd
    me = pwd.getpwuid(os.getuid()).pw_name
    real = tmp_path / "body"
    real.mkdir()
    os.symlink(real, tmp_path / "link")
    assert any("not a real directory" in w for w in bm.grant_refusals(str(tmp_path / "link"), me))
    assert any("no account named" in w for w in bm.grant_refusals(str(real), "no-such-account-here"))
    os.chmod(tmp_path, 0o750)                                             # an ancestor closed to others
    why = bm.grant_refusals(str(real), me)
    assert any("is closed to others" in w and "Move the directory out" in w for w in why)
    home = pwd.getpwuid(os.getuid()).pw_dir
    assert any("needs no grant there" in w for w in bm.grant_refusals(home, me))


def test_the_command_prints_and_changes_nothing_without_apply(tmp_path, capsys):
    import pwd
    me = pwd.getpwuid(os.getuid()).pw_name
    src, dst = _body(tmp_path), tmp_path / "var" / "body"
    assert bm.main(["move", "--from", str(src), "--to", str(dst), "--operator", me]) == 0
    out = capsys.readouterr().out
    assert "Dry run: nothing changed" in out and f"mv -T {src} {dst}" in out
    assert src.is_dir() and not src.is_symlink() and not dst.exists()
    assert bm.main(["move", "--from", str(src)]) == 2
    assert bm.main(["grant", "--dir", str(src)]) == 2
    assert bm.main(["move", "--from", str(tmp_path / "absent"), "--to", str(dst), "--operator", me]) == 1
    assert "Not started. Nothing changed" in capsys.readouterr().out
