from __future__ import annotations

import json
import httpx
import pytest

from config import RuntimeState
from filters import OfferFilter
from http_client import HttpClientManager
from link_resolver import LinkResolver
from llm_extractor import (
    LLMExtractor,
    ModelCooldownTracker,
    parse_discount,
    parse_llm_json,
    parse_price,
)
from stats import DailyStats
from conftest import make_test_settings


def test_parse_price_and_discount():
    assert parse_price("49,99€") == 49.99
    assert parse_price("1.299,90 €") == 1299.90
    assert parse_price("29.99") == 29.99
    assert parse_price(None) == 0.0
    assert parse_discount("55%") == 55
    assert parse_discount("-60") == 60
    assert parse_discount("invalid") == 0


def test_parse_llm_json_handles_empty_markdown_and_objects():
    assert parse_llm_json("```json\n[]\n```") == []
    assert parse_llm_json('```json\n{"offers": []}\n```') == []
    res = parse_llm_json('Ecco il JSON: {"offers": [{"product_name": "Nike Tee"}]}')
    assert len(res) == 1
    assert res[0]["product_name"] == "Nike Tee"


def test_cooldown_tracker_exponential_5_to_50():
    now = 10.0
    tracker = ModelCooldownTracker(clock=lambda: now)

    d1 = tracker.record_429("model-a")
    assert d1 == 5.0
    assert tracker.remaining_cooldown("model-a") == 5.0

    now += 6.0
    d2 = tracker.record_429("model-a")
    assert d2 == 50.0
    assert tracker.remaining_cooldown("model-a") == 50.0

    tracker.record_success("model-a")
    assert tracker.remaining_cooldown("model-a") == 0.0


@pytest.mark.asyncio
async def test_llm_extractor_recalculates_clickbait_discount_and_sets_temperature():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "openrouter.ai" in str(request.url):
            captured_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "offers": [
                                            {
                                                "product_name": "Giacca Columbia Fake70",
                                                "full_price": "100,00€",
                                                "discounted_price": "70,00€",
                                                "discount_percentage": 70,
                                                "brand": "Columbia",
                                                "link": "https://www.amazon.it/dp/B09V3KXJPB?tag=spam-21",
                                            },
                                            {
                                                "product_name": "Zaino Nike Real60",
                                                "full_price": "100,00€",
                                                "discounted_price": "40,00€",
                                                "discount_percentage": 60,
                                                "brand": "Nike",
                                                "link": "https://www.amazon.it/dp/B08N5WRWNW?tag=spam-21",
                                            },
                                        ]
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    http_mgr = HttpClientManager()
    http_mgr._build_client = lambda: httpx.AsyncClient(transport=transport)  # type: ignore[method-assign]

    settings = make_test_settings(primary_model="google/gemini-2.0-flash", fallback_models=[])
    state = RuntimeState.from_settings(settings)
    flt = OfferFilter(state)
    resolver = LinkResolver(affiliate_tag=None, http_manager=HttpClientManager())
    stats = DailyStats()

    extractor = LLMExtractor(
        settings=settings,
        offer_filter=flt,
        link_resolver=resolver,
        stats=stats,
        http_manager=http_mgr,
    )

    offers = await extractor.extract_offers("test batch")
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["temperature"] == 0.0
    assert captured_payloads[0]["response_format"] == {"type": "json_object"}

    # Fake70 ha sconto reale 30% -> scartato! Passa solo Real60
    assert len(offers) == 1
    assert offers[0]["product_name"] == "Zaino Nike Real60"
    assert offers[0]["discount_percentage"] == 60
    assert offers[0]["link"] == "https://www.amazon.it/dp/B08N5WRWNW"
    assert offers[0]["camel_url"] == "https://it.camelcamelcamel.com/product/B08N5WRWNW"

    await extractor.close()
    await resolver.close()


@pytest.mark.asyncio
async def test_llm_extractor_429_triggers_cooldown_and_fallback():
    called_models: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        called_models.append(model)
        if model == "primary/free":
            return httpx.Response(429, text="rate limited")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"offers": [{"product_name": "Nike Tee", "full_price": 50.0, "discounted_price": 20.0, "discount_percentage": 60, "brand": "Nike", "link": "https://www.amazon.it/dp/B012345678"}]}'
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    http_mgr = HttpClientManager()
    http_mgr._build_client = lambda: httpx.AsyncClient(transport=transport)  # type: ignore[method-assign]

    settings = make_test_settings(
        primary_model="primary/free",
        fallback_models=["fallback/model-b"],
    )
    state = RuntimeState.from_settings(settings)
    stats = DailyStats()
    cooldown = ModelCooldownTracker()
    extractor = LLMExtractor(
        settings=settings,
        offer_filter=OfferFilter(state),
        link_resolver=LinkResolver(),
        stats=stats,
        http_manager=http_mgr,
        cooldown_tracker=cooldown,
        sleep_fn=fake_sleep,
    )

    offers = await extractor.extract_offers("batch 1")
    assert len(offers) == 1
    assert called_models == ["primary/free", "fallback/model-b"]
    assert sleeps == [5.0]
    assert stats.llm_rate_limits_429 == 1
    assert cooldown.remaining_cooldown("primary/free") > 0.0

    # Seconda chiamata: primary/free è in cooldown -> salta direttamente al fallback!
    called_models.clear()
    sleeps.clear()
    offers2 = await extractor.extract_offers("batch 2")
    assert len(offers2) == 1
    assert called_models == ["fallback/model-b"]
    assert sleeps == []

    await extractor.close()


@pytest.mark.asyncio
async def test_llm_extractor_consecutive_429_backoff_5s_then_50s_and_404_quarantine():
    called_models: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        called_models.append(model)
        if model == "dead/model:free":
            return httpx.Response(404, text="model removed")
        return httpx.Response(429, text="rate limited")

    transport = httpx.MockTransport(handler)
    http_mgr = HttpClientManager()
    http_mgr._build_client = lambda: httpx.AsyncClient(transport=transport)  # type: ignore[method-assign]

    settings = make_test_settings(
        primary_model="dead/model:free",
        fallback_models=["m1:free", "m2:free", "m3:free"],
    )
    state = RuntimeState.from_settings(settings)
    stats = DailyStats()
    cooldown = ModelCooldownTracker()
    extractor = LLMExtractor(
        settings=settings,
        offer_filter=OfferFilter(state),
        link_resolver=LinkResolver(),
        stats=stats,
        http_manager=http_mgr,
        cooldown_tracker=cooldown,
        sleep_fn=fake_sleep,
    )

    offers = await extractor.extract_offers("batch 1")
    assert offers == []
    # dead/model:free -> 404 (0s sleep, quarantena 6h), m1 -> 429 (attende 5s), m2 -> 429 (attende 50s), m3 -> 429 (stop)
    assert called_models == ["dead/model:free", "m1:free", "m2:free", "m3:free"]
    assert sleeps == [5.0, 50.0]
    assert cooldown.remaining_cooldown("dead/model:free") > 20000.0

    # Batch successivo: dead/model:free è in quarantena -> non viene più chiamato
    called_models.clear()
    sleeps.clear()
    await extractor.extract_offers("batch 2")
    assert "dead/model:free" not in called_models

    await extractor.close()


@pytest.mark.asyncio
async def test_http_client_manager_recovers_from_stale_connection():
    attempt = 0

    class FakeClient:
        def __init__(self):
            self.is_closed = False

        async def request(self, method: str, url: str, **kwargs):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                raise httpx.RemoteProtocolError("stale keepalive connection")
            return httpx.Response(200, text="ok")

        async def aclose(self):
            self.is_closed = True

    manager = HttpClientManager()
    manager._build_client = FakeClient  # type: ignore[method-assign]
    resp = await manager.request("GET", "https://example.com")
    assert resp.status_code == 200
    assert attempt == 2
    await manager.close()
