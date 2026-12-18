from benchmark.run import score

REPORT = score()


def test_every_fixture_is_scored():
    assert REPORT["total"] == 13


def test_no_failure_is_ever_routed_to_the_agent_wrongly():
    """The gate may escalate too much; it must never act when it should not."""
    assert REPORT["agent_precision"] == 1.0


def test_routing_stays_at_least_as_good_as_recorded():
    assert REPORT["routing_accuracy"] >= 0.923


def test_the_cleaner_removes_most_of_each_log():
    assert REPORT["mean_reduction"] >= 0.65


def test_the_known_miss_is_conservative():
    """An indentation error is escalated, not acted on. Recorded, not accepted.

    DEPLOY_FAILURE had a single test example at training time and absorbs it.
    Retraining with more compilation cases is the fix; routing to a person
    meanwhile is the safe direction.
    """
    missed = [r for r in REPORT["results"] if r["route"] != r["intended"]]
    assert [r["case"] for r in missed] == ["check-04"]
    assert all(r["route"] == "HUMAN" for r in missed)
