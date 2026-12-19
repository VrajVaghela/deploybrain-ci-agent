"""One short tool exchange or one synthetic C6 case through C4 and Gate A."""

import re
import secrets
from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from botocore.loaders import Loader
from botocore.model import ServiceModel
from botocore.validate import validate_parameters

from deploybrain.agent.bedrock import BedrockProvider, check_client
from deploybrain.agent.converse import decode_response, request_body
from deploybrain.agent.github import GitHubSource, shareable
from deploybrain.agent.loop import investigate
from deploybrain.agent.meter import Meter
from deploybrain.agent.ports import BudgetExhausted, Exchange, Prompt
from deploybrain.contracts import Candidate, InvestigationInput, Limits, Validation
from deploybrain.ingestion.classify_route import PILOT_MODEL
from deploybrain.ingestion.ports_impl import LeaseGuard, build_ports, build_scope, safe_to_share
from deploybrain.ingestion.webhook import FailedRun, collect
from deploybrain.observability.events import MemoryEvents
from deploybrain.observability.replay.bundle import BUNDLES_DIR, load
from deploybrain.offline.fixtures import CASES, HEAD, POLICY, Objects
from deploybrain.policy.validation import validate

from .nova import (
    CALLS, HOLDS, MODEL, OUTPUT, RATES, REGION, VERSION, input_bound, nova_body,
)


def prepare():
    """Pin what can enter inference independently of the replay bundle's own seals."""
    fixture = CASES["preview"]
    run = FailedRun(POLICY.repository_id, "8001", 1, POLICY.repo, HEAD)
    collected = collect(run, fixture.read_log, prefix="bedrock-")
    log = collected.log
    bundle = load(BUNDLES_DIR / "pilot-preview.json")
    if (
        log.attempt != run.attempt or log.head_sha != HEAD or log.repo != POLICY.repo
        or log.text != "tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False"
        or not shareable(log.text, safe_to_share)
        or bundle.digests["source"] != "cf7381dd416f0e7e0b836fdf361e6b8e04666e4e53ca639734cd272a5faa4b1c"
        or sha256(PILOT_MODEL.read_bytes()).hexdigest()
        != "04c92a4179832b41129a588b651fef1db8e3a715728e91290a4db4d8df1cf0d2"
    ):
        raise ValueError("unverified pilot")
    route = collected.route(model_path=PILOT_MODEL)
    if not route.eligible or route.mode != "ml" or route.category != "test_failure":
        raise ValueError("route unavailable")
    scope = build_scope(log, uuid4().hex, POLICY.path)
    return log, route, scope, Objects(scope, bundle.source)


def probe_body() -> dict:
    return {
        "modelId": MODEL,
        "messages": [{"role": "user", "content": [{"text": (
            "Call read_code exactly once with no arguments. After you receive the tool result, "
            "reply with only the exact code it returns. No other text."
        )}]}],
        "toolConfig": {"tools": [{"toolSpec": {
            "name": "read_code", "description": "Return a synthetic test code.",
            "inputSchema": {"json": {"type": "object", "properties": {}, "required": []}},
        }}], "toolChoice": {"tool": {"name": "read_code"}}},
        "inferenceConfig": {"maxTokens": OUTPUT["qualify"]},
    }


def add_result(body: dict, call_id: str, code: str) -> None:
    del body["toolConfig"]["toolChoice"]
    body["messages"].extend([
        {"role": "assistant", "content": [{"toolUse": {
            "toolUseId": call_id, "name": "read_code", "input": {},
        }}]},
        {"role": "user", "content": [{"toolResult": {
            "toolUseId": call_id, "content": [{"text": code}],
        }}]},
    ])


def preflight() -> dict:
    log, route, scope, transport = prepare()
    source = GitHubSource(transport, safe_to_share)
    diff = source.read_diff(scope, lambda: 45)
    file = source.read_file(scope, lambda: 45)
    history = (
        Exchange("read_diff", "d" * 64, None, diff.text),
        Exchange("read_file", "f" * 64, POLICY.path, file.text),
    )
    loader = Loader(extra_search_paths=[Loader.BUILTIN_DATA_PATH], include_default_search_paths=False)
    model = ServiceModel(loader.load_service_model("bedrock-runtime", "service-2"))
    shape = model.operation_model("Converse").input_shape
    probe = probe_body()
    validate_parameters(nova_body(probe), shape)
    add_result(probe, "q" * 64, "PILOT123456")
    validate_parameters(nova_body(probe), shape)
    for n in range(3):
        prompt = Prompt(log.text, route.mode, route.category, POLICY.path, 3 - n, 45, history[:n])
        validate_parameters(nova_body(request_body(prompt, MODEL, OUTPUT["investigate"])), shape)
    return {
        "state": "preflight_ok", "mode": "offline", "requests": 0, "target": MODEL,
        "region": REGION, "reservation_nanos": HOLDS, "prices": prices(), "route": route.category,
    }


def qualify(client, meter, clock, deadline: float) -> dict:
    body = probe_body()

    def send(ordinal):
        check_client(client, REGION, deadline - clock.monotonic())
        meter.reserve(ordinal, input_bound(body))
        start = clock.monotonic()
        sent = received = None
        try:
            reply = client.converse(**body)
            sent, received = reply["usage"]["inputTokens"], reply["usage"]["outputTokens"]
        finally:
            meter.finish(sent, received, int(1000 * (clock.monotonic() - start)))
        if clock.monotonic() >= deadline:
            raise BudgetExhausted
        return reply

    first = decode_response(send(1))
    if first.stop != "tool_use" or len(first.tools) != 1:
        return {"state": "needs_review", "reason": "probe_tool_denied"}
    call = first.tools[0]
    if (call["name"] != "read_code" or call["input"] != {}
            or not isinstance(call["id"], str) or not re.fullmatch("[A-Za-z0-9_-]{1,64}", call["id"])):
        return {"state": "needs_review", "reason": "probe_tool_denied"}
    code = f"PILOT{secrets.randbelow(1_000_000):06d}"
    add_result(body, call["id"], code)
    last = send(2)
    end = decode_response(last)
    if end.stop != "end_turn" or end.tools:
        return {"state": "needs_review", "reason": "probe_result_mismatch"}
    blocks = last["output"]["message"]["content"]
    if len(blocks) != 1 or blocks[0]["text"].strip() != code:
        return {"state": "needs_review", "reason": "probe_result_mismatch"}
    return {"state": "qualified", "reason": "tool_round_trip"}


def review(client, meter, clock, deadline: float, pilot) -> dict:
    log, route, scope, transport = pilot
    guard = LeaseGuard(scope, clock, seconds=deadline - clock.monotonic())
    end = clock.now() + timedelta(seconds=deadline - clock.monotonic())
    data = InvestigationInput(
        log, route, scope.session_id, POLICY.path, end, end, Limits(max_requests=CALLS["investigate"]),
    )
    events = MemoryEvents()
    provider = BedrockProvider(
        scope, MODEL, REGION, clock, guard, meter, lambda _: client, input_bound, safe_to_share,
    )
    ports = build_ports(
        scope, provider, transport=transport, clock=clock, events=events, guard=guard,
    )
    with ports.session:
        result = investigate(data, ports)
        if isinstance(result, Candidate):
            result = validate(result, ports, policy=POLICY, current_head_sha=HEAD)
    report = {
        "state": "needs_review", "reason": result.reason, "ci": "unknown",
        "evidence": list(result.evidence_ids), "confidence": route.confidence,
        "reads": [s.tool for s in events.steps if s.kind == "tool_observed"],
        "proposals": sum(s.kind == "candidate_received" for s in events.steps),
    }
    if isinstance(result, Validation):
        report["checks"] = {c.code: c.result for c in result.checks}
        if result.reason == "preview_only" and result.safe_diff:
            report.update(state="preview_ready", added=result.added, removed=result.removed,
                          candidate_digest=result.candidate_digest, safe_diff=result.safe_diff)
    return report


def prices():
    return {**asdict(RATES), "as_of": RATES.as_of.isoformat()}


def execute(action, client, clock, deadline, pilot=None) -> dict:
    meter = Meter(RATES, HOLDS[action], max_output=OUTPUT[action])
    try:
        if action == "qualify":
            result = qualify(client, meter, clock, deadline)
        else:
            result = review(client, meter, clock, deadline, pilot)
        if clock.monotonic() >= deadline:
            raise BudgetExhausted
    except BudgetExhausted:
        result = {"state": "needs_review", "reason": "budget_exhausted"}
    except Exception:
        result = {"state": "needs_review", "reason": "provider_unavailable"}

    costs = [m.estimated_nanos for m in meter.measurements]
    if costs:
        result.update(model_id=MODEL, region=REGION, prompt_version=VERSION, prices=prices())
    result.update(
        requests=len(costs), measurements=[asdict(m) for m in meter.measurements],
        estimated_nanos=None if None in costs else sum(costs),
    )
    return result
