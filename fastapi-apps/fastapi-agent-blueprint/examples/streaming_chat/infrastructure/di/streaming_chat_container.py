from dependency_injector import containers, providers

from src._core.config import settings

from ...domain.services.streaming_chat_service import StreamingChatService
from ...domain.value_objects.answer_limits import AnswerLimits
from ...domain.value_objects.connection_limits import ConnectionLimits


class StreamingChatContainer(containers.DeclarativeContainer):
    core_container = providers.DependenciesContainer()
    # The live container of the auth domain (see ``register_domain_containers``).
    auth_container = providers.DependenciesContainer()

    auth_use_case = auth_container.auth_use_case
    allowed_origins = providers.Object(settings.allow_origins)
    connection_limits = providers.Singleton(ConnectionLimits)
    answer_limits = providers.Singleton(AnswerLimits)

    streaming_chat_service = providers.Factory(
        StreamingChatService,
        piece_delay_seconds=0.05,
    )
