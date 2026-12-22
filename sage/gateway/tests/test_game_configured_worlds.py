# SPDX-License-Identifier: AGPL-3.0-or-later
"""Configured world games: instance.json game_worlds + ["ACT", act, {args}] probes.

A world game's acts are the world's own; the verb validates only their shape and composes one
shell-safe token per probe (ACT:<act>:<base64url(JSON)>), so the judged string is the run string."""
import base64
import json
import shlex

import pytest

from sage.gateway.being_gate_client import game_command

CTX = {"memory_root": "/tmp/claude-1000/sage-world-test-home", "game_stepper": "/opt/arc/step.py",
       "game_worlds": {"commons-world": "/opt/world/stepper.py"}}


def _decode(token):
    _, act, b = token.split(":")
    return act, json.loads(base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)))


def test_a_world_probe_composes_one_shell_safe_token_per_act():
    cmd = game_command({"game": "commons-world", "probes": [["ACT", "gather", {"resource": "water", "qty": 2}],
                                                           ["LOOK"]]}, CTX)
    argv = shlex.split(cmd)
    assert argv[1] == "/opt/world/stepper.py" and argv[argv.index("--batch") + 1] == "commons-world"
    spec = argv[argv.index("--batch") + 2]
    tokens = spec.split("+")
    assert _decode(tokens[0]) == ("gather", {"resource": "water", "qty": 2}) and tokens[1] == "LOOK"
    assert shlex.join(argv) == cmd, "the judged string is the run string"


def test_world_probes_accept_loose_forms():
    a = game_command({"game": "commons-world", "probes": '[["ACT", "say", {"text": "hi there"}]]'}, CTX)
    b = game_command({"game": "commons-world", "probes": [{"act": "say", "args": {"text": "hi there"}}]}, CTX)
    assert a == b
    assert game_command({"game": "commons-world"}, CTX).split()[-3] == "LOOK"   # no probes: a look


@pytest.mark.parametrize("probes, needle", [
    ([["ACTION6", 3, 4]], "not ARC moves"),
    ([["ACT", "Gather!", {}]], "lowercase"),
    ([["ACT", "say", [1, 2]]], "must be an object"),
    ([["ACT", "say", {"x": float("nan")}]], "plain JSON"),
    ([["ACT", "say", {"t": "x" * 3000}]], "at most"),
    ([["LOOK"]] * 9, "at most 8"),
])
def test_world_probe_shape_refusals_say_what_is_wrong(probes, needle):
    with pytest.raises(ValueError, match=needle):
        game_command({"game": "commons-world", "probes": probes}, CTX)


def test_arc_games_are_unchanged_and_the_refusal_names_the_worlds():
    cmd = game_command({"game": "ft09", "probes": [["ACTION6", 3, 4]]}, CTX)
    assert "/opt/arc/step.py --batch ft09 ACTION6:3:4" in cmd
    with pytest.raises(ValueError, match="the worlds you may play: commons-world"):
        game_command({"game": "zz99", "probes": [["ACTION1"]]}, CTX)


def test_a_seat_with_only_worlds_still_refuses_arc_honestly():
    ctx = {"memory_root": CTX["memory_root"], "game_worlds": CTX["game_worlds"]}
    with pytest.raises(ValueError, match="no 'game_stepper'.*worlds you may play: commons-world"):
        game_command({"game": "ft09", "probes": [["ACTION1"]]}, ctx)
    assert "commons-world" in game_command({"game": "commons-world"}, ctx)


def test_a_world_stepper_must_be_an_absolute_path():
    ctx = dict(CTX, game_worlds={"commons-world": "relative/stepper.py"})
    with pytest.raises(ValueError, match="absolute path"):
        game_command({"game": "commons-world"}, ctx)


def test_the_verb_is_offered_to_a_seat_with_only_world_games():
    from sage.gateway import toolset
    assert "game" in toolset.unavailable(cfg={})                                # neither: unavailable
    assert "game" not in toolset.unavailable(cfg={"game_worlds": CTX["game_worlds"]})
    assert "game" not in toolset.unavailable(cfg={"game_stepper": CTX["game_stepper"]})


def test_a_dict_probe_without_act_is_refused_not_turned_into_a_look():
    with pytest.raises(ValueError, match='needs "act"'):
        game_command({"game": "commons-world", "probes": [{"action": "gather", "args": {"q": 1}}]}, CTX)
    assert game_command({"game": "commons-world", "probes": [{}]}, CTX).split()[-3] == "LOOK"


def test_dict_form_args_are_type_checked_like_the_list_form():
    with pytest.raises(ValueError, match="must be an object, got list"):
        game_command({"game": "commons-world", "probes": [{"act": "say", "args": []}]}, CTX)


def test_a_world_id_may_not_shadow_an_arc_game():
    ctx = dict(CTX, game_worlds={"ft09": "/opt/world/stepper.py"})
    with pytest.raises(ValueError, match="not an ARC game id"):
        game_command({"game": "ft09"}, ctx)


def test_a_dict_probe_with_an_unknown_key_is_refused():
    with pytest.raises(ValueError, match=r"unknown key\(s\) \['arg'\]"):
        game_command({"game": "commons-world", "probes": [{"act": "gather", "arg": {"q": 1}}]}, CTX)


def test_the_game_parameter_names_this_seats_worlds():
    from sage.gateway import toolset
    both = toolset.here({"game_worlds": CTX["game_worlds"], "game_stepper": CTX["game_stepper"]})
    assert "commons-world" in both["game"][1]["game"] and "ft09" in both["game"][1]["game"]
    only = toolset.here({"game_worlds": CTX["game_worlds"]})
    assert "commons-world" in only["game"][1]["game"] and "default ft09" not in only["game"][1]["game"]
    assert "game" not in toolset.here({"game_stepper": CTX["game_stepper"]}, backend="")
    assert "commons-world" in toolset.full_text("game", {"game_worlds": CTX["game_worlds"]})
