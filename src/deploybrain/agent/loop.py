"""A single bounded investigation. No publisher or persistent model history."""

from deploybrain.contracts import Candidate, Handoff, InvestigationInput

from .authority import Authority, check_input, check_route, git_blob_id, is_sha, safe_text
from .ports import (
    BudgetExhausted, Diff, Exchange, File, IdentityMismatch, Pending, Ports, Prompt, Response,
    TransientError, UnsafeEvidence, Usage,
)
from .protocol import Call, Reply, Stop, parse_reply


class _Investigation:
    def __init__(self, data: InvestigationInput, ports: Ports):
        self.data = data
        self.ports = ports
        self.session = ports.session
        self.scope = self.session.scope
        self.evidence: tuple[str, ...] = ()
        self.history: list[Exchange] = []

    def run(self) -> Candidate:
        check_input(self.data, self.scope)
        self.evidence = self.data.log.evidence_ids
        self.authority = Authority(self.data, self.ports)
        self.authority.remaining()
        check_route(self.data, self.ports)
        ordinal = 0
        retried = False
        while ordinal < self.authority.cap:
            self.authority.remaining()
            reserved = self.ports.guard.reserve(self.scope, self.authority.cap)
            if type(reserved) is not int or not ordinal < reserved <= self.authority.cap:
                raise Stop("budget_exhausted")
            ordinal = reserved
            prompt = Prompt(
                self.data.log.text, self.data.route.mode, self.data.route.category,
                self.scope.allowed_path, self.authority.cap - ordinal + 1,
                self.authority.remaining(), tuple(self.history),
            )
            start = self.authority.tick()
            usage = Usage(ordinal, None, None)
            try:
                response = self.ports.provider.request(self.scope, ordinal, prompt)
            except BudgetExhausted:
                self.authority.remaining()
                raise Stop("budget_exhausted") from None
            except IdentityMismatch:
                self.authority.remaining()
                raise Stop("identity_mismatch") from None
            except UnsafeEvidence:
                self.authority.remaining()
                raise Stop("tool_denied") from None
            except Exception as error:
                self.emit("inference_failed", None, "Provider request failed.", start, usage)
                if isinstance(error, TransientError) and not retried:
                    retried = True
                    continue
                raise Stop("provider_unavailable") from None

            self.authority.remaining()
            if (
                not isinstance(response, Response)
                or response.scope != self.scope
                or type(response.ordinal) is not int
                or response.ordinal != ordinal
            ):
                raise Stop("identity_mismatch")
            reply = response.reply
            if isinstance(reply, Reply):
                counts = (reply.input_tokens, reply.output_tokens)
                if all(n is None or (type(n) is int and n >= 0) for n in counts):
                    usage = Usage(ordinal, *counts)
            try:
                call = parse_reply(reply, self.scope.allowed_path)
                if any(
                    call.id == prior.call_id or call.name == prior.tool
                    for prior in self.history
                ):
                    raise Stop("tool_denied")
            except Stop:
                self.emit("investigation_stopped", None, "No valid tool request.", start, usage)
                raise

            if call.new_content is not None:
                # Missing reads stay missing. Only validation can approve this proposal.
                self.emit(
                    "candidate_received", call.name, "Proposal received for validation.", start, usage
                )
                candidate = Candidate(call.path, call.new_content, self.scope.session_id, self.evidence)
                file = self.session.file
                self.session.pending = Pending(
                    self.data, self.ports, candidate, file, file.digest if file else None,
                    self.session.diff, self.authority.remaining,
                )
                return candidate
            try:
                self.read(call)
            except Stop as stop:
                if str(stop) in ("tool_denied", "identity_mismatch"):
                    self.emit(
                        "investigation_stopped", call.name, "Read rejected.", start, usage
                    )
                raise
            self.emit(
                "tool_observed", call.name, "Read completed at the failing commit.", start, usage
            )

        raise Stop("budget_exhausted")

    def read(self, call: Call) -> None:
        self.authority.remaining()
        diff = call.name == "read_diff"
        reader = self.ports.source.read_diff if diff else self.ports.source.read_file
        try:
            receipt = reader(self.scope, self.authority.remaining)
        except IdentityMismatch:
            self.authority.remaining()
            raise Stop("identity_mismatch") from None
        except Exception:
            self.authority.remaining()
            raise Stop("tool_denied") from None
        self.authority.remaining()
        if not isinstance(receipt, Diff if diff else File) or receipt.scope != self.scope:
            raise Stop("identity_mismatch")
        if not safe_text(receipt.text) or not is_sha(receipt.blob_id):
            raise Stop("tool_denied")
        previous = self.session.file if diff else self.session.diff
        if previous is not None and previous.blob_id != receipt.blob_id:
            raise Stop("identity_mismatch")
        if isinstance(receipt, Diff):
            if not is_sha(receipt.parent_sha) or receipt.parent_sha == self.scope.head_sha:
                raise Stop("tool_denied")
            self.session.diff = receipt
            self.evidence += ("E2",)
        else:
            if receipt.mode != "100644" or not is_sha(receipt.tree_sha):
                raise Stop("tool_denied")
            if git_blob_id(receipt.text.encode("utf-8")) != receipt.blob_id:
                raise Stop("identity_mismatch")
            self.session.file = receipt
            self.evidence += ("E3",)
        self.history.append(Exchange(call.name, call.id, call.path, receipt.text))

    def emit(self, kind: str, tool: str | None, summary: str, start: float, usage: Usage) -> None:
        self.authority.remaining()
        duration = int((self.authority.tick() - start) * 1000)
        self.ports.events.emit_step(
            self.scope.incident_id, self.scope.session_id, kind, tool,
            summary, self.evidence, duration, usage,
        )
        self.authority.remaining()


def investigate(input: InvestigationInput, ports: Ports) -> Candidate | Handoff:
    """Call once inside a fresh Session. Only the worker advances incident state."""
    if ports.session.started:
        return Handoff("session_lost", ())
    if any(item is not None for item in (ports.session.file, ports.session.diff, ports.session.pending)):
        ports.session.close()
        return Handoff("session_lost", ())
    ports.session.started = True
    run = _Investigation(input, ports)
    try:
        return run.run()
    except Stop as stop:
        reason = str(stop)
    except Exception:
        # Fail closed on clock, lease, reservation or event storage failure.
        reason = "session_lost"
    ports.session.close()
    return Handoff(reason, run.evidence)
