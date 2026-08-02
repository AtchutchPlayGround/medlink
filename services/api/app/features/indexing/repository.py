import hashlib
from dataclasses import dataclass

import asyncpg

ALL_DOCUMENTS_SQL = """
SELECT id, practice_id, patient_id, document_type, body
FROM clinical_documents
ORDER BY id
"""

INDEX_STATE_SQL = "SELECT document_id, content_hash FROM clinical_document_index_state"

DELETE_CHUNKS_SQL = "DELETE FROM clinical_document_chunks WHERE document_id = $1"

INSERT_CHUNK_SQL = """
INSERT INTO clinical_document_chunks
    (id, document_id, practice_id, patient_id, document_type, chunk_index, content, embedding)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
"""

UPSERT_STATE_SQL = """
INSERT INTO clinical_document_index_state
    (document_id, content_hash, status, chunk_count, error_reason, indexed_at)
VALUES ($1, $2, $3, $4, $5, now())
ON CONFLICT (document_id) DO UPDATE SET
    content_hash = EXCLUDED.content_hash,
    status = EXCLUDED.status,
    chunk_count = EXCLUDED.chunk_count,
    error_reason = EXCLUDED.error_reason,
    indexed_at = now()
"""


@dataclass(frozen=True)
class SourceDocument:
    id: str
    practice_id: str
    patient_id: str
    document_type: str
    body: str


def content_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


async def fetch_all_documents(pool: asyncpg.Pool) -> list[SourceDocument]:
    records = await pool.fetch(ALL_DOCUMENTS_SQL)
    return [SourceDocument(**dict(record)) for record in records]


async def fetch_index_state(pool: asyncpg.Pool) -> dict[str, str]:
    records = await pool.fetch(INDEX_STATE_SQL)
    return {record["document_id"]: record["content_hash"] for record in records}


async def replace_chunks(
    pool: asyncpg.Pool,
    document: SourceDocument,
    digest: str,
    chunks: list[str],
    vectors: list[list[float]],
) -> None:
    async with pool.acquire() as connection, connection.transaction():
        await connection.execute(DELETE_CHUNKS_SQL, document.id)
        for index, (text, vector) in enumerate(zip(chunks, vectors, strict=True)):
            await connection.execute(
                INSERT_CHUNK_SQL,
                f"{document.id}:{index}",
                document.id,
                document.practice_id,
                document.patient_id,
                document.document_type,
                index,
                text,
                vector,
            )
        await connection.execute(
            UPSERT_STATE_SQL, document.id, digest, "indexed", len(chunks), None
        )


async def mark_failed(pool: asyncpg.Pool, document_id: str, digest: str, reason: str) -> None:
    async with pool.acquire() as connection, connection.transaction():
        await connection.execute(DELETE_CHUNKS_SQL, document_id)
        await connection.execute(UPSERT_STATE_SQL, document_id, digest, "failed", 0, reason)
