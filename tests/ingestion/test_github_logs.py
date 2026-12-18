import io
import zipfile

import httpx
import pytest

from deploybrain.ingestion import github_logs
from deploybrain.ingestion.github_logs import concatenate, fetch_run_log

REPO = "OmSikawat/deploybrain-test-app"
RUN_ID = 50271361567

# A real archive holds one file per job step, and several steps share a name.
STEPS = {
    "0_build.txt": "whole job log\nProcess completed with exit code 1",
    "build/1_Setup.txt": "checkout",
    "build/2_Setup.txt": "python 3.12",
    "build/3_Install.txt": "collecting pytest",
    "build/4_Test.txt": "E   assert 5 == 6\nFAILED tests/test_calc.py::test_add",
}


def archive(files=STEPS) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, text in files.items():
            bundle.writestr(name, text)
    return buffer.getvalue()


@pytest.fixture
def transport(monkeypatch):
    """Serve a scripted response and record the request that asked for it."""
    seen = {}

    def install(status=200, content=archive(), redirect=False):
        def handle(request: httpx.Request) -> httpx.Response:
            seen.setdefault("requests", []).append(request)
            if redirect and request.url.host == "api.github.com":
                return httpx.Response(302, headers={"location": "https://objects.example/log.zip"})
            return httpx.Response(status, content=content)

        monkeypatch.setattr(
            github_logs, "_client",
            lambda timeout: httpx.Client(
                transport=httpx.MockTransport(handle), follow_redirects=True, timeout=timeout
            ),
        )
        return seen

    return install


def test_every_step_survives_concatenation():
    text = concatenate(archive())
    for step in STEPS.values():
        assert step in text


def test_steps_sharing_a_name_are_both_kept():
    # The first attempt kept these in a dict keyed by step name and lost one.
    text = concatenate(archive())
    assert "checkout" in text and "python 3.12" in text


def test_steps_are_joined_in_filename_order():
    text = concatenate(archive())
    assert text.index("checkout") < text.index("collecting pytest") < text.index("assert 5 == 6")


def test_non_text_entries_are_skipped():
    text = concatenate(archive({"a.txt": "kept", "b.png": "dropped", "c/": ""}))
    assert text == "kept"


def test_undecodable_bytes_do_not_stop_the_read():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("0_job.txt", b"before \xff\xfe after")
    assert "before" in concatenate(buffer.getvalue())


def test_a_run_log_reads_as_one_string(transport):
    transport()
    text = fetch_run_log(REPO, RUN_ID)
    assert "FAILED tests/test_calc.py::test_add" in text
    assert len(text) > 50


def test_the_request_is_authenticated_and_scoped(transport, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "github_pat_example")
    seen = transport()
    fetch_run_log(REPO, RUN_ID)
    request = seen["requests"][0]
    assert request.url.path == f"/repos/{REPO}/actions/runs/{RUN_ID}/logs"
    assert request.headers["authorization"] == "Bearer github_pat_example"


def test_a_redirect_to_storage_is_followed(transport):
    seen = transport(redirect=True)
    assert "FAILED tests/test_calc.py::test_add" in fetch_run_log(REPO, RUN_ID)
    assert [r.url.host for r in seen["requests"]] == ["api.github.com", "objects.example"]


@pytest.mark.parametrize("status", [404, 410])
def test_an_unavailable_archive_reads_as_empty(transport, status):
    transport(status=status, content=b"")
    assert fetch_run_log(REPO, RUN_ID) == ""


@pytest.mark.parametrize("status", [401, 403, 500])
def test_other_failures_are_raised_rather_than_hidden(transport, status):
    transport(status=status, content=b"")
    with pytest.raises(httpx.HTTPStatusError):
        fetch_run_log(REPO, RUN_ID)
