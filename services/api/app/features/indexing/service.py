import logging
from dataclasses import dataclass, field

import asyncpg

from app.clients.embedding import EmbeddingInputRejected, SupportsEmbedding
from app.errors import EmbeddingServiceError
from app.features.indexing.chunking import chunk_document
from app.features.indexing.repository import (
    SourceDocument,
    content_hash,
    fetch_all_documents,
    fetch_index_state,
    mark_failed,
    replace_chunks,
)

logger = logging.getLogger("api.indexing")

_PendingDocument = tuple[SourceDocument, str, list[str]]


@dataclass
class IndexingSummary:
    considered: int = 0
    unchanged: int = 0
    indexed: int = 0
    chunks_written: int = 0
    failed: list[str] = field(default_factory=list)
    aborted_reason: str | None = None


async def run_indexing(
    pool: asyncpg.Pool, embedding_client: SupportsEmbedding, max_batch_size: int
) -> IndexingSummary:
    summary = IndexingSummary()
    documents = await fetch_all_documents(pool)
    existing_hashes = await fetch_index_state(pool)
    summary.considered = len(documents)

    pending: list[_PendingDocument] = []
    for document in documents:
        digest = content_hash(document.body)
        if existing_hashes.get(document.id) == digest:
            summary.unchanged += 1
            continue

        chunks = chunk_document(document.body)
        if not chunks:
            await mark_failed(pool, document.id, digest, "document body is empty")
            summary.failed.append(document.id)
            logger.warning("document unindexable document_id=%s reason=empty_body", document.id)
            continue

        pending.append((document, digest, chunks))

    for batch in _group_into_batches(pending, max_batch_size):
        try:
            await _index_batch(pool, embedding_client, batch, summary)
        except EmbeddingServiceError:
            summary.aborted_reason = "embedding service unavailable"
            logger.error("indexing aborted: embedding service unavailable")
            break

    return summary


def _group_into_batches(
    pending: list[_PendingDocument], max_batch_size: int
) -> list[list[_PendingDocument]]:
    batches: list[list[_PendingDocument]] = []
    current: list[_PendingDocument] = []
    current_size = 0

    for item in pending:
        chunk_count = len(item[2])
        if current and current_size + chunk_count > max_batch_size:
            batches.append(current)
            current = []
            current_size = 0
        current.append(item)
        current_size += chunk_count

    if current:
        batches.append(current)
    return batches


async def _index_batch(
    pool: asyncpg.Pool,
    embedding_client: SupportsEmbedding,
    batch: list[_PendingDocument],
    summary: IndexingSummary,
) -> None:
    texts = [chunk for _, _, chunks in batch for chunk in chunks]

    try:
        result = await embedding_client.embed(texts)
    except EmbeddingInputRejected:
        # One document in this batch is unindexable. Re-embed one document at a time so
        # the rest of the batch is not held hostage by it.
        for document, digest, chunks in batch:
            await _index_one(pool, embedding_client, document, digest, chunks, summary)
        return

    offset = 0
    for document, digest, chunks in batch:
        vectors = result.vectors[offset : offset + len(chunks)]
        offset += len(chunks)
        await replace_chunks(pool, document, digest, chunks, vectors)
        summary.indexed += 1
        summary.chunks_written += len(chunks)


async def _index_one(
    pool: asyncpg.Pool,
    embedding_client: SupportsEmbedding,
    document: SourceDocument,
    digest: str,
    chunks: list[str],
    summary: IndexingSummary,
) -> None:
    try:
        result = await embedding_client.embed(chunks)
    except EmbeddingInputRejected as exc:
        await mark_failed(pool, document.id, digest, str(exc))
        summary.failed.append(document.id)
        logger.warning("document unindexable document_id=%s reason=rejected", document.id)
        return

    await replace_chunks(pool, document, digest, chunks, result.vectors)
    summary.indexed += 1
    summary.chunks_written += len(chunks)
