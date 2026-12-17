"""Local evidence checks and line accounting. Never execute candidate text."""

import ast
import re
import tokenize
import warnings
from dataclasses import dataclass, field
from difflib import SequenceMatcher, unified_diff
from io import StringIO
from typing import Callable

from deploybrain.agent.authority import is_sha, safe_text
from deploybrain.agent.github import shareable
from deploybrain.agent.patch import apply_patch
from deploybrain.agent.ports import Diff, File


def _changed_rows(before: str, after: str) -> set[int]:
    matcher = SequenceMatcher(None, before.splitlines(keepends=True), after.splitlines(keepends=True))
    return {
        row for tag, start, end, _, _ in matcher.get_opcodes() if tag != "equal"
        for row in range(start, max(start + 1, end))
    }


def grounded(diff: Diff, file: File, proposal: str) -> bool:
    """Reproduce E2 locally, then require overlap on the failing file's side."""
    parent = diff.parent_text
    path = file.scope.allowed_path
    header = f"--- a/{path}\n+++ b/{path}\n"
    if (
        diff.scope != file.scope or diff.blob_id != file.blob_id
        or not is_sha(diff.parent_sha) or diff.parent_sha == file.scope.head_sha
        or not safe_text(parent) or not safe_text(diff.text) or not diff.text.startswith(header)
    ):
        return False
    patch = diff.text[len(header):]
    additions = patch.count("\n+")
    deletions = patch.count("\n-")
    try:
        head, canonical = apply_patch(parent, patch, additions, deletions)
    except ValueError:
        return False
    if canonical != patch or head != file.text or head == parent:
        return False
    # An empty edit has no location to contradict E2. V6 handles no-ops.
    return proposal == head or bool(_changed_rows(head, parent) & _changed_rows(head, proposal))


_METADATA = re.compile(
    r"^[ \t]*(?:\x60{3}|~{3}|diff --git |--- |\+\+\+ |@@ |Index: |rename (?:from|to) "
    r"|(?:old|new|deleted file|new file) mode |#.*?coding[:=])",
    re.MULTILINE,
)


def safe_version(text: str, approve: Callable[[str], bool]) -> bool:
    return (
        shareable(text, approve) and text.endswith("\n")
        and not _METADATA.search(text)
    )


def tokens(text: str) -> list[tokenize.TokenInfo]:
    return list(tokenize.generate_tokens(StringIO(text).readline))


def parse_python(text: str) -> ast.Module:
    # A diagnostic may contain source text. Fail closed without printing it.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        return ast.parse(text)


def _meaningful(text: str) -> list[tuple[int, str]]:
    ignored = {
        tokenize.INDENT, tokenize.DEDENT, tokenize.NEWLINE, tokenize.NL, tokenize.COMMENT,
    }
    return [(t.type, t.string) for t in tokens(text) if t.type not in ignored]


def substantive(original: str, proposal: str) -> bool:
    if original == proposal:
        return False
    try:
        return _meaningful(original) != _meaningful(proposal)
    except (tokenize.TokenError, SyntaxError):
        # An incomplete expression is a syntax refusal at V8.
        return True


@dataclass(frozen=True)
class Changes:
    added: int
    removed: int
    hunks: int
    original_lines: int
    text: str = field(repr=False)

    def within_limits(self) -> bool:
        cost = self.added + self.removed
        return (
            0 < cost <= 20 and cost * 4 <= max(1, self.original_lines)
            and 1 <= self.hunks <= 2
        )


def line_diff(path: str, original: str, proposal: str) -> Changes:
    before = original.splitlines(keepends=True)
    after = proposal.splitlines(keepends=True)
    lines = list(unified_diff(before, after, f"a/{path}", f"b/{path}", n=1))
    # Skip just the two file headers. Count exactly the lines in the preview.
    prefixes = [line[0] for line in lines[2:]]
    return Changes(
        prefixes.count("+"), prefixes.count("-"), prefixes.count("@"), len(before),
        "".join(lines),
    )
