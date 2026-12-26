"""Keep bound values out of database error messages while SQL echo is off.

``hide_parameters=True`` only removes the parameter list SQLAlchemy adds to an
error. The driver's own message can still quote a value: PostgreSQL answers a
unique violation with ``Key (email)=(a@b.c) already exists``, MySQL with
``Duplicate entry 'a@b.c'``. That text reaches the logs through ``str(exc)`` and
through every exception in the printed chain.

The driver message is therefore replaced, not searched for values: which part
of it is a value depends on driver, server version and server language. The new
text is built only from items known to be safe: exception types, error codes,
and the constraint, table and column names the driver reports separately.
"""

import re
from collections.abc import Iterator
from contextlib import suppress
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.engine import ExceptionContext
from sqlalchemy.exc import StatementError

_HIDDEN = "driver message hidden, SQL echo is off"

_DRIVER_PACKAGES = frozenset(
    {
        "asyncpg",
        "psycopg",
        "psycopg_binary",
        "psycopg_c",
        "aiomysql",
        "pymysql",
        "MySQLdb",
        "aiosqlite",
        "sqlite3",
    }
)
# Their errors carry ``args == (error number, message)``. In any other exception
# an integer in ``args`` may itself be a bound value.
_MYSQL_PACKAGES = frozenset({"aiomysql", "pymysql", "MySQLdb"})

_SQLSTATE = re.compile(r"[0-9A-Z]{5}")
_NAME_ATTRIBUTES = ("constraint_name", "table_name", "column_name")
_SAFE_ATTRIBUTES = frozenset(
    {
        "sqlstate",
        "pgcode",
        "sqlite_errorname",
        "schema_name",
        "data_type_name",
        "severity",
        "severity_en",
        "position",
        *_NAME_ATTRIBUTES,
    }
)


def hide_bound_values_in_errors(engine: Engine) -> None:
    """Replace the driver message of every failed statement or commit."""
    event.listen(engine, "handle_error", _redact)


def _redact(context: ExceptionContext) -> None:
    original = context.original_exception
    # No connection: connecting failed, so no statement and no value was sent.
    # Not an ``Exception``: a cancellation, which carries no driver message.
    if context.connection is None or not isinstance(original, Exception):
        return

    # An exception raised in here would replace the database error, so every
    # step falls back instead of failing.
    errors: list[Exception] = [original]
    with suppress(Exception):
        errors = list(_errors_of_the_statement(original))
    message = _HIDDEN
    with suppress(Exception):
        message = _safe_message(errors, connection_lost=context.is_disconnect)
    for error in errors:
        with suppress(Exception):
            _replace_message(error, message)

    wrapper = context.sqlalchemy_exception
    if isinstance(wrapper, StatementError) and wrapper is not original:
        kind = type(original)
        wrapper.args = (f"({kind.__module__}.{kind.__name__}) {message}",)


def _errors_of_the_statement(original: Exception) -> Iterator[Exception]:
    """The failed statement's own errors, outermost first.

    ``__cause__`` always belongs to the statement. ``__context__`` may instead
    be an error the caller was handling when the statement ran, such as the
    failure of an earlier statement. That one is not ours to change.
    """
    seen: set[int] = set()
    error: BaseException | None = original
    while isinstance(error, Exception) and id(error) not in seen:
        seen.add(id(error))
        yield error
        if error.__cause__ is not None:
            error = error.__cause__
        elif error.__context__ is not None and _was_handled_by_driver(
            error.__context__
        ):
            error = error.__context__
        else:
            return


def _package(module: str) -> str:
    return module.partition(".")[0]


def _is_driver_error(error: BaseException) -> bool:
    return _package(type(error).__module__) in _DRIVER_PACKAGES


def _was_handled_by_driver(error: BaseException) -> bool:
    """Whether the driver caught ``error`` itself, before raising the next one.

    A traceback starts at the frame that caught the error. Looking for driver
    frames further down would also match an earlier failed statement.
    """
    if error.__traceback__ is None:  # raised and caught in a C extension
        return _is_driver_error(error)
    caught_in = error.__traceback__.tb_frame.f_globals.get("__name__", "")
    return _package(caught_in) in _DRIVER_PACKAGES


def _safe_message(errors: list[Exception], *, connection_lost: bool) -> str:
    # The wrapper already names the first type; asyncpg's precise one
    # (``UniqueViolationError``) is only on the cause.
    parts = [f"{type(e).__module__}.{type(e).__name__}" for e in errors[1:]]
    if connection_lost:
        parts.append("connection lost")
    for error in errors:
        parts.extend(_codes_and_names(error))
    if not parts:
        return _HIDDEN
    return f"{_HIDDEN} ({'; '.join(dict.fromkeys(parts))})"


def _codes_and_names(error: Exception) -> Iterator[str]:
    sqlstate = getattr(error, "sqlstate", None)
    if isinstance(sqlstate, str) and _SQLSTATE.fullmatch(sqlstate):
        yield f"sqlstate={sqlstate}"
    if not _is_driver_error(error):
        return
    if (number := _mysql_error_number(error)) is not None:
        yield f"code={number}"
    errorname = getattr(error, "sqlite_errorname", None)
    if isinstance(errorname, str):
        yield f"code={errorname}"
    # asyncpg has the names on the error, psycopg on ``error.diag``.
    source: Any = getattr(error, "diag", error)
    for attribute in _NAME_ATTRIBUTES:
        name = getattr(source, attribute, None)
        if isinstance(name, str) and name:
            yield f"{attribute}={name}"


def _mysql_error_number(error: Exception) -> int | None:
    if _package(type(error).__module__) not in _MYSQL_PACKAGES or not error.args:
        return None
    number = error.args[0]
    return number if isinstance(number, int) else None


def _replace_message(error: Exception, message: str) -> None:
    number = _mysql_error_number(error)
    error.args = (message,) if number is None else (number, message)

    # Some types print attributes instead of, or in addition to, ``args``.
    if isinstance(error, OSError) and error.strerror is not None:
        error.strerror = message
        error.filename = error.filename2 = None
    if isinstance(error, UnicodeEncodeError):
        error.object, error.reason = "", message
        error.start = error.end = 0
    elif isinstance(error, UnicodeDecodeError):
        error.object, error.reason = b"", message
        error.start = error.end = 0
    for name, value in list(vars(error).items()):
        if (
            isinstance(value, (str, bytes))
            and not name.startswith("_")
            and name not in _SAFE_ATTRIBUTES
        ):
            setattr(error, name, None)
    if hasattr(error, "__notes__"):
        del error.__notes__
