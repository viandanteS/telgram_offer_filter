from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import re
import time
from typing import Callable
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlparse, urlunparse

import httpx

from http_client import HttpClientManager
from sanitizer import extract_allowed_urls, is_allowed_url

logger = logging.getLogger(__name__)

SHORT_DOMAINS: frozenset[str] = frozenset(
    {"amzn.to", "amzn.eu", "amzlink.to", "a.co", "zln.do"}
)

_ASIN_PATH_RE = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|exec/obidos/asin|o/asin)/([A-Z0-9]{10})(?:[/?#]|$)",
    re.IGNORECASE,
)
_ASIN_GENERIC_RE = re.compile(r"^[A-Z0-9]{10}$", re.IGNORECASE)
_AMAZON_BASE_DOMAIN_RE = re.compile(
    r"(amazon\.(?:co\.uk|com\.be|com\.au|it|de|fr|es|com|nl|pl|se|ca))$",
    re.IGNORECASE,
)

_AMAZON_CAMEL_SUBDOMAINS: dict[str, str] = {
    "amazon.it": "it.camelcamelcamel.com",
    "amazon.de": "de.camelcamelcamel.com",
    "amazon.fr": "fr.camelcamelcamel.com",
    "amazon.es": "es.camelcamelcamel.com",
    "amazon.co.uk": "uk.camelcamelcamel.com",
    "amazon.com": "camelcamelcamel.com",
    "amazon.ca": "ca.camelcamelcamel.com",
    "amazon.com.au": "au.camelcamelcamel.com",
}

_AMAZON_TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "tag",
        "linkcode",
        "linkid",
        "ref",
        "ref_",
        "ascsubtag",
        "camp",
        "creative",
        "creativeasin",
        "psc",
        "fbclid",
        "gclid",
        "dchild",
        "qid",
        "sr",
        "keywords",
        "dib",
        "dib_tag",
        "sprefix",
        "crid",
        "th",
        "smid",
        "ie",
    }
)

_ZALANDO_TRACKING_PARAMS: frozenset[str] = frozenset(
    {"wmc", "opc", "clickid", "gclid", "fbclid", "awc", "zanpid"}
)


@dataclass(frozen=True)
class ResolvedLink:
    """Rappresenta un URL canonico risolto e normalizzato."""

    original_url: str
    canonical_url: str
    store: str
    product_key: str | None = None
    asin: str | None = None
    marketplace: str | None = None
    camel_url: str | None = None


def extract_asin(url: str) -> str | None:
    """Estrae l'ASIN a 10 caratteri da URL Amazon (path o query parameter)."""
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None

    match = _ASIN_PATH_RE.search(parsed.path or "")
    if match:
        return match.group(1).upper()

    for key, value in parse_qsl(parsed.query, keep_blank_values=False):
        if key.lower() == "asin" and _ASIN_GENERIC_RE.match(value.strip()):
            return value.strip().upper()

    return None


def _extract_amazon_domain(hostname: str) -> str | None:
    match = _AMAZON_BASE_DOMAIN_RE.search(hostname.lower().rstrip("."))
    return match.group(1).lower() if match else None


def build_camel_url(asin: str, hostname: str) -> str:
    """Costruisce l'URL CamelCamelCamel coerente con il marketplace Amazon."""
    domain = _extract_amazon_domain(hostname) or "amazon.it"
    camel_host = _AMAZON_CAMEL_SUBDOMAINS.get(domain, "it.camelcamelcamel.com")
    return f"https://{camel_host}/product/{asin.upper()}"


def clean_amazon_url(
    url: str,
    affiliate_tag: str | None = None,
    *,
    original_url: str | None = None,
) -> ResolvedLink:
    """Pulisce un URL Amazon rimuovendo tag altrui e applicando il tag configurato (se presente)."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    base_domain = _extract_amazon_domain(host) or host
    canonical_host = f"www.{base_domain}" if base_domain.startswith("amazon.") else host
    tag = affiliate_tag.strip() if affiliate_tag and affiliate_tag.strip() else None

    asin = extract_asin(url)
    if asin:
        canonical = f"https://{canonical_host}/dp/{asin}"
        if tag:
            canonical = f"{canonical}?tag={quote(tag, safe='')}"
        return ResolvedLink(
            original_url=original_url or url,
            canonical_url=canonical,
            store="amazon",
            product_key=f"amazon:{asin}",
            asin=asin,
            marketplace=base_domain,
            camel_url=build_camel_url(asin, base_domain),
        )

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _AMAZON_TRACKING_PARAMS
        and not k.lower().startswith(("utm_", "pf_rd_", "pd_rd_"))
    ]
    if tag:
        filtered_params.append(("tag", tag))

    clean_query = urlencode(filtered_params)
    canonical = urlunparse(("https", canonical_host, parsed.path or "/", "", clean_query, ""))
    return ResolvedLink(
        original_url=original_url or url,
        canonical_url=canonical,
        store="amazon",
        product_key=None,
        asin=None,
        marketplace=base_domain,
        camel_url=None,
    )


def clean_zalando_url(url: str, *, original_url: str | None = None) -> ResolvedLink:
    """Pulisce un URL Zalando dai parametri di tracking mantenendo il path canonico."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    path = parsed.path or "/"
    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _ZALANDO_TRACKING_PARAMS
        and not k.lower().startswith(("utm_", "aff_"))
    ]
    clean_query = urlencode(filtered_params)
    canonical = urlunparse(("https", host, path, "", clean_query, ""))

    product_key: str | None = None
    if path.lower().endswith(".html"):
        product_key = f"zalando:{path.lower().rstrip('/')}"

    return ResolvedLink(
        original_url=original_url or url,
        canonical_url=canonical,
        store="zalando",
        product_key=product_key,
        asin=None,
        marketplace=host,
        camel_url=None,
    )


def _is_short_domain(hostname: str) -> bool:
    host = hostname.lower().rstrip(".")
    return any(host == short or host.endswith(f".{short}") for short in SHORT_DOMAINS)


def _classify_store(hostname: str) -> str:
    host = hostname.lower().rstrip(".")
    if "zalando" in host or host == "zln.do" or host.endswith(".zln.do"):
        return "zalando"
    if "amazon" in host or host in {"amzn.to", "amzn.eu", "amzlink.to", "a.co"}:
        return "amazon"
    return "other"


class LinkResolver:
    """Risolve short-link, estrae ASIN/product_key, gestisce tag affiliato e link Camel."""

    def __init__(
        self,
        *,
        affiliate_tag: str | None = None,
        http_manager: HttpClientManager | None = None,
        cache_ttl_seconds: int = 86400,
        max_cache_entries: int = 2000,
        max_redirects: int = 5,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._affiliate_tag = affiliate_tag.strip() if affiliate_tag and affiliate_tag.strip() else None
        self._http_manager = http_manager or HttpClientManager(
            timeout=6.0,
            follow_redirects=False,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
            },
            keepalive_expiry=20.0,
        )
        self._cache_ttl = max(60, cache_ttl_seconds)
        self._max_cache_entries = max(100, max_cache_entries)
        self._max_redirects = max(1, max_redirects)
        self._clock = clock
        self._semaphore = asyncio.Semaphore(5)
        self._cache: dict[str, tuple[float, ResolvedLink | None]] = {}

    def _prune_cache(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._cache.items() if exp <= now]
        for k in expired:
            del self._cache[k]
        while len(self._cache) >= self._max_cache_entries:
            oldest_key = next(iter(self._cache))
            del self._cache[oldest_key]

    def _build_resolved(self, final_url: str, *, original_url: str) -> ResolvedLink | None:
        if not is_allowed_url(final_url):
            return None

        host = (urlparse(final_url).hostname or "").lower().rstrip(".")
        store = _classify_store(host)
        if store == "amazon" and not _is_short_domain(host):
            return clean_amazon_url(
                final_url,
                affiliate_tag=self._affiliate_tag,
                original_url=original_url,
            )
        if store == "zalando" and not _is_short_domain(host):
            return clean_zalando_url(final_url, original_url=original_url)

        return ResolvedLink(
            original_url=original_url,
            canonical_url=final_url,
            store=store,
            product_key=None,
            asin=extract_asin(final_url),
            marketplace=host or None,
            camel_url=None,
        )

    async def _follow_short_link(self, url: str) -> tuple[str | None, bool]:
        """
        Segue i redirect di uno short-link senza scaricare il body HTML.
        Ritorna `(url_finale, ok)` dove `ok=False` indica un errore transitorio di rete.
        """
        current_url = url
        async with self._semaphore:
            for _ in range(self._max_redirects):
                try:
                    response = await self._http_manager.request("HEAD", current_url)
                    if response.status_code in {400, 403, 405, 501}:
                        response = await self._http_manager.request(
                            "GET",
                            current_url,
                            headers={"Range": "bytes=0-0"},
                        )
                except (httpx.HTTPError, asyncio.TimeoutError) as exc:
                    logger.warning("Impossibile risolvere short-link %s: %s", current_url, exc)
                    return current_url, False

                if 300 <= response.status_code < 400:
                    location = response.headers.get("location")
                    if not location:
                        break
                    next_url = urljoin(current_url, location.strip())
                    if not is_allowed_url(next_url):
                        logger.info("Short-link %s reindirizza a dominio non consentito.", url)
                        return None, True
                    current_url = next_url
                    host = (urlparse(current_url).hostname or "").lower().rstrip(".")
                    if not _is_short_domain(host) and (
                        extract_asin(current_url) is not None
                        or urlparse(current_url).path.lower().endswith(".html")
                    ):
                        break
                    continue

                break

        return current_url, True

    async def resolve_url(self, url: str) -> ResolvedLink | None:
        """Risolve (se short-link), pulisce e normalizza un URL consentito."""
        cleaned_input = url.strip()
        if not is_allowed_url(cleaned_input):
            return None

        now = self._clock()
        cached = self._cache.get(cleaned_input)
        if cached is not None:
            expires_at, cached_val = cached
            if expires_at > now:
                return cached_val
            del self._cache[cleaned_input]

        host = (urlparse(cleaned_input).hostname or "").lower().rstrip(".")
        if _is_short_domain(host):
            final_url, ok = await self._follow_short_link(cleaned_input)
            if final_url is None:
                self._prune_cache(now)
                self._cache[cleaned_input] = (now + self._cache_ttl, None)
                return None

            resolved = self._build_resolved(final_url, original_url=cleaned_input)
            if ok and resolved is not None:
                self._prune_cache(now)
                self._cache[cleaned_input] = (now + self._cache_ttl, resolved)
            return resolved

        resolved = self._build_resolved(cleaned_input, original_url=cleaned_input)
        self._prune_cache(now)
        self._cache[cleaned_input] = (now + self._cache_ttl, resolved)
        return resolved

    async def resolve_message_links(self, text: str) -> tuple[str, list[ResolvedLink]]:
        """Risolve in parallelo tutti gli URL consentiti nel messaggio e aggiorna il testo."""
        urls = extract_allowed_urls(text)
        if not urls:
            return text, []

        results = await asyncio.gather(*(self.resolve_url(u) for u in urls))
        valid_links: list[ResolvedLink] = []
        replacements: list[tuple[str, str]] = []

        for orig_url, resolved in zip(urls, results):
            if resolved is None:
                replacements.append((orig_url, ""))
            else:
                valid_links.append(resolved)
                if resolved.canonical_url != orig_url:
                    replacements.append((orig_url, resolved.canonical_url))

        updated_text = text
        # Ordine decrescente di lunghezza per evitare sostituzioni parziali su prefissi
        for src, dst in sorted(replacements, key=lambda pair: len(pair[0]), reverse=True):
            updated_text = updated_text.replace(src, dst)

        return updated_text, valid_links

    async def close(self) -> None:
        await self._http_manager.close()
