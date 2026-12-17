"""Single-worker, in-memory Bedrock allowance. No implicit prices or free calls."""

from dataclasses import dataclass
from datetime import date

from .ports import BudgetExhausted, Usage


@dataclass(frozen=True)
class Rates:
    """Uncached input and output in integer billionths of a US dollar per token."""

    as_of: date
    input_nanos: int
    output_nanos: int

    def __post_init__(self):
        if type(self.as_of) is not date or any(
            type(n) is not int or n <= 0 for n in (self.input_nanos, self.output_nanos)
        ):
            raise ValueError("Missing or invalid token prices.")

    def cost(self, sent: int, received: int) -> int:
        return self.input_nanos * sent + self.output_nanos * received


@dataclass(frozen=True)
class Measurement:
    usage: Usage
    duration_ms: int | None
    estimated_nanos: int | None


class Meter:
    """Allocate once per incident from the worker's available spend and token limits."""

    def __init__(
        self, rates: Rates, available_nanos: int, *,
        input_limit: int = 48000, output_limit: int = 6000, max_output: int = 3000,
    ):
        for value, cap in ((input_limit, 48000), (output_limit, 6000), (max_output, 3000)):
            if type(value) is not int or not 0 < value <= cap:
                raise ValueError("Invalid token limit.")
        if not isinstance(rates, Rates) or type(available_nanos) is not int or available_nanos < 0:
            raise ValueError("Missing or invalid spend allowance.")
        self.rates = rates
        self.available_nanos = available_nanos
        self.inputs_left = input_limit
        self.outputs_left = output_limit
        self.max_output = max_output
        self.measurements: list[Measurement] = []
        self._pending: tuple[int, int, int] | None = None

    def output_cap(self) -> int:
        if self.outputs_left <= 0 or self.inputs_left <= 0 or self.available_nanos <= 0:
            raise BudgetExhausted
        return min(self.outputs_left, self.max_output)

    def reserve(self, ordinal: int, input_bound: int) -> None:
        """Require a model-specific upper bound for the full request, including tools."""
        if self._pending is not None or type(ordinal) is not int or not 1 <= ordinal <= 6:
            raise BudgetExhausted
        if self.measurements and ordinal <= self.measurements[-1].usage.ordinal:
            raise BudgetExhausted
        if type(input_bound) is not int or not 0 < input_bound <= min(12000, self.inputs_left):
            raise BudgetExhausted
        output = self.output_cap()
        cost = self.rates.cost(input_bound, output)
        if cost > self.available_nanos:
            raise BudgetExhausted
        self._pending = (ordinal, input_bound, output)
        self.available_nanos -= cost
        self.inputs_left -= input_bound
        self.outputs_left -= output

    def finish(self, sent: int | None, received: int | None, duration_ms: int | None) -> None:
        """Keep the full reservation for failed calls and incomplete accounting."""
        if self._pending is None:
            raise BudgetExhausted
        ordinal, held_input, held_output = self._pending
        self._pending = None
        if any(n is not None and (type(n) is not int or n < 0) for n in (sent, received)):
            sent = received = None
        cost = None if sent is None or received is None else self.rates.cost(sent, received)
        self.measurements.append(Measurement(Usage(ordinal, sent, received), duration_ms, cost))
        if (sent is not None and sent > held_input) or (received is not None and received > held_output):
            # The bound is unreliable. Keep the observation but allow no further attempts.
            self.available_nanos = 0
            raise BudgetExhausted
        if sent is not None and received is not None:
            self.available_nanos += self.rates.cost(held_input - sent, held_output - received)
            self.inputs_left += held_input - sent
            self.outputs_left += held_output - received
