"""Worker de ingesta."""
from __future__ import annotations

import argparse
import logging
import signal
import time

from prometheus_client import start_http_server

from ccf.config import settings
from ccf.ingest.pipeline import ingest_fleet, ingest_incidents, run_detection
from ccf.ingest.sources import OfflineReplay, RadarDeTrenes, Trenalia
from ccf.logging_setup import log_event, setup_logging
from ccf.storage import db

log = logging.getLogger("ccf.worker")
_running = True


def _stop(*_):
    global _running
    _running = False


def build_sources():
    if settings.data_mode == "offline":
        replay = OfflineReplay()
        return replay, replay
    return RadarDeTrenes(), Trenalia()


def run_cycle(engine, fleet_src, incident_src, with_incidents: bool) -> None:
    if with_incidents:
        ingest_incidents(engine, incident_src)
    ingest_fleet(engine, fleet_src)
    run_detection(engine)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Ejecuta un único ciclo y termina")
    args = parser.parse_args()

    setup_logging(settings.log_level)
    engine = db.get_engine()
    fleet_src, incident_src = build_sources()
    log_event(log, "worker iniciado", mode=settings.data_mode, poll_s=settings.poll_interval_s)

    if args.once:
        run_cycle(engine, fleet_src, incident_src, with_incidents=True)
        return

    start_http_server(settings.worker_metrics_port)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    last_incidents = float("-inf")
    last_purge = float("-inf")
    while _running:
        cycle_start = time.monotonic()
        due_incidents = cycle_start - last_incidents >= settings.incidents_interval_s
        try:
            run_cycle(engine, fleet_src, incident_src, with_incidents=due_incidents)
            if due_incidents:
                last_incidents = cycle_start
            if cycle_start - last_purge > 3600:
                db.purge_old(engine, settings.retention_days)
                last_purge = cycle_start
        except Exception as exc:  # el worker no debe morir por un ciclo fallido
            log_event(log, "ciclo fallido", level=logging.ERROR, error=repr(exc))
        # Espera hasta el siguiente ciclo, comprobando a menudo si hay que parar.
        while _running and time.monotonic() - cycle_start < settings.poll_interval_s:
            time.sleep(1)
    log_event(log, "worker detenido")


if __name__ == "__main__":
    main()
