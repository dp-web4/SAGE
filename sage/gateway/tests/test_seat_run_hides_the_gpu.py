"""The seat runs the being's code with CUDA devices hidden, and says only that (SAGE #148).

GPT's review: `CUDA_VISIBLE_DEVICES=""` mitigates the measured PyTorch path, but it is not proof
the code ran on the CPU, so the receipt must say what the seat did. These tests pin both: the
CHILD process really receives the empty variable, and no receipt claims "on the CPU".
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "seat_run_requests.py"
_spec = importlib.util.spec_from_file_location("seat_run_requests", _SCRIPT)
srr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srr)

_PROBE = "import os, sys; sys.stdout.write(repr(os.environ.get('CUDA_VISIBLE_DEVICES')))"


def _child_sees(env: dict) -> str:
    return subprocess.run([sys.executable, "-c", _PROBE], env=env, capture_output=True,
                          text=True, timeout=30).stdout


def test_the_child_process_receives_hidden_devices_by_default():
    assert _child_sees(srr.child_env(False)) == "''", "the variable must reach the child, empty"


def test_gpu_leaves_the_seats_own_setting_alone(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")     # a seat that has one set
    assert _child_sees(srr.child_env(True)) == "'0'"
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES")          # and one that has none
    assert _child_sees(srr.child_env(True)) == "None"


def test_the_receipt_claims_what_was_done_not_where_it_ran():
    for where in (srr.WHERE_HIDDEN, srr.WHERE_GPU):
        assert "on the CPU" not in where and "on the GPU" not in where
    assert "CUDA_VISIBLE_DEVICES" in srr.WHERE_HIDDEN, "name the mechanism, so the claim is checkable"


def test_the_gpu_clause_rides_only_with_code_that_names_a_gpu_stack():
    # sprout-being 2026-10-14 (seq 256-257): a cv2 script with a missing import got the CUDA
    # clause, and the being blamed "the GPU guard" for its NameError.
    cv2_only = "import os\ncap = cv2.VideoCapture(0)\n"
    assert srr.where_clause(False, cv2_only) == ""
    assert srr.where_clause(False, "import torch\nx = torch.zeros(3).cuda()\n") == srr.WHERE_HIDDEN
    assert srr.where_clause(False, "#!/bin/bash\nnvidia-smi\n") == srr.WHERE_HIDDEN
    assert srr.where_clause(True, cv2_only) == srr.WHERE_GPU, "--gpu is always stated"
    # the child is hidden whatever the receipt says
    assert _child_sees(srr.child_env(False)) == "''"


def test_jetson_gstreamer_elements_count_as_a_gpu_stack():
    # sprout-being 2026-10-17 (seq 1100-1101): nvvidconv failed "no CUDA-capable device" under
    # the hidden GPU after Argus opened sensor 0; with no clause the cause read as the hardware's.
    pipe = ("gst-launch-1.0 nvarguscamerasrc sensor-id=0 num-buffers=1 ! "
            "'video/x-raw(memory:NVMM)' ! nvvidconv ! jpegenc ! filesink location=x.jpg\n")
    assert srr.where_clause(False, pipe) == srr.WHERE_HIDDEN
    assert srr.where_clause(False, "gst-launch-1.0 v4l2src ! videoconvert ! jpegenc\n") == ""


def test_a_framework_import_alone_is_not_an_ask_for_the_device():
    # cbp-being 2026-12-06 (seq 20034-20037): a CPU-only torch script hit a NameError at its own
    # line; the clause rode on `import torch` and the being blamed the hidden GPU for the stop.
    cpu_torch = "import numpy as np\nimport torch\nW = torch.randn(2, 2)\nprint(np.zeros(2) @ W)\n"
    assert srr.where_clause(False, cpu_torch) == ""
    assert srr.where_clause(False, "import tensorflow as tf\nprint(tf.constant(1))\n") == ""
    assert srr.where_clause(False, "import jax.numpy as jnp\nprint(jnp.ones(2))\n") == ""
    # code that names the device still gets it, in any spelling the scan sees
    dev = "import torch\ndevice = torch.device('cuda' if torch.cuda.is_available() else 'cpu')\n"
    assert srr.where_clause(False, dev) == srr.WHERE_HIDDEN
    assert srr.where_clause(False, "import torch\nm.to('CUDA:0')\n") == srr.WHERE_HIDDEN
    assert srr.where_clause(False, "import cupy as cp\nprint(cp.ones(2))\n") == srr.WHERE_HIDDEN
