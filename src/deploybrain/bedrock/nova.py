"""The only live transport for the Nova Lite pilot."""

import json
from datetime import date

import boto3
from botocore.config import Config

from deploybrain.agent.bedrock import ProviderError
from deploybrain.agent.meter import Rates

MODEL = "amazon.nova-lite-v1:0"
REGION = "us-east-1"
ENDPOINT = f"https://bedrock-runtime.{REGION}.amazonaws.com"
VERSION = "nova-pilot-v1"
RATES = Rates(date(2026, 12, 19), 60, 240)
INPUT = 12_000
OUTPUT = {"qualify": 128, "investigate": 1024}
CALLS = {"qualify": 2, "investigate": 3}
HOLDS = {name: count * RATES.cost(INPUT, OUTPUT[name]) for name, count in CALLS.items()}
TIMEOUT = 12


def input_bound(body: dict) -> int:
    # Reserve the entire C4 allowance even for our tiny pinned ASCII requests.
    # The independent size check is a drift alarm, never a tokenizer.
    encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("ascii")
    if body["modelId"] != MODEL or len(encoded) > 4096:
        raise ProviderError
    return INPUT


def nova_body(body: dict) -> dict:
    # Nova v1 supports only type/properties/required at the schema root.
    # parse_reply still enforces exact keys on every incoming call.
    for item in body["toolConfig"]["tools"]:
        spec = item["toolSpec"]
        spec["inputSchema"]["json"].pop("additionalProperties", None)
        if spec["name"] == "propose_fix":
            spec["description"] = (
                "Submit the complete corrected file for review after both reads. "
                "Preserve all unrelated text, indentation, blank lines and the final newline."
            )
    body["inferenceConfig"]["temperature"] = 0.01
    input_bound(body)
    return body


def check_response(reply: dict) -> None:
    """Require one standard uncached response with complete, coherent accounting."""
    meta = reply.get("ResponseMetadata", {})
    usage = reply.get("usage", {})
    if (
        "Error" in reply or meta.get("HTTPStatusCode") != 200
        or type(meta.get("RetryAttempts")) is not int or meta["RetryAttempts"] != 0
        or reply.get("performanceConfig", {"latency": "standard"}) != {"latency": "standard"}
        or reply.get("serviceTier", {"type": "default"}) != {"type": "default"}
        or not isinstance(usage, dict)
        or usage.keys() - {"inputTokens", "outputTokens", "totalTokens",
                           "cacheReadInputTokens", "cacheWriteInputTokens", "cacheDetails"}
        or usage.get("cacheDetails", []) != []
    ):
        raise ProviderError
    for key in ("cacheReadInputTokens", "cacheWriteInputTokens"):
        if type(usage.get(key, 0)) is not int or usage.get(key, 0) != 0:
            raise ProviderError
    for key in ("inputTokens", "outputTokens", "totalTokens"):
        if type(usage.get(key)) is not int or not 0 < usage[key] < 2**31:
            raise ProviderError
    if usage["inputTokens"] + usage["outputTokens"] != usage["totalTokens"]:
        raise ProviderError


class NovaClient:
    """Construct only in the authorized child, after a committed spend reservation."""

    def __init__(self):
        self.sdk = boto3.session.Session().client(
            "bedrock-runtime", region_name=REGION, endpoint_url=ENDPOINT, verify=True,
            config=Config(
                retries={"total_max_attempts": 1, "mode": "standard"},
                connect_timeout=2, read_timeout=TIMEOUT - 2,
                ignore_configured_endpoint_urls=True,
            ),
        )
        self.meta = self.sdk.meta
        if self.meta.endpoint_url != ENDPOINT or self.meta.region_name != REGION:
            raise ProviderError

    def converse(self, **body):
        reply = self.sdk.converse(**nova_body(body))
        check_response(reply)
        return reply
