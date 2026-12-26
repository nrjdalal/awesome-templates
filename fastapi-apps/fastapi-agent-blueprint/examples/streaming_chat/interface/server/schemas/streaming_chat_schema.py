"""Every message of both endpoints. ``type`` tells them apart.

The AsyncAPI document is built from the unions at the end of this file.
"""

from typing import Literal

from pydantic import Field

from src._core.application.dtos.base_request import BaseRequest
from src._core.application.dtos.base_response import BaseResponse


class AuthMessage(BaseRequest):
    type: Literal["auth"]
    access_token: str


class QuestionMessage(BaseRequest):
    type: Literal["question"]
    text: str = Field(min_length=1, max_length=2000)


class AnswerRequest(BaseRequest):
    """The body of the SSE request. It has no ``type``: there is only one."""

    text: str = Field(min_length=1, max_length=2000)


class ReadyMessage(BaseResponse):
    type: Literal["ready"] = "ready"


class AnswerDeltaMessage(BaseResponse):
    type: Literal["answer_delta"] = "answer_delta"
    text: str


class AnswerDoneMessage(BaseResponse):
    type: Literal["answer_done"] = "answer_done"


class AnswerFailedMessage(BaseResponse):
    """The last SSE event of an answer that broke off. The status is 200 all the same."""

    type: Literal["answer_failed"] = "answer_failed"
    code: Literal["ANSWER_TIMEOUT", "INTERNAL_ERROR"]


class ErrorMessage(BaseResponse):
    """A mistake the client can correct. The connection stays open."""

    type: Literal["error"] = "error"
    code: Literal["INVALID_MESSAGE"]


ClientMessage = AuthMessage | QuestionMessage
ServerMessage = ReadyMessage | AnswerDeltaMessage | AnswerDoneMessage | ErrorMessage
AnswerEvent = AnswerDeltaMessage | AnswerDoneMessage | AnswerFailedMessage
