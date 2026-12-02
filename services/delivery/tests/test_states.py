import pytest
from market_delivery.domain.model import InvalidTransition, Status, transition


def test_nominal_chain_and_retry_and_return_transitions_are_accepted():
    state = Status.CREATED
    chain = [Status.PICKING, Status.PACKED, Status.HANDED_TO_CARRIER, Status.IN_TRANSIT, Status.AT_HUB,
             Status.OUT_FOR_DELIVERY, Status.FAILED_ATTEMPT, Status.AT_HUB, Status.OUT_FOR_DELIVERY, Status.DELIVERED]
    for target in chain:
        state = transition(state, target)
    assert state == Status.DELIVERED
    assert transition(Status.OUT_FOR_DELIVERY, Status.RETURNED) == Status.RETURNED


def test_invalid_or_out_of_order_transition_is_refused():
    for before, after in [(Status.CREATED, Status.DELIVERED), (Status.PACKED, Status.PICKING),
                          (Status.DELIVERED, Status.AT_HUB), (Status.RETURNED, Status.PICKING)]:
        with pytest.raises(InvalidTransition):
            transition(before, after)
