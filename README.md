# Centro de control ferroviario

Trabajo de evaluación continua de Programación Avanzada y Entornos de Desarrollo para la IA.

Es un centro de control para la red de trenes española. Lee cada minuto la posición y el retraso de los trenes
y los avisos de Adif y Cercanías, detecta cuándo pasa algo raro (un tren con mucho más retraso de lo normal,
varios trenes acumulando retraso en la misma zona, una incidencia que afecta a varios servicios...) y genera
alertas. Con un LLM en local se explica cada alerta, se busca qué dice la normativa y se proponen acciones, que
siempre tiene que aprobar una persona. También tiene un chat para preguntar por el estado de la red.

Los datos salen de fuentes públicas que no son oficiales, así que son orientativos.

## Cómo arrancarlo

Hace falta [Ollama](https://ollama.com/download) con estos dos modelos:

```bash
ollama pull qwen3:8b    # con 8 GB de RAM mejor llama3.2:3b
ollama pull bge-m3
```

Con Docker:

```bash
cp .env.example .env    # cambiar las contraseñas
docker compose up -d --build
```

La interfaz queda en http://localhost:8501, la API en http://localhost:8000/docs, Grafana en
http://localhost:3000 y Prometheus en http://localhost:9090.

Si Ollama no está instalado en el ordenador se puede levantar también en Docker con
`docker compose --profile ollama up -d --build`, poniendo `OLLAMA_HOST=http://ollama:11434` en el `.env`.

Sin Docker hace falta Python 3.12 y uv. Se usa SQLite en vez de Postgres:

```bash
uv sync
cp .env.example .env    # y cambiar host.docker.internal por localhost
uv run python -m ccf.rag.index
uv run python -m ccf.ingest.worker
uv run uvicorn ccf.api.main:app --port 8000
uv run streamlit run src/ccf/ui/app.py
```

(el worker, la API y la interfaz cada uno en una terminal)

### Sin conexión

Con `DATA_MODE=offline` en el `.env` no se llama a las APIs y se usan las capturas de `data/sample`. Son datos
inventados, preparados para que salgan todos los tipos de alerta. `scripts/seed_history.py` mete 14 días de
histórico falso para que el detector tenga con qué comparar, y con `python -m ccf.ingest.record` se pueden
grabar capturas reales.

## Datos

- [RadarDeTrenes](https://radardetrenes.com/docs): posición, retraso y próxima estación de cada tren
  (`/fleet`). Permite 10 peticiones por minuto, por eso se consulta cada 60 segundos.
- [Trenalia](https://trenalia.org/api): incidencias de Adif y avisos de Cercanías. Licencia CC BY 4.0.

Ninguna necesita clave. Si devuelven 429 o 503 se espera lo que digan antes de reintentar.

## Organización

- `src/ccf/ingest` y `src/ccf/processing`: descarga, normalización y limpieza (con Pandera).
- `src/ccf/anomalies`: el detector. No usa IA, solo estadística (mediana y MAD del retraso de cada tren en los
  últimos días), así se puede probar con tests y da siempre lo mismo.
- `src/ccf/agents`: el chat (agente de LangChain con 7 herramientas de solo lectura), el analista de alertas y
  los guardrails.
- `src/ccf/rag` y `docs_rag`: la normativa que consulta el agente (Reglamento de Circulación Ferroviaria y
  Reglamento UE 2021/782) indexada en ChromaDB.
- `src/ccf/api` y `src/ccf/ui`: API con FastAPI e interfaz con Streamlit.
- `monitoring`: Prometheus y Grafana.
- `infra/terraform` y `.github/workflows`: despliegue en AWS y CI.

Algunas cosas que no son evidentes:

- Las cuentas no las hace el modelo. Cuántos trenes van con retraso o qué indemnización corresponde por el
  artículo 19 se calcula en Python y el modelo solo lo redacta, porque qwen3:8b se equivocaba con los tramos.
- Si el modelo cita una frase entre comillas que no está en los documentos, se avisa debajo de la respuesta.
- El chat solo recuerda las preguntas anteriores, no las respuestas. Pasándole las respuestas el modelo dejaba de
  consultar las herramientas y repetía lo que ya había dicho.

## Tests

```bash
uv run pytest
uv run ruff check src tests scripts
```

No necesitan internet ni Ollama (usan un modelo falso y SQLite).

## Limitaciones

- La posición de algunos trenes es estimada a partir del horario, no es GPS.
- El detector necesita unos días de histórico de cada tren para comparar bien.
- Las incidencias se asocian a los trenes buscando nombres de estaciones en el texto, y a veces no coinciden.
- El manual de actuación de `docs_rag` es un ejemplo hecho para el proyecto, no es un documento oficial.
