from dataclasses import dataclass
from datetime import date

import asyncpg

# Nearest chunks considered before collapsing to one result per patient. Comfortably
# larger than SEARCH_MAX_LIMIT so a patient's best document isn't crowded out by other
# documents from other patients sitting between it and the query in vector space.
CANDIDATE_POOL_SIZE = 500
SNIPPET_MAX_CHARS = 320

SEARCH_SQL = """
WITH candidates AS (
    SELECT
        c.patient_id,
        p.first_name,
        p.last_name,
        c.document_id,
        c.document_type,
        d.title AS document_title,
        d.document_date,
        c.content,
        1 - (c.embedding <=> $1::vector) AS relevance_score
    FROM clinical_document_chunks c
    JOIN clinical_documents d ON d.id = c.document_id
    JOIN patients p ON p.id = c.patient_id
    WHERE c.practice_id = $2
      AND ($3::document_type[] IS NULL OR c.document_type = ANY ($3::document_type[]))
    ORDER BY c.embedding <=> $1::vector
    LIMIT $4
),
best_per_document AS (
    SELECT DISTINCT ON (document_id)
        patient_id, first_name, last_name, document_id, document_type,
        document_title, document_date, content, relevance_score
    FROM candidates
    ORDER BY document_id, relevance_score DESC
),
ranked AS (
    SELECT
        *,
        row_number() OVER (PARTITION BY patient_id ORDER BY relevance_score DESC) AS patient_rank,
        count(*) OVER (PARTITION BY patient_id) AS matching_document_count
    FROM best_per_document
)
SELECT
    patient_id, first_name, last_name, document_id, document_type,
    document_title, document_date, content, relevance_score, matching_document_count
FROM ranked
WHERE patient_rank = 1
ORDER BY relevance_score DESC
LIMIT $5
"""


@dataclass(frozen=True)
class SearchRow:
    patient_id: str
    patient_display_name: str
    document_id: str
    document_type: str
    document_title: str
    document_date: date
    snippet: str
    relevance_score: float
    matching_document_count: int


def _snippet(content: str) -> str:
    if len(content) <= SNIPPET_MAX_CHARS:
        return content
    return content[:SNIPPET_MAX_CHARS].rstrip() + "…"


async def search_clinical_documents(
    pool: asyncpg.Pool,
    query_vector: list[float],
    practice_id: str,
    document_types: list[str] | None,
    limit: int,
) -> list[SearchRow]:
    records = await pool.fetch(
        SEARCH_SQL, query_vector, practice_id, document_types, CANDIDATE_POOL_SIZE, limit
    )
    return [
        SearchRow(
            patient_id=record["patient_id"],
            patient_display_name=f"{record['first_name']} {record['last_name']}",
            document_id=record["document_id"],
            document_type=record["document_type"],
            document_title=record["document_title"],
            document_date=record["document_date"],
            snippet=_snippet(record["content"]),
            relevance_score=max(0.0, min(1.0, float(record["relevance_score"]))),
            matching_document_count=record["matching_document_count"],
        )
        for record in records
    ]
