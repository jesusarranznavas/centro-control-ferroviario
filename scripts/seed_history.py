"""Rellena la base de datos con 14 días de histórico SINTÉTICO para los trenes de la muestra."""
from __future__ import annotations

import json
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ccf.config import settings  # noqa: E402
from ccf.storage import db  # noqa: E402

random.seed(7)


def main() -> None:
    files = sorted(settings.sample_dir.glob("fleet_*.json"))
    if not files:
        raise SystemExit("Primero genera la muestra: python scripts/make_sample.py")
    snap = json.loads(files[0].read_text("utf-8"))
    rows = []
    today = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0)
    for service in ("ld", "commuter"):
        for t in snap.get(service, []):
            if not t.get("trainCode"):
                continue
            for d in range(1, 15):
                usual = random.choice([0, 0, 1, 2, 3, 4, 5]) if service == "ld" else random.choice([0, 0, 1, 2])
                if t.get("productName") == "Media Distancia":
                    usual += random.choice([5, 8, 12])  # trenes con retraso crónico: no deben saltar
                rows.append({
                    "snapshot_ts": today - timedelta(days=d), "source": "seed", "service": service,
                    "train_id": t["id"], "train_code": t["trainCode"], "product": t.get("productName"),
                    "line": t.get("line"), "origin": t.get("originName"), "destination": t.get("destinationName"),
                    "next_station": t.get("nextStationName"),
                    "lat": t["latitude"], "lon": t["longitude"], "delay_min": float(usual), "speed_kmh": None,
                    "position_estimated": False, "observed_at": today - timedelta(days=d),
                })
    engine = db.get_engine()
    with engine.begin() as con:  # idempotente: se puede ejecutar en cada arranque
        con.execute(db.train_positions.delete().where(db.train_positions.c.source == "seed"))
    n = db.save_positions(engine, pd.DataFrame(rows))
    print(f"Histórico sintético insertado: {n} registros (14 días)")


if __name__ == "__main__":
    main()
