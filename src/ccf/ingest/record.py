"""Graba instantáneas reales de las APIs en data/sample para usarlas después en modo offline."""
from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime

from ccf.config import settings
from ccf.ingest.http import SourceError
from ccf.ingest.sources import RadarDeTrenes, Trenalia


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshots", type=int, default=10)
    parser.add_argument("--every", type=int, default=60, help="Segundos entre instantáneas (mínimo 30)")
    args = parser.parse_args()

    out = settings.sample_dir
    out.mkdir(parents=True, exist_ok=True)
    radar, trenalia = RadarDeTrenes(), Trenalia()

    try:
        incidents = trenalia.fetch_incidents()
        (out / "incidents.json").write_text(json.dumps({"incidents": incidents}, ensure_ascii=False, indent=1), "utf-8")
        print(f"Incidencias guardadas: {len(incidents)}")
    except SourceError as exc:
        print(f"Aviso: no se pudieron leer incidencias ({exc})")

    for i in range(args.snapshots):
        snap = {"recorded_at": datetime.now(UTC).isoformat()}
        for service in settings.fleet_types:
            snap[service] = radar.fetch_fleet(service)
        path = out / f"fleet_{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(snap, ensure_ascii=False), "utf-8")
        print(f"[{i + 1}/{args.snapshots}] {path.name}: " + ", ".join(f"{s}={len(snap[s])}" for s in settings.fleet_types))
        if i < args.snapshots - 1:
            time.sleep(max(args.every, 30))


if __name__ == "__main__":
    main()
