"""Fixtures comunes."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Configuración de pruebas ANTES de importar ccf (settings se lee una sola vez).
os.environ.update({
    "DATA_MODE": "offline",
    "EMBED_BACKEND": "hash",
    "GUARDRAILS": "1",
    "LOG_LEVEL": "WARNING",
})

import pytest  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402


@pytest.fixture()
def tmp_env(tmp_path, monkeypatch):
    """Base de datos SQLite y Chroma temporales por test."""
    from ccf.config import settings
    from ccf.rag import index
    from ccf.storage import db

    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(settings, "chroma_dir", tmp_path / "chroma")
    # Solo el manual de ejemplo: indexar la normativa en PDF (cientos de páginas) haría los tests lentos
    # y sus resultados dependerían de qué documentos haya en docs_rag/.
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "manual.md").write_text((ROOT / "docs_rag" / "manual_actuacion_ejemplo.md").read_text(encoding="utf-8"),
                                    encoding="utf-8")
    monkeypatch.setattr(settings, "docs_dir", docs)
    db.get_engine.cache_clear()
    index.get_retriever.cache_clear()
    yield settings
    db.get_engine.cache_clear()
    index.get_retriever.cache_clear()


class ScriptedChatModel(BaseChatModel):
    """Modelo falso que devuelve mensajes predefinidos (incluidas llamadas a tools)."""

    responses: list
    calls: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        msg = self.responses[min(self.calls, len(self.responses) - 1)]
        object.__setattr__(self, "calls", self.calls + 1)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    @property
    def _llm_type(self) -> str:
        return "scripted"


@pytest.fixture()
def scripted_llm():
    def make(*responses: AIMessage) -> ScriptedChatModel:
        return ScriptedChatModel(responses=list(responses))
    return make
