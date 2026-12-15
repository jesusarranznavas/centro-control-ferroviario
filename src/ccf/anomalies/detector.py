"""Detección de situaciones relevantes en la red."""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from ccf.config import settings
from ccf.text import fold

SEVERITY_ORDER = ["baja", "media", "alta", "critica"]
DELAYED_MIN = 5  # criterio habitual de puntualidad: 5 min o más es retraso
ZONE_RADIUS_KM = 25.0


@dataclass(frozen=True)
class Thresholds:
    delay_alert_min: int = settings.delay_alert_min
    delay_severe_min: int = settings.delay_severe_min
    delay_critical_min: int = settings.delay_critical_min
    anomaly_z: float = settings.anomaly_z
    baseline_min_samples: int = settings.baseline_min_samples
    propagation_min_trains: int = settings.propagation_min_trains
    propagation_delay_min: int = settings.propagation_delay_min
    incident_min_services: int = settings.incident_min_services
    network_delayed_share: float = settings.network_delayed_share


def _id(*parts: object) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def norm(text: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", fold(text)).strip()


def severity_for_delay(delay: float, t: Thresholds) -> str:
    if delay >= t.delay_critical_min:
        return "critica"
    if delay >= t.delay_severe_min:
        return "alta"
    return "media"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def build_baseline(history: pd.DataFrame, exclude_after: datetime | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Mediana y MAD del retraso máximo diario, por tren y por producto."""
    h = history.copy()
    if not h.empty:
        h["snapshot_ts"] = pd.to_datetime(h["snapshot_ts"], utc=True)
        if exclude_after is not None:
            h = h[h["snapshot_ts"] < pd.Timestamp(exclude_after)]
    if h.empty:
        empty = pd.DataFrame(columns=["median", "mad", "n"])
        return empty, empty.copy()
    h["day"] = h["snapshot_ts"].dt.date
    daily = h.groupby(["train_code", "product", "day"], dropna=False)["delay_min"].max().reset_index()

    def robust(s: pd.Series) -> pd.Series:
        med = float(s.median())
        mad = float((s - med).abs().median())
        return pd.Series({"median": med, "mad": mad, "n": int(s.size)})

    per_train = daily.groupby("train_code")["delay_min"].apply(robust).unstack()
    per_product = daily.groupby("product", dropna=False)["delay_min"].apply(robust).unstack()
    return per_train, per_product


def robust_z(value: float, median: float, mad: float) -> float:
    # 0.6745 hace la MAD comparable a una desviación típica. Suelo de 1 min para no dividir por 0.
    return 0.6745 * (value - median) / max(mad, 1.0)


def detect_anomalous_delays(current: pd.DataFrame, previous: pd.DataFrame, per_train: pd.DataFrame,
                            per_product: pd.DataFrame, t: Thresholds) -> list[dict]:
    alerts = []
    prev_delay = previous.set_index("train_id")["delay_min"].to_dict() if not previous.empty else {}
    for row in current[current["delay_min"] >= t.delay_alert_min].itertuples(index=False):
        base_kind = "tren"
        if row.train_code in per_train.index and per_train.loc[row.train_code, "n"] >= t.baseline_min_samples:
            b = per_train.loc[row.train_code]
        elif row.product in per_product.index and per_product.loc[row.product, "n"] >= t.baseline_min_samples:
            b, base_kind = per_product.loc[row.product], "producto"
        else:
            b, base_kind = None, "sin_historico"

        if b is not None:
            z = robust_z(row.delay_min, float(b["median"]), float(b["mad"]))
            anomalous = z >= t.anomaly_z or row.delay_min >= t.delay_critical_min
        else:  # sin histórico solo se alerta por umbral absoluto
            z = float("nan")
            anomalous = row.delay_min >= t.delay_severe_min
        if not anomalous:
            continue

        before = prev_delay.get(row.train_id)
        trend = None if before is None else round(float(row.delay_min - before), 1)
        day = pd.Timestamp(row.snapshot_ts).date().isoformat()
        route = " → ".join(s for s in (row.origin, row.destination) if s)
        alerts.append({
            "alert_id": _id("retraso", row.train_code, day),
            "kind": "retraso_anomalo",
            "severity": severity_for_delay(row.delay_min, t),
            "title": f"{row.product or 'Tren'} {row.train_code}{f' ({route})' if route else ''}: "
                     f"{int(row.delay_min)} min de retraso",
            "train_codes": [row.train_code],
            "details": {
                "delay_min": float(row.delay_min),
                "baseline": base_kind,
                "baseline_median": None if b is None else float(b["median"]),
                "baseline_mad": None if b is None else float(b["mad"]),
                "baseline_days": None if b is None else int(b["n"]),
                "z_score": None if math.isnan(z) else round(z, 2),
                "trend_min": trend,
                "product": row.product, "origin": row.origin, "destination": row.destination,
                "next_station": row.next_station, "lat": row.lat, "lon": row.lon,
            },
        })
    return alerts


def _clusters(points: pd.DataFrame, radius_km: float) -> list[pd.DataFrame]:
    """Agrupación sencilla por cercanía."""
    remaining = points.sort_values("delay_min", ascending=False).copy()
    groups = []
    while not remaining.empty:
        seed = remaining.iloc[0]
        dist = remaining.apply(lambda r, s=seed: haversine_km(s.lat, s.lon, r.lat, r.lon), axis=1)
        member = dist <= radius_km
        groups.append(remaining[member])
        remaining = remaining[~member]
    return groups


def detect_propagation(current: pd.DataFrame, previous: pd.DataFrame, t: Thresholds) -> list[dict]:
    delayed = current[current["delay_min"] >= t.propagation_delay_min]
    if len(delayed) < t.propagation_min_trains:
        return []
    prev = previous.set_index("train_id")["delay_min"].to_dict() if not previous.empty else {}
    alerts = []
    for g in _clusters(delayed, ZONE_RADIUS_KM):
        if len(g) < t.propagation_min_trains:
            continue
        before = g["train_id"].map(prev)
        seen = before.notna()
        growth = float((g.loc[seen, "delay_min"] - before[seen]).mean()) if seen.any() else 0.0
        # Trenes que hace 15 min no estaban (o no iban con retraso) y ahora sí.
        newly_delayed = int((~seen).sum() + (before[seen] < t.propagation_delay_min).sum())
        worsening = growth >= 3 or newly_delayed >= 1 or not prev
        if not worsening and len(g) < 2 * t.propagation_min_trains:
            continue
        zone = g["next_station"].dropna().mode()
        zone_name = zone.iloc[0] if not zone.empty else "zona sin nombre"
        lat, lon = float(g["lat"].mean()), float(g["lon"].mean())
        severe = len(g) >= 2 * t.propagation_min_trains or g["delay_min"].median() >= t.delay_severe_min
        alerts.append({
            "alert_id": _id("propagacion", round(lat * 2) / 2, round(lon * 2) / 2),
            "kind": "propagacion",
            "severity": "alta" if severe else "media",
            "title": f"{len(g)} trenes con retraso en el entorno de {zone_name}"
                     + (" (empeorando)" if worsening and prev else ""),
            "train_codes": g["train_code"].tolist(),
            "details": {
                "zone": zone_name, "lat": lat, "lon": lon, "radius_km": ZONE_RADIUS_KM,
                "n_trains": int(len(g)), "median_delay": float(g["delay_min"].median()),
                "max_delay": float(g["delay_min"].max()), "mean_growth_min": round(growth, 1),
                "newly_delayed": newly_delayed,
                "products": sorted(g["product"].dropna().unique().tolist()),
            },
        })
    return alerts


NON_OPERATIONAL_KINDS = {"access", "accesibilidad"}
INFORMATIVE_KINDS = {"info"}
_CITY_PREFIXES = {"madrid", "barcelona", "valencia", "sevilla", "zaragoza", "malaga", "bilbao", "alicante", "cordoba"}


def station_keys(name: str | None) -> set[str]:
    """Formas en que una estación puede aparecer en el texto de una incidencia."""
    n = norm(name)
    if len(n) < 4:
        return set()
    keys = {n}
    parts = [norm(p) for p in re.split(r"[-/–]| - ", str(name)) if norm(p)]
    for i, p in enumerate(parts):
        if len(p) >= 5 and not (i == 0 and len(parts) > 1 and p in _CITY_PREFIXES):
            keys.add(p)
    for p in list(keys):
        for prefix in ("puerta de ", "estacion de "):
            if p.startswith(prefix) and len(p) > len(prefix) + 4:
                keys.add(p[len(prefix):])
    return keys


def _mentions(text: str, key: str) -> bool:
    return re.search(rf"\b{re.escape(key)}\b", text) is not None


def detect_incident_impact(current: pd.DataFrame, incidents: list[dict], t: Thresholds) -> list[dict]:
    alerts = []
    if current.empty:
        return []
    station_cols = ["origin", "destination", "next_station"]
    seen_texts: set[str] = set()
    for inc in incidents:
        # Avisos de accesibilidad (ascensores, escaleras) no afectan a la circulación.
        if norm(inc.get("kind")) in NON_OPERATIONAL_KINDS:
            continue
        # Rodalies publica el mismo aviso una vez por línea (R2, R13, R14...): una sola alerta.
        text_key = norm(inc.get("description") or inc.get("title"))[:300]
        if text_key in seen_texts:
            continue
        seen_texts.add(text_key)
        text = norm(" ".join(str(inc.get(k) or "") for k in ("title", "description", "stations")))
        if not text:
            continue
        # Solo se asocia por estación. Las líneas de Cercanías se repiten entre núcleos
        # (hay una C1 en Madrid, Sevilla, Valencia...), así que la línea sola no basta.
        affected = []
        for row in current.itertuples(index=False):
            matched = {getattr(row, c) for c in station_cols if any(_mentions(text, k) for k in station_keys(getattr(row, c)))}
            if matched:
                affected.append((row, sorted(m for m in matched if m)))
        # Trenes del mismo corredor (origen-destino) que ya han pasado por la zona afectada
        # y arrastran el retraso: no se citan en el texto, pero también están afectados.
        corridors = {(r.origin, r.destination) for r, _ in affected}
        ids = {r.train_id for r, _ in affected}
        for row in current.itertuples(index=False):
            if (row.origin, row.destination) in corridors and row.train_id not in ids \
                    and row.delay_min >= t.propagation_delay_min:
                affected.append((row, []))
        if len(affected) < t.incident_min_services:
            continue
        delays = [float(r.delay_min) for r, _ in affected]
        if max(delays) < DELAYED_MIN:
            severity = "baja"  # hay servicios en la zona, pero de momento circulan en hora
        elif max(delays) >= t.delay_severe_min or len(affected) >= 5:
            severity = "alta"
        else:
            severity = "media"
        if norm(inc.get("kind")) in INFORMATIVE_KINDS and severity == "alta":
            severity = "media"  # aviso informativo (horarios, títulos de viaje...): no es una incidencia en curso
        alerts.append({
            # El id sale del texto, no del aviso: el mismo aviso repetido por línea es la misma alerta.
            "alert_id": _id("incidencia", text_key),
            "kind": "incidencia_multiservicio",
            "severity": severity,
            "title": f"Incidencia que afecta a {len(affected)} servicios: {inc['title'][:120]}",
            "train_codes": [r.train_code for r, _ in affected],
            "details": {
                "incident_id": inc["incident_id"], "incident_title": inc["title"],
                "incident_source": inc.get("source"),
                "services": int(len(affected)), "mean_delay": round(float(np.mean(delays)), 1),
                "max_delay": max(delays),
                "matched_stations": sorted({s for _, ms in affected for s in ms})[:10],
                "trains": [{"train_code": r.train_code, "product": r.product, "delay_min": float(r.delay_min),
                            "origin": r.origin, "destination": r.destination} for r, _ in affected[:15]],
            },
        })
    return alerts


def detect_network_degradation(current: pd.DataFrame, t: Thresholds, min_trains: int = 20) -> list[dict]:
    alerts = []
    for service, g in current.groupby("service"):
        if len(g) < min_trains:
            continue
        share = float((g["delay_min"] >= DELAYED_MIN).mean())
        if share < t.network_delayed_share:
            continue
        label = "larga y media distancia" if service == "ld" else "Cercanías"
        alerts.append({
            "alert_id": _id("red", service, pd.Timestamp(g["snapshot_ts"].iloc[0]).date()),
            "kind": "degradacion_red",
            "severity": "alta" if share >= t.network_delayed_share * 1.5 else "media",
            "title": f"{share:.0%} de los trenes de {label} circulan con 5+ min de retraso",
            "train_codes": [],
            "details": {"service": service, "n_trains": int(len(g)), "delayed_share": round(share, 3),
                        "mean_delay": round(float(g["delay_min"].mean()), 1)},
        })
    return alerts


def detect_all(current: pd.DataFrame, previous: pd.DataFrame, history: pd.DataFrame,
               incidents: list[dict], t: Thresholds | None = None) -> list[dict]:
    t = t or Thresholds()
    if current.empty:
        return []
    # Un texto que falta llega como NaN, y NaN no se puede guardar en una columna JSON de Postgres.
    current = current.copy()
    for col in ("product", "line", "origin", "destination", "next_station"):
        if col in current:
            current[col] = current[col].astype(object).where(current[col].notna(), None)
    snapshot = pd.to_datetime(current["snapshot_ts"], utc=True).min()
    per_train, per_product = build_baseline(history, exclude_after=snapshot - pd.Timedelta(minutes=30))
    grouped = detect_incident_impact(current, incidents, t) + detect_propagation(current, previous, t)
    individual = detect_anomalous_delays(current, previous, per_train, per_product, t)

    # Evitar la fatiga de alertas: si un tren ya forma parte de una alerta de grupo
    # (incidencia o propagación), su alerta individual se absorbe salvo que sea crítica.
    covered = {code for a in grouped for code in a["train_codes"]}
    kept = [a for a in individual if a["train_codes"][0] not in covered or a["severity"] == "critica"]
    for g in grouped:
        g["details"]["absorbed_individual_alerts"] = sum(
            1 for a in individual if a["train_codes"][0] in g["train_codes"] and a not in kept)

    alerts = _dedupe(grouped + kept + detect_network_degradation(current, t))
    alerts.sort(key=lambda a: SEVERITY_ORDER.index(a["severity"]), reverse=True)
    return alerts


def _dedupe(alerts: list[dict]) -> list[dict]:
    """Si dos grupos cercanos comparten id, se queda el que tiene más trenes."""
    best: dict[str, dict] = {}
    for a in alerts:
        prev = best.get(a["alert_id"])
        if prev is None or len(a["train_codes"]) > len(prev["train_codes"]):
            best[a["alert_id"]] = a
    return list(best.values())


def network_summary(df: pd.DataFrame) -> dict:
    """KPIs de la red para el panel y para las métricas del dato."""
    out: dict = {"total": int(len(df)), "by_service": {}}
    for service, g in df.groupby("service"):
        d = g["delay_min"]
        late = int((d >= DELAYED_MIN).sum())
        out["by_service"][service] = {"trains": int(len(g)), "delayed": late, "delayed_share": round(late / len(g), 3),
                                      "mean_delay": round(float(d.mean()), 2), "p90_delay": round(float(d.quantile(0.9)), 1)}
    return out
