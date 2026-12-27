"""The browser tests are skipped where Playwright is absent, except where they must run."""

import importlib
import os

# The CI job made for them sets this. A skip there would leave it green with
# nothing checked, so a missing package stops the run instead. A missing browser
# needs nothing here: starting it fails.
if os.environ.get("BROWSER_TESTS_REQUIRED"):
    # By name: a plain import would make pyright ask for the package everywhere.
    importlib.import_module("nicegui")
    importlib.import_module("playwright.sync_api")
