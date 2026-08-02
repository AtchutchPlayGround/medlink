import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.features.indexing.service import run_indexing
from app.main import create_app
from tests.conftest import SingleConnectionPool
from tests.stubs import StubEmbeddingClient, UnavailableEmbeddingClient

MAX_BATCH_SIZE = 64


async def test_reindexing_unchanged_documents_creates_no_duplicates(
    connection: asyncpg.Connection, embedding_client: StubEmbeddingClient
) -> None:
    pool = SingleConnectionPool(connection)

    await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)
    first_count = await connection.fetchval("SELECT count(*) FROM clinical_document_chunks")

    await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)
    second_count = await connection.fetchval("SELECT count(*) FROM clinical_document_chunks")

    assert first_count > 0
    assert second_count == first_count


async def test_changed_document_is_reindexed(
    connection: asyncpg.Connection, embedding_client: StubEmbeddingClient
) -> None:
    pool = SingleConnectionPool(connection)
    document_id = await connection.fetchval(
        "SELECT id FROM clinical_documents "
        "WHERE practice_id = 'practice-northside' ORDER BY id LIMIT 1"
    )

    await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)
    before = await connection.fetch(
        "SELECT content FROM clinical_document_chunks WHERE document_id = $1 ORDER BY chunk_index",
        document_id,
    )

    await connection.execute(
        "UPDATE clinical_documents SET body = $2 WHERE id = $1",
        document_id,
        "An entirely different clinical narrative describing something unrelated.",
    )
    await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)
    after = await connection.fetch(
        "SELECT content FROM clinical_document_chunks WHERE document_id = $1 ORDER BY chunk_index",
        document_id,
    )

    assert [r["content"] for r in before] != [r["content"] for r in after]


async def test_unindexable_document_does_not_abort_the_run(
    connection: asyncpg.Connection, embedding_client: StubEmbeddingClient
) -> None:
    document_id = await connection.fetchval(
        "SELECT id FROM clinical_documents "
        "WHERE practice_id = 'practice-northside' ORDER BY id LIMIT 1"
    )
    await connection.execute(
        "UPDATE clinical_documents SET body = '   ' WHERE id = $1", document_id
    )

    pool = SingleConnectionPool(connection)
    summary = await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)

    assert document_id in summary.failed
    assert summary.indexed > 0
    remaining = await connection.fetchval(
        "SELECT count(*) FROM clinical_document_chunks WHERE document_id = $1", document_id
    )
    assert remaining == 0


async def test_search_never_returns_a_patient_from_another_practice(
    api: AsyncClient,
    connection: asyncpg.Connection,
    curated_cases: dict,
    embedding_client: StubEmbeddingClient,
    northside_headers: dict[str, str],
) -> None:
    pool = SingleConnectionPool(connection)
    await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)

    for case in curated_cases["cases"]:
        response = await api.post(
            "/api/clinical-search", json={"query": case["query"]}, headers=northside_headers
        )
        assert response.status_code == 200
        patient_ids = {result["patient"]["id"] for result in response.json()["results"]}
        assert case["crossPracticeDecoyPatientId"] not in patient_ids


async def test_patient_with_multiple_matching_documents_appears_once(
    api: AsyncClient,
    connection: asyncpg.Connection,
    embedding_client: StubEmbeddingClient,
    northside_headers: dict[str, str],
) -> None:
    # The stub embedding is a content hash, not a semantic model, so we cannot rely on a
    # paraphrased query ranking a curated case's own documents highest (that behaviour is
    # covered by the real-model integration test below). Instead we pin two of one
    # patient's real documents to an identical vector so the dedup and count logic is
    # exercised deterministically, independent of embedding quality.
    pool = SingleConnectionPool(connection)
    await run_indexing(pool, embedding_client, MAX_BATCH_SIZE)

    patient_id = await connection.fetchval(
        """
        SELECT patient_id FROM clinical_documents
        WHERE practice_id = 'practice-northside'
        GROUP BY patient_id
        HAVING count(*) >= 2
        ORDER BY patient_id
        LIMIT 1
        """
    )
    document_rows = await connection.fetch(
        "SELECT id, document_type FROM clinical_documents "
        "WHERE patient_id = $1 ORDER BY id LIMIT 2",
        patient_id,
    )

    probe_text = "synthetic-dedup-probe for acceptance testing"
    probe_vector = (await embedding_client.embed([probe_text])).vectors[0]
    for row in document_rows:
        await connection.execute(
            """
            INSERT INTO clinical_document_chunks
                (id, document_id, practice_id, patient_id, document_type,
                 chunk_index, content, embedding)
            VALUES ($1, $2, 'practice-northside', $3, $4, 99, $5, $6)
            """,
            f"{row['id']}:probe",
            row["id"],
            patient_id,
            row["document_type"],
            probe_text,
            probe_vector,
        )

    response = await api.post(
        "/api/clinical-search", json={"query": probe_text}, headers=northside_headers
    )
    assert response.status_code == 200
    body = response.json()

    patient_ids = [result["patient"]["id"] for result in body["results"]]
    assert len(patient_ids) == len(set(patient_ids))

    match = next(result for result in body["results"] if result["patient"]["id"] == patient_id)
    assert match["additionalMatchingDocuments"] == 1
    assert match["bestMatch"]["relevanceScore"] > 0.99


async def test_search_performs_exactly_one_embedding_call(
    api: AsyncClient, embedding_client: StubEmbeddingClient
) -> None:
    response = await api.post("/api/clinical-search", json={"query": "chest pain"})

    assert response.status_code == 200
    assert embedding_client.call_count == 1


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"query": ""}, id="empty"),
        pytest.param({"query": "   \t "}, id="whitespace-only"),
        pytest.param({"query": "x" * 5000}, id="over-max-length"),
        pytest.param({"query": "chest pain", "documentTypes": ["not_a_type"]}, id="bad-type"),
        pytest.param({"query": "chest pain", "limit": 10_000}, id="limit-too-large"),
    ],
)
async def test_invalid_requests_are_rejected_without_embedding(
    api: AsyncClient, embedding_client: StubEmbeddingClient, payload: dict
) -> None:
    response = await api.post("/api/clinical-search", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert embedding_client.call_count == 0


async def test_search_reports_service_unavailable_when_embedding_is_down(
    connection: asyncpg.Connection, settings: Settings
) -> None:
    app = create_app()
    app.state.settings = settings
    app.state.pool = SingleConnectionPool(connection)
    app.state.embedding_client = UnavailableEmbeddingClient()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/api/clinical-search", json={"query": "chest pain"})

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "embedding_service_unavailable"
    assert "Traceback" not in response.text


@pytest.mark.integration
async def test_curated_query_returns_the_expected_patient_in_top_results(
    connection: asyncpg.Connection, curated_cases: dict, real_embedding_client, settings: Settings
) -> None:
    pool = SingleConnectionPool(connection)
    await run_indexing(pool, real_embedding_client, settings.embedding_max_batch_size)

    app = create_app()
    app.state.settings = settings
    app.state.pool = pool
    app.state.embedding_client = real_embedding_client

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        for case in curated_cases["cases"]:
            response = await client.post(
                "/api/clinical-search",
                json={"query": case["query"]},
                headers={"Authorization": "Bearer demo_user-northside-01"},
            )
            assert response.status_code == 200
            patient_ids = {result["patient"]["id"] for result in response.json()["results"]}
            assert case["expectedPatientId"] in patient_ids, case["id"]
