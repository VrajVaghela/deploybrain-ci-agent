"""Verify one bounded GitHub file patch against its pinned parent, without fuzz."""

import re

_HEADER = re.compile(r"(@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@)(?: .*)?")


def _range(start: str, count: str | None) -> tuple[int, int]:
    length = 1 if count is None else int(count)
    # Empty ranges name the line immediately before an insertion or deletion.
    offset = int(start) - bool(length)
    return offset, offset + length


def apply_patch(parent: str, patch: str, additions: int, deletions: int) -> tuple[str, str]:
    """Return reconstructed LF text and hunks stripped of unverified section titles."""
    if not parent.endswith("\n") or not patch:
        raise ValueError
    if any(type(n) is not int or n < 0 for n in (additions, deletions)):
        raise ValueError
    original = parent.splitlines(keepends=True)
    lines = patch.removesuffix("\n").split("\n")
    result = []
    verified = []
    cursor = index = 0
    while index < len(lines):
        header = _HEADER.fullmatch(lines[index])
        if not header:
            raise ValueError
        old, old_end = _range(header[2], header[3])
        new, new_end = _range(header[4], header[5])
        if not cursor <= old <= old_end <= len(original):
            raise ValueError
        result.extend(original[cursor:old])
        if new != len(result):
            raise ValueError
        verified.append(header[1])
        index += 1
        cursor = old
        changed = False
        while index < len(lines) and not lines[index].startswith("@@"):
            line = lines[index]
            if not line or line[0] not in " +-":
                raise ValueError
            body = line[1:] + "\n"
            if line[0] != "+":
                if cursor >= old_end or original[cursor] != body:
                    raise ValueError
                cursor += 1
            if line[0] != "-":
                result.append(body)
            if line[0] == "+":
                additions -= 1
                changed = True
            elif line[0] == "-":
                deletions -= 1
                changed = True
            verified.append(line)
            index += 1
        if not changed or cursor != old_end or len(result) != new_end:
            raise ValueError
    if additions or deletions:
        raise ValueError
    result.extend(original[cursor:])
    return "".join(result), "\n".join(verified) + "\n"
