"""Every process sends its last spans when it is stopped, and stops soon (#507)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent import futures
from pathlib import Path

import pytest

pytest.importorskip("opentelemetry.exporter.otlp.proto.grpc.trace_exporter")

import grpc
from opentelemetry.proto.collector.trace.v1 import (
    trace_service_pb2,
    trace_service_pb2_grpc,
)

from tests.support.container_env import BASE_ENV, REPO_ROOT

# Each process records one span once it serves. The batch exporter would send it only
# after OTEL_BSP_SCHEDULE_DELAY, so it arrives only if stopping the process sends it.
_SPAN = """
from opentelemetry import trace
def ready():
    trace.get_tracer("test").start_span("last-span").end()
    print("ready", flush=True)
"""
_HTTP = """
import uvicorn
class Server(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        ready()
Server(uvicorn.Config(app, port=0, log_config=None)).run()
"""
_PROCESSES = {
    "server": "from src._apps.server.app import app\n" + _SPAN + _HTTP,
    "mcp": "from src._apps.mcp.app import create_app\napp = create_app()\n"
    + _SPAN
    + _HTTP,
    # What the taskiq command does with the broker. ``os._exit`` skips the exit hooks,
    # so that only the worker's own shutdown hook can send the span.
    "worker": """
import asyncio, os, signal
from src._apps.worker.app import app
"""
    + _SPAN
    + """
async def main():
    app.is_worker_process = True
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    await app.startup()
    ready()
    await stop.wait()
    await app.shutdown()
    os._exit(0)
asyncio.run(main())
""",
    # The client of a stdio server ends it by closing stdin; here serving just returns.
    "mcp-stdio": """
import asyncio, os, signal
from src._apps.mcp import stdio
"""
    + _SPAN
    + """
class Server:
    async def run_stdio_async(self):
        stop = asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
        ready()
        await stop.wait()
async def known_user(container, user_id): pass
stdio.require_user = known_user
stdio.build_stdio_server = lambda container, user_id: Server()
asyncio.run(stdio.serve_stdio(1))
os._exit(0)
""",
}


class _Collector(trace_service_pb2_grpc.TraceServiceServicer):
    def __init__(self) -> None:
        self.names: list[str] = []
        self.answers = True
        self.stopped = threading.Event()

    def Export(self, request, context):  # noqa: N802 - the name is the protocol's
        if not self.answers:
            self.stopped.wait(60)
        self.names += [
            span.name
            for resource in request.resource_spans
            for scope in resource.scope_spans
            for span in scope.spans
        ]
        return trace_service_pb2.ExportTraceServiceResponse()


@pytest.fixture
def collector() -> Iterator[tuple[_Collector, int]]:
    servicer = _Collector()
    server = grpc.server(futures.ThreadPoolExecutor(2))
    trace_service_pb2_grpc.add_TraceServiceServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    yield servicer, port
    servicer.stopped.set()
    server.stop(None).wait(5)


def _stop_when_ready(name: str, port: int, directory: Path) -> tuple[float, str]:
    """Run a process until it serves, send SIGTERM; its stop time and its log."""
    log = directory / "log.txt"
    env = BASE_ENV | {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(REPO_ROOT),
        "DATABASE_NAME": str(directory / "app.db"),
        "BROKER_TYPE": "inmemory",
        "MCP_ENABLED": "true",
        "JWT_SECRET_KEY": "span-test-secret-" + "x" * 32,
        "OTEL_ENABLED": "true",
        "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{port}",
        "OTEL_BSP_SCHEDULE_DELAY": "600000",
    }
    with log.open("w") as output:
        process = subprocess.Popen(
            [sys.executable, "-c", _PROCESSES[name]],
            cwd=directory,
            env=env,
            stdout=output,
            stderr=output,
        )
        try:
            deadline = time.monotonic() + 60
            while "ready\n" not in log.read_text():
                assert process.poll() is None, log.read_text()
                assert time.monotonic() < deadline, log.read_text()
                time.sleep(0.05)
            process.send_signal(signal.SIGTERM)
            stopped_at = time.monotonic()
            process.wait(30)
            return time.monotonic() - stopped_at, log.read_text()
        finally:
            process.kill()
            process.wait()


@pytest.mark.parametrize("name", _PROCESSES)
def test_the_last_span_is_sent(name: str, collector, tmp_path: Path) -> None:
    if name.startswith("mcp"):
        pytest.importorskip("mcp")
    servicer, port = collector

    _, log = _stop_when_ready(name, port, tmp_path)

    assert servicer.names == ["last-span"], log


@pytest.mark.parametrize("name", ["server", "worker"])
def test_a_silent_collector_does_not_hold_the_process(
    name: str, collector, tmp_path: Path
) -> None:
    servicer, port = collector
    servicer.answers = False

    seconds, log = _stop_when_ready(name, port, tmp_path)

    assert "otel_shutdown_timed_out" in log
    # 3 seconds for the spans, the rest for a slow machine. The exporter alone would
    # take 10 or more.
    assert seconds < 8, log
