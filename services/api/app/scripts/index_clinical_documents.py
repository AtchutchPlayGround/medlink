import asyncio
import sys

from app.clients.embedding import EmbeddingClient
from app.config import get_settings
from app.db.pool import open_pool
from app.features.indexing.service import run_indexing
from app.observability import configure_logging


async def run() -> int:
    settings = get_settings()
    configure_logging(settings.api_log_level)

    embedding_client = EmbeddingClient(
        base_url=settings.embedding_service_url,
        timeout_seconds=settings.embedding_request_timeout_seconds,
        max_batch_size=settings.embedding_max_batch_size,
    )
    try:
        async with open_pool(settings.database_url, min_size=1, max_size=5) as pool:
            summary = await run_indexing(pool, embedding_client, settings.embedding_max_batch_size)
    finally:
        await embedding_client.aclose()

    print(f"{'considered':<12} {summary.considered:>6}")
    print(f"{'unchanged':<12} {summary.unchanged:>6}")
    print(f"{'indexed':<12} {summary.indexed:>6}")
    print(f"{'chunks':<12} {summary.chunks_written:>6}")
    print(f"{'failed':<12} {len(summary.failed):>6}")
    for document_id in summary.failed:
        print(f"  failed  {document_id}")

    if summary.aborted_reason:
        print(f"\nindexing aborted: {summary.aborted_reason}", file=sys.stderr)
        return 1

    print("\nindexing: " + ("ok" if not summary.failed else "completed with failures"))
    return 0


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
