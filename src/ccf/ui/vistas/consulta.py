"""Asistente."""
from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from ccf.ui import client, theme
from ccf.ui.theme import MADRID, esc, num

TOOL_LABEL = {  # nombres legibles de las herramientas del agente
    "estado_red": "el estado de la red", "trenes_con_retraso": "los trenes con retraso",
    "detalle_tren": "el detalle del tren", "incidencias_activas": "los avisos del operador",
    "alertas_activas": "las alertas", "buscar_procedimiento": "la normativa y los procedimientos",
    "indemnizacion_por_retraso": "el cálculo de indemnización (art. 19 UE 2021/782)",
}
STAGE_LABEL = {
    "analizando": "Analizando la pregunta…",
    "redactando": "Elaborando la respuesta…",
    "comprobando": "Comprobando citas y fuentes…",
}
CHECK_LABEL = {
    "indemnizacion_corregida": "corregida con el cálculo del art. 19",
    "indemnizacion_confirmada": "comprobada con el cálculo del art. 19",
    "indemnizacion_calculada": "calculada con el art. 19",
}
EXAMPLES = [
    "¿Cómo está la red ahora mismo?",
    "¿Qué trenes llevan más de 30 minutos de retraso?",
    "Un AVE ha llegado con 90 minutos de retraso, ¿cuánto se devuelve?",
    "¿Qué hay que hacer si se avería un paso a nivel?",
]

# La conversación activa va también en la URL para que sobreviva a recargar la página.
state = st.session_state
if "conv" not in state:
    state.conv = st.query_params.get("c") or uuid.uuid4().hex
    state.loaded = None
if state.loaded != state.conv:
    try:
        state.messages = client.conversation(state.conv)
    except client.ApiError:
        state.messages = []
    state.loaded = state.conv


def open_conversation(conversation_id: str | None) -> None:
    state.conv = conversation_id or uuid.uuid4().hex
    state.loaded = None
    if conversation_id:
        st.query_params["c"] = conversation_id
    else:
        st.query_params.clear()


try:
    snapshot = client.summary().get("last_snapshot")
except client.ApiError:
    snapshot = None
theme.masthead(snapshot, "Asistente")


def meta_line(meta: dict) -> str:
    if meta.get("blocked"):
        return (f'<div class="note" style="color:var(--red)">Consulta bloqueada por las reglas de uso '
                f'({esc(meta.get("block_reason"))}).</div>')
    tools = ", ".join(TOOL_LABEL.get(t, t) for t in meta.get("tools_used", [])) or "ninguna herramienta"
    checks = "".join(f" · {CHECK_LABEL.get(c, c)}" for c in meta.get("checks", []))
    return f'<div class="note">Ha consultado {esc(tools)} · {num(meta.get("latency_s", 0), 1)} s{esc(checks)}</div>'


def split_answer(text: str) -> tuple[str, list[str]]:
    """Separa la respuesta de la API en cuerpo y fuentes."""
    text = re.sub(r"\n*_Asistente de apoyo:.*?_\s*$", "", text.strip(), flags=re.DOTALL)
    body, _, tail = text.partition("**Fuentes consultadas:**")
    sources = [line[2:].strip() for line in tail.strip().splitlines() if line.startswith("- ")]
    return body.strip(), sources


def typewriter(text: str) -> Iterator[str]:
    """Muestra la respuesta poco a poco."""
    delay = min(0.018, 4.0 / max(len(text.split()), 1))
    for tok in re.split(r"(\s+)", text):
        yield tok
        time.sleep(delay if tok.strip() else 0)


def user_bubble(text: str, key: str) -> None:
    with st.container(key=f"u-{key}"):
        st.html(f'<div class="who">Tú</div><p class="q">{esc(text)}</p>')


def answer(text: str, meta: dict, animate: bool = False) -> None:
    """Respuesta con sus fuentes y, plegado, el texto original de los documentos para contrastarla."""
    body, sources = split_answer(text)
    if animate:
        st.write_stream(typewriter(body))
    else:
        st.markdown(body)
    items = "".join(f"<li>{esc(src)}</li>" for src in sources)
    st.html((f'<div class="srcs"><span>Fuentes</span><ol>{items}</ol></div>' if sources else "") + meta_line(meta))
    if meta.get("fragments"):
        with st.expander("Ver el texto original de las fuentes"):
            for f in meta["fragments"]:
                st.html(f'<div class="note"><b>{esc(f.get("fuente", ""))}</b></div>')
                st.text(f.get("texto", "").strip())


def ask(question: str) -> None:
    """Envía la pregunta y va enseñando lo que hace el agente hasta que llega la respuesta."""
    user_bubble(question, "new")
    with st.container(key="a-new"):
        st.html('<div class="who">Asistente</div>')
        final, start = None, time.perf_counter()
        with st.status(STAGE_LABEL["analizando"], expanded=True) as status:
            try:
                for event in client.chat_stream(question, state.conv):
                    if event["type"] == "tool":
                        label = TOOL_LABEL.get(event["name"], event["name"])
                        status.update(label=f"Consultando {label}…")
                        st.html(f'<div class="step">Consulta: {esc(label)}</div>')
                    elif event["type"] == "status":
                        stage = STAGE_LABEL.get(event["stage"], "Trabajando…")
                        status.update(label=stage)
                        st.html(f'<div class="step">{esc(stage.rstrip("…"))}</div>')
                    elif event["type"] == "final":
                        final = event
            except client.ApiError as exc:
                status.update(label="No se ha podido responder", state="error")
                st.error(str(exc))
                return
            status.update(label=f"Respuesta lista en {num(time.perf_counter() - start, 1)} s", state="complete",
                          expanded=False)
        if final is None:
            st.error("La API no ha devuelto respuesta.")
            return
        answer(final["answer"], final, animate=True)
    state.messages += [{"role": "user", "content": question, "meta": None},
                       {"role": "assistant", "content": final["answer"], "meta": final}]
    st.query_params["c"] = state.conv  # desde ahora la conversación existe y se puede retomar


prompt = st.chat_input("Escriba su pregunta sobre trenes, retrasos, avisos o procedimientos")
prompt = prompt or state.pop("pending", None)

# Bienvenida y conversación comparten hueco: al preguntar, la bienvenida desaparece al momento
# (si no, Streamlit la deja en pantalla hasta terminar de dibujar la respuesta).
main = st.empty()
with main.container():
    if not state.messages and not prompt:
        theme.headline("Pregunte por el estado de la red",
                       "El asistente consulta las posiciones de los trenes, los avisos del operador, las alertas y la "
                       "normativa, y cita de dónde sale cada dato. Solo propone: ninguna acción sobre la circulación "
                       "se ejecuta sin una persona responsable.")
        theme.section("Preguntas habituales")
        for n, ex in enumerate(EXAMPLES):
            if st.button(f"{ex}  →", type="tertiary", key=f"ex-{n}"):
                state.pending = ex
                st.rerun()

    for i, m in enumerate(state.messages):
        if m["role"] == "user":
            user_bubble(m["content"], str(i))
        else:
            with st.container(key=f"a-{i}"):
                st.html('<div class="who">Asistente</div>')
                answer(m["content"], m["meta"] or {})

    if prompt:
        ask(prompt)

if state.messages or prompt:
    st.html('<div class="disclaimer">El asistente puede equivocarse: los datos son orientativos (fuentes públicas) y '
            'cualquier propuesta requiere la validación de la persona responsable. No sustituye a los sistemas de '
            'seguridad. Compruebe las cifras importantes en el texto original de las fuentes.</div>')


# Historial de conversaciones: se dibuja al final para que ya incluya la nueva.
def _group(ts: str) -> str:
    day = pd.Timestamp(ts).tz_convert(MADRID).date()
    today = datetime.now(MADRID).date()
    if day == today:
        return "Hoy"
    if day == today - timedelta(days=1):
        return "Ayer"
    return "Últimos 7 días" if day > today - timedelta(days=7) else "Anteriores"


with st.sidebar:
    if st.button("Nueva conversación", icon=":material/edit_square:", key="new-conv", use_container_width=True):
        open_conversation(None)
        st.rerun()
    try:
        convs = client.conversations()
    except client.ApiError:
        convs = []
    if not convs:
        st.caption("Aún no hay conversaciones guardadas.")
    group = None
    for c in convs:
        cid = c["conversation_id"]
        if _group(c["updated_at"]) != group:
            group = _group(c["updated_at"])
            st.html(f'<div class="conv-group">{group}</div>')
        with st.container(key=f"cv{'-on' if cid == state.conv else ''}-{cid}"):
            left, right = st.columns([6, 1], vertical_alignment="center", gap="small")
            if left.button(c["title"], key=f"open-{cid}", type="tertiary", use_container_width=True):
                open_conversation(cid)
                st.rerun()
            with right.popover("", icon=":material/more_horiz:"):
                title = st.text_input("Nombre", value=c["title"], key=f"title-{cid}")
                if st.button("Renombrar", key=f"ren-{cid}", use_container_width=True):
                    client.rename_conversation(cid, title)
                    st.rerun()
                if st.button("Eliminar", key=f"del-{cid}", icon=":material/delete:", use_container_width=True):
                    client.delete_conversation(cid)
                    if cid == state.conv:
                        open_conversation(None)
                    st.rerun()
