# The SLM server with the real models, for the GPU node pool. The base models are downloaded at BUILD time and baked
# in, so a pod starts with no internet access (the cluster has none) and no download at all.
# Same PyTorch major as training (the Deep Learning VM image pytorch-2-9-cu129); CUDA 12.8 runs on GKE's latest L4 driver.
FROM pytorch/pytorch:2.9.1-cuda12.8-cudnn9-runtime
RUN pip install --no-cache-dir "transformers>=4.46,<5" "peft>=0.13,<1" "accelerate>=1.0" "jinja2>=3.1" fastapi uvicorn \
      pyyaml numpy httpx huggingface_hub opentelemetry-distro opentelemetry-exporter-otlp-proto-http \
      opentelemetry-instrumentation-fastapi
# fail the build, not the GPU node, if the libraries don't import together
RUN python -c "import torch, transformers, peft; from peft import PeftModel; from transformers import AutoModel, AutoModelForCausalLM; print('torch', torch.__version__, 'transformers', transformers.__version__, 'peft', peft.__version__)"
ENV HF_HOME=/models/hf
RUN python -c "from huggingface_hub import snapshot_download as s; [s(m, allow_patterns=['*.json','*.safetensors','*.txt','merges.txt','vocab.json']) for m in ('Qwen/Qwen2.5-0.5B-Instruct','Qwen/Qwen2.5-1.5B-Instruct')]"
WORKDIR /app
COPY slm_lab slm_lab
COPY profile profile
COPY serve serve
COPY train train
COPY data data
COPY runs runs
RUN cd /app && SLM_SERVER_MODE=stub python -c "import sys; sys.path[:0]=['serve','train','.']; import train_scorehead, train_layered, slm_server; print('server imports ok')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 SLM_SERVER_MODE=real PYTHONUNBUFFERED=1 \
    SLM_HEAD_DIR=/app/runs/run-20261121-1807/out/head-q05 SLM_CANDIDATE_HEAD_DIR=/app/runs/run-20261121-1807/out/head-q15 \
    SLM_GEN_DIR=/app/runs/run-20261121-1721/out/Qwen2.5-0.5B
USER 10001
CMD ["opentelemetry-instrument", "python", "-m", "uvicorn", "--app-dir", "serve", "slm_server:app", "--host", "0.0.0.0", "--port", "8095"]
