"""Unit tests for SQLite connection helpers and non-UTF-8 text flagging (#509, #556)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from src._core.infrastructure.persistence.rdb.sqlite_connection import (
    LockReleasingConnection,
    MalformedSqliteText,
    MalformedSqliteTextWriteError,
    _decode_sqlite_text,
)


def test_decode_sqlite_text_preserves_valid_utf8_and_flags_invalid_bytes() -> None:
    valid = _decode_sqlite_text(b"hello-\xc3\xa9-\xed\x95\x9c\xea\xb8\x80")
    assert type(valid) is str
    assert valid == "hello-é-한글"

    flagged = _decode_sqlite_text(b"prefix-\xff\xfe-suffix")
    assert isinstance(flagged, MalformedSqliteText)
    assert flagged == "[malformed UTF-8 (16B)]"
    assert flagged.raw_bytes == b"prefix-\xff\xfe-suffix"
    assert "\ufffd" not in flagged


def test_lock_releasing_connection_flags_and_logs_column(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "text.db"
    conn = sqlite3.connect(db_path, factory=LockReleasingConnection)
    try:
        cur = conn.cursor()
        cur.execute("CREATE TABLE sample_items (id INT, txt TEXT, bin BLOB)")
        cur.execute(
            "INSERT INTO sample_items VALUES (1, CAST(x'ff80' AS TEXT), x'ff80')"
        )
        cur.execute("INSERT INTO sample_items VALUES (2, 'clean', x'0102')")

        with capture_logs() as logs:
            rows = cur.execute(
                "SELECT id, txt, bin FROM sample_items ORDER BY id"
            ).fetchall()

        assert len(rows) == 2
        row0_id, row0_txt, row0_bin = rows[0]
        assert row0_id == 1
        assert isinstance(row0_txt, MalformedSqliteText)
        assert row0_txt == "[malformed UTF-8 (2B)]"
        assert row0_txt.raw_bytes == b"\xff\x80"
        assert row0_bin == b"\xff\x80"
        assert rows[1] == (2, "clean", b"\x01\x02")

        assert logs == [
            {
                "event": "sqlite_non_utf8_text_read",
                "log_level": "warning",
                "column": "txt",
                "byte_length": 2,
            }
        ]

        # Binding the flagged marker must fail loudly via sqlite3 adapter in any clause.
        with pytest.raises(MalformedSqliteTextWriteError):
            conn.execute("UPDATE sample_items SET txt = ? WHERE id = 1", (row0_txt,))
        with pytest.raises(MalformedSqliteTextWriteError):
            conn.executemany(
                "UPDATE sample_items SET txt = ? WHERE id = ?", [(row0_txt, 1)]
            )
        with pytest.raises(MalformedSqliteTextWriteError):
            conn.execute("SELECT id FROM sample_items WHERE txt = ?", (row0_txt,))

        raw_hex = conn.execute(
            "SELECT hex(txt) FROM sample_items WHERE id = 1"
        ).fetchone()
        assert raw_hex == ("FF80",)
    finally:
        conn.close()
