"""Modelos de embeddings intercambiables (EMBED_BACKEND)."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

import httpx

from ccf.config import settings
from ccf.text import fold


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    batch = 16

    def __init__(self) -> None:
        self.model = settings.embed_model
        self.name = f"ollama:{self.model}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        with httpx.Client(base_url=settings.ollama_host, timeout=settings.llm_timeout_s) as client:
            for i in range(0, len(texts), self.batch):
                resp = client.post("/api/embed", json={"model": self.model, "input": texts[i:i + self.batch]})
                if resp.status_code == 404:
                    raise RuntimeError(f"Modelo de embeddings '{self.model}' no encontrado. Ejecuta: ollama pull {self.model}")
                resp.raise_for_status()
                out.extend(resp.json()["embeddings"])
        return out


class HashEmbedder:
    """Embedding léxico determinista, sin modelo: para tests y CI."""

    name = "hash:512"
    dims = 512

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            v = [0.0] * self.dims
            for word in re.findall(r"[a-z0-9]{3,}", fold(text)):
                h = int(hashlib.md5(word[:6].encode()).hexdigest(), 16)
                v[h % self.dims] += 1.0
            length = math.sqrt(sum(x * x for x in v)) or 1.0
            vectors.append([x / length for x in v])
        return vectors


def get_embedder() -> Embedder:
    return HashEmbedder() if settings.embed_backend == "hash" else OllamaEmbedder()
