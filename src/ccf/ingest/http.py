"""Cliente HTTP respetuoso con las fuentes públicas."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from ccf.config import settings
from ccf.logging_setup import log_event
from ccf.metrics import HTTP_RETRIES, INGEST_LATENCY

log = logging.getLogger(__name__)
MAX_RETRY_AFTER_S = 60


class SourceError(RuntimeError):
    """La fuente no respondió correctamente tras los reintentos."""


@dataclass
class FetchResult:
    data: Any
    not_modified: bool = False


@dataclass
class SourceClient:
    name: str
    base_url: str
    client: httpx.Client | None = None
    max_retries: int = settings.http_max_retries
    sleep: Any = time.sleep  # inyectable para los tests
    _etags: dict[str, str] = field(default_factory=dict)
    _cache: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = httpx.Client(
                base_url=self.base_url,
                timeout=settings.http_timeout_s,
                headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
                follow_redirects=True,
            )

    def get_json(self, path: str, params: dict | None = None) -> FetchResult:
        key = f"{path}?{sorted((params or {}).items())}"
        headers = {"If-None-Match": self._etags[key]} if key in self._etags else {}
        last_error = ""
        for attempt in range(self.max_retries + 1):
            start = time.perf_counter()
            try:
                resp = self.client.get(path, params=params, headers=headers)
            except httpx.TransportError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                HTTP_RETRIES.labels(self.name, "network").inc()
                self.sleep(min(2 ** attempt, 30))
                continue
            finally:
                INGEST_LATENCY.labels(self.name).observe(time.perf_counter() - start)

            if resp.status_code == 304 and key in self._cache:
                return FetchResult(self._cache[key], not_modified=True)
            if resp.status_code in (429, 503):
                wait = _retry_after(resp, default=2 ** (attempt + 1))
                HTTP_RETRIES.labels(self.name, str(resp.status_code)).inc()
                log_event(log, "fuente limitada, esperando", level=logging.WARNING,
                          source=self.name, status=resp.status_code, wait_s=wait, path=path)
                last_error = f"HTTP {resp.status_code}"
                self.sleep(wait)
                continue
            if resp.status_code >= 500:
                HTTP_RETRIES.labels(self.name, "5xx").inc()
                last_error = f"HTTP {resp.status_code}"
                self.sleep(min(2 ** attempt, 30))
                continue
            if resp.status_code >= 400:
                # 4xx distinto de 429: reintentar no lo arreglaría.
                raise SourceError(f"{self.name} {path}: HTTP {resp.status_code} {_problem_detail(resp)}")

            data = resp.json()
            if etag := resp.headers.get("ETag"):
                self._etags[key] = etag
                self._cache[key] = data
            return FetchResult(data)
        raise SourceError(f"{self.name} {path}: sin respuesta válida tras {self.max_retries + 1} intentos ({last_error})")


def _retry_after(resp: httpx.Response, default: float) -> float:
    try:
        return min(float(resp.headers.get("Retry-After", default)), MAX_RETRY_AFTER_S)
    except ValueError:
        return min(default, MAX_RETRY_AFTER_S)


def _problem_detail(resp: httpx.Response) -> str:
    """RadarDeTrenes devuelve errores RFC 9457 (application/problem+json) con 'detail' y 'hint'."""
    try:
        body = resp.json()
        return " ".join(str(body.get(k, "")) for k in ("title", "detail", "hint")).strip()
    except ValueError:
        return resp.text[:200]
