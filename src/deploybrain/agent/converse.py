"""Translate transient C1 prompts and client-side Bedrock Converse messages."""

import json

from .ports import Prompt
from .protocol import Reply, Tool


def _spec(tool: Tool) -> dict:
    schema = {
        "type": "object",
        "properties": {name: {"type": "string"} for name in tool.fields},
        "required": list(tool.fields),
        "additionalProperties": False,
    }
    return {"toolSpec": {
        "name": tool.name, "description": tool.description, "inputSchema": {"json": schema},
    }}


def request_body(prompt: Prompt, model_id: str, max_tokens: int) -> dict:
    """Reconstruct history only from accepted reads. Never echo assistant prose."""
    context = json.dumps({
        "mode": prompt.mode, "category": prompt.category, "allowed_path": prompt.allowed_path,
        "requests_left": prompt.requests_left, "seconds_left": prompt.seconds_left,
        "log": prompt.log,
    }, ensure_ascii=False, allow_nan=False)
    messages = [{"role": "user", "content": [{"text": context}]}]
    for read in prompt.history:
        use = {
            "toolUseId": read.call_id, "name": read.tool,
            "input": {} if read.path is None else {"path": read.path},
        }
        result = {"toolUseId": read.call_id, "content": [{"text": read.result}]}
        messages.append({"role": "assistant", "content": [{"toolUse": use}]})
        messages.append({"role": "user", "content": [{"toolResult": result}]})
    return {
        "modelId": model_id,
        "system": [{"text": prompt.instructions + " Request at most one tool per turn."}],
        "messages": messages,
        "toolConfig": {"tools": [_spec(tool) for tool in prompt.tools]},
        "inferenceConfig": {"maxTokens": max_tokens},
    }


def _count(value: object) -> int | None:
    if type(value) is int and 0 <= value < 2**31:
        return value
    return None


def _tokens(usage: object) -> tuple[int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None
    # This profile has no cache pricing. Never quote ordinary rates for cached calls.
    if any(_count(usage.get(key, 0)) != 0 for key in ("cacheReadInputTokens", "cacheWriteInputTokens")):
        return None, None
    if usage.get("cacheDetails"):
        return None, None
    sent = _count(usage.get("inputTokens"))
    received = _count(usage.get("outputTokens"))
    if "totalTokens" in usage and sent is not None and received is not None:
        if _count(usage["totalTokens"]) != sent + received:
            return None, None
    return sent, received


def decode_response(response: dict) -> Reply:
    """Keep safe usage even on protocol failures. Let C1 validate all tool arguments."""
    sent, received = _tokens(response.get("usage"))
    denied = Reply("invalid", (), sent, received)
    stop = response.get("stopReason")
    output = response.get("output")
    if stop not in ("tool_use", "end_turn") or not isinstance(output, dict) or output.keys() != {"message"}:
        return denied
    message = output["message"]
    if not isinstance(message, dict) or message.keys() != {"role", "content"}:
        return denied
    blocks = message["content"]
    if message["role"] != "assistant" or not isinstance(blocks, list) or not blocks:
        return denied
    tools = []
    for block in blocks:
        if not isinstance(block, dict):
            return denied
        if block.keys() == {"text"} and isinstance(block["text"], str):
            continue
        if block.keys() != {"toolUse"} or tools:
            return denied
        use = block["toolUse"]
        if not isinstance(use, dict) or use.keys() != {"toolUseId", "name", "input"}:
            return denied
        tools.append({"id": use["toolUseId"], "name": use["name"], "input": use["input"]})
    return Reply(stop, tuple(tools), sent, received)
