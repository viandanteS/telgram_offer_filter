from __future__ import annotations

import asyncio
import http.client
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from keep_alive_server import start_web_server
from main import OfferBotApp, format_alert_html
from conftest import make_test_settings


def test_format_alert_html_escapes_special_chars_and_includes_camel():
    html_msg = format_alert_html(
        {
            "product_name": "Giacca <Columbia> _Test_ *Pro*",
            "brand": "Columbia",
            "discount_percentage": 60,
            "full_price": 0.0,
            "discounted_price": 49.90,
            "link": "https://www.amazon.it/dp/B09V3KXJPB",
            "camel_url": "https://it.camelcamelcamel.com/product/B09V3KXJPB",
        }
    )
    assert "&lt;Columbia&gt;" in html_msg
    assert "anziché 0.00€" not in html_msg
    assert "49.90€" in html_msg
    assert "CamelCamelCamel" in html_msg
    assert "https://it.camelcamelcamel.com/product/B09V3KXJPB" in html_msg


def test_keep_alive_server_returns_200_and_503_for_get_head_and_info():
    is_healthy = True

    def check():
        return is_healthy, {"status": "ok" if is_healthy else "degraded"}

    def info():
        return is_healthy, {
            "status": "ok" if is_healthy else "degraded",
            "in_flight_batch_size": 2,
            "providers": "Groq",
        }

    httpd, _ = start_web_server(health_check=check, info_provider=info, port=0)
    port = httpd.server_address[1]
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("HEAD", "/")
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 200
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/info")
        resp_info = conn.getresponse()
        body_info = resp_info.read().decode("utf-8")
        assert resp_info.status == 200
        assert '"in_flight_batch_size": 2' in body_info
        assert '"providers": "Groq"' in body_info
        conn.close()

        is_healthy = False
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/health")
        resp2 = conn.getresponse()
        body2 = resp2.read().decode("utf-8")
        assert resp2.status == 503
        assert "degraded" in body2
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/info")
        resp_info_down = conn.getresponse()
        resp_info_down.read()
        assert resp_info_down.status == 503
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.asyncio
async def test_worker_pause_accumulates_and_play_processes_and_respects_batch_char_limit():
    settings = make_test_settings(
        batch_window_seconds=0.05,
        max_batch_messages=8,
        max_batch_chars=120,
    )
    fake_client = SimpleNamespace(
        is_connected=lambda: True,
        send_message=AsyncMock(),
    )
    app = OfferBotApp(settings, client=fake_client)

    extracted_batches: list[str] = []

    async def fake_extract(text: str):
        extracted_batches.append(text)
        return []

    app.llm_extractor.extract_offers = fake_extract  # type: ignore[method-assign]

    # Mettiamo in pausa e accodiamo 2 messaggi da 90 caratteri (superano 120 insieme)
    app.runtime_state.pause()
    await app.message_queue.put("A" * 90)
    await app.message_queue.put("B" * 90)

    worker = asyncio.create_task(app.message_worker())
    await asyncio.sleep(0.08)
    # Mentre è in pausa i messaggi restano in coda e non vengono inviati all'LLM
    assert extracted_batches == []
    assert app.message_queue.qsize() == 2

    # Riattiviamo con play: i due messaggi devono essere processati in 2 batch separati per il limite caratteri
    app.runtime_state.play()
    await asyncio.wait_for(app.message_queue.join(), timeout=2.0)

    assert len(extracted_batches) == 2
    assert "A" * 90 in extracted_batches[0]
    assert "B" * 90 in extracted_batches[1]

    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    await app.link_resolver.close()
    await app.llm_extractor.close()


@pytest.mark.asyncio
async def test_end_to_end_pipeline_ignores_destination_handles_admin_and_dedups_by_asin():
    from telethon.helpers import add_surrogate
    from telethon.tl.types import MessageEntityTextUrl
    import httpx
    from http_client import HttpClientManager
    from link_resolver import LinkResolver

    def link_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://amzn.to/columbia1":
            return httpx.Response(
                302,
                headers={"Location": "https://www.amazon.it/dp/B09V3KXJPB?tag=altrui-21"},
            )
        return httpx.Response(200)

    link_http = HttpClientManager(follow_redirects=False)
    link_http._build_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(link_handler), follow_redirects=False)  # type: ignore[method-assign]
    resolver = LinkResolver(affiliate_tag=None, http_manager=link_http)

    settings = make_test_settings(
        batch_window_seconds=0.05,
        destination_group=-5158189522,
        admin_username="jiinchuuriki95",
    )
    fake_client = SimpleNamespace(
        is_connected=lambda: True,
        send_message=AsyncMock(),
    )
    app = OfferBotApp(settings, client=fake_client, link_resolver=resolver)
    app.llm_extractor.extract_offers = AsyncMock(  # type: ignore[method-assign]
        return_value=[
            {
                "product_name": "Columbia Giacca Powder",
                "full_price": 150.0,
                "discounted_price": 60.0,
                "discount_percentage": 60,
                "brand": "Columbia",
                "link": "https://www.amazon.it/dp/B09V3KXJPB",
                "product_key": "amazon:B09V3KXJPB",
                "asin": "B09V3KXJPB",
                "camel_url": "https://it.camelcamelcamel.com/product/B09V3KXJPB",
            }
        ]
    )

    worker = asyncio.create_task(app.message_worker())

    # 1. Messaggio dal gruppo di destinazione -> ignorato
    dest_ev = SimpleNamespace(
        is_private=False,
        chat_id=-5158189522,
        message=SimpleNamespace(message="Columbia 60%", entities=None, reply_markup=None),
    )
    await app.handle_incoming_message(dest_ev)
    assert app.stats.messages_received == 0

    # 2. Messaggio offerta con emoji e link nascosto -> processato e inoltrato
    raw = "🔥 𝗖𝗼𝗹𝘂𝗺𝗯𝗶𝗮 Giacca qui"
    surr = add_surrogate(raw)
    ent = MessageEntityTextUrl(offset=surr.index("qui"), length=3, url="https://amzn.to/columbia1")
    deal_ev = SimpleNamespace(
        is_private=False,
        chat_id=-10099999,
        message=SimpleNamespace(message=raw, entities=[ent], reply_markup=None),
    )
    await app.handle_incoming_message(deal_ev)
    await asyncio.wait_for(app.message_queue.join(), timeout=2.0)

    assert fake_client.send_message.await_count == 1
    sent_html = fake_client.send_message.await_args.args[1]
    assert "https://www.amazon.it/dp/B09V3KXJPB" in sent_html
    assert "altrui-21" not in sent_html
    assert "https://it.camelcamelcamel.com/product/B09V3KXJPB" in sent_html
    assert app.stats.offers_sent == 1

    # 3. Secondo canale con testo diverso ma stesso ASIN -> scartato pre-LLM!
    deal_ev2 = SimpleNamespace(
        is_private=False,
        chat_id=-10088888,
        message=SimpleNamespace(
            message="Super BOMBA Columbia https://www.amazon.it/dp/B09V3KXJPB?tag=altro-21",
            entities=None,
            reply_markup=None,
        ),
    )
    await app.handle_incoming_message(deal_ev2)
    assert app.stats.messages_deduped_pre_llm == 1
    assert app.message_queue.qsize() == 0

    # 4. Comando admin /stats in privato da @jiinchuuriki95 -> risponde con stats e non entra nella pipeline
    admin_replies: list[str] = []

    async def fake_reply(text: str, **kwargs):
        admin_replies.append(text)

    admin_ev = SimpleNamespace(
        is_private=True,
        chat_id=777,
        message=SimpleNamespace(message="/stats", entities=None, reply_markup=None),
        get_sender=AsyncMock(return_value=SimpleNamespace(username="jiinchuuriki95", id=42)),
        reply=fake_reply,
    )
    await app.handle_incoming_message(admin_ev)
    assert len(admin_replies) == 1
    assert "Offerte inviate oggi:" in admin_replies[0]
    assert "<b>1</b>" in admin_replies[0]

    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    await app.link_resolver.close()
    await app.llm_extractor.close()


@pytest.mark.asyncio
async def test_worker_retains_batch_until_llm_succeeds_and_merges_queued_messages():
    from llm_extractor import LLMExtractionFailedError

    settings = make_test_settings(
        batch_window_seconds=0.05,
        max_batch_messages=8,
        max_batch_chars=8000,
    )
    fake_client = SimpleNamespace(
        is_connected=lambda: True,
        send_message=AsyncMock(),
    )
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)
        if len(sleeps) == 1:
            await app.message_queue.put("Messaggio 2 arrivato durante retry")

    app = OfferBotApp(settings, client=fake_client, sleep_fn=fake_sleep)

    attempts: list[str] = []

    async def flaky_extract(text: str):
        attempts.append(text)
        if len(attempts) == 1:
            raise LLMExtractionFailedError("429 round 1", retry_after=2.0)
        if len(attempts) == 2:
            raise LLMExtractionFailedError("429 round 2", retry_after=4.0)
        return [
            {
                "product_name": "Nike Giacca Test",
                "full_price": 100.0,
                "discounted_price": 40.0,
                "discount_percentage": 60,
                "brand": "Nike",
                "link": "https://www.amazon.it/dp/B09V3KXJPB",
                "product_key": "amazon:B09V3KXJPB",
                "asin": "B09V3KXJPB",
                "camel_url": "https://it.camelcamelcamel.com/product/B09V3KXJPB",
            }
        ]

    app.llm_extractor.extract_offers = flaky_extract  # type: ignore[method-assign]

    worker = asyncio.create_task(app.message_worker())
    await app.message_queue.put("Messaggio 1 importante")

    await asyncio.wait_for(app.message_queue.join(), timeout=2.0)

    assert sleeps == [2.0, 4.0]
    assert len(attempts) == 3
    # Messaggio 1 non è mai stato perso e Messaggio 2 è stato accodato nel batch al retry
    assert "Messaggio 1 importante" in attempts[0]
    assert "Messaggio 1 importante" in attempts[1]
    assert "Messaggio 2 arrivato durante retry" in attempts[1]
    assert "Messaggio 1 importante" in attempts[2]
    assert fake_client.send_message.await_count == 1
    assert app.in_flight_batch_size == 0
    assert app.stats.llm_batches_sent == 3
    assert app.stats.messages_sent_to_llm == 2

    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    await app.link_resolver.close()
    await app.llm_extractor.close()


@pytest.mark.asyncio
async def test_public_info_excludes_secrets_and_watchdog_restarts_worker_and_detects_zombie_ping():
    settings = make_test_settings(
        groq_api_key="gsk_super_secret",
        openrouter_api_key="sk_or_super_secret",
        api_hash="secret_api_hash",
        session_string="secret_session",
    )
    connected = True
    ping_calls = 0

    async def fake_connect():
        nonlocal connected
        connected = False  # simula fallimento riconnessione

    async def fake_disconnect():
        nonlocal connected
        connected = False

    async def fake_get_me():
        nonlocal ping_calls
        ping_calls += 1
        raise TimeoutError("zombie mtproto socket")

    fake_client = SimpleNamespace(
        is_connected=lambda: connected,
        connect=fake_connect,
        disconnect=fake_disconnect,
        get_me=fake_get_me,
        send_message=AsyncMock(),
    )
    app = OfferBotApp(
        settings,
        client=fake_client,
        watchdog_interval_seconds=0.02,
        watchdog_ping_interval_seconds=0.01,
    )
    app.in_flight_batch_size = 2

    # 1. get_public_info non espone alcun dato sensibile
    healthy_before, public_info = app.get_public_info()
    assert healthy_before is False  # worker_task non ancora avviato
    serialized = str(public_info)
    for secret in ("gsk_super_secret", "sk_or_super_secret", "secret_api_hash", "secret_session"):
        assert secret not in serialized
    assert public_info["in_flight_batch_size"] == 2
    assert public_info["providers"] == "Groq (primario) → OpenRouter (fallback)"

    # 2. Watchdog riavvia un worker terminato e poi rileva ping zombie -> unhealthy_fatal dopo 3 tentativi
    async def dying_worker():
        raise RuntimeError("boom")

    app.worker_task = asyncio.create_task(dying_worker())
    await asyncio.sleep(0.01)
    assert app.worker_task.done()

    watchdog = asyncio.create_task(app.connection_watchdog())
    await asyncio.wait_for(watchdog, timeout=2.0)

    assert ping_calls >= 1
    assert app.unhealthy_fatal is True
    assert app._stop_event.is_set()
    # Il worker morto è stato sostituito da un nuovo worker vivo prima della chiusura
    assert app.worker_task is not None and not app.worker_task.done()

    app.worker_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await app.worker_task
    await app.link_resolver.close()
    await app.llm_extractor.close()


@pytest.mark.asyncio
async def test_handle_incoming_message_falls_back_on_link_resolve_timeout():
    settings = make_test_settings()
    fake_client = SimpleNamespace(is_connected=lambda: True, send_message=AsyncMock())
    app = OfferBotApp(
        settings,
        client=fake_client,
        link_resolve_timeout_seconds=0.05,
    )

    async def slow_resolve(text: str):
        await asyncio.sleep(0.5)
        return text, []

    app.link_resolver.resolve_message_links = slow_resolve  # type: ignore[method-assign]

    deal_ev = SimpleNamespace(
        is_private=False,
        chat_id=-10099999,
        message=SimpleNamespace(
            message="Offerta Columbia https://amzn.to/lento123 60%",
            entities=None,
            reply_markup=None,
        ),
    )
    await asyncio.wait_for(app.handle_incoming_message(deal_ev), timeout=0.5)

    assert app.message_queue.qsize() == 1
    queued = await app.message_queue.get()
    assert "https://amzn.to/lento123" in queued
    app.message_queue.task_done()
    await app.link_resolver.close()
    await app.llm_extractor.close()
