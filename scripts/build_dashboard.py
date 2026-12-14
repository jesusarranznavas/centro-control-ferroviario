"""Genera monitoring/grafana/dashboards/ccf.json (dashboard provisionado en Grafana)."""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
OUT = Path(__file__).resolve().parents[1] / "monitoring" / "grafana" / "dashboards" / "ccf.json"
panels, pid, y = [], 1, 0


def add(kind, title, exprs, w, h, x, unit=None, thresholds=None, desc=""):
    global pid
    p = {"id": pid, "type": kind, "title": title, "description": desc, "datasource": DS,
         "gridPos": {"h": h, "w": w, "x": x, "y": y},
         "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": lf, "datasource": DS} for i, (e, lf) in enumerate(exprs)],
         "fieldConfig": {"defaults": {"unit": unit or "short"}, "overrides": []}, "options": {}}
    if thresholds:
        p["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": thresholds}
        p["fieldConfig"]["defaults"]["color"] = {"mode": "thresholds"}
    if kind == "stat":
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "background", "graphMode": "area"}
    pid += 1
    panels.append(p)


def row(title):
    global pid, y
    panels.append({"id": pid, "type": "row", "title": title, "collapsed": False, "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}})
    pid += 1
    y += 1


GREEN, AMBER, RED = "green", "orange", "red"

row("Dato de la red")
add("stat", "Trenes en circulación", [("sum(ccf_trains_active)", "")], 4, 5, 0)
add("stat", "Retraso medio LD/MD", [('ccf_delay_mean_minutes{service="ld"}', "")], 4, 5, 4, "m",
    [{"color": GREEN, "value": None}, {"color": AMBER, "value": 5}, {"color": RED, "value": 10}])
add("stat", "Puntualidad LD/MD", [('1 - ccf_delayed_share{service="ld"}', "")], 4, 5, 8, "percentunit",
    [{"color": RED, "value": None}, {"color": AMBER, "value": 0.8}, {"color": GREEN, "value": 0.9}])
add("stat", "Incidencias activas", [("ccf_incidents_active", "")], 4, 5, 12)
add("stat", "Alertas abiertas", [("sum(ccf_alerts_active) or vector(0)", "")], 4, 5, 16, None,
    [{"color": GREEN, "value": None}, {"color": AMBER, "value": 1}, {"color": RED, "value": 5}])
add("stat", "Antigüedad del dato", [("time() - max(ccf_data_last_success_timestamp)", "")], 4, 5, 20, "s",
    [{"color": GREEN, "value": None}, {"color": AMBER, "value": 300}, {"color": RED, "value": 600}],
    "Segundos desde la última ingesta correcta. Si crece, una fuente ha dejado de responder.")
y += 5
add("timeseries", "Retraso medio y P90 por servicio", [("ccf_delay_mean_minutes", "media {{service}}"),
                                                       ("ccf_delay_p90_minutes", "p90 {{service}}")], 12, 8, 0, "m")
add("timeseries", "Alertas abiertas por tipo", [("sum by (kind) (ccf_alerts_active)", "{{kind}}")], 12, 8, 12)
y += 8
add("timeseries", "Trenes en circulación por servicio", [("ccf_trains_active", "{{service}}")], 8, 7, 0)
add("timeseries", "Registros descartados en la limpieza (1 h)", [("sum by (reason) (increase(ccf_ingest_dropped_total[1h]))", "{{reason}}")], 8, 7, 8)
add("timeseries", "Ingestas fallidas por fuente (1 h)", [('sum by (source) (increase(ccf_ingest_runs_total{status="error"}[1h]))', "{{source}}"),
                                                         ("sum by (source, reason) (increase(ccf_source_retries_total[1h]))", "reintentos {{source}} {{reason}}")], 8, 7, 16)
y += 7

row("Sistema: API, LLM y agentes")
add("timeseries", "Peticiones por segundo (API)", [("sum by (route) (rate(ccf_http_requests_total[5m]))", "{{route}}")], 8, 8, 0, "reqps")
add("timeseries", "Latencia p95 de la API", [("histogram_quantile(0.95, sum by (le, route) (rate(ccf_http_request_seconds_bucket[5m])))", "{{route}}")], 8, 8, 8, "s")
add("timeseries", "Tasa de errores 5xx", [('sum(rate(ccf_http_requests_total{status=~"5.."}[5m])) / clamp_min(sum(rate(ccf_http_requests_total[5m])), 1e-9)', "errores")], 8, 8, 16, "percentunit")
y += 8
add("timeseries", "Llamadas al LLM por estado (15 min)", [("sum by (purpose, status) (increase(ccf_llm_calls_total[15m]))", "{{purpose}} {{status}}")], 8, 8, 0)
add("timeseries", "Latencia p95 del LLM", [("histogram_quantile(0.95, sum by (le, purpose) (rate(ccf_llm_latency_seconds_bucket[15m])))", "{{purpose}}")], 8, 8, 8, "s")
add("timeseries", "Tokens por minuto", [("sum by (type) (rate(ccf_llm_tokens_total[5m])) * 60", "{{type}}")], 8, 8, 16)
y += 8
add("timeseries", "Herramientas usadas por el agente (1 h)", [("sum by (tool) (increase(ccf_agent_tool_calls_total[1h]))", "{{tool}}")], 8, 8, 0)
add("timeseries", "Intervenciones de guardrails (1 h)", [("sum by (stage, reason) (increase(ccf_guardrail_blocks_total[1h]))", "{{stage}} · {{reason}}")], 8, 8, 8)
add("timeseries", "Latencia p95 de las fuentes de datos", [("histogram_quantile(0.95, sum by (le, source) (rate(ccf_ingest_latency_seconds_bucket[15m])))", "{{source}}")], 8, 8, 16, "s")

dash = {"uid": "ccf-main", "title": "Centro de control ferroviario", "tags": ["ccf"], "timezone": "browser",
        "schemaVersion": 39, "version": 1, "refresh": "30s", "time": {"from": "now-6h", "to": "now"}, "panels": panels}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(dash, ensure_ascii=False, indent=1), "utf-8")
print(f"{OUT} ({len(panels)} paneles)")
