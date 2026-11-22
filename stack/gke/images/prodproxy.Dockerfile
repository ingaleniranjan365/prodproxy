# prodproxy's trace store + UI, reading every span from Kafka `otlp_spans` as its own consumer group.
FROM python:3.12.16-slim
RUN pip install --no-cache-dir uv==0.9.5
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY prodproxy prodproxy
RUN uv sync --frozen --no-dev --extra kafka && rm -rf /root/.cache && mkdir -p /data && chown 10001 /data
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PRODPROXY_BIND=0.0.0.0
USER 10001
CMD ["prodproxy", "traces", "--out", "/data", "--port", "8080"]
