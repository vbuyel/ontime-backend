# ==============================================================================
# Self-hosted FLUX.2 [klein] 4B image service (see app.py).
#
# torch comes from TORCH_INDEX_URL: the CPU build by default (any machine, incl. Apple
# Silicon — Docker cannot reach the Mac GPU), the CUDA build for an NVIDIA host:
#   docker compose -f docker-compose.yml -f docker-compose.nvidia.yml --profile ai up -d
# Model weights are not baked in: they download into HF_HOME (a mounted cache) once.
# ==============================================================================

FROM python:3.12-slim

ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models

WORKDIR /app

# git — diffusers is installed from its repository (FLUX.2 klein needs a recent build)
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# torchvision is required by SegformerImageProcessor (/parse). Same index as torch.
RUN pip install torch torchvision --index-url "${TORCH_INDEX_URL}"
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py .

RUN useradd -m -u 1000 appuser && mkdir -p /models && chown appuser:appuser /models
USER appuser

EXPOSE 8100

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8100"]
