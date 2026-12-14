"""Normalización."""
from __future__ import annotations

import hashlib
import html
import re
from datetime import UTC, datetime
from typing import Any


def parse_ts(value: Any) -> datetime | None:
    """Acepta ISO 8601 (con Z, con zona o con nanosegundos) y epoch en segundos o milisegundos."""
    if value in (None, ""):
        return None
    if isinstance(value, int | float):
        secs = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(secs, tz=UTC)
    text = str(value).strip().replace("Z", "+00:00")
    # Python no admite más de 6 decimales en los segundos: se recortan los nanosegundos.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        ts = datetime.fromisoformat(text)
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _num(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):  # Trenalia: {"code": 60000, "name": "Madrid-Puerta de Atocha"}
        value = value.get("name")
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value or None


def normalize_radar_train(raw: dict, service: str) -> dict:
    """Un tren de RadarDeTrenes /fleet al registro común."""
    fix = str(raw.get("fixSource") or raw.get("positionSource") or "").lower()
    return {
        "train_id": str(raw.get("id") or ""),
        "train_code": str(raw.get("trainCode") or raw.get("id") or "").strip(),
        "service": service,
        "product": _text(raw.get("productName")),
        "line": _text(raw.get("line")),
        "origin": _text(raw.get("originName")),
        "destination": _text(raw.get("destinationName")),
        "next_station": _text(raw.get("nextStationName")),
        "lat": _num(raw.get("latitude")),
        "lon": _num(raw.get("longitude")),
        "delay_min": _num(raw.get("delayMinutes")),
        "speed_kmh": _num(raw.get("speed") if raw.get("speed") is not None else raw.get("speedKmh")),
        "position_estimated": fix in {"synthetic", "estimated", "schedule"},
        "observed_at": parse_ts(raw.get("timestamp")),
    }


_TAG = re.compile(r"<[^>]+>")


def clean_text(value: Any, limit: int = 2000) -> str:
    """Quita HTML y espacios sobrantes."""
    if value is None:
        return ""
    if isinstance(value, list):
        value = " ".join(str(v) for v in value)
    if isinstance(value, dict):
        value = value.get("es") or value.get("text") or " ".join(str(v) for v in value.values())
    text = html.unescape(_TAG.sub(" ", str(value)))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _first(raw: dict, *keys: str) -> Any:
    for k in keys:
        v = raw.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _names(value: Any) -> str | None:
    if value in (None, "", []):
        return None
    if isinstance(value, list):
        out = [(_text(v) if isinstance(v, dict) else str(v).strip()) for v in value]
        return ", ".join(v for v in out if v) or None
    return clean_text(value, 300) or None


# Títulos que solo dicen el servicio ("Cercanías", "Rodalies", "Cercanías Madrid · C9"), no lo que pasa.
_GENERIC_TITLE = re.compile(r"^(cercan[ií]as|rodalies|aviso)\b[^.:]{0,40}$", re.IGNORECASE)


def normalize_incident(raw: dict) -> dict | None:
    """Incidencia o aviso (ADIF / Cercanías) al formato común."""
    description = clean_text(_first(raw, "description", "descripcion", "descriptionText", "text", "texto",
                                     "body", "detail", "message", "mensaje"))
    title = clean_text(_first(raw, "title", "titulo", "headerText", "header", "summary", "resumen", "name"), 300)
    if not title:
        title = description[:140]
    elif _GENERIC_TITLE.match(title) and description and not description.lower().startswith(title.lower()):
        # Trenalia titula muchos avisos solo con "Cercanías" o "Cercanías Madrid · C9":
        # se completa con el principio del texto para que el título diga qué pasa.
        title = f"{title}: {description[:120]}"
    if not title:
        return None
    period = raw.get("periodo") or raw.get("period") or raw.get("activePeriod") or {}
    if isinstance(period, list):
        period = period[0] if period else {}
    starts = _first(raw, "start", "startDate", "start_date", "from", "desde", "inicio", "date", "fecha", "published")
    ends = _first(raw, "end", "endDate", "end_date", "to", "hasta", "fin")
    if isinstance(period, dict):
        starts = starts or _first(period, "start", "inicio", "desde", "from")
        ends = ends or _first(period, "end", "fin", "hasta", "to")
    base_id = _first(raw, "id", "uuid", "code", "codigo")
    # Con id de la fuente, el id no depende del feed: /incidents y /service-alerts de Trenalia
    # repiten muchos avisos con el mismo id y así se guardan una sola vez.
    incident_id = hashlib.sha1(
        (f"id|{base_id}" if base_id else f"{raw.get('_feed', '')}|{title}{description[:200]}").encode()
    ).hexdigest()[:16]
    return {
        "incident_id": incident_id,
        "kind": clean_text(_first(raw, "kind", "type", "tipo", "category", "categoria", "effect", "cause") or raw.get("_feed"), 40) or None,
        "title": title,
        "description": description or None,
        "lines": _names(_first(raw, "lines", "líneas", "lineas", "line", "linea", "routes", "routeIds")),
        "stations": _names(_first(raw, "stations", "estaciones", "station", "estacion", "affectedStations", "stops")),
        "starts_at": parse_ts(starts),
        "ends_at": parse_ts(ends),
    }
