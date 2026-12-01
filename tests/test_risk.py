import pytest

from partly.evaluation import reference_cases
from partly.risk import Profile, assess


def test_quote_reserves_only_the_financed_amount_and_preserves_every_kopeck():
    decision = assess(Profile(4_000_000, 3_000_000, 1_000_000, 500_000), 2_000_001)
    assert decision.approved
    assert decision.limit == 1_500_000
    assert decision.amounts == (500_001, 500_000, 500_000, 500_000)


@pytest.mark.parametrize(
    "case_id,profile,price,limit,reason",
    list(reference_cases()),
    ids=[case[0] for case in reference_cases()],
)
def test_synthetic_reference_cases(case_id, profile, price, limit, reason):
    decision = assess(profile, price)
    assert decision.limit == limit, case_id
    assert decision.reason == reason
    assert decision.approved is (reason == "approved")
