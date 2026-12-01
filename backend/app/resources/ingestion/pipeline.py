"""Processes one document: read, cut into chunks, embed, save."""

import logging
import time
from uuid import UUID

from sqlalchemy.exc import InterfaceError, OperationalError

from app.resources.ingestion import jobs
from app.resources.ingestion.chunker import chunk_lines
from app.resources.ingestion.embedder import embed_texts
from app.resources.ingestion.errors import (
    IngestionError,
    TimeLimitReached,
    TransientIngestionError,
)
from app.resources.ingestion.extractor import extract

logger = logging.getLogger(__name__)
# The worker stops a task after 300 s; this leaves time to record the reason.
TIME_LIMIT_S = 220
# Roughly 200 pages. Keeps a job within the time limit and the free embedding quota.
MAX_CHUNKS = 250


def process_document(document_id: UUID) -> None:
    """Ends with the document ready or failed, or raises TransientIngestionError to try again."""
    with jobs.claim(document_id) as document:
        if document is None:
            return
        try:
            _process(document)
        except IngestionError as error:
            logger.warning("Document %s failed: %s", document_id, error)
            jobs.fail(document_id, str(error))
        except (TransientIngestionError, OperationalError, InterfaceError) as error:
            _try_again(document, error)
        except TimeLimitReached:
            jobs.fail(document_id, "Processing this file took too long.")
        except Exception:
            # Not a retry case: the same file would hit the same bug.
            logger.exception("Document %s failed unexpectedly", document_id)
            jobs.fail(document_id, "Something went wrong while processing this file.")


def _process(document: jobs.ClaimedDocument) -> None:
    deadline = time.monotonic() + TIME_LIMIT_S
    extraction = extract(document.data, document.media_type)
    chunks = chunk_lines(extraction.lines)
    if len(chunks) > MAX_CHUNKS:
        raise IngestionError(
            "This document is too long to process. Split it into smaller files and upload those."
        )
    vectors = embed_texts(
        [chunk.text_to_embed for chunk in chunks],
        deadline,
        lambda done: jobs.set_stage(document.id, f"embedding {done}/{len(chunks)}"),
    )
    jobs.set_stage(document.id, "saving")
    jobs.finish(
        document.id,
        chunks,
        vectors,
        page_count=extraction.page_count,
        warning=extraction.warning,
    )
    logger.info("Document %s is ready with %s chunks", document.id, len(chunks))


def _try_again(document: jobs.ClaimedDocument, error: Exception) -> None:
    is_ours = isinstance(error, TransientIngestionError)
    message = str(error) if is_ours else "The database could not be reached. Please try again."
    if document.attempts >= jobs.MAX_ATTEMPTS:
        jobs.fail(document.id, message)
        return
    jobs.requeue(document.id)
    raise TransientIngestionError(message) from error
