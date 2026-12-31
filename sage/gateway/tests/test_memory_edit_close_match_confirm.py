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
