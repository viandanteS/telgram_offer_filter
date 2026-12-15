from __future__ import annotations

import os
import re
from typing import Any, Iterable

from dotenv import load_dotenv

from config import RuntimeState

load_dotenv()

KEYWORDS = [
    kw.strip().lower()
    for kw in os.getenv("KEYWORDS", "offerta,sconto,promo,amazon").split(",")
    if kw.strip()
]
BLACK_LIST = [
    b.strip().lower()
    for b in os.getenv("BLACK_LIST", "").split(",")
    if b.strip()
]

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def _compile_terms_regex(terms: Iterable[str]) -> re.Pattern[str] | None:
    cleaned = sorted(
        {term.strip().lower() for term in terms if term and term.strip()},
        key=len,
        reverse=True,
    )
    if not cleaned:
        return None
    alternatives = "|".join(re.escape(term) for term in cleaned)
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def strip_urls(text: str) -> str:
    """Rimuove gli URL prima del matching testuale per evitare falsi positivi negli hash."""
    if not text:
        return ""
    return _URL_RE.sub(" ", text)


class OfferFilter:
    """Gestisce pre-filtro locale e validazione post-LLM usando regex con word-boundary."""

    def __init__(self, runtime_state: RuntimeState) -> None:
        self._state = runtime_state
        self._compiled_version = -1
        self._keywords_re: re.Pattern[str] | None = None
        self._blacklist_re: re.Pattern[str] | None = None
        self._sync_patterns()

    def _sync_patterns(self) -> None:
        if self._compiled_version == self._state.version:
            return
        self._keywords_re = _compile_terms_regex(self._state.keywords)
        self._blacklist_re = _compile_terms_regex(self._state.black_list)
        self._compiled_version = self._state.version

    def pre_filter(self, text: str) -> bool:
        """
        Ritorna True se il messaggio merita di essere inviato all'LLM.
        La blacklist ha priorità assoluta rispetto alle keyword.
        """
        if not text:
            return False

        self._sync_patterns()
        clean_text = strip_urls(text)

        if self._blacklist_re is not None and self._blacklist_re.search(clean_text):
            return False

        if self._keywords_re is not None and self._keywords_re.search(clean_text):
            return True

        return False

    def matches_blacklist(self, product_name: str, brand: str | None = None) -> bool:
        self._sync_patterns()
        if self._blacklist_re is None:
            return False
        haystack = f"{product_name or ''} {brand or ''}".strip()
        return bool(self._blacklist_re.search(haystack))

    def matches_keywords(self, product_name: str, brand: str | None = None) -> bool:
        self._sync_patterns()
        if self._keywords_re is None:
            return True
        haystack = f"{product_name or ''} {brand or ''}".strip()
        return bool(self._keywords_re.search(haystack))

    def is_valid_offer(self, offer: dict[str, Any]) -> tuple[bool, str | None]:
        """Valida soglia sconto, blacklist e keyword sul singolo prodotto estratto."""
        disc_percent = int(offer.get("discount_percentage") or 0)
        if disc_percent < self._state.min_discount_percent:
            return False, f"sconto insufficiente ({disc_percent}% < {self._state.min_discount_percent}%)"

        product_name = str(offer.get("product_name") or "")
        brand = offer.get("brand")
        brand_str = str(brand) if brand else ""

        if self.matches_blacklist(product_name, brand_str):
            return False, "presenza termine in blacklist"

        if not self.matches_keywords(product_name, brand_str):
            return False, "assenza di keyword nel nome/brand"

        return True, None


def pre_filter(text: str) -> bool:
    """Helper standalone retrocompatibile basato sulle variabili KEYWORDS/BLACK_LIST di modulo."""
    if not text:
        return False

    clean_text = strip_urls(text)
    bl_re = _compile_terms_regex(BLACK_LIST)
    if bl_re is not None and bl_re.search(clean_text):
        return False

    kw_re = _compile_terms_regex(KEYWORDS)
    if kw_re is not None and kw_re.search(clean_text):
        return True

    return False
