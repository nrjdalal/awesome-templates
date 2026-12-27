"""The database can tell the worker's sessions from the server's (#519)."""

from src._apps.worker.broker import container


def test_worker_sessions_are_named_worker():
    config = container.db_config(engine="postgresql", env="prod")

    settings = config.connect_args["server_settings"]
    assert settings["application_name"] == "worker"
