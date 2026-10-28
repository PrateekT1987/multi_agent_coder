# Optional RAG for greenfield - mainly returns best practices

from app.core.config import settings

# For greenfield we don't need heavy codebase search, but keep interface for future
BEST_PRACTICES = """
Python Greenfield Best Practices:
- Use FastAPI with Pydantic v2
- src/ layout with pyproject.toml or requirements.txt
- pytest with fixtures
- Type hints everywhere
- Async where IO-bound
- Dockerfile multi-stage
- .env for config via pydantic-settings
"""


def retrieve_context(query: str, top_k: int = 5) -> tuple[str, list[str]]:
    """
    For greenfield, return best practices + optionally Qdrant results if indexed.
    This keeps 3B model from needing large context.
    """
    try:
        from qdrant_client import QdrantClient

        from app.core.llm import get_embed_llm

        client = QdrantClient(url=settings.qdrant_url, timeout=2)
        # Check if collection exists
        if settings.qdrant_collection in [c.name for c in client.get_collections().collections]:
            emb = get_embed_llm()
            q_vec = emb.embed_query(query)
            hits = client.search(collection_name=settings.qdrant_collection, query_vector=q_vec, limit=top_k)
            docs = [h.payload.get("content", "")[:1000] for h in hits]
            combined = BEST_PRACTICES + "\n\n" + "\n".join(docs)
            return combined, docs
    except Exception as e:
        print(f"RAG fallback: {e}")

    return BEST_PRACTICES, []
