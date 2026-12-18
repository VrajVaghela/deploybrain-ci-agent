"""Log cleaning.

`extract_error_window` is the single source of truth, shared byte for byte with
the Colab training cell. Training and serving disagree the moment it is edited
here alone, so change both or neither.
"""

import re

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
