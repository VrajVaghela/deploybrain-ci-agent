"""Log cleaning.

`extract_error_window` is the single source of truth, shared byte for byte with
the Colab training cell. Training and serving disagree the moment it is edited
here alone, so change both or neither.
"""

import re

from deploybrain.agent.protocol import MAX_BYTES
from deploybrain.contracts import AttemptKey, CleanedLog

CLEANER_VERSION = "cleaner-1.0"

_ANSI    = re.compile(r'\x1b\[[0-9;]*m')
_TS      = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z\s?')
_NOISE   = re.compile(r'##\[(group|endgroup)\]|actions/checkout|actions/setup-|Complete job|Post job|Cleaning up|Requesting the')
_MARKERS = ["##[error]", "Process completed with exit code", "Traceback (most recent call last)", "ERROR:",
            "FAILED", "AssertionError", "SyntaxError", "ModuleNotFoundError", "ImportError", "MemoryError",
            "Killed", "No such file or directory"]

def extract_error_window(raw_log, before=30, after=120, cap=10000):
    lines = []
    for ln in raw_log.splitlines():
        ln = _TS.sub('', _ANSI.sub('', ln))
        if _NOISE.search(ln):
            continue
        lines.append(ln)
    idx = next((i for i, l in enumerate(lines) if any(m in l for m in _MARKERS)), None)
    if idx is None:
        return ""
    return "\n".join(lines[max(0, idx - before): idx + after])[:cap]


# Anything below adapts the window for the worker. The classifier keeps
# receiving extract_error_window's output untouched, as it was trained on.

_PATHS = (
    re.compile(r"^FAILED (\S+\.py)::", re.M),
    re.compile(r"^(\S+\.py):\d+:", re.M),
    re.compile(r'File "([^"\n]+\.py)"'),
    re.compile(r"\b((?:[\w.+-]+/)+[\w.+-]+\.py)\b"),
)


def worker_text(window: str) -> str:
    """The window reduced to what the worker's own text check accepts.

    Two constraints come from Track C's `safe_text`: every character must be
    printable or a newline or tab, which a GitHub log's byte-order marks are
    not, and the result must fit MAX_BYTES as both characters and UTF-8 bytes.
    The head is kept, because the marker sits near the front of the window.
    """
    printable = "".join(c for c in window if c.isprintable() or c in "\n\t")
    return printable.encode("utf-8")[:MAX_BYTES].decode("utf-8", "ignore")


def failing_path(window: str) -> str | None:
    """A best-effort source path from the error text. Only ever a hint."""
    for pattern in _PATHS:
        found = pattern.search(window)
        if found:
            return found.group(1).removeprefix("./")
    return None


def build_cleaned_log(
    repository_id: str, workflow_run_id: str, run_attempt: int,
    repo: str, head_sha: str, raw_log: str, evidence_ids: tuple[str, ...] = ("E1",),
) -> CleanedLog:
    """One attempt's evidence, in the shape the worker contract requires."""
    window = extract_error_window(raw_log)
    return CleanedLog(
        incident_id=f"{repository_id}:{workflow_run_id}:{run_attempt}",
        attempt=AttemptKey(repository_id, workflow_run_id, run_attempt),
        repo=repo,
        head_sha=head_sha,
        failing_path=failing_path(window),
        text=worker_text(window),
        evidence_ids=evidence_ids,
        cleaner_version=CLEANER_VERSION,
    )
