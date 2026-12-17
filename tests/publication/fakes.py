from dataclasses import replace

from agent.bedrock_fakes import DIFF, FILE, FIX, MODEL, REGION, offline
from agent.fakes import INPUT, SCOPE
from deploybrain.agent import investigate
from deploybrain.contracts import Candidate
from deploybrain.policy import AllocationPolicy
from deploybrain.publication.gate import Scenario, Target

POLICY = AllocationPolicy("123", "demo/blankets")
TARGET = Target(SCOPE, "1234", "main")
SCENARIO = Scenario(
    TARGET, "fixture-v1", 0.75, MODEL, REGION, profile="synthetic",
    signed_attempt=True, archive_verified=True, qualified_ml=True, bedrock_verified=True,
    dedicated_installation=True, restricted_grants=True, isolated_demo=True,
    secret_free=True, triggers_reviewed=True, draft_supported=True, fenced_store=True, enabled=True,
)


def proposal(*, scope=SCOPE, ml=True, unread=False):
    ports, _, _ = offline(*((DIFF, FIX) if unread else (DIFF, FILE, FIX)), scope=scope)
    route = replace(INPUT.route, incident_id=scope.incident_id)
    if ml:
        route = replace(
            route, mode="ml", confidence=0.75, threshold=0.75, model_version=SCENARIO.classifier,
        )
        ports = replace(ports, mode=route.mode, model_version=route.model_version, threshold=0.75)
    data = replace(
        INPUT, session_id=scope.session_id, route=route,
        log=replace(INPUT.log, attempt=scope.attempt, incident_id=scope.incident_id),
    )
    candidate = investigate(data, ports)
    assert isinstance(candidate, Candidate)
    return candidate, ports
