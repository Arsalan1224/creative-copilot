from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.uploads import services
from app.resources.uploads.limits import too_large
from app.resources.uploads.schemas import DocumentOut
from app.utils.db.postgres import get_session

router = APIRouter(prefix="/uploads", tags=["uploads"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload(file: UploadFile, session: Session, response: Response) -> DocumentOut:
    """202: processing started. 200: this file was already uploaded."""
    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise too_large()
    document, started = await services.upload(session, file.filename or "", data)
    if not started:
        response.status_code = status.HTTP_200_OK
    return DocumentOut.model_validate(document)


@router.get("")
async def list_documents(session: Session) -> list[DocumentOut]:
    await services.recover_stuck_documents()
    return [DocumentOut.model_validate(d) for d in await services.list_documents(session)]


@router.get("/{document_id}")
async def get_document(document_id: UUID, session: Session) -> DocumentOut:
    await services.recover_stuck_documents()
    return DocumentOut.model_validate(await services.get_document(session, document_id))
