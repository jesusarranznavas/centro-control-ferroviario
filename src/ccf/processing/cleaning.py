"""Limpieza y validación de las posiciones."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

import pandas as pd
import pandera.pandas as pa

from ccf.config import settings

# Caja que cubre la red de Renfe/ADIF (Península). Canarias no tiene red ferroviaria.
LAT_RANGE = (35.8, 43.9)
LON_RANGE = (-9.4, 3.4)
MAX_VALID_DELAY = 720  # más de 12 h de retraso se considera un error del dato

POSITION_COLUMNS = [
    "snapshot_ts", "source", "service", "train_id", "train_code", "product", "line", "origin", "destination",
    "next_station", "lat", "lon", "delay_min", "speed_kmh", "position_estimated", "observed_at",
]

positions_schema = pa.DataFrameSchema(
    {
        "train_id": pa.Column(str, pa.Check.str_length(min_value=1)),
        "train_code": pa.Column(str, pa.Check.str_length(min_value=1)),
        "service": pa.Column(str, pa.Check.isin(["ld", "commuter"])),
        "lat": pa.Column(float, pa.Check.in_range(*LAT_RANGE)),
        "lon": pa.Column(float, pa.Check.in_range(*LON_RANGE)),
        "delay_min": pa.Column(float, pa.Check.in_range(0, MAX_VALID_DELAY)),
        "speed_kmh": pa.Column(float, pa.Check.in_range(0, 400), nullable=True),
        "position_estimated": pa.Column(bool),
    },
    unique=["service", "train_id"],
    strict=False,
    coerce=True,
)


def clean_positions(records: list[dict], snapshot_ts: datetime, source: str) -> tuple[pd.DataFrame, Counter]:
    """Devuelve el DataFrame limpio y un contador con los motivos de descarte."""
    dropped: Counter = Counter()
    df = pd.DataFrame.from_records(records)
    if df.empty:
        return pd.DataFrame(columns=POSITION_COLUMNS), dropped

    def drop(mask: pd.Series, reason: str) -> None:
        nonlocal df
        n = int(mask.sum())
        if n:
            dropped[reason] += n
            df = df[~mask]

    drop(df["train_code"].isna() | (df["train_code"].astype(str).str.strip() == ""), "sin_codigo")
    drop(df["lat"].isna() | df["lon"].isna(), "sin_coordenadas")
    drop(~df["lat"].between(*LAT_RANGE) | ~df["lon"].between(*LON_RANGE), "coordenadas_invalidas")
    drop(df["delay_min"].isna(), "sin_retraso")
    drop(df["delay_min"] > MAX_VALID_DELAY, "retraso_imposible")

    # Un adelanto (retraso negativo) no es un problema operativo: se trata como 0.
    df["delay_min"] = df["delay_min"].clip(lower=0)
    # Velocidades absurdas se anulan pero el tren se conserva.
    df.loc[(df["speed_kmh"] < 0) | (df["speed_kmh"] > 400), "speed_kmh"] = None

    if "observed_at" in df:
        observed = pd.to_datetime(df["observed_at"], utc=True, errors="coerce")
        stale = observed < (pd.Timestamp(snapshot_ts) - timedelta(minutes=settings.stale_after_min))
        drop(stale.reindex(df.index, fill_value=False), "obsoleto")

    before = len(df)
    df = df.sort_values("observed_at").drop_duplicates(subset=["service", "train_id"], keep="last")
    if before - len(df):
        dropped["duplicado"] += before - len(df)

    for col in ("origin", "destination", "next_station", "product"):
        df[col] = df[col].astype("string").str.strip()

    df["snapshot_ts"] = snapshot_ts
    df["source"] = source
    df["position_estimated"] = df["position_estimated"].fillna(False).astype(bool)
    df = positions_schema.validate(df.reset_index(drop=True))
    return df[POSITION_COLUMNS], dropped
