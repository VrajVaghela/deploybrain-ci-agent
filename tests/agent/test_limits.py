from dataclasses import replace
from datetime import timedelta

import pytest

from deploybrain.agent import investigate
from deploybrain.agent.ports import Response, TransientError, Usage
from deploybrain.agent.protocol import Reply
from deploybrain.contracts import Candidate, Handoff, Limits

from .fakes import INPUT, NOW, PROPOSE, READ_DIFF, READ_FILE, SCOPE, scripted


def test_sixth_read_cannot_trigger_a_seventh_request_even_with_loose_limits():
    ports = scripted(READ_DIFF, PROPOSE)
    ports.guard.charged = 5
    result = investigate(replace(INPUT, limits=Limits(100, 120)), ports)
    assert result == Handoff("budget_exhausted", ("E1", "E2"))
    assert ports.guard.charged == 6 and len(ports.provider.requests) == 1
    assert ports.source.reads == [("diff", SCOPE, 45)]
    assert ports.events.steps[0][-1] == Usage(6, None, None)
    assert ports.session.diff is None


def test_precharged_budget_allows_proposal_on_sixth_request():
    ports = scripted(READ_DIFF, READ_FILE, PROPOSE)
    ports.guard.charged = 3
    with ports.session:
        assert isinstance(investigate(INPUT, ports), Candidate)
        assert [req[1] for req in ports.provider.requests] == [4, 5, 6]
        assert [req[2].requests_left for req in ports.provider.requests] == [3, 2, 1]


@pytest.mark.parametrize("limits", [Limits(0), Limits(1, 0), Limits(-1), Limits(7)])
def test_invalid_or_exhausted_reservations_block_inference(limits):
    ports = scripted(READ_DIFF)
    if limits.max_requests == 7:
        ports.guard.charged = 6
    assert investigate(replace(INPUT, limits=limits), ports).reason == "budget_exhausted"
    assert ports.provider.requests == ports.source.reads == []


def test_transport_retry_charges_again_without_duplicating_history():
    def timeout():
        ports.clock.elapsed += 1.25
        return TransientError("private")

    ports = scripted(READ_DIFF, timeout, READ_FILE, PROPOSE)
    with ports.session:
        assert isinstance(investigate(INPUT, ports), Candidate)
    requests = ports.provider.requests
    assert ports.guard.charged == len(requests) == 4
    assert requests[1][2].history == requests[2][2].history
    assert requests[2][2].seconds_left == 43.75
    assert len(ports.source.reads) == 2
    assert ports.events.steps[1][-2:] == (1250, Usage(2, None, None))
    assert "private" not in repr(ports.events.steps)


@pytest.mark.parametrize("errors,cap,reason,calls", [
    ([TransientError(), TransientError()], 6, "provider_unavailable", 2),
    ([TransientError()], 1, "budget_exhausted", 1),
    ([TimeoutError("private")], 6, "provider_unavailable", 1),
])
def test_retries_only_once_for_transient_failure_with_budget(errors, cap, reason, calls):
    ports = scripted(*errors, PROPOSE)
    assert investigate(replace(INPUT, limits=Limits(cap)), ports) == Handoff(reason, ("E1",))
    assert ports.guard.charged == len(ports.provider.requests) == calls
    assert ports.source.reads == [] and "private" not in repr(ports.events.steps)


@pytest.mark.parametrize("deadline,limit,elapsed,reason", [
    ("review_closes_at", 1, 1, "review_closed"),
    ("job_deadline", 3, 3.1, "budget_exhausted"),
    ("job_deadline", 120, 45, "budget_exhausted"),
])
@pytest.mark.parametrize("reply", [READ_FILE, PROPOSE])
def test_drop_late_reply_before_any_effect(deadline, limit, elapsed, reason, reply):
    def late():
        ports.clock.elapsed += elapsed
        return reply

    ports = scripted(late)
    data = replace(INPUT, **{deadline: NOW + timedelta(seconds=limit)})
    assert investigate(data, ports) == Handoff(reason, ("E1",))
    assert ports.provider.requests[0][2].seconds_left == min(45, limit)
    assert ports.source.reads == ports.events.steps == []


def test_lease_lost_during_reservation_or_provider_call():
    for during_reservation in (True, False):
        def revoke(*args):
            ports.guard.active = False
            return 1 if during_reservation else READ_FILE

        ports = scripted(revoke)
        if during_reservation:
            ports.guard.reserve = revoke
        assert investigate(INPUT, ports) == Handoff("session_lost", ("E1",))
        assert len(ports.provider.requests) == (0 if during_reservation else 1)
        assert ports.source.reads == ports.events.steps == []


def test_expired_read_cannot_issue_evidence():
    def late_file(scope, remaining):
        ports.clock.elapsed += remaining()
        return ports.source.file

    ports = scripted(READ_FILE, PROPOSE)
    ports.source.read_file = late_file
    assert investigate(INPUT, ports) == Handoff("budget_exhausted", ("E1",))
    assert ports.session.file is None
    assert len(ports.provider.requests) == 1 and not ports.events.steps


@pytest.mark.parametrize("reply", [
    Response(replace(SCOPE, session_id="old"), 1, READ_FILE),
    Response(SCOPE, 2, READ_FILE),
])
def test_wrong_session_or_request_drops_reply(reply):
    ports = scripted(reply)
    assert investigate(INPUT, ports) == Handoff("identity_mismatch", ("E1",))
    assert ports.source.reads == ports.events.steps == []


def test_lost_event_sink_stops_and_discards_private_receipts():
    def fail(*args):
        raise OSError("private")

    ports = scripted(READ_FILE, PROPOSE)
    ports.events.emit_step = fail
    assert investigate(INPUT, ports) == Handoff("session_lost", ("E1", "E3"))
    assert len(ports.provider.requests) == 1
    assert ports.session.file is None


@pytest.mark.parametrize("changes,reason", [
    ({"scope": replace(SCOPE, head_sha="f" * 40)}, "identity_mismatch"),
    ({"scope": replace(SCOPE, session_id="old")}, "identity_mismatch"),
    ({"blob_id": ""}, "tool_denied"),
    ({"blob_id": "f" * 40}, "identity_mismatch"),
    ({"mode": "100755"}, "tool_denied"),
    ({"tree_sha": "main"}, "tool_denied"),
    ({"text": "shortened but printable\n"}, "identity_mismatch"),
    ({"text": "x" * 8193}, "tool_denied"),
    ({"text": "\x1b[31msecret"}, "tool_denied"),
])
def test_invalid_source_never_enters_history_or_events(changes, reason):
    ports = scripted(READ_FILE, PROPOSE)
    ports.source.file = replace(ports.source.file, **changes)
    assert investigate(INPUT, ports) == Handoff(reason, ("E1",))
    assert ports.session.file is None and len(ports.provider.requests) == 1
    assert "secret" not in repr(ports.events.steps)


def test_untrusted_usage_is_not_copied_into_events():
    ports = scripted(Reply("end_turn", input_tokens="private"))
    assert investigate(INPUT, ports) == Handoff("no_proposal", ("E1",))
    assert ports.events.steps[0][-1] == Usage(1, None, None)


def test_read_failure_preserves_usage_without_recording_untrusted_text():
    def fail(scope, remaining):
        raise OSError("private")

    ports = scripted(replace(READ_FILE, input_tokens=128), PROPOSE)
    ports.source.read_file = fail
    assert investigate(INPUT, ports) == Handoff("tool_denied", ("E1",))
    assert len(ports.events.steps) == 1
    assert ports.events.steps[0][-1] == Usage(1, 128, None)
    assert ports.events.steps[0][2:4] == ("investigation_stopped", "read_file")
    assert "private" not in repr(ports.events.steps)


def test_a_prefilled_session_cannot_supply_a_missing_read():
    ports = scripted(READ_DIFF, PROPOSE)
    ports.session.file = ports.source.file
    assert investigate(INPUT, ports) == Handoff("session_lost", ())
    assert not ports.provider.requests and ports.session.file is None


def test_clock_regression_between_requests_fails_closed():
    def first():
        ports.clock.elapsed = 3
        return READ_DIFF

    def second():
        ports.clock.elapsed = 1
        return READ_FILE

    ports = scripted(first, second, PROPOSE)
    assert investigate(INPUT, ports) == Handoff("budget_exhausted", ("E1", "E2"))
    assert len(ports.source.reads) == 1
    assert len(ports.provider.requests) == 2
