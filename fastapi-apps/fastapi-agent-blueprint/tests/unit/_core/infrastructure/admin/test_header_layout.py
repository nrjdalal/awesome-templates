"""The admin header stays on one line on a phone (#448 D10).

At 390px the brand and the three controls did not fit, so the header wrapped to
two lines. It no longer wraps: a long brand name truncates, and below ``sm`` the
username text is hidden behind its account icon while staying reachable through
the button's accessible name and its menu.
"""

from __future__ import annotations

import pytest

pytest.importorskip("nicegui")

from nicegui import ui  # noqa: E402

from src._core.infrastructure.admin.layout import admin_layout  # noqa: E402
from src._core.infrastructure.admin.theme import AdminClasses  # noqa: E402
from src.admin_identity.domain.dtos.admin_identity_dto import (  # noqa: E402
    AdminSessionDTO,
)

_USERNAME = "a-rather-long-operator"


@pytest.fixture
def elements():
    from nicegui.client import Client
    from nicegui.page import page as Page

    with Client(Page("/_header_test")) as client:
        admin_layout(
            [],
            session=AdminSessionDTO(user_id=1, username=_USERNAME, permissions=[]),
        )
        yield list(client.elements.values())


def _with_class(elements, name: str) -> list:
    return [element for element in elements if name in element.classes]


def test_header_and_both_of_its_groups_never_wrap(elements):
    (header,) = _with_class(elements, AdminClasses.HEADER)
    groups = header.default_slot.children

    assert "no-wrap" in header.classes
    assert len(groups) == 2
    assert all("no-wrap" in group.classes for group in groups)


def test_brand_truncates_and_leaves_the_controls_their_width(elements):
    (brand,) = _with_class(elements, AdminClasses.BRAND)
    (controls,) = [
        group
        for group in _with_class(elements, AdminClasses.HEADER)[0].default_slot.children
        if group is not brand
    ]

    # The header is not a Quasar ``row``, so ``col`` alone leaves min-width auto.
    assert {"col", "min-w-0"} <= set(brand.classes)
    assert "ellipsis" in brand.default_slot.children[-1].classes
    assert "col-auto" in controls.classes


def test_username_collapses_to_its_icon_on_phones_but_stays_reachable(elements):
    (button,) = [
        element
        for element in elements
        if isinstance(element, ui.button)
        and element.props.get("icon") == "account_circle"
    ]
    texts = [
        element
        for element in elements
        if getattr(element, "text", None) == _USERNAME and isinstance(element, ui.label)
    ]

    assert button.props.get("aria-label") == f"Account menu for {_USERNAME}"
    assert not button.text
    assert [("gt-xs" in t.classes, "lt-sm" in t.classes) for t in texts] == [
        (True, False),
        (False, True),
    ]
