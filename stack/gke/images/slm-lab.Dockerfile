# slm-lab: the Python API, the Kafka consumers (dataset-sink, shadow-scorer) and the stub SLM server. No model, no torch.
FROM python:3.12.16-slim
RUN pip install --no-cache-dir uv==0.9.5
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY slm_lab slm_lab
RUN uv sync --frozen --no-dev && rm -rf /root/.cache
COPY profile profile
COPY serve serve
COPY data data
COPY runs runs
RUN mkdir -p /app/.cache /tmp/state && chown -R 10001 /app/.cache /tmp/state
ENV PATH=/app/.venv/bin:$PATH SLM_STATE_DIR=/tmp/state PYTHONUNBUFFERED=1
USER 10001
