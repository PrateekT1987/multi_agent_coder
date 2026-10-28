"""
Optional: index existing code into Qdrant for RAG.
For greenfield you can skip, but useful if you want best-practice examples.
Usage: python scripts/index_codebase.py ./workspace
"""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from app.core.config import settings
from app.core.llm import get_embed_llm


def chunk_text(text, size=1000, overlap=100):
    chunks = []
    for i in range(0, len(text), size - overlap):
        chunks.append(text[i : i + size])
    return chunks


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else settings.workspace_dir
    print(f"Indexing {root}")

    try:
        import uuid

        from qdrant_client import QdrantClient
        from qdrant_client.models import Distance, PointStruct, VectorParams

        client = QdrantClient(url=settings.qdrant_url)
        embed = get_embed_llm()

        # recreate collection
        if settings.qdrant_collection in [c.name for c in client.get_collections().collections]:
            client.delete_collection(settings.qdrant_collection)
        client.create_collection(
            collection_name=settings.qdrant_collection,
            vectors_config=VectorParams(size=768, distance=Distance.COSINE),  # nomic-embed-text is 768
        )

        points = []
        for file in root.rglob("*.py"):
            if "venv" in str(file) or "__pycache__" in str(file):
                continue
            try:
                text = file.read_text()[:10000]
                for chunk in chunk_text(text):
                    vec = embed.embed_query(chunk)
                    points.append(
                        PointStruct(
                            id=str(uuid.uuid4()), vector=vec, payload={"content": chunk, "file": str(file)}
                        )
                    )
            except Exception as e:
                print(f"Skip {file}: {e}")

        if points:
            client.upsert(collection_name=settings.qdrant_collection, points=points)
            print(f"Indexed {len(points)} chunks")
        else:
            print("No points")

    except Exception as e:
        print(f"Qdrant indexing failed (optional): {e}")
        print("Greenfield flow works without it.")


if __name__ == "__main__":
    main()
