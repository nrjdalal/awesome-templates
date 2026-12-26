"""The AsyncAPI document and a page that shows it. Included only where /docs is."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..asyncapi.asyncapi_document import build_asyncapi_document

router = APIRouter()

_VIEWER = "https://cdn.jsdelivr.net/npm/@asyncapi/react-component@3.3.6"
# A new version needs new hashes: `openssl dgst -sha384 -binary <file> | base64`.
_SCRIPT_HASH = "sha384-KEWTueg80cAURGRcT8LvlJpwoLwTyZ4vVJCHlehfXzX2pSY/eE4JqHT3Opiwkush"
_STYLE_HASH = "sha384-9TE9CLnNvFU6y0ZZyE/+iHJQHgV8f4ZugzgJinET7C5zSBEb91L0BQvZTjagKKHT"

# Addresses are relative, so the page also works below the root path /api.
_PAGE = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <title>Streaming chat - AsyncAPI</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link rel="stylesheet" href="{_VIEWER}/styles/default.min.css"
      integrity="{_STYLE_HASH}" crossorigin="anonymous">
    <style>
      /* The viewer has no dark theme. */
      :root {{ color-scheme: light; }}
      body {{ margin: 0; background: #fff; color: #1f2328; font-family: system-ui, sans-serif; }}
      #notice {{ margin: 0; padding: 1.5rem; }}
    </style>
  </head>
  <body>
    <div id="asyncapi">
      <p id="notice">Loading the viewer from cdn.jsdelivr.net. If nothing happens,
        read the document itself: <a href="asyncapi.json">asyncapi.json</a></p>
    </div>
    <script src="{_VIEWER}/browser/standalone/index.js"
      integrity="{_SCRIPT_HASH}" crossorigin="anonymous"></script>
    <script>
      if (window.AsyncApiStandalone) {{
        AsyncApiStandalone.render(
          {{ schema: {{ url: "asyncapi.json" }}, config: {{ show: {{ errors: true }} }} }},
          document.getElementById("asyncapi"),
        );
      }} else {{
        document.getElementById("notice").firstChild.data =
          "The viewer could not be loaded from cdn.jsdelivr.net. The document itself: ";
      }}
    </script>
  </body>
</html>
"""


@router.get("/asyncapi", include_in_schema=False)
def asyncapi_page() -> HTMLResponse:
    return HTMLResponse(_PAGE)


@router.get("/asyncapi.json", include_in_schema=False)
def asyncapi_document(request: Request) -> dict[str, Any]:
    return build_asyncapi_document(request)
