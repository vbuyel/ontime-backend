"""AI result must match the client's photo: same format and the same pixel size."""
from __future__ import annotations

import io
from decimal import Decimal

from PIL import Image

from services.storage.convert import conform_image, fit_size, image_size


def _encode(size: tuple[int, int], fmt: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 120, 80)).save(out, format=fmt)
    return out.getvalue()


def _format(data: bytes) -> str:
    with Image.open(io.BytesIO(data)) as img:
        assert img.format is not None
        return img.format


def test_png_result_becomes_jpeg_of_the_photos_size():
    out = conform_image(_encode((1024, 1024), "PNG"), content_type="image/jpeg", size=(640, 480))
    assert _format(out) == "JPEG"
    assert image_size(out) == (640, 480)


def test_jpeg_result_becomes_png_when_the_photo_was_png():
    out = conform_image(_encode((512, 512), "JPEG"), content_type="image/png", size=(300, 900))
    assert _format(out) == "PNG"
    assert image_size(out) == (300, 900)


def test_same_height_as_the_photo():
    out = conform_image(_encode((1024, 768), "JPEG"), content_type="image/jpeg", size=(1280, 960))
    size = image_size(out)
    assert size is not None
    assert size[1] == 960


def test_huge_photo_is_capped_but_keeps_its_aspect_ratio():
    out = conform_image(_encode((256, 256), "PNG"), content_type="image/png", size=(8000, 4000))
    assert image_size(out) == (4096, 2048)


def test_undecodable_result_is_returned_untouched():
    junk = b"not an image"
    assert conform_image(junk, content_type="image/jpeg", size=(10, 10)) == junk


def test_fit_size_keeps_aspect_and_snaps_to_16():
    width, height = fit_size(1280, 960, 1024)
    assert (width, height) == (1024, 768)
    assert width % 16 == 0 and height % 16 == 0
    # never above the photo itself
    assert fit_size(640, 480, 1024) == (640, 480)
    # a thin photo is not squeezed below the model's floor
    assert min(fit_size(4000, 100, 1024)) >= 256


def test_cloudflare_asks_for_the_photos_aspect_ratio():
    import httpx

    from services.ai.provider import CloudflareImageProvider

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.read()
        import base64

        return httpx.Response(
            200, json={"result": {"image": base64.b64encode(_encode((1024, 768), "JPEG")).decode()}}
        )

    provider = CloudflareImageProvider("a", "t", "m", 1024)
    provider._http = httpx.Client(transport=httpx.MockTransport(handler))
    provider.generate("short bob", _encode((1280, 960), "JPEG"))
    body = seen["body"]
    assert b'name="width"\r\n\r\n1024' in body
    assert b'name="height"\r\n\r\n768' in body


def test_service_stores_the_result_in_the_photos_format_and_size(
    client, make_customer_user, adapters, monkeypatch
):
    from core.config import settings
    from services.ai.ports import GeneratedImage

    monkeypatch.setattr(settings, "development_mode", True)
    monkeypatch.setattr(settings, "app_env", "development")
    # The provider answers a 1024x1024 PNG; the client's photo is a 120x90 JPEG.
    adapters.image_provider.generate = lambda prompt, source, references=(): GeneratedImage(
        _encode((1024, 1024), "PNG"), Decimal("0")
    )
    user = make_customer_user()
    target = client.post("/api/v1/ai/upload-url", headers=user["headers"],
                         json={"content_type": "image/jpeg"}).json()
    adapters.storage.objects[target["storage_key"]] = _encode((120, 90), "JPEG")

    created = client.post(
        "/api/v1/ai/generations", headers=user["headers"],
        json={"prompt": "short bob", "source_storage_key": target["storage_key"],
              "consent_photo_processing": True},
    )
    assert created.status_code == 202, created.text
    client.app.state.services.ai_worker.process_queue()
    done = client.get(f"/api/v1/ai/generations/{created.json()['id']}", headers=user["headers"]).json()
    assert done["status"] == "succeeded", done
    assert done["result_url"].endswith(".jpg")
    stored = next(v for k, v in adapters.storage.objects.items() if k.startswith("ai/"))
    assert _format(stored) == "JPEG"
    assert image_size(stored) == (120, 90)
