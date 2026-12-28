"""Keep ``make lint``, ``make format``, and ``make check*`` aligned with CI Ruff scope.

Before #565, the Makefile ran Ruff over ``src/`` only while CI pre-commit hooks
linted and format-checked ``examples/``, ``tests/``, ``tools/``, and the rest of
the repository (excluding ``migrations/``). These tests pin the wider scope so
local ``make check`` catches issues outside ``src/``.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_MAKEFILE = _REPO_ROOT / "Makefile"
_PYPROJECT = _REPO_ROOT / "pyproject.toml"


def _recipe(target: str) -> str:
    body = _MAKEFILE.read_text()
    start = body.index(f"\n{target}:")
    lines = body[start + 1 :].splitlines()
    out = [lines[0]]
    for line in lines[1:]:
        if line and not line.startswith(("\t", " ")):
            break
        out.append(line)
    return "\n".join(out)


def test_makefile_ruff_targets_cover_full_repo() -> None:
    assert "uv run ruff check ." in _recipe("lint")
    assert "uv run ruff format ." in _recipe("format")

    for target in ("check-core", "check-full"):
        recipe = _recipe(target)
        assert "uv run ruff check ." in recipe, f"{target} must lint the full repo"
        assert "uv run ruff format --check ." in recipe, (
            f"{target} must format-check the full repo"
        )
        assert "ruff check src/" not in recipe
        assert "ruff format --check src/" not in recipe


def test_pyproject_ruff_excludes_migrations() -> None:
    with _PYPROJECT.open("rb") as handle:
        data = tomllib.load(handle)

    excluded = data.get("tool", {}).get("ruff", {}).get("exclude", [])
    assert "migrations" in excluded
