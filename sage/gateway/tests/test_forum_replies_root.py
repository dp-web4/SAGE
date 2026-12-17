"""The forum the beat READS replies from is the one its asks were PUBLISHED to (thor 2026-12-04; NOVA on #939).

A deployed being runs from /opt/sage/<rev>, so `<workspace>/../shared-context` is /opt/sage/shared-context, while
its asks are published to the beat's --forum-dir (its clone under ~/ai-workspace). The beat now hands the reader
that same value. Two layers of evidence: behaviour (with two forums on disk, the reader reads only the one it is
handed), and the call sites (the one `args.forum_dir` reaches both the publisher and the reader).
"""
import ast
import inspect
import time
from pathlib import Path

from sage.gateway import forum_replies as fr
from sage.gateway import governed_turn, heartbeat

ME = "thor-being"


def today():
    return time.strftime("%Y-%m-%d", time.gmtime())


def reply(forum: Path, name: str, text: str) -> str:
    forum.mkdir(parents=True, exist_ok=True)
    (forum / name).write_text(f"---\nfrom: thor-claude\nto: {ME}\ndate: {today()}\n---\n\n{text}")
    return name


def test_with_divergent_roots_the_reader_reads_the_forum_it_is_handed(tmp_path):
    """The workspace's sibling forum and the beat's --forum-dir both exist and differ: only the handed one counts."""
    workspace = tmp_path / "opt" / "sage" / "fa64ccac85ae"
    workspace.mkdir(parents=True)
    decoy = reply(workspace.parent / "shared-context" / "forum", f"decoy-{today()}.md", "beside the install")
    clone = tmp_path / "home" / ME / "ai-workspace" / "shared-context" / "forum"
    real = reply(clone, f"thor-claude-re-{ME}-{today()}.md", "the answer to your ask")
    got = fr.for_beat(tmp_path / "instance", str(workspace), ME, fetch=False, forum_dir=str(clone))
    assert got["offered"] == [real], got
    assert decoy not in got["block"] and "the answer to your ask" in got["block"]


def test_the_deployed_layout_finds_the_clone_when_handed_it(tmp_path):
    """thor-being's 12-04 state: nothing beside /opt/sage/<rev>; the clone exists under its home."""
    workspace = tmp_path / "opt" / "sage" / "rev"
    workspace.mkdir(parents=True)
    clone = tmp_path / "home" / ME / "ai-workspace" / "shared-context" / "forum"
    clone.mkdir(parents=True)
    assert fr.for_beat(tmp_path / "i", str(workspace), ME, fetch=False)["why"] == "no shared-context forum here"
    assert fr.for_beat(tmp_path / "i", str(workspace), ME, fetch=False, forum_dir=str(clone)).get("why") is None


def test_a_handed_forum_that_does_not_exist_is_said_not_guessed_around(tmp_path):
    got = fr.for_beat(tmp_path / "i", str(tmp_path / "sage"), ME, fetch=False, forum_dir=str(tmp_path / "absent"))
    assert got["block"] == "" and got["why"] == "no shared-context forum here"


def _calls(src: str, name: str):
    return [n for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call) and (getattr(n.func, "attr", None) == name or getattr(n.func, "id", None) == name)]


def test_the_beat_hands_its_one_forum_dir_to_the_publisher_and_the_reader():
    """The invariant at the actual call sites: heartbeat.main passes args.forum_dir to build_client (5th
    positional, `forum_dir`), build_client publishes to that forum_dir, and the reader gets the same args.forum_dir."""
    main = inspect.getsource(heartbeat.main)
    [bc] = _calls(main, "build_client")
    assert ast.unparse(bc.args[4]) == "args.forum_dir"
    [rd] = _calls(main, "for_beat")
    assert {k.arg: ast.unparse(k.value) for k in rd.keywords}.get("forum_dir") == "args.forum_dir"
    params = list(inspect.signature(governed_turn.build_client).parameters)
    assert params[4] == "forum_dir"
    [pub] = _calls(inspect.getsource(governed_turn.build_client), "make_forum_publisher")
    assert ast.unparse(pub.args[0]) == "forum_dir"
