"""Parent linkage of nested agent calls (#454, ADR 067 Decision 2).

No test passes a parent explicitly: the link must come from the context alone,
because existing call sites do not change.
"""

from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncGenerator

import pytest

from src._core.application.usage_tracker import track_agent_usage
from src._core.domain.value_objects.agent_usage_record import AgentUsageRecord


class _Recorder:
    def __init__(self) -> None:
        self.parents: dict[str, str | None] = {}

    async def record_usage(self, record: AgentUsageRecord) -> AgentUsageRecord:
        self.parents[record.call_id] = record.parent_call_id
        return record


def _track(call_id: str, recorder: _Recorder):
    return track_agent_usage(
        call_id=call_id, agent_name="agent", model="gpt-test", recorder=recorder
    )


async def test_top_level_calls_have_no_parent() -> None:
    recorder = _Recorder()

    async with _track("first", recorder):
        pass
    async with _track("second", recorder):
        pass

    assert recorder.parents == {"first": None, "second": None}


async def test_nested_calls_record_the_nearest_enclosing_call() -> None:
    recorder = _Recorder()

    async with _track("root", recorder):
        async with _track("child", recorder):
            async with _track("grandchild", recorder):
                pass
        async with _track("second-child", recorder):
            pass

    assert recorder.parents == {
        "root": None,
        "child": "root",
        "grandchild": "child",
        "second-child": "root",
    }


async def test_gathered_siblings_share_the_parent_and_never_parent_each_other() -> None:
    recorder = _Recorder()
    all_siblings_open = asyncio.Barrier(3)

    async def sibling(name: str) -> None:
        async with _track(name, recorder):
            # Every sibling is open at once here, so a context shared between
            # them would hand one sibling's id to another's nested call.
            await all_siblings_open.wait()
            async with _track(f"{name}-nested", recorder):
                await asyncio.sleep(0)

    async with _track("root", recorder):
        await asyncio.gather(sibling("a"), sibling("b"), sibling("c"))
        async with _track("after-gather", recorder):
            pass

    assert recorder.parents == {
        "root": None,
        "a": "root",
        "b": "root",
        "c": "root",
        "a-nested": "a",
        "b-nested": "b",
        "c-nested": "c",
        "after-gather": "root",
    }


async def test_gathered_top_level_calls_stay_parentless() -> None:
    recorder = _Recorder()
    both_open = asyncio.Barrier(2)

    async def call(name: str) -> None:
        async with _track(name, recorder):
            await both_open.wait()

    await asyncio.gather(call("a"), call("b"))

    assert recorder.parents == {"a": None, "b": None}


async def test_context_is_restored_when_a_nested_call_raises() -> None:
    recorder = _Recorder()

    async with _track("root", recorder):
        with pytest.raises(ValueError, match="agent failed"):
            async with _track("failing", recorder):
                raise ValueError("agent failed")
        async with _track("after-failure", recorder):
            pass
    async with _track("next-root", recorder):
        pass

    assert recorder.parents == {
        "root": None,
        "failing": "root",
        "after-failure": "root",
        "next-root": None,
    }


async def test_context_is_restored_when_recording_fails() -> None:
    recorder = _Recorder()

    async def failing_recorder(record: AgentUsageRecord) -> AgentUsageRecord:
        raise RuntimeError("record failed")

    with pytest.raises(RuntimeError, match="record failed"):
        async with track_agent_usage(
            call_id="unrecorded",
            agent_name="agent",
            model="gpt-test",
            recorder=failing_recorder,
        ):
            pass
    async with _track("next-root", recorder):
        pass

    assert recorder.parents == {"next-root": None}


async def test_context_is_restored_when_a_nested_call_is_cancelled() -> None:
    recorder = _Recorder()

    async with _track("root", recorder):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                async with _track("cancelled", recorder):
                    await asyncio.sleep(60)
        async with _track("after-cancel", recorder):
            pass

    # A cancelled call writes no ledger row (unchanged behaviour); only the
    # context matters here.
    assert recorder.parents == {"root": None, "after-cancel": "root"}


async def test_closing_in_another_task_neither_raises_nor_leaks() -> None:
    """A streamed call can be entered in one task and closed in another."""
    recorder = _Recorder()
    streamed = _track("streamed", recorder)

    async def close_then_call() -> None:
        await streamed.__aexit__(None, None, None)
        async with _track("after-close-in-closing-task", recorder):
            pass

    await streamed.__aenter__()
    # The new task runs in a copy of this context, so nothing it sets there can
    # reach the task that opened the call.
    await asyncio.create_task(close_then_call())
    async with _track("after-close-in-opening-task", recorder):
        pass

    assert recorder.parents == {
        "streamed": None,
        "after-close-in-closing-task": None,
        "after-close-in-opening-task": None,
    }


async def _stream(call_id: str, recorder: _Recorder) -> AsyncGenerator[int]:
    async with _track(call_id, recorder):
        yield 1
        yield 2


async def test_abandoned_stream_is_not_the_parent_of_later_calls() -> None:
    recorder = _Recorder()

    async for _ in _stream("abandoned", recorder):
        break
    # asyncio closes the dropped generator from a task of its own. That close
    # writes no row, because GeneratorExit is not an Exception.
    gc.collect()
    await asyncio.sleep(0.01)
    async with _track("later", recorder):
        pass

    assert recorder.parents == {"later": None}


async def test_overlapping_streams_closed_in_opening_order_do_not_leak() -> None:
    recorder = _Recorder()
    first, second = _stream("first", recorder), _stream("second", recorder)

    await anext(first)
    await anext(second)
    await first.aclose()
    await second.aclose()
    async with _track("later", recorder):
        pass

    assert recorder.parents == {"later": None}


async def test_background_call_started_after_its_parent_ended_skips_it() -> None:
    """Only a call that is still open can be a parent."""
    recorder = _Recorder()
    child_ended = asyncio.Event()
    root_ended = asyncio.Event()

    async def background() -> None:
        async with _track("while-child-is-open", recorder):
            pass
        await child_ended.wait()
        async with _track("after-child-ended", recorder):
            pass
        await root_ended.wait()
        async with _track("after-root-ended", recorder):
            pass

    async with _track("root", recorder):
        async with _track("child", recorder):
            task = asyncio.create_task(background())
            await asyncio.sleep(0)
        child_ended.set()
        await asyncio.sleep(0.01)
    root_ended.set()
    await task

    assert recorder.parents == {
        "root": None,
        "child": "root",
        "while-child-is-open": "child",
        "after-child-ended": "root",
        "after-root-ended": None,
    }
