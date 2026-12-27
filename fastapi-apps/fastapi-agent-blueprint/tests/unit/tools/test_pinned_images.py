"""Every external image a Dockerfile builds from has a version and a digest (#523)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_DOCKERFILES = ("_docker/docker.Dockerfile", "deploy/aws-lambda/Dockerfile")
_PINNED = re.compile(r"\S+:[\w][\w.-]*@sha256:[0-9a-f]{64}")
# Built from this repository, and passed in by whoever builds the Lambda image.
_OWN_IMAGE = "${APP_IMAGE}"


def _external_images(text: str) -> list[str]:
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    text = "\n".join(lines)
    stages = re.findall(r"^FROM\s.*\sAS\s+(\S+)", text, re.M | re.I)
    images = re.findall(r"^FROM\s+(?:--platform=\S+\s+)?(\S+)", text, re.M | re.I)
    # ``COPY --from=``, wherever the flag stands, and ``RUN --mount=...,from=``.
    images += re.findall(r"\bfrom=([^\s,]+)", text)
    return [image for image in images if image not in (*stages, _OWN_IMAGE)]


def _is_pinned(image: str) -> bool:
    return bool(_PINNED.fullmatch(image)) and ":latest@" not in image


@pytest.mark.parametrize("dockerfile", _DOCKERFILES)
def test_external_images_are_pinned(dockerfile: str) -> None:
    images = _external_images((_ROOT / dockerfile).read_text())

    assert images
    assert [image for image in images if not _is_pinned(image)] == []


@pytest.mark.parametrize(
    "line",
    [
        "FROM example.org/uv:latest",
        "FROM --platform=linux/amd64 example.org/uv:latest AS other",
        "COPY --from=example.org/uv:latest /uv /bin/",
        "COPY --chmod=755 --from=example.org/uv:latest /uv /bin/",
        "RUN --mount=from=example.org/uv:latest,source=/uv,target=/uv /uv sync",
        "RUN --mount=type=bind,from=example.org/uv:latest,target=/uv /uv sync",
    ],
)
def test_an_unpinned_image_is_found_in_every_spelling(line: str) -> None:
    (image,) = _external_images(line)

    assert not _is_pinned(image)


def test_a_stage_of_the_same_file_is_not_an_external_image() -> None:
    pinned = f"example.org/uv:1.0@sha256:{'0' * 64}"
    text = f"""
# COPY --from=example.org/uv:latest in a comment
FROM --platform=linux/amd64 {pinned} AS uv
COPY --chmod=755 --from=uv /uv /bin/
RUN --mount=from=uv,source=/uv,target=/uv /uv sync
"""

    assert _external_images(text) == [pinned]
    assert _is_pinned(pinned)
