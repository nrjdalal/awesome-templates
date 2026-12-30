"""Integration tests for non-UTF-8 SQLite TEXT reads via repositories (#556)."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import StatementError
from structlog.testing import capture_logs

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig
from src._core.infrastructure.persistence.rdb.database import Base, Database
from src._core.infrastructure.persistence.rdb.sqlite_connection import (
    MalformedSqliteText,
    MalformedSqliteTextWriteError,
)
from src.admin_identity.domain.services.admin_identity_service import (
    AdminIdentityService,
)
from src.admin_identity.infrastructure.database.models.admin_identity_model import (
    AdminIdentityModel,
)
from src.admin_identity.infrastructure.repositories.admin_identity_repository import (
    AdminIdentityRepository,
)

ENGINE = os.environ.get("TEST_DB_ENGINE", "sqlite").lower()

pytestmark = pytest.mark.skipif(
    ENGINE != "sqlite",
    reason="SQLite-specific C UTF-8 text_factory decoding behavior (#556).",
)


async def test_repository_reads_and_repairs_rows_with_non_utf8_sqlite_text(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "non_utf8.db"
    db = Database("sqlite", "", "", "", 0, str(db_path), DatabaseConfig())
    try:
        async with db.async_engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[Base.metadata.tables[AdminIdentityModel.__tablename__]],
            )

        raw = sqlite3.connect(db_path)
        try:
            raw.execute(
                """
                INSERT INTO admin_identity
                    (id, username, full_name, email, password, permissions,
                     password_temporary, is_bootstrap_admin)
                VALUES
                    (1, 'bad_text', CAST(x'fffe' AS TEXT), 'bad_text@example.com',
                     'hash', '["docs"]', 0, 1)
                """
            )
            raw.execute(
                """
                INSERT INTO admin_identity
                    (id, username, full_name, email, password, permissions,
                     password_temporary, is_bootstrap_admin)
                VALUES
                    (2, 'bad_perms', 'Bad Perms', 'bad_perms@example.com',
                     'hash', CAST(x'ff' AS TEXT), 0, 0)
                """
            )
            raw.execute(
                """
                INSERT INTO admin_identity
                    (id, username, full_name, email, password, permissions,
                     password_temporary, is_bootstrap_admin)
                VALUES
                    (3, 'valid', 'Valid 한', 'valid@example.com',
                     'hash', '["accounts", "docs"]', 0, 0)
                """
            )
            raw.commit()
        finally:
            raw.close()

        repo = AdminIdentityRepository(database=db)
        with capture_logs() as logs:
            rows = {row.username: row for row in await repo.select_all_admins()}

        assert len(rows) == 3
        assert rows["bad_text"].full_name == "[malformed UTF-8 (2B)]"
        assert rows["bad_text"].permissions == ["docs"]
        assert rows["bad_text"].permissions_malformed is False

        assert rows["bad_perms"].full_name == "Bad Perms"
        assert rows["bad_perms"].permissions == []
        assert rows["bad_perms"].permissions_malformed is True

        assert rows["valid"].full_name == "Valid 한"
        assert rows["valid"].permissions == ["accounts", "docs"]
        assert rows["valid"].permissions_malformed is False

        # Logs name the affected columns cleanly without raw byte leakage.
        warning_events = [
            entry for entry in logs if entry.get("event") == "sqlite_non_utf8_text_read"
        ]
        assert len(warning_events) >= 2
        assert any(
            str(e.get("column", "")).endswith("full_name") for e in warning_events
        )
        assert any(
            str(e.get("column", "")).endswith("permissions") for e in warning_events
        )

        # Single-row repository lookups stay readable too.
        by_name = await repo.select_data_by_username("bad_perms")
        assert by_name is not None
        assert by_name.permissions_malformed is True

        # Binding a flagged marker back through a repository/session update is refused.
        async with db.session() as session:
            text_val = (
                await session.execute(text("SELECT CAST(x'ff' AS TEXT)"))
            ).scalar_one()
            blob_val = (
                await session.execute(text("SELECT CAST(x'ff80' AS BLOB)"))
            ).scalar_one()
            assert isinstance(text_val, MalformedSqliteText)
            assert blob_val == b"\xff\x80"

            with pytest.raises(
                (MalformedSqliteTextWriteError, StatementError)
            ) as exc_info:
                await session.execute(
                    text("UPDATE admin_identity SET full_name = :name WHERE id = 1"),
                    {"name": text_val},
                )
            if isinstance(exc_info.value, StatementError):
                assert isinstance(exc_info.value.orig, MalformedSqliteTextWriteError)

        # Original raw bytes stay untouched after refused write-back.
        check_raw = sqlite3.connect(db_path)
        try:
            assert check_raw.execute(
                "SELECT hex(full_name) FROM admin_identity WHERE id = 1"
            ).fetchone() == ("FFFE",)
        finally:
            check_raw.close()

        # Accounts with malformed non-UTF-8 permissions can be repaired cleanly (#530 parity).
        service = AdminIdentityService(admin_repository=repo)
        repaired = await service.update_admin_permissions(
            rows["bad_perms"].id,
            ["docs"],
            username="bad_perms",
            expected=rows["bad_perms"].permissions,
        )
        assert repaired is not None
        assert repaired.permissions == ["docs"]
        assert repaired.permissions_malformed is False
    finally:
        await db.dispose()
