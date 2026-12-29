"""Render the public gateway inventory without importing the runtime."""
import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "sage/gateway/being_gate_client.py"
OUTPUT = ROOT / "sage/docs/EFFECTORS.md"


def render(source):
    registry, = [
        node.value for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "_REGISTRY" for t in node.targets)
    ]
    if not isinstance(registry, ast.Dict) or not registry.keys:
        raise ValueError("Expected a nonempty literal registry")
    names = [ast.literal_eval(key) for key in registry.keys]
    if len(set(names)) != len(names) or not all(isinstance(k, str) and k.isidentifier() for k in names):
        raise ValueError("Expected unique effector names")
    return f"""# Gateway inventory

[Public status](LATEST_STATUS.md) · [Source](../gateway/being_gate_client.py)

The source registers {len(names)} intent names. A host must deploy and configure
the relevant handler. Local law and applicable society checks decide whether
a particular request may proceed. Only a dated result can show what ran.

Generated from `_REGISTRY`. Run `python tools/render_effectors.py` from the
repository root to update, or add `--check` to detect drift.

""" + "".join(f"- `{key}`\n" for key in sorted(names))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    document = render(SOURCE.read_text(encoding="utf-8"))
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != document:
            raise SystemExit("Inventory changed. Run python tools/render_effectors.py")
    else:
        OUTPUT.write_text(document, encoding="utf-8")
