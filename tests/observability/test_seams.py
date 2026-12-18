"""Contract tests pinning the upstream seams Track D depends on."""

import dataclasses
import inspect

from deploybrain.agent.loop import investigate
from deploybrain.agent.meter import Measurement, Rates
from deploybrain.agent.ports import Events, Usage
from deploybrain.contracts import AttemptKey, Check, CleanedLog, Handoff, Route, Validation
from deploybrain.ingestion.ports_impl import build_ports
from deploybrain.observability.events import MemoryEvents
from deploybrain.policy.allocation import AllocationPolicy
from deploybrain.policy.validation import validate


def _field_names(cls: type) -> tuple[str, ...]:
    return tuple(f.name for f in dataclasses.fields(cls))


def test_events_emit_step_signature() -> None:
    sig = inspect.signature(Events.emit_step)
    assert tuple(sig.parameters) == (
        "self",
        "incident_id",
        "session_id",
        "kind",
        "tool",
        "summary",
        "evidence_ids",
        "duration_ms",
        "usage",
    )


def test_memory_events_matches_events_protocol_signature() -> None:
    expected = tuple(inspect.signature(Events.emit_step).parameters)
    actual = tuple(inspect.signature(MemoryEvents.emit_step).parameters)
    assert actual == expected


def test_contract_dataclass_fields() -> None:
    assert _field_names(Usage) == ("ordinal", "input_tokens", "output_tokens")
    assert _field_names(AttemptKey) == ("repository_id", "workflow_run_id", "run_attempt")
    assert _field_names(CleanedLog) == (
        "incident_id",
        "attempt",
        "repo",
        "head_sha",
        "failing_path",
        "text",
        "evidence_ids",
        "cleaner_version",
    )
    assert _field_names(Route) == (
        "incident_id",
        "mode",
        "category",
        "confidence",
        "threshold",
        "model_version",
        "evidence_ids",
        "eligible",
        "reason",
    )
    assert _field_names(Check) == ("code", "result", "summary")
    assert _field_names(Validation) == (
        "checks",
        "candidate_digest",
        "safe_diff",
        "evidence_ids",
        "reason",
        "policy_version",
        "added",
        "removed",
        "hunks",
        "ci",
    )
    assert _field_names(Handoff) == ("reason", "evidence_ids")
    assert _field_names(Rates) == ("as_of", "input_nanos", "output_nanos")
    assert _field_names(Measurement) == ("usage", "duration_ms", "estimated_nanos")


def test_build_ports_accepts_events_keyword() -> None:
    sig = inspect.signature(build_ports)
    param = sig.parameters["events"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is None


def test_investigate_and_validate_signatures() -> None:
    inv = inspect.signature(investigate)
    assert tuple(inv.parameters) == ("input", "ports")

    val = inspect.signature(validate)
    assert tuple(val.parameters) == ("candidate", "ports", "policy", "current_head_sha")
    assert val.parameters["policy"].kind is inspect.Parameter.KEYWORD_ONLY
    assert val.parameters["current_head_sha"].kind is inspect.Parameter.KEYWORD_ONLY

    assert AllocationPolicy.version == "allocation-v1"
    assert AllocationPolicy.path == "src/dispatch/allocation.py"


def test_negative_missing_emit_step_parameter_detected() -> None:
    class BrokenSink:
        def emit_step(self, incident_id: str, session_id: str) -> None:
            pass

    expected = tuple(inspect.signature(Events.emit_step).parameters)
    actual = tuple(inspect.signature(BrokenSink.emit_step).parameters)
    assert actual != expected
