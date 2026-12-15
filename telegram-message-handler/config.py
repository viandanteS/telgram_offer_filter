from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Iterable

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent


def _parse_csv(raw: str) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return items


def _parse_csv_preserve_case(raw: str) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return items


def _parse_int(raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _parse_float(raw: str | None, default: float) -> float:
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


def _parse_destination_group(raw: str | None) -> int | str:
    value = (raw or "-5158189522").strip() or "-5158189522"
    try:
        return int(value)
    except ValueError:
        return value


@dataclass(frozen=True)
class Settings:
    """Configurazione applicativa caricata dalle variabili d'ambiente."""

    api_id: int
    api_hash: str
    session_string: str
    destination_group: int | str
    admin_username: str
    admin_user_id: int | None
    openrouter_api_key: str
    primary_model: str
    fallback_models: list[str]
    llm_temperature: float
    keywords: list[str]
    black_list: list[str]
    min_discount_percent: int
    amazon_affiliate_tag: str | None
    batch_window_seconds: float
    max_batch_messages: int
    max_batch_chars: int
    max_queue_size: int
    dedup_ttl_seconds: int
    groq_api_key: str = ""
    groq_primary_model: str = "openai/gpt-oss-120b"
    groq_fallback_models: list[str] = field(
        default_factory=lambda: ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
    )

    def validate_required(self) -> None:
        """Verifica la presenza delle credenziali obbligatorie all'avvio."""
        missing: list[str] = []
        if self.api_id <= 0:
            missing.append("API_ID")
        if not self.api_hash:
            missing.append("API_HASH")
        if not self.session_string:
            missing.append("SESSION_STRING")
        if not self.groq_api_key and not self.openrouter_api_key:
            missing.append("GROQ_API_KEY o OPENROUTER_API_KEY")

        if missing:
            raise ValueError(
                f"Variabili d'ambiente obbligatorie mancanti o non valide: {', '.join(missing)}"
            )


def load_settings(
    env_file: str | Path | None = None,
    *,
    load_env: bool = True,
) -> Settings:
    """Carica le impostazioni da `.env` / ambiente di processo."""
    if load_env:
        target = Path(env_file) if env_file is not None else BASE_DIR / ".env"
        if target.exists():
            load_dotenv(dotenv_path=target, override=False)
        else:
            load_dotenv(override=False)

    raw_api_id = os.getenv("API_ID", "").strip()
    try:
        api_id = int(raw_api_id) if raw_api_id else 0
    except ValueError as exc:
        raise ValueError(f"API_ID non valido: deve essere un intero ({exc})") from exc

    raw_admin_id = os.getenv("ADMIN_USER_ID", "").strip()
    admin_user_id: int | None = None
    if raw_admin_id:
        try:
            admin_user_id = int(raw_admin_id)
        except ValueError as exc:
            raise ValueError(f"ADMIN_USER_ID non valido: deve essere un intero ({exc})") from exc

    admin_username = os.getenv("ADMIN_USERNAME", "jiinchuuriki95").strip().lstrip("@").lower()
    if not admin_username:
        admin_username = "jiinchuuriki95"

    affiliate_tag = os.getenv("AMAZON_AFFILIATE_TAG", "").strip() or None

    min_discount = _parse_int(os.getenv("MIN_DISCOUNT_PERCENT"), 50)
    min_discount = max(0, min(99, min_discount))

    raw_groq_primary = os.getenv("GROQ_PRIMARY_MODEL", "").strip()
    raw_groq_fallbacks_env = os.getenv("GROQ_FALLBACK_MODELS")
    raw_groq_fallbacks = _parse_csv_preserve_case(raw_groq_fallbacks_env or "")
    raw_groq_models = _parse_csv_preserve_case(os.getenv("GROQ_MODELS", ""))

    if raw_groq_primary:
        groq_primary_model = raw_groq_primary
        if raw_groq_fallbacks_env is not None or raw_groq_models:
            groq_fallback_models = list(
                dict.fromkeys(
                    [
                        *raw_groq_fallbacks,
                        *[m for m in raw_groq_models if m != groq_primary_model],
                    ]
                )
            )
        else:
            groq_fallback_models = ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
    elif raw_groq_models:
        groq_primary_model = raw_groq_models[0]
        groq_fallback_models = list(
            dict.fromkeys(
                [m for m in [*raw_groq_models[1:], *raw_groq_fallbacks] if m != groq_primary_model]
            )
        )
    else:
        groq_primary_model = "openai/gpt-oss-120b"
        groq_fallback_models = (
            raw_groq_fallbacks
            if raw_groq_fallbacks_env is not None
            else ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
        )

    return Settings(
        api_id=api_id,
        api_hash=os.getenv("API_HASH", "").strip(),
        session_string=os.getenv("SESSION_STRING", "").strip(),
        destination_group=_parse_destination_group(os.getenv("DESTINATION_GROUP")),
        admin_username=admin_username,
        admin_user_id=admin_user_id,
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_primary_model=groq_primary_model,
        groq_fallback_models=groq_fallback_models,
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        primary_model=os.getenv("PRIMARY_MODEL", "openrouter/free").strip() or "openrouter/free",
        fallback_models=_parse_csv_preserve_case(os.getenv("FALLBACK_MODELS", "")),
        llm_temperature=_parse_float(os.getenv("LLM_TEMPERATURE"), 0.0),
        keywords=_parse_csv(os.getenv("KEYWORDS", "offerta,sconto,promo,amazon")),
        black_list=_parse_csv(os.getenv("BLACK_LIST", "")),
        min_discount_percent=min_discount,
        amazon_affiliate_tag=affiliate_tag,
        batch_window_seconds=max(0.1, _parse_float(os.getenv("BATCH_WINDOW_SECONDS"), 5.0)),
        max_batch_messages=max(1, _parse_int(os.getenv("MAX_BATCH_MESSAGES"), 8)),
        max_batch_chars=max(500, _parse_int(os.getenv("MAX_BATCH_CHARS"), 8000)),
        max_queue_size=max(10, _parse_int(os.getenv("MAX_QUEUE_SIZE"), 500)),
        dedup_ttl_seconds=max(60, _parse_int(os.getenv("DEDUP_TTL_SECONDS"), 86400)),
    )


@dataclass
class RuntimeState:
    """Stato mutabile a runtime controllato dai comandi admin."""

    keywords: list[str]
    black_list: list[str]
    min_discount_percent: int = 50
    version: int = 0
    resume_event: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.keywords = self._normalize_list(self.keywords)
        self.black_list = self._normalize_list(self.black_list)
        if not 0 <= self.min_discount_percent <= 99:
            raise ValueError("min_discount_percent deve essere compreso tra 0 e 99.")
        self.resume_event.set()

    @staticmethod
    def _normalize_list(items: Iterable[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in items:
            cleaned = item.strip().lower()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                result.append(cleaned)
        return result

    @classmethod
    def from_settings(cls, settings: Settings) -> RuntimeState:
        return cls(
            keywords=list(settings.keywords),
            black_list=list(settings.black_list),
            min_discount_percent=settings.min_discount_percent,
        )

    @property
    def is_paused(self) -> bool:
        return not self.resume_event.is_set()

    def pause(self) -> bool:
        """Mette in pausa il worker. Ritorna True se lo stato è cambiato."""
        was_running = self.resume_event.is_set()
        self.resume_event.clear()
        return was_running

    def play(self) -> bool:
        """Riattiva il worker. Ritorna True se era in pausa."""
        was_paused = not self.resume_event.is_set()
        self.resume_event.set()
        return was_paused

    def add_keywords(self, items: Iterable[str]) -> list[str]:
        added: list[str] = []
        existing = set(self.keywords)
        for item in items:
            cleaned = item.strip().lower()
            if cleaned and cleaned not in existing:
                existing.add(cleaned)
                self.keywords.append(cleaned)
                added.append(cleaned)
        if added:
            self.version += 1
        return added

    def remove_keywords(self, items: Iterable[str]) -> list[str]:
        to_remove = {item.strip().lower() for item in items if item.strip()}
        removed = [kw for kw in self.keywords if kw in to_remove]
        if removed:
            self.keywords = [kw for kw in self.keywords if kw not in to_remove]
            self.version += 1
        return removed

    def add_blacklist(self, items: Iterable[str]) -> list[str]:
        added: list[str] = []
        existing = set(self.black_list)
        for item in items:
            cleaned = item.strip().lower()
            if cleaned and cleaned not in existing:
                existing.add(cleaned)
                self.black_list.append(cleaned)
                added.append(cleaned)
        if added:
            self.version += 1
        return added

    def remove_blacklist(self, items: Iterable[str]) -> list[str]:
        to_remove = {item.strip().lower() for item in items if item.strip()}
        removed = [b for b in self.black_list if b in to_remove]
        if removed:
            self.black_list = [b for b in self.black_list if b not in to_remove]
            self.version += 1
        return removed

    def set_min_discount(self, value: int) -> int:
        if not 0 <= value <= 99:
            raise ValueError("La percentuale minima di sconto deve essere tra 0 e 99.")
        self.min_discount_percent = value
        self.version += 1
        return self.min_discount_percent
