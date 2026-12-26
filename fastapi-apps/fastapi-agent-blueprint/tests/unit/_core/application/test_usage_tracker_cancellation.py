"""A cancelled call leaves exactly one ledger row, and stays cancelled."""

from __future__ import annotations

import asyncio
import gc
import time
import weakref
from types import SimpleNamespace

import anyio
import pytest
from structlog.testing import capture_logs

from src._core.application import usage_tracker
from src._core.application.usage_tracker import track_agent_usage
from src._core.domain.value_objects.agent_usage_record import AgentUsageRecord


class _Recorder:
    """Like the real one, it awaits before the row is stored."""

    def __init__(self, *, seconds: float = 0.01, error: Exception | None = None):
        self.seconds = seconds
        self.error = error
        self.started = asyncio.Event()
        self.records: list[AgentUsageRecord] = []

    async def record_usage(self, record: AgentUsageRecord) -> AgentUsageRecord:
        self.started.set()
        await asyncio.sleep(self.seconds)
        if self.error is not None:
            raise self.error
        self.records.append(record)
        return record

    @property
    def rows(self) -> list[tuple[str, str, str | None]]:
        return [(r.call_id, r.status, r.error_code) for r in self.records]


def _track(recorder: _Recorder, call_id: str = "call"):
    return track_agent_usage(
        call_id=call_id, agent_name="agent", model="gpt-test", recorder=recorder
    )


async def _call(
    recorder: _Recorder, running: asyncio.Event, *, answered: bool = False
) -> None:
    async with _track(recorder) as capture:
        if answered:
            usage = SimpleNamespace(input_tokens=11, output_tokens=7)
            capture.set_result(SimpleNamespace(usage=usage))
        running.set()
        await asyncio.sleep(60)


async def _start(recorder: _Recorder, *, answered: bool = False) -> asyncio.Task[None]:
    running = asyncio.Event()
    call = asyncio.create_task(_call(recorder, running, answered=answered))
    await running.wait()
    return call


def _other_tasks() -> set[asyncio.Task]:
    return {task for task in asyncio.all_tasks() if task is not asyncio.current_task()}


async def _background_records_end() -> None:
    if others := _other_tasks():
        await asyncio.wait(others, timeout=5)
    assert _other_tasks() == set()


async def test_cancelled_call_is_recorded_once_and_stays_cancelled() -> None:
    recorder = _Recorder()
    call = await _start(recorder)

    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert call.cancelled()
    assert recorder.rows == [("call", "error", "CANCELLED")]
    assert recorder.records[0].input_tokens == 0


async def test_tokens_received_before_the_cancellation_are_recorded() -> None:
    recorder = _Recorder()
    call = await _start(recorder, answered=True)

    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert recorder.rows == [("call", "error", "CANCELLED")]
    record = recorder.records[0]
    assert (record.input_tokens, record.output_tokens) == (11, 7)


async def test_timeout_around_the_call_still_ends_as_a_timeout() -> None:
    recorder = _Recorder()

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.01):
            await _call(recorder, asyncio.Event())

    assert recorder.rows == [("call", "error", "CANCELLED")]


async def test_anyio_timeout_does_not_lose_the_row() -> None:
    """anyio cancels every further ``await`` too. taskiq uses this for a task's
    ``timeout`` label."""
    recorder = _Recorder()

    with pytest.raises(TimeoutError):
        with anyio.fail_after(0.01):
            await _call(recorder, asyncio.Event())
    await _background_records_end()

    assert recorder.rows == [("call", "error", "CANCELLED")]


async def test_cancelled_again_while_recording() -> None:
    recorder = _Recorder(seconds=0.05)
    call = await _start(recorder)

    call.cancel()
    await asyncio.wait_for(recorder.started.wait(), 5)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert recorder.rows == []  # the second one ended the wait ...
    await _background_records_end()
    assert recorder.rows == [("call", "error", "CANCELLED")]  # ... not the write


async def test_slow_recording_holds_the_cancellation_only_briefly(monkeypatch) -> None:
    monkeypatch.setattr(usage_tracker, "_MAX_WAIT_AFTER_CANCEL_SECONDS", 0.02)
    recorder = _Recorder(seconds=0.5)
    call = await _start(recorder)

    started = time.perf_counter()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert recorder.rows == []
    assert time.perf_counter() - started < 0.4
    await _background_records_end()
    assert recorder.rows == [("call", "error", "CANCELLED")]


async def test_failing_recording_is_logged_and_does_not_replace_the_cancellation() -> (
    None
):
    recorder = _Recorder(error=RuntimeError("ledger down"))
    call = await _start(recorder)

    with capture_logs() as logs:
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

    assert [
        (log["event"], log["call_id"], log["status"], str(log["exc_info"]))
        for log in logs
    ] == [("agent_usage_record_failed", "call", "agent_cancelled", "ledger down")]


async def test_cancelled_while_the_ok_row_is_written_keeps_that_row() -> None:
    recorder = _Recorder(seconds=0.05)

    async def finished_call() -> None:
        async with _track(recorder):
            pass

    call = asyncio.create_task(finished_call())
    await asyncio.wait_for(recorder.started.wait(), 5)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert recorder.rows == [("call", "ok", None)]


async def test_cancelled_while_the_error_row_is_written_keeps_that_row() -> None:
    recorder = _Recorder(seconds=0.05)

    async def failed_call() -> None:
        async with _track(recorder):
            raise ValueError("agent failed")

    call = asyncio.create_task(failed_call())
    await asyncio.wait_for(recorder.started.wait(), 5)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert recorder.rows == [("call", "error", "ValueError")]


async def test_writes_that_never_end_are_given_up_and_logged_once(monkeypatch) -> None:
    monkeypatch.setattr(usage_tracker, "_MAX_WAIT_AFTER_CANCEL_SECONDS", 0.01)
    monkeypatch.setattr(usage_tracker, "_MAX_BACKGROUND_WRITE_SECONDS", 0.05)
    recorder = _Recorder(seconds=3600)
    calls = [await _start(recorder) for _ in range(20)]

    with capture_logs() as logs:
        for call in calls:
            call.cancel()
        await asyncio.wait(calls)
        assert len(_other_tasks()) == 20  # still being written, in the background
        await _background_records_end()
        await asyncio.sleep(0)  # the callbacks of the last task

    assert all(call.cancelled() for call in calls)
    assert recorder.rows == []
    assert [(log["event"], log["status"]) for log in logs] == [
        ("agent_usage_record_failed", "agent_cancelled")
    ] * 20


async def test_background_write_keeps_its_task_alive(monkeypatch) -> None:
    """The event loop refers to tasks only weakly, so a write that waits for
    something nobody else holds could be collected halfway."""
    monkeypatch.setattr(usage_tracker, "_MAX_WAIT_AFTER_CANCEL_SECONDS", 0.01)
    rows: list[str | None] = []
    answers: list[weakref.ref[asyncio.Future[None]]] = []

    async def record_when_answered(record: AgentUsageRecord) -> AgentUsageRecord:
        answer = asyncio.get_running_loop().create_future()
        answers.append(weakref.ref(answer))
        await answer
        rows.append(record.error_code)
        return record

    async def cancelled_call() -> None:
        async with track_agent_usage(
            call_id="call",
            agent_name="agent",
            model="gpt-test",
            recorder=record_when_answered,
        ):
            raise asyncio.CancelledError

    await asyncio.wait({asyncio.create_task(cancelled_call())})
    gc.collect()

    answer = answers[0]()
    assert answer is not None
    answer.set_result(None)
    await _background_records_end()
    assert rows == ["CANCELLED"]


@pytest.mark.parametrize(
    ("agent_error", "logged_status"),
    [(None, "agent_success"), (ValueError("agent failed"), "agent_error")],
)
async def test_log_names_the_row_that_was_lost(
    agent_error: Exception | None, logged_status: str
) -> None:
    recorder = _Recorder(seconds=0.05, error=RuntimeError("ledger down"))

    async def ended_call() -> None:
        async with _track(recorder):
            if agent_error is not None:
                raise agent_error

    call = asyncio.create_task(ended_call())
    with capture_logs() as logs:
        await asyncio.wait_for(recorder.started.wait(), 5)
        call.cancel()
        await asyncio.wait({call})

    assert call.cancelled()
    assert [(log["event"], log["status"]) for log in logs] == [
        ("agent_usage_record_failed", logged_status)
    ]


async def test_nested_cancelled_calls_keep_their_parent_link() -> None:
    recorder = _Recorder()
    running = asyncio.Event()

    async def nested() -> None:
        async with _track(recorder, "parent"):
            async with _track(recorder, "child"):
                running.set()
                await asyncio.sleep(60)

    call = asyncio.create_task(nested())
    await running.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert recorder.rows == [
        ("child", "error", "CANCELLED"),
        ("parent", "error", "CANCELLED"),
    ]
    assert [r.parent_call_id for r in recorder.records] == ["parent", None]


def test_call_in_flight_when_the_event_loop_ends_is_recorded() -> None:
    """``asyncio.run`` cancels what is left, as when a worker stops."""
    recorders: list[_Recorder] = []

    async def main() -> asyncio.Task[None]:
        recorders.append(_Recorder())
        return await _start(recorders[0])

    call = asyncio.run(main())

    assert call.cancelled()
    assert recorders[0].rows == [("call", "error", "CANCELLED")]


async def test_stream_closed_early_writes_no_row() -> None:
    recorder = _Recorder()

    async def stream():
        async with _track(recorder):
            yield 1
            yield 2

    numbers = stream()
    assert await anext(numbers) == 1
    await numbers.aclose()
    await _background_records_end()

    assert recorder.rows == []
