"""The game verb's CHECK probe (thor-being's two-model check, Thor 2026-12-07).

CHECK composes to one token, `CHECK:<cells>:<scalars>`, judged and run alike; it stands alone; its budgets are
bounded whole numbers; the being never names a file; and it is offered only where the seat installed a checker
(`wm_check.py`) beside the stepper, so a stepper without one is never sent a spec it cannot parse."""
import shlex

import pytest

from sage.gateway.being_gate_client import game_command


def _seat(tmp_path, with_checker=True):
    d = tmp_path / "experiments"
    d.mkdir()
    (d / "thor_game_step.py").write_text("")
    if with_checker:
        (d / "wm_check.py").write_text("")
    return {"game_stepper": str(d / "thor_game_step.py"), "memory_root": str(tmp_path / "home")}


def test_check_composes_one_token_with_default_budgets(tmp_path):
    ctx = _seat(tmp_path)
    cmd = game_command({"game": "ft09", "probes": [["CHECK"]]}, ctx)
    argv = shlex.split(cmd)
    assert " ".join(argv) == cmd
    assert argv[-5:] == ["--batch", "ft09", "CHECK:3:1", "--instance", ctx["memory_root"]]


def test_check_budgets_and_lowercase(tmp_path):
    cmd = game_command({"game": "ls20", "probes": [["check", 0, 4]]}, _seat(tmp_path))
    assert " CHECK:0:4 " in cmd


@pytest.mark.parametrize("probes", [
    [["CHECK"], ["ACTION1"]],            # not alone
    [["CHECK", 65, 1]],                  # cells over the cap
    [["CHECK", 3, 5]],                   # scalars over the cap
    [["CHECK", -1, 1]],
    [["CHECK", True, 1]],                # a bool is not a budget
    [["CHECK", "3; rm -rf ~", 1]],       # not a whole number
    [["CHECK", 3, 1, "scratch/other.py"]],   # the being never names a file
])
def test_check_refusals(tmp_path, probes):
    with pytest.raises(ValueError):
        game_command({"game": "ft09", "probes": probes}, _seat(tmp_path))


def test_check_needs_a_checker_beside_the_stepper(tmp_path):
    with pytest.raises(ValueError, match="no world-model checker"):
        game_command({"game": "ft09", "probes": [["CHECK"]]}, _seat(tmp_path, with_checker=False))


def test_check_still_refuses_holdouts(tmp_path):
    with pytest.raises(ValueError, match="HOLDOUT"):
        game_command({"game": "cn04", "probes": [["CHECK"]]}, _seat(tmp_path))


def test_moves_compose_unchanged(tmp_path):
    cmd = game_command({"game": "ft09", "probes": [["ACTION6", 3, 4], ["LOOK", 0, 0, 3, 3]]}, _seat(tmp_path))
    assert " ACTION6:3:4+LOOK:0:0:3:3 " in cmd
