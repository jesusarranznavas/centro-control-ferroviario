"""Esquema de base de datos y acceso (SQLAlchemy Core)."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import pandas as pd
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Engine

from ccf.config import settings

metadata = MetaData()

train_positions = Table(
    "train_positions", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("snapshot_ts", DateTime(timezone=True), nullable=False, index=True),
    Column("source", String(20), nullable=False),
    Column("service", String(20), nullable=False),  # ld | commuter
    Column("train_id", String(60), nullable=False),
    Column("train_code", String(20), nullable=False, index=True),
    Column("product", String(40)),
    Column("line", String(20)),
    Column("origin", String(80)),
    Column("destination", String(80)),
    Column("next_station", String(80)),
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("delay_min", Float, nullable=False),
    Column("speed_kmh", Float),
    Column("position_estimated", Boolean, default=False),
    Column("observed_at", DateTime(timezone=True)),
)

incidents = Table(
    "incidents", metadata,
    Column("incident_id", String(40), primary_key=True),
    Column("source", String(20), nullable=False),
    Column("kind", String(40)),
    Column("title", String(300), nullable=False),
    Column("description", Text),
    Column("lines", String(200)),
    Column("stations", Text),
    Column("starts_at", DateTime(timezone=True)),
    Column("ends_at", DateTime(timezone=True)),
    Column("first_seen", DateTime(timezone=True), nullable=False),
    Column("last_seen", DateTime(timezone=True), nullable=False),
    Column("active", Boolean, nullable=False, default=True),
)

alerts = Table(
    "alerts", metadata,
    Column("alert_id", String(40), primary_key=True),
    Column("kind", String(40), nullable=False),
    Column("severity", String(20), nullable=False),
    Column("title", String(300), nullable=False),
    Column("details", JSON),
    Column("train_codes", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("active", Boolean, nullable=False, default=True),
    # Supervisión humana: la IA propone, la persona operadora decide.
    Column("status", String(20), nullable=False, default="abierta"),  # abierta | revisada | descartada
    Column("review_note", Text),
)

ingest_runs = Table(
    "ingest_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("source", String(40), nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("records", Integer, default=0),
    Column("latency_ms", Integer),
    Column("error", Text),
)

# Conversaciones del asistente: se guardan para poder retomarlas (historial de chats en la UI).
conversations = Table(
    "conversations", metadata,
    Column("conversation_id", String(64), primary_key=True),
    Column("title", String(120), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, index=True),
)

chat_messages = Table(
    "chat_messages", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String(64), nullable=False, index=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("role", String(12), nullable=False),  # user | assistant
    Column("content", Text, nullable=False),
    Column("meta", JSON),  # herramientas, fuentes, fragmentos, latencia, bloqueo
)


def utcnow() -> datetime:
    return datetime.now(UTC)


@lru_cache
def get_engine(url: str | None = None) -> Engine:
    url = url or settings.database_url
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    metadata.create_all(engine)
    return engine


def _aware(ts: Any) -> datetime | None:
    """SQLite devuelve fechas sin zona horaria: se toman como UTC."""
    if ts is None or (isinstance(ts, float) and pd.isna(ts)):
        return None
    if isinstance(ts, pd.Timestamp):
        ts = ts.to_pydatetime()
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def save_positions(engine: Engine, df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    cols = [c.name for c in train_positions.columns if c.name != "id"]
    records = df[cols].astype(object).where(df[cols].notna(), None).to_dict("records")
    with engine.begin() as con:
        con.execute(insert(train_positions), records)
    return len(records)


def _upsert(con, table: Table, key: str, values: dict, **on_insert) -> None:
    """Actualiza la fila con esa clave o, si no existe, la crea con los campos extra de `on_insert`."""
    if not con.execute(update(table).where(table.c[key] == values[key]).values(**values)).rowcount:
        con.execute(insert(table).values(**values, **on_insert))


def upsert_incidents(engine: Engine, items: list[dict], source: str) -> None:
    """Inserta o actualiza incidencias; las que ya no aparecen en la fuente se cierran."""
    now = utcnow()
    seen = {i["incident_id"] for i in items}
    with engine.begin() as con:
        for item in items:
            _upsert(con, incidents, "incident_id", {**item, "source": source, "last_seen": now, "active": True},
                    first_seen=now)
        con.execute(
            update(incidents)
            .where(incidents.c.source == source, incidents.c.active.is_(True), incidents.c.incident_id.not_in(seen or {""}))
            .values(active=False)
        )


def sync_alerts(engine: Engine, current: list[dict]) -> None:
    """Inserta o actualiza las alertas detectadas y desactiva las que ya no aparecen."""
    now = utcnow()
    ids = {a["alert_id"] for a in current}
    with engine.begin() as con:
        for a in current:
            _upsert(con, alerts, "alert_id", {
                "alert_id": a["alert_id"], "kind": a["kind"], "severity": a["severity"], "title": a["title"],
                "details": a.get("details", {}), "train_codes": ",".join(a.get("train_codes", [])),
                "updated_at": now, "active": True,
            }, created_at=now, status="abierta")
        con.execute(
            update(alerts).where(alerts.c.active.is_(True), alerts.c.alert_id.not_in(ids or {""})).values(active=False, updated_at=now)
        )


def review_alert(engine: Engine, alert_id: str, status: str, note: str | None) -> bool:
    with engine.begin() as con:
        res = con.execute(update(alerts).where(alerts.c.alert_id == alert_id).values(status=status, review_note=note))
        return res.rowcount > 0


def log_ingest(engine: Engine, source: str, ok: bool, records: int, latency_ms: int, error: str | None = None) -> None:
    with engine.begin() as con:
        con.execute(insert(ingest_runs).values(ts=utcnow(), source=source, ok=ok, records=records,
                                               latency_ms=latency_ms, error=(error or "")[:500] or None))


def purge_old(engine: Engine, days: int) -> None:
    limit = utcnow() - timedelta(days=days)
    with engine.begin() as con:
        con.execute(delete(train_positions).where(train_positions.c.snapshot_ts < limit))
        con.execute(delete(ingest_runs).where(ingest_runs.c.ts < limit))


def latest_snapshot_ts(engine: Engine) -> datetime | None:
    with engine.connect() as con:
        return _aware(con.execute(select(func.max(train_positions.c.snapshot_ts))).scalar())


def current_positions(engine: Engine) -> pd.DataFrame:
    """Última instantánea de cada tipo de servicio (larga distancia y cercanías)."""
    tp = train_positions.c
    last = select(tp.service, func.max(tp.snapshot_ts).label("ts")).group_by(tp.service).subquery()
    q = select(train_positions).join(last, (tp.service == last.c.service) & (tp.snapshot_ts == last.c.ts))
    with engine.connect() as con:
        return pd.read_sql(q, con)


def previous_positions(engine: Engine, minutes_ago: int = 15) -> pd.DataFrame:
    """Instantánea más cercana a hace `minutes_ago` minutos (para ver tendencias)."""
    target = utcnow() - timedelta(minutes=minutes_ago)
    with engine.connect() as con:
        ts = con.execute(select(func.max(train_positions.c.snapshot_ts))
                         .where(train_positions.c.snapshot_ts <= target)).scalar() or target
        window = train_positions.c.snapshot_ts.between(ts - timedelta(minutes=2), ts + timedelta(seconds=1))
        return pd.read_sql(select(train_positions).where(window), con)


def delay_history(engine: Engine, days: int) -> pd.DataFrame:
    """Histórico (train_code, product, delay_min) para construir la línea base."""
    since = utcnow() - timedelta(days=days)
    q = select(train_positions.c.train_code, train_positions.c.product, train_positions.c.service,
               train_positions.c.snapshot_ts, train_positions.c.delay_min).where(train_positions.c.snapshot_ts >= since)
    with engine.connect() as con:
        return pd.read_sql(q, con)


def train_history(engine: Engine, train_code: str, hours: int = 6) -> pd.DataFrame:
    since = utcnow() - timedelta(hours=hours)
    q = (select(train_positions.c.snapshot_ts, train_positions.c.delay_min, train_positions.c.next_station)
         .where(train_positions.c.train_code == train_code, train_positions.c.snapshot_ts >= since)
         .order_by(train_positions.c.snapshot_ts))
    with engine.connect() as con:
        return pd.read_sql(q, con)


_TS_FIELDS = ("ts", "starts_at", "ends_at", "first_seen", "last_seen", "created_at", "updated_at")


def _rows(engine: Engine, q) -> list[dict]:
    """Filas como diccionarios, con fechas en UTC y el JSON ya decodificado."""
    with engine.connect() as con:
        rows = [dict(r._mapping) for r in con.execute(q)]
    for r in rows:
        for k in _TS_FIELDS:
            if k in r:
                r[k] = _aware(r[k])
        for k in ("details", "meta"):
            if isinstance(r.get(k), str):
                r[k] = json.loads(r[k])
    return rows


def active_incidents(engine: Engine) -> list[dict]:
    return _rows(engine, select(incidents).where(incidents.c.active.is_(True)).order_by(incidents.c.last_seen.desc()))


def list_alerts(engine: Engine, alert_id: str | None = None) -> list[dict]:
    """Alertas activas, o la alerta pedida aunque ya no esté activa."""
    q = select(alerts).order_by(alerts.c.updated_at.desc())
    q = q.where(alerts.c.alert_id == alert_id) if alert_id else q.where(alerts.c.active.is_(True))
    rows = _rows(engine, q)
    for r in rows:
        r["train_codes"] = [c for c in (r["train_codes"] or "").split(",") if c]
    return rows


def get_alert(engine: Engine, alert_id: str) -> dict | None:
    return next(iter(list_alerts(engine, alert_id)), None)


def source_status(engine: Engine) -> list[dict]:
    """Último resultado de ingesta por fuente."""
    with engine.connect() as con:
        sources = [r[0] for r in con.execute(select(ingest_runs.c.source).distinct())]
    return [r for src in sources for r in _rows(engine, select(ingest_runs).where(ingest_runs.c.source == src)
                                                    .order_by(ingest_runs.c.ts.desc()).limit(1))]


def _conversation_title(first_message: str) -> str:
    text = " ".join(first_message.split())
    return text if len(text) <= 60 else text[:57].rstrip() + "…"


def save_chat_turn(engine: Engine, conversation_id: str, question: str, answer: str, meta: dict) -> None:
    """Guarda la pregunta y la respuesta."""
    now = utcnow()
    with engine.begin() as con:
        _upsert(con, conversations, "conversation_id", {"conversation_id": conversation_id, "updated_at": now},
                title=_conversation_title(question), created_at=now)
        con.execute(insert(chat_messages), [
            {"conversation_id": conversation_id, "ts": now, "role": "user", "content": question, "meta": None},
            {"conversation_id": conversation_id, "ts": now, "role": "assistant", "content": answer, "meta": meta},
        ])


def list_conversations(engine: Engine, limit: int = 100) -> list[dict]:
    return _rows(engine, select(conversations).order_by(conversations.c.updated_at.desc()).limit(limit))


def conversation_messages(engine: Engine, conversation_id: str) -> list[dict]:
    return _rows(engine, select(chat_messages).where(chat_messages.c.conversation_id == conversation_id)
                 .order_by(chat_messages.c.id))


def rename_conversation(engine: Engine, conversation_id: str, title: str) -> bool:
    with engine.begin() as con:
        res = con.execute(update(conversations).where(conversations.c.conversation_id == conversation_id)
                          .values(title=_conversation_title(title)))
        return res.rowcount > 0


def delete_conversation(engine: Engine, conversation_id: str) -> bool:
    with engine.begin() as con:
        con.execute(delete(chat_messages).where(chat_messages.c.conversation_id == conversation_id))
        res = con.execute(delete(conversations).where(conversations.c.conversation_id == conversation_id))
        return res.rowcount > 0
