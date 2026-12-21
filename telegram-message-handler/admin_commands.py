from __future__ import annotations

import asyncio
import html
import logging
from typing import Any, Callable

from config import RuntimeState, Settings
from llm_extractor import ModelCooldownTracker
from stats import DailyStats

logger = logging.getLogger(__name__)


class AdminCommandHandler:
    """Gestisce i comandi privati inviati dall'amministratore autorizzato."""

    def __init__(
        self,
        *,
        settings: Settings,
        runtime_state: RuntimeState,
        stats: DailyStats,
        cooldown_tracker: ModelCooldownTracker,
        get_health_info: Callable[[], tuple[bool, dict[str, Any]]],
        queue: asyncio.Queue[str],
        self_user_id_getter: Callable[[], int | None] | None = None,
    ) -> None:
        self._settings = settings
        self._state = runtime_state
        self._stats = stats
        self._cooldown = cooldown_tracker
        self._get_health_info = get_health_info
        self._queue = queue
        self._self_user_id_getter = self_user_id_getter

    async def is_authorized_admin(self, event: Any) -> bool:
        """
        Verifica che l'evento provenga da chat privata dell'admin configurato
        oppure dai Messaggi Salvati del proprietario dello userbot.
        """
        if not getattr(event, "is_private", False):
            return False

        if getattr(event, "out", False):
            self_id = self._self_user_id_getter() if self._self_user_id_getter else None
            return self_id is not None and getattr(event, "chat_id", None) == self_id

        sender = await event.get_sender()
        if sender is None:
            return False

        if self._settings.admin_user_id is not None:
            if getattr(sender, "id", None) != self._settings.admin_user_id:
                return False

        username = (getattr(sender, "username", None) or "").strip().lstrip("@").lower()
        return username == self._settings.admin_username

    @staticmethod
    def _split_csv_args(raw_args: str) -> list[str]:
        return [item.strip().lower() for item in raw_args.split(",") if item.strip()]

    async def handle_event(self, event: Any) -> bool:
        """
        Processa un eventuale comando admin.
        Ritorna True se il messaggio è stato gestito come comando admin autorizzato.
        """
        if not await self.is_authorized_admin(event):
            return False

        raw_text = (getattr(getattr(event, "message", None), "message", None) or "").strip()
        if not raw_text.startswith("/"):
            return False

        parts = raw_text.split(maxsplit=1)
        cmd = parts[0].split("@", 1)[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        reply_html = self._dispatch(cmd, args)
        await event.reply(reply_html, parse_mode="html")
        return True

    def _dispatch(self, cmd: str, args: str) -> str:
        if cmd == "/status":
            return self._cmd_status()
        if cmd == "/info":
            return self._cmd_info()
        if cmd == "/stats":
            return self._cmd_stats()
        if cmd == "/pause":
            return self._cmd_pause()
        if cmd in {"/play", "/resume"}:
            return self._cmd_play()
        if cmd == "/keywords":
            return self._cmd_keywords()
        if cmd == "/addkw":
            return self._cmd_addkw(args)
        if cmd == "/delkw":
            return self._cmd_delkw(args)
        if cmd == "/addbl":
            return self._cmd_addbl(args)
        if cmd == "/delbl":
            return self._cmd_delbl(args)
        if cmd in {"/min_discount", "/mindiscount"}:
            return self._cmd_min_discount(args)
        if cmd in {"/help", "/start"}:
            return self._cmd_help()
        return (
            "❓ Comando non riconosciuto.\n"
            "Usa <code>/help</code> per vedere i comandi disponibili."
        )

    def _providers_label(self) -> str:
        has_groq = bool(self._settings.groq_api_key)
        has_or = bool(self._settings.openrouter_api_key)
        if has_groq and has_or:
            return "Groq (primario) → OpenRouter (fallback)"
        if has_groq:
            return "Groq"
        if has_or:
            return "OpenRouter"
        return "Nessuno"

    def _status_context(self) -> tuple[bool, dict[str, Any], str, str, int]:
        healthy, info = self._get_health_info()
        worker_alive = info.get("worker_alive", False)
        if not worker_alive:
            worker_label = "🔴 Arrestato"
        elif self._state.is_paused:
            worker_label = "⏸️ In pausa (coda in accumulo)"
        else:
            worker_label = "🟢 Attivo"

        cooldowns = self._cooldown.active_cooldowns()
        if cooldowns:
            cd_str = ", ".join(
                f"{html.escape(m)} ({sec}s)" for m, sec in cooldowns.items()
            )
        else:
            cd_str = "Nessuno"

        in_flight = int(info.get("in_flight_batch_size", 0))
        return healthy, info, worker_label, cd_str, in_flight

    def _cmd_status(self) -> str:
        healthy, info, worker_label, cd_str, in_flight = self._status_context()
        client_ok = info.get("client_connected", False)
        tag_label = "Configurato" if self._settings.amazon_affiliate_tag else "Non configurato (link puliti)"
        snap = self._stats.snapshot()

        return (
            f"<b>📡 STATO SERVIZIO</b> ({'🟢 OK' if healthy else '🔴 Degradato'})\n"
            f"• <b>Client Telegram:</b> {'🟢 Connesso' if client_ok else '🔴 Disconnesso'}\n"
            f"• <b>Worker:</b> {worker_label}\n"
            f"• <b>Coda messaggi:</b> {self._queue.qsize()} / {self._settings.max_queue_size} "
            f"(in volo/retry: {in_flight})\n"
            f"• <b>Uptime:</b> {html.escape(snap['uptime'])}\n"
            f"• <b>Provider LLM:</b> {html.escape(self._providers_label())}\n"
            f"• <b>Sconto minimo:</b> {self._state.min_discount_percent}%\n"
            f"• <b>Tag affiliato:</b> {tag_label}\n"
            f"• <b>Cooldown 429 attivi:</b> {cd_str}"
        )

    def _cmd_info(self) -> str:
        healthy, info, worker_label, cd_str, in_flight = self._status_context()
        client_ok = info.get("client_connected", False)
        snap = self._stats.snapshot()
        return (
            f"<b>ℹ️ INFO COMPLETA BOT</b> ({'🟢 OK' if healthy else '🔴 Degradato'})\n"
            f"• <b>Client Telegram:</b> {'🟢 Connesso' if client_ok else '🔴 Disconnesso'} | "
            f"<b>Worker:</b> {worker_label}\n"
            f"• <b>Coda:</b> {self._queue.qsize()} / {self._settings.max_queue_size} "
            f"(in volo/retry: {in_flight})\n"
            f"• <b>Provider LLM:</b> {html.escape(self._providers_label())}\n"
            f"• <b>Sconto minimo:</b> {self._state.min_discount_percent}% | "
            f"<b>Uptime:</b> {html.escape(snap['uptime'])}\n"
            f"• <b>Cooldown attivi:</b> {cd_str}\n\n"
            f"<b>📊 Oggi ({html.escape(snap['date'])})</b>\n"
            f"• <b>Offerte inviate:</b> <b>{snap['offers_sent']}</b> "
            f"(valide: {snap['offers_extracted']} / grezzi: {snap['llm_raw_products']})\n"
            f"• <b>Messaggi ricevuti:</b> {snap['messages_received']} | "
            f"<b>Pre-filter OK:</b> {snap['messages_passed_prefilter']}\n"
            f"• <b>429:</b> {snap['llm_rate_limits_429']} | <b>Errori LLM:</b> {snap['llm_errors']}\n"
            f"• <b>Ultima offerta:</b> {html.escape(snap['last_offer_sent_at'])}"
        )

    def _cmd_stats(self) -> str:
        snap = self._stats.snapshot()
        return (
            f"<b>📊 STATISTICHE GIORNALIERE ({html.escape(snap['date'])})</b>\n"
            f"• <b>Offerte inviate oggi:</b> <b>{snap['offers_sent']}</b>\n"
            f"• <b>Prodotti estratti dall'LLM (grezzi):</b> {snap['llm_raw_products']}\n"
            f"• <b>Offerte valide (post-filtro):</b> {snap['offers_extracted']}\n"
            f"• <b>Scartati post-LLM:</b> "
            f"sconto {snap['offers_rejected_discount']} | "
            f"keyword {snap['offers_rejected_keyword']} | "
            f"blacklist {snap['offers_rejected_blacklist']} | "
            f"altri {snap['offers_rejected_other']}\n"
            f"• <b>Deduplicati post-LLM:</b> {snap['offers_deduped_post_llm']}\n"
            f"• <b>Messaggi ricevuti:</b> {snap['messages_received']}\n"
            f"• <b>Approvati pre-filter:</b> {snap['messages_passed_prefilter']}\n"
            f"• <b>Deduplicati pre-LLM (ASIN/hash):</b> {snap['messages_deduped_pre_llm']}\n"
            f"• <b>Messaggi inviati a LLM:</b> {snap['messages_sent_to_llm']} "
            f"(in {snap['llm_batches_sent']} batch)\n"
            f"• <b>Rate limit 429:</b> {snap['llm_rate_limits_429']} | <b>Errori LLM:</b> {snap['llm_errors']}\n"
            f"• <b>Ultimo messaggio:</b> {html.escape(snap['last_message_at'])}\n"
            f"• <b>Ultima offerta inviata:</b> {html.escape(snap['last_offer_sent_at'])}\n"
            f"• <b>Uptime:</b> {html.escape(snap['uptime'])}"
        )

    def _cmd_pause(self) -> str:
        changed = self._state.pause()
        if changed:
            logger.info("Worker messo in pausa dall'admin.")
            return (
                "⏸️ <b>Bot messo in pausa.</b>\n"
                "I nuovi messaggi validi continueranno ad accumularsi in coda fino a "
                "<code>/play</code>."
            )
        return (
            f"⏸️ Il bot è già in pausa (messaggi in coda: {self._queue.qsize()}).\n"
            "Usa <code>/play</code> per riattivarlo."
        )

    def _cmd_play(self) -> str:
        was_paused = self._state.play()
        queued = self._queue.qsize()
        if was_paused:
            logger.info("Worker riattivato dall'admin (messaggi in coda: %d).", queued)
            return (
                f"▶️ <b>Bot riattivato!</b>\n"
                f"Messaggi in coda pronti per l'elaborazione: <b>{queued}</b>."
            )
        return f"▶️ Il bot è già attivo (messaggi in coda: {queued})."

    def _cmd_keywords(self) -> str:
        kws = ", ".join(html.escape(k) for k in self._state.keywords) or "<i>Nessuna</i>"
        bls = ", ".join(html.escape(b) for b in self._state.black_list) or "<i>Nessuna</i>"
        return (
            f"<b>🔑 KEYWORDS ({len(self._state.keywords)})</b>\n"
            f"<code>{kws}</code>\n\n"
            f"<b>⛔ BLACKLIST ({len(self._state.black_list)})</b>\n"
            f"<code>{bls}</code>\n\n"
            f"<b>📉 Sconto minimo:</b> {self._state.min_discount_percent}%"
        )

    def _cmd_addkw(self, args: str) -> str:
        items = self._split_csv_args(args)
        if not items:
            return "⚠️ Uso: <code>/addkw nike, the north face</code>"
        added = self._state.add_keywords(items)
        if not added:
            return "ℹ️ Tutte le keyword indicate erano già presenti."
        return f"✅ Keyword aggiunte: <code>{html.escape(', '.join(added))}</code>"

    def _cmd_delkw(self, args: str) -> str:
        items = self._split_csv_args(args)
        if not items:
            return "⚠️ Uso: <code>/delkw nike, adidas</code>"
        removed = self._state.remove_keywords(items)
        if not removed:
            return "ℹ️ Nessuna delle keyword indicate è stata trovata."
        return f"🗑️ Keyword rimosse: <code>{html.escape(', '.join(removed))}</code>"

    def _cmd_addbl(self, args: str) -> str:
        items = self._split_csv_args(args)
        if not items:
            return "⚠️ Uso: <code>/addbl cover, pellicola</code>"
        added = self._state.add_blacklist(items)
        if not added:
            return "ℹ️ Tutti i termini erano già in blacklist."
        return f"⛔ Aggiunti in blacklist: <code>{html.escape(', '.join(added))}</code>"

    def _cmd_delbl(self, args: str) -> str:
        items = self._split_csv_args(args)
        if not items:
            return "⚠️ Uso: <code>/delbl whatsapp</code>"
        removed = self._state.remove_blacklist(items)
        if not removed:
            return "ℹ️ Nessuno dei termini indicati è presente in blacklist."
        return f"🗑️ Rimossi dalla blacklist: <code>{html.escape(', '.join(removed))}</code>"

    def _cmd_min_discount(self, args: str) -> str:
        if not args:
            return (
                f"📉 Sconto minimo attuale: <b>{self._state.min_discount_percent}%</b>\n"
                "Per modificarlo: <code>/min_discount 60</code>"
            )
        try:
            value = int(args.rstrip("%").strip())
            updated = self._state.set_min_discount(value)
        except ValueError:
            return "⚠️ Valore non valido. Inserisci un intero tra <code>0</code> e <code>99</code>."
        return f"✅ Sconto minimo aggiornato a <b>{updated}%</b>."

    @staticmethod
    def _cmd_help() -> str:
        return (
            "<b>🤖 COMANDI ADMIN</b>\n"
            "• <code>/info</code> — Riepilogo completo stato, coda, provider e oggi\n"
            "• <code>/status</code> — Stato client, worker, coda e cooldown\n"
            "• <code>/stats</code> — Rendiconto offerte inviate oggi\n"
            "• <code>/pause</code> — Mette in pausa (accumula in coda)\n"
            "• <code>/play</code> — Riattiva l'elaborazione della coda\n"
            "• <code>/keywords</code> — Mostra keywords, blacklist e soglia sconto\n"
            "• <code>/addkw k1, k2</code> / <code>/delkw k1</code> — Gestisce keywords\n"
            "• <code>/addbl b1, b2</code> / <code>/delbl b1</code> — Gestisce blacklist\n"
            "• <code>/min_discount [N]</code> — Mostra/imposta % sconto minimo"
        )
