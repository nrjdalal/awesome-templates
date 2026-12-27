"""The admin grids in a real browser: rows are drawn, and clicking one works (#519).

What a row click sends is built by the browser, so no in-process test can see it
fail: before #450 a click on the audit log dropped the connection instead of
opening the entry (#448).

Run with ``uv sync --group browser --extra admin`` and
``uv run playwright install chromium``. Skipped where Playwright is absent.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

# Not a plain import: pyright runs where the package is absent.
playwright_api: Any = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect
pytest.importorskip("nicegui")

from dotenv import dotenv_values  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
_ADMIN = ("gridadmin", "grid-admin-password")
_CUSTOMER = "gridcustomer"
_WAIT_MS = 15_000  # a ceiling for a loaded CI runner, not a delay

_SEED_ADMIN = f"""
import asyncio
from scripts.seed_demo_admin import _seed
asyncio.run(_seed({_ADMIN[0]!r}, {_ADMIN[1]!r}, "grid@example.com", "Grid Admin"))
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _until_healthy(url: str, server: subprocess.Popen, log: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=5):
                return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(0.1)  # between two looks
    pytest.fail(f"The server did not start:\n{log.read_text()[-4000:]}")


def _register_customer(url: str) -> None:
    body = {
        "username": _CUSTOMER,
        "fullName": "Grid Customer",
        "email": "customer@example.com",
        "password": "grid-customer-password",
    }
    request = urllib.request.Request(
        f"{url}/v1/auth/register",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=30).close()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A quickstart server of our own: stub models, a database in a temp folder."""
    folder = tmp_path_factory.mktemp("browser")
    example = dotenv_values(_ROOT / "_env" / "quickstart.env.example")
    # Nothing of the caller's environment, and a working folder without a `.env`:
    # no real key or database can reach this server.
    env = {
        **{key: value for key, value in example.items() if value is not None},
        "DATABASE_NAME": str(folder / "admin.db"),
        "ADMIN_BOOTSTRAP_ENABLED": "false",
        "PYTHONPATH": str(_ROOT),
        "PATH": os.environ.get("PATH", ""),
    }
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    log = folder / "server.log"
    command = [sys.executable, "-m", "uvicorn", "src._apps.server.app:app"]
    command += ["--host", "127.0.0.1", "--port", str(port)]
    with log.open("w") as output:
        process = subprocess.Popen(
            command, cwd=folder, env=env, stdout=output, stderr=subprocess.STDOUT
        )
        try:
            _until_healthy(url, process, log)
            # The tables exist once the server is up.
            subprocess.run(
                [sys.executable, "-c", _SEED_ADMIN],
                cwd=folder,
                env=env,
                check=True,
                timeout=60,
            )
            _register_customer(url)
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def page(server: str, browser: Any) -> Iterator[Any]:
    """A logged-in tab."""
    context = browser.new_context(
        base_url=server, viewport={"width": 1400, "height": 900}
    )
    context.set_default_timeout(_WAIT_MS)
    tab = context.new_page()
    tab.goto("/admin/login")
    tab.get_by_label("Username").fill(_ADMIN[0])
    tab.get_by_label("Password").fill(_ADMIN[1])
    tab.get_by_role("button", name="Login").click()
    expect(tab).not_to_have_url(re.compile("/admin/login"), timeout=_WAIT_MS)
    yield tab
    context.close()


@pytest.mark.parametrize("key", [None, "Enter"], ids=["click", "enter"])
def test_a_list_row_opens_its_record(page: Any, key: str | None):
    page.goto("/admin/user")
    cell = page.get_by_role("gridcell", name=_CUSTOMER, exact=True)
    expect(cell).to_be_visible(timeout=_WAIT_MS)

    if key is None:
        cell.click()
    else:
        cell.press(key)

    expect(page).to_have_url(re.compile(r"/admin/user/\d+$"), timeout=_WAIT_MS)
    expect(page.get_by_text("Grid Customer")).to_be_visible(timeout=_WAIT_MS)


def test_an_audit_row_opens_its_detail(page: Any):
    # The login above wrote the entry.
    page.goto("/admin/audit-log")

    page.get_by_role("gridcell", name="LOGIN", exact=True).first.click()

    dialog = page.get_by_role("dialog")
    expect(dialog).to_have_count(1, timeout=_WAIT_MS)
    expect(dialog).to_contain_text("LOGIN", timeout=_WAIT_MS)
