"""Phase 5 (5.9, 5.10): portfolio uploads and AI Result."""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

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

    assert client.app.state.services["ai"].process_queue() == 1
    done = client.get(f"/api/v1/ai/generations/{body['id']}", headers=user["headers"]).json()
    assert done["status"] == "succeeded"
    assert done["result_url"].endswith(f"ai/{cid}/{body['id']}.png")
    assert adapters.image_provider.calls == [("short bob, warm light", True)]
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

    first = client.post("/api/v1/ai/generations", headers=headers, json={"prompt": "pixie cut"})
    assert first.status_code == 202
    second = client.post("/api/v1/ai/generations", headers=headers, json={"prompt": "pixie cut"})
    assert second.status_code == 429

    adapters.image_provider.reject = True
    # the rejected one must not keep consuming the quota, so raise it
    monkeypatch.setattr(settings, "ai_daily_quota", 5)
    third = client.post("/api/v1/ai/generations", headers=headers, json={"prompt": "layered cut"})
    assert third.status_code == 202
    client.app.state.services["ai"].process_queue()
    done = client.get(f"/api/v1/ai/generations/{third.json()['id']}", headers=headers).json()
    assert done["status"] == "failed"
    assert "rejected" in done["error"]
    # a failed generation frees the quota
    assert client.post("/api/v1/ai/generations", headers=headers,
                       json={"prompt": "layered cut again"}).status_code == 202


def test_ai_parallel_requests_share_one_quota(client, make_customer_user, run_worker, adapters,
                                              monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from core.config import settings

    monkeypatch.setattr(settings, "stripe_ai_price_id", "price_ai")
    monkeypatch.setattr(settings, "ai_daily_quota", 1)
    monkeypatch.setattr(settings, "ai_monthly_quota", 1)
    user = make_customer_user()
    subscribe(client, run_worker, user, adapters)

    def create(_):
        return client.post("/api/v1/ai/generations", headers=user["headers"],
                           json={"prompt": "bob"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(create, range(2)))
    assert codes == [202, 429]


@pytest.mark.parametrize("bad", ["", "ab"])
def test_prompt_length(client, make_customer_user, bad):
    user = make_customer_user()
    assert client.post("/api/v1/ai/generations", headers=user["headers"],
                       json={"prompt": bad}).status_code == 422


# --- live AI camera (WS /stream) ---------------------------------------------------------
def _camera_ticket(client, account) -> str:
    resp = client.post("/api/v1/ai/camera-ticket", headers=account["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()["ticket"]


@pytest.mark.parametrize("query", ["", "?ticket=garbage"])
def test_camera_stream_refuses_without_a_valid_ticket(client, query):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(f"/stream{query}"):
        pass
    assert refused.value.code == 1008


def test_camera_stream_refuses_an_access_token_as_ticket(client, make_customer_user):
    from starlette.websockets import WebSocketDisconnect

    account = make_customer_user()
    access = account["tokens"]["access_token"]
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"/stream?ticket={access}"):
        pass


def test_camera_stream_accepts_a_ticket_and_caps_parallel_streams(client, make_customer_user):
    from starlette.websockets import WebSocketDisconnect

    from realtime_camera.stream import MAX_STREAMS_PER_USER

    ticket = _camera_ticket(client, make_customer_user())
    url = f"/stream?ticket={ticket}"
    opened = [client.websocket_connect(url) for _ in range(MAX_STREAMS_PER_USER)]
    for ws in opened:
        ws.__enter__()
    try:
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(url):
            pass
    finally:
        for ws in opened:
            ws.__exit__(None, None, None)
    # Closing frees the slots again.
    with client.websocket_connect(url):
        pass


def test_camera_end_to_end_ticket_frame_roundtrip(client, make_customer_user):
    """Customer signs in -> ticket -> WebSocket -> a frame goes in, a frame comes back."""
    import base64

    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    ok, encoded = cv2.imencode(".jpg", np.full((48, 64, 3), 127, dtype=np.uint8))
    assert ok

    account = make_customer_user()
    ticket = _camera_ticket(client, account)
    with client.websocket_connect(f"/stream?ticket={ticket}") as ws:
        ws.send_json({"image": base64.b64encode(encoded.tobytes()).decode(), "prompt": "warm light"})
        message = ws.receive_json()
        assert "image" in message, message
        assert base64.b64decode(message["image"])[:2] == b"\xff\xd8"  # a JPEG
