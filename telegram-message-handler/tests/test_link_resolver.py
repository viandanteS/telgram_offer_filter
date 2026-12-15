from __future__ import annotations

import httpx
import pytest

from http_client import HttpClientManager
from link_resolver import LinkResolver, build_camel_url, clean_amazon_url, extract_asin


def test_extract_asin_variants():
    assert extract_asin("https://www.amazon.it/Giacca-Uomo/dp/B09V3KXJPB/ref=sr_1_1") == "B09V3KXJPB"
    assert extract_asin("https://amazon.de/gp/product/b07p6y8l11?tag=other-21") == "B07P6Y8L11"
    assert extract_asin("https://www.amazon.it/deal?asin=B08N5WRWNW") == "B08N5WRWNW"
    assert extract_asin("https://www.amazon.it/b?node=12345") is None


def test_clean_amazon_url_without_and_with_affiliate_tag():
    dirty = "https://www.amazon.it/Columbia-Giacca/dp/B09V3KXJPB/ref=cm_sw_r?tag=altrui-21&utm_source=tg&psc=1"

    clean_no_tag = clean_amazon_url(dirty, affiliate_tag=None)
    assert clean_no_tag.canonical_url == "https://www.amazon.it/dp/B09V3KXJPB"
    assert clean_no_tag.product_key == "amazon:B09V3KXJPB"
    assert clean_no_tag.camel_url == "https://it.camelcamelcamel.com/product/B09V3KXJPB"

    clean_with_tag = clean_amazon_url(dirty, affiliate_tag="mio-tag-21")
    assert clean_with_tag.canonical_url == "https://www.amazon.it/dp/B09V3KXJPB?tag=mio-tag-21"
    assert clean_with_tag.camel_url == "https://it.camelcamelcamel.com/product/B09V3KXJPB"


def test_build_camel_url_marketplaces():
    assert build_camel_url("B09V3KXJPB", "www.amazon.de") == "https://de.camelcamelcamel.com/product/B09V3KXJPB"
    assert build_camel_url("B09V3KXJPB", "amazon.co.uk") == "https://uk.camelcamelcamel.com/product/B09V3KXJPB"
    assert build_camel_url("B09V3KXJPB", "amazon.com") == "https://camelcamelcamel.com/product/B09V3KXJPB"


@pytest.mark.asyncio
async def test_link_resolver_expands_short_link_with_head_then_get_fallback():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        if request.method == "HEAD" and str(request.url) == "https://amzn.to/short1":
            return httpx.Response(405)
        if request.method == "GET" and str(request.url) == "https://amzn.to/short1":
            return httpx.Response(
                302,
                headers={
                    "Location": "https://www.amazon.it/Zaino-Test/dp/B08N5WRWNW?tag=spammer-21&linkCode=ll1"
                },
            )
        return httpx.Response(200)

    transport = httpx.MockTransport(handler)
    manager = HttpClientManager(follow_redirects=False)
    manager._build_client = lambda: httpx.AsyncClient(transport=transport, follow_redirects=False)  # type: ignore[method-assign]

    resolver = LinkResolver(affiliate_tag="mytag-21", http_manager=manager)
    text = "Offerta Columbia https://amzn.to/short1 a 49€"
    updated_text, links = await resolver.resolve_message_links(text)

    assert len(links) == 1
    assert links[0].asin == "B08N5WRWNW"
    assert links[0].product_key == "amazon:B08N5WRWNW"
    assert links[0].canonical_url == "https://www.amazon.it/dp/B08N5WRWNW?tag=mytag-21"
    assert links[0].camel_url == "https://it.camelcamelcamel.com/product/B08N5WRWNW"
    assert "https://www.amazon.it/dp/B08N5WRWNW?tag=mytag-21" in updated_text
    assert ("HEAD", "https://amzn.to/short1") in calls
    assert ("GET", "https://amzn.to/short1") in calls
    await resolver.close()


@pytest.mark.asyncio
async def test_link_resolver_rejects_shortlink_redirecting_to_disallowed_domain():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://whatsapp.com/channel/spam"})

    transport = httpx.MockTransport(handler)
    manager = HttpClientManager(follow_redirects=False)
    manager._build_client = lambda: httpx.AsyncClient(transport=transport, follow_redirects=False)  # type: ignore[method-assign]

    resolver = LinkResolver(http_manager=manager)
    resolved = await resolver.resolve_url("https://amzn.to/badredirect")
    assert resolved is None
    await resolver.close()
