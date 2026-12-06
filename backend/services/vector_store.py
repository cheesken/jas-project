import os
from typing import List, Optional

import chromadb
from chromadb.config import Settings

from parsers.base import Chunk


MIN_CANDIDATES = 100
REQUIRED_METADATA_KEYS = {"source_path", "file_type", "chunk_index", "last_modified"}


class VectorStore:
    def __init__(self, persist_path: Optional[str] = None) -> None:
        self.collection_name = "chunks"
        self.dimension = 384
        # Chroma sends anonymous usage telemetry by default; nothing may leave
        # the device (US-NF-01).
        settings = Settings(anonymized_telemetry=False)
        chroma_host = os.environ.get("CHROMA_HOST")
        if chroma_host:
            chroma_port = int(os.environ.get("CHROMA_PORT", "8000"))
            self._client = chromadb.HttpClient(host=chroma_host, port=chroma_port, settings=settings)
        else:
            self._persist_path = persist_path or os.environ["CHROMA_PATH"]
            self._client = chromadb.PersistentClient(path=self._persist_path, settings=settings)
        self._collection = self._client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def add(
        self,
        chunks: List[Chunk],
        vectors: List[List[float]],
        metadatas: List[dict],
    ) -> None:
        if not (len(chunks) == len(vectors) == len(metadatas)):
            raise ValueError(
                f"Length mismatch: chunks={len(chunks)}, vectors={len(vectors)}, metadatas={len(metadatas)}"
            )
        for i, vec in enumerate(vectors):
            if len(vec) != self.dimension:
                raise ValueError(
                    f"Vector at index {i} has dimension {len(vec)}, expected {self.dimension}"
                )
        for i, meta in enumerate(metadatas):
            missing = REQUIRED_METADATA_KEYS - set(meta.keys())
            if missing:
                raise ValueError(
                    f"Metadata at index {i} is missing required keys: {sorted(missing)}"
                )

        self._collection.add(
            ids=[c.id for c in chunks],
            embeddings=vectors,
            documents=[c.content for c in chunks],
            metadatas=metadatas,
        )

    def query(self, vector: List[float], k: int, where: Optional[dict] = None) -> List[dict]:
        # HNSW is approximate and searches only as widely as the number of results
        # asked for: with k=1 it returned a 0.36 match over the true best 0.50.
        # Asking for at least MIN_CANDIDATES makes it search wider; we keep the top k.
        kwargs = {"query_embeddings": [vector], "n_results": max(k, MIN_CANDIDATES)}
        if where:
            kwargs["where"] = where
        raw = self._collection.query(**kwargs)

        ids_batch = raw.get("ids") or []
        if not ids_batch or not ids_batch[0]:
            return []

        ids = ids_batch[0]
        docs = (raw.get("documents") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        dists = (raw.get("distances") or [[]])[0]

        results = [
            {"id": ids[i], "document": docs[i], "metadata": metas[i], "distance": dists[i]}
            for i in range(len(ids))
        ]
        results.sort(key=lambda r: r["distance"])
        return results[:k]

    def delete(self, source_path: str) -> None:
        self._collection.delete(where={"source_path": source_path})

    def count(self) -> int:
        return self._collection.count()
