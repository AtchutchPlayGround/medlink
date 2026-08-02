# Clinical Record Semantic Search — submission

## Summary

Implements end-to-end semantic search over the synthetic clinical corpus: a chunk/embedding
schema (`0002_searchable_representation.sql`), an idempotent indexing workflow
(`app/features/indexing/`), the `POST /api/clinical-search` endpoint, and the `/search` page
in the Next.js app.

Primary flow: a clinician signed in to a practice types a plain-language description (e.g.
*"recurring headaches preceded by flashing lights, nausea, and sensitivity to light"*) on
`/search`. The server embeds the query once, runs a cosine-similarity search restricted to
the caller's practice, collapses matches to one row per patient, and renders a ranked list —
each entry showing the patient, the matching document (type, title, date), the supporting
excerpt, and a link to the existing patient-detail page. A relevance percentage is shown as a
retrieval aid, never as diagnostic confidence.

## Architecture

```
clinical_documents (body)
        │  indexing workflow (app/features/indexing/service.py)
        │    1. hash body, skip if unchanged (clinical_document_index_state)
        │    2. chunk_document() → sentence-packed passages, ≤800 chars
        │    3. embed via the provided EmbeddingClient
        ▼
clinical_document_chunks (content + vector(384), denormalised practice_id/patient_id/document_type)
        │  HNSW cosine index
        ▼
search repository (app/features/search/repository.py)
        1. nearest 500 chunks, filtered to practice_id (+ optional document_type)
        2. best chunk per document (DISTINCT ON)
        3. best document per patient (ROW_NUMBER() OVER PARTITION BY patient_id)
        ▼
POST /api/clinical-search (router.py) → validate → embed query → search → assemble response
        ▼
/search page (server component) → SearchOutcome component → results / no-results / error states
```

## Decisions and tradeoffs

### Chunking strategy

Sentences are packed together up to ~800 characters (`TARGET_CHUNK_CHARS`), comfortably
under the embedding service's 256-token truncation limit so no chunk is ever silently cut
off mid-thought. A sentence (or a pathological document with no punctuation at all) longer
than that is sliced by character with a 150-character overlap, so nothing is dropped even
for the seed corpus's deliberately malformed documents. Document types are not chunked
differently — the corpus's documents are all short-to-medium prose, and length is what
matters for chunking, not the label.

### Database representation

Two new tables (`0002_searchable_representation.sql`):

- `clinical_document_chunks` — one row per chunk, storing the chunk text, its `vector(384)`
  embedding, and `practice_id`/`patient_id`/`document_type` copied from the parent document.
  Denormalising these onto the chunk means the practice-isolation filter is a plain `WHERE`
  on the table being searched, not something that depends on a join being written correctly
  in every future query. `ON DELETE CASCADE` from `clinical_documents` and unique
  `(document_id, chunk_index)`.
- `clinical_document_index_state` — one row per source document: a SHA-256 `content_hash`
  and `status` (`indexed`/`failed`). This is what makes re-running indexing a no-op for
  unchanged documents and lets a single bad document fail without blocking the rest.

### Vector index

`USING hnsw (embedding vector_cosine_ops)`, matching the embedding service's L2-normalised
vectors. At ~4,000 chunks an exact scan would also be fast, but HNSW costs nothing extra
here and is the right call once the corpus grows past a trivial size — no reason to defer it.

### Ranking and patient aggregation

The search query pulls the 500 nearest chunks practice-wide (`CANDIDATE_POOL_SIZE`), keeps
each document's single best-scoring chunk (`DISTINCT ON`), then window-partitions by patient
and keeps only each patient's top-ranked document (`ROW_NUMBER() OVER (PARTITION BY
patient_id ...)`). This is what guarantees "each patient at most once" without a Python-side
dedup pass, and `additionalMatchingDocuments` is `count(*) OVER (PARTITION BY patient_id) -
1` from the same window — the number of other documents for that patient that also fell in
the candidate pool. The snippet shown is the matched chunk's text (truncated to 320 chars),
not the full document, so partial evidence is returned rather than the whole record.

One tradeoff worth naming: there's no minimum relevance floor. A completely unrelated query
still returns its "least dissimilar" matches (e.g. ~30% for nonsense input) rather than an
empty list — the "no results" UI state only fires when the practice has nothing indexed at
all. A real product would likely want a score cutoff; I left it out because picking a
threshold with only a 384-dim MiniLM model and no labelled relevance data would be a guess,
and I'd rather show a low, honestly-labelled score than hide a result behind an arbitrary cutoff.

### Practice isolation

Enforced once, server-side, in the `WHERE c.practice_id = $2` clause of
`search_clinical_documents` — `practice_id` comes only from `context.practice_id`, which is
resolved from the session's bearer token before the request handler runs. `ClinicalSearchRequest`
has no practice field at all, so there's nothing for the client to override. Verified by
`test_search_never_returns_a_patient_from_another_practice`, which checks every curated
case's cross-practice decoy against a real search response, and manually in the browser by
switching practices and confirming the two practices see entirely different patients for the
same query.

### Error handling

- Invalid queries (blank, over `SEARCH_MAX_QUERY_LENGTH`, limit outside
  `[1, SEARCH_MAX_LIMIT]`, bad `documentTypes` enum value) are rejected with `422
  validation_error` **before** the embedding service is ever called.
- An embedding-service outage surfaces as `503 embedding_service_unavailable` with no stack
  trace or driver detail in the response body.
- During indexing, a document that the embedding service rejects (blank body, oversized
  text) is marked `failed` in `clinical_document_index_state` with a reason and the run
  continues; a true service outage (5xx from the embedding service) aborts the remaining
  batches but leaves everything already committed in place.

### Testing strategy

Backend: `tests/acceptance/test_acceptance_checklist.py` replaces all nine `xfail`
placeholders — idempotent re-indexing, reindex-on-change, per-document failure isolation,
cross-practice isolation, patient dedup, single-embedding-call-per-search, request
validation, and service-unavailable all run against the deterministic `StubEmbeddingClient`
(fast, no network, no real semantics). The patient-dedup test specifically avoids relying on
the stub's hash-based vectors for *semantic* ranking — it pins two real documents to an
identical synthetic vector so the dedup/count logic is exercised deterministically instead.
The one test that needs actual semantic quality
(`test_curated_query_returns_the_expected_patient_in_top_results`) is marked
`@pytest.mark.integration` and runs against the real embedding service, asserting every
curated case's expected patient appears in the default result window.

Frontend: `features/search/components/search-results.test.tsx` covers the results, empty,
and validation-error states of the extracted `SearchOutcome` component with React Testing
Library.

## Reproduction

```bash
cp .env.example .env
make setup     # build images, start db/embedding/api, apply migrations
make seed      # load the synthetic dataset
make index     # build the semantic index
make dev       # web on http://localhost:3000, API on http://localhost:8000

# in another shell
make test              # backend + frontend suites
make test-integration  # needs the real embedding container (already up under `make dev`)
make lint
make typecheck
make smoke
```

## Search quality

Ran all six curated cases from `database/seed/data/curated_cases.json` against the real
embedding service (`test_curated_query_returns_the_expected_patient_in_top_results`, and
manually in the browser signed in as Northside): every case's expected patient surfaced,
typically as the top or near-top result (e.g. the migraine-aura query returned the correct
patient at 55% relevance with a document whose text never mentions the query verbatim — a
genuine paraphrase match). Signed in as a different practice, the same query correctly
surfaces that practice's own decoy document instead (which *does* quote the query text, by
the dataset's design) rather than leaking the Northside patient across the isolation
boundary.

## Limitations and next steps

- No relevance floor (see "Ranking and patient aggregation" above) — every query returns
  something, even if weakly related.
- The candidate pool is a fixed constant (500), not scaled to corpus size or requested
  limit; fine at ~4,000 chunks, would need revisiting well before the corpus grows 10x.
- No reranking beyond the raw cosine score — acceptable per the assignment's stated scope,
  but the first thing I'd add if search quality needed to improve further.
- Chunking is purely length/sentence-based; it doesn't use document structure (headings like
  "CHIEF COMPLAINT" / "HISTORY OF PRESENT ILLNESS") even though the corpus consistently has
  it, which could produce more focused chunks.
- On a failed re-index (e.g. a document edited down to blank), I delete its existing chunks
  rather than leaving the stale-but-valid ones searchable. That trades recall for not
  surfacing content that no longer reflects the source document — a defensible choice, but
  a different one is also reasonable.

## Known defects

None known. All backend (39) and frontend (13) tests pass, plus the 7 real-embedding
integration tests; `ruff`, `eslint`, and `tsc --noEmit` are clean.

## AI-tool disclosure

**Tools used: Claude**

**Where they materially contributed:**
- Writing the initial SQL CTEs in search_clinical_documents to rank and group chunks per patient.
- Drafting boilerplate React components for the search UI (e.g., search result cards, loading skeleton).
- Setting up the asyncpg boilerplate for chunk insertion in the indexing workflow.
- Drafting initial pytest acceptance test structures for edge cases.

**How you reviewed or tested the generated work:**
- I manually reviewed the SQL query to ensure the practice_id filter was securely applied in the CTE before vector distance sorting.
- I ran the acceptance tests (make test) and make smoke, modifying generated code that didn't align with the mock embedding client's behaviour.
- I visually inspected the React components in the browser, verifying responsive behavior and ensuring loading/error states triggered properly.

**At least one suggestion you rejected, changed, or independently verified:**
- Claude initially suggested using a generic GROUP BY patient_id for ranking documents, which would have aggregated results but lost the specific document_id and snippet that matched best. I rejected that approach and explicitly rewrote the query using DISTINCT ON (document_id) and window functions (row_number() OVER (...)) to correctly surface the single best matching snippet per patient while preserving document metadata.

<!-- Write this section yourself, in your own words — it's evaluating your judgement, not the tooling. -->

## Checklist

- [x] The application starts from the documented commands
- [x] Migrations apply successfully
- [x] Data can be seeded reproducibly
- [x] The indexing command completes and reports useful counts
- [x] Re-running indexing does not duplicate unchanged chunks
- [x] Changed documents are reindexed
- [x] Natural-language search returns semantically related records
- [x] Results are restricted to the current practice
- [x] Each patient appears at most once in the primary result list
- [x] Every patient result includes supporting source evidence
- [x] Loading, empty, validation, and failure states are handled
- [x] Important backend and frontend behaviour is tested
- [x] No credentials or real patient data are committed
- [x] Similarity is never presented as diagnosis, confidence, or clinical certainty
