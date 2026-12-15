from __future__ import annotations

import hashlib
import re
import time
from typing import Callable, Iterable

_STOPWORDS: frozenset[str] = frozenset(
    {
        "di",
        "da",
        "in",
        "su",
        "per",
        "con",
        "il",
        "lo",
        "la",
        "le",
        "gli",
        "un",
        "una",
        "uno",
        "del",
        "della",
        "dello",
        "dei",
        "delle",
        "the",
        "and",
        "for",
        "of",
        "with",
        "da",
        "uomo",
        "donna",
    }
)


def normalize_for_hash(text: str) -> str:
    """Normalizza il testo per generare un hash SHA-256 stabile tra riformattazioni minori."""
    lowered = text.lower()
    tokens = re.findall(r"[a-z0-9]+", lowered)
    normalized = " ".join(tokens)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _extract_product_tokens(name: str, brand: str | None) -> set[str]:
    clean_name = name.lower().replace("-", " ").replace("/", " ")
    words = {w for w in re.findall(r"\b\w{2,}\b", clean_name) if w not in _STOPWORDS}
    brand_str = (brand or "").lower()
    brand_words = set(re.findall(r"\b\w{2,}\b", brand_str))
    reduced = words - brand_words
    return reduced if reduced else words


def _brands_compatible(brand1: str | None, brand2: str | None) -> bool:
    b1 = (brand1 or "").strip().lower()
    b2 = (brand2 or "").strip().lower()
    if not b1 or b1 == "generico" or not b2 or b2 == "generico":
        return True
    return b1 == b2 or b1 in b2 or b2 in b1


class Deduplicator:
    """Deduplicazione in-memory con TTL (24h default) sia pre-LLM (ASIN/hash) che post-LLM."""

    def __init__(
        self,
        *,
        ttl_seconds: int = 86400,
        max_entries: int = 5000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = max(60, ttl_seconds)
        self._text_hash_ttl = min(self._ttl, 21600)
        self._max_entries = max(100, max_entries)
        self._clock = clock
        self._text_hashes: dict[str, float] = {}
        self._sent_product_keys: dict[str, float] = {}
        self._sent_offers: list[dict] = []

    def _prune(self, now: float) -> None:
        expired_hashes = [k for k, exp in self._text_hashes.items() if exp <= now]
        for k in expired_hashes:
            del self._text_hashes[k]
        while len(self._text_hashes) > self._max_entries:
            oldest = next(iter(self._text_hashes))
            del self._text_hashes[oldest]

        expired_keys = [k for k, exp in self._sent_product_keys.items() if exp <= now]
        for k in expired_keys:
            del self._sent_product_keys[k]
        while len(self._sent_product_keys) > self._max_entries:
            oldest = next(iter(self._sent_product_keys))
            del self._sent_product_keys[oldest]

        self._sent_offers = [item for item in self._sent_offers if item["expires_at"] > now]
        if len(self._sent_offers) > self._max_entries:
            self._sent_offers = self._sent_offers[-self._max_entries :]

    def is_pre_llm_duplicate(
        self,
        text: str,
        product_keys: Iterable[str] = (),
    ) -> tuple[bool, str | None]:
        """
        Controlla prima dell'LLM se il messaggio è già stato visto (hash testo)
        oppure se TUTTI i `product_key` (ASIN/Zalando) nel messaggio sono già stati inviati.
        """
        now = self._clock()
        self._prune(now)

        keys = [k for k in product_keys if k]
        if keys and all(k in self._sent_product_keys for k in keys):
            return True, "product_key"

        text_hash = normalize_for_hash(text)
        if text_hash in self._text_hashes:
            return True, "text_hash"

        self._text_hashes[text_hash] = now + self._text_hash_ttl
        return False, None

    def is_offer_duplicate(
        self,
        product_name: str,
        price: float,
        brand: str | None,
        product_key: str | None = None,
    ) -> bool:
        """Verifica se l'offerta estratta è già stata inviata di recente."""
        now = self._clock()
        self._prune(now)

        if product_key and product_key in self._sent_product_keys:
            return True

        tokens1 = _extract_product_tokens(product_name, brand)
        if not tokens1:
            return False

        for recent in self._sent_offers:
            recent_price = recent["price"]
            if price > 0 and recent_price > 0 and abs(price - recent_price) >= 0.5:
                continue

            if not _brands_compatible(brand, recent["brand"]):
                continue

            tokens2 = recent["tokens"]
            if not tokens2:
                continue

            intersection = tokens1 & tokens2
            union = tokens1 | tokens2
            jaccard = len(intersection) / len(union) if union else 0.0

            if min(len(tokens1), len(tokens2)) < 3:
                if tokens1 <= tokens2 or tokens2 <= tokens1 or jaccard >= 0.75:
                    return True
            else:
                if len(intersection) >= 3 or jaccard >= 0.6:
                    return True

        return False

    def record_sent_offer(
        self,
        product_name: str,
        price: float,
        brand: str | None,
        product_key: str | None = None,
    ) -> None:
        """Registra un'offerta inviata con successo per la deduplicazione futura."""
        now = self._clock()
        self._prune(now)

        if product_key:
            self._sent_product_keys[product_key] = now + self._ttl

        self._sent_offers.append(
            {
                "expires_at": now + self._ttl,
                "product_key": product_key,
                "name": product_name,
                "price": float(price or 0.0),
                "brand": brand,
                "tokens": _extract_product_tokens(product_name, brand),
            }
        )
