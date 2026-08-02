import logging
from time import perf_counter

from fastapi import APIRouter

from app.clients.embedding import EmbeddingInputRejected
from app.context import CurrentContext, EmbeddingClientDep, PoolDep, SettingsDep
from app.errors import ErrorResponse, ValidationError
from app.features.search.repository import search_clinical_documents
from app.features.search.schemas import (
    BestMatch,
    ClinicalSearchRequest,
    ClinicalSearchResponse,
    PatientSummary,
    SearchMeta,
    SearchResult,
)

logger = logging.getLogger("api.search")

router = APIRouter(prefix="/api", tags=["search"])


@router.post(
    "/clinical-search",
    response_model=ClinicalSearchResponse,
    responses={
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def clinical_search(
    payload: ClinicalSearchRequest,
    pool: PoolDep,
    context: CurrentContext,
    settings: SettingsDep,
    embedding_client: EmbeddingClientDep,
) -> ClinicalSearchResponse:
    query = payload.query.strip()
    if not query:
        raise ValidationError("query must not be blank")
    if len(query) > settings.search_max_query_length:
        raise ValidationError(
            f"query must be at most {settings.search_max_query_length} characters"
        )

    limit = payload.limit if payload.limit is not None else settings.search_default_limit
    if not 1 <= limit <= settings.search_max_limit:
        raise ValidationError(f"limit must be between 1 and {settings.search_max_limit}")

    started = perf_counter()
    try:
        embedded = await embedding_client.embed([query])
    except EmbeddingInputRejected as exc:
        raise ValidationError(str(exc)) from exc

    document_types = (
        [document_type.value for document_type in payload.document_types]
        if payload.document_types
        else None
    )
    rows = await search_clinical_documents(
        pool,
        query_vector=embedded.vectors[0],
        practice_id=context.practice_id,
        document_types=document_types,
        limit=limit,
    )
    took_ms = int((perf_counter() - started) * 1000)

    results = [
        SearchResult(
            patient=PatientSummary(id=row.patient_id, display_name=row.patient_display_name),
            best_match=BestMatch(
                document_id=row.document_id,
                document_type=row.document_type,
                document_title=row.document_title,
                document_date=row.document_date,
                snippet=row.snippet,
                relevance_score=row.relevance_score,
            ),
            additional_matching_documents=row.matching_document_count - 1,
        )
        for row in rows
    ]

    logger.info(
        "clinical_search practice_id=%s result_count=%d took_ms=%d",
        context.practice_id,
        len(results),
        took_ms,
    )

    return ClinicalSearchResponse(
        query=payload.query,
        results=results,
        meta=SearchMeta(result_count=len(results), took_ms=took_ms),
    )
