"""Substring search for a term typed by a person (#480)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement
from sqlalchemy.orm import InstrumentedAttribute

# Not the backslash: in a MySQL string literal it needs escaping of its own.
_ESCAPE = "/"


def contains_ignore_case(
    column: InstrumentedAttribute[Any], term: str
) -> ColumnElement[bool]:
    """``column`` contains ``term``, ignoring case.

    Every character of ``term`` is plain text. ``%`` and ``_`` would otherwise be
    wildcards, and without an ``ESCAPE`` clause PostgreSQL and MySQL also read a
    backslash as an escape while SQLite does not.
    """
    for special in (_ESCAPE, "%", "_"):  # the escape character first
        term = term.replace(special, _ESCAPE + special)
    return column.ilike(f"%{term}%", escape=_ESCAPE)
