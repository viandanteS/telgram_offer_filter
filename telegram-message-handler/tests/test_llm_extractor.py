from __future__ import annotations

import json
import httpx
import pytest

from config import RuntimeState
from filters import OfferFilter
from http_client import HttpClientManager
from link_resolver import LinkResolver
from llm_extractor import (
    GROQ_URL,
    OPENROUTER_URL,
    LLMExtractionFailedError,
    LLMExtractor,
    ModelCooldownTracker,
    classify_429_response,
    parse_discount,
    parse_duration_seconds,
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


def test_cooldown_tracker_cyclic_2_to_32_and_reset():
    now = 10.0
    tracker = ModelCooldownTracker(clock=lambda: now)

    delays = []
    for _ in range(7):
        d = tracker.record_429("model-a")
        delays.append(d)
        now += d + 0.1

    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 2.0, 4.0]

    tracker.record_success("model-a")
    assert tracker.remaining_cooldown("model-a") == 0.0
    assert tracker.record_429("model-a") == 2.0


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
    assert stats.llm_raw_products == 2
    assert stats.offers_rejected_discount == 1
    assert stats.offers_rejected_keyword == 0
    assert stats.offers_rejected_blacklist == 0
    assert stats.offers_rejected_other == 0

    await extractor.close()
    await resolver.close()


@pytest.mark.asyncio
async def test_llm_extractor_tracks_rejection_reasons():
    payload = {
        "offers": [
            {"product_name": "Giacca Columbia 30", "full_price": 100.0, "discounted_price": 70.0, "discount_percentage": 30, "brand": "Columbia", "link": None},
            {"product_name": "Cover Spigen Ultra", "full_price": 50.0, "discounted_price": 10.0, "discount_percentage": 80, "brand": "Spigen", "link": None},
            {"product_name": "Nike Air scaduta", "full_price": 100.0, "discounted_price": 30.0, "discount_percentage": 70, "brand": "Nike", "link": None},
            {"product_name": "Nike Prezzi Invertiti", "full_price": 50.0, "discounted_price": 80.0, "discount_percentage": 60, "brand": "Nike", "link": None},
            {"product_name": "", "full_price": 100.0, "discounted_price": 20.0, "discount_percentage": 80, "brand": "Nike", "link": None},
            {"product_name": "Nike Felpa OK", "full_price": 100.0, "discounted_price": 40.0, "discount_percentage": 60, "brand": "Nike", "link": None},
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}]})

    http_mgr = HttpClientManager()
    http_mgr._build_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[method-assign]
    settings = make_test_settings(primary_model="openrouter/free", fallback_models=[])
    stats = DailyStats()
    extractor = LLMExtractor(
        settings=settings,
        offer_filter=OfferFilter(RuntimeState.from_settings(settings)),
        link_resolver=LinkResolver(),
        stats=stats,
        http_manager=http_mgr,
    )

    offers = await extractor.extract_offers("batch")
    assert len(offers) == 1
    assert offers[0]["product_name"] == "Nike Felpa OK"
    assert stats.llm_raw_products == 6
    assert stats.offers_rejected_discount == 1
    assert stats.offers_rejected_keyword == 1
    assert stats.offers_rejected_blacklist == 1
    assert stats.offers_rejected_other == 2
    await extractor.close()


@pytest.mark.asyncio
async def test_llm_extractor_429_triggers_immediate_fallback_and_2s_cooldown():
    called_models: list[str] = []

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
    now = 100.0
    cooldown = ModelCooldownTracker(clock=lambda: now)
    extractor = LLMExtractor(
        settings=settings,
        offer_filter=OfferFilter(state),
        link_resolver=LinkResolver(),
        stats=stats,
        http_manager=http_mgr,
        cooldown_tracker=cooldown,
    )

    offers = await extractor.extract_offers("batch 1")
    assert len(offers) == 1
    assert called_models == ["primary/free", "fallback/model-b"]
    assert stats.llm_rate_limits_429 == 1
    assert cooldown.remaining_cooldown("openrouter:primary/free") == 2.0

    # Seconda chiamata entro 2s: primary/free è in cooldown -> salta direttamente al fallback!
    called_models.clear()
    offers2 = await extractor.extract_offers("batch 2")
    assert len(offers2) == 1
    assert called_models == ["fallback/model-b"]

    await extractor.close()


@pytest.mark.asyncio
async def test_llm_extractor_all_429_cycles_2_4_8_16_32_2_and_quarantines_404():
    called_models: list[str] = []
    now = 1000.0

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
        fallback_models=["m1:free", "m2:free"],
    )
    state = RuntimeState.from_settings(settings)
    stats = DailyStats()
    cooldown = ModelCooldownTracker(clock=lambda: now)
    extractor = LLMExtractor(
        settings=settings,
        offer_filter=OfferFilter(state),
        link_resolver=LinkResolver(),
        stats=stats,
        http_manager=http_mgr,
        cooldown_tracker=cooldown,
    )

    observed_waits: list[float] = []
    for _ in range(6):
        with pytest.raises(LLMExtractionFailedError) as exc_info:
            await extractor.extract_offers("batch")
        observed_waits.append(exc_info.value.retry_after)
        now += exc_info.value.retry_after

    assert observed_waits == [2.0, 4.0, 8.0, 16.0, 32.0, 2.0]
    assert cooldown.remaining_cooldown("openrouter:dead/model:free") > 20000.0
    # dead/model:free chiamato solo al primo giro poi quarantena 6h
    assert called_models.count("dead/model:free") == 1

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


def test_classify_429_response_upstream_rpm_and_rpd():
    now_epoch = 1_700_000_000.0

    resp_upstream = httpx.Response(
        429,
        json={
            "error": {
                "message": "Provider returned error: temporarily rate-limited upstream",
                "metadata": {"provider_name": "Google AI Studio"},
            }
        },
    )
    kind_u, reset_u, detail_u = classify_429_response(resp_upstream, now_epoch=now_epoch)
    assert kind_u == "upstream"
    assert reset_u is None
    assert "Google AI Studio" in detail_u

    resp_rpm = httpx.Response(
        429,
        json={
            "error": {
                "message": "Rate limit exceeded: free-models-per-min",
                "metadata": {
                    "limit_source": "openrouter_free_tier_per_minute",
                    "headers": {"X-RateLimit-Reset": str(int((now_epoch + 18) * 1000))},
                },
            }
        },
    )
    kind_m, reset_m, _ = classify_429_response(resp_rpm, now_epoch=now_epoch)
    assert kind_m == "global_rpm"
    assert reset_m == pytest.approx(18.0, abs=0.5)

    resp_rpd = httpx.Response(
        429,
        json={
            "error": {
                "message": "Rate limit exceeded: free-models-per-day",
                "metadata": {
                    "limit_source": "openrouter_free_tier_daily",
                    "headers": {"X-RateLimit-Reset": str(int((now_epoch + 3600) * 1000))},
                },
            }
        },
    )
    kind_d, reset_d, _ = classify_429_response(resp_rpd, now_epoch=now_epoch)
    assert kind_d == "daily_rpd"
    assert reset_d == pytest.approx(3600.0, abs=0.5)


@pytest.mark.asyncio
async def test_llm_extractor_global_rpm_skips_other_free_models_and_daily_rpd_allows_paid_floor():
    import time

    called_models: list[str] = []
    now = 500.0

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        called_models.append(model)
        if model == "m1:free":
            return httpx.Response(
                429,
                json={
                    "error": {
                        "message": "Rate limit exceeded: free-models-per-min",
                        "metadata": {
                            "limit_source": "openrouter_free_tier_per_minute",
                            "headers": {"X-RateLimit-Reset": str(int((time.time() + 15) * 1000))},
                        },
                    }
                },
            )
        if model == "m2:free":
            raise AssertionError("m2:free non dovrebbe essere chiamato dopo blocco RPM globale!")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"offers": []}'}}]})

    transport = httpx.MockTransport(handler)
    http_mgr = HttpClientManager()
    http_mgr._build_client = lambda: httpx.AsyncClient(transport=transport)  # type: ignore[method-assign]

    # Caso 1: solo modelli :free -> m1 prende global_rpm, m2:free viene saltato subito!
    settings_free = make_test_settings(primary_model="m1:free", fallback_models=["m2:free"])
    cooldown = ModelCooldownTracker(clock=lambda: now)
    extractor_free = LLMExtractor(
        settings=settings_free,
        offer_filter=OfferFilter(RuntimeState.from_settings(settings_free)),
        link_resolver=LinkResolver(),
        stats=DailyStats(),
        http_manager=http_mgr,
        cooldown_tracker=cooldown,
    )

    with pytest.raises(LLMExtractionFailedError) as exc_info:
        await extractor_free.extract_offers("batch")
    assert called_models == ["m1:free"]
    assert 12.0 <= exc_info.value.retry_after <= 16.0
    assert "free-pool (RPM)" in cooldown.active_cooldowns()
    await extractor_free.close()

    # Caso 2: daily_rpd su :free + modello floor a pagamento -> salta gli altri :free e usa il paid!
    called_models.clear()
    now += 100.0  # scade il blocco RPM precedente

    def handler_rpd(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        called_models.append(model)
        if model == "m1:free":
            return httpx.Response(
                429,
                json={
                    "error": {
                        "message": "Rate limit exceeded: free-models-per-day",
                        "metadata": {
                            "limit_source": "openrouter_free_tier_daily",
                            "headers": {"X-RateLimit-Reset": str(int((time.time() + 7200) * 1000))},
                        },
                    }
                },
            )
        if model == "m2:free":
            raise AssertionError("m2:free non dovrebbe essere chiamato dopo blocco RPD giornaliero!")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"offers": [{"product_name": "Nike Paid Floor", "full_price": 100.0, "discounted_price": 40.0, "discount_percentage": 60, "brand": "Nike", "link": "https://www.amazon.it/dp/B012345678"}]}'
                        }
                    }
                ]
            },
        )

    http_mgr2 = HttpClientManager()
    http_mgr2._build_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler_rpd))  # type: ignore[method-assign]
    settings_hybrid = make_test_settings(
        primary_model="m1:free",
        fallback_models=["m2:free", "openai/gpt-4o-mini"],
    )
    cooldown2 = ModelCooldownTracker(clock=lambda: now)
    extractor_hybrid = LLMExtractor(
        settings=settings_hybrid,
        offer_filter=OfferFilter(RuntimeState.from_settings(settings_hybrid)),
        link_resolver=LinkResolver(),
        stats=DailyStats(),
        http_manager=http_mgr2,
        cooldown_tracker=cooldown2,
    )

    offers = await extractor_hybrid.extract_offers("batch")
    assert len(offers) == 1
    assert called_models == ["m1:free", "openai/gpt-4o-mini"]
    assert "free-pool (RPD giornaliero)" in cooldown2.active_cooldowns()
    await extractor_hybrid.close()


def test_parse_duration_seconds_and_settings_validation():
    assert parse_duration_seconds("2m59.56s") == pytest.approx(179.56, abs=0.01)
    assert parse_duration_seconds("1h5m") == pytest.approx(3900.0, abs=0.01)
    assert parse_duration_seconds("500ms") == pytest.approx(0.5, abs=0.01)
    assert parse_duration_seconds("12") == pytest.approx(12.0, abs=0.01)
    assert parse_duration_seconds(None) is None

    # Valido con solo Groq
    s_groq = make_test_settings(groq_api_key="gsk_test", openrouter_api_key="")
    s_groq.validate_required()

    # Valido con solo OpenRouter
    s_or = make_test_settings(groq_api_key="", openrouter_api_key="sk-or-test")
    s_or.validate_required()

    # Invalido se mancano entrambe le chiavi
    s_none = make_test_settings(groq_api_key="", openrouter_api_key="")
    with pytest.raises(ValueError, match="GROQ_API_KEY o OPENROUTER_API_KEY"):
        s_none.validate_required()


@pytest.mark.asyncio
async def test_groq_primary_rotates_on_daily_rpd_and_falls_back_to_openrouter():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        calls.append((url, model))

        if url == GROQ_URL:
            assert body.get("response_format") == {"type": "json_object"}
            if model == "openai/gpt-oss-120b":
                return httpx.Response(
                    429,
                    headers={
                        "x-ratelimit-remaining-requests": "0",
                        "x-ratelimit-reset-requests": "1h30m",
                    },
                    json={"error": {"message": "Rate limit reached for requests per day (RPD)"}},
                )
            if model == "qwen/qwen3.8-27b":
                if len([c for c in calls if c[1] == "qwen/qwen3.8-27b"]) == 1:
                    # Primo batch: risponde 200 OK ma segnala 0 richieste rimaste oggi -> rotazione proattiva
                    return httpx.Response(
                        200,
                        headers={
                            "x-ratelimit-remaining-requests": "0",
                            "x-ratelimit-reset-requests": "2h",
                        },
                        json={
                            "choices": [
                                {
                                    "message": {
                                        "content": '{"offers": [{"product_name": "Nike Groq OK", "full_price": 100.0, "discounted_price": 40.0, "discount_percentage": 60, "brand": "Nike", "link": "https://www.amazon.it/dp/B09V3KXJPB"}]}'
                                    }
                                }
                            ]
                        },
                    )
            return httpx.Response(429, json={"error": {"message": "Rate limit reached for RPD"}})

        # Fallback OpenRouter
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"offers": [{"product_name": "Columbia OpenRouter Fallback", "full_price": 200.0, "discounted_price": 80.0, "discount_percentage": 60, "brand": "Columbia", "link": "https://www.amazon.it/dp/B08N5WRWNW"}]}'
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    http_mgr = HttpClientManager()
    http_mgr._build_client = lambda: httpx.AsyncClient(transport=transport)  # type: ignore[method-assign]

    settings = make_test_settings(
        groq_api_key="gsk_fake",
        groq_primary_model="openai/gpt-oss-120b",
        groq_fallback_models=["qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
        openrouter_api_key="sk_or_fake",
        primary_model="nvidia/nemotron-3.5-super-vl:free",
        fallback_models=[],
    )
    now = 1000.0
    cooldown = ModelCooldownTracker(clock=lambda: now)
    extractor = LLMExtractor(
        settings=settings,
        offer_filter=OfferFilter(RuntimeState.from_settings(settings)),
        link_resolver=LinkResolver(),
        stats=DailyStats(),
        http_manager=http_mgr,
        cooldown_tracker=cooldown,
    )

    # Batch 1: gpt-oss-120b ha finito le 100 RPD -> ruota subito su qwen/qwen3.8-27b (OpenRouter NON toccato)
    offers1 = await extractor.extract_offers("batch 1")
    assert len(offers1) == 1
    assert offers1[0]["product_name"] == "Nike Groq OK"
    assert calls == [
        (GROQ_URL, "openai/gpt-oss-120b"),
        (GROQ_URL, "qwen/qwen3.8-27b"),
    ]
    assert cooldown.remaining_cooldown("groq:openai/gpt-oss-120b") > 5000.0
    assert cooldown.remaining_cooldown("groq:qwen/qwen3.8-27b") > 7000.0

    # Batch 2: i primi due Groq sono già in cooldown proattivo -> prova openai/gpt-oss-20b (RPD) -> fallback OpenRouter!
    calls.clear()
    offers2 = await extractor.extract_offers("batch 2")
    assert len(offers2) == 1
    assert offers2[0]["product_name"] == "Columbia OpenRouter Fallback"
    assert calls == [
        (GROQ_URL, "openai/gpt-oss-20b"),
        (OPENROUTER_URL, "nvidia/nemotron-3.5-super-vl:free"),
    ]
    await extractor.close()
