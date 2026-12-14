"""Interfaz del centro de control (Streamlit)."""
from __future__ import annotations

import streamlit as st

from ccf.ui import theme

st.set_page_config(page_title="Centro de Control Ferroviario", page_icon=":material/train:", layout="wide")
theme.inject_css()

pages = [
    # La carpeta no se llama "pages": Streamlit la autodetectaría y, al abrir una URL directa,
    # mostraría su menú lateral automático en vez de esta navegación.
    st.Page("vistas/panel.py", title="Estado de la red", default=True),
    st.Page("vistas/consulta.py", title="Asistente"),
    st.Page("vistas/sistema.py", title="Fuentes y sistema"),
]
st.navigation(pages, position="top").run()
