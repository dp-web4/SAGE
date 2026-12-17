"""The beat publishes the window it resolved, for the daemon that shares its model (#924).

On Sprout (2026-12-03) the daemon asked Ollama for its default window while the beat asked for the
being's, so the shared model reloaded at every switch and the first beat under the sage-01 account
timed out. The beat now writes <instance>/beat_num_ctx; the daemon reads it on every request
(SAGE_NUM_CTX_FILE, sage-rs/sage-daemon/src/ollama/client.rs).
"""
import inspect
import os

from sage.gateway import heartbeat as hb


def test_the_window_is_written_where_the_daemon_reads_it(tmp_path):
    assert hb.publish_num_ctx(tmp_path, 24576) is True
    assert (tmp_path / hb.NUM_CTX_FILE).read_text() == "24576\n"
    assert not (tmp_path / (hb.NUM_CTX_FILE + ".tmp")).exists()       # replaced atomically, nothing left


def test_a_retune_is_published_and_an_unchanged_window_is_not_rewritten(tmp_path):
    f = tmp_path / hb.NUM_CTX_FILE
    hb.publish_num_ctx(tmp_path, 24576)
    os.utime(f, (1, 1))
    hb.publish_num_ctx(tmp_path, 24576)
    assert f.stat().st_mtime == 1                                        # same value: untouched
    hb.publish_num_ctx(tmp_path, 20480)
    assert f.read_text() == "20480\n"


def test_no_window_or_a_bad_one_writes_nothing(tmp_path):
    for bad in (None, 0, -1, "lots"):
        assert hb.publish_num_ctx(tmp_path, bad) is False, bad
    assert not (tmp_path / hb.NUM_CTX_FILE).exists()


def test_a_failure_is_reported_and_never_raised(tmp_path, capsys):
    missing = tmp_path / "no-such-instance"
    assert hb.publish_num_ctx(missing, 24576) is False
    assert "could not publish num_ctx" in capsys.readouterr().err


def test_the_beat_publishes_the_window_of_the_client_it_runs_with():
    src = inspect.getsource(hb.main)
    built = src.index("client, llm = build_client(")
    published = src.index('publish_num_ctx(instance, getattr(llm, "num_ctx", None))')
    assert published > built
