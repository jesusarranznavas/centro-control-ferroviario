# misma imagen para worker, api y ui, cambia el comando en docker-compose.yml
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir uv==0.9.* && useradd --create-home --uid 1000 ccf
WORKDIR /app

# primero las dependencias para que se cacheen
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY scripts ./scripts
COPY .streamlit ./.streamlit
COPY docs_rag ./docs_rag
COPY data/sample ./data/sample
RUN uv sync --frozen --no-dev \
    && mkdir -p /var/lib/ccf/chroma \
    && chown -R ccf:ccf /app /var/lib/ccf

# sin root
USER ccf
EXPOSE 8000 8501 9101

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://localhost:8000/health', timeout=4)" || exit 1

CMD ["uvicorn", "ccf.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
