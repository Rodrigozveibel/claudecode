FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY orquestrador ./orquestrador
COPY contexto ./contexto
RUN pip install --no-cache-dir ".[api]"

# O pacote é instalado em site-packages; as pastas de dados ficam em /app.
ENV ORQ_CONTEXTO=/app/contexto \
    ORQ_LOGS=/app/logs \
    ORQ_SAIDAS=/app/saidas \
    PORT=8000

# Um único worker: o agrupamento de mensagens do WhatsApp fica em memória.
CMD ["sh", "-c", "uvicorn orquestrador.api:app --host 0.0.0.0 --port ${PORT} --workers 1"]
