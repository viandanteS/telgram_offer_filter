from __future__ import annotations

import re
from typing import Any, Iterable
import unicodedata
from urllib.parse import urlparse

from telethon.helpers import add_surrogate, del_surrogate
from telethon.tl.types import MessageEntityTextUrl

ALLOWED_DOMAINS: tuple[str, ...] = (
    # Amazon retail
    "amazon.it",
    "amazon.de",
    "amazon.fr",
    "amazon.es",
    "amazon.co.uk",
    "amazon.com",
    "amazon.nl",
    "amazon.pl",
    "amazon.se",
    "amazon.com.be",
    # Amazon shortener
    "amzn.to",
    "amzn.eu",
    "amzlink.to",
    "a.co",
    # Zalando
    "zalando.it",
    "zalando.de",
    "zalando.fr",
    "zalando.es",
    "zalando.co.uk",
    "zalando.com",
    "zalando.nl",
    "zalando-prive.it",
    "zalando-lounge.it",
    "zln.do",
)

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_PRICE_HINT_RE = re.compile(r"(?:€|eur\b|\d+[.,]\d{2})", re.IGNORECASE)
_BOILERPLATE_RE = re.compile(
    r"(?:"
    r"seguici\s+su|canale\s+whatsapp|gruppo\s+whatsapp|canale\s+telegram|"
    r"unisciti\s+al\s+canale|in\s+qualit[aà]\s+di\s+affiliato\s+amazon|"
    r"come\s+affiliato\s+amazon|link\s+affiliat[oi]|condividi\s+con\s+gli\s+amici|"
    r"attiva\s+le\s+notifiche"
    r")",
    re.IGNORECASE,
)


def is_allowed_url(url: str) -> bool:
    """Verifica che l'URL sia HTTP(S) e appartenga esattamente a un dominio consentito."""
    if not url or not isinstance(url, str):
        return False

    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False

    if parsed.scheme.lower() not in {"http", "https"}:
        return False

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False

    return any(host == domain or host.endswith(f".{domain}") for domain in ALLOWED_DOMAINS)


def _trim_url_punctuation(url: str) -> str:
    return url.rstrip(".,;:!?)")


def extract_allowed_urls(text: str) -> list[str]:
    """Estrae gli URL consentiti dal testo preservando l'ordine e rimuovendo duplicati."""
    if not text:
        return []

    seen: set[str] = set()
    urls: list[str] = []
    for match in _URL_RE.findall(text):
        cleaned = _trim_url_punctuation(match)
        if cleaned and is_allowed_url(cleaned) and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def _iter_button_urls(reply_markup: Any) -> Iterable[tuple[str, str]]:
    rows = getattr(reply_markup, "rows", None)
    if not rows:
        return

    for row in rows:
        buttons = getattr(row, "buttons", None) or []
        for button in buttons:
            url = getattr(button, "url", None)
            if not url:
                btn_type = getattr(button, "type", None)
                url = getattr(btn_type, "url", None)
            if isinstance(url, str) and url.strip():
                label = getattr(button, "text", "") or ""
                yield label.strip(), url.strip()


def expand_hidden_links(
    text: str,
    entities: Iterable[Any] | None = None,
    reply_markup: Any | None = None,
) -> str:
    """
    Espande i link nascosti (`MessageEntityTextUrl`) usando coordinate UTF-16 corrette
    e accoda eventuali URL validi dai bottoni inline.
    """
    if not text:
        return ""

    result = text
    if entities:
        hidden_links = [
            ent
            for ent in entities
            if isinstance(ent, MessageEntityTextUrl)
            and getattr(ent, "url", None)
            and is_allowed_url(ent.url)
        ]
        if hidden_links:
            surrogate = add_surrogate(result)
            # Ordine decrescente per non invalidare gli offset precedenti durante l'inserimento
            hidden_links.sort(key=lambda ent: (ent.offset, ent.length), reverse=True)
            for ent in hidden_links:
                inserimento = max(0, min(len(surrogate), ent.offset + ent.length))
                surrogate = surrogate[:inserimento] + f" {ent.url} " + surrogate[inserimento:]
            result = del_surrogate(surrogate)

    if reply_markup is not None:
        existing_urls = set(extract_allowed_urls(result))
        extra_lines: list[str] = []
        for label, url in _iter_button_urls(reply_markup):
            cleaned_url = _trim_url_punctuation(url)
            if is_allowed_url(cleaned_url) and cleaned_url not in existing_urls:
                existing_urls.add(cleaned_url)
                if label:
                    extra_lines.append(f"{label}: {cleaned_url}")
                else:
                    extra_lines.append(cleaned_url)
        if extra_lines:
            result = f"{result}\n" + "\n".join(extra_lines)

    return result


def sanitize_text(text: str) -> str:
    """Normalizza Unicode, rimuove caratteri invisibili, link non consentiti e footer spam."""
    if not text:
        return ""

    normalized = unicodedata.normalize("NFKC", text)
    normalized = _INVISIBLE_CHARS_RE.sub("", normalized)

    def _strip_disallowed(match: re.Match[str]) -> str:
        raw_url = match.group(0)
        cleaned = _trim_url_punctuation(raw_url)
        if is_allowed_url(cleaned):
            return raw_url
        trailing = raw_url[len(cleaned) :]
        return trailing

    normalized = _URL_RE.sub(_strip_disallowed, normalized)

    cleaned_lines: list[str] = []
    previous_blank = False
    for raw_line in normalized.splitlines():
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            if not previous_blank and cleaned_lines:
                cleaned_lines.append("")
            previous_blank = True
            continue

        has_allowed_url = bool(extract_allowed_urls(line))
        has_price_hint = bool(_PRICE_HINT_RE.search(line))
        if not has_allowed_url and not has_price_hint and _BOILERPLATE_RE.search(line):
            continue

        cleaned_lines.append(line)
        previous_blank = False

    while cleaned_lines and not cleaned_lines[-1]:
        cleaned_lines.pop()

    return "\n".join(cleaned_lines)


def prepare_message_text(
    raw_text: str,
    entities: Iterable[Any] | None = None,
    reply_markup: Any | None = None,
) -> str:
    """Pipeline completa di espansione link nascosti/bottoni e sanitizzazione testo."""
    expanded = expand_hidden_links(raw_text, entities=entities, reply_markup=reply_markup)
    return sanitize_text(expanded)
