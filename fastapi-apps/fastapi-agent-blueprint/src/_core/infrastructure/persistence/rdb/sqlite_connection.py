import contextlib
import sqlite3
import weakref
from typing import Any


class LockReleasingConnection(sqlite3.Connection):
    """A connection whose ``close()`` always releases the database file (#509).

    SQLite keeps a closed connection's locks for as long as one of its statements
    is open. A write cancelled during ``INSERT ... RETURNING`` leaves such a
    statement: SQLAlchemy closes the connection, but nothing closes the cursor.
    Every later write then failed until the garbage collector found it.

    A rollback alone is not enough. It ends the write lock, and the open cursor
    still holds a read lock that blocks the next commit.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._cursors: weakref.WeakSet[sqlite3.Cursor] = weakref.WeakSet()

    # SQLAlchemy opens every statement through here. ``execute()`` on the connection
    # itself does not call it.
    def cursor(self, *args: Any, **kwargs: Any) -> Any:
        cursor = super().cursor(*args, **kwargs)
        self._cursors.add(cursor)
        return cursor

    def close(self) -> None:
        # Nothing here may keep the connection from being closed.
        for cursor in list(self._cursors):
            with contextlib.suppress(sqlite3.Error):
                cursor.close()
        with contextlib.suppress(sqlite3.Error):
            self.rollback()
        super().close()
