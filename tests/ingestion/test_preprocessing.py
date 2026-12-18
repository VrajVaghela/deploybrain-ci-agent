from hashlib import sha256
from pathlib import Path

from deploybrain.ingestion.preprocessing import extract_error_window

TRACEBACK = """\
2026-12-18T09:14:20.1234567Z ##[group]Run pytest
2026-12-18T09:14:21.1234567Z Traceback (most recent call last):
2026-12-18T09:14:21.2234567Z   File "src/calc.py", line 3, in <module>
2026-12-18T09:14:21.3234567Z ValueError: bad value
"""

ANNOTATED = """\
Run actions/checkout@v4
collecting ...
\x1b[31m##[error]Process completed with exit code 1\x1b[0m
"""

NOISE = """\
2026-12-18T09:14:10.0000000Z Requesting the runner
2026-12-18T09:14:11.0000000Z Run actions/checkout@v4
2026-12-18T09:14:12.0000000Z Run actions/setup-python@v5
2026-12-18T09:14:13.0000000Z ##[group]Install
2026-12-18T09:14:14.0000000Z ##[endgroup]
2026-12-18T09:14:15.0000000Z Post job cleanup
2026-12-18T09:14:16.0000000Z Cleaning up orphan processes
2026-12-18T09:14:17.0000000Z Complete job
"""


def test_a_traceback_yields_a_window_holding_the_error():
    window = extract_error_window(TRACEBACK)
    assert window
    assert "Traceback (most recent call last):" in window
    assert "ValueError: bad value" in window


def test_an_error_annotation_yields_a_window():
    assert extract_error_window(ANNOTATED)


def test_a_log_with_no_marker_yields_nothing():
    assert extract_error_window(NOISE) == ""


def test_timestamps_are_stripped():
    assert "2026-12-18T09:14:21" not in extract_error_window(TRACEBACK)


def test_ansi_colour_is_stripped():
    window = extract_error_window(ANNOTATED)
    assert "\x1b[" not in window and "##[error]Process completed" in window


def test_noise_lines_are_dropped():
    assert "Requesting the runner" not in extract_error_window(NOISE + TRACEBACK)


def test_the_window_reaches_back_before_the_marker():
    log = "\n".join([f"line {n}" for n in range(60)] + ["AssertionError: boom"])
    window = extract_error_window(log, before=5, after=1)
    assert window.splitlines() == [f"line {n}" for n in range(55, 60)] + ["AssertionError: boom"]


def test_the_window_stops_after_the_marker():
    # `after` is measured from the marker's own index, so it counts the marker line.
    log = "\n".join(["AssertionError: boom"] + [f"line {n}" for n in range(60)])
    assert extract_error_window(log, after=3).splitlines() == [
        "AssertionError: boom", "line 0", "line 1",
    ]


def test_the_earliest_marker_wins():
    log = "quiet\nModuleNotFoundError: no pkg\nnoise\nSyntaxError: later"
    assert extract_error_window(log).startswith("quiet\nModuleNotFoundError")


def test_the_window_is_capped():
    log = "AssertionError\n" + "\n".join("x" * 200 for _ in range(100))
    assert len(extract_error_window(log, cap=500)) == 500


def test_the_real_run_log_produces_the_same_window_as_training():
    """Guards the one rule: this function and the Colab B0 cell must agree.

    If this fails, the markers or regexes changed. Copy the change into the
    Colab cell and re-record the digest, or training and serving will diverge.
    """
    raw = (Path(__file__).parent / "real_run_log.txt").read_text(encoding="utf-8")
    window = extract_error_window(raw)
    assert sha256(window.encode("utf-8")).hexdigest() == (
        "cc476b97a554547012dd10bafb192e42424b1d94c4189a79be8403642ec75134"
    )
    assert "assert 5 == 6" in window and "FAILED" in window
