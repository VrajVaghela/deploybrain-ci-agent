from pathlib import Path

import pytest

from deploybrain.agent.authority import safe_text
from deploybrain.agent.protocol import MAX_BYTES, bounded_text
from deploybrain.contracts import AttemptKey, CleanedLog
from deploybrain.ingestion.preprocessing import (
    build_cleaned_log, extract_error_window, failing_path, worker_text,
)

REAL = (Path(__file__).parent / "real_run_log.txt").read_text(encoding="utf-8")
HEAD = "f92557f44fe1e56122306b7d4ffb11b1b3987a41"


def build(raw=REAL, **changes):
    fields = dict(
        repository_id="1292251930", workflow_run_id="50271361567", run_attempt=1,
        repo="OmSikawat/deploybrain-test-app", head_sha=HEAD, raw_log=raw,
    )
    return build_cleaned_log(**(fields | changes))


def test_it_returns_the_shared_contract_type():
    log = build()
    assert isinstance(log, CleanedLog)
    assert log.attempt == AttemptKey("1292251930", "50271361567", 1)


def test_the_incident_id_identifies_one_attempt():
    assert build().incident_id == "1292251930:50271361567:1"
    assert build(run_attempt=2).incident_id == "1292251930:50271361567:2"


def test_the_attempt_carries_decimal_strings_and_a_positive_count():
    attempt = build().attempt
    assert attempt.repository_id.isdigit() and attempt.workflow_run_id.isdigit()
    assert type(attempt.run_attempt) is int and attempt.run_attempt >= 1


def test_the_evidence_and_cleaner_version_are_recorded():
    log = build()
    assert log.evidence_ids == ("E1",)
    assert log.cleaner_version == "cleaner-1.0"


def test_the_real_log_passes_the_worker_text_check():
    """The whole point of A5: Track C accepts what Track A produces."""
    log = build()
    assert bounded_text(log.text) is True
    assert safe_text(log.text) is True


def test_a_byte_order_mark_never_reaches_the_worker():
    # GitHub serves each archive member as UTF-8 with a BOM, and `safe_text`
    # rejects it as unprintable.
    assert "\ufeff" in extract_error_window(REAL)
    assert "\ufeff" not in build().text


def test_an_oversized_window_is_truncated_to_the_worker_limit():
    log = build()
    assert len(extract_error_window(REAL).encode("utf-8")) > MAX_BYTES
    assert len(log.text) <= MAX_BYTES
    assert len(log.text.encode("utf-8")) <= MAX_BYTES


def test_truncation_keeps_the_failure_rather_than_the_tail():
    assert "assert 5 == 6" in build().text


def test_a_split_multibyte_character_is_dropped_whole():
    window = "é" * (MAX_BYTES // 2 + 10)
    text = worker_text(window)
    assert len(text.encode("utf-8")) <= MAX_BYTES
    assert "\ufffd" not in text


def test_the_classifier_still_sees_the_untouched_window():
    # Train/serve parity: only CleanedLog.text is adapted, never the window.
    assert len(extract_error_window(REAL)) == 8438


def test_the_failing_path_is_found_in_the_real_log():
    assert build().failing_path == "tests/test_calc.py"


@pytest.mark.parametrize("window,expected", [
    ("FAILED tests/test_calc.py::test_add - assert 5 == 6", "tests/test_calc.py"),
    ("src/calc.py:12: SyntaxError: invalid syntax", "src/calc.py"),
    ('  File "src/dispatch/allocation.py", line 9, in can_allocate', "src/dispatch/allocation.py"),
    ("ModuleNotFoundError: No module named 'nonexistentpkg'", None),
    ("", None),
])
def test_paths_are_recognised_or_left_unset(window, expected):
    assert failing_path(window) == expected


def test_a_log_with_no_marker_yields_empty_text():
    log = build(raw="just setup\nComplete job\n")
    assert log.text == "" and log.failing_path is None
