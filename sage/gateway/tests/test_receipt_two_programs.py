"""A .py receipt that says "Python can parse it" also says when the file holds two programs (#287):
a top-level name defined more than once, or more than one `if __name__ == "__main__":` block."""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.reference_f1a import _python_status, _two_programs  # noqa: E402

MAIN = 'if __name__ == "__main__":\n    main()\n'


def _status(tmp_path, src, name="x.py"):
    p = tmp_path / name
    p.write_text(src)
    return _python_status(p)


def test_the_held_out_test_shape_names_both_defs(tmp_path):
    # cbp-being 2026-09-30: held_out_test at 123 and 268; the call binds to the later one
    src = ("def held_out_test(a, b, c, d):\n    return 1\n\n"
           "def main():\n    held_out_test(1, 2, 3, 4)\n\n"
           "def held_out_test(a, b, c, d, e):\n    return 2\n\n" + MAIN)
    s = _status(tmp_path, src)
    assert "Python can parse x.py now" in s
    assert "Defined more than once: `held_out_test` at lines 1, 7." in s, s
    assert "whichever definition ran last" in s
    assert "__main__" not in s, "one main block is not reported"


def test_three_versions_with_three_main_blocks(tmp_path):
    # cbp-being 2026-11-16: scratch/xor_numpy_only.py held v1, v2, v3, each with its own main
    v = "class MLP:\n    pass\n\ndef main():\n    MLP()\n\n" + MAIN + "\n"
    s = _status(tmp_path, v * 3)
    assert 'It has 3 `if __name__ == "__main__":` blocks (lines 7, 16, 25)' in s, s
    assert "the block at line 7 runs first" in s and "An edit below line 7" in s
    assert "`MLP` at lines 1, 10, 19; `main` at lines 4, 13, 22" in s, s


def test_a_clean_file_reads_as_before(tmp_path):
    s = _status(tmp_path, "def f():\n    return 1\n\n" + MAIN)
    assert s == " Python can parse x.py now. That is not the same as running it."


def test_unparseable_and_non_python_are_unchanged(tmp_path):
    assert "cannot parse" in _status(tmp_path, "def f(:\n")
    assert _status(tmp_path, "def f(): pass\ndef f(): pass\n", name="x.txt") == ""
    assert _two_programs("def f(:\n") == ""


def test_nested_and_other_guards_do_not_count():
    src = ("def f():\n    def g(): pass\n    def g(): pass\n\n"
           "class C:\n    def m(self): pass\n    def m(self): pass\n\n"
           "if __name__ == 'x':\n    pass\n" + MAIN)
    assert _two_programs(src) == ""


def test_many_duplicate_names_are_bounded():
    src = "".join(f"def f{i}(): pass\ndef f{i}(): pass\n" for i in range(5))
    s = _two_programs(src)
    assert "`f0`" in s and "`f2`" in s and "`f3`" not in s and "(2 more names too)" in s, s


def test_a_second_script_with_no_main_and_no_shared_name_is_said(tmp_path):
    # cbp-being 2026-12-03: scratch/xor-2d-visualization.py, a torch script and below it a numpy script,
    # neither with a main block, no top-level name defined twice; every receipt said only "can parse"
    one = ('"""Torch version."""\nimport numpy as np\nimport matplotlib.pyplot as plt\n\n'
           "class XORMLP:\n    pass\n\nmodel = XORMLP()\nx = 1\nprint('Visualization saved')\n")
    two = ('"""Numpy version."""\n\nimport numpy as np\nimport matplotlib.pyplot as plt\n\n'
           "def mlp(X):\n    return X\n\nw = mlp(2)\n")
    s = _status(tmp_path, one + two)
    assert "From line 13 it imports again what it already imported: " in s, s
    assert "numpy (first at line 2), matplotlib.pyplot (first at line 3). 4 other" in s, s
    assert "with a bare string above it at line 11" in s, s
    assert "Defined more than once" not in s and "__main__" not in s


def test_the_receipt_does_not_claim_two_programs_or_place_a_crash():
    # NOVA's review of #923: a repeated import is evidence, not proof
    s = _two_programs("import os\na = 1\nb = 2\nprint(a)\nimport os\nprint(b)\n")
    assert s.startswith(" From line 5 it imports again what it already imported: os (first at line 1)."), s
    assert "That can be one program, or a second program below a first." in s, s
    assert "bare string" not in s and "docstring" not in s and "crash" not in s and "starts over" not in s, s


def test_a_single_program_that_imports_under_a_new_name_is_silent():
    # NOVA's two counterexamples on #923, verbatim: each binds a new name and depends on what is above it
    assert _two_programs('from decimal import Decimal\nprice = Decimal("12.00")\nquantity = 3\n'
                         'subtotal = price * quantity\nfrom decimal import Decimal as D\n'
                         'total = subtotal * (1 + D("0.05"))\n') == ""
    assert _two_programs('import math\n"Unit conversion helpers"\nimport math as m\n'
                         "def area(r):\n    return m.pi*r*r\n") == ""


def test_a_bare_string_between_two_imports_is_not_enough():
    assert _two_programs('import math\n"Unit conversion helpers"\nimport math\nx = math.pi\n') == ""


def test_an_import_header_that_names_a_module_twice_is_silent():
    # live false hits before the code-between rule: `import os` twice in one header, one call between
    assert _two_programs("import os\nimport numpy as np\nimport os\n\nx = 1\n") == ""
    assert _two_programs("import os, site\nsite.addsitedir('a')\nimport os\nx = 1\ny = 2\nz = 3\n") == ""
