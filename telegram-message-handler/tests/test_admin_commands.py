from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from admin_commands import AdminCommandHandler
from config import RuntimeState
from llm_extractor import ModelCooldownTracker
from stats import DailyStats
from conftest import make_test_settings


class FakeEvent:
    def __init__(self, text: str, username: str | None, *, is_private: bool = True, user_id: int = 1):
        self.is_private = is_private
        self.message = SimpleNamespace(message=text)
        self._sender = SimpleNamespace(username=username, id=user_id)
        self.replies: list[tuple[str, dict]] = []

    async def get_sender(self):
        return self._sender

    async def reply(self, text: str, **kwargs):
        self.replies.append((text, kwargs))


def _make_handler():
    settings = make_test_settings(admin_username="jiinchuuriki95")
    state = RuntimeState.from_settings(settings)
    stats = DailyStats()
    stats.record_offer_sent()
    cooldown = ModelCooldownTracker()
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=500)
    handler = AdminCommandHandler(
        settings=settings,
        runtime_state=state,
        stats=stats,
        cooldown_tracker=cooldown,
        get_health_info=lambda: (True, {"client_connected": True, "worker_alive": True}),
        queue=queue,
    )
    return handler, state


@pytest.mark.asyncio
async def test_admin_commands_authorized_only_for_jiinchuuriki95_in_dm():
    handler, _ = _make_handler()

    # Altro utente -> rifiutato
    ev_other = FakeEvent("/status", "altro_utente", is_private=True)
    assert await handler.handle_event(ev_other) is False
    assert ev_other.replies == []

    # Gruppo pubblico anche se username combacia -> rifiutato
    ev_group = FakeEvent("/status", "jiinchuuriki95", is_private=False)
    assert await handler.handle_event(ev_group) is False
    assert ev_group.replies == []

    # Admin autorizzato in privato -> accettato
    ev_admin = FakeEvent("/status", "Jiinchuuriki95", is_private=True)
    assert await handler.handle_event(ev_admin) is True
    assert len(ev_admin.replies) == 1
    assert "Client Telegram:" in ev_admin.replies[0][0]
    assert "Worker:" in ev_admin.replies[0][0]


@pytest.mark.asyncio
async def test_admin_commands_pause_play_stats_keywords_min_discount():
    handler, state = _make_handler()

    ev_stats = FakeEvent("/stats", "jiinchuuriki95")
    assert await handler.handle_event(ev_stats) is True
    assert "Offerte inviate oggi:" in ev_stats.replies[0][0]
    assert "<b>1</b>" in ev_stats.replies[0][0]

    ev_pause = FakeEvent("/pause", "jiinchuuriki95")
    assert await handler.handle_event(ev_pause) is True
    assert state.is_paused is True
    assert "in pausa" in ev_pause.replies[0][0].lower()

    ev_play = FakeEvent("/play", "jiinchuuriki95")
    assert await handler.handle_event(ev_play) is True
    assert state.is_paused is False
    assert "riattivato" in ev_play.replies[0][0].lower()

    ev_kw = FakeEvent("/keywords", "jiinchuuriki95")
    assert await handler.handle_event(ev_kw) is True
    assert "columbia" in ev_kw.replies[0][0]

    ev_addkw = FakeEvent("/addkw salomon, patagonia", "jiinchuuriki95")
    assert await handler.handle_event(ev_addkw) is True
    assert "salomon" in state.keywords and "patagonia" in state.keywords

    ev_min = FakeEvent("/min_discount 65", "jiinchuuriki95")
    assert await handler.handle_event(ev_min) is True
    assert state.min_discount_percent == 65
