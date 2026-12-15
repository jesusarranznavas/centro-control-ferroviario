"""Estado de las fuentes de datos, atribución y enlaces a la monitorización."""
from __future__ import annotations

import os

import streamlit as st

from ccf.ui import client, theme
from ccf.ui.theme import Fig, esc, num

SOURCE_LABEL = {
    "radardetrenes:ld": ("RadarDeTrenes", "Posiciones de larga y media distancia"),
    "radardetrenes:commuter": ("RadarDeTrenes", "Posiciones de Cercanías"),
    "trenalia:incidencias": ("Trenalia", "Avisos publicados por el operador"),
}

try:
    s = client.summary()
    health = client.health()
except client.ApiError as exc:
    theme.masthead(None, "Fuentes y sistema")
    theme.headline("No hay conexión con el servicio de datos")
    st.error(str(exc))
    st.stop()

theme.masthead(s.get("last_snapshot"), "Fuentes y sistema")
sources = s.get("sources", [])
failing = [x for x in sources if not x.get("ok")]
mode = "en vivo" if health.get("data_mode") == "live" else "sin conexión (datos de ejemplo)"
if not sources:
    title = "Todavía no se ha ejecutado ninguna ingesta"
elif failing:
    title = f"{len(failing)} de {len(sources)} fuentes fallaron en la última ingesta"
else:
    title = f"Las {len(sources)} fuentes de datos responden con normalidad"
theme.headline(title, f"Modo de datos: <b>{esc(mode)}</b>. La ingesta se repite cada minuto y cada fuente se valida "
                      "antes de guardarse.")

lat = [x["latency_ms"] for x in sources if x.get("latency_ms") is not None]
theme.figures([
    Fig("Fuentes operativas", f"{len(sources) - len(failing)}/{len(sources)}", red=bool(failing)),
    Fig("Registros en el último ciclo", str(sum(x.get("records") or 0 for x in sources))),
    Fig("Latencia media de las fuentes", str(round(sum(lat) / len(lat))) if lat else "0", "ms"),
    Fig("Antigüedad del dato", num(health.get("data_age_min") or 0, 1), "min",
        (health.get("data_age_min") or 0) > 5),
], animate=not st.session_state.get("sys_seen"))
st.session_state.sys_seen = True

theme.section("Última ingesta por fuente")
if not sources:
    st.caption("Arranca el worker: `python -m ccf.ingest.worker`.")
else:
    rows = "".join(
        f"<tr><td><b>{esc(SOURCE_LABEL.get(x['source'], (x['source'], ''))[0])}</b><br>"
        f"<span class='note'>{esc(SOURCE_LABEL.get(x['source'], ('', ''))[1])}</span></td>"
        f"<td class='{'ok' if x.get('ok') else 'bad'}'>{'Correcta' if x.get('ok') else 'Con errores'}</td>"
        f"<td>{x.get('records') or 0}</td><td>{x.get('latency_ms') or '—'} ms</td>"
        f"<td>{esc(theme.clock(x.get('ts')))} h</td><td class='note'>{esc(x.get('error') or '')}</td></tr>"
        for x in sources)
    st.html("<div style='overflow-x:auto'><table class='tbl'><tr><th>Fuente</th><th>Estado</th><th>Registros</th>"
            f"<th>Latencia</th><th>Hora</th><th>Error</th></tr>{rows}</table></div>")

grafana = os.getenv("GRAFANA_URL", "http://localhost:3000")
prom = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
# En Docker API_URL es la dirección interna (http://api:8000), que el navegador no puede abrir.
api = os.getenv("API_PUBLIC_URL", client.API_URL)
theme.section("Monitorización", "Se abre en una pestaña nueva")
links = [
    ("Grafana", "Paneles del sistema y del dato de la red", grafana),
    ("Prometheus", "Consulta directa de las métricas", prom),
    ("Métricas de la API", "Formato de exposición de Prometheus", f"{api}/metrics"),
    ("Documentación de la API", "OpenAPI interactiva de FastAPI", f"{api}/docs"),
]
st.html('<div class="links">' + "".join(
    f'<a href="{esc(url)}" target="_blank" rel="noopener"><span><b>{esc(t)}</b> · {esc(d)}</span>'
    f'<span class="u">{esc(url)} →</span></a>' for t, d, url in links) + "</div>")

theme.section("Atribución y condiciones de uso")
st.html("".join(f'<p class="stand" style="font-size:1rem">{esc(a)}</p>' for a in s["attribution"])
        + '<p class="stand" style="font-size:1rem;margin-top:.8rem">Los datos proceden de fuentes públicas y no '
          "oficiales. Son orientativos y pueden llegar con retraso o incompletos. Esta herramienta es un proyecto "
          "académico de apoyo y no sustituye a ningún sistema de seguridad ferroviaria.</p>")

theme.footer()
