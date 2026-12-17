"""Provider-neutral tool declarations and strict parsing of untrusted replies."""

import re
from dataclasses import dataclass, field

MAX_BYTES = 8 * 1024


class Stop(Exception):
    """Internal control flow. Only fixed reason codes may cross the boundary."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    # Every field is a required string. Additional keys are forbidden.
    fields: tuple[str, ...]


TOOLS = (
    Tool("read_diff", "Inspect the triggering change.", ()),
    Tool("read_file", "Read the complete allowed file.", ("path",)),
    Tool("propose_fix", "Submit one full replacement for review.", ("path", "new_content")),
)


@dataclass(frozen=True)
class Reply:
    stop: str
    tools: tuple[dict, ...] = field(default=(), repr=False)
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    path: str | None = field(default=None, repr=False)
    new_content: str | None = field(default=None, repr=False)


def bounded_text(value: object) -> bool:
    if not isinstance(value, str) or len(value) > MAX_BYTES:
        return False
    try:
        return len(value.encode("utf-8")) <= MAX_BYTES
    except UnicodeEncodeError:
        return False


def parse_reply(reply: Reply, allowed_path: str) -> Call:
    if not isinstance(reply, Reply) or not isinstance(reply.tools, tuple):
        raise Stop("tool_denied")
    if reply.stop == "end_turn" and not reply.tools:
        raise Stop("no_proposal")
    if reply.stop != "tool_use" or len(reply.tools) != 1:
        raise Stop("tool_denied")

    block = reply.tools[0]
    if not isinstance(block, dict) or block.keys() != {"id", "name", "input"}:
        raise Stop("tool_denied")
    key, name, args = block["id"], block["name"], block["input"]
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
        raise Stop("tool_denied")
    tool = next((tool for tool in TOOLS if tool.name == name), None)
    if not tool or not isinstance(args, dict) or args.keys() != set(tool.fields):
        raise Stop("tool_denied")
    if not all(bounded_text(value) for value in args.values()):
        raise Stop("tool_denied")
    # A proposal is terminal data. Preserve its actual path for a V2 refusal.
    if name == "read_file" and args["path"] != allowed_path:
        raise Stop("tool_denied")
    return Call(key, name, **args)
