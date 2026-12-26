"""The environment names ``ENV`` can take.

Apart from ``src._core.config`` because the migrations and the scripts read
``ENV`` before they load the settings.
"""

KNOWN_ENVS = ("quickstart", "local", "dev", "stg", "prod")
STRICT_ENVS = frozenset({"stg", "prod"})


def normalize_env(value: str) -> str:
    """The known name ``value`` stands for, whatever its letter case.

    An unknown name comes back as written, for the caller to report.
    """
    lowered = value.lower()
    return lowered if lowered in KNOWN_ENVS else value
