"""Analista de alertas."""
from __future__ import annotations

import json
import logging
import time
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ccf.agents.guardrails import redact, sanitize_external
from ccf.agents.prompts import ANALYST_PROMPT, PROMPT_VERSION
from ccf.logging_setup import log_event
from ccf.metrics import GUARDRAIL_BLOCKS, LLM_CALLS, LLM_LATENCY

log = logging.getLogger(__name__)

RAG_QUERY_BY_KIND = {
    "retraso_anomalo": "retraso anómalo de un servicio actuación recomendada",
    "propagacion": "propagación de retrasos en una zona varios trenes regulación",
    "incidencia_multiservicio": "incidencia de infraestructura que afecta a varios servicios",
    "degradacion_red": "degradación general de la red muchos servicios con retraso",
}


class AlertReport(BaseModel):
    resumen: str = Field(description="Qué está pasando, en 1-2 frases")
    causa_probable: str = Field(description="Causa probable, prudente; 'desconocida' si no se sabe")
    impacto: str = Field(description="Servicios y viajeros afectados, con cifras de la alerta")
    acciones_propuestas: list[str] = Field(description="Acciones PROPUESTAS, ordenadas por prioridad", min_length=1, max_length=6)
    procedimiento_aplicable: str = Field(description="Sección del procedimiento que aplica")
    fuentes: list[str] = Field(description="Citas exactas de los procedimientos usados")
    nivel_confianza: Literal["baja", "media", "alta"]

    @field_validator("acciones_propuestas")
    @classmethod
    def _no_vacias(cls, v: list[str]) -> list[str]:
        v = [a.strip() for a in v if a and a.strip()]
        if not v:
            raise ValueError("sin acciones")
        return v


class AnalysisResult(BaseModel):
    alert_id: str
    report: AlertReport
    generated_by: Literal["llm", "plantilla"]
    requires_human_approval: bool = True
    retrieved_sources: list[str]
    prompt_version: str = PROMPT_VERSION
    latency_s: float


def _alert_context(alert: dict) -> str:
    details = dict(alert.get("details") or {})
    if "incident_title" in details:
        details["incident_title"] = sanitize_external(details["incident_title"], 300)
    return json.dumps({"tipo": alert["kind"], "severidad": alert["severity"], "titulo": alert["title"],
                       "trenes": alert.get("train_codes", [])[:15], "detalles": details}, ensure_ascii=False, default=str)


def _retrieve(alert: dict):
    from ccf.rag.index import get_retriever

    query = RAG_QUERY_BY_KIND.get(alert["kind"], alert["title"])
    if alert["kind"] == "incidencia_multiservicio":
        query += " " + str((alert.get("details") or {}).get("incident_title", ""))
    try:
        return get_retriever().search(query, k=3)
    except Exception as exc:
        log_event(log, "RAG no disponible", level=logging.WARNING, error=repr(exc))
        return []


def template_report(alert: dict, hits) -> AlertReport:
    d = alert.get("details") or {}
    actions = {
        "retraso_anomalo": ["Comprobar si el tren atraviesa una zona con incidencia activa",
                            "Revisar la evolución del retraso en la última hora",
                            "Consultar la causa con el puesto de mando si el retraso sigue creciendo"],
        "propagacion": ["Identificar el tramo común y el primer tren que empezó a perder tiempo",
                        "Comprobar limitaciones temporales de velocidad o trabajos en la zona",
                        "Valorar con el centro de regulación una regulación del tráfico"],
        "incidencia_multiservicio": ["Agrupar los servicios afectados bajo la incidencia",
                                     "Estimar el retraso adicional y comunicarlo a la gestión de viajeros",
                                     "Revisar la situación cada 15 minutos"],
        "degradacion_red": ["Comprobar avisos meteorológicos e incidencias en estaciones de cabecera",
                            "Informar al responsable de turno de la red"],
    }.get(alert["kind"], ["Revisar la alerta con el responsable de turno"])
    impact = {
        "retraso_anomalo": f"Tren {', '.join(alert.get('train_codes', []))} con {d.get('delay_min')} min de retraso "
                           f"(habitual: {d.get('baseline_median')} min).",
        "propagacion": f"{d.get('n_trains')} trenes con retraso mediano de {d.get('median_delay')} min.",
        "incidencia_multiservicio": f"{d.get('services')} servicios afectados; retraso medio {d.get('mean_delay')} min.",
        "degradacion_red": f"{d.get('delayed_share', 0):.0%} de {d.get('n_trains')} trenes con retraso.",
    }.get(alert["kind"], alert["title"])
    return AlertReport(
        resumen=alert["title"], causa_probable="Desconocida: no hay datos suficientes para atribuir una causa.",
        impacto=impact, acciones_propuestas=actions,
        procedimiento_aplicable=hits[0].section if hits else "Sin procedimiento recuperado",
        fuentes=[h.citation for h in hits], nivel_confianza="media" if hits else "baja",
    )


def analyze_alert(alert: dict, llm=None) -> AnalysisResult:
    start = time.perf_counter()
    hits = _retrieve(alert)
    allowed = [h.citation for h in hits]
    procedures = "\n\n".join(f"[{h.citation}]\n{h.text}" for h in hits) or "(sin procedimientos recuperados)"
    prompt = f"ALERTA:\n{_alert_context(alert)}\n\nPROCEDIMIENTOS:\n{procedures}"

    generated_by = "plantilla"
    report = None
    try:
        if llm is None:
            from ccf.agents.agent import build_llm

            llm = build_llm()
        structured = llm.with_structured_output(AlertReport)
        report = structured.invoke([("system", ANALYST_PROMPT), ("user", prompt)])
        if isinstance(report, dict):
            report = AlertReport.model_validate(report)
        # Guardrail de salida: las fuentes tienen que ser citas reales de lo recuperado.
        invented = [f for f in report.fuentes if f not in allowed]
        if invented:
            GUARDRAIL_BLOCKS.labels("salida", "fuente_inventada").inc()
            report.fuentes = [f for f in report.fuentes if f in allowed] or allowed
        report.resumen = redact(report.resumen)
        generated_by = "llm"
        LLM_CALLS.labels("analisis", "ok").inc()
    except Exception as exc:
        LLM_CALLS.labels("analisis", "error").inc()
        log_event(log, "análisis con plantilla", level=logging.WARNING, alert=alert["alert_id"], error=repr(exc)[:300])
        report = template_report(alert, hits)
    finally:
        LLM_LATENCY.labels("analisis").observe(time.perf_counter() - start)

    return AnalysisResult(alert_id=alert["alert_id"], report=report, generated_by=generated_by,
                          retrieved_sources=allowed, latency_s=round(time.perf_counter() - start, 2))

