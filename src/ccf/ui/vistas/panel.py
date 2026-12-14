"""Panel de estado."""
from __future__ import annotations

from collections import Counter

import altair as alt
import pandas as pd
import pydeck as pdk
import streamlit as st

from ccf.ui import client, theme
from ccf.ui.theme import SEVERITY, Fig, esc, num

SERVICE_NAME = {"ld": "larga y media distancia", "commuter": "Cercanías"}
BASELINE = {"tren": "Historial del tren", "producto": "Media del producto", "sin_historico": "Sin histórico"}
INCIDENT_KIND = {"info": "Información", "access": "Accesibilidad", "bus": "Transporte por carretera", "delay": "Retraso"}

try:
    summary = client.summary()
except client.ApiError as exc:
    theme.masthead(None, "Estado de la red")
    theme.headline("No hay conexión con el servicio de datos")
    st.error(f"{exc}\n\nArranca la API (`uvicorn ccf.api.main:app`) o `docker compose up -d`.")
    st.stop()


# Titular y cifras (se refrescan solos)
@st.fragment(run_every=30)
def overview() -> None:
    s = client.summary()
    net = s["network"]["by_service"]
    ld, cc = net.get("ld", {}), net.get("commuter", {})
    total = ld.get("trains", 0) + cc.get("trains", 0)
    crit = s.get("alerts_by_severity", {}).get("critica", 0)

    theme.masthead(s.get("last_snapshot"), "Estado de la red")
    worst_key = max(("ld", "commuter"), key=lambda k: net.get(k, {}).get("delayed_share", 0))
    worst = net.get(worst_key, {}).get("delayed_share", 0)
    if worst >= 0.25:
        title = f"{round(worst * 10)} de cada 10 trenes de {SERVICE_NAME[worst_key]} circulan con retraso"
    else:
        title = "La red circula con normalidad"
    crit_txt = (f'y <span class="red"><b>{crit} alertas críticas</b></span> pendientes de revisar' if crit
                else "y ninguna alerta crítica pendiente")
    theme.headline(title, (
        f"<b>{total}</b> trenes en circulación. Retraso medio de <b>{num(ld.get('mean_delay', 0), 1)} min</b> en "
        f"larga y media distancia y de <b>{num(cc.get('mean_delay', 0), 1)} min</b> en Cercanías. "
        f"Hay <b>{s['incidents_active']}</b> avisos del operador activos {crit_txt}."))

    first = not st.session_state.get("figs_seen")
    st.session_state.figs_seen = True
    theme.figures([
        Fig("Trenes en circulación", str(total)),
        *(Fig(f"Puntualidad en {name}", str(round((1 - k.get("delayed_share", 1)) * 100)), "%",
              k.get("delayed_share", 0) > 0.4) for name, k in (("larga y media distancia", ld), ("Cercanías", cc))),
        Fig("Retraso en el 10 % más lento de LD/MD", str(round(ld.get("p90_delay", 0))), "min"),
        Fig("Alertas sin revisar", str(s["alerts_open"]), red=crit > 0),
    ], animate=first)
    stale = [x["source"] for x in s.get("sources", []) if not x.get("ok")]
    if stale:
        st.warning(f"Fuentes con errores en la última ingesta: {', '.join(stale)}. Los datos pueden estar incompletos.")


overview()

alerts = client.alerts()
all_trains = pd.DataFrame(client.trains()["trains"])
inc = client.incidents()

theme.ticker([(i.get("description") or i.get("title") or "")[:160] for i in inc["incidents"]
              if i.get("kind") in ("delay", "bus", "info")][:25], "Avisos")

# Mapa y alertas
left, right = st.columns([3, 2], gap="large")

with left:
    theme.section("Situación de la red", f"{len(all_trains)} trenes localizados")
    c1, c2, c3 = st.columns([2.2, 1.4, 1.2], vertical_alignment="center")
    service = c1.segmented_control("Servicio", ["Todos", "LD/MD", "Cercanías"], default="Todos",
                                   label_visibility="collapsed")
    only_delayed = c2.toggle("Solo con retraso", value=False, help="Trenes con 5 minutos o más de retraso")
    heat = c3.toggle("Densidad", value=False, help="Mapa de calor de los retrasos")

    data = all_trains.copy()
    if not data.empty:
        code = {"LD/MD": "ld", "Cercanías": "commuter"}.get(service)
        if code:
            data = data[data["service"] == code]
        if only_delayed:
            data = data[data["delay_min"] >= 5]

    pal = theme.palette()
    dark = theme.is_dark()
    layers = []
    if not data.empty:
        data = data.sort_values("delay_min").assign(
            color=lambda d: d["delay_min"].apply(theme.delay_color),
            radius=lambda d: 1200 + d["delay_min"].clip(upper=60) * 130,
            label=lambda d: d["product"].fillna("") + " " + d["train_code"].astype(str),
            title="",
        )
        if heat:
            layers.append(pdk.Layer("HeatmapLayer", data[data["delay_min"] > 0], get_position="[lon, lat]",
                                    get_weight="delay_min", radius_pixels=50, intensity=1, threshold=0.06,
                                    color_range=[[201, 143, 0, 30], [201, 143, 0, 110], [227, 82, 5, 150],
                                                 [200, 16, 46, 190], [140, 8, 30, 220]]))
        layers.append(pdk.Layer(
            "ScatterplotLayer", data, get_position="[lon, lat]", get_fill_color="color", get_radius="radius",
            radius_min_pixels=2.5, radius_max_pixels=12, pickable=True, stroked=True,
            get_line_color=[14, 15, 17, 230] if dark else [255, 255, 255, 230], line_width_min_pixels=1, auto_highlight=True,
            highlight_color=[232, 232, 227, 255] if dark else [18, 20, 23, 255],
        ))
    zones = pd.DataFrame([{"lat": a["details"]["lat"], "lon": a["details"]["lon"], "title": a["title"], "label": "",
                           "origin": "", "destination": "", "next_station": "", "delay_min": ""}
                          for a in alerts if a["kind"] == "propagacion" and a["details"].get("lat")])
    if not zones.empty:
        layers.append(pdk.Layer("ScatterplotLayer", zones, get_position="[lon, lat]", get_radius=25000,
                                get_fill_color=[200, 16, 46, 22], get_line_color=[200, 16, 46, 220], stroked=True,
                                line_width_min_pixels=1.5, pickable=True))
    st.pydeck_chart(pdk.Deck(
        layers=layers, map_provider="carto", map_style="dark" if dark else "light",
        initial_view_state=pdk.ViewState(latitude=40.0, longitude=-3.7, zoom=5.15),
        tooltip={"html": "<b>{label}</b>{title}<div style='opacity:.75'>{origin} → {destination}</div>"
                         "<div>Próxima parada: {next_station}</div><div>Retraso: <b>{delay_min} min</b></div>",
                 "style": {"background": pal["bg"], "color": pal["ink"], "border": f"1px solid {pal['ink']}",
                           "borderRadius": "0", "fontFamily": "Barlow, sans-serif", "fontSize": "13px",
                           "padding": "8px 10px"}},
    ), height=580)
    st.html(f"""<div class="legend">
      <span><i style="background:{theme.GREY}"></i>En hora o menos de 5 min</span>
      <span><i style="background:{theme.AMBER}"></i>5 a 14 min</span><span><i style="background:{theme.ORANGE}"></i>15 a 29 min</span>
      <span><i style="background:{theme.RED}"></i>30 min o más</span><span><i class="ring"></i>Zona con propagación de retrasos</span>
      </div><div class="note">{esc(' · '.join(summary['attribution']))}</div>""")


def alert_facts(a: dict) -> list[tuple[str, object]]:
    d, k = a["details"], a["kind"]
    if k == "retraso_anomalo":
        return [("Retraso", f"{d.get('delay_min', 0):.0f} min"),
                ("Variación reciente", f"{d['trend_min']:+.0f} min" if d.get("trend_min") is not None else None),
                ("Puntuación z", num(d["z_score"], 1) if d.get("z_score") is not None else None),
                ("Próxima parada", d.get("next_station")),
                ("Referencia histórica", BASELINE.get(d.get("baseline"), d.get("baseline")))]
    if k == "propagacion":
        return [("Zona", d.get("zone")), ("Trenes afectados", d.get("n_trains")),
                ("Retraso mediano", f"{d.get('median_delay', 0):.0f} min"), ("Retraso máximo", f"{d.get('max_delay', 0):.0f} min"),
                ("Crecimiento", f"{d.get('mean_growth_min', 0):+.0f} min"), ("Radio", f"{d.get('radius_km', 0):.0f} km")]
    if k == "incidencia_multiservicio":
        return [("Servicios afectados", d.get("services")), ("Retraso medio", f"{num(d.get('mean_delay', 0), 1)} min"),
                ("Retraso máximo", f"{d.get('max_delay', 0):.0f} min"), ("Fuente", d.get("incident_source"))]
    if k == "degradacion_red":
        return [("Servicio", SERVICE_NAME.get(d.get("service"), d.get("service"))), ("Trenes", d.get("n_trains")),
                ("Con retraso", f"{d.get('delayed_share', 0) * 100:.0f} %"),
                ("Retraso medio", f"{num(d.get('mean_delay', 0), 1)} min")]
    return []


def render_report(rep: dict) -> None:
    r = rep["report"]
    origin = "el modelo de lenguaje" if rep["generated_by"] == "llm" else "una plantilla (modelo no disponible)"
    actions = "".join(f"<li>{esc(x)}</li>" for x in r["acciones_propuestas"])
    sources = f"<h5>Fuentes</h5><p>{esc(' · '.join(r['fuentes']))}</p>" if r["fuentes"] else ""
    st.html(f"""<div class="report">
      <h5>Resumen</h5><p>{esc(r['resumen'])}</p>
      <h5>Causa probable</h5><p>{esc(r['causa_probable'])}</p>
      <h5>Impacto</h5><p>{esc(r['impacto'])}</p>
      <h5>Acciones propuestas, pendientes de validación</h5><ol>{actions}</ol>
      <h5>Procedimiento aplicable</h5><p>{esc(r['procedimiento_aplicable'])} (confianza {esc(r['nivel_confianza'])})</p>
      {sources}<p class="by">Redactado por {origin} en {num(rep['latency_s'], 1)} s.</p></div>""")


with right:
    theme.section("Alertas", "Cada propuesta requiere validación humana")
    theme.severity_split(Counter(a["severity"] for a in alerts if a["status"] == "abierta"))

    f1, f2 = st.columns([3, 2], vertical_alignment="center")
    sev_sel = f1.pills("Gravedad", list(SEVERITY), selection_mode="multi", default=list(SEVERITY),
                       format_func=lambda k: SEVERITY[k][0], label_visibility="collapsed")
    status_sel = f2.segmented_control("Estado", ["Abiertas", "Todas"], default="Abiertas", label_visibility="collapsed")
    shown = [a for a in alerts if a["severity"] in (sev_sel or []) and (status_sel == "Todas" or a["status"] == "abierta")]
    shown.sort(key=lambda a: (SEVERITY.get(a["severity"], ("", "", "", 9))[3], a["status"] != "abierta"))

    with st.container(height=620, border=False):
        if not shown:
            st.caption("No hay alertas que cumplan los filtros seleccionados.")
        for a in shown:
            label, color, _, _ = SEVERITY.get(a["severity"], ("—", "gray", "", 9))
            state = {"revisada": " · :gray[revisada]", "descartada": " · :gray[descartada]"}.get(a["status"], "")
            title = a["title"] if len(a["title"]) <= 100 else a["title"][:97] + "…"
            with st.expander(f":{color}[**■ {label}**]{state}  {title}"):
                st.html(f'<div class="kind">{esc(theme.ALERT_KIND.get(a["kind"], a["kind"]))} · '
                        f'actualizada {esc(theme.age_text(a["updated_at"]))}</div>')
                theme.facts(alert_facts(a))
                rel = a["details"].get("trains")
                if isinstance(rel, list) and rel:
                    st.dataframe(pd.DataFrame(rel), hide_index=True, width="stretch", height=min(36 * (len(rel) + 1), 220),
                                 column_config={"train_code": "Tren", "product": "Producto", "origin": "Origen",
                                                "destination": "Destino",
                                                "delay_min": st.column_config.NumberColumn("Retraso", format="%d min")})
                b1, b2, b3, b4 = st.columns([1.2, 1.4, 1.2, 1])
                if b1.button("Analizar", key=f"an-{a['alert_id']}", type="primary", width="stretch"):
                    with st.spinner("Analizando la alerta y consultando los procedimientos…"):
                        try:
                            st.session_state[f"rep-{a['alert_id']}"] = client.analyze(a["alert_id"])
                        except client.ApiError as exc:
                            st.error(str(exc))
                for col, label, status in ((b2, "Revisada", "revisada"), (b3, "Descartar", "descartada")):
                    if col.button(label, key=f"{status}-{a['alert_id']}", width="stretch", disabled=a["status"] == status):
                        client.review(a["alert_id"], status)
                        st.toast(f"Alerta {status}")
                        st.rerun()
                with b4.popover("Datos", width="stretch", help="Datos técnicos de la alerta"):
                    st.json({k: v for k, v in a["details"].items() if k != "trains"})
                rep = st.session_state.get(f"rep-{a['alert_id']}")
                if rep:
                    render_report(rep)

# Detalle inferior
st.html("<div style='height:1.2rem'></div>")
tab1, tab2, tab3 = st.tabs(["Trenes con más retraso", "Análisis de retrasos", "Avisos del operador"])

with tab1:
    delayed = all_trains[all_trains["delay_min"] >= 5] if not all_trains.empty else all_trains
    if delayed.empty:
        st.caption("Ningún tren circula con 5 minutos o más de retraso.")
    else:
        delayed = delayed.sort_values("delay_min", ascending=False)
        theme.board(delayed.head(12).to_dict("records"))
        st.html(f'<div class="note">{len(delayed)} trenes con 5 minutos o más de retraso. '
                "Algunos valores muy altos pueden deberse a errores de la fuente.</div>")
        with st.expander("Ver la lista completa y buscar"):
            q = st.text_input("Buscar", placeholder="Tren, línea, origen, destino o estación",
                              label_visibility="collapsed")
            if q:
                cols = ["train_code", "product", "line", "origin", "destination", "next_station"]
                mask = delayed[cols].astype(str).apply(lambda c: c.str.contains(q, case=False, regex=False)).any(axis=1)
                delayed = delayed[mask]
            st.dataframe(
                delayed[["train_code", "product", "line", "origin", "destination", "next_station", "delay_min",
                         "position_estimated"]],
                hide_index=True, width="stretch", height=420,
                column_config={
                    "train_code": "Tren", "product": "Producto", "line": "Línea", "origin": "Origen",
                    "destination": "Destino", "next_station": "Próxima parada",
                    "delay_min": st.column_config.NumberColumn("Retraso", format="%d min"),
                    "position_estimated": st.column_config.CheckboxColumn("Posición estimada"),
                },
            )

with tab2:
    if all_trains.empty:
        st.caption("Todavía no hay posiciones de trenes.")
    else:
        df = all_trains.assign(Servicio=all_trains["service"].map({"ld": "LD/MD", "commuter": "Cercanías"}),
                               Retraso=all_trains["delay_min"].clip(upper=60))
        palette = alt.Scale(domain=["LD/MD", "Cercanías"], range=[pal["ink"], pal["soft"]])
        g1, g2 = st.columns(2, gap="large")
        with g1:
            theme.section("La mayoría llega en hora; la cola de retrasos es larga", "Trenes por minutos de retraso")
            hist = alt.Chart(df).mark_bar().encode(
                x=alt.X("Retraso:Q", bin=alt.Bin(step=5), title="Minutos de retraso (60 o más agrupados)"),
                y=alt.Y("count():Q", title="Trenes", stack=True),
                color=alt.Color("Servicio:N", scale=palette, title=None, legend=alt.Legend(orient="top")),
                tooltip=[alt.Tooltip("Servicio:N"), alt.Tooltip("count():Q", title="Trenes")],
            ).properties(height=320)
            st.altair_chart(hist, width="stretch")
        with g2:
            grp = df.assign(Grupo=df["line"].fillna(df["product"]).fillna("—"))
            top = (grp.groupby(["Grupo", "Servicio"]).agg(medio=("delay_min", "mean"), trenes=("delay_min", "size"))
                   .reset_index().query("trenes >= 3").nlargest(10, "medio"))
            lead = top.iloc[0] if not top.empty else None
            theme.section(f"{lead['Grupo']} es la línea con más retraso medio" if lead is not None else "Líneas",
                          "Retraso medio, líneas con 3 trenes o más")
            top = top.assign(destacada=top["Grupo"] == (lead["Grupo"] if lead is not None else ""))
            bars = alt.Chart(top).mark_bar(height=18).encode(
                x=alt.X("medio:Q", title="Retraso medio (min)"),
                y=alt.Y("Grupo:N", sort=alt.EncodingSortField("medio", order="descending"), title=None),
                color=alt.condition("datum.destacada", alt.value(pal["red"]), alt.value(pal["ink"])),
                tooltip=[alt.Tooltip("Grupo:N", title="Línea"), alt.Tooltip("Servicio:N"),
                         alt.Tooltip("medio:Q", title="Retraso medio", format=".1f"), alt.Tooltip("trenes:Q", title="Trenes")],
            )
            labels = bars.mark_text(align="left", dx=5, fontSize=12, color=pal["ink2"]).encode(
                text=alt.Text("medio:Q", format=".0f"), color=alt.value(pal["ink2"]))
            st.altair_chart((bars + labels).properties(height=320), width="stretch")

with tab3:
    items = inc["incidents"]
    if not items:
        st.caption("No hay avisos activos.")
    else:
        q2 = st.text_input("Buscar aviso", placeholder="Línea, estación o texto", label_visibility="collapsed",
                           key="inc-q")
        if q2:
            items = [i for i in items if q2.lower() in " ".join(str(i.get(k) or "") for k in
                                                                  ("title", "description", "lines", "stations")).lower()]
        rows = []
        for n, i in enumerate(items[:80]):
            kind = INCIDENT_KIND.get(i.get("kind") or "", (i.get("kind") or "Aviso").capitalize())
            text = i.get("description") or (i.get("title") or "").removeprefix("Cercanías: ")
            meta = " · ".join(f"{lbl} {v}" for lbl, v in (("Líneas", i.get("lines")), ("Estaciones", i.get("stations"))) if v)
            meta = (meta + " · " if meta else "") + f"Publicado {theme.age_text(i.get('first_seen'))}"
            rows.append(f'<div style="--d:{min(n, 15) * 30}ms"><div class="t"><span class="k">{esc(kind)}</span>'
                        f'{esc(text)}</div><div class="m">{esc(meta)}</div></div>')
        st.html(f'<div class="note" style="margin-bottom:.3rem">{len(items)} avisos</div>')
        with st.container(height=560, border=False):
            st.html(f'<div class="list">{"".join(rows)}</div>')
        st.html(f'<div class="note">{esc(inc["attribution"])}</div>')

theme.footer()
