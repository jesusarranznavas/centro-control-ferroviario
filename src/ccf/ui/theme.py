"""Estilo visual de la interfaz."""
from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

# En el HTML los colores van como variables CSS, que cambian solas con el tema (ver _CSS).
RED, ORANGE, AMBER, GREY = "var(--red)", "var(--orange)", "var(--amber)", "var(--grey)"
MADRID = ZoneInfo("Europe/Madrid")

SEVERITY = {  # etiqueta, color de Streamlit (redefinido en config.toml), hex, orden
    "critica": ("Crítica", "red", RED, 0),
    "alta": ("Alta", "orange", ORANGE, 1),
    "media": ("Media", "yellow", AMBER, 2),
    "baja": ("Baja", "gray", GREY, 3),
}
ALERT_KIND = {
    "retraso_anomalo": "Retraso anómalo",
    "propagacion": "Propagación de retrasos",
    "incidencia_multiservicio": "Incidencia multiservicio",
    "degradacion_red": "Degradación de la red",
}


def is_dark() -> bool:
    """Tema activo en el navegador."""
    return st.context.theme.type == "dark"


def palette() -> dict[str, str]:
    """Colores en hexadecimal para lo que no entiende CSS."""
    if is_dark():
        return {"ink": "#E8E8E3", "ink2": "#B4B8BE", "soft": "#5A5F66", "red": "#FF4D5E", "bg": "#101317"}
    return {"ink": "#121417", "ink2": "#4A4F57", "soft": "#A9AEB5", "red": "#C8102E", "bg": "#FAF9F6"}


_CSS = Path(__file__).with_name("style.css").read_text(encoding="utf-8")


def inject_css() -> None:
    st.markdown(f"<style>{_CSS}</style>", unsafe_allow_html=True)


def esc(x: object) -> str:
    return html.escape("" if x is None else str(x))


def _ts(ts: str) -> datetime:
    t = pd.Timestamp(ts)
    return (t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")).to_pydatetime()


def minutes_ago(ts: str | None) -> float | None:
    return None if not ts else (datetime.now(UTC) - _ts(ts)).total_seconds() / 60


def age_text(ts: str | None) -> str:
    mins = minutes_ago(ts)
    if mins is None:
        return "sin datos"
    if mins < 1:
        return "hace menos de 1 min"
    return f"hace {mins:.0f} min" if mins < 60 else f"hace {mins / 60:.0f} h"


def clock(ts: str | None) -> str:
    return _ts(ts).astimezone(MADRID).strftime("%H:%M") if ts else "—"


def num(x: float, dec: int = 0) -> str:
    """Número con coma decimal, como se escribe en español."""
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


_SWITCH_JS = """<script>
// Streamlit guarda el tema elegido en localStorage con una clave por página; se escribe en las tres y se recarga.
{const v = JSON.stringify("%s"); const base = location.pathname.replace(/\\/(consulta|sistema)?\\/?$/, "");
 for (const p of ["/", "/consulta", "/sistema"]) localStorage.setItem("stActiveTheme-" + base + p + "-v2", v);
 location.reload();}
</script>"""


def masthead(snapshot: str | None, page: str = "Estado de la red") -> None:
    """Cabecera de sede."""
    mins = minutes_ago(snapshot)
    if mins is None:
        right = '<span class="late">Sin datos de posición</span>'
    else:
        late = f' · <span class="late">dato con {mins:.0f} min de antigüedad</span>' if mins > 5 else ""
        right = f'<span class="status-pill"><i></i>Datos de las {clock(snapshot)} h{late}</span>'
    left, sw = st.columns([8, 1.3], vertical_alignment="center", gap="small")
    left.html(f'''<div class="mast"><div class="org"><div class="mark">CCF</div><div>
        <div class="sup">Red ferroviaria española</div><div class="name">Centro de Control Ferroviario</div></div></div>
        {right}</div>''')
    dark = is_dark()
    if sw.button("Modo claro" if dark else "Modo oscuro", icon=":material/light_mode:" if dark else ":material/dark_mode:",
                 type="tertiary", key="theme-switch"):
        st.html(_SWITCH_JS % ("Light" if dark else "Dark"), unsafe_allow_javascript=True)
    st.html('<div class="mast-rule"></div>')
    crumb = "Inicio" if page == "Estado de la red" else '<a href="./" target="_self">Inicio</a>'
    st.html(f'<nav class="crumbs" aria-label="Migas de pan">{crumb}<span class="sep">›</span>{esc(page)}</nav>')


FOOT_SOURCES = [
    ("Posiciones y retrasos de los trenes", "RadarDeTrenes, con datos de Renfe y Adif"),
    ("Avisos e incidencias del operador", "Trenalia (CC BY 4.0)"),
    ("Normativa", "BOE (RD 664/2015) y DOUE (Reglamento UE 2021/782)"),
    ("Cartografía", "© colaboradores de OpenStreetMap"),
]


def footer() -> None:
    """Pie institucional."""
    sources = "".join(f"<li><b>{esc(a)}:</b> {esc(b)}</li>" for a, b in FOOT_SOURCES)
    st.html(f'''<div class="foot" role="contentinfo"><div class="cols">
      <div><h6>Centro de Control Ferroviario</h6>
        <p>Herramienta de apoyo a la supervisión de la red ferroviaria española: estado de la circulación,
        detección de anomalías, avisos del operador y consulta asistida de la normativa.</p>
        <p>Las propuestas del asistente requieren siempre la validación de la persona responsable.</p></div>
      <div><h6>Fuentes de datos</h6><ul>{sources}</ul></div>
      <div><h6>Información</h6><ul>
        <li><b>Actualización:</b> cada minuto</li>
        <li><b>Accesibilidad:</b> contraste alto, modo oscuro y animaciones que respetan «reducir movimiento»</li>
        <li><b>Datos personales:</b> el asistente oculta DNI, teléfonos y correos en sus respuestas</li>
        <li><a href="./sistema" target="_self">Estado de las fuentes y del sistema</a></li></ul></div>
    </div><div class="bottom"><span>Proyecto académico. No es un servicio oficial de Renfe, Adif ni de ninguna
      administración pública.</span><span>Datos orientativos procedentes de fuentes públicas</span></div></div>''')


def headline(title: str, standfirst: str = "") -> None:
    """Titular con el hallazgo principal; standfirst admite HTML ya escapado."""
    st.html(f'<h1 class="head">{esc(title)}</h1>' + (f'<p class="stand">{standfirst}</p>' if standfirst else ""))


def roll(text: str) -> str:
    """Convierte una cifra en tambores que giran (cada dígito da una vuelta completa antes de pararse)."""
    out = []
    for ch in text:
        if ch.isdigit():
            digits = "".join(f"<i>{n % 10}</i>" for n in range(20))
            out.append(f'<span class="odo"><span style="--v:{10 + int(ch)}">{digits}</span></span>')
        else:
            out.append(esc(ch))
    return "".join(out)


@dataclass
class Fig:
    label: str
    value: str
    unit: str = ""
    red: bool = False


def figures(items: list[Fig], animate: bool = True) -> None:
    cells = "".join(
        f'<div class="fig{" red" if f.red else ""}" style="--d:{i * 90}ms"><div class="v">{roll(f.value)}'
        f'{f"<small>{esc(f.unit)}</small>" if f.unit else ""}</div><div class="l">{esc(f.label)}</div></div>'
        for i, f in enumerate(items))
    st.html(f'<div class="figs{" anim" if animate else ""}">{cells}</div>')


def ticker(items: list[str], label: str = "Avisos") -> None:
    if not items:
        return
    spans = "".join(f"<span>{esc(x)}</span>" for x in items)
    secs = max(40, sum(len(x) for x in items) // 9)
    st.html(f'<div class="tick"><b>{esc(label)}</b><div class="win"><div class="track" style="--t:{secs}s">'
            f"{spans}{spans}</div></div></div>")


def section(title: str, note: str = "") -> None:
    st.html(f'<div class="sec"><h3>{esc(title)}</h3><span>{esc(note)}</span></div>')


def severity_split(counts: dict[str, int]) -> None:
    total = sum(counts.values()) or 1
    order = SEVERITY.items()
    bar = "".join(f'<span style="width:{counts.get(k, 0) / total * 100:.2f}%;background:{c};--d:{n * 120}ms"></span>'
                  for n, (k, (_, _, c, _)) in enumerate(order))
    lab = "".join(f'<span><i style="background:{c}"></i><b>{counts.get(k, 0)}</b> {lbl.lower()}</span>'
                  for k, (lbl, _, c, _) in order)
    st.html(f'<div class="split">{bar}</div><div class="split-l">{lab}</div>')


def facts(pairs: list[tuple[str, object]]) -> None:
    cells = "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in pairs if v not in (None, "", []))
    if cells:
        st.html(f'<dl class="facts">{cells}</dl>')


def delay_color(d: float) -> list[int]:
    dark = is_dark()
    if d >= 30:
        return [255, 77, 94, 240] if dark else [200, 16, 46, 235]
    if d >= 15:
        return [255, 122, 51, 235] if dark else [227, 82, 5, 230]
    if d >= 5:
        return [227, 179, 65, 230] if dark else [201, 143, 0, 225]
    return [107, 112, 120, 170] if dark else [138, 144, 153, 150]


def board(rows: list[dict]) -> None:
    """Panel de salidas con los trenes más retrasados."""
    head = ('<div class="r h"><span>Tren</span><span>Línea</span><span>Destino</span><span>Próxima parada</span>'
            '<span class="d">Retraso</span></div>')
    body = []
    for i, r in enumerate(rows):
        d = r["delay_min"]
        line = next((v for v in (r.get("line"), r.get("product")) if isinstance(v, str) and v), "—")
        cls = "c" if d >= 30 else "h2" if d >= 15 else "m"
        body.append(f'<div class="r" style="--d:{i * 55}ms"><span class="code">{esc(r["train_code"])}</span>'
                    f'<span>{esc(line)}</span><span>{esc(r.get("destination") or "—")}</span>'
                    f'<span>{esc(r.get("next_station") or "—")}</span><span class="d {cls}">+{d:.0f} min</span></div>')
    st.html(f'<div class="board">{head}{"".join(body)}</div>')
