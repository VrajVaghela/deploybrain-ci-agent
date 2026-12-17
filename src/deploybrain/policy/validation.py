"""Gate A. Consume one executor-issued proposal, releasing only a safe preview."""

from collections.abc import Callable
from hashlib import sha256

from deploybrain.agent.authority import allowed_source_path, check_input, git_blob_id
from deploybrain.agent.github import shareable
from deploybrain.agent.ports import Ports
from deploybrain.agent.protocol import Stop
from deploybrain.contracts import Candidate, Check, Validation

from .allocation import AllocationPolicy
from .changes import grounded, line_diff, parse_python, safe_version, substantive


class _Refusal(Exception):
    def __init__(self, summary: str, reason: str = "policy_rejected"):
        self.summary = summary
        self.reason = reason


_STOPS = {
    "session_lost": "Investigation ownership was lost. Request a fresh review.",
    "review_closed": "The review window has closed. Use the coordinator fallback.",
    "budget_exhausted": "The investigation deadline passed. Review the source manually.",
}

_UNVERIFIED = {
    "V3": "The original file could not be verified against the pinned tree.",
    "V4": "The triggering change could not be verified at the failing commit.",
    "V5": "The safety check could not clear both files for review.",
    "V8": "The allocation comparison could not be verified safely.",
    "V9": "The evidence and preview could not be cleared for display.",
}


class _Review:
    def __init__(self, candidate: Candidate, ports: Ports, policy: AllocationPolicy, head: str):
        self.candidate = candidate
        self.ports = ports
        self.policy = policy
        self.head = head
        self.session = ports.session
        self.scope = self.session.scope
        self.pending = self.session.pending
        self.session.pending = None
        self.evidence: tuple[str, ...] = ()

    def owner(self):
        pending = self.pending
        if (
            pending is None or not self.session.started or pending.ports is not self.ports
            or pending.candidate is not self.candidate
            or self.candidate.session_id != self.scope.session_id
        ):
            raise _Refusal("A fresh proposal from this investigation is required.", "session_lost")
        check_input(pending.data, self.scope)
        pending.remaining()
        self.evidence = pending.candidate.evidence_ids

    def path(self):
        if (
            not allowed_source_path(self.candidate.path)
            or self.candidate.path != self.scope.allowed_path
            or not self.policy.applies_to(self.scope)
        ):
            raise _Refusal("Only the configured allocation source file may be changed.")

    def file(self):
        file = self.pending.file
        if file is None or "E3" not in self.candidate.evidence_ids:
            raise _Refusal("The target was never read in this investigation.")
        if (
            file is not self.session.file or file.scope != self.scope
            or file.mode != "100644" or file.digest != self.pending.digest
            or git_blob_id(file.text.encode("utf-8")) != file.blob_id
            or self.ports.source.confirm_file(file, self.pending.remaining) is not True
        ):
            raise _Refusal(_UNVERIFIED["V3"])

    def diff(self):
        diff = self.pending.diff
        if (
            diff is None or diff is not self.session.diff or "E2" not in self.candidate.evidence_ids
            or not grounded(diff, self.pending.file, self.candidate.new_content)
        ):
            raise _Refusal("A complete change at the failing commit must support this edit.")

    def text(self):
        for version in (self.pending.file.text, self.candidate.new_content):
            if not safe_version(version, self.ports.source.safe_to_share):
                raise _Refusal("Both versions must be safe LF-terminated UTF-8 files up to 8 KiB.")

    def content(self):
        if not substantive(self.pending.file.text, self.candidate.new_content):
            raise _Refusal("The proposal makes no change beyond formatting or comments.")

    def size(self):
        self.changes = line_diff(
            self.scope.allowed_path, self.pending.file.text, self.candidate.new_content,
        )
        if not self.changes.within_limits():
            raise _Refusal("The edit exceeds 20 changed lines, 25% of the file or two hunks.")

    def edit(self):
        proposal = self.candidate.new_content
        try:
            parsed = parse_python(proposal)
        except (SyntaxError, ValueError, Warning):
            raise _Refusal("The proposed file could not be parsed safely as Python.") from None
        if not self.policy.approves(
            self.pending.file.text, proposal, self.pending.diff.parent_text, parsed,
        ):
            raise _Refusal("Only the verified parent allocation comparison may be restored.")

    def review(self):
        if (
            self.candidate.evidence_ids not in (("E1", "E2", "E3"), ("E1", "E3", "E2"))
            or not self.policy.supports(self.pending.data)
        ):
            raise _Refusal("The evidence does not establish the exact-stock assertion failure.")
        if not shareable(self.changes.text, self.ports.source.safe_to_share):
            raise _Refusal("The preview could not be cleared for display.")
        if self.head != self.scope.head_sha:
            raise _Refusal("The failing commit is no longer the confirmed base.", "stale_base")
        self.pending.remaining()

    def evaluate(self, code: str, gate: Callable[[], None], summary: str) -> tuple[Check, str | None]:
        reason = None
        try:
            gate()
            check = Check(code, "pass", summary)
        except _Refusal as refusal:
            reason = refusal.reason
            check = Check(code, "fail", refusal.summary)
        except Stop:
            raise
        except Exception:
            reason = "policy_rejected"
            message = _UNVERIFIED.get(code, "The required proof could not be verified safely.")
            check = Check(code, "fail", message)

        if reason == "session_lost":
            return check, reason
        try:
            self.pending.remaining()
            self.ports.events.emit_step(
                self.scope.incident_id, self.scope.session_id, "check_result", None,
                f"{check.code} {check.result} · {check.summary}", self.evidence, None, None,
            )
            self.pending.remaining()
        except Stop:
            raise
        except Exception:
            raise Stop("session_lost") from None
        return check, reason

    def run(self) -> Validation:
        gates = (
            (self.owner, "One current proposal under an active lease."),
            (self.path, "Target matches the approved allocation file."),
            (self.file, "Full source read matches the pinned regular blob."),
            (self.diff, "The parent change verifies the affected source."),
            (self.text, "Both versions passed text and sensitivity checks."),
            (self.content, "The proposal changes more than whitespace or comments."),
            (self.size, "Line and hunk limits met."),
            (self.edit, "Only the parent comparison is restored."),
            (self.review, "Exact-stock evidence verified. Review is open. Tests unverified."),
        )
        checks = []
        reason = None
        for index, (gate, summary) in enumerate(gates, 1):
            code = f"V{index}"
            if reason:
                checks.append(Check(code, "skipped", "An earlier check failed."))
                continue
            try:
                check, reason = self.evaluate(code, gate, summary)
            except Stop as error:
                reason = str(error) if str(error) in _STOPS else "session_lost"
                check = Check(code, "fail", _STOPS[reason])
            checks.append(check)

        if reason:
            return Validation(tuple(checks), None, None, self.evidence, reason, AllocationPolicy.version)
        return Validation(
            tuple(checks), sha256(self.candidate.new_content.encode("utf-8")).hexdigest(),
            self.changes.text, self.evidence, "preview_only", AllocationPolicy.version,
            self.changes.added, self.changes.removed, self.changes.hunks,
        )


def validate(
    candidate: Candidate, ports: Ports, *, policy: AllocationPolicy, current_head_sha: str,
) -> Validation:
    """Validate once with the worker's policy and current base observation."""
    try:
        return _Review(candidate, ports, policy, current_head_sha).run()
    finally:
        ports.session.close()
