"""What ``DATABASE_SSL_MODE`` and ``DATABASE_SSL_CA`` mean.

Apart from ``src._core.config`` because the migrations and the scripts read
``DATABASE_*`` without the settings.
"""

import os
import ssl
from pathlib import Path

from src._core.environment import STRICT_ENVS

SSL_MODES = ("disable", "require", "verify-ca", "verify-full")


def resolve_ssl_mode(
    engine: str, env: str, mode: str | None, ca: str | None
) -> str | None:
    """The mode to connect with. ``None`` leaves the choice to the driver.

    Raises ``ValueError`` for settings that do not fit together.
    """
    mode = (mode or "").strip().lower()
    if mode and mode not in SSL_MODES:
        raise ValueError(
            f"Unknown DATABASE_SSL_MODE '{mode}'. "
            f"Expected one of: {', '.join(SSL_MODES)}"
        )
    if mode in ("verify-ca", "verify-full"):
        if not ca:
            raise ValueError(f"DATABASE_SSL_MODE={mode} needs DATABASE_SSL_CA")
        if not Path(ca).is_file():
            raise ValueError(f"DATABASE_SSL_CA names no file: '{ca}'")
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(ca)
        except OSError:  # ``ssl.SSLError`` too
            raise ValueError(
                f"DATABASE_SSL_CA cannot be read or is not a PEM file with "
                f"certificates: '{ca}'"
            ) from None
    elif ca:
        raise ValueError(
            "DATABASE_SSL_CA has no effect without "
            "DATABASE_SSL_MODE=verify-ca or verify-full"
        )

    if engine == "sqlite":
        return None
    if mode:
        return mode
    if env not in STRICT_ENVS:
        return None
    if engine == "postgresql" and os.getenv("PGSSLMODE"):
        # Both drivers read it, with ``PGSSLROOTCERT`` and the other variables.
        return None
    return "require"
