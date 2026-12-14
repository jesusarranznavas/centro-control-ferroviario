"""Agente de consulta en lenguaje natural (LangChain + Ollama)."""
from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_ollama import ChatOllama
from langgraph.errors import GraphRecursionError

from ccf.agents.guardrails import (
    asks_compensation,
    check_input,
    finalize_answer,
    minutes_in,
    missing_percentages,
    price_in,
)
from ccf.agents.prompts import PROMPT_VERSION, SYSTEM_PROMPT
from ccf.agents.tools import TOOLS, indemnizacion_por_retraso, read_tool_output
from ccf.config import settings
from ccf.logging_setup import log_event
from ccf.metrics import GUARDRAIL_BLOCKS, LLM_CALLS, LLM_LATENCY, LLM_TOKENS, TOOL_CALLS

log = logging.getLogger(__name__)
HISTORY_TURNS = 3  # preguntas previas que se envían al modelo (context engineering)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class AgentAnswer:
    text: str
    tools_used: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    fragments: list[dict] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)  # comprobaciones deterministas aplicadas
    blocked: bool = False
    block_reason: str | None = None
    latency_s: float = 0.0


def with_context(question: str, history: list[str] | None) -> str:
    """Memoria a corto plazo: solo las preguntas anteriores, nunca las respuestas."""
    if not history:
        return question
    context = "\n".join(f"- {q}" for q in history[-HISTORY_TURNS:])
    return (f"Preguntas anteriores de esta conversación (ya respondidas; solo sirven de contexto):\n{context}\n\n"
            f"Pregunta actual (responde solo a esta y consulta las herramientas): {question}")


def build_llm(**overrides) -> ChatOllama:
    return ChatOllama(
        model=settings.ollama_model,
        base_url=settings.ollama_host,
        temperature=settings.llm_temperature,
        reasoning=False,  # en modelos con "thinking" (qwen3) se desactiva: más rápido y sin texto extra
        client_kwargs={"timeout": settings.llm_timeout_s},
        **overrides,
    )


class RailAgent:
    def __init__(self, llm=None) -> None:
        tools = [StructuredTool.from_function(f) for f in TOOLS.values()]
        self.graph = create_agent(model=llm or build_llm(), tools=tools, system_prompt=SYSTEM_PROMPT)

    def ask(self, question: str, history: list[str] | None = None) -> AgentAnswer:
        *_, last = self.ask_stream(question, history)
        return last["answer"]

    def ask_stream(self, question: str, history: list[str] | None = None) -> Iterator[dict]:
        """Va avisando de lo que hace (para la UI); el último evento trae la respuesta."""
        verdict = check_input(question)
        if verdict.blocked:
            log_event(log, "pregunta bloqueada", reason=verdict.reason)
            yield {"type": "final", "answer": AgentAnswer(verdict.message or "", blocked=True, block_reason=verdict.reason)}
            return

        messages = [{"role": "user", "content": with_context(question, history)}]
        new_msgs: list = []
        start = time.perf_counter()
        yield {"type": "status", "stage": "analizando"}
        try:
            for chunk in self.graph.stream({"messages": messages}, stream_mode="updates",
                                           config={"recursion_limit": settings.agent_recursion_limit}):
                for update in chunk.values():
                    step = (update or {}).get("messages", []) if isinstance(update, dict) else []
                    new_msgs += step
                    for m in step:
                        if isinstance(m, AIMessage) and m.tool_calls:
                            for tc in m.tool_calls:
                                yield {"type": "tool", "name": tc["name"]}
                    if any(isinstance(m, ToolMessage) for m in step):
                        yield {"type": "status", "stage": "redactando"}
        except GraphRecursionError:
            LLM_CALLS.labels("chat", "limite_pasos").inc()
            yield {"type": "final", "answer": AgentAnswer(
                "He alcanzado el límite de pasos sin una respuesta fiable. Reformula la pregunta de forma más concreta.",
                latency_s=time.perf_counter() - start)}
            return
        except Exception as exc:  # Ollama apagado, modelo no descargado, timeout...
            LLM_CALLS.labels("chat", "error").inc()
            log_event(log, "error del LLM", level=logging.ERROR, error=repr(exc))
            yield {"type": "final", "answer": AgentAnswer(
                f"El modelo de lenguaje no está disponible ahora mismo ({type(exc).__name__}). "
                "El panel de estado y las alertas siguen funcionando.", latency_s=time.perf_counter() - start)}
            return
        finally:
            LLM_LATENCY.labels("chat").observe(time.perf_counter() - start)
        LLM_CALLS.labels("chat", "ok").inc()
        yield {"type": "status", "stage": "comprobando"}

        tools_used, sources, fragments, evidence, tok_in, tok_out = [], [], [], [], 0, 0
        for m in new_msgs:
            if isinstance(m, AIMessage):
                tools_used += [tc["name"] for tc in m.tool_calls]
                usage = m.usage_metadata or {}
                tok_in += usage.get("input_tokens", 0)
                tok_out += usage.get("output_tokens", 0)
            elif isinstance(m, ToolMessage):
                src, frags = read_tool_output(m.name or "", str(m.content))
                sources += src
                fragments += frags
                evidence.append(str(m.content))
        for name in tools_used:
            TOOL_CALLS.labels(name).inc()
        LLM_TOKENS.labels("input").inc(tok_in)
        LLM_TOKENS.labels("output").inc(tok_out)

        raw = next((m.content for m in reversed(new_msgs) if isinstance(m, AIMessage) and m.content), "")
        raw = _THINK.sub("", str(raw)).strip()
        checks: list[str] = []
        if asks_compensation(question, history):
            raw, checked = compensation_check(question, raw, tools_used)
            if checked:
                checks.append(checked["check"])
                if "indemnizacion_por_retraso" not in tools_used:
                    tools_used.append("indemnizacion_por_retraso")
                sources.append(checked["fuente"])
                evidence.append(checked["texto_literal"])
        # La evidencia incluye los fragmentos ya decodificados: en el JSON los acentos y saltos van escapados.
        evidence_text = "\n".join(evidence + [f["texto"] for f in fragments if f.get("texto")])
        text, replaced = finalize_answer(raw, tools_used, sources, evidence_text)
        latency = time.perf_counter() - start
        log_event(log, "respuesta del agente", tools=tools_used, checks=checks, latency_s=round(latency, 2),
                  tokens_in=tok_in, tokens_out=tok_out, ungrounded=replaced, prompt_version=PROMPT_VERSION)
        unique = list({(f.get("fuente"), f.get("texto")): f for f in fragments}.values())  # mismo artículo, varios trozos
        yield {"type": "final", "answer": AgentAnswer(
            text, tools_used, list(dict.fromkeys(sources)), unique, checks=checks, blocked=replaced,
            block_reason="sin_fundamento" if replaced else None, latency_s=latency)}


def compensation_check(question: str, answer: str, tools_used: list[str]) -> tuple[str, dict | None]:
    """Capa determinista para la indemnización por retraso."""
    minutes = minutes_in(question)
    calc = json.loads(indemnizacion_por_retraso(minutes, price_in(question)))
    expected = {t["porcentaje"] for t in calc["tramos"]} if minutes is None else {calc["porcentaje"]} - {0}
    missing = missing_percentages(answer, expected)
    if "indemnizacion_por_retraso" in tools_used and not missing:
        return answer, None  # el modelo usó la calculadora y la respuesta cuadra
    info = {"fuente": calc["fuente"], "texto_literal": calc["texto_literal"]}
    if missing and answer:
        GUARDRAIL_BLOCKS.labels("salida", "indemnizacion_corregida").inc()
        note = ("> **Comprobación automática (art. 19 del Reglamento UE 2021/782):** la respuesta anterior no "
                f"coincide con el cálculo del sistema. Lo correcto es: {calc['resultado']}\n>\n> «{calc['texto_literal']}»")
        return f"{answer}\n\n{note}", info | {"check": "indemnizacion_corregida"}
    if not answer:
        return f"{calc['resultado']}\n\n«{calc['texto_literal']}»", info | {"check": "indemnizacion_calculada"}
    note = f"> **Comprobación automática (art. 19):** {calc['resultado']}"
    return f"{answer}\n\n{note}", info | {"check": "indemnizacion_confirmada"}
