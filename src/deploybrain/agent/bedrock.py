"""Scoped Bedrock Converse provider. No default client, credentials or live profile."""

import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable, Protocol

from .converse import decode_response, request_body
from .github import shareable
from .meter import Meter
from .ports import (
    BudgetExhausted, Clock, Guard, IdentityMismatch, Prompt, Response, Scope, TransientError,
    UnsafeEvidence,
)


class ConverseClient(Protocol):
    """Boto3 client surface. Supply a bounded client with SDK retries disabled."""

    @property
    def meta(self): ...

    def converse(self, **kwargs) -> dict: ...


class ProviderError(Exception):
    """Do not expose SDK errors, metadata or service messages to the worker."""


def _check_client(client: ConverseClient, region: str, remaining: float) -> None:
    config = client.meta.config
    attempts = config.retries.get("total_max_attempts")
    if client.meta.region_name != region or type(attempts) is not int or attempts != 1:
        raise ProviderError
    timeouts = (config.connect_timeout, config.read_timeout)
    if any(type(t) not in (int, float) or not math.isfinite(t) or t <= 0 for t in timeouts):
        raise ProviderError
    if sum(timeouts) > remaining:
        raise BudgetExhausted


def _invoke(client: ConverseClient, body: dict) -> dict:
    try:
        result = client.converse(**body)
    except TransientError:
        # Only an explicit pre-result transport failure is eligible for C1's single retry.
        raise TransientError from None
    except Exception:
        raise ProviderError from None
    if not isinstance(result, dict) or "Error" in result:
        raise ProviderError
    metadata = result.get("ResponseMetadata", {})
    if (
        not isinstance(metadata, dict)
        or metadata.get("HTTPStatusCode", 200) != 200
        or metadata.get("RetryAttempts", 0) != 0
    ):
        raise ProviderError
    return result


@dataclass(frozen=True, repr=False)
class BedrockProvider:
    """One scope, target and allowance. All callbacks are local, never model calls."""

    scope: Scope
    model_id: str
    region: str
    clock: Clock
    guard: Guard
    meter: Meter
    client_for: Callable[[float], ConverseClient]
    input_bound: Callable[[dict], int]
    safe_to_share: Callable[[str], bool]

    def __post_init__(self):
        if not all(isinstance(s, str) and s.strip() for s in (self.model_id, self.region)):
            raise ValueError("Missing Bedrock target.")

    def request(self, scope: Scope, ordinal: int, prompt: Prompt) -> Response:
        if scope != self.scope or prompt.allowed_path != scope.allowed_path:
            raise IdentityMismatch
        start = self.clock.monotonic()
        now = self.clock.now()
        evidence = (prompt.log, *(read.result for read in prompt.history))
        try:
            approved = all(shareable(text, self.safe_to_share) for text in evidence)
        except Exception:
            raise UnsafeEvidence from None
        if not approved:
            raise UnsafeEvidence
        body = request_body(prompt, self.model_id, self.meter.output_cap())
        try:
            bound = self.input_bound(deepcopy(body))
            client = self.client_for(prompt.seconds_left)
        except Exception:
            raise ProviderError from None

        # Local preparation can consume the remaining window or outlive the lease.
        if not self.guard.owns(scope):
            raise IdentityMismatch
        wall = (self.clock.now() - now).total_seconds()
        sent_at = self.clock.monotonic()
        elapsed = sent_at - start
        left = prompt.seconds_left - max(wall, elapsed)
        if wall < 0 or not math.isfinite(elapsed) or elapsed < 0 or not 0 < left <= 45:
            raise BudgetExhausted
        _check_client(client, self.region, left)
        self.meter.reserve(ordinal, bound)
        sent = received = None
        try:
            reply = decode_response(_invoke(client, body))
            sent, received = reply.input_tokens, reply.output_tokens
        finally:
            # Even a late result must be accounted for. C1 rechecks authority before use.
            self._finish(sent_at, sent, received)
        return Response(self.scope, ordinal, reply)

    def _finish(self, sent_at: float, sent: int | None, received: int | None) -> None:
        try:
            elapsed = (self.clock.monotonic() - sent_at) * 1000
            duration_ms = int(elapsed) if math.isfinite(elapsed) and elapsed >= 0 else None
        except Exception:
            duration_ms = None
        self.meter.finish(sent, received, duration_ms)
        if duration_ms is None:
            raise BudgetExhausted
