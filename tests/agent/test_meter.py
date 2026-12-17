from datetime import date

import pytest

from deploybrain.agent.meter import Measurement, Meter, Rates
from deploybrain.agent.ports import BudgetExhausted, Usage

RATES = Rates(date(2026, 12, 17), 2, 5)  # Invented units for arithmetic tests only.


def test_reserve_before_call_then_credit_known_unused_capacity():
    meter = Meter(RATES, 250, input_limit=100, output_limit=12, max_output=10)
    meter.reserve(1, 100)
    assert (meter.available_nanos, meter.inputs_left, meter.outputs_left) == (0, 0, 2)
    with pytest.raises(BudgetExhausted):
        meter.reserve(2, 1)
    meter.finish(60, 3, 125)
    assert meter.measurements == [Measurement(Usage(1, 60, 3), 125, 135)]
    assert (meter.available_nanos, meter.inputs_left, meter.output_cap()) == (115, 40, 9)
    with pytest.raises(BudgetExhausted):
        meter.reserve(1, 1)
    with pytest.raises(BudgetExhausted):
        meter.reserve(2, 41)
    meter.reserve(2, 35)
    meter.finish(35, 9, 0)
    assert meter.available_nanos == 0
    with pytest.raises(BudgetExhausted):
        meter.output_cap()


@pytest.mark.parametrize("counts", [(None, None), (50, None), (None, 3)])
def test_timeouts_and_partial_counts_retain_full_reservation(counts):
    meter = Meter(RATES, 1000, max_output=10)
    meter.reserve(4, 100)
    meter.finish(*counts, 1)
    assert (meter.inputs_left, meter.outputs_left, meter.available_nanos) == (47900, 5990, 750)
    assert meter.measurements == [Measurement(Usage(4, *counts), 1, None)]


@pytest.mark.parametrize("counts", [(101, 0), (0, 11), (None, 11), (101, None)])
def test_out_of_bound_measurements_halt_the_incident(counts):
    meter = Meter(RATES, 1000, max_output=10)
    meter.reserve(1, 100)
    with pytest.raises(BudgetExhausted):
        meter.finish(*counts, 1)
    assert meter.measurements[0].usage == Usage(1, *counts)
    with pytest.raises(BudgetExhausted):
        meter.reserve(2, 1)


@pytest.mark.parametrize("bound", [0, -1, True, None, 1.5, 12001])
def test_no_byte_fallback_for_missing_or_excessive_token_bounds(bound):
    meter = Meter(RATES, 1000000)
    with pytest.raises(BudgetExhausted):
        meter.reserve(1, bound)
    assert meter.available_nanos == 1000000 and meter.measurements == []


@pytest.mark.parametrize("amount", [0, 249])
def test_spend_limit_must_cover_maximum_cost(amount):
    meter = Meter(RATES, amount, max_output=10)
    with pytest.raises(BudgetExhausted):
        meter.reserve(1, 100)
    assert meter.available_nanos == amount


@pytest.mark.parametrize("options", [
    {"max_output": 3001}, {"input_limit": 48001}, {"output_limit": 6001}, {"max_output": True},
])
def test_reject_invalid_or_looser_caps(options):
    with pytest.raises(ValueError):
        Meter(RATES, 10000, **options)


@pytest.mark.parametrize("value", [None, 0, -1, False, 1.5])
def test_no_assumed_free_or_unpriced_calls(value):
    with pytest.raises(ValueError):
        Rates(RATES.as_of, value, 1)
    with pytest.raises(ValueError):
        Meter(None, 1)
