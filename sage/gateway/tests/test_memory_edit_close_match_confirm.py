"""memory_edit offers the closest span as a diff with a token, and applies it only on confirm.

Fleet vitality diagnostic, 2026-12-30 (cause 2): 11,914 memory_edit calls failed on text mismatch in
December, 6.2% of every act; at least one in 68% of cbp-being's beats and 61% of sprout-being's. The
kinds: old not in the file, old there more than once, old stopping mid-line, new identical to old.
"""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway.being_gate_client import BeingIntent, ollama_tools  # noqa: E402
from sage.gateway import reference_f1a as rf  # noqa: E402
from sage.gateway.reference_f1a import ReferenceF1aDispatcher  # noqa: E402

ALLOW = SimpleNamespace(decision="allow", rule="", reason="ok", innate=False, stage="local-law")

SRC = (
    "def train(model, data):\n"
    "    for batch in data:\n"
    "        loss = model.step(batch)\n"
    "        print(loss)\n"
    "    return model\n"
)


def _disp(src=SRC, name="t.py"):
    root = Path(tempfile.mkdtemp(prefix="edit-close-match-"))
    (root / "scratch").mkdir()
    f = root / "scratch" / name
    f.write_text(src)
    return ReferenceF1aDispatcher(memory_root=root), f


def _edit(d, **args):
    return d(BeingIntent("memory_edit", dict(args)), ALLOW)


def _token(msg):
    import re
    m = re.search(r'confirm "([0-9a-f]{6})"', msg)
    assert m, msg
    return m.group(1)


def test_a_lost_indent_is_offered_as_a_diff_and_applies_only_on_confirm():
    d, f = _disp()
    # the small-model miss: the line recalled without its indentation, and new likewise
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    assert env.ok is False and "that text is not in" in env.error, env
    assert f.read_text() == SRC, "nothing fuzzy lands unconfirmed"
    assert "closest text is line 3" in env.error, env.error
    assert "- 3|         loss = model.step(batch)\n" in env.error, env.error
    assert "+ 3|         loss = model.step(batch) * 0.5\n" in env.error, env.error
    tok = _token(env.error)
    # the same call again, with confirm added
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5",
                confirm=tok)
    assert env.ok is True, env
    assert "applied the diff you confirmed" in env.result, env.result
    # the indentation old left out is put back on new
    assert f.read_text() == SRC.replace("        loss = model.step(batch)\n",
                                        "        loss = model.step(batch) * 0.5\n")
    # a token is used once
    env = _edit(d, path="scratch/t.py", new="loss = model.step(batch) * 0.5", confirm=tok)
    assert env.ok is False and "no proposed memory_edit carries the token" in env.error, env


def test_a_multiline_recall_is_offered_as_its_whole_lines():
    d, f = _disp()
    old = "    for batch in data:\n        loss = model.step(batch)\n        print (loss)\n"
    new = "    for batch in data:\n        loss = model.step(batch)\n        print(float(loss))\n"
    env = _edit(d, path="scratch/t.py", old=old, new=new)
    assert env.ok is False and "lines 2-4" in env.error, env.error
    env = _edit(d, path="scratch/t.py", new=new, confirm=_token(env.error))
    assert env.ok is True, env
    assert f.read_text() == SRC.replace("print(loss)", "print(float(loss))")


def test_equally_close_places_are_listed_with_line_numbers_and_none_is_picked():
    src = "a = 1\nvalue = compute(x)\nb = 2\nvalue = compute(x)\nc = 3\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old="value  =  compute(x)", new="value = compute(y)")
    assert env.ok is False and "2 places read equally close" in env.error, env.error
    assert "line 2 (confirm" in env.error and "line 4 (confirm" in env.error, env.error
    assert f.read_text() == src
    import re
    toks = re.findall(r'line (\d) \(confirm "([0-9a-f]{6})"\)', env.error)
    assert len(toks) == 2 and toks[0][1] != toks[1][1]
    env = _edit(d, path="scratch/t.py", new="value = compute(y)", confirm=dict(toks)["4"])
    assert env.ok is True, env
    assert f.read_text() == "a = 1\nvalue = compute(x)\nb = 2\nvalue = compute(y)\nc = 3\n"


def test_a_token_is_refused_once_the_file_has_changed():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    tok = _token(env.error)
    f.write_text(SRC + "# a later append\n")
    env = _edit(d, path="scratch/t.py", new="loss = model.step(batch) * 0.5", confirm=tok)
    assert env.ok is False and "has changed since the token" in env.error, env
    assert f.read_text() == SRC + "# a later append\n"


def test_a_token_with_a_different_new_or_path_is_refused():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    tok = _token(env.error)
    env = _edit(d, path="scratch/t.py", new="something else", confirm=tok)
    assert env.ok is False and "not the one the token" in env.error, env
    env = _edit(d, path="scratch/other.py", new="loss = model.step(batch) * 0.5", confirm=tok)
    assert env.ok is False and "is for 'scratch/t.py'" in env.error, env
    assert f.read_text() == SRC


def test_nothing_close_offers_no_token():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="import completely_unrelated_module", new="x")
    assert env.ok is False and "that text is not in" in env.error
    assert "confirm" not in env.error, env.error


def test_the_exact_path_is_unchanged_and_keeps_no_proposal():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="        print(loss)", new="        print(loss, flush=True)")
    assert env.ok is True and "replaced 1 occurrence, on line 4" in env.result, env
    assert f.read_text() == SRC.replace("print(loss)", "print(loss, flush=True)")
    assert not (d.memory_root / rf.EDIT_PENDING).exists()


def test_a_copy_found_twice_gets_a_token_per_copy():
    src = "x = 1\nreturn self.proj(x)\ny = 2\nreturn self.proj(x)\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old="return self.proj(x)", new="return self.proj(x) + 1")
    assert env.ok is False and "appears 2 times" in env.error and "start_line" in env.error, env.error
    import re
    toks = dict(re.findall(r'copy on line (\d) \(confirm "([0-9a-f]{6})"\)', env.error))
    assert set(toks) == {"2", "4"}, env.error
    env = _edit(d, path="scratch/t.py", old="return self.proj(x)", new="return self.proj(x) + 1",
                confirm=toks["2"])
    assert env.ok is True, env
    assert f.read_text() == "x = 1\nreturn self.proj(x) + 1\ny = 2\nreturn self.proj(x)\n"


def test_old_stopping_mid_line_offers_the_whole_line():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="        loss = model.st",
                new="        loss = model.step(batch)")
    assert env.ok is False and "stops in the middle of line 3" in env.error, env.error
    assert f.read_text() == SRC
    env = _edit(d, path="scratch/t.py", old="        loss = model.st",
                new="        loss = model.step(batch)", confirm=_token(env.error))
    # the whole line replaced by new is the file as it was: said, not written
    assert env.ok is False and "identical" in env.error, env


def test_old_stopping_mid_line_confirm_lands_the_whole_line():
    # a multi-line old cut mid-line (a read cut by the window), new the whole intended text
    d, f = _disp()
    old ="    for batch in data:\n        loss = model.st"
    new = "    for batch in data:\n        loss = model.forward(batch)"
    env = _edit(d, path="scratch/t.py", old=old, new=new)
    assert env.ok is False and "stops in the middle of line 3" in env.error, env.error
    env = _edit(d, path="scratch/t.py", old=old, new=new, confirm=_token(env.error))
    assert env.ok is True, env
    assert f.read_text() == SRC.replace("model.step(batch)", "model.forward(batch)")


def test_new_identical_to_old_is_said_plainly():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="print( loss )", new="print( loss )")
    assert env.ok is False and "identical to your old text" in env.error and "no-op" in env.error, env
    assert "confirm" not in env.error


def test_the_pending_record_is_not_a_being_write_target():
    d, f = _disp()
    env = d(BeingIntent("memory_write", {"path": rf.EDIT_PENDING, "content": "[]"}), ALLOW)
    assert env.ok is False and "changed only by memory_edit" in env.error, env


def test_confirm_is_a_declared_parameter():
    spec = next(t for t in ollama_tools(["memory_edit"]))
    assert "confirm" in spec["function"]["parameters"]["properties"]
    assert spec["function"]["parameters"]["required"] == ["path", "new"]


def test_a_stored_token_survives_a_new_dispatcher():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    tok = _token(env.error)
    recs = json.loads((d.memory_root / rf.EDIT_PENDING).read_text())
    assert [r["token"] for r in recs] == [tok]
    d2 = ReferenceF1aDispatcher(memory_root=d.memory_root)   # the next beat
    env = _edit(d2, path="scratch/t.py", new="loss = model.step(batch) * 0.5", confirm=tok)
    assert env.ok is True, env


def test_a_def_or_assignment_is_offered_only_where_its_name_is():
    # cbp-being 10-08 / 10-12: difflib weighs shared arguments over the name, and the wrong line was edited
    src = "def create_decoder(latent_dim: int = 100):\n    pass\n\n\ndef main():\n    pass\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old="def main(latent_dim: int = 100):", new="def main():")
    assert env.ok is False and "confirm" not in env.error and "create_decoder" not in env.error, env.error
    src = "projected = proj(w_true, A)\nprojected_modified = proj(w_with_outside, A)\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old="projected_modified  = proj(A, w_with_outside)", new="x = 1")
    assert "closest text is line 2" in env.error and "line 1 (" not in env.error, env.error


def test_confirm_without_path_is_refused_so_the_gate_judges_the_write_when_it_lands():
    # nomad-claude on #1058: the gate reads path_args=("path",) on the confirm call; without path, the write
    # would be judged only at offer time, and a token lives 24 h
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    tok = _token(env.error)
    env = _edit(d, confirm=tok)
    assert env.ok is False and "confirm needs path as well" in env.error and "'scratch/t.py'" in env.error, env
    assert f.read_text() == SRC
    # the token is not spent by the refusal: the same call with path lands
    env = _edit(d, path="scratch/t.py", new="loss = model.step(batch) * 0.5", confirm=tok)
    assert env.ok is True, env


# -- Nova's HOLD on #1058 at 327ada33: a token only for a diff shown whole, bound to the file's bytes --

LONG = "note = '" + "the long line goes on " * 14 + "end'"      # over EDIT_SHOWN_CHARS


def test_a_long_line_diff_is_marked_cut_and_gets_no_token():
    assert len(LONG) > rf.EDIT_SHOWN_CHARS
    src = "a = 1\n" + LONG + "\nb = 2\n"
    d, f = _disp(src)
    old = LONG.replace("note = ", "note  =  ")
    new = LONG.replace("end'", "END'")
    env = _edit(d, path="scratch/t.py", old=old, new=new)
    assert env.ok is False and "closest text is line 2" in env.error, env.error
    assert "[CUT:" in env.error and "more characters not shown" in env.error, env.error
    assert "confirm \"" not in env.error and "applies exactly this diff" not in env.error, env.error
    assert "no confirm token is given for it" in env.error, env.error
    assert "start_line 2, end_line 2" in env.error, env.error
    assert f.read_text() == src
    assert not (d.memory_root / rf.EDIT_PENDING).exists(), "a cut preview keeps no proposal"


def test_a_diff_past_the_line_cap_is_marked_cut_and_gets_no_token():
    body = "".join(f"    step_{k} = run(k={k})\n" for k in range(rf.EDIT_SHOWN_LINES + 4))
    src = "def pipeline():\n" + body + "    return 0\n"
    d, f = _disp(src)
    old = "def pipeline():\n" + body.replace(" = run", "  =  run")
    new = "def pipeline():\n" + body.replace("run(", "run_fast(")
    env = _edit(d, path="scratch/t.py", old=old, new=new)
    assert env.ok is False and "closest text is lines 1-" in env.error, env.error
    assert "more lines not shown]" in env.error, env.error
    assert "confirm \"" not in env.error and "no confirm token is given for it" in env.error, env.error
    assert "start_line 1, end_line" in env.error, env.error
    assert f.read_text() == src


def test_a_cut_old_on_a_long_line_gets_no_token():
    src = "a = 1\n" + LONG + "\nb = 2\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old="a = 1\n" + LONG[:40], new="a = 1\n" + LONG.replace("end'", "END'"))
    assert env.ok is False and "stops in the middle of line 2" in env.error, env.error
    assert "[CUT:" in env.error and "confirm \"" not in env.error, env.error
    assert "start_line 1, end_line 2" in env.error, env.error
    assert f.read_text() == src


def test_a_copy_whose_diff_is_cut_gets_no_token():
    src = LONG + "\nx = 1\n" + LONG + "\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old=LONG, new=LONG + "  # changed")
    assert env.ok is False and "appears 2 times" in env.error, env.error
    assert "confirm \"" not in env.error, env.error
    assert f.read_text() == src


def test_a_byte_only_change_between_offer_and_confirm_makes_the_token_stale():
    # \r\n for \n: read_text reads both files as the same text, so a digest of the text would pass
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    tok = _token(env.error)
    f.write_bytes(SRC.replace("\n", "\r\n").encode())
    assert f.read_text() == SRC, "the decoded text is the same; only the bytes differ"
    env = _edit(d, path="scratch/t.py", new="loss = model.step(batch) * 0.5", confirm=tok)
    assert env.ok is False and "has changed since the token" in env.error, env
    assert f.read_bytes() == SRC.replace("\n", "\r\n").encode()


def test_a_replacement_character_swapped_for_a_bad_byte_makes_the_token_stale():
    # a literal U+FFFD on disk and an undecodable byte both read as U+FFFD with errors="replace"
    src = "label = 'x\ufffdy'\nvalue = compute(x)\n"
    d, f = _disp(src)
    env = _edit(d, path="scratch/t.py", old="value  =  compute(x)", new="value = compute(y)")
    tok = _token(env.error)
    f.write_bytes(src.encode().replace("\ufffd".encode(), b"\xff"))
    assert f.read_text(errors="replace") == src
    env = _edit(d, path="scratch/t.py", new="value = compute(y)", confirm=tok)
    assert env.ok is False and "has changed since the token" in env.error, env
    assert f.read_bytes() == src.encode().replace("\ufffd".encode(), b"\xff")


def test_a_file_that_is_not_clean_utf8_or_has_cr_endings_gets_no_token():
    for raw in ((SRC.replace("print(loss)", "print('\xff')").encode("latin-1")),
                SRC.replace("\n", "\r\n").encode()):
        d, f = _disp()
        f.write_bytes(raw)
        env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
        assert env.ok is False and "closest text is line 3" in env.error, env.error
        assert "confirm \"" not in env.error and "not exactly the text this diff was computed on" in env.error, env.error
        assert "start_line 3, end_line 3" in env.error, env.error
        assert f.read_bytes() == raw
        assert not (d.memory_root / rf.EDIT_PENDING).exists()


# -- Nova's HOLD on #1058 at 1944ddaa: the preview is the real splice, joined lines included --

def _copies(msg):
    import re
    return re.findall(r'copy on line \d+ \(confirm "([0-9a-f]{6})"\):\n((?:  [-+] .*\n)+)', msg)


def test_a_copy_that_drops_its_newline_shows_the_line_it_joins():
    src = "old line\nnext line\nold line\nother line\n"
    d, f = _disp(src, "n.md")
    env = _edit(d, path="scratch/n.md", old="old line\n", new="new line")
    got = _copies(env.error)
    assert [g[1] for g in got] == [
        "  - 1| old line\n  - 2| next line\n  + 1| new linenext line\n",
        "  - 3| old line\n  - 4| other line\n  + 3| new lineother line\n"], env.error
    env = _edit(d, path="scratch/n.md", new="new line", confirm=got[0][0])
    assert env.ok is True and "lines 1-2" in env.result, env
    assert f.read_text() == "new linenext line\nold line\nother line\n"


def test_a_copy_that_keeps_its_newline_shows_only_its_line():
    src = "old line\nnext line\nold line\nother line\n"
    d, f = _disp(src, "n.md")
    env = _edit(d, path="scratch/n.md", old="old line\n", new="new line\n")
    got = _copies(env.error)
    assert [g[1] for g in got] == ["  - 1| old line\n  + 1| new line\n",
                                   "  - 3| old line\n  + 3| new line\n"], env.error
    env = _edit(d, path="scratch/n.md", new="new line\n", confirm=got[1][0])
    assert env.ok is True, env
    assert f.read_text() == "old line\nnext line\nnew line\nother line\n"


def test_a_copy_that_drops_the_newline_before_it_shows_the_line_it_joins():
    d, f = _disp("a\nold\nb\nold\nc\n", "n.md")
    env = _edit(d, path="scratch/n.md", old="\nold", new="new")
    assert [g[1] for g in _copies(env.error)] == [
        "  - 1| a\n  - 2| old\n  + 1| anew\n", "  - 3| b\n  - 4| old\n  + 3| bnew\n"], env.error


def test_a_long_joined_line_is_cut_and_gets_no_token():
    d, f = _disp("old line\n" + LONG + "\nold line\nshort\n", "n.md")
    env = _edit(d, path="scratch/n.md", old="old line\n", new="new line")
    assert "copy on line 1 (no token: the preview is cut)" in env.error, env.error
    assert len(_copies(env.error)) == 1, env.error


def test_a_newline_dropped_or_added_at_the_end_of_the_file_is_said():
    bare = "(no newline at the end of the file)"
    d, f = _disp("old line\nmid\nold line\n", "n.md")
    env = _edit(d, path="scratch/n.md", old="old line\n", new="new line")
    assert _copies(env.error)[1][1] == f"  - 3| old line\n  + 3| new line\n  + {bare}\n", env.error
    # a close match on a last line with no newline, new bringing one
    d, f = _disp("a = 1\nvalue = compute(x)")
    env = _edit(d, path="scratch/t.py", old="value  =  compute(x)", new="value = compute(y)\n")
    assert f"  - 2| value = compute(x)\n  - {bare}\n  + 2| value = compute(y)\n" in env.error, env.error
    env = _edit(d, path="scratch/t.py", new="value = compute(y)\n", confirm=_token(env.error))
    assert env.ok is True and f.read_text() == "a = 1\nvalue = compute(y)\n", env


def test_a_cut_old_keeps_its_reason_and_shows_a_blank_line_as_one():
    d, f = _disp()
    old = "    for batch in data:\n        loss = model.st"
    env = _edit(d, path="scratch/t.py", old=old, new="\n")
    assert "The rest of that line, 'ep(batch)', would have been left in place" in env.error, env.error
    # new is a bare newline: the lines become one blank line, they are not deleted
    assert "  + 2| \n" in env.error and "(the lines are deleted)" not in env.error, env.error
    env = _edit(d, path="scratch/t.py", new="\n", confirm=_token(env.error))
    assert env.ok is True, env
    assert f.read_text() == SRC.replace("    for batch in data:\n        loss = model.step(batch)\n", "\n")


def test_every_preview_rebuilds_the_file_the_splice_makes():
    # every span of every text, with and without newlines at each edge: the preview alone, put back into the
    # file at the lines it names, gives exactly what the edit writes
    import re
    bare = "(no newline at the end of the file)"
    n = 0
    for text in ("a\nb\nc\n", "a\nb\nc", "a\n\nb\n", "\n\na", "ab\ncd\n", "\n", "a"):
        for start in range(len(text)):
            for end in range(start + 1, len(text) + 1):
                for repl in ("", "X", "X\n", "\nX", "\n", "X\nY", "\n\n", "X\n\n"):
                    want = text[:start] + repl + text[end:]
                    s0, s1, shown, whole = rf._span_diff(text, start, end, repl)
                    case = (text, start, end, repl, shown)
                    assert whole, case
                    side = {m: re.findall(rf"^  \{m} \d+\| (.*)$", shown, re.M) for m in "-+"}
                    lines = text.split("\n")
                    ended = lines[-1] == ""
                    lines = lines[:-1] if ended else lines
                    assert lines[s0 - 1:s1] == side["-"], case
                    after = lines[:s0 - 1] + side["+"] + lines[s1:]
                    if s1 == len(lines):    # the preview reaches the end of the file
                        if f"  + {bare}" in shown:
                            ended = False
                        elif f"  - {bare}" in shown:
                            ended = True
                    built = "\n".join(after) + ("\n" if ended and after else "")
                    assert built == want, case
                    n += 1
    assert n > 500


def test_the_pending_record_is_removed_once_it_holds_none():
    d, f = _disp()
    env = _edit(d, path="scratch/t.py", old="loss  = model.step(batch)", new="loss = model.step(batch) * 0.5")
    rec = json.loads((d.memory_root / rf.EDIT_PENDING).read_text())[0]
    assert set(rec) == {"token", "path", "sha_bytes", "start", "end", "repl", "new", "ts"}, rec
    import hashlib
    assert rec["sha_bytes"] == hashlib.sha256(SRC.encode()).hexdigest()
    env = _edit(d, path="scratch/t.py", new="loss = model.step(batch) * 0.5", confirm=_token(env.error))
    assert env.ok is True, env
    assert not (d.memory_root / rf.EDIT_PENDING).exists(), "no replacement text outlasts its proposal"


def test_the_home_mirror_leaves_the_pending_record_out():
    # end to end, as scripts/tests/test_mirror_*.sh run it: a throwaway home and private-context with a bare remote
    import os
    import shutil
    import subprocess
    import pytest
    if not (shutil.which("rsync") and shutil.which("git") and shutil.which("bash")):
        pytest.skip("the mirror needs rsync, git and bash")
    sh = Path(__file__).resolve().parents[3] / "scripts" / "mirror_being_private.sh"
    t = Path(tempfile.mkdtemp(prefix="mirror-pending-"))
    inst, pc, remote = t / "instances" / "test-being", t / "private-context", t / "remote.git"
    (inst / "notes").mkdir(parents=True)
    (inst / "notes" / "plan.md").write_text("mine\n")
    (inst / "heartbeats.jsonl").write_text('{"ts": "2026-12-31T00:00:00Z", "n": 1}\n')
    (inst / rf.EDIT_PENDING).write_text('[{"token": "abc123", "repl": "replacement text"}]')
    git = lambda *a: subprocess.run(["git", *a], check=True, capture_output=True)   # noqa: E731
    git("init", "-q", "--bare", str(remote))
    git("init", "-q", str(pc))
    git("-C", str(pc), "config", "user.name", "test")
    git("-C", str(pc), "config", "user.email", "test@example.invalid")
    git("-C", str(pc), "remote", "add", "origin", str(remote))
    (pc / "README").write_text("seed\n")
    git("-C", str(pc), "add", "-A")
    git("-C", str(pc), "commit", "-q", "-m", "seed")
    git("-C", str(pc), "push", "-q", "-u", "origin", "HEAD")
    env = dict(os.environ, SAGE_INSTANCE=str(inst), PRIVATE_CONTEXT=str(pc), SAGE_BEING="test-being",
               SEAT_ID="test-seat")
    run = subprocess.run(["bash", str(sh)], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr            # the before/after file check agrees
    m = pc / "beings" / "test-being"
    assert (m / "notes" / "plan.md").read_text() == "mine\n"
    assert not (m / rf.EDIT_PENDING).exists(), "the proposals' replacement texts stay in the home"
    assert (inst / rf.EDIT_PENDING).exists(), "the home is left as it was"
