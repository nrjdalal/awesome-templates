"""Order the calls of one request as a tree, from their ``parent_call_id`` links.

The links are not enforced by the database (ADR 067): a cancelled parent is never
stored, and nothing stops a caller from recording a link that points at itself or
back at a descendant. Every call is therefore placed exactly once, and one that
cannot hang below its parent goes to the top level instead of being dropped.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Literal

from src.ai_usage.domain.dtos.ai_usage_dto import AiUsageCallNodeDTO, AiUsageDTO


def build_call_tree(calls: Sequence[AiUsageDTO]) -> list[AiUsageCallNodeDTO]:
    """Return every call once: parents first, siblings in the order they started."""
    ordered = sorted(calls, key=lambda call: (call.occurred_at, call.id))
    by_call_id = {call.call_id: call for call in ordered}
    children: defaultdict[str, list[AiUsageDTO]] = defaultdict(list)
    tops: list[tuple[AiUsageDTO, Literal["ok", "missing"]]] = []
    for call in ordered:
        if call.parent_call_id is None:
            tops.append((call, "ok"))
        elif call.parent_call_id not in by_call_id:
            tops.append((call, "missing"))
        else:
            children[call.parent_call_id].append(call)

    nodes: list[AiUsageCallNodeDTO] = []
    placed: set[str] = set()

    def place(top: AiUsageDTO, link: Literal["ok", "missing", "loop"]) -> None:
        # A stack, not recursion: the depth comes from data.
        stack = [(top, 0)]
        while stack:
            call, depth = stack.pop()
            if call.call_id in placed:
                continue
            placed.add(call.call_id)
            nodes.append(
                AiUsageCallNodeDTO(
                    call=call, depth=depth, parent_link=link if depth == 0 else "ok"
                )
            )
            stack.extend(
                (child, depth + 1) for child in reversed(children[call.call_id])
            )

    for top, link in tops:
        place(top, link)

    # What is left hangs from a loop. Walking up from any of these calls ends in the
    # loop itself, so the call shown at the top is on it, not below it.
    for call in ordered:
        if call.call_id in placed:
            continue
        walked: set[str] = set()
        while call.call_id not in walked and call.parent_call_id is not None:
            walked.add(call.call_id)
            call = by_call_id[call.parent_call_id]
        place(call, "loop")
    return nodes
