"""Configuración central."""
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Modo de datos
    # live: consulta las APIs públicas. offline: reproduce instantáneas de data/sample.
    data_mode: Literal["live", "offline"] = "live"
    sample_dir: Path = ROOT_DIR / "data" / "sample"

    # Almacenamiento
    database_url: str = f"sqlite:///{ROOT_DIR / 'data' / 'ccf.db'}"
    history_days: int = 14  # cuánto histórico se usa como línea base de retrasos
    retention_days: int = 30  # las posiciones más antiguas se borran

    # Fuentes de datos
    radar_base_url: str = "https://radardetrenes.com/api/v1"
    trenalia_base_url: str = "https://trenalia.org/api/v1"
    fleet_types: list[str] = ["ld", "commuter"]
    http_timeout_s: float = 20.0
    http_max_retries: int = 3
    user_agent: str = "centro-control-ferroviario/0.1 (proyecto academico)"
    poll_interval_s: int = 60  # /fleet admite 10 peticiones/min por IP: 60 s va sobrado
    incidents_interval_s: int = 180
    stale_after_min: int = 20  # posiciones más antiguas que esto se descartan

    # Detección de anomalías
    delay_alert_min: int = 15  # por debajo de este retraso no se alerta nunca
    delay_severe_min: int = 30
    delay_critical_min: int = 60
    anomaly_z: float = 3.5  # z-score robusto (mediana/MAD) a partir del cual es anómalo
    baseline_min_samples: int = 5
    propagation_min_trains: int = 3
    propagation_delay_min: int = 10
    incident_min_services: int = 2
    network_delayed_share: float = 0.30

    # LLM, embeddings y RAG
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen3:8b"
    llm_temperature: float = 0.0
    llm_timeout_s: float = 120.0
    agent_recursion_limit: int = 12  # tope de pasos del bucle del agente
    embed_backend: Literal["ollama", "hash"] = "ollama"
    embed_model: str = "bge-m3"
    docs_dir: Path = ROOT_DIR / "docs_rag"
    chroma_dir: Path = ROOT_DIR / "data" / "chroma"
    chroma_collection: str = "procedimientos"
    rag_top_k: int = 4
    rag_max_distance: float = 0.75  # distancia coseno máxima para aceptar un fragmento
    chunk_size: int = 1200
    chunk_overlap: int = 150

    # Guardrails
    guardrails: bool = True
    max_question_chars: int = 800

    # Servicios
    worker_metrics_port: int = 9101
    log_level: str = "INFO"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8501"])


settings = Settings()
