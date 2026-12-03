"""Two follow-ups to SAGE #850, from Nova's post-merge review of b9c6ed69.

1. THE NAME THAT WAS READ RIDES, BYTE FOR BYTE. `looked` is the home-relative path memory_read actually read.
   The selector trimmed it, so a read of " image.png" attached the separate "image.png", or nothing.
2. CALIBRATION IS OF TEXT. preflight_tokens charges each image IMAGE_TOKENS on top of chars / ratio, so the
   ratio must be text chars / TEXT tokens. Both calibrators took text chars / the WHOLE count (images
   inside it), which charged the images twice: Nova's fixture (20,000 chars, two images, a whole count of
   7,000) estimated 8,399 against a send line of 7,936, so a seed that fit was refused and its pictures
   withheld.
Hermetic: temp homes, a fake dispatcher MCP, fake LLMs and a fake POST. No model, no gate.
"""
import base64
import io
import json

from PIL import Image

from sage.gateway import being_tool_loop as btl
from sage.gateway import heartbeat
from sage.gateway.being_tool_loop import IMAGE_TOKENS, WINDOW_SEND_MARGIN, preflight_tokens
from sage.gateway.tests.test_look_at_own_image import _disp, _saved
from sage.gateway.tests.test_preflight_cpt_measured import _Client, _LLM, TOOLS as LOOP_TOOLS
from sage.gateway.tests.test_seed_probe_uncalibrated import _llm, _Post, TOOLS, UNC


def _solid(path, rgb):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 32), rgb).save(path, "PNG")
    return path


def _pixel(b64):
    with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
        return im.convert("RGB").getpixel((16, 16))


RED, BLUE = (255, 0, 0), (0, 0, 255)


# --- 1. the name that was read ----------------------------------------------------------------------

def _rides(name, neighbor):
    d, home = _disp()
    spaced = _solid(home / name, RED).resolve()
    if neighbor:
        _solid(home / name.strip(), BLUE)
    last = _saved(d, name)
    rec = last["explore"]["trace"][0]
    assert rec["ok"] and "NEXT beat" in rec["result"], rec
    assert rec["looked"] == name
    got = heartbeat.looked_file_paths(last, home)
    assert got == [spaced], (name, neighbor, got)
    (b64, meta), = heartbeat.looked_files(got, home)
    px = _pixel(b64)
    assert px[0] > 200 and px[2] < 60, f"the picture that rode is not the file that was read: {px}"


def test_a_leading_space_name_rides_itself_not_its_unspaced_neighbor():
    _rides(" image.png", neighbor=True)


def test_a_leading_space_name_rides_when_it_has_no_neighbor():
    _rides(" image.png", neighbor=False)


def test_a_trailing_space_name_rides_itself_not_its_unspaced_neighbor():
    _rides("image.png ", neighbor=True)


def test_a_trailing_space_name_rides_when_it_has_no_neighbor():
    _rides("image.png ", neighbor=False)


def test_an_ordinary_name_still_rides():
    d, home = _disp()
    p = _solid(home / "image.png", BLUE).resolve()
    assert heartbeat.looked_file_paths(_saved(d, "image.png"), home) == [p]


def test_a_looked_that_is_not_a_string_selects_nothing(tmp_path):
    _solid(tmp_path / "image.png", RED)
    for bad in (["image.png"], 7, {"p": "image.png"}, ""):
        last = {"explore": {"trace": [{"effector": "memory_read", "ok": True, "looked": bad}]}}
        assert heartbeat.looked_file_paths(last, tmp_path) == [], bad


# --- 2. calibration is of text ----------------------------------------------------------------------

CTX = 8192
LINE = CTX - WINDOW_SEND_MARGIN                     # 7,936: Nova's send line
CHARS, IMAGES, WHOLE = 20000, 2, 7000               # Nova's fixture


def test_text_tokens_takes_the_images_out_and_refuses_a_count_they_exhaust():
    assert btl.text_tokens(7000, 2) == 7000 - 2 * IMAGE_TOKENS
    assert btl.text_tokens(7000, 0) == 7000
    assert btl.text_tokens(7000, None) == 7000
    assert btl.text_tokens(1000, 2) is None          # images alone cost more than the whole count
    assert btl.text_tokens("x", 1) is None


def _history(tmp_path, n=heartbeat.MEASURED_CPT_MIN_SAMPLES, **g):
    with open(tmp_path / "heartbeats.jsonl", "w") as f:
        for _ in range(n):
            rec = {"model": "m", "explore": {"generates": [dict({"prompt_chars": CHARS,
                                                                 "prompt_eval_count": WHOLE}, **g)]}}
            f.write(json.dumps(rec) + "\n")
    return tmp_path


def _llm_at(value):
    from types import SimpleNamespace
    return SimpleNamespace(preflight_cpt_measured=value)


def _seed_of(chars, images):
    seed = [{"role": "user", "content": "u" * chars}]
    if images:
        seed[0]["images"] = ["aGk="] * images
    return seed


def test_novas_fixture_from_history_fits_where_it_was_refused(tmp_path):
    cal = heartbeat.measured_preflight_cpt(_history(tmp_path, prompt_images=IMAGES), "m")
    est = preflight_tokens(_seed_of(CHARS, IMAGES), 0, _llm_at(cal["value"]))
    # the same-shaped seed estimates back to the server's own count, erring high only by the margin
    assert WHOLE <= est <= WHOLE / heartbeat.MEASURED_CPT_MARGIN + 1, est
    assert est < LINE
    # what the merged code did: chars / WHOLE count, then images charged again
    twice = CHARS / (CHARS / WHOLE * heartbeat.MEASURED_CPT_MARGIN) + IMAGES * IMAGE_TOKENS
    assert twice > LINE, twice


def test_a_text_only_history_is_unchanged(tmp_path):
    cal = heartbeat.measured_preflight_cpt(_history(tmp_path, prompt_images=0), "m")
    assert cal["value"] == round(CHARS / WHOLE * heartbeat.MEASURED_CPT_MARGIN, 3)
    old = heartbeat.measured_preflight_cpt(_history(tmp_path), "m")
    assert old["value"] == cal["value"], "a sample with no image fields and no frames is text, as before"


def test_an_old_sample_falls_back_to_the_records_images_attached(tmp_path):
    with open(tmp_path / "heartbeats.jsonl", "w") as f:
        for _ in range(heartbeat.MEASURED_CPT_MIN_SAMPLES):
            f.write(json.dumps({"model": "m", "images_attached": IMAGES, "frames": [{"path": "f.jpg"}],
                                "explore": {"generates": [{"prompt_chars": CHARS,
                                                           "prompt_eval_count": WHOLE}]}}) + "\n")
    cal = heartbeat.measured_preflight_cpt(tmp_path, "m")
    assert cal["value"] == round(CHARS / (WHOLE - IMAGES * IMAGE_TOKENS) * heartbeat.MEASURED_CPT_MARGIN, 3)


def test_an_old_sample_with_frames_and_no_count_is_rejected_not_guessed(tmp_path):
    with open(tmp_path / "heartbeats.jsonl", "w") as f:
        for _ in range(heartbeat.MEASURED_CPT_MIN_SAMPLES):
            f.write(json.dumps({"model": "m", "frames": [{"path": "f.jpg"}],
                                "explore": {"generates": [{"prompt_chars": CHARS,
                                                           "prompt_eval_count": WHOLE}]}}) + "\n")
    cal = heartbeat.measured_preflight_cpt(tmp_path, "m")
    assert cal["samples"] == 0 and cal["rejected"] == heartbeat.MEASURED_CPT_MIN_SAMPLES
    assert cal["value"] is None


def test_a_count_the_images_exhaust_is_rejected(tmp_path):
    cal = heartbeat.measured_preflight_cpt(_history(tmp_path, prompt_images=20), "m")
    assert cal["samples"] == 0 and cal["rejected"] == heartbeat.MEASURED_CPT_MIN_SAMPLES


def test_the_probe_takes_the_images_out_of_its_count():
    seed = [{"role": "system", "content": "s" * 2000},
            {"role": "user", "content": "u" * 20000, "images": ["aGk=", "aGk="]}]
    chars = btl._text_chars(seed) + UNC           # carrier: _convo_chars holds the images as chars
    whole = int(chars / 3.5) + 2 * IMAGE_TOKENS        # a server at 3.5 chars/token of text, plus the images
    llm = _llm(num_ctx=16384)
    p = heartbeat.probe_seed_count(llm, seed, TOOLS, num_ctx=16384, prior=2.9,
                                   post=_Post(raw={"prompt_eval_count": whole}))
    assert p["result"] == "counted" and p["prompt_images"] == 2
    assert p["ratio"] == round(chars / (whole - 2 * IMAGE_TOKENS), 3)
    llm.preflight_cpt_measured = p["value"]
    est = preflight_tokens(seed, UNC, llm)
    assert whole <= est <= whole / heartbeat.MEASURED_CPT_MARGIN + 1, (est, whole)


def test_a_probe_count_the_images_exhaust_is_implausible():
    seed = [{"role": "user", "content": "u" * 100, "images": ["aGk="] * 3}]
    p = heartbeat.probe_seed_count(_llm(), seed, TOOLS, num_ctx=16384, prior=2.9,
                                   post=_Post(raw={"prompt_eval_count": 1000}))
    assert p["result"] == "implausible" and not p.get("value")


def test_the_loop_records_the_images_it_counted_and_the_round_trip_is_exact(tmp_path):
    seed = [{"role": "system", "content": "s" * 3000},
            {"role": "user", "content": "u" * 20000, "images": ["aGk=", "aGk="]}]
    r = btl.run_ollama_tool_turn(_Client(), _LLM(WHOLE), seed, max_steps=1, tools=LOOP_TOOLS)
    g = r.generates[0]
    assert g["prompt_images"] == 2 and g["prompt_eval_count"] == WHOLE
    text_only = btl.run_ollama_tool_turn(_Client(), _LLM(WHOLE), [dict(m) for m in seed[:1]] +
                                         [{"role": "user", "content": "u" * 20000}],
                                         max_steps=1, tools=LOOP_TOOLS)
    assert text_only.generates[0]["prompt_images"] == 0
    with open(tmp_path / "heartbeats.jsonl", "w") as f:
        for _ in range(heartbeat.MEASURED_CPT_MIN_SAMPLES):
            f.write(json.dumps({"model": "m", "explore": {"generates": [g]}}) + "\n")
    cal = heartbeat.measured_preflight_cpt(tmp_path, "m")
    unc = btl.uncounted_chars(LOOP_TOOLS, "native")
    est = preflight_tokens(seed, unc, _llm_at(cal["value"]))
    assert WHOLE <= est <= WHOLE / heartbeat.MEASURED_CPT_MARGIN + 1, est


# --- 3. the record's seed estimates use the preflight's arithmetic (Nova, post-merge on #872) -------

def test_the_recorded_seed_estimates_charge_images_like_the_preflight():
    from types import SimpleNamespace
    seed = _seed_of(CHARS, IMAGES)
    used, prior = 3.3, 2.9
    est_used, est_prior = heartbeat.seed_estimates(seed, 0, used, prior)
    assert est_used == int(preflight_tokens(seed, 0, SimpleNamespace(preflight_cpt_measured=used)))
    assert est_prior == int(preflight_tokens(seed, 0, SimpleNamespace(preflight_cpt_measured=prior)))
    text_only = heartbeat.seed_estimates(_seed_of(CHARS, 0), 0, used, prior)
    assert (est_used - text_only[0], est_prior - text_only[1]) == (IMAGES * IMAGE_TOKENS,) * 2


def test_main_records_its_seed_estimates_through_seed_estimates():
    import inspect
    src = inspect.getsource(heartbeat.main)
    assert '_cpt_cal["seed_est_used"], _cpt_cal["seed_est_prior"] = seed_estimates(' in src
    assert "int(_seed_chars /" not in src
