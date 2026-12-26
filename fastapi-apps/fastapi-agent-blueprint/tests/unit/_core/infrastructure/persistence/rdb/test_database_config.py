"""The connection options of stg and prod must be ones the async driver takes.

An unknown option is a ``TypeError`` on every connection attempt, before the
network is reached. Both drivers name their options in the signature of
``connect``, so this needs no database server.
"""

import inspect

import aiomysql
import asyncpg
import pytest

from src._core.infrastructure.persistence.rdb.config import DatabaseConfig

CONNECT = {"postgresql": asyncpg.connect, "mysql": aiomysql.connect}

# In seconds. No connection shows that one of these is missing.
LIMITS = {
    "postgresql": {"timeout": 10, "command_timeout": 30},
    "mysql": {"connect_timeout": 10},
}


@pytest.mark.parametrize("env", ["stg", "prod"])
@pytest.mark.parametrize("engine", CONNECT)
def test_the_async_driver_accepts_every_connect_option(env: str, engine: str):
    options = DatabaseConfig.from_env(env, engine).connect_args

    assert LIMITS[engine].items() <= options.items()
    accepted = inspect.signature(CONNECT[engine]).parameters
    assert set(options) - set(accepted) == set()


@pytest.mark.parametrize("env", ["quickstart", "local", "dev"])
@pytest.mark.parametrize("engine", [*CONNECT, "sqlite"])
def test_other_environments_set_no_connect_option(env: str, engine: str):
    assert DatabaseConfig.from_env(env, engine).connect_args == {}
