"""Índice vectorial (ChromaDB) y recuperación."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import logging
from dataclasses import dataclass
from functools import lru_cache

import chromadb

from ccf.config import settings
from ccf.logging_setup import log_event, setup_logging
from ccf.metrics import RAG_QUERIES
from ccf.rag.embeddings import get_embedder
from ccf.rag.loader import load_documents

log = logging.getLogger(__name__)


@dataclass
class Hit:
    text: str
    citation: str
    section: str
    distance: float


def _client():
    settings.chroma_dir.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(settings.chroma_dir))


def build_index() -> int:
    embedder = get_embedder()
    chunks = load_documents()
    if not chunks:
        raise SystemExit(f"No hay documentos en {settings.docs_dir}")
    client = _client()
    with contextlib.suppress(Exception):  # la colección aún no existía
        client.delete_collection(settings.chroma_collection)
    # Se guarda qué modelo generó los vectores: consultar con otro modelo daría basura.
    col = client.create_collection(
        settings.chroma_collection, embedding_function=None,
        metadata={"hnsw:space": "cosine", "embedder": embedder.name},
    )
    texts = [c.text for c in chunks]
    vectors = embedder.embed(texts)
    col.add(
        ids=[hashlib.sha1(f"{c.source}|{i}|{c.section}".encode()).hexdigest()[:20] for i, c in enumerate(chunks)],
        documents=texts,
        embeddings=vectors,
        metadatas=[{"source": c.source, "title": c.title, "section": c.section, "page": c.page or 0,
                    "citation": c.citation} for c in chunks],
    )
    get_retriever.cache_clear()
    log_event(log, "índice creado", chunks=len(chunks), embedder=embedder.name)
    return len(chunks)


class Retriever:
    def __init__(self) -> None:
        self.col = _client().get_collection(settings.chroma_collection, embedding_function=None)
        indexed_with = (self.col.metadata or {}).get("embedder")
        self.embedder = get_embedder()
        if indexed_with and indexed_with != self.embedder.name:
            raise RuntimeError(f"El índice se creó con {indexed_with} y ahora se usa {self.embedder.name}. "
                               "Vuelve a indexar: python -m ccf.rag.index")

    def search(self, query: str, k: int | None = None, max_distance: float | None = None) -> list[Hit]:
        k = k or settings.rag_top_k
        max_distance = settings.rag_max_distance if max_distance is None else max_distance
        vector = self.embedder.embed([query])
        try:
            res = self.col.query(query_embeddings=vector, n_results=k)
        except Exception:
            # Si otro proceso (el servicio setup) ha vuelto a indexar, la colección que teníamos ya no
            # existe: se abre la nueva y se reintenta una vez, sin reiniciar la API.
            self.col = _client().get_collection(settings.chroma_collection, embedding_function=None)
            res = self.col.query(query_embeddings=vector, n_results=k)
        hits = [
            Hit(doc, meta["citation"], meta["section"], float(dist))
            for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0], strict=False)
            if dist <= max_distance  # fragmentos demasiado lejanos no se usan: mejor "no lo sé" que citar algo irrelevante
        ]
        RAG_QUERIES.labels("found" if hits else "empty").inc()
        return hits


@lru_cache
def get_retriever() -> Retriever:
    return Retriever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--search", help="Solo recuperación: muestra los fragmentos y su distancia")
    args = parser.parse_args()
    setup_logging(settings.log_level)
    if args.search:
        for i, h in enumerate(get_retriever().search(args.search, max_distance=2.0), 1):
            print(f"{i}. dist={h.distance:.3f} · {h.citation}\n   {h.text[:200].replace(chr(10), ' ')}...\n")
        return
    n = build_index()
    print(f"Indexados {n} fragmentos en {settings.chroma_dir} (colección '{settings.chroma_collection}')")


if __name__ == "__main__":
    main()
