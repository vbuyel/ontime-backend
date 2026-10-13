"""Self-hosted image service: FLUX.2 [klein] 4B (Apache-2.0), text -> image and photo edit.

Runs on its own GPU host (about 13 GB VRAM); the main backend image deliberately has no torch.
The backend talks to it through ``LocalImageProvider`` (``LOCAL_IMAGE_URL``).

    uvicorn app:app --host 0.0.0.0 --port 8100
"""
from __future__ import annotations

import io
import os
import threading

import torch
from diffusers import Flux2KleinPipeline
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image

MODEL_ID = os.getenv("MODEL_ID", "black-forest-labs/FLUX.2-klein-4B")
TOKEN = os.getenv("SERVICE_TOKEN", "")
SIZE = int(os.getenv("IMAGE_SIZE", "1024"))
STEPS = int(os.getenv("STEPS", "4"))
MAX_UPLOAD = 10 * 1024 * 1024

app = FastAPI(title="gpu-image-service")
_pipe: Flux2KleinPipeline | None = None
_lock = threading.Lock()  # one generation at a time per GPU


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


@app.post("/generate", dependencies=[Depends(_auth)])
def generate(prompt: str = Form(min_length=1, max_length=1000), image: UploadFile | None = File(None)) -> Response:
    source: Image.Image | None = None
    if image is not None:
        raw = image.file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="image too large")
        try:
            source = Image.open(io.BytesIO(raw)).convert("RGB")
        except OSError:
            raise HTTPException(status_code=422, detail="unreadable image") from None
    kwargs = {"prompt": prompt, "guidance_scale": 1.0, "num_inference_steps": STEPS}
    if source is not None:
        kwargs["image"] = source  # edit: keep the client's photo as the reference
    else:
        kwargs.update(height=SIZE, width=SIZE)
    with _lock:
        result = _load()(**kwargs).images[0]
    out = io.BytesIO()
    result.save(out, format="PNG")
    return Response(content=out.getvalue(), media_type="image/png")
