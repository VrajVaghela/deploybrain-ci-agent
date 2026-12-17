from dataclasses import replace

import pytest

from agent.fakes import INPUT, PATH, REPLACEMENT, SCOPE, SOURCE, FakeSource
from deploybrain.policy.allocation import AllocationPolicy
from deploybrain.policy.changes import grounded, line_diff, parse_python, safe_version, substantive

POLICY = AllocationPolicy("123", "demo/blankets")


@pytest.mark.parametrize("lines,edits,added,removed,hunks,allowed", [
    (8, [4], 1, 1, 1, True),
    (7, [4], 1, 1, 1, False),
    (80, range(10), 10, 10, 1, True),
    (79, range(10), 10, 10, 1, False),
    (100, range(11), 11, 11, 1, False),
    (32, [1, 10], 2, 2, 2, True),
    (32, [1, 10, 20], 3, 3, 3, False),
])
def test_limits_count_the_rendered_diff(lines, edits, added, removed, hunks, allowed):
    before = [f"value_{i} = {i}\n" for i in range(lines)]
    after = before.copy()
    for i in edits:
        after[i] = f"value_{i} = None\n"
    changes = line_diff(PATH, "".join(before), "".join(after))
    assert (changes.added, changes.removed, changes.hunks) == (added, removed, hunks)
    assert changes.original_lines == lines
    assert changes.within_limits() is allowed
    assert changes.text.count("\n@@ ") == hunks
    assert "value_" not in repr(changes)


@pytest.mark.parametrize("count", [20, 21])
def test_large_deletion(count):
    lines = [f"{i}\n" for i in range(100)]
    change = line_diff(PATH, "".join(lines), "".join(lines[count:]))
    assert (change.added, change.removed) == (0, count)
    assert change.within_limits() is (count == 20)


@pytest.mark.parametrize("version", [
    "", " \n", "a\r\n", "a", "a\0\n", "a\u202e\n", "\ufeffa\n", "\ud800\n",
    "# coding: latin-1\n", "~~~python\n", "--- a/file\n", "+++ b/file\n", "diff --git a b\n",
    "token='canary'\n", "ghp_canary\n", "é" * 4096 + "\n",
])
def test_reject_unsafe_file_version(version):
    assert not safe_version(version, lambda _: True)


def test_byte_limit_and_configured_screening():
    version = "é" * 4095 + "a\n"
    assert safe_version(version, lambda _: True)
    assert not safe_version(version, lambda _: "yes")
    assert not safe_version(version, lambda _: False)


@pytest.mark.parametrize("proposal", [
    SOURCE, SOURCE.replace(" < ", "<"), SOURCE + "# canary\n", "\n" + SOURCE,
])
def test_trivia_is_not_a_substantive_change(proposal):
    assert not substantive(SOURCE, proposal)
    assert substantive(SOURCE, REPLACEMENT)


def test_replay_requires_an_exact_complete_patch_and_relevant_edit():
    source = FakeSource()
    diff = source.diff
    assert grounded(diff, source.file, REPLACEMENT)
    assert not grounded(diff, source.file, SOURCE.replace("ledger", "log"))
    for fault in (
        dict(scope=replace(SCOPE, head_sha="c" * 40)), dict(parent_sha=SCOPE.head_sha),
        dict(blob_id="c" * 40), dict(parent_text=None), dict(parent_text=SOURCE),
        dict(text=diff.text.replace(PATH, "other.py")), dict(text=diff.text[:-1]),
    ):
        assert not grounded(replace(diff, **fault), source.file, REPLACEMENT)


def test_policy_is_bound_to_an_approved_repository_and_diagnostic():
    assert POLICY.applies_to(SCOPE) and POLICY.supports(INPUT)
    assert not POLICY.applies_to(replace(SCOPE, repo="other/blankets"))
    assert not POLICY.applies_to(replace(SCOPE, attempt=replace(SCOPE.attempt, repository_id="999")))
    assert not POLICY.applies_to(replace(SCOPE, allowed_path="src/other.py"))
    assert not POLICY.supports(replace(INPUT, log=replace(INPUT.log, text="AssertionError")))
    assert POLICY.approves(SOURCE, REPLACEMENT, REPLACEMENT, parse_python(REPLACEMENT))
    assert not POLICY.approves(SOURCE, REPLACEMENT, SOURCE, parse_python(REPLACEMENT))


@pytest.mark.parametrize("old,new", [
    ("can_allocate", "other"), ("requested", "count"), ("available", "stock"),
    ("def can_", "async def can_"), ("def can_", "@wrapper\ndef can_"),
    ("return requested", "return not requested"), (" < available", " < available < 10"),
    (" < available", " < (available + 1)"), (" < available", " < 12"),
])
def test_even_a_parent_revert_requires_the_specific_scope_and_operands(old, new):
    original = SOURCE.replace(old, new)
    parent = original.replace(" < ", " <= ", 1)
    assert not POLICY.approves(original, parent, parent, parse_python(parent))


@pytest.mark.parametrize("extra", [
    " # canary", " or True", "; print('canary')", "\nimport os", "  ",
])
def test_parent_cannot_smuggle_a_second_edit(extra):
    parent = REPLACEMENT.rstrip() + extra + "\n"
    assert not POLICY.approves(SOURCE, parent, parent, parse_python(parent))
