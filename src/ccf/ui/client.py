"""Cliente de la API para la interfaz."""
from __future__ import annotations

import json
import os
from collections.abc import Iterator

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")


class ApiError(RuntimeError):
    pass


def _check(resp: httpx.Response) -> None:
    if resp.status_code >= 400:
        resp.read()
        raise ApiError(f"Error {resp.status_code}: {resp.text[:200]}")


def _request(method: str, path: str, timeout: float = 15, **kw) -> dict:
    try:
        resp = httpx.request(method, f"{API_URL}{path}", timeout=timeout, **kw)
    except httpx.TransportError as exc:
        raise ApiError(f"No se puede conectar con la API en {API_URL} ({type(exc).__name__}).") from exc
    _check(resp)
    return resp.json()


@st.cache_data(ttl=15, show_spinner=False)
def health() -> dict:
    return _request("GET", "/health")


@st.cache_data(ttl=15, show_spinner=False)
def summary() -> dict:
    return _request("GET", "/api/v1/network/summary")


@st.cache_data(ttl=15, show_spinner=False)
def trains() -> dict:
    return _request("GET", "/api/v1/trains")


@st.cache_data(ttl=15, show_spinner=False)
def alerts() -> list[dict]:
    return _request("GET", "/api/v1/alerts")["alerts"]


@st.cache_data(ttl=30, show_spinner=False)
def incidents() -> dict:
    return _request("GET", "/api/v1/incidents")


def review(alert_id: str, status: str) -> dict:
    alerts.clear()
    return _request("POST", f"/api/v1/alerts/{alert_id}/review", json={"status": status})


def analyze(alert_id: str) -> dict:
    return _request("POST", f"/api/v1/alerts/{alert_id}/analysis", timeout=180)

def chat_stream(message: str, conversation_id: str) -> Iterator[dict]:
    """Eventos del agente según va trabajando; el último es la respuesta (type "final")."""
    try:
        with httpx.stream("POST", f"{API_URL}/api/v1/chat", timeout=httpx.Timeout(15, read=300),
                          json={"message": message, "session_id": conversation_id}) as resp:
            _check(resp)
            for line in resp.iter_lines():
                if line.strip():
                    yield json.loads(line)
    except httpx.TransportError as exc:
        raise ApiError(f"No se puede conectar con la API en {API_URL} ({type(exc).__name__}).") from exc


def conversations() -> list[dict]:
    return _request("GET", "/api/v1/conversations")["conversations"]


def conversation(conversation_id: str) -> list[dict]:
    return _request("GET", f"/api/v1/conversations/{conversation_id}")["messages"]


def rename_conversation(conversation_id: str, title: str) -> None:
    _request("PATCH", f"/api/v1/conversations/{conversation_id}", json={"title": title})


def delete_conversation(conversation_id: str) -> None:
    _request("DELETE", f"/api/v1/conversations/{conversation_id}")
