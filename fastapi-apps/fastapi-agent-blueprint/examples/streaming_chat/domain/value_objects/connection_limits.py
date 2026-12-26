from dataclasses import dataclass


@dataclass(frozen=True)
class ConnectionLimits:
    """What one connection may use before the server closes it."""

    auth_seconds: float = 5
    idle_seconds: float = 60
    connection_seconds: float = 600
    message_bytes: int = 16 * 1024
    messages: int = 20
