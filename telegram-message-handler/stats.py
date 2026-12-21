from __future__ import annotations

from datetime import date, datetime
import time
from typing import Any, Callable
from zoneinfo import ZoneInfo


class DailyStats:
    """Metriche operative giornaliere in-memory con reset automatico a mezzanotte."""

    def __init__(
        self,
        *,
        tz_name: str = "Europe/Rome",
        now_fn: Callable[[], datetime] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tz = ZoneInfo(tz_name)
        self._now_fn = now_fn or (lambda: datetime.now(self._tz))
        self._monotonic_fn = monotonic_fn
        self.started_at_monotonic: float = self._monotonic_fn()
        self.current_date: date = self._now_fn().date()
        self._reset_counters()

    def _reset_counters(self) -> None:
        self.messages_received: int = 0
        self.messages_passed_prefilter: int = 0
        self.messages_deduped_pre_llm: int = 0
        self.messages_sent_to_llm: int = 0
        self.llm_batches_sent: int = 0
        self.llm_rate_limits_429: int = 0
        self.llm_errors: int = 0
        self.llm_raw_products: int = 0
        self.offers_extracted: int = 0
        self.offers_rejected_discount: int = 0
        self.offers_rejected_blacklist: int = 0
        self.offers_rejected_keyword: int = 0
        self.offers_rejected_other: int = 0
        self.offers_deduped_post_llm: int = 0
        self.offers_sent: int = 0
        self.last_message_at: datetime | None = None
        self.last_offer_sent_at: datetime | None = None

    def _ensure_today(self) -> datetime:
        now = self._now_fn()
        today = now.date()
        if today != self.current_date:
            self.current_date = today
            self._reset_counters()
        return now

    def record_message_received(self) -> None:
        now = self._ensure_today()
        self.messages_received += 1
        self.last_message_at = now

    def record_prefilter_passed(self) -> None:
        self._ensure_today()
        self.messages_passed_prefilter += 1

    def record_pre_llm_dedup(self) -> None:
        self._ensure_today()
        self.messages_deduped_pre_llm += 1

    def record_llm_batch(self) -> None:
        self._ensure_today()
        self.llm_batches_sent += 1

    def record_messages_sent_to_llm(self, count: int) -> None:
        self._ensure_today()
        self.messages_sent_to_llm += max(0, count)

    def record_llm_429(self) -> None:
        self._ensure_today()
        self.llm_rate_limits_429 += 1

    def record_llm_error(self) -> None:
        self._ensure_today()
        self.llm_errors += 1

    def record_llm_raw_products(self, count: int) -> None:
        self._ensure_today()
        self.llm_raw_products += max(0, count)

    def record_offer_rejected(self, category: str) -> None:
        self._ensure_today()
        if category == "discount":
            self.offers_rejected_discount += 1
        elif category == "blacklist":
            self.offers_rejected_blacklist += 1
        elif category == "keyword":
            self.offers_rejected_keyword += 1
        else:
            self.offers_rejected_other += 1

    def record_offers_extracted(self, count: int) -> None:
        self._ensure_today()
        self.offers_extracted += max(0, count)

    def record_post_llm_dedup(self) -> None:
        self._ensure_today()
        self.offers_deduped_post_llm += 1

    def record_offer_sent(self) -> None:
        now = self._ensure_today()
        self.offers_sent += 1
        self.last_offer_sent_at = now

    def uptime_str(self) -> str:
        elapsed = max(0, int(self._monotonic_fn() - self.started_at_monotonic))
        days, rem = divmod(elapsed, 86400)
        hours, rem = divmod(rem, 3600)
        minutes, seconds = divmod(rem, 60)
        parts: list[str] = []
        if days:
            parts.append(f"{days}g")
        if hours or days:
            parts.append(f"{hours}h")
        if minutes or hours or days:
            parts.append(f"{minutes}m")
        parts.append(f"{seconds}s")
        return " ".join(parts)

    def snapshot(self) -> dict[str, Any]:
        self._ensure_today()
        return {
            "date": self.current_date.isoformat(),
            "uptime": self.uptime_str(),
            "messages_received": self.messages_received,
            "messages_passed_prefilter": self.messages_passed_prefilter,
            "messages_deduped_pre_llm": self.messages_deduped_pre_llm,
            "messages_sent_to_llm": self.messages_sent_to_llm,
            "llm_batches_sent": self.llm_batches_sent,
            "llm_rate_limits_429": self.llm_rate_limits_429,
            "llm_errors": self.llm_errors,
            "llm_raw_products": self.llm_raw_products,
            "offers_extracted": self.offers_extracted,
            "offers_rejected_discount": self.offers_rejected_discount,
            "offers_rejected_blacklist": self.offers_rejected_blacklist,
            "offers_rejected_keyword": self.offers_rejected_keyword,
            "offers_rejected_other": self.offers_rejected_other,
            "offers_deduped_post_llm": self.offers_deduped_post_llm,
            "offers_sent": self.offers_sent,
            "last_message_at": self.last_message_at.strftime("%H:%M:%S")
            if self.last_message_at
            else "N/D",
            "last_offer_sent_at": self.last_offer_sent_at.strftime("%H:%M:%S")
            if self.last_offer_sent_at
            else "N/D",
        }
