"""Gate B for synthetic trials only. No entry point accepts a saved preview."""

import re
from dataclasses import dataclass
from hashlib import sha256

from deploybrain.agent.authority import check_route, git_blob_id, is_sha
from deploybrain.agent.bedrock import BedrockProvider
from deploybrain.agent.ports import Ports, Scope
from deploybrain.contracts import Candidate, Validation
from deploybrain.policy import AllocationPolicy, validate


@dataclass(frozen=True)
class Target:
    scope: Scope
    installation_id: str
    base: str

    @property
    def key(self) -> tuple[str, str, str]:
        return self.scope.attempt.repository_id, self.base, self.scope.head_sha

    @property
    def branch(self) -> str:
        attempt = self.scope.attempt
        return f"deploybrain/{attempt.workflow_run_id}-{attempt.run_attempt}-{self.scope.head_sha[:12]}"


@dataclass(frozen=True)
class Scenario:
    """Invented worker attestations. All switches default closed."""

    target: Target
    classifier: str
    threshold: float
    model: str
    region: str
    profile: str = "preview"
    signed_attempt: bool = False
    archive_verified: bool = False
    qualified_ml: bool = False
    bedrock_verified: bool = False
    dedicated_installation: bool = False
    restricted_grants: bool = False
    isolated_demo: bool = False
    secret_free: bool = False
    triggers_reviewed: bool = False
    draft_supported: bool = False
    fenced_store: bool = False
    enabled: bool = False


@dataclass(frozen=True)
class Plan:
    target: Target
    base_tree: str
    original_blob: str
    blob: str
    digest: str


def _eligible(scenario: Scenario, ports: Ports) -> bool:
    provider = ports.provider
    return (
        type(scenario) is Scenario and scenario.profile == "synthetic"
        and all(flag is True for flag in (
            scenario.signed_attempt, scenario.archive_verified, scenario.qualified_ml,
            scenario.bedrock_verified, scenario.dedicated_installation, scenario.restricted_grants,
            scenario.isolated_demo, scenario.secret_free, scenario.triggers_reviewed,
            scenario.draft_supported, scenario.fenced_store, scenario.enabled,
        ))
        and ports.mode == "ml" and ports.model_version == scenario.classifier
        and type(scenario.threshold) in (float, int)
        and 0.75 <= scenario.threshold == ports.threshold
        and type(provider) is BedrockProvider and provider.scope == scenario.target.scope
        and provider.guard is ports.guard and provider.clock is ports.clock
        and (provider.model_id, provider.region) == (scenario.model, scenario.region)
    )


def assess(
    candidate: Candidate, ports: Ports, policy: AllocationPolicy, current_head_sha: str,
    scenario: Scenario | None,
) -> tuple[Validation, str | None, Plan | None]:
    """Consume the executor's pending proposal once, including on denial."""
    pending = ports.session.pending
    review = validate(candidate, ports, policy=policy, current_head_sha=current_head_sha)
    if review.reason != "preview_only":
        return review, review.reason, None
    try:
        if scenario is None or not _eligible(scenario, ports):
            return review, "preview_only", None
        target = scenario.target
        if (
            target.scope != ports.session.scope or type(policy) is not AllocationPolicy
            or not re.fullmatch(r"[1-9][0-9]{0,19}", target.installation_id)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}", target.base)
            or len(target.branch) > 100
        ):
            return review, "identity_mismatch", None

        check_route(pending.data, ports)
        file = pending.file
        content = candidate.new_content.encode("utf-8")
        digest = sha256(content).hexdigest()
        if (
            pending.candidate is not candidate or file.scope != target.scope
            or not is_sha(file.tree_sha) or candidate.path != AllocationPolicy.path
            or review.candidate_digest != digest or review.policy_version != policy.version
            or review.evidence_ids != candidate.evidence_ids or not review.safe_diff
            or [(c.code, c.result) for c in review.checks] != [
                (f"V{i}", "pass") for i in range(1, 10)
            ]
        ):
            return review, "policy_rejected", None
        return review, None, Plan(target, file.tree_sha, file.blob_id, git_blob_id(content), digest)
    except Exception:
        return review, "policy_rejected", None
