"""Self-hosted image service: FLUX.2 [klein] 4B (Apache-2.0), text -> image and photo edit.

Runs on its own GPU host (about 13 GB VRAM); the main backend image deliberately has no torch.
The backend talks to it through ``LocalImageProvider`` (``LOCAL_IMAGE_URL``).

    uvicorn app:app --host 0.0.0.0 --port 8100

Or in Docker (``image-gen`` in ../docker-compose.yml): ``docker compose --profile ai up -d``.
"""
from __future__ import annotations

import io
import os
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import torch
from diffusers import Flux2KleinPipeline
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image

MODEL_ID = os.getenv("MODEL_ID", "black-forest-labs/FLUX.2-klein-4B")
TOKEN = os.getenv("SERVICE_TOKEN", "")
SIZE = int(os.getenv("IMAGE_SIZE", "1024"))
STEPS = int(os.getenv("STEPS", "4"))
PRELOAD = os.getenv("PRELOAD", "1") == "1"
MAX_UPLOAD = 10 * 1024 * 1024
MAX_REFERENCES = 3

_pipe: Flux2KleinPipeline | None = None
_lock = threading.Lock()  # one generation at a time per GPU


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Load before taking traffic: a lazy first load outlasts the backend's request timeout.
    if PRELOAD:
        _load()
    yield


app = FastAPI(title="gpu-image-service", lifespan=_lifespan)


def _load() -> Flux2KleinPipeline:
    global _pipe
    if _pipe is None:
        pipe = Flux2KleinPipeline.from_pretrained(MODEL_ID, torch_dtype=torch.bfloat16)
        if torch.cuda.is_available():
            pipe.enable_model_cpu_offload()  # fits ~13 GB cards; drop it on larger GPUs
        elif torch.backends.mps.is_available():
            pipe.to("mps")  # Apple Silicon: unified memory, needs ~16 GB free
        _pipe = pipe
    return _pipe


def _auth(authorization: str = Header(default="")) -> None:
    if TOKEN and authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "model": MODEL_ID, "cuda": torch.cuda.is_available(), "mps": torch.backends.mps.is_available()}


def _read_image(upload: UploadFile) -> Image.Image:
    raw = upload.file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="image too large")
    try:
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except OSError:
        raise HTTPException(status_code=422, detail="unreadable image") from None


@app.post("/generate", dependencies=[Depends(_auth)])
def generate(
    prompt: str = Form(min_length=1, max_length=1000),
    image: UploadFile | None = File(None),
    references: list[UploadFile] | None = File(None),
) -> Response:
    references = references or []
    if len(references) > MAX_REFERENCES:
        raise HTTPException(status_code=422, detail="too many reference images")
    source = _read_image(image) if image is not None else None
    kwargs = {"prompt": prompt, "guidance_scale": 1.0, "num_inference_steps": STEPS}
    if source is not None:
        # Edit: the client's photo first, then the looks to take from (multi-reference).
        extra = [_read_image(upload) for upload in references]
        kwargs["image"] = [source, *extra] if extra else source
    else:
        kwargs.update(height=SIZE, width=SIZE)
    with _lock:
        result = _load()(**kwargs).images[0]
    out = io.BytesIO()
    result.save(out, format="PNG")
    return Response(content=out.getvalue(), media_type="image/png")
