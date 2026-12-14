"""Pipeline de ingesta."""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

import pandas as pd
from sqlalchemy.engine import Engine

from ccf.anomalies.detector import Thresholds, detect_all, network_summary
from ccf.config import settings
from ccf.ingest.http import SourceError
from ccf.ingest.sources import FleetSource, IncidentSource
from ccf.logging_setup import log_event
from ccf.metrics import (
    ALERTS_ACTIVE,
    DATA_FRESHNESS,
    DELAY_MEAN,
    DELAY_P90,
    DELAYED_SHARE,
    INCIDENTS_ACTIVE,
    INGEST_DROPPED,
    INGEST_RECORDS,
    INGEST_RUNS,
    TRAINS_ACTIVE,
)
from ccf.processing.cleaning import clean_positions
from ccf.processing.normalize import normalize_incident, normalize_radar_train
from ccf.storage import db

log = logging.getLogger(__name__)


def _record_run(engine: Engine, name: str, start: float, received: int, saved: int, error: str | None = None) -> None:
    """Métricas, registro en base de datos y log de una lectura de una fuente."""
    ms = int((time.perf_counter() - start) * 1000)
    INGEST_RUNS.labels(name, "error" if error else "ok").inc()
    db.log_ingest(engine, name, error is None, saved, ms, error)
    if error:
        log_event(log, "fallo de ingesta", level=logging.ERROR, source=name, error=error)
        return
    INGEST_RECORDS.labels(name).inc(received)
    DATA_FRESHNESS.labels(name).set(time.time())
    log_event(log, "ingesta correcta", source=name, received=received, saved=saved, latency_ms=ms)


def ingest_fleet(engine: Engine, source: FleetSource) -> int:
    total = 0
    for service in settings.fleet_types:
        name, start = f"{source.name}:{service}", time.perf_counter()
        try:
            raw = source.fetch_fleet(service)
            records = [normalize_radar_train(r, service) for r in raw]
            df, dropped = clean_positions(records, datetime.now(UTC), source.name)
            saved = db.save_positions(engine, df)
        except (SourceError, ValueError, KeyError) as exc:
            _record_run(engine, name, start, 0, 0, str(exc))
            continue
        for reason, n in dropped.items():
            INGEST_DROPPED.labels(reason).inc(n)
        _record_run(engine, name, start, len(raw), saved)
        total += saved
    return total


def ingest_incidents(engine: Engine, source: IncidentSource) -> int:
    name, start = f"{source.name}:incidencias", time.perf_counter()
    try:
        raw = source.fetch_incidents()
    except (SourceError, ValueError) as exc:
        _record_run(engine, name, start, 0, 0, str(exc))
        return 0
    items = {i["incident_id"]: i for i in (normalize_incident(r) for r in raw) if i}
    db.upsert_incidents(engine, list(items.values()), source.name)
    _record_run(engine, name, start, len(raw), len(items))
    return len(items)


def run_detection(engine: Engine, thresholds: Thresholds | None = None) -> list[dict]:
    current = db.current_positions(engine)
    if current.empty:
        return []
    previous = db.previous_positions(engine, minutes_ago=15)
    history = db.delay_history(engine, settings.history_days)
    incidents = db.active_incidents(engine)
    alerts = detect_all(current, previous, history, incidents, thresholds)
    db.sync_alerts(engine, alerts)
    update_data_metrics(current, incidents, alerts)
    log_event(log, "detección completada", trains=len(current), incidents=len(incidents), alerts=len(alerts))
    return alerts


def update_data_metrics(current: pd.DataFrame, incidents: list[dict], alerts: list[dict]) -> None:
    summary = network_summary(current)
    for service, s in summary["by_service"].items():
        TRAINS_ACTIVE.labels(service).set(s["trains"])
        DELAY_MEAN.labels(service).set(s["mean_delay"])
        DELAY_P90.labels(service).set(s["p90_delay"])
        DELAYED_SHARE.labels(service).set(s["delayed_share"])
    INCIDENTS_ACTIVE.set(len(incidents))
    ALERTS_ACTIVE.clear()
    for a in alerts:
        ALERTS_ACTIVE.labels(a["kind"], a["severity"]).inc()
