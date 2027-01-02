"""Loaded at start-up by every bwrap `run` (SAGE #915). It prints one line to stderr when the
run dies on an uncaught exception: the shapes of the names on the failing line of the being's
own file, then the usual traceback.

WHY. cbp-being, 2026-12-02..03, scratch/tone-classifier.py: the feature line gave every sample an
extra axis, so `outputs` came out (N, 1, 2). The traceback named the loss line, "Expected target
size [1, 2], got [1]". The being fixes the frame the headline names, so for six beats running
it reshaped the LABELS (reshape(-1, 2), reshape(batch_size, 2), batch_size = 1, .to(device)),
and each edit caused the next crash. The receipt said what failed and never where the bad shape
came from. `outputs (1, 1, 2), batch_y (1,)` does: the extra axis is on the model's side.

WHAT IT PRINTS. Only names on that one source line, only values that carry a tuple `.shape`
(numpy, torch, pandas), and only the shape and dtype. Never a value: being records are private,
and a value in stderr lands in the receipt. Names without a shape are left out.

WHERE IT GOES. Before the traceback, so the traceback still ends stderr and the headline rule
"at the end means at the end" holds (hestia_dispatch._run_headline). The headline quotes the line
only when its line number and file match the own frame it names.

NOTHING HERE MAY CHANGE HOW THE RUN ENDS. Any failure inside the hook is swallowed and the
previous excepthook runs as before. A script that installs its own excepthook replaces this one.
Debian's own sitecustomize (an apport hook) is shadowed while this directory is first on the path;
the box has no apport to report to anyway."""
import sys

MARK = "[run: shapes on the failing line"
_OWN = "/work/"
_MAX_NAMES = 8
_prev = sys.excepthook


def _shape_text(v):
    shp = getattr(v, "shape", None)
    if not isinstance(shp, tuple):   # torch.Size is a tuple; a method or None is not a shape
        return ""
    try:
        dims = tuple(int(d) for d in shp)
    except (TypeError, ValueError):
        return ""
    dt = str(getattr(v, "dtype", "") or "")
    dt = dt[6:] if dt.startswith("torch.") else dt
    return f"{dims}" + (f" {dt}" if dt and len(dt) <= 16 else "")


def shapes_line(tb):
    """The line this hook prints for traceback `tb`, or "" when there is nothing to say."""
    import io
    import linecache
    import os
    import tokenize
    own = None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename.startswith(_OWN):
            own = tb
        tb = tb.tb_next
    if own is None:
        return ""
    frame, lineno = own.tb_frame, own.tb_lineno
    path = frame.f_code.co_filename
    src = linecache.getline(path, lineno)
    if not src.strip():
        return ""
    names, prev = [], None
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src.strip() + "\n").readline):
            # a bare name, not an attribute (`x.shape` reports x, never `shape`)
            if tok.type == tokenize.NAME and not (prev and prev.string == ".") \
                    and tok.string not in names:
                names.append(tok.string)
            prev = tok
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    parts = []
    for n in names:
        if n in frame.f_locals:
            v = frame.f_locals[n]
        elif n in frame.f_globals:
            v = frame.f_globals[n]
        else:
            continue
        s = _shape_text(v)
        if s:
            parts.append(f"{n} {s}")
        if len(parts) >= _MAX_NAMES:
            break
    if not parts:
        return ""
    return f"{MARK} (line {lineno} of {os.path.basename(path)}): {'; '.join(parts)}]"


def _hook(etype, value, tb):
    try:
        line = shapes_line(tb)
        if line:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
    except Exception:
        pass
    _prev(etype, value, tb)


sys.excepthook = _hook
