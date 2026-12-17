"""A being under its own account imports a published copy of hestia's installed law, and only that law.

Thor, 2026-12-03: the first being cut over to its own uid had a ready socket and no readable law; every intent
failed closed on `gate.unreachable: No module named 'hestia_gate_core'` and readiness had read ready.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections import namedtuple

import pytest

from sage.gateway import entity_units as eu
from sage.gateway import publish_hestia_shared as law

PW = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")


def _installed(tmp_path, files=None):
    """A stand-in hestia home: shared -> shared.builds/<x>, as hestia's install leaves it."""
    home = tmp_path / "hestia-home"
    build = home / "shared.builds" / "abc"
    build.mkdir(parents=True)
    for name, text in (files or {law.CORE: "LAW = 1\n", "hestia_single_gate.py": "X = 2\n"}).items():
        (build / name).write_text(text)
    (build / "__pycache__").mkdir()
    (build / "__pycache__" / "junk.pyc").write_text("not law")
    os.symlink(build, home / "shared")
    return home


def test_publish_copies_the_installed_build_and_a_dry_run_changes_nothing(tmp_path):
    home, root, said = _installed(tmp_path), tmp_path / "pub" / "shared", []
    (tmp_path / "pub").mkdir(mode=0o755)
    inst = law.installed_dir(str(home))
    assert law.publish(inst, str(root), apply=False, say=said.append) == 0
    assert not root.exists() and "Dry run: nothing changed" in said[-1]
    assert law.compare(inst, str(root / "current")) == (False, f"nothing is published at {root / 'current'}")
    assert law.publish(inst, str(root), apply=True, say=said.append) == 0
    same, why = law.compare(inst, str(root / "current"))
    assert same and "2 files" in why
    cur = root / "current"
    assert os.path.islink(cur) and sorted(os.listdir(cur)) == ["hestia_gate_core.py", "hestia_single_gate.py"]
    assert (cur / law.CORE).read_text() == "LAW = 1\n" and oct((cur / law.CORE).stat().st_mode & 0o777) == "0o644"
    assert law.publish(inst, str(root), apply=True, say=said.append) == 0 and said[-1].startswith("nothing to do")


def test_a_new_installed_build_is_drift_until_published_and_then_current_flips(tmp_path):
    home, root = _installed(tmp_path), tmp_path / "pub" / "shared"
    (tmp_path / "pub").mkdir(mode=0o755)
    inst = law.installed_dir(str(home))
    law.publish(inst, str(root), apply=True, say=lambda s: None)
    first = os.readlink(root / "current")
    # hestia's deploy: a new build, one file changed, one gone, one new; the link flips
    new = home / "shared.builds" / "def"
    new.mkdir()
    (new / law.CORE).write_text("LAW = 2\n")
    (new / "hestia_new.py").write_text("N = 1\n")
    os.remove(home / "shared")
    os.symlink(new, home / "shared")
    inst = law.installed_dir(str(home))
    same, why = law.compare(inst, str(root / "current"))
    assert not same and "1 missing (hestia_new.py)" in why and "not in the installed law (hestia_single_gate.py)" in why
    assert "1 different (hestia_gate_core.py)" in why
    assert law.main(["--hestia-home", str(home), "--root", str(root), "--check"]) == 1
    assert law.publish(inst, str(root), apply=True, say=lambda s: None) == 0
    assert os.readlink(root / "current") != first and law.compare(inst, str(root / "current"))[0]
    assert sorted(os.listdir(root / "current")) == ["hestia_gate_core.py", "hestia_new.py"]     # the gone file is gone
    assert law.main(["--hestia-home", str(home), "--root", str(root), "--check"]) == 0


def test_it_refuses_a_place_others_can_write_and_a_home_with_no_law(tmp_path):
    home, said = _installed(tmp_path), []
    open_parent = tmp_path / "open"
    open_parent.mkdir()
    os.chmod(open_parent, 0o777)
    assert law.publish(law.installed_dir(str(home)), str(open_parent / "shared"), True, said.append) == 1
    assert "writable by another account" in said[-1] and not (open_parent / "shared").exists()
    empty = tmp_path / "empty-home"
    (empty / "shared").mkdir(parents=True)
    assert law.publish(law.installed_dir(str(empty)), str(tmp_path / "x"), True, said.append) == 1
    assert "no installed law" in said[-1]


def test_the_published_copy_imports_as_the_law_with_only_that_variable_set(tmp_path):
    """What the being's unit does: HESTIA_SHARED_DIR and nothing else, and the gate client's own resolver."""
    home, root = _installed(tmp_path), tmp_path / "pub" / "shared"
    (tmp_path / "pub").mkdir(mode=0o755)
    law.publish(law.installed_dir(str(home)), str(root), apply=True, say=lambda s: None)
    code = ("import sys; from sage.gateway.being_gate_client import _resolve_hestia_shared as r; d = r(); "
            "sys.path.insert(0, d); import hestia_gate_core as c; print(d, c.LAW, c.__file__)")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "nobody-home"), "HESTIA_SHARED_DIR": str(root / "current"),
           "PYTHONPATH": os.getcwd()}
    out = subprocess.run([sys.executable, "-B", "-c", code], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split()[0] == str(root / "current") and out.stdout.split()[1] == "1"


def _lay(tmp_path, **kw):
    acct = PW("widget-01", os.getuid(), "", str(tmp_path / "home" / "widget-01"))
    return eu.layout(acct, "widget-being", "m:4b", "", code=str(tmp_path / "opt"), machine="host", no_body=True, **kw)


def test_the_units_name_the_law_and_readiness_asks_for_it(tmp_path, monkeypatch):
    home, root = _installed(tmp_path), tmp_path / "pub" / "shared"
    (tmp_path / "pub").mkdir(mode=0o755)
    monkeypatch.setenv("HESTIA_HOME", str(home))
    sock = str(tmp_path / "hestia.sock")
    rows = {r["what"]: r for r in eu.readiness(_lay(tmp_path, hestia_socket=sock))}
    assert not rows[eu.LAW_ROW]["ok"] and "gate.unreachable" in rows[eu.LAW_ROW]["why"]     # a socket and no law: blocked
    assert eu.LAW_ROW not in {r["what"] for r in eu.readiness(_lay(tmp_path))}              # neither named: as before
    assert "HESTIA_SHARED_DIR" not in "".join(eu.render(_lay(tmp_path, hestia_socket=sock)).values())

    lay = _lay(tmp_path, hestia_socket=sock, hestia_shared=str(root / "current"))
    assert any(f"HESTIA_SHARED_DIR={root / 'current'}\n" in t for t in eu.render(lay).values())
    rows = {r["what"]: r for r in eu.readiness(lay)}
    assert not rows[eu.LAW_ROW]["ok"] and eu.LAW_SAME_ROW not in rows                         # named, not published yet
    law.publish(law.installed_dir(str(home)), str(root), apply=True, say=lambda s: None)
    rows = {r["what"]: r for r in eu.readiness(lay)}
    assert rows[eu.LAW_ROW]["ok"] and rows[eu.LAW_SAME_ROW]["ok"]
    (home / "shared" / law.CORE).write_text("LAW = 3\n")                                    # the installed law moves on
    rows = {r["what"]: r for r in eu.readiness(lay)}
    assert rows[eu.LAW_ROW]["ok"] and not rows[eu.LAW_SAME_ROW]["ok"] and "1 different" in rows[eu.LAW_SAME_ROW]["why"]



def test_under_a_restrictive_umask_the_build_is_still_open_to_read_and_closed_to_write(tmp_path):
    """thor-codex on the first revision: under umask 077 publish returned 0 and compare was true, with the build
    directory at 0700, which the being cannot traverse."""
    home, root = _installed(tmp_path), tmp_path / "pub" / "shared"
    (tmp_path / "pub").mkdir(mode=0o755)
    old = os.umask(0o077)
    try:
        assert law.publish(law.installed_dir(str(home)), str(root), apply=True, say=lambda s: None) == 0
    finally:
        os.umask(old)
    build = os.path.realpath(root / "current")
    for d in (root, root / "builds", build):
        assert os.stat(d).st_mode & 0o777 == 0o755, d
    assert all(os.stat(os.path.join(build, n)).st_mode & 0o777 == 0o644 for n in os.listdir(build))
    assert law.protection(str(root / "current"), os.geteuid()) == (True, "")


def test_right_bytes_with_wrong_modes_are_not_done_and_apply_repairs_them(tmp_path):
    home, root, said = _installed(tmp_path), tmp_path / "pub" / "shared", []
    (tmp_path / "pub").mkdir(mode=0o755)
    inst = law.installed_dir(str(home))
    law.publish(inst, str(root), apply=True, say=lambda s: None)
    build = os.path.realpath(root / "current")
    for breakage, word in ((lambda: os.chmod(build, 0o700), "cannot be read and traversed"),
                           (lambda: os.chmod(build, 0o777), "writable by group or other"),
                           (lambda: os.chmod(os.path.join(build, law.CORE), 0o600), "cannot be read by other accounts"),
                           (lambda: os.chmod(os.path.join(build, law.CORE), 0o666), "writable by group or other"),
                           (lambda: os.chmod(root / "builds", 0o775), "writable by group or other")):
        breakage()
        assert law.compare(inst, str(root / "current"))[0]                   # the bytes still match
        ok, why = law.protection(str(root / "current"), os.geteuid())
        assert not ok and word in why, why
        assert law.main(["--hestia-home", str(home), "--root", str(root), "--check"]) == 1
        said.clear()
        assert law.publish(inst, str(root), apply=False, say=said.append) == 0   # the dry run says so, changes nothing
        assert word in said[-2] and "Dry run" in said[-1]
        assert not law.protection(str(root / "current"), os.geteuid())[0]
        assert law.publish(inst, str(root), apply=True, say=said.append) == 0    # apply puts it back
        assert law.protection(str(root / "current"), os.geteuid()) == (True, "") and "checked" in said[-1]
        assert law.main(["--hestia-home", str(home), "--root", str(root), "--check"]) == 0


def test_a_link_that_leaves_the_builds_directory_is_not_the_law(tmp_path):
    home, root = _installed(tmp_path), tmp_path / "pub" / "shared"
    (tmp_path / "pub").mkdir(mode=0o755)
    inst = law.installed_dir(str(home))
    law.publish(inst, str(root), apply=True, say=lambda s: None)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o755)
    for n in os.listdir(root / "current"):
        (elsewhere / n).write_bytes((root / "current" / n).read_bytes())
    os.remove(root / "current")
    os.symlink(elsewhere, root / "current")
    assert law.compare(inst, str(root / "current"))[0]
    ok, why = law.protection(str(root / "current"), os.geteuid())
    assert not ok and "points outside" in why


def test_readiness_refuses_matching_bytes_behind_a_closed_or_writable_build(tmp_path, monkeypatch):
    home, root = _installed(tmp_path), tmp_path / "pub" / "shared"
    (tmp_path / "pub").mkdir(mode=0o755)
    monkeypatch.setenv("HESTIA_HOME", str(home))
    law.publish(law.installed_dir(str(home)), str(root), apply=True, say=lambda s: None)
    lay = _lay(tmp_path, hestia_socket=str(tmp_path / "hestia.sock"), hestia_shared=str(root / "current"))
    os.chmod(os.path.realpath(root / "current"), 0o777)
    rows = {r["what"]: r for r in eu.readiness(lay)}
    assert not rows[eu.LAW_SAME_ROW]["ok"] and "writable by group or other" in rows[eu.LAW_SAME_ROW]["why"]


@pytest.mark.parametrize("selection", ["explicit", "environment", "default", "relative", "tilde"])
def test_generated_units_keep_the_selected_home_when_the_service_environment_changes(tmp_path, monkeypatch,
                                                                                     capsys, selection):
    operator = tmp_path / "operator"
    monkeypatch.setenv("HOME", str(operator))
    monkeypatch.setenv("HESTIA_HOME", str(tmp_path / "other-home"))
    monkeypatch.chdir(tmp_path)
    if selection == "explicit":
        home, args = tmp_path / "explicit-home", ["--hestia-home", str(tmp_path / "explicit-home")]
    elif selection == "environment":
        home, args = tmp_path / "environment-home", []
        monkeypatch.setenv("HESTIA_HOME", str(home))
    elif selection == "default":
        home, args = operator / ".hestia", []
        monkeypatch.delenv("HESTIA_HOME")
    elif selection == "relative":
        home, args = tmp_path / "relative-home", ["--hestia-home", "relative-home"]
    else:
        home, args = operator / "tilde-home", ["--hestia-home", "~/tilde-home"]
    build = home / "shared.builds" / "abc"
    build.mkdir(parents=True)
    (build / law.CORE).write_text("LAW = 1\n")
    os.symlink(build, home / "shared")
    root = tmp_path / "pub" / "shared"
    root.parent.mkdir(mode=0o755)

    assert law.main([*args, "--root", str(root), "--print-unit"]) == 0
    rendered = capsys.readouterr().out
    watches = [line for line in rendered.splitlines() if line.startswith("PathChanged=")]
    assert watches == [f"PathChanged={home}/shared", f"PathChanged={home}/shared.builds"]
    assert str(build) not in rendered                       # watch the mutable link, not today's active digest
    command = next(line.removeprefix("ExecStart=") for line in rendered.splitlines()
                   if line.startswith("ExecStart="))
    argv = shlex.split(command)
    assert argv[argv.index("--hestia-home") + 1] == str(home)
    # Execute only the generated publisher command, in a disposable filesystem; no unit is installed or started.
    env = {**os.environ, "HESTIA_HOME": str(tmp_path / "conflicting-runtime-home")}
    result = subprocess.run(argv, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert law.compare(str(build), str(root / "current"))[0]


@pytest.mark.parametrize("name", ["home with spaces", "home-%n"])
def test_generated_units_refuse_paths_that_systemd_would_reinterpret(tmp_path, capsys, name):
    assert law.main(["--hestia-home", str(tmp_path / name), "--print-unit"]) == 2
    output = capsys.readouterr()
    assert output.out == "" and "refused" in output.err and "--hestia-home" in output.err


@pytest.mark.parametrize("kind", ["matching-symlink", "dangling-symlink", "regular-file"])
def test_publish_refuses_a_non_directory_digest_before_changing_any_target(tmp_path, kind):
    home = _installed(tmp_path)
    inst = law.installed_dir(str(home))
    root = tmp_path / "pub" / "shared"
    builds = root / "builds"
    builds.mkdir(parents=True)
    dest = builds / law.build_id(law.digests(inst))
    external = tmp_path / "external"
    external.mkdir(mode=0o700)
    contents = {}
    for name in law.digests(inst):
        contents[name] = (home / "shared" / name).read_bytes()
        (external / name).write_bytes(contents[name])
        os.chmod(external / name, 0o600)
    os.chmod(external, 0o700)
    if kind == "matching-symlink":
        os.symlink(external, dest)
    elif kind == "dangling-symlink":
        os.symlink(tmp_path / "absent", dest)
    else:
        dest.write_text("leave this file alone\n")
    said = []

    assert law.publish(inst, str(root), apply=True, say=said.append) == 1
    assert os.stat(external).st_mode & 0o777 == 0o700
    for name, content in contents.items():
        assert os.stat(external / name).st_mode & 0o777 == 0o600
        assert (external / name).read_bytes() == content
    assert "refused" in said[-1] and "directory" in said[-1]
    assert not os.path.lexists(root / "current")
    assert sorted(os.listdir(builds)) == [dest.name]         # no staged replacement or renamed original
    if kind == "regular-file":
        assert dest.read_text() == "leave this file alone\n"
    else:
        assert dest.is_symlink()
        assert os.readlink(dest) == str(external if kind == "matching-symlink" else tmp_path / "absent")


def test_a_being_on_the_socket_is_told_where_hestias_endpoint_is(tmp_path):
    """Thor, 2026-12-03: socket ready, law importable, and every act `gate.degraded`: hestia's own gate takes the
    daemon's URL from HESTIA_ENDPOINT or from a file under a hestia home the being's account does not have."""
    from sage.gateway import hestia_witness
    assert eu.HESTIA_ENDPOINT == hestia_witness._ENDPOINT                 # one URL, written in two places
    line, sock, shared = "HESTIA_ENDPOINT=", str(tmp_path / "hestia.sock"), str(tmp_path / "pub" / "current")
    assert line not in "".join(eu.render(_lay(tmp_path, hestia_socket=sock)).values())     # not named: bytes as before
    rows = {r["what"]: r for r in eu.readiness(_lay(tmp_path, hestia_socket=sock))}
    assert eu.ENDPOINT_ROW not in rows                                    # no law named: the law row already blocks
    rows = {r["what"]: r for r in eu.readiness(_lay(tmp_path, hestia_socket=sock, hestia_shared=shared))}
    assert not rows[eu.ENDPOINT_ROW]["ok"] and "gate.degraded" in rows[eu.ENDPOINT_ROW]["why"]
    lay = _lay(tmp_path, hestia_socket=sock, hestia_shared=shared, hestia_endpoint=eu.HESTIA_ENDPOINT)
    units = eu.render(lay)
    named = {n for n, t in units.items() if f"HESTIA_SOCKET={sock}\n" in t}
    assert named and all(f"{line}{eu.HESTIA_ENDPOINT}\n" in units[n] for n in named)
    assert not [n for n, t in units.items() if line in t and n not in named]
    assert {r["what"]: r for r in eu.readiness(lay)}[eu.ENDPOINT_ROW]["ok"]


@pytest.mark.parametrize("bad", [
    "127.0.0.1:7711/mcp", "http://h/m cp", "http://h/%h",
    "http://", "http:///mcp", "http://:7711/mcp", "http://localhost:bad/mcp",
    "http://localhost:65536/mcp", "http://localhost:-1/mcp", "http://[::1/mcp", "http://[not-ipv6]/mcp",
])
def test_an_invalid_or_unit_special_endpoint_is_refused(bad, capsys):
    rc = eu.main(["render", "--instance", "/i", "--member", "w", "--model", "m", "--no-body", "--hestia-endpoint", bad])
    assert rc == 2 and "--hestia-endpoint" in capsys.readouterr().err


@pytest.mark.parametrize("endpoint, socket_named", [
    ("http://127.0.0.1:7711/mcp", True),
    ("http://daemon.example:8811/custom/mcp?mode=review&v=1", True),
    ("http://[::1]:7711/custom/mcp?mode=review", True),
    ("https://daemon.example/custom/mcp?mode=review", False),
])
def test_a_valid_endpoint_reaches_both_render_and_cutover(tmp_path, monkeypatch, capsys, endpoint, socket_named):
    import pwd
    from sage.gateway import entity_cutover as ec
    old = tmp_path / "old-instance"
    old.mkdir()
    acct = PW("fixture-being", 21001, "", str(tmp_path / "being"))
    monkeypatch.setattr(eu.ea, "instance_lct", lambda path: "lct:fixture")
    monkeypatch.setattr(eu.ea, "find_account", lambda lct: acct)
    args = ["--instance", str(old), "--member", "fixture-being", "--model", "fake:4b", "--no-body",
            "--hestia-shared", str(tmp_path / "published" / "current"), "--hestia-endpoint", endpoint]
    if socket_named:
        args += ["--hestia-socket", str(tmp_path / "hestia.sock")]
    assert eu.main(["render", *args]) == 0
    output = capsys.readouterr()
    assert not output.err and f"HESTIA_ENDPOINT={endpoint}\n" in output.out

    # Exercise the cutover's public parser and layout without touching accounts, services, or files.
    lays = []
    monkeypatch.setattr(pwd, "getpwnam", lambda name: namedtuple("Op", "pw_uid pw_gid pw_dir")(21002, 21002, "/home/op"))
    monkeypatch.setattr(ec, "_beat_state", lambda operator, unit: "inactive")
    monkeypatch.setattr(eu, "readiness", lambda lay: lays.append(lay) or [])
    # #924: hestia is asked which grants follow the being; here, one would.
    monkeypatch.setattr(ec, "grant_plan", lambda cmd, member, old, dest, **kw: {"matched": 1, "moved": []})
    assert ec.main([*args, "--operator", "fixture-operator", "--record-still-in-home"]) == 0
    assert not capsys.readouterr().err
    assert len(lays) == 1 and lays[0]["hestia_endpoint"] == endpoint
    assert f"HESTIA_ENDPOINT={endpoint}\n" in eu.render(lays[0])[lays[0]["env_file"]]


@pytest.mark.parametrize("entrypoint", ["render", "cutover"])
def test_a_named_socket_requires_an_http_endpoint(entrypoint, capsys):
    from sage.gateway import entity_cutover as ec
    args = ["--instance", "/i", "--member", "w", "--model", "m", "--no-body",
            "--hestia-socket", "/hestia.sock", "--hestia-endpoint", "https://daemon.example/mcp"]
    rc = eu.main(["render", *args]) if entrypoint == "render" else ec.main([*args, "--operator", "op"])
    err = capsys.readouterr().err
    assert rc == 2 and "--hestia-socket" in err and "http://" in err


def _stub_hestia(sock_path, mcp_path="/mcp"):
    """A unix-socket listener that answers MCP initialize on one path and 404 elsewhere."""
    import json
    import socketserver
    import threading
    from http.server import BaseHTTPRequestHandler

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            ok = self.path == mcp_path
            out = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}}).encode() if ok else b"no"
            self.send_response(200 if ok else 404)
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(out)

        def address_string(self):
            return "unix"

        def log_message(self, *a):
            pass

    class S(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    srv = S(sock_path, H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_a_named_endpoint_is_tried_and_the_beings_own_reach_is_said_to_be_unknown(tmp_path):
    """codex on #914: a nonempty URL passed the row, and readiness calls passing rows reachable. A wrong path, no
    listener and the being's identity at the daemon are three different things a name does not show."""
    sock, shared = str(tmp_path / "h.sock"), str(tmp_path / "pub" / "current")
    def rows(endpoint):
        lay = _lay(tmp_path, hestia_socket=sock, hestia_shared=shared, hestia_endpoint=endpoint)
        return {r["what"]: r for r in eu.readiness(lay)}, eu.describe(eu.readiness(lay))

    r, _ = rows("http://127.0.0.1:7711/mcp")                              # named, and nothing listens
    assert r[eu.ENDPOINT_ROW]["ok"] and not r[eu.ENDPOINT_ANSWERS_ROW]["ok"]
    assert "no answer" in r[eu.ENDPOINT_ANSWERS_ROW]["why"]
    srv = _stub_hestia(sock)
    try:
        r, said = rows("http://127.0.0.1:7711/wrong")                     # a valid URL with the wrong path
        assert r[eu.ENDPOINT_ROW]["ok"] and not r[eu.ENDPOINT_ANSWERS_ROW]["ok"]
        assert "HTTP 404" in r[eu.ENDPOINT_ANSWERS_ROW]["why"]
        r, said = rows("http://127.0.0.1:1/mcp")                          # right path; the port is not used on a socket
        assert r[eu.ENDPOINT_ANSWERS_ROW]["ok"], r[eu.ENDPOINT_ANSWERS_ROW]
        assert r[eu.GATE_AS_BEING_ROW].get("unknown") and "UNKNOWN  " + eu.GATE_AS_BEING_ROW in said
        assert "ok       " + eu.GATE_AS_BEING_ROW not in said and "All " not in said.splitlines()[-1]
        # not root here, so the home-grant row (asked as the being) is UNKNOWN too; both are counted
        assert r[eu.HOME_GRANT_ROW].get("unknown") and "2 unknown" in said.splitlines()[-1]
        only = [x for x in eu.readiness(_lay(tmp_path, hestia_socket=sock, hestia_shared=shared,
                                             hestia_endpoint="http://127.0.0.1:1/mcp")) if x["ok"]]
        assert "UNKNOWN, not shown" in eu.describe(only).splitlines()[-1]  # nothing blocked: still not "All reachable"
    finally:
        srv.shutdown()
    assert eu.hestia_answers("http://127.0.0.1:1/mcp", str(tmp_path / "absent.sock"))[0] is False   # no TCP fallback


def test_readiness_without_an_endpoint_says_what_it_said_before(tmp_path):
    said = eu.describe(eu.readiness(_lay(tmp_path)))
    assert "UNKNOWN" not in said and (said.splitlines()[-1].endswith("blocked.") or "All " in said.splitlines()[-1])
