"""The AsyncAPI document of the example, built from the code it describes.

Message schemas come from the Pydantic models and addresses from the registered
routes. What no code states, such as who sends what, is written here.
"""

from typing import Any, get_args

from fastapi import Request
from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode, models_json_schema

from ..schemas.streaming_chat_schema import (
    AnswerEvent,
    AnswerRequest,
    ClientMessage,
    ServerMessage,
)

ASYNCAPI_VERSION = "3.0.0"

_CLIENT = get_args(ClientMessage)
_SERVER = get_args(ServerMessage)
_EVENTS = get_args(AnswerEvent)


def _ref(*path: str) -> dict[str, str]:
    return {"$ref": "#/" + "/".join(path)}


def _message_name(model: type[BaseModel]) -> str:
    """The value of ``type`` on the wire, or the class name without one."""
    if field := model.model_fields.get("type"):
        return get_args(field.annotation)[0]
    return model.__name__


def _messages(*models: type[BaseModel]) -> dict[str, Any]:
    names = map(_message_name, models)
    return {name: _ref("components", "messages", name) for name in names}


def _of_channel(channel: str, *models: type[BaseModel]) -> list[dict[str, str]]:
    names = map(_message_name, models)
    return [_ref("channels", channel, "messages", name) for name in names]


def build_asyncapi_document(request: Request) -> dict[str, Any]:
    requests = [*_CLIENT, AnswerRequest]
    replies = list(dict.fromkeys([*_SERVER, *_EVENTS]))
    models: list[tuple[type[BaseModel], JsonSchemaMode]] = [
        *((model, "validation") for model in requests),
        *((model, "serialization") for model in replies),
    ]
    _, definitions = models_json_schema(
        models, ref_template="#/components/schemas/{model}"
    )
    secure = request.url.scheme == "https"
    # As in OpenAPI: a proxy may forward only what is below the root path.
    server = {"host": request.url.netloc, "pathname": request.scope["root_path"]}
    address = request.app.url_path_for

    return {
        "asyncapi": ASYNCAPI_VERSION,
        "info": {
            "title": "Streaming chat",
            "version": "1.0.0",
            "description": (
                "One question, one answer in pieces, over a WebSocket or as "
                "server-sent events. **Receive** and **send** are seen from the "
                "server: it receives questions and sends answers."
            ),
        },
        "defaultContentType": "application/json",
        "servers": {
            "ws": {**server, "protocol": "wss" if secure else "ws"},
            "http": {**server, "protocol": "https" if secure else "http"},
        },
        "channels": {
            "chat": {
                "title": "WebSocket",
                "description": (
                    "The first message must be `auth`. Every message is a JSON text."
                ),
                "address": str(address("streaming_chat")),
                "servers": [_ref("servers", "ws")],
                "messages": _messages(*_CLIENT, *_SERVER),
                "bindings": {"ws": {"method": "GET", "bindingVersion": "0.1.0"}},
            },
            "answers": {
                "title": "Server-sent events",
                "description": (
                    "The response is `text/event-stream`. Each event is one "
                    "`data:` line with a JSON text, without `event` or `id`. The "
                    "stream ends after `answer_done` or `answer_failed`; a broken "
                    "stream cannot be resumed."
                ),
                "address": str(address("stream_answer")),
                "servers": [_ref("servers", "http")],
                "messages": _messages(AnswerRequest, *_EVENTS),
            },
        },
        "operations": {
            "receiveMessage": {
                "action": "receive",
                "summary": "What the client may send.",
                "channel": _ref("channels", "chat"),
                "messages": _of_channel("chat", *_CLIENT),
            },
            "sendMessage": {
                "action": "send",
                "summary": "What the server sends.",
                "channel": _ref("channels", "chat"),
                "messages": _of_channel("chat", *_SERVER),
            },
            "streamAnswer": {
                "action": "receive",
                "summary": "A question in the request, the answer in the response.",
                "channel": _ref("channels", "answers"),
                "security": [_ref("components", "securitySchemes", "accessToken")],
                "bindings": {"http": {"method": "POST", "bindingVersion": "0.3.0"}},
                "messages": _of_channel("answers", AnswerRequest),
                "reply": {
                    "channel": _ref("channels", "answers"),
                    "messages": _of_channel("answers", *_EVENTS),
                },
            },
        },
        "components": {
            "messages": {
                _message_name(model): {
                    "name": _message_name(model),
                    "payload": _ref("components", "schemas", model.__name__),
                }
                for model in [*requests, *replies]
            },
            "schemas": definitions["$defs"],
            "securitySchemes": {
                "accessToken": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                    "description": "The customer access token of the REST API.",
                }
            },
        },
    }
