"""The server app must not emit FastAPI's own HTTP spans.

FastAPI 0.170 traces every request once a global TracerProvider exists and
records the query string. The project exports PydanticAI spans only, so
``create_app`` passes ``telemetry=`` with tracing, metrics and logs off.

The check runs in a fresh interpreter: the provider must exist before the app
is built, and a second ``create_app()`` in this process would fail on NiceGUI's
process-wide ``core.app`` (see ``test_openapi_metadata.py``).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("opentelemetry.sdk.trace")

_REPO_ROOT = Path(__file__).resolve().parents[4]

_SCRIPT = """
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

exporter = InMemorySpanExporter()
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(exporter))
trace.set_tracer_provider(provider)

from src._apps.server.app import app

with TestClient(app) as client:
    client.get("/health?token=secret")
print("spans", [span.name for span in exporter.get_finished_spans()])
"""


def test_server_app_emits_no_http_spans():
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "spans []" in result.stdout.splitlines(), result.stdout
