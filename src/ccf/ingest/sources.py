"""Fuentes de datos ferroviarios."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any, Protocol

from ccf.config import settings
from ccf.ingest.http import SourceClient

RADAR_ATTRIBUTION = "Datos: Renfe y ADIF, vía RadarDeTrenes (radardetrenes.com). Cartografía © OpenStreetMap."
TRENALIA_ATTRIBUTION = "Trenalia (trenalia.org), a partir de datos públicos de Renfe y ADIF. CC BY 4.0"


class FleetSource(Protocol):
    name: str

    def fetch_fleet(self, service: str) -> list[dict]: ...


class IncidentSource(Protocol):
    name: str

    def fetch_incidents(self) -> list[dict]: ...


class RadarDeTrenes:
    name = "radardetrenes"

    def __init__(self, client: SourceClient | None = None) -> None:
        self.client = client or SourceClient(self.name, settings.radar_base_url)

    def fetch_fleet(self, service: str) -> list[dict]:
        res = self.client.get_json("/fleet", params={"type": service})
        return list(res.data.get("trains", [])) if isinstance(res.data, dict) else []


class Trenalia:
    name = "trenalia"

    def __init__(self, client: SourceClient | None = None) -> None:
        self.client = client or SourceClient(self.name, settings.trenalia_base_url)

    def _items(self, path: str, params: dict | None = None) -> list[dict]:
        return extract_items(self.client.get_json(path, params=params).data)

    def fetch_incidents(self) -> list[dict]:
        """Incidencias de ADIF (/incidents) y avisos de Cercanías (/service-alerts)."""
        items = [{**i, "_feed": "adif"} for i in self._items("/incidents")]
        items += [{**i, "_feed": "cercanias"} for i in self._items("/service-alerts")]
        return items


def extract_items(data: Any) -> list[dict]:
    """El esquema OpenAPI de Trenalia no detalla todas las respuestas."""
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("incidents", "items", "alerts", "data", "results", "serviceAlerts", "avisos", "incidencias"):
        if isinstance(data.get(key), list):
            return [d for d in data[key] if isinstance(d, dict)]
    lists = [v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
    return lists[0] if lists else []


class OfflineReplay:
    """Reproduce, en bucle, instantáneas grabadas con `ccf-record` (o la muestra incluida)."""

    name = "offline"

    def __init__(self, sample_dir: Path | None = None) -> None:
        self.dir = Path(sample_dir or settings.sample_dir)
        self.fleet_files = sorted(self.dir.glob("fleet_*.json"))
        if not self.fleet_files:
            raise FileNotFoundError(f"No hay instantáneas en {self.dir}. Ejecuta scripts/make_sample.py o ccf-record.")
        self._counter = count()
        self._current: dict[str, Any] | None = None

    def _next_snapshot(self) -> dict[str, Any]:
        path = self.fleet_files[next(self._counter) % len(self.fleet_files)]
        return json.loads(path.read_text(encoding="utf-8"))

    def fetch_fleet(self, service: str) -> list[dict]:
        # Una instantánea nueva por ciclo (la primera llamada del ciclo es la de 'ld').
        if self._current is None or service == settings.fleet_types[0]:
            self._current = self._next_snapshot()
        now = datetime.now(UTC).isoformat()
        return [{**t, "timestamp": now} for t in self._current.get(service, [])]

    def fetch_incidents(self) -> list[dict]:
        path = self.dir / "incidents.json"
        return extract_items(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else []
