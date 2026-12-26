"""The AsyncAPI document of the example must match the code and the format."""

from __future__ import annotations

import copy
import inspect
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from jsonschema import Draft7Validator
from pydantic import BaseModel
from referencing import Registry

from examples.streaming_chat.interface.server.schemas import streaming_chat_schema

from .conftest import TOKEN, Example

SPEC = Path(__file__).parent / "asyncapi_spec" / "3.0.0.json"


@pytest.fixture
def document(example: Example) -> dict[str, Any]:
    response = TestClient(example.app).get("/asyncapi.json")
    assert response.status_code == 200
    return response.json()


def resolve(document: dict[str, Any], reference: str) -> Any:
    node = document
    for key in reference.removeprefix("#/").split("/"):
        node = node[key]
    return resolve(document, node["$ref"]) if "$ref" in node else node


def references(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if "$ref" in node:
            yield node["$ref"]
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from references(child)


def format_errors(document: dict[str, Any]) -> list[str]:
    schema = json.loads(SPEC.read_text())
    # An empty registry: a missing definition fails instead of being downloaded.
    validator = Draft7Validator(schema, registry=Registry())
    return [error.message for error in validator.iter_errors(document)]


def is_valid(document: dict[str, Any], messages: list[Any], sent: Any) -> bool:
    """Whether ``sent`` matches exactly one of ``messages`` of the document."""
    schemas = {
        "oneOf": [
            resolve(document, message["$ref"])["payload"] for message in messages
        ],
        "components": document["components"],
    }
    return Draft7Validator(schemas, registry=Registry()).is_valid(sent)


def is_event_stream(route: APIRoute) -> bool:
    """By what the route returns, declares or has as its response class."""
    returned = inspect.signature(route.endpoint).return_annotation
    declared = route.responses.get(200, {}).get("content", {})
    media_types = {
        getattr(c, "media_type", "") for c in (returned, route.response_class)
    }
    return "text/event-stream" in media_types | set(declared)


class TestFormat:
    def test_the_document_is_valid_asyncapi(self, document: dict[str, Any]):
        assert document["asyncapi"] == "3.0.0"
        assert format_errors(document) == []

    @pytest.mark.parametrize(
        "damage",
        [
            lambda document: document["info"].pop("version"),
            lambda document: document["channels"]["chat"].update(adress="/typo"),
            lambda document: document["operations"]["sendMessage"].update(action="x"),
        ],
        ids=["missing field", "unknown field", "unknown action"],
    )
    def test_the_check_notices_a_mistake(
        self, document: dict[str, Any], damage: Callable[[dict[str, Any]], Any]
    ):
        damaged = copy.deepcopy(document)
        damage(damaged)
        assert format_errors(damaged)

    def test_every_reference_leads_somewhere(self, document: dict[str, Any]):
        # The JSON Schema above does not notice a reference to nothing.
        found = set(references(document))
        assert len(found) > 20
        for reference in found:
            assert resolve(document, reference)


class TestMatchesTheCode:
    def test_every_streaming_route_is_a_channel(
        self, example: Example, document: dict[str, Any]
    ):
        streaming = {
            route.path
            for route in example.app.routes
            if isinstance(route, APIWebSocketRoute)
            or isinstance(route, APIRoute)
            and is_event_stream(route)
        }
        assert len(streaming) == 2
        channels = document["channels"].values()
        assert {channel["address"] for channel in channels} == streaming

    def test_every_message_model_is_a_message(self, document: dict[str, Any]):
        models = {
            name
            for name, model in inspect.getmembers(
                streaming_chat_schema, inspect.isclass
            )
            if issubclass(model, BaseModel)
            and model.__module__ == streaming_chat_schema.__name__
        }
        messages = document["components"]["messages"].values()
        described = [message["payload"]["$ref"] for message in messages]
        assert sorted(described) == sorted(f"#/components/schemas/{m}" for m in models)

    @pytest.mark.asyncio
    async def test_a_websocket_conversation_matches(
        self, example: Example, document: dict[str, Any]
    ):
        operations = document["operations"]
        from_client = operations["receiveMessage"]["messages"]
        from_server = operations["sendMessage"]["messages"]

        async with example.connect() as client:
            received = []
            for message, last in [
                ({"type": "auth", "accessToken": TOKEN}, "ready"),
                ({"type": "question", "text": "x" * 2000}, "answer_done"),
                ({"type": "question", "text": ""}, "error"),
            ]:
                valid = is_valid(document, from_client, message)
                assert valid is (last != "error")
                client.send(**message)
                while not received or received[-1]["type"] != last:
                    received.append(await client.receive())
            client.leave()

        assert {message["type"] for message in received} == {
            reference["$ref"].rpartition("/")[2] for reference in from_server
        }
        for message in received:
            assert is_valid(document, from_server, message), message

    @pytest.mark.asyncio
    @pytest.mark.parametrize("seconds", [0, 3600], ids=["failed", "complete"])
    async def test_an_answer_as_events_matches(
        self, example: Example, document: dict[str, Any], seconds: float
    ):
        operation = document["operations"]["streamAnswer"]
        example.set_answer_seconds(seconds)
        async with example.request_answer("hello") as client:
            pass
        request = json.loads(client.body)
        assert is_valid(document, operation["messages"], request)
        assert not is_valid(document, operation["messages"], {"text": "x" * 2001})
        assert client.events
        for event in client.events:
            assert is_valid(document, operation["reply"]["messages"], event), event

    def test_the_sse_request_is_described_as_the_route_expects_it(
        self, example: Example, document: dict[str, Any]
    ):
        operation = document["operations"]["streamAnswer"]
        openapi = TestClient(example.app).get("/openapi.json").json()
        (path, methods), *others = openapi["paths"].items()
        assert not others  # OpenAPI knows no WebSocket
        assert resolve(document, operation["channel"]["$ref"])["address"] == path
        assert [operation["bindings"]["http"]["method"].lower()] == list(methods)
        (security,) = operation["security"]
        scheme = resolve(document, security["$ref"])
        (expected,) = openapi["components"]["securitySchemes"].values()
        assert (scheme["type"], scheme["scheme"]) == (
            expected["type"],
            expected["scheme"],
        )

    @pytest.mark.parametrize(
        ("base_url", "protocols"),
        [
            ("http://localhost:8001", {"ws", "http"}),
            ("https://dev.example", {"wss", "https"}),
        ],
    )
    def test_the_servers_are_the_one_that_was_asked(
        self, example: Example, base_url: str, protocols: set[str]
    ):
        client = TestClient(example.app, base_url=base_url, root_path="/root")
        servers = client.get("/asyncapi.json").json()["servers"].values()
        assert {server["host"] for server in servers} == {base_url.split("//")[1]}
        assert {server["pathname"] for server in servers} == {"/root"}
        assert {server["protocol"] for server in servers} == protocols


class TestPage:
    def test_the_viewer_has_a_fixed_version_and_a_hash(self, example: Example):
        page = TestClient(example.app).get("/asyncapi").text
        external = re.findall(r"<(?:script|link)[^>]*https://[^>]*>", page)
        assert len(external) == 2
        for tag in external:
            assert re.search(r"/@asyncapi/react-component@\d+\.\d+\.\d+/", tag), tag
            assert re.search(r'integrity="sha384-[A-Za-z0-9+/]{64}"', tag), tag
            assert 'crossorigin="anonymous"' in tag, tag

    def test_neither_address_is_part_of_openapi(self, example: Example):
        paths = TestClient(example.app).get("/openapi.json").json()["paths"]
        assert list(paths) == ["/v1/streaming-chat/answers"]
        content = paths["/v1/streaming-chat/answers"]["post"]["responses"]["200"]
        assert list(content["content"]) == ["text/event-stream"]
