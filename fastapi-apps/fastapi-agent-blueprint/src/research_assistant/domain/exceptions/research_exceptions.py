from src._core.exceptions.base_exception import BaseCustomException


class ResearchWorkflowUnavailableException(BaseCustomException):
    """The packages the workflow runs on are not installed.

    The cause and the fix are for operators, so they go to the server log
    (``UnavailableResearchWorkflow``), not to the client.
    """

    def __init__(self) -> None:
        super().__init__(
            status_code=503,
            message="The research assistant is not available on this server.",
            error_code="RESEARCH_WORKFLOW_UNAVAILABLE",
        )
