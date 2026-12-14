"""Constructores de datos de prueba."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd


def train(code: str, delay: float, lat: float = 40.0, lon: float = -3.7, product: str = "AVE",
          origin: str = "Madrid-Puerta de Atocha", destination: str = "Sevilla-Santa Justa",
          next_station: str = "Ciudad Real", service: str = "ld", ts: datetime | None = None) -> dict:
    ts = ts or datetime.now(UTC)
    return {
        "snapshot_ts": ts, "source": "test", "service": service, "train_id": f"{service}-{code}",
        "train_code": code, "product": product, "line": None, "origin": origin, "destination": destination,
        "next_station": next_station, "lat": lat, "lon": lon,
        "delay_min": float(delay), "speed_kmh": 200.0, "position_estimated": False, "observed_at": ts,
    }


def frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def history_for(code: str, delays: list[float], product: str = "AVE") -> list[dict]:
    """Un registro por día pasado con el retraso indicado."""
    now = datetime.now(UTC)
    return [train(code, d, product=product, ts=now - timedelta(days=i + 1)) for i, d in enumerate(delays)]


def radar_raw(code: str = "02111", delay: int = 5, lat: float = 39.0, lon: float = -3.9, **extra) -> dict:
    """Un tren con el formato real de RadarDeTrenes /fleet."""
    return {
        "id": f"ld-{code}", "trainCode": code, "type": "ld", "latitude": lat, "longitude": lon,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "originName": "Madrid - Atocha Cercanías", "destinationName": "Ciudad Real",
        "nextStationName": "Ciudad Real", "nextStationCode": "37200", "productName": "Media Distancia",
        "delayMinutes": delay, "accessible": False, "fixSource": "gps", "speed": 80, **extra,
    }
