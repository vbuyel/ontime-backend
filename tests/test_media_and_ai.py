"""Phase 5 (5.9, 5.10): portfolio uploads and AI Result."""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from services.ai.ports import ImageProvider, PromptRewriter, RegionParser

# Minimal JPEG: APP0 then the start-of-scan marker the scrubber stops at.
JPEG = b"\xff\xd8\xff\xe0\x00\x10" + b"JFIF\x00" + b"\x00" * 9 + b"\xff\xda\x00\x02\xff\xd9"
JPEG_WITH_EXIF = (
    b"\xff\xd8\xff\xe1\x00\x08EXIF!!\xff\xda\x00\x02\xff\xd9"
)
def upload(storage, key: str, data: bytes) -> None:
    storage.objects[key] = data


def test_portfolio_round_trip(client, booking_setup, adapters, run_worker):
    headers = booking_setup["tenant"]["headers"]
    pid = booking_setup["personnel"]["id"]

    url = client.post(f"/api/v1/personnel/{pid}/portfolio/upload-url", headers=headers,
                      json={"content_type": "image/jpeg"})
    assert url.status_code == 200, url.text
    key = url.json()["storage_key"]
    assert key.startswith(f"portfolio/{pid}/")
    upload(adapters.storage, key, JPEG_WITH_EXIF)

    created = client.post(
        f"/api/v1/personnel/{pid}/portfolio",
        json={"storage_key": key, "description": "Colour"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["position"] == 0
    assert item["url"] == f"https://cdn.test/{key}"
    # EXIF segment is gone; the image data remains.
    assert b"EXIF" not in adapters.storage.objects[key]
    assert adapters.storage.objects[key].startswith(b"\xff\xd8\xff")

    public = client.get(f"/api/v1/personnel/{pid}/portfolio")
    assert public.status_code == 200
    assert [i["id"] for i in public.json()] == [item["id"]]

    moved = client.patch(
        f"/api/v1/personnel/{pid}/portfolio/{item['id']}",
        json={"position": 0, "description": "Cut"},
        headers=headers,
    )
    assert moved.status_code == 200 and moved.json()["description"] == "Cut"

    assert client.delete(f"/api/v1/personnel/{pid}/portfolio/{item['id']}",
                         headers=headers).status_code == 204
    run_worker()
    assert key in adapters.storage.deleted
    assert client.get(f"/api/v1/personnel/{pid}/portfolio").json() == []


def test_portfolio_rejects_a_foreign_or_missing_or_fake_file(client, booking_setup, adapters):
    headers = booking_setup["tenant"]["headers"]
    pid = booking_setup["personnel"]["id"]

    missing = client.post(f"/api/v1/personnel/{pid}/portfolio", headers=headers,
                          json={"storage_key": f"portfolio/{pid}/{uuid.uuid4().hex}.jpg"})
    assert missing.status_code == 409

    other = f"portfolio/{uuid.uuid4()}/x.jpg"
    upload(adapters.storage, other, JPEG)
    foreign = client.post(f"/api/v1/personnel/{pid}/portfolio", headers=headers,
                          json={"storage_key": other})
    assert foreign.status_code == 422

    url = client.post(f"/api/v1/personnel/{pid}/portfolio/upload-url", headers=headers,
                      json={"content_type": "image/jpeg"}).json()
    upload(adapters.storage, url["storage_key"], b"not an image at all!!!!")
    fake = client.post(f"/api/v1/personnel/{pid}/portfolio", headers=headers,
                       json={"storage_key": url["storage_key"]})
    assert fake.status_code == 422
    assert url["storage_key"] in adapters.storage.deleted

    bad_type = client.post(f"/api/v1/personnel/{pid}/portfolio/upload-url", headers=headers,
                           json={"content_type": "image/gif"})
    assert bad_type.status_code == 422


def test_portfolio_reorder_and_staff_scope(client, booking_setup, adapters, make_personnel,
                                           make_staff, make_service):
    headers = booking_setup["tenant"]["headers"]
    pid = booking_setup["personnel"]["id"]
    ids = []
    for label in ("a", "b"):
        url = client.post(f"/api/v1/personnel/{pid}/portfolio/upload-url", headers=headers,
                          json={"content_type": "image/jpeg"}).json()
        upload(adapters.storage, url["storage_key"], JPEG)
        item = client.post(f"/api/v1/personnel/{pid}/portfolio", headers=headers,
                           json={"storage_key": url["storage_key"], "description": label}).json()
        ids.append(item["id"])
    swapped = client.patch(f"/api/v1/personnel/{pid}/portfolio/{ids[1]}", headers=headers,
                           json={"position": 0})
    assert swapped.status_code == 200
    order = [i["id"] for i in client.get(f"/api/v1/personnel/{pid}/portfolio").json()]
    assert order == [ids[1], ids[0]]

    other = make_personnel(booking_setup["tenant"], [make_service(booking_setup["tenant"])["id"]])
    staff = make_staff(booking_setup["tenant"], booking_setup["personnel"])
    denied = client.post(f"/api/v1/personnel/{other['id']}/portfolio/upload-url",
                         headers=staff["headers"], json={"content_type": "image/jpeg"})
    assert denied.status_code == 404
    own = client.post(f"/api/v1/personnel/{pid}/portfolio/upload-url", headers=staff["headers"],
                      json={"content_type": "image/jpeg"})
    assert own.status_code == 200


def subscribe(client, run_worker, user, adapters) -> None:
    from core.config import settings

    settings.stripe_ai_price_id = "price_ai"
    resp = client.post("/api/v1/ai/subscription/checkout", headers=user["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["url"].startswith("https://checkout.stripe.test")
    client.post(
        "/api/v1/webhooks/stripe",
        content=__import__("json").dumps({
            "id": f"evt_{uuid.uuid4().hex[:8]}",
            "type": "customer.subscription.created",
            "data": {"object": {
                "id": "sub_ai",
                "status": "active",
                "customer": "cus_ai",
                "current_period_end": 1900000000,
                "metadata": {"kind": "ai", "customer_id": user["user"]["customer_id"]},
            }},
        }),
        headers={"stripe-signature": "valid-signature", "content-type": "application/json"},
    )
    run_worker()


def photo_job(client, adapters, user, prompt: str) -> dict:
    """A valid generation request: a fresh uploaded photo (consumed per job) + consent."""
    target = client.post("/api/v1/ai/upload-url", headers=user["headers"],
                         json={"content_type": "image/jpeg"}).json()
    upload(adapters.storage, target["storage_key"], JPEG)
    return {"prompt": prompt, "source_storage_key": target["storage_key"],
            "consent_photo_processing": True}


def test_ai_subscription_waiver_is_dev_only(client, make_customer_user, adapters, monkeypatch):
    from core.config import settings

    user = make_customer_user()
    monkeypatch.setattr(settings, "development_mode", True)
    monkeypatch.setattr(settings, "app_env", "development")
    assert client.get("/api/v1/ai/subscription", headers=user["headers"]).json()["active"] is True
    resp = client.post("/api/v1/ai/generations", headers=user["headers"],
                       json=photo_job(client, adapters, user, "short bob"))
    assert resp.status_code == 202, resp.text

    monkeypatch.setattr(settings, "app_env", "production")
    assert client.get("/api/v1/ai/subscription", headers=user["headers"]).json()["active"] is False


def test_ai_text_only_goes_to_the_model_as_written(client, make_customer_user, adapters,
                                                   run_worker, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    created = client.post("/api/v1/ai/generations", headers=user["headers"],
                          json={"prompt": "a bob haircut"})
    assert created.status_code == 202, created.text
    assert client.app.state.services.ai_worker.process_queue() == 1
    # no photo: nothing is wrapped or added to the client's words
    assert adapters.image_provider.calls == [("a bob haircut", False)]


def test_ai_references_and_elements_need_the_clients_photo(client, make_customer_user, adapters,
                                                           run_worker, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    reference = _uploaded(client, adapters, user)
    for extra in (
        {"references": [{"storage_key": reference, "take": ["hair_color"]}]},
        {"elements": ["hair_color"]},
    ):
        resp = client.post("/api/v1/ai/generations", headers=user["headers"],
                           json={"prompt": "black hair", **extra})
        assert resp.status_code == 422, resp.text
    assert adapters.image_provider.calls == []


def test_ai_requires_subscription_and_consent(client, make_customer_user, adapters, run_worker,
                                              monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    denied = client.post("/api/v1/ai/generations", headers=user["headers"],
                         json={"prompt": "a bob haircut"})
    assert denied.status_code == 402

    subscribe(client, run_worker, user, adapters)
    status = client.get("/api/v1/ai/subscription", headers=user["headers"]).json()
    assert status["active"] is True
    assert Decimal(status["price_amount"]) == Decimal("29.99")
    assert status["currency"] == "BYN"
    assert status["monthly_quota"] == 70

    no_consent = client.post(
        "/api/v1/ai/generations", headers=user["headers"],
        json={"prompt": "a bob haircut", "source_storage_key": "ai-src/x/a.jpg"},
    )
    assert no_consent.status_code == 422

    blocked = client.post("/api/v1/ai/generations", headers=user["headers"],
                          json={"prompt": "make it nude please"})
    assert blocked.status_code == 422


def test_ai_generation_is_queued_and_processed(client, make_customer_user, adapters, run_worker,
                                               monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    cid = user["user"]["customer_id"]

    upload_url = client.post("/api/v1/ai/upload-url", headers=user["headers"],
                             json={"content_type": "image/jpeg"}).json()
    upload(adapters.storage, upload_url["storage_key"], JPEG)

    created = client.post(
        "/api/v1/ai/generations", headers=user["headers"],
        json={"prompt": "short bob, warm light", "source_storage_key": upload_url["storage_key"],
              "consent_photo_processing": True},
    )
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "queued"
    assert body["result_url"] is None

    assert client.app.state.services.ai_worker.process_queue() == 1
    done = client.get(f"/api/v1/ai/generations/{body['id']}", headers=user["headers"]).json()
    assert done["status"] == "succeeded"
    assert done["result_url"].endswith(f"ai/{cid}/{body['id']}.png")
    [(prompt, with_photo)] = adapters.image_provider.calls
    assert with_photo
    # the model edits only what the client asked for and keeps the rest of the photo
    assert "Change ONLY this: short bob, warm light" in prompt
    assert "Keep everything else exactly as in the original photo" in prompt
    assert "references" not in prompt
    # the client's photo does not outlive the job
    assert upload_url["storage_key"] in adapters.storage.deleted

    stranger = make_customer_user()
    assert client.get(f"/api/v1/ai/generations/{body['id']}",
                      headers=stranger["headers"]).status_code == 404


def test_ai_quota_and_rejection(client, make_customer_user, adapters, run_worker, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    monkeypatch.setattr(settings, "ai_daily_quota", 1)
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    headers = user["headers"]

    first = client.post("/api/v1/ai/generations", headers=headers,
                        json=photo_job(client, adapters, user, "pixie cut"))
    assert first.status_code == 202
    second = client.post("/api/v1/ai/generations", headers=headers,
                         json=photo_job(client, adapters, user, "pixie cut"))
    assert second.status_code == 429

    adapters.image_provider.reject = True
    # the rejected one must not keep consuming the quota, so raise it
    monkeypatch.setattr(settings, "ai_daily_quota", 5)
    third = client.post("/api/v1/ai/generations", headers=headers,
                        json=photo_job(client, adapters, user, "layered cut"))
    assert third.status_code == 202
    client.app.state.services.ai_worker.process_queue()
    done = client.get(f"/api/v1/ai/generations/{third.json()['id']}", headers=headers).json()
    assert done["status"] == "failed"
    assert "rejected" in done["error"]
    # a failed generation frees the quota
    assert client.post("/api/v1/ai/generations", headers=headers,
                       json=photo_job(client, adapters, user, "layered cut again")
                       ).status_code == 202


def test_ai_parallel_requests_share_one_quota(client, make_customer_user, run_worker, adapters,
                                              monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    monkeypatch.setattr(settings, "ai_daily_quota", 1)
    monkeypatch.setattr(settings, "ai_monthly_quota", 1)
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)

    # Uploads are prepared up front so the threads race only on the quota check.
    bodies = [photo_job(client, adapters, user, "bob") for _ in range(2)]

    def create(body):
        return client.post("/api/v1/ai/generations", headers=user["headers"],
                           json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(create, bodies))
    assert codes == [202, 429]


@pytest.mark.parametrize("bad", ["", "ab"])
def test_prompt_length(client, make_customer_user, bad):
    user = make_customer_user()
    assert client.post("/api/v1/ai/generations", headers=user["headers"],
                       json={"prompt": bad}).status_code == 422


def test_live_camera_is_gone(client, make_customer_user):
    account = make_customer_user()
    assert client.post("/api/v1/ai/camera-ticket", headers=account["headers"]).status_code in (404, 405)
    assert client.get("/camera/health").status_code == 404


# --- providers -----------------------------------------------------------------
def _png_b64() -> str:
    import base64

    return base64.b64encode(b"\x89PNG\r\n\x1a\nok").decode()


def test_cloudflare_provider_sends_photo_and_decodes(monkeypatch):
    import httpx

    from services.ai.provider import CloudflareImageProvider

    seen: dict[str, str | bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.read()
        return httpx.Response(200, json={"result": {"image": _png_b64()}, "success": True})

    provider = CloudflareImageProvider("acc", "tok", "@cf/black-forest-labs/flux-2-klein-4b", 512)
    provider._http = httpx.Client(transport=httpx.MockTransport(handler))
    image = provider.generate("short bob", b"JPEGDATA")
    assert image.data.startswith(b"\x89PNG")
    assert isinstance(seen["url"], str) and seen["url"].endswith(
        "/accounts/acc/ai/run/@cf/black-forest-labs/flux-2-klein-4b"
    )
    assert seen["auth"] == "Bearer tok"
    body = seen["body"]
    assert isinstance(body, bytes)
    assert b'name="input_image_0"' in body and b"JPEGDATA" in body


def test_cloudflare_provider_error_mapping():
    import httpx
    import pytest

    from services.ai.provider import CloudflareImageProvider, PromptRejected
    from services.exceptions import ExternalServiceError

    def make(status: int, text: str) -> CloudflareImageProvider:
        p = CloudflareImageProvider("a", "t", "m", 512)
        p._http = httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(status, text=text))
        )
        return p

    with pytest.raises(PromptRejected):
        make(400, "output flagged by safety").generate("x", None)
    with pytest.raises(ExternalServiceError):
        make(429, "daily neuron limit").generate("x", None)


def test_fallback_provider_skips_unavailable_but_not_rejections():
    import pytest

    from services.ai.ports import GeneratedImage
    from services.ai.provider import FallbackProvider, PromptRejected
    from services.exceptions import ExternalServiceError

    class Down(ImageProvider):
        def generate(self, prompt, source_image, references=()):
            raise ExternalServiceError("down")

    class Ok(ImageProvider):
        def generate(self, prompt, source_image, references=()):
            return GeneratedImage(b"img", Decimal("0"))

    class Reject(ImageProvider):
        def generate(self, prompt, source_image, references=()):
            raise PromptRejected("safety")

    assert FallbackProvider([("a", Down()), ("b", Ok())]).generate("p", None).data == b"img"
    with pytest.raises(PromptRejected):
        FallbackProvider([("a", Reject()), ("b", Ok())]).generate("p", None)
    with pytest.raises(ExternalServiceError):
        FallbackProvider([("a", Down())]).generate("p", None)


def test_auto_provider_tries_cloudflare_before_local(monkeypatch):
    from core.config import settings
    from services.ai.provider import FallbackProvider, build_provider

    monkeypatch.setattr(settings, "ai_provider", "auto")
    monkeypatch.setattr(settings, "cloudflare_account_id", "acc")
    monkeypatch.setattr(settings, "cloudflare_api_token", "tok")
    monkeypatch.setattr(settings, "local_image_url", "http://gpu:8100")
    monkeypatch.setattr(settings, "openai_api_key", "")

    provider = build_provider()
    assert isinstance(provider, FallbackProvider)
    assert [name for name, _ in provider._providers] == ["cloudflare", "local"]


def test_ai_global_daily_limit(client, make_customer_user, adapters, run_worker, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    monkeypatch.setattr(settings, "ai_global_daily_limit", 1)
    monkeypatch.setattr(adapters.image_provider, "free_tier", True, raising=False)
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    headers = user["headers"]
    assert client.post("/api/v1/ai/generations", headers=headers,
                       json=photo_job(client, adapters, user, "pixie cut")).status_code == 202
    assert client.post("/api/v1/ai/generations", headers=headers,
                       json=photo_job(client, adapters, user, "pixie cut")).status_code == 429


def test_ai_global_daily_limit_falls_back_to_non_free_provider(
    client, make_customer_user, adapters, run_worker, monkeypatch
):
    from core.config import settings
    from services.ai.provider import FallbackProvider

    class Free(ImageProvider):
        free_tier = True

        def generate(self, prompt, source_image, references=()):
            raise AssertionError("free tier must be skipped once the cap is reached")

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    monkeypatch.setattr(settings, "ai_global_daily_limit", 1)
    fake = adapters.image_provider
    monkeypatch.setattr(
        adapters, "image_provider", FallbackProvider([("cloudflare", Free()), ("local", fake)])
    )
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    headers = user["headers"]
    for _ in range(2):  # the second one is past the cap, yet still accepted
        assert client.post("/api/v1/ai/generations", headers=headers,
                           json=photo_job(client, adapters, user, "pixie cut")).status_code == 202


def _uploaded(client, adapters, user) -> str:
    target = client.post("/api/v1/ai/upload-url", headers=user["headers"],
                         json={"content_type": "image/jpeg"}).json()
    upload(adapters.storage, target["storage_key"], JPEG)
    return target["storage_key"]


def _reference(key: str, *take: str) -> dict:
    return {"storage_key": key, "take": list(take)}


def test_ai_generation_takes_only_the_chosen_elements(client, make_customer_user, adapters,
                                                      run_worker, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    job = photo_job(client, adapters, user, "")
    first, second = _uploaded(client, adapters, user), _uploaded(client, adapters, user)

    created = client.post(
        "/api/v1/ai/generations", headers=user["headers"],
        json={**job, "references": [_reference(first, "hair_color"),
                                    _reference(second, "nails", "brows")]},
    )
    assert created.status_code == 202, created.text
    assert created.json()["prompt"] == ""

    assert client.app.state.services.ai_worker.process_queue() == 1
    assert adapters.image_provider.references == [2]
    [(prompt, with_photo)] = adapters.image_provider.calls
    assert with_photo
    assert "from image 2 take only the hair colour" in prompt
    assert "from image 3 take only the nails (shape, length and colour) and eyebrows" in prompt
    # no invented "whole look": only what was listed
    assert "look" not in prompt.lower().replace("looks", "")
    for key in [job["source_storage_key"], first, second]:
        assert key in adapters.storage.deleted


def test_ai_reference_without_elements_is_refused(client, make_customer_user, adapters,
                                                  run_worker, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    job = photo_job(client, adapters, user, "")
    key = _uploaded(client, adapters, user)
    for take in ([], ["wings"]):
        resp = client.post("/api/v1/ai/generations", headers=user["headers"],
                           json={**job, "references": [{"storage_key": key, "take": take}]})
        assert resp.status_code == 422, resp.text
    # without references the words are still required
    short = client.post("/api/v1/ai/generations", headers=user["headers"],
                        json=photo_job(client, adapters, user, "ab"))
    assert short.status_code == 422
    assert adapters.image_provider.calls == []


def test_ai_reference_photos_are_checked(client, make_customer_user, adapters, run_worker,
                                         monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    other = make_customer_user()
    foreign = _uploaded(client, adapters, other)

    too_many = [_reference(_uploaded(client, adapters, user), "brows") for _ in range(4)]
    for references in (too_many, [_reference(foreign, "brows")],
                       [_reference("ai-src/missing.jpg", "brows")]):
        job = photo_job(client, adapters, user, "this haircut")
        resp = client.post("/api/v1/ai/generations", headers=user["headers"],
                           json={**job, "references": references})
        assert resp.status_code in (409, 422), resp.text

    job = photo_job(client, adapters, user, "this haircut")
    same = client.post("/api/v1/ai/generations", headers=user["headers"],
                       json={**job, "references": [_reference(job["source_storage_key"], "brows")]})
    assert same.status_code == 422
    key = _uploaded(client, adapters, user)
    twice = client.post("/api/v1/ai/generations", headers=user["headers"],
                        json={**job, "references": [_reference(key, "brows"),
                                                    _reference(key, "nails")]})
    assert twice.status_code == 422


class _Rewriter(PromptRewriter):
    def __init__(self, answer: str | None) -> None:
        self.answer = answer
        self.calls: list[str] = []

    def rewrite(self, prompt: str) -> str | None:
        self.calls.append(prompt)
        return self.answer


@pytest.mark.parametrize(
    ("answer", "sent"),
    [("crop haircut", "crop haircut"), (None, "Кроп")],
)
def test_ai_prompt_is_rewritten_for_the_model(client, make_customer_user, adapters, run_worker,
                                              monkeypatch, answer, sent):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)
    rewriter = _Rewriter(answer)
    monkeypatch.setattr(client.app.state.services.ai_worker, "_rewriter", rewriter)

    created = client.post("/api/v1/ai/generations", headers=user["headers"],
                          json=photo_job(client, adapters, user, "Кроп"))
    assert created.status_code == 202, created.text
    assert client.app.state.services.ai_worker.process_queue() == 1

    assert rewriter.calls == ["Кроп"]
    [(prompt, _)] = adapters.image_provider.calls
    # the model gets the rewrite, or the client's own words when rewriting failed
    assert sent in prompt and "Keep everything else" in prompt
    done = client.get(f"/api/v1/ai/generations/{created.json()['id']}", headers=user["headers"])
    assert done.json()["status"] == "succeeded" and done.json()["prompt"] == "Кроп"


def test_cloudflare_rewriter_reads_the_answer_and_survives_errors():
    import httpx

    from services.ai.rewriter import CloudflarePromptRewriter

    answers = iter([
        httpx.Response(200, json={"result": {"response": ' "Recolour the hair  jet black." '}}),
        httpx.Response(200, json={"result": {"choices": [{"message": {"content": "Add sunglasses"}}]}}),
        httpx.Response(500, json={"errors": ["boom"]}),
        httpx.Response(200, json={"result": {}}),
    ])
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        seen.append(json.loads(request.read()))
        return next(answers)

    rewriter = CloudflarePromptRewriter("acc", "tok", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
    rewriter._http = httpx.Client(transport=httpx.MockTransport(handler))
    assert rewriter.rewrite("Черные волосы") == "Recolour the hair jet black."
    assert rewriter.rewrite("Очки") == "Add sunglasses"
    # the model only translates: the client's words are all it is given
    assert seen[1]["messages"][1]["content"] == "Очки"
    assert rewriter.rewrite("Кроп") is None
    assert rewriter.rewrite("Кроп") is None


def test_rewriter_drops_an_embellished_translation():
    import httpx

    from services.ai.rewriter import CloudflarePromptRewriter, is_faithful

    invented = ("Change the hairstyle to a short textured crop haircut with faded sides, "
                "choppy hair on top about 4 cm long and a short straight fringe")
    assert not is_faithful("Кроп", invented)
    assert is_faithful("Кроп", "crop haircut")
    assert is_faithful("Тёмный цвет волос", "Change the hair colour to dark.")
    assert is_faithful("Кроп", "Change the hairstyle to a crop haircut.")

    rewriter = CloudflarePromptRewriter("acc", "tok", "model")
    rewriter._http = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"result": {"response": invented}})))
    assert rewriter.rewrite("Кроп") is None  # the client's own word goes to the model


def test_cloudflare_provider_sends_reference_photos():
    import httpx

    from services.ai.provider import CloudflareImageProvider

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.read()
        return httpx.Response(200, json={"result": {"image": _png_b64()}, "success": True})

    provider = CloudflareImageProvider("acc", "tok", "@cf/black-forest-labs/flux-2-klein-4b", 512)
    provider._http = httpx.Client(transport=httpx.MockTransport(handler))
    provider.generate("short bob", b"JPEGDATA", [b"REF-ONE", b"REF-TWO"])
    body = seen["body"]
    for index, data in enumerate([b"JPEGDATA", b"REF-ONE", b"REF-TWO"]):
        assert f'name="input_image_{index}"'.encode() in body and data in body


def test_prompt_is_kept_as_is_without_a_photo():
    from services.ai.prompts import compose_prompt

    assert compose_prompt("a bob haircut", False) == "a bob haircut"
    # references and elements cannot apply without a photo
    assert compose_prompt("a bob haircut", False, [["nails"]], ["nails"]) == "a bob haircut"


def test_compose_prompt_lists_exactly_what_may_change():
    from services.ai.prompts import compose_prompt

    plain = compose_prompt("black hair", True)
    assert "Change ONLY this: black hair" in plain and "Keep everything else" in plain
    assert "may change" not in plain and "reference" not in plain

    locked = compose_prompt("black hair", True, elements=["hair_color"])
    assert "Only the hair colour may change." in locked

    mixed = compose_prompt("black hair", True, takes=[["brows"], ["nails", "makeup"]])
    assert "Change ONLY this: black hair; from image 2 take only the eyebrows; " \
           "from image 3 take only the nails (shape, length and colour) and make-up" in mixed
    assert "references only" in mixed


def test_guard_elements_only_when_the_request_is_fully_described():
    from services.ai.prompts import guard_elements

    # free words alone: we do not know which part of the photo they touch
    assert guard_elements("make it nicer", [], []) == []
    assert guard_elements("make it nicer", [], [["brows"]]) == []
    assert guard_elements("", [], [["brows"], ["nails", "brows"]]) == ["brows", "nails"]
    assert guard_elements("black", ["hair_color"], [["brows"]]) == ["hair_color", "brows"]


# --- guard: the rest of the photo is restored pixel for pixel ---------------------
HAIR = 13


class _ColourParser(RegionParser):
    """Stands in for the face parser: a pixel is "hair" when its red channel is high."""

    def __init__(self) -> None:
        self.calls = 0

    def parse(self, image: bytes) -> bytes:
        import io

        from PIL import Image

        self.calls += 1
        with Image.open(io.BytesIO(image)) as img:
            red = img.convert("RGB").split()[0]
        out = io.BytesIO()
        red.point(lambda v: HAIR if v > 200 else 0).save(out, format="PNG")
        return out.getvalue()


def _png(size, paint) -> bytes:
    import io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, (100, 100, 100))
    paint(ImageDraw.Draw(image))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _pixel(data: bytes, xy):
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        return img.convert("RGB").getpixel(xy)


def _original() -> bytes:
    return _png((64, 64), lambda d: d.rectangle((16, 16, 31, 31), fill=(230, 80, 80)))


def _drawn() -> bytes:
    def paint(d):
        d.rectangle((16, 16, 31, 31), fill=(250, 0, 0))  # the requested change
        d.rectangle((52, 52, 63, 63), fill=(0, 255, 0))  # an unrequested one
    return _png((64, 64), paint)


def test_guard_restores_everything_outside_the_requested_element():
    from services.ai.guard import enforce

    parser = _ColourParser()
    guarded = enforce(_original(), _drawn(), ["hair_color"], parser)
    assert guarded is not None and parser.calls == 2
    assert _pixel(guarded, (24, 24)) == (250, 0, 0)       # the change is kept
    assert _pixel(guarded, (58, 58)) == (100, 100, 100)   # the stray edit is undone


def test_guard_gives_no_guarantee_it_cannot_back():
    from services.ai.guard import enforce

    parser = _ColourParser()
    # nails are not located by the parser
    assert enforce(_original(), _drawn(), ["nails"], parser) is None
    assert enforce(_original(), _drawn(), ["hair_color", "nails"], parser) is None
    assert enforce(_original(), _drawn(), [], parser) is None
    # nothing found to anchor on: better the model's picture than the unchanged photo
    flat = _png((64, 64), lambda d: None)
    assert enforce(flat, flat, ["hair_color"], parser) is None
    # an undecodable result
    assert enforce(_original(), b"\x89PNG\r\n\x1a\nresult", ["hair_color"], parser) is None


def test_ai_job_restores_the_rest_of_the_photo(client, make_customer_user, adapters, run_worker,
                                               monkeypatch):
    from core.config import settings
    from services.ai.ports import GeneratedImage

    class Drawn:
        free_tier = False

        def generate(self, prompt, source_image, references=()):
            return GeneratedImage(_drawn(), Decimal("0"))

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    ai = client.app.state.services.ai_worker
    monkeypatch.setattr(ai, "_provider", Drawn())
    monkeypatch.setattr(ai, "_region_parser", _ColourParser())
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)

    target = client.post("/api/v1/ai/upload-url", headers=user["headers"],
                         json={"content_type": "image/png"}).json()
    upload(adapters.storage, target["storage_key"], _original())
    created = client.post("/api/v1/ai/generations", headers=user["headers"], json={
        "prompt": "red hair", "elements": ["hair_color"],
        "source_storage_key": target["storage_key"], "consent_photo_processing": True,
    })
    assert created.status_code == 202, created.text
    assert ai.process_queue() == 1

    done = client.get(f"/api/v1/ai/generations/{created.json()['id']}", headers=user["headers"])
    assert done.json()["status"] == "succeeded"
    result = adapters.storage.objects[
        f"ai/{user['user']['customer_id']}/{created.json()['id']}.png"]
    assert _pixel(result, (24, 24)) == (250, 0, 0)
    assert _pixel(result, (58, 58)) == (100, 100, 100)


def test_ai_job_survives_a_parser_outage_unless_it_is_required(client, make_customer_user,
                                                               adapters, run_worker, monkeypatch):
    from core.config import settings
    from services.ai.ports import GeneratedImage
    from services.exceptions import ExternalServiceError

    class Drawn:
        free_tier = False

        def generate(self, prompt, source_image, references=()):
            return GeneratedImage(_drawn(), Decimal("0"))

    class Down(RegionParser):
        def parse(self, image):
            raise ExternalServiceError("down")

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    ai = client.app.state.services.ai_worker
    monkeypatch.setattr(ai, "_provider", Drawn())
    monkeypatch.setattr(ai, "_region_parser", Down())
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)

    def submit() -> str:
        target = client.post("/api/v1/ai/upload-url", headers=user["headers"],
                             json={"content_type": "image/png"}).json()
        upload(adapters.storage, target["storage_key"], _original())
        resp = client.post("/api/v1/ai/generations", headers=user["headers"], json={
            "prompt": "red hair", "elements": ["hair_color"],
            "source_storage_key": target["storage_key"], "consent_photo_processing": True})
        assert resp.status_code == 202, resp.text
        return resp.json()["id"]

    first = submit()
    ai.process_queue()
    assert client.get(f"/api/v1/ai/generations/{first}",
                      headers=user["headers"]).json()["status"] == "succeeded"

    monkeypatch.setattr(settings, "ai_guard_required", True)
    second = submit()
    ai.process_queue()
    assert client.get(f"/api/v1/ai/generations/{second}",
                      headers=user["headers"]).json()["status"] == "queued"  # retried
