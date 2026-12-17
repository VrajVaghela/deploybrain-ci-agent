import pytest

from deploybrain.agent.protocol import Call, Reply, Stop, parse_reply

PATH = "src/dispatch/allocation.py"
DIFF = {"id": "d", "name": "read_diff", "input": {}}


def test_preserves_full_replacement_at_byte_limit_but_omits_it_from_repr():
    content = "é" * 4096
    block = {"id": "p-1", "name": "propose_fix", "input": {"path": PATH, "new_content": content}}
    reply = Reply("tool_use", (block,))
    call = parse_reply(reply, PATH)
    assert call == Call("p-1", "propose_fix", PATH, content)
    assert content not in repr(call) + repr(reply)


@pytest.mark.parametrize("reply", [
    Reply("tool_use"),
    Reply("tool_use", (DIFF, DIFF)),
    Reply("end_turn", (DIFF,)),
    Reply("max_tokens", (DIFF,)),
    Reply("refusal"),
    Reply("unexpected"),
    Reply("tool_use", (None,)),
    Reply("tool_use", ({"id": "d", "name": "read_diff"},)),
    Reply("tool_use", ({**DIFF, "extra": True},)),
])
def test_malformed_stop_or_block_is_denied(reply):
    with pytest.raises(Stop, match="^tool_denied$"):
        parse_reply(reply, PATH)


@pytest.mark.parametrize("overrides", [
    {"id": ""},
    {"id": 1},
    {"id": "bad\nid"},
    {"name": "search_log"},
    {"name": "read_file"},
    {"input": None},
    {"input": {"sha": "main"}},
    {"name": "read_file", "input": {"path": [PATH]}},
    {"name": "read_file", "input": {"path": "../" + PATH}},
    {"name": "read_file", "input": {"path": PATH, "ref": "main"}},
    {"name": "propose_fix", "input": {"path": PATH}},
    {"name": "propose_fix", "input": {"path": PATH, "new_content": False}},
    {"name": "propose_fix", "input": {"path": PATH, "new_content": "\ud800"}},
    {"name": "propose_fix", "input": {"path": PATH, "new_content": "é" * 4097}},
    {"name": "propose_fix", "input": {"path": PATH, "new_content": "x", "evidence_ids": ["E3"]}},
])
def test_only_declared_inputs_are_accepted(overrides):
    with pytest.raises(Stop, match="^tool_denied$"):
        parse_reply(Reply("tool_use", ({**DIFF, **overrides},)), PATH)
