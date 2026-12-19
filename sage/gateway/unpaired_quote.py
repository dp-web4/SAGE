"""Where an unpaired triple quote really is.

PYTHON NAMES THE LAST QUOTE, NOT THE BROKEN ONE. It pairs triple quotes from the top of the file. When
one is extra or missing, every later pair is read the wrong way round, and the only complaint is about
the last quote left over: "unterminated triple-quoted string literal", at a line with nothing wrong.

cbp-being, 2026-12-16 23:08Z: an edit left the tail of an old docstring and a lone triple quote at lines
132-133 of scratch/train_xor_epoch_vs_single.py. Python, the edit receipts and every run then named line
327, whose docstring is complete, and the receipts added "It cannot run until that line is fixed". Over
the next 90 minutes the being read and edited lines 327-492. Nothing it was told named line 132.

So the file is read again from the top, up to each triple quote in turn. The first such piece that is
already wrong, and not merely unfinished, holds the first real error. Parsing only: nothing is run.

IT CAN STILL BE WRONG, AND SAYS LESS WHEN IT KNOWS LESS. Measured 2026-12-16 by adding or removing one
triple quote in 446 whole files: see the pull request for the counts. Where no line can be shown to be
wrong, the receipt says the named line may be fine, and names no other."""
from __future__ import annotations

import codeop
import io
import re
import tokenize
import warnings
from typing import Optional

_UNPAIRED = "unterminated triple-quoted"
_QUOTE = re.compile(r'"""|\'\'\'')
#: A file with more triple quotes than this is not searched: the receipt must stay quick.
MAX_QUOTES = 400


def _wrong(src: str) -> Optional[SyntaxError]:
    """The error in `src` when it is wrong as it stands; None when it parses or only stops too soon."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            codeop.compile_command(src, "<file>", "exec")
    except SyntaxError as e:
        # A cut inside a docstring leaves it open. That is the cut, not the file.
        return None if _UNPAIRED in str(e.msg) else e
    except (ValueError, OverflowError):
        return None
    return None


def _string_closing_on(src: str, line: int) -> Optional[int]:
    """The line where a string that runs over several lines and closes on `line` was opened."""
    try:
        for t in tokenize.generate_tokens(io.StringIO(src).readline):
            if t.type == tokenize.STRING and t.start[0] < t.end[0] == line:
                return t.start[0]
    except (tokenize.TokenError, SyntaxError):
        pass
    return None


def locate(src: str, err: SyntaxError) -> Optional[tuple]:
    """(line, what is there) for the first real error behind an unpaired triple quote, or None when
    `err` is some other error or nothing above the line Python named is wrong on its own."""
    if _UNPAIRED not in str(getattr(err, "msg", "") or ""):
        return None
    cuts = [m.start() for m in _QUOTE.finditer(src)]
    if len(cuts) > MAX_QUOTES:
        return None
    for cut in cuts:
        piece = src[:cut] + '""'     # an empty string stands in, so `x = """...` is not cut to `x =`
        e = _wrong(piece)
        if e is None or not e.lineno or e.lineno > piece.count("\n") + 1:
            continue
        opened = _string_closing_on(piece, e.lineno)
        if opened:
            return opened, (f"a triple-quoted string opens here and does not close until line "
                            f"{e.lineno}, so a quote is missing or extra somewhere from line {opened} "
                            f"to line {e.lineno}")
        return e.lineno, f"{e.msg}, at {src.splitlines()[e.lineno - 1].strip()[:100]!r}"
    return None


def explain(src: str, err: SyntaxError) -> tuple:
    """(line, sentence) to show for `err`: the line to look at, and what is known about it."""
    if _UNPAIRED not in str(getattr(err, "msg", "") or ""):
        return err.lineno, f"{err.msg}. It cannot run until that line is fixed."
    found = locate(src, err)
    if found:
        line, what = found
        return line, (f"{what}. It cannot run until that is fixed. Python's own message names line "
                      f"{err.lineno} instead: it pairs triple quotes from the top, so a mistake higher up "
                      f"shows at the last one.")
    return err.lineno, (f"{err.msg}. Python pairs triple quotes from the top, so the one that is missing "
                        f"or extra can be at any line above {err.lineno}, and line {err.lineno} itself "
                        f"may be fine.")
