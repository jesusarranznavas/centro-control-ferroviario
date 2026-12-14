"""Métricas Prometheus del sistema y del dato (Lab 5 ampliado)."""
from prometheus_client import Counter, Gauge, Histogram

# Sistema: API
HTTP_REQUESTS = Counter("ccf_http_requests_total", "Peticiones HTTP a la API", ["route", "method", "status"])
HTTP_LATENCY = Histogram(
    "ccf_http_request_seconds", "Latencia de las peticiones HTTP", ["route"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120),
)

# Sistema: LLM y agentes
LLM_CALLS = Counter("ccf_llm_calls_total", "Llamadas al LLM", ["purpose", "status"])
LLM_LATENCY = Histogram(
    "ccf_llm_latency_seconds", "Latencia de cada interacción con el LLM", ["purpose"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120),
)
LLM_TOKENS = Counter("ccf_llm_tokens_total", "Tokens consumidos", ["type"])
TOOL_CALLS = Counter("ccf_agent_tool_calls_total", "Herramientas invocadas por el agente", ["tool"])
GUARDRAIL_BLOCKS = Counter("ccf_guardrail_blocks_total", "Intervenciones de los guardrails", ["stage", "reason"])
RAG_QUERIES = Counter("ccf_rag_queries_total", "Consultas al RAG", ["result"])

# Sistema: ingesta
INGEST_RUNS = Counter("ccf_ingest_runs_total", "Ejecuciones de ingesta por fuente", ["source", "status"])
INGEST_LATENCY = Histogram(
    "ccf_ingest_latency_seconds", "Duración de cada llamada a una fuente", ["source"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 40),
)
INGEST_RECORDS = Counter("ccf_ingest_records_total", "Registros recibidos", ["source"])
INGEST_DROPPED = Counter("ccf_ingest_dropped_total", "Registros descartados en la limpieza", ["reason"])
HTTP_RETRIES = Counter("ccf_source_retries_total", "Reintentos contra las fuentes", ["source", "reason"])

# Dato de la red
TRAINS_ACTIVE = Gauge("ccf_trains_active", "Trenes en circulación en la última instantánea", ["service"])
DELAY_MEAN = Gauge("ccf_delay_mean_minutes", "Retraso medio (min)", ["service"])
DELAY_P90 = Gauge("ccf_delay_p90_minutes", "Percentil 90 del retraso (min)", ["service"])
DELAYED_SHARE = Gauge("ccf_delayed_share", "Proporción de trenes con 5+ min de retraso", ["service"])
INCIDENTS_ACTIVE = Gauge("ccf_incidents_active", "Incidencias activas")
ALERTS_ACTIVE = Gauge("ccf_alerts_active", "Alertas abiertas", ["kind", "severity"])
DATA_FRESHNESS = Gauge("ccf_data_last_success_timestamp", "Marca de tiempo de la última ingesta correcta", ["source"])
