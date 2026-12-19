"""Use the real SDK request/response models with synthetic data only."""

import json
import socket
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from botocore.stub import Stubber

from deploybrain.bedrock import nova, pilot, runner
from deploybrain.bedrock.__main__ import main
from deploybrain.observability.replay.bundle import BUNDLES_DIR, load
from deploybrain.offline.fixtures import Clock, POLICY

NOW = datetime(2026, 12, 19, 9, tzinfo=UTC)
PATH = POLICY.path
SOURCE = load(BUNDLES_DIR / "pilot-preview.json").source


def response(name=None, **args):
    content = [{"text": "PILOT123456"}]
    if name:
        content = [{"text": "canary prose"}, {"toolUse": {
            "toolUseId": f"tooluse_{name}", "name": name, "input": args,
        }}]
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": "tool_use" if name else "end_turn",
        "usage": {"inputTokens": 423, "outputTokens": 37, "totalTokens": 460,
                  "cacheReadInputTokens": 0, "cacheWriteInputTokens": 0},
        "metrics": {"latencyMs": 512}, "performanceConfig": {"latency": "standard"},
        "serviceTier": {"type": "default"},
        "ResponseMetadata": {
            "HTTPStatusCode": 200, "RetryAttempts": 0, "RequestId": "canary request id",
            "HTTPHeaders": {"x-amzn-requestid": "canary header"},
        },
    }


DIFF = response("read_diff")
FILE = response("read_file", path=PATH)
FIX = response("propose_fix", path=PATH, new_content=SOURCE["parent_text"])
PROBE = response("read_code")
PRICE = 423 * 60 + 37 * 240


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def blocked(*args, **kwargs):
        pytest.fail("unexpected external access")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(runner, "ledger_path", lambda: tmp_path / "c7.db")
    monkeypatch.setattr(runner, "bounded", blocked)
    monkeypatch.setattr(pilot.secrets, "randbelow", lambda _: 123456)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "absent"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "absent"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_PROFILE", raising=False)
    monkeypatch.setenv("AWS_ENDPOINT_URL", "https://canary.invalid")
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "https://canary.invalid")
    monkeypatch.setenv("CLOUDWATCH_ENABLED", "1")
    monkeypatch.setenv("DATABASE_URL", "canary")
    monkeypatch.setenv("CLASSIFIER_PATH", "canary")


@pytest.fixture
def stub(monkeypatch):
    session = nova.boto3.session.Session(aws_access_key_id="test", aws_secret_access_key="test")
    monkeypatch.setattr(nova.boto3.session, "Session", lambda: session)
    return nova.NovaClient()


def simulate(monkeypatch, *replies, action="investigate", clock=None):
    requests = []
    items = iter(replies)

    def converse(**body):
        requests.append(deepcopy(body))
        item = next(items)
        if isinstance(item, Exception):
            raise item
        return item() if callable(item) else item

    config = SimpleNamespace(connect_timeout=2, read_timeout=10, retries={"total_max_attempts": 1})
    meta = SimpleNamespace(config=config, endpoint_url=nova.ENDPOINT, region_name=nova.REGION)
    sdk = SimpleNamespace(meta=meta, converse=converse)
    session = SimpleNamespace(client=lambda *a, **kw: sdk)
    monkeypatch.setattr(nova.boto3.session, "Session", lambda: session)
    client = nova.NovaClient()
    case = pilot.prepare() if action == "investigate" else None
    report = pilot.execute(action, client, clock or Clock(NOW), 45, case)
    assert "canary" not in json.dumps(report)
    return report, requests


def test_sdk_pinned_and_three_turn_gate_a(stub):
    assert stub.meta.endpoint_url == nova.ENDPOINT
    assert stub.meta.config.retries["total_max_attempts"] == 1
    with Stubber(stub.sdk) as aws:
        for reply in (DIFF, FILE, FIX):
            aws.add_response("converse", reply)
        result = pilot.execute("investigate", stub, Clock(NOW), 45, pilot.prepare())
        aws.assert_no_pending_responses()
    assert result["state"] == "preview_ready"
    assert result["checks"] == {f"V{i}": "pass" for i in range(1, 10)}
    assert result["ci"] == "unknown"
    assert result["evidence"] == ["E1", "E2", "E3"]
    assert result["added"] == result["removed"] == result["proposals"] == 1
    assert result["reads"] == ["read_diff", "read_file"]
    assert result["estimated_nanos"] == 3 * PRICE
    assert "canary" not in json.dumps(result)


def test_sdk_probe(stub):
    with Stubber(stub.sdk) as aws:
        aws.add_response("converse", PROBE)
        aws.add_response("converse", response())
        result = pilot.execute("qualify", stub, Clock(NOW), 45)
        aws.assert_no_pending_responses()
    assert result["state"] == "qualified"
    assert result["requests"] == 2 and result["estimated_nanos"] == 2 * PRICE


def test_cli_qualification_to_preview_with_one_private_ledger(stub, monkeypatch, capsys):
    monkeypatch.setenv("DEPLOYBRAIN_BEDROCK_RUN_NANOS", "3000000")
    monkeypatch.setenv("DEPLOYBRAIN_BEDROCK_DAY_NANOS", str(2 * PRICE + nova.HOLDS["investigate"]))
    monkeypatch.setattr(runner, "SystemClock", lambda: Clock(NOW))
    monkeypatch.setattr(runner, "bounded", lambda action, clock, deadline, case:
                        pilot.execute(action, stub, clock, deadline, case))
    with Stubber(stub.sdk) as aws:
        for reply in (PROBE, response(), DIFF, FILE, FIX):
            aws.add_response("converse", reply)
        assert main(["qualify", "--authorize-live"]) == 0
        qualified = json.loads(capsys.readouterr().out)
        assert main(["investigate", "--authorize-live"]) == 0
        preview = json.loads(capsys.readouterr().out)
        aws.assert_no_pending_responses()
        assert main(["investigate", "--authorize-live"]) == 1
        assert "budget_exhausted" in capsys.readouterr().out
    with closing(sqlite3.connect(runner.ledger_path())) as db:
        rows = db.execute("SELECT state, debit, report FROM runs ORDER BY rowid").fetchall()
    assert [(s, d) for s, d, _ in rows] == [("qualified", 2 * PRICE), ("preview_ready", 3 * PRICE)]
    assert [json.loads(r) for _, _, r in rows] == [qualified, preview]
    assert "canary" not in repr(rows) and "PILOT123456" not in repr(rows)
    assert "new_content" not in repr(rows) and "toolUseId" not in repr(rows)


def test_sdk_denial_has_no_retry_or_error_text(stub):
    with Stubber(stub.sdk) as aws:
        aws.add_client_error("converse", "AccessDeniedException", "canary", 403)
        result = pilot.execute("investigate", stub, Clock(NOW), 45, pilot.prepare())
        aws.assert_no_pending_responses()
    assert result["requests"] == 1 and result["estimated_nanos"] is None
    assert result["reason"] == "provider_unavailable"
    assert "canary" not in json.dumps(result)


def test_probe_requires_correlated_tool_result(monkeypatch):
    result, bodies = simulate(monkeypatch, PROBE, response(), action="qualify")
    assert result["state"] == "qualified"
    assert len(bodies) == 2
    assert "PILOT123456" not in repr(bodies[0])
    assert bodies[1]["messages"][-1]["content"] == [{"toolResult": {
        "toolUseId": "tooluse_read_code", "content": [{"text": "PILOT123456"}],
    }}]
    assert "toolChoice" not in bodies[1]["toolConfig"]
    assert "canary" not in repr(bodies)


@pytest.mark.parametrize("replies", [
    [response()], [DIFF], [response("read_code", extra="bad")],
    [PROBE, PROBE], [PROBE, {**response(), "stopReason": "max_tokens"}],
    [PROBE, {"output": {"message": {"role": "assistant", "content": [{"text": "other"}]}},
             "stopReason": "end_turn", "usage": PROBE["usage"], "ResponseMetadata": PROBE["ResponseMetadata"]}],
    [TimeoutError("canary")], [{**PROBE, "usage": {}}],
])
def test_failed_exchange_never_qualifies(monkeypatch, replies):
    result, bodies = simulate(monkeypatch, *replies, action="qualify")
    assert result["state"] == "needs_review"
    assert len(bodies) == len(replies)


def test_only_pinned_data_and_nova_schemas_leave_worker(monkeypatch):
    result, bodies = simulate(monkeypatch, DIFF, FILE, FIX)
    assert result["state"] == "preview_ready"
    assert len(bodies) == 3
    for body in bodies:
        assert "canary" not in repr(body) and "org/blanket-drive" not in repr(body)
        assert body["modelId"] == nova.MODEL
        for tool in body["toolConfig"]["tools"]:
            assert set(tool["toolSpec"]["inputSchema"]["json"]) == {"type", "properties", "required"}
    assert "return requested" not in repr(bodies[0])
    assert bodies[2]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"] == SOURCE["file_text"]
    assert json.dumps(SOURCE["parent_text"]) not in json.dumps(bodies)


def test_unread_and_bad_args_fail_closed(monkeypatch):
    result, _ = simulate(monkeypatch, DIFF, FIX)
    assert result["reason"] == "policy_rejected"
    assert result["checks"]["V3"] == "fail"
    assert result["requests"] == 2 and "safe_diff" not in result
    result, _ = simulate(monkeypatch, response("read_diff", extra="canary"))
    assert result["reason"] == "tool_denied" and not result["reads"]


@pytest.mark.parametrize("changes", [
    {"usage": {}}, {"usage": {"inputTokens": 1, "outputTokens": 1}},
    {"usage": {**DIFF["usage"], "totalTokens": 999}},
    {"usage": {**DIFF["usage"], "outputTokens": True}},
    {"usage": {**DIFF["usage"], "cacheDetails": [{}]}},
    {"usage": {**DIFF["usage"], "cacheWriteInputTokens": 5}},
    {"usage": {**DIFF["usage"], "cacheReadInputTokens": True}},
    {"usage": {**DIFF["usage"], "otherTokens": 3}},
    {"ResponseMetadata": {"HTTPStatusCode": 200, "RetryAttempts": 1}},
    {"ResponseMetadata": {}}, {"serviceTier": {"type": "flex"}},
    {"performanceConfig": {"latency": "optimized"}},
])
def test_unpriced_or_ambiguous_response_never_authorizes_read(monkeypatch, changes):
    result, bodies = simulate(monkeypatch, {**DIFF, **changes})
    assert result["reason"] == "provider_unavailable" and not result["reads"]
    assert result["estimated_nanos"] is None and len(bodies) == 1


def test_late_result_still_charged_and_dropped(monkeypatch):
    clock = Clock(NOW)

    def late():
        clock.ms += 46000
        return DIFF

    result, bodies = simulate(monkeypatch, late, clock=clock)
    assert len(bodies) == 1 and result["reason"] == "budget_exhausted"
    assert result["estimated_nanos"] == PRICE and "safe_diff" not in result


def test_preflight_never_constructs_client_or_ledger(monkeypatch, capsys):
    monkeypatch.setattr(nova.boto3.session, "Session", lambda: pytest.fail("credential discovery"))
    assert main(["preflight"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "offline" and result["requests"] == 0
    assert result["reservation_nanos"] == {"qualify": 1501440, "investigate": 2897280}
    assert not runner.ledger_path().exists()


def test_drifted_pilot_cannot_dispatch(monkeypatch, capsys):
    bundle = load(BUNDLES_DIR / "pilot-preview.json")
    bundle.digests["source"] = "resealed"
    monkeypatch.setattr(pilot, "load", lambda _: bundle)
    assert main(["investigate", "--authorize-live"]) == 1
    assert "local_check_failed" in capsys.readouterr().out
    assert not runner.ledger_path().exists()
