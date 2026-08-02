-- Chunk-level searchable representation.
--
-- One row per chunk of a clinical_documents.body, embedded with the provided embedding
-- service. practice_id/patient_id/document_type are denormalised from the parent document
-- so the search query can enforce practice isolation and filter by type without a join.
CREATE TABLE clinical_document_chunks (
    id             text PRIMARY KEY,
    document_id    text NOT NULL REFERENCES clinical_documents (id) ON DELETE CASCADE,
    practice_id    text NOT NULL REFERENCES practices (id) ON DELETE CASCADE,
    patient_id     text NOT NULL REFERENCES patients (id) ON DELETE CASCADE,
    document_type  document_type NOT NULL,
    chunk_index    int NOT NULL,
    content        text NOT NULL,
    embedding      vector(384) NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT clinical_document_chunks_document_chunk_key UNIQUE (document_id, chunk_index)
);

CREATE INDEX clinical_document_chunks_practice_idx ON clinical_document_chunks (practice_id);
CREATE INDEX clinical_document_chunks_patient_idx ON clinical_document_chunks (patient_id);

-- Cosine distance matches the embedding service's L2-normalised vectors.
CREATE INDEX clinical_document_chunks_embedding_idx
    ON clinical_document_chunks USING hnsw (embedding vector_cosine_ops);

-- One row per source document, tracking what was last indexed so a re-run can skip
-- unchanged content and a single bad document can fail without touching the rest.
CREATE TABLE clinical_document_index_state (
    document_id   text PRIMARY KEY REFERENCES clinical_documents (id) ON DELETE CASCADE,
    content_hash  text NOT NULL,
    status        text NOT NULL CHECK (status IN ('indexed', 'failed')),
    chunk_count   int NOT NULL DEFAULT 0,
    error_reason  text,
    indexed_at    timestamptz NOT NULL DEFAULT now()
);
