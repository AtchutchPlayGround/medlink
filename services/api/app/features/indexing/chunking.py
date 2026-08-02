import re

# 256-token truncation at the embedding service is roughly 1000-1200 characters for
# clinical prose; staying well under that keeps every chunk fully seen by the model.
TARGET_CHUNK_CHARS = 800
OVERLAP_CHARS = 150

_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


def chunk_document(body: str) -> list[str]:
    """Split a document body into embeddable, evidence-sized passages.

    Packs whole sentences up to TARGET_CHUNK_CHARS. A sentence longer than that (or text
    with no sentence boundaries at all) is sliced by character with overlap so no content
    is dropped and no single embedding call ever sees more than one target-sized chunk.
    """
    text = " ".join(body.split())
    if not text:
        return []
    if len(text) <= TARGET_CHUNK_CHARS:
        return [text]

    sentences = [sentence for sentence in _SENTENCE_BOUNDARY.split(text) if sentence]
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= TARGET_CHUNK_CHARS:
            current = candidate
            continue

        if current:
            chunks.append(current)
        current = sentence
        while len(current) > TARGET_CHUNK_CHARS:
            chunks.append(current[:TARGET_CHUNK_CHARS])
            current = current[TARGET_CHUNK_CHARS - OVERLAP_CHARS :]

    if current:
        chunks.append(current)

    return chunks
