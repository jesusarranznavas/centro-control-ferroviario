"""API del centro de control (FastAPI)."""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Literal

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from prometheus_client import make_asgi_app
from pydantic import BaseModel, Field
from sqlalchemy.engine import Engine

from ccf.anomalies.detector import network_summary
from ccf.config import settings
from ccf.ingest.sources import RADAR_ATTRIBUTION, TRENALIA_ATTRIBUTION
from ccf.logging_setup import log_event, setup_logging
from ccf.metrics import HTTP_LATENCY, HTTP_REQUESTS
from ccf.storage import db

setup_logging(settings.log_level)
log = logging.getLogger("ccf.api")

app = FastAPI(title="Centro de control ferroviario", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["*"])
app.mount("/metrics", make_asgi_app())


@app.middleware("http")
async def observe(request: Request, call_next):
    start = time.perf_counter()
    request_id = request.headers.get("X-Request-ID", uuid.uuid4().hex[:12])
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = request.scope.get("route")
        path = getattr(route, "path", "otra")
        if not path.startswith("/metrics"):
            elapsed = time.perf_counter() - start
            HTTP_REQUESTS.labels(path, request.method, str(status)).inc()
            HTTP_LATENCY.labels(path).observe(elapsed)
            log_event(log, "petición", request_id=request_id, route=path, method=request.method,
                      status=status, ms=round(elapsed * 1000))


def get_db() -> Engine:
    return db.get_engine()


DB = Annotated[Engine, Depends(get_db)]


def get_agent():
    if getattr(app.state, "agent", None) is None:
        from ccf.agents.agent import RailAgent  # carga diferida: la API arranca aunque Ollama no esté

        app.state.agent = RailAgent()
    return app.state.agent


def _history(engine: Engine, conversation_id: str) -> list[str]:
    """Preguntas anteriores de la conversación, sin las que se bloquearon."""
    msgs = db.conversation_messages(engine, conversation_id)
    return [q["content"] for q, a in zip(msgs[::2], msgs[1::2], strict=False) if not (a["meta"] or {}).get("blocked")]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(default_factory=lambda: uuid.uuid4().hex, max_length=64)


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ReviewRequest(BaseModel):
    status: Literal["revisada", "descartada", "abierta"]
    note: str | None = Field(default=None, max_length=500)


def _records(df: pd.DataFrame) -> list[dict]:
    return df.astype(object).where(df.notna(), None).to_dict("records")


@app.get("/health")
def health(engine: DB):
    last = db.latest_snapshot_ts(engine)
    age = None if last is None else round((datetime.now(UTC) - last).total_seconds() / 60, 1)
    return {"status": "ok", "data_mode": settings.data_mode, "last_snapshot": last, "data_age_min": age}


@app.get("/api/v1/network/summary")
def summary(engine: DB):
    current = db.current_positions(engine)
    alerts = db.list_alerts(engine)
    return {
        "generated_at": datetime.now(UTC),
        "last_snapshot": db.latest_snapshot_ts(engine),
        "network": network_summary(current),
        "incidents_active": len(db.active_incidents(engine)),
        "alerts_open": sum(a["status"] == "abierta" for a in alerts),
        "alerts_by_severity": Counter(a["severity"] for a in alerts),
        "sources": db.source_status(engine),
        "attribution": [RADAR_ATTRIBUTION, TRENALIA_ATTRIBUTION],
    }


@app.get("/api/v1/trains")
def trains(engine: DB, min_delay: int = 0):
    df = db.current_positions(engine)
    df = df[df["delay_min"] >= min_delay]
    cols = ["train_id", "train_code", "service", "product", "line", "origin", "destination", "next_station",
            "lat", "lon", "delay_min", "speed_kmh", "position_estimated", "snapshot_ts"]
    return {"count": len(df), "trains": _records(df[cols]), "attribution": RADAR_ATTRIBUTION}


@app.get("/api/v1/incidents")
def incidents(engine: DB):
    return {"incidents": db.active_incidents(engine), "attribution": TRENALIA_ATTRIBUTION}


@app.get("/api/v1/alerts")
def alerts(engine: DB):
    return {"alerts": db.list_alerts(engine)}


@app.post("/api/v1/alerts/{alert_id}/review")
def review(alert_id: str, body: ReviewRequest, engine: DB):
    """Supervisión humana."""
    if not db.review_alert(engine, alert_id, body.status, body.note):
        raise HTTPException(404, "Alerta no encontrada")
    log_event(log, "alerta revisada", alert_id=alert_id, status=body.status)
    return {"alert_id": alert_id, "status": body.status}


@app.post("/api/v1/alerts/{alert_id}/analysis")
def analysis(alert_id: str, engine: DB):
    from ccf.agents.analyst import analyze_alert

    alert = db.get_alert(engine, alert_id)
    if alert is None:
        raise HTTPException(404, "Alerta no encontrada")
    return analyze_alert(alert).model_dump()


@app.post("/api/v1/chat")
def chat(body: ChatRequest, engine: DB):
    """Respuesta en NDJSON: un evento por paso del agente y, al final, la respuesta (que se guarda)."""
    history = _history(engine, body.session_id)

    def events():
        for event in get_agent().ask_stream(body.message, history):
            if event["type"] == "final":
                meta = asdict(event.pop("answer"))
                answer = meta.pop("text")
                meta["latency_s"] = round(meta["latency_s"], 2)
                db.save_chat_turn(engine, body.session_id, body.message, answer, meta)
                event |= {"answer": answer, **meta}
            yield json.dumps(event, ensure_ascii=False, default=str) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.get("/api/v1/conversations")
def conversations(engine: DB):
    return {"conversations": db.list_conversations(engine)}


@app.get("/api/v1/conversations/{conversation_id}")
def conversation(conversation_id: str, engine: DB):
    return {"conversation_id": conversation_id, "messages": db.conversation_messages(engine, conversation_id)}


@app.patch("/api/v1/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, body: RenameRequest, engine: DB):
    if not db.rename_conversation(engine, conversation_id, body.title):
        raise HTTPException(404, "Conversación no encontrada")
    return {"ok": True}


@app.delete("/api/v1/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, engine: DB):
    if not db.delete_conversation(engine, conversation_id):
        raise HTTPException(404, "Conversación no encontrada")
    return {"ok": True}

