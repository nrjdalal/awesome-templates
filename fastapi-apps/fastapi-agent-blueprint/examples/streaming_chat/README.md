# Streaming Chat Example

Two endpoints that answer a question in pieces: a WebSocket, and a `POST` whose response
is a stream of server-sent events (SSE). They show where streaming belongs in the layers,
how a connection starts and ends, how to authenticate a browser, and how to document both
with AsyncAPI. The answer is a fixed stand-in, so it needs no LLM key and costs nothing.

The [guide](../../docs/tutorial/websocket.md) explains the code and helps to choose
between the two. For the same layers behind a REST endpoint, compare with
[`simple_chatbot`](../simple_chatbot/).

## Run it

```bash
cp -r examples/streaming_chat src/streaming_chat
make quickstart
```

| Address | What it is |
|---|---|
| `ws://127.0.0.1:8001/v1/streaming-chat/ws` | The WebSocket. OpenAPI cannot describe it, so `/docs` does not show it |
| `http://127.0.0.1:8001/v1/streaming-chat/answers` | The SSE endpoint. `/docs` shows the request, not the events |
| <http://127.0.0.1:8001/asyncapi> | The [documentation](#the-asyncapi-page) of both |

In a second terminal, create a user:

```bash
curl -X POST http://127.0.0.1:8001/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username": "chatuser", "fullName": "Chat User", "email": "chat@example.com", "password": "Streaming-chat-1"}'
```

### SSE with curl

```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8001/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "chatuser", "password": "Streaming-chat-1"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["data"]["accessToken"])')

curl -N -X POST http://127.0.0.1:8001/v1/streaming-chat/answers \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text": "Is it on?"}'
```

```text
data: {"type":"answer_delta","text":"You "}

data: {"type":"answer_delta","text":"asked: "}

data: {"type":"answer_delta","text":"Is "}

data: {"type":"answer_delta","text":"it "}

data: {"type":"answer_delta","text":"on? "}

data: {"type":"answer_done"}
```

### WebSocket from Python

Save this as `chat.py` next to the repository, not inside it, where a new Python file
restarts the server. Then run `uv run --no-sync python ../chat.py`:

```python
import asyncio
import json

import httpx
from websockets.asyncio.client import connect

LOGIN = {"username": "chatuser", "password": "Streaming-chat-1"}


async def main() -> None:
    response = httpx.post("http://127.0.0.1:8001/v1/auth/login", json=LOGIN)
    token = response.json()["data"]["accessToken"]

    async with connect("ws://127.0.0.1:8001/v1/streaming-chat/ws") as websocket:
        await websocket.send(json.dumps({"type": "auth", "accessToken": token}))
        print(await websocket.recv())
        await websocket.send(json.dumps({"type": "question", "text": "Is it on?"}))
        async for message in websocket:
            print(message)
            if json.loads(message)["type"] == "answer_done":
                break


asyncio.run(main())
```

```text
{"type":"ready"}
{"type":"answer_delta","text":"You "}
{"type":"answer_delta","text":"asked: "}
{"type":"answer_delta","text":"Is "}
{"type":"answer_delta","text":"it "}
{"type":"answer_delta","text":"on? "}
{"type":"answer_done"}
```

### Both from a browser

Open <http://127.0.0.1:8001/docs>, then paste this into the developer console to log in:

```js
const login = await fetch("/v1/auth/login", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username: "chatuser", password: "Streaming-chat-1" }),
});
const { accessToken } = (await login.json()).data;
```

SSE, read with `fetch`:

```js
const response = await fetch("/v1/streaming-chat/answers", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    Authorization: `Bearer ${accessToken}`,
  },
  body: JSON.stringify({ text: "Is it on?" }),
});
const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
let buffer = "";
for (;;) {
  const { done, value } = await reader.read();
  if (done) break;
  const events = (buffer + value).split("\n\n");
  buffer = events.pop(); // an event can arrive in two parts
  for (const event of events) console.log(JSON.parse(event.slice("data: ".length)));
}
```

The WebSocket:

```js
const socket = new WebSocket(`ws://${location.host}/v1/streaming-chat/ws`);
socket.onopen = () => socket.send(JSON.stringify({ type: "auth", accessToken }));
socket.onclose = (event) => console.log("closed", event.code, event.reason);
socket.onmessage = ({ data }) => {
  console.log(data);
  if (JSON.parse(data).type === "ready")
    socket.send(JSON.stringify({ type: "question", text: "Is it on?" }));
};
```

After 60 seconds without a question the console shows `closed 1008 IDLE_TIMEOUT`.

## Messages

### WebSocket

Every message is a JSON text with a `type`.

| From | `type` | Other fields | Meaning |
|---|---|---|---|
| Client | `auth` | `accessToken` | Must be the first message |
| Client | `question` | `text`, 1 to 2,000 characters | Questions are answered one after the other |
| Server | `ready` | | The token was accepted |
| Server | `answer_delta` | `text` | One piece of the answer |
| Server | `answer_done` | | The answer is complete |
| Server | `error` | `code`: `INVALID_MESSAGE` | The message was ignored; the connection stays open |

When the server ends the connection, the close code and reason say why:

| Code | Reason | When |
|---|---|---|
| 1008 | `UNAUTHORIZED` | No valid token, an expired one, or a user who no longer exists |
| 1008 | `AUTH_TIMEOUT` | No token within 5 seconds |
| 1008 | `IDLE_TIMEOUT` | No question for 60 seconds |
| 1008 | `CONNECTION_TIMEOUT` | The connection is 10 minutes old |
| 1008 | `MESSAGE_LIMIT` | 20 messages after the token, invalid ones included |
| 1009 | `MESSAGE_TOO_BIG` | A message over 16 KB |
| 1003 | `TEXT_ONLY` | A binary message |
| 1011 | `INTERNAL_ERROR` | An error in the server |
| 1012 | | The server is shutting down |

A page from an origin that `ALLOW_ORIGINS` does not list gets HTTP 403 instead of a
connection.

### SSE

The request body is `{"text": "..."}` with 1 to 2,000 characters. Without a valid access
token the response is a normal 401, for an unreadable body a normal 422. Otherwise the
status is 200 and every event is one `data:` line with a JSON text:

| `type` | Other fields | Meaning |
|---|---|---|
| `answer_delta` | `text` | One piece of the answer |
| `answer_done` | | The answer is complete |
| `answer_failed` | `code`: `INTERNAL_ERROR` or `ANSWER_TIMEOUT` (120 seconds) | The answer broke off. The status was sent before, so it is still 200 |

A stream that ends without `answer_done` or `answer_failed` was cut off. It cannot be
resumed, because the answer is not stored: ask again.

## The AsyncAPI page

`/asyncapi` shows both endpoints and their messages, `/asyncapi.json` is the document
behind it. Both exist only where `/docs` exists: with `ENV` set to `quickstart`, `dev` or
`local`.

- **There is no file to maintain.** `interface/server/asyncapi/asyncapi_document.py`
  builds the document from the Pydantic models and the registered routes. A new message
  belongs in one of the unions at the end of `streaming_chat_schema.py`; a new endpoint
  needs a channel in the document. Tests fail when either is missing.
- **It is AsyncAPI 3.0.0 as JSON.** The format allows JSON as well as YAML.
- **The viewer comes from a CDN.** The browser loads version 3.3.6 of
  [`asyncapi-react`](https://github.com/asyncapi/asyncapi-react) (Apache-2.0, 3.2 MB) from
  `cdn.jsdelivr.net` and refuses a file that does not match the hash in the page. Without
  internet access the page links to `/asyncapi.json` instead.
- **A Content-Security-Policy** must allow `'unsafe-eval'` for the script of this page.
  The server sends no such header today.
- **Addresses on the page begin with `/api`**, the root path of the server, as in
  OpenAPI. They also work behind a proxy that forwards only `/api`. Without a proxy, the
  addresses above work as well.
- The page cannot send messages. Use the commands above.
- `/asyncapi` describes this example only. A second domain with streaming endpoints needs
  an address of its own, or one document that joins both.

## Tests

```bash
uv run pytest tests/unit/streaming_chat tests/integration/examples
```

## Clean up

```bash
rm -rf src/streaming_chat
rm -f ./quickstart.db ../chat.py
```
