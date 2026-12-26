"""How the calls of one request become a tree (#457).

``parent_call_id`` is not a foreign key, so any link can be stored. Whatever the
links say, every call must appear exactly once.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.ai_usage.domain.dtos.ai_usage_dto import AiUsageDTO
from src.ai_usage.domain.services.call_tree import build_call_tree
from tests.factories.ai_usage_factory import make_ai_usage_dto

_START = datetime(2026, 12, 26, 3, 0)


def _call(call_id: str, parent: str | None, second: int, row_id: int = 1) -> AiUsageDTO:
    return make_ai_usage_dto(
        id=row_id,
        call_id=call_id,
        parent_call_id=parent,
        occurred_at=_START + timedelta(seconds=second),
    )


def _tree(*calls: AiUsageDTO) -> list[tuple[str, int, str]]:
    return [
        (node.call.call_id, node.depth, node.parent_link)
        for node in build_call_tree(calls)
    ]


def test_children_follow_their_parent_in_the_order_they_started():
    # Stored as the ledger does it: a call is written when it ends.
    assert _tree(
        _call("grandchild", "first", 2, row_id=1),
        _call("second", "run", 4, row_id=2),
        _call("first", "run", 1, row_id=3),
        _call("run", None, 0, row_id=4),
    ) == [
        ("run", 0, "ok"),
        ("first", 1, "ok"),
        ("grandchild", 2, "ok"),
        ("second", 1, "ok"),
    ]


def test_calls_started_at_the_same_moment_keep_the_order_they_were_stored():
    assert _tree(
        _call("b", None, 0, row_id=2),
        _call("a", None, 0, row_id=1),
    ) == [("a", 0, "ok"), ("b", 0, "ok")]


def test_two_runs_under_one_request_id_stay_two_trees():
    """A client may send the same X-Request-ID twice."""
    assert _tree(
        _call("run-1", None, 0),
        _call("run-2", None, 1),
        _call("child-1", "run-1", 2),
        _call("child-2", "run-2", 3),
    ) == [
        ("run-1", 0, "ok"),
        ("child-1", 1, "ok"),
        ("run-2", 0, "ok"),
        ("child-2", 1, "ok"),
    ]


def test_call_whose_parent_is_missing_goes_to_the_top_with_its_children():
    assert _tree(
        _call("child", "never-stored", 1),
        _call("grandchild", "child", 2),
        _call("run", None, 0),
    ) == [("run", 0, "ok"), ("child", 0, "missing"), ("grandchild", 1, "ok")]


def test_call_that_names_itself_as_parent_goes_to_the_top():
    assert _tree(_call("self", "self", 0)) == [("self", 0, "loop")]


@pytest.mark.parametrize("tail_second", [0, 9])
def test_loop_is_opened_at_a_call_that_is_on_it(tail_second):
    """Not at ``tail``, even when it started first: its parent is on the page."""
    tree = _tree(
        _call("tail", "a", tail_second),
        _call("a", "c", 1),
        _call("b", "a", 2),
        _call("c", "b", 3),
        _call("run", None, 5),
    )

    assert len(tree) == 5
    assert tree[0] == ("run", 0, "ok")
    assert tree[1] == ("a", 0, "loop")
    assert set(tree[2:]) == {("tail", 1, "ok"), ("b", 1, "ok"), ("c", 2, "ok")}


def test_very_deep_chain_does_not_exhaust_the_stack():
    calls = [_call("0", None, 0)]
    calls += [_call(str(n), str(n - 1), n) for n in range(1, 3000)]

    assert [node.depth for node in build_call_tree(calls)] == list(range(3000))


def test_no_calls_make_an_empty_tree():
    assert build_call_tree([]) == []
