"""The ``permissions`` column differs from plain JSON only in what it can read (#516)."""

from __future__ import annotations

import pytest
from sqlalchemy import JSON, MetaData, create_engine, text
from sqlalchemy.dialects import mysql, postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from src._core.infrastructure.persistence.rdb.database import Base
from src.admin_identity.infrastructure.database.models.admin_identity_model import (
    AdminIdentityModel,
)

_TABLE = Base.metadata.tables[AdminIdentityModel.__tablename__]
_DIALECTS = [sqlite.dialect(), postgresql.dialect(), mysql.dialect()]


@pytest.mark.parametrize("dialect", _DIALECTS, ids=lambda dialect: dialect.name)
def test_create_table_is_the_same_as_with_plain_json(dialect):
    table = _TABLE.to_metadata(MetaData())
    ours = str(CreateTable(table).compile(dialect=dialect))

    table.c.permissions.type = JSON()

    assert "permissions JSON" in ours
    assert ours == str(CreateTable(table).compile(dialect=dialect))


def test_none_is_written_as_json_null_not_replaced_by_the_default():
    engine = create_engine("sqlite://")
    _TABLE.create(engine)
    with Session(engine) as session:
        session.add(
            AdminIdentityModel(
                username="u", full_name="U", email="u@x", password="x", permissions=None
            )
        )
        session.commit()
        stored = session.scalar(text("SELECT permissions FROM admin_identity"))
    engine.dispose()

    assert stored == "null"
