# Datos de ejemplo

Los `fleet_sample_*.json` y `incidents.json` son inventados, generados con `scripts/make_sample.py`. Tienen el
mismo formato que RadarDeTrenes y Trenalia y las estaciones y coordenadas son reales, pero los trenes, retrasos
e incidencias no.

Con `python -m ccf.ingest.record` se graban capturas reales (`fleet_AAAAMMDDTHHMMSS.json`). Si solo se quieren
usar esas hay que borrar los `fleet_sample_*.json`.
