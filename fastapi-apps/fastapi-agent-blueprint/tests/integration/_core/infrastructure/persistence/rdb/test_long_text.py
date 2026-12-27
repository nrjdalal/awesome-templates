"""Long texts are stored whole on every engine.

On MySQL a ``TEXT`` column ends at 64 KB. ``test_db`` creates the tables from the
models, so this also needs ``create_all`` to work there.
"""

import pytest

from src._core.infrastructure.persistence.rdb.database import Database
from src._core.infrastructure.prompt.models.prompt_model import PromptVersionModel
from src.docs.infrastructure.database.models.document_model import DocumentModel

# The longest document the API accepts, in a letter of three bytes.
CONTENT = "\u20ac" * 1_000_000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "row",
    [
        lambda: DocumentModel(title="long", content=CONTENT, chunk_count=0),
        lambda: PromptVersionModel(
            name="long", version=1, content=CONTENT, created_by="test"
        ),
    ],
    ids=["document", "prompt"],
)
async def test_a_long_text_is_stored_whole(test_db: Database, row):
    async with test_db.session() as session:
        stored = row()
        session.add(stored)
        await session.flush()
        await session.refresh(stored)
        assert stored.content == CONTENT
        await session.rollback()
