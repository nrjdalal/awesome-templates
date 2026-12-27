"""No dependency may install a top-level ``tools`` package (#506).

site-packages wins over a directory without ``__init__.py``, so such a package
hides this repository's ``tools/`` on import. mako 1.4.0 shipped one and was
yanked from PyPI for it.
"""

from importlib.metadata import packages_distributions


def test_no_dependency_installs_a_tools_package() -> None:
    assert packages_distributions().get("tools", []) == []
