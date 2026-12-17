"""Synthetic Converse data only. No SDK imports, credential discovery or network."""

from dataclasses import replace
from datetime import date
from types import SimpleNamespace

from deploybrain.agent.bedrock import BedrockProvider
from deploybrain.agent.meter import Meter, Rates

from .fakes import PATH, REPLACEMENT, SCOPE
from .git_fakes import Objects, investigation

MODEL, REGION = "synthetic-model", "offline-region"
RATES = Rates(date(2026, 12, 17), 2, 5)  # Invented. Never use as AWS prices.


def tool_response(key, name, **args):
    return {
        "stopReason": "tool_use",
        "output": {"message": {"role": "assistant", "content": [
            {"text": "canary assistant prose"},
            {"toolUse": {"toolUseId": key, "name": name, "input": args}},
        ]}},
        "usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120},
        "metrics": {"latencyMs": 999},
        "ResponseMetadata": {"HTTPStatusCode": 200, "RetryAttempts": 0, "RequestId": "canary"},
    }


DIFF = tool_response("change", "read_diff")
FILE = tool_response("target", "read_file", path=PATH)
FIX = tool_response("proposal", "propose_fix", path=PATH, new_content=REPLACEMENT)


class Client:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []
        self.windows = []
        self.meta = SimpleNamespace(region_name=REGION, config=SimpleNamespace(
            connect_timeout=0.25, read_timeout=0.5, retries={"total_max_attempts": 1},
        ))

    def for_window(self, seconds_left):
        self.windows.append(seconds_left)
        return self

    def converse(self, **body):
        self.requests.append(body)
        item = next(self.replies)
        if callable(item):
            item = item()
        if isinstance(item, Exception):
            raise item
        return item


def offline(*replies, scope=SCOPE, meter=None, input_bound=lambda body: 500):
    client = Client(replies)
    objects = Objects(scope=scope)
    ports = investigation(objects, scope=scope)
    provider = BedrockProvider(
        scope, MODEL, REGION, ports.clock, ports.guard,
        meter or Meter(RATES, 100000), client.for_window, input_bound, ports.source.safe_to_share,
    )
    return replace(ports, provider=provider), client, objects
