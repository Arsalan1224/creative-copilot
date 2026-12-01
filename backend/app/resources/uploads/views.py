from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.chat.access import own_chat
from app.resources.uploads import services
from app.resources.uploads.limits import too_large
from app.resources.uploads.schemas import DocumentOut
from app.utils.db.postgres import get_session

router = APIRouter(
    prefix="/conversations/{conversation_id}/uploads",
    tags=["uploads"],
    dependencies=[Depends(own_chat)],
)
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload(
    conversation_id: UUID, file: UploadFile, session: Session, response: Response
) -> DocumentOut:
    """202: processing started. 200: this file was already processed or in progress."""
    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise too_large()
    document, started = await services.upload(session, conversation_id, file.filename or "", data)
    if not started:
        response.status_code = status.HTTP_200_OK
    return document


@router.get("")
async def list_documents(conversation_id: UUID, session: Session) -> list[DocumentOut]:
    await services.recover_stuck_documents()
    return await services.list_documents(session, conversation_id)


@router.get("/{document_id}")
async def get_document(conversation_id: UUID, document_id: UUID, session: Session) -> DocumentOut:
    await services.recover_stuck_documents()
    return await services.get_document(session, conversation_id, document_id)


@router.get("/{document_id}/file")
async def get_file(conversation_id: UUID, document_id: UUID, session: Session) -> Response:
    data, headers = await services.get_file(session, conversation_id, document_id)
    return Response(data, headers=headers)
