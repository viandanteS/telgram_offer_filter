from __future__ import annotations

import asyncio
import html
import logging
import sys
from typing import Any, Awaitable, Callable

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession
from telethon.utils import get_peer_id

from admin_commands import AdminCommandHandler
from config import RuntimeState, Settings, load_settings
from deduplicator import Deduplicator
from filters import OfferFilter
from keep_alive_server import ReusableThreadingHTTPServer, start_web_server
from link_resolver import LinkResolver
from llm_extractor import LLMExtractionFailedError, LLMExtractor
from sanitizer import ALLOWED_DOMAINS, prepare_message_text
from stats import DailyStats

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
)
logger = logging.getLogger(__name__)


def format_alert_html(offer: dict[str, Any]) -> str:
    """Formatta l'offerta in HTML sicuro evitando rotture da caratteri speciali."""
    product_name = html.escape(str(offer.get("product_name") or "Prodotto"))
    brand = html.escape(str(offer.get("brand") or "Generico").title())
    disc_percent = int(offer.get("discount_percentage") or 0)
    full_p = float(offer.get("full_price") or 0.0)
    disc_p = float(offer.get("discounted_price") or 0.0)

    if disc_p > 0 and full_p > 0:
        price_str = f"{disc_p:.2f}€ (anziché {full_p:.2f}€)"
    elif disc_p > 0:
        price_str = f"{disc_p:.2f}€"
    else:
        price_str = "N/D"

    raw_link = offer.get("link")
    if isinstance(raw_link, str) and raw_link.strip():
        escaped_link = html.escape(raw_link.strip(), quote=True)
        link_line = f'<a href="{escaped_link}">Vai all\'offerta</a> ({escaped_link})'
    else:
        link_line = "N/D"

    lines = [
        "🔔 <b>NUOVA OFFERTA RILEVATA</b>",
        f"🔥 <b>Prodotto:</b> {product_name}",
        f"🏷️ <b>Brand:</b> {brand}",
        f"📈 <b>Sconto:</b> {disc_percent}%",
        f"💰 <b>Prezzo:</b> {price_str}",
        f"🔗 <b>Link:</b> {link_line}",
    ]

    raw_camel = offer.get("camel_url")
    if isinstance(raw_camel, str) and raw_camel.strip():
        escaped_camel = html.escape(raw_camel.strip(), quote=True)
        lines.append(f'📊 <b>Storico prezzo:</b> <a href="{escaped_camel}">CamelCamelCamel</a>')

    return "\n".join(lines)


class OfferBotApp:
    """Orchestratore principale del microservizio Telegram Message Handler."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: TelegramClient | None = None,
        link_resolver: LinkResolver | None = None,
        llm_extractor: LLMExtractor | None = None,
        deduplicator: Deduplicator | None = None,
        stats: DailyStats | None = None,
        watchdog_interval_seconds: float = 30.0,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self.runtime_state = RuntimeState.from_settings(settings)
        self.stats = stats or DailyStats()
        self.offer_filter = OfferFilter(self.runtime_state)
        self.link_resolver = link_resolver or LinkResolver(
            affiliate_tag=settings.amazon_affiliate_tag,
            cache_ttl_seconds=settings.dedup_ttl_seconds,
        )
        self.deduplicator = deduplicator or Deduplicator(ttl_seconds=settings.dedup_ttl_seconds)
        self.llm_extractor = llm_extractor or LLMExtractor(
            settings=settings,
            offer_filter=self.offer_filter,
            link_resolver=self.link_resolver,
            stats=self.stats,
        )
        self.message_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=settings.max_queue_size)
        self.client: TelegramClient | None = client
        self.destination_target: Any = settings.destination_group
        self.destination_peer_id: int | None = (
            settings.destination_group if isinstance(settings.destination_group, int) else None
        )
        self.worker_task: asyncio.Task[None] | None = None
        self.watchdog_task: asyncio.Task[None] | None = None
        self.http_server: ReusableThreadingHTTPServer | None = None
        self.unhealthy_fatal: bool = False
        self.in_flight_batch_size: int = 0
        self._watchdog_interval = watchdog_interval_seconds
        self._sleep = sleep_fn

        self.admin_handler = AdminCommandHandler(
            settings=settings,
            runtime_state=self.runtime_state,
            stats=self.stats,
            cooldown_tracker=self.llm_extractor.cooldown_tracker,
            get_health_info=self.get_health_status,
            queue=self.message_queue,
        )

    def get_health_status(self) -> tuple[bool, dict[str, Any]]:
        client_connected = bool(self.client is not None and self.client.is_connected())
        worker_alive = bool(self.worker_task is not None and not self.worker_task.done())
        healthy = client_connected and worker_alive and not self.unhealthy_fatal
        return healthy, {
            "status": "ok" if healthy else "degraded",
            "client_connected": client_connected,
            "worker_alive": worker_alive,
            "paused": self.runtime_state.is_paused,
            "queue_size": self.message_queue.qsize(),
            "fatal": self.unhealthy_fatal,
        }

    def _is_destination_chat(self, chat_id: int | None) -> bool:
        if chat_id is None:
            return False
        if self.destination_peer_id is not None and chat_id == self.destination_peer_id:
            return True
        return chat_id == self.settings.destination_group

    async def handle_incoming_message(self, event: Any) -> None:
        """Gestisce i messaggi in ingresso separando comandi admin dalla pipeline offerte."""
        if getattr(event, "is_private", False):
            if await self.admin_handler.handle_event(event):
                return
            if await self.admin_handler.is_authorized_admin(event):
                return

        if self._is_destination_chat(getattr(event, "chat_id", None)):
            return

        message = getattr(event, "message", None)
        raw_text = getattr(message, "message", None)
        if not raw_text:
            return

        self.stats.record_message_received()

        sanitized = prepare_message_text(
            raw_text,
            entities=getattr(message, "entities", None),
            reply_markup=getattr(message, "reply_markup", None),
        )
        if not sanitized:
            return

        if not self.offer_filter.pre_filter(sanitized):
            snippet = sanitized.replace("\n", " ")[:60]
            logger.info("🚫 Messaggio scartato dal pre_filter: '%s...'", snippet)
            return

        self.stats.record_prefilter_passed()
        snippet = sanitized.replace("\n", " ")[:80]
        logger.info("✅ Messaggio approvato dal pre_filter: '%s...'", snippet)

        cleaned_text, resolved_links = await self.link_resolver.resolve_message_links(sanitized)
        product_keys = [link.product_key for link in resolved_links if link.product_key]

        is_dup, dup_reason = self.deduplicator.is_pre_llm_duplicate(cleaned_text, product_keys)
        if is_dup:
            self.stats.record_pre_llm_dedup()
            logger.info("♻️ Messaggio scartato pre-LLM (%s).", dup_reason)
            return

        try:
            self.message_queue.put_nowait(cleaned_text)
            logger.info("✅ Messaggio accodato (coda=%d).", self.message_queue.qsize())
        except asyncio.QueueFull:
            logger.warning(
                "⚠️ Coda piena (%d/%d): messaggio scartato per evitare OOM.",
                self.message_queue.qsize(),
                self.settings.max_queue_size,
            )

    async def _send_with_flood_retry(self, alert_html: str) -> None:
        if self.client is None:
            raise RuntimeError("Client Telegram non inizializzato.")

        try:
            await self.client.send_message(
                self.destination_target,
                alert_html,
                parse_mode="html",
                link_preview=False,
            )
        except FloodWaitError as exc:
            wait_seconds = max(1, int(exc.seconds) + 1)
            logger.warning("FloodWaitError da Telegram: attendo %ds prima di ritentare.", wait_seconds)
            await asyncio.sleep(wait_seconds)
            await self.client.send_message(
                self.destination_target,
                alert_html,
                parse_mode="html",
                link_preview=False,
            )

    async def _process_batch(self, messages: list[str]) -> None:
        if not messages:
            return

        combined_text = "\n\n".join(
            f'<message id="{idx}">\n{msg}\n</message>'
            for idx, msg in enumerate(messages, start=1)
        )
        logger.info("📤 Invio batch di %d messaggi (%d char) all'LLM...", len(messages), len(combined_text))
        self.stats.record_llm_batch()

        offers = await self.llm_extractor.extract_offers(combined_text)
        self.stats.record_offers_extracted(len(offers))
        if not offers:
            logger.info("ℹ️ Nessuna offerta valida rilevata dall'LLM per questo batch.")
            return

        for idx, offer in enumerate(offers):
            product_name = offer["product_name"]
            disc_p = float(offer.get("discounted_price") or 0.0)
            brand = offer.get("brand") or "Generico"
            product_key = offer.get("product_key")

            try:
                if self.deduplicator.is_offer_duplicate(
                    product_name,
                    disc_p,
                    brand,
                    product_key=product_key,
                ):
                    self.stats.record_post_llm_dedup()
                    logger.info("♻️ Scartato prodotto duplicato post-LLM: %s", product_name)
                    continue

                alert_html = format_alert_html(offer)
                await self._send_with_flood_retry(alert_html)
                self.deduplicator.record_sent_offer(
                    product_name,
                    disc_p,
                    brand,
                    product_key=product_key,
                )
                self.stats.record_offer_sent()
                logger.info("📣 Alert inviato per: %s", product_name)

                if idx + 1 < len(offers):
                    await asyncio.sleep(0.3)
            except Exception as exc:
                logger.error("Errore durante l'invio alert per '%s': %s", product_name, exc)

    async def message_worker(self) -> None:
        """
        Consumer asincrono con batching per finestra temporale, numero messaggi e caratteri.
        Mantiene il batch in memoria finché l'LLM non risponde con successo.
        """
        loop = asyncio.get_running_loop()
        pending_text: str | None = None
        retry_batch: list[str] = []
        retry_dequeued = 0
        dequeued_in_batch = 0

        try:
            while True:
                await self.runtime_state.resume_event.wait()

                if retry_batch:
                    batch = retry_batch
                    dequeued_in_batch = retry_dequeued
                    retry_batch = []
                    retry_dequeued = 0
                    batch_chars = sum(len(msg) + 32 for msg in batch)

                    while (
                        len(batch) < self.settings.max_batch_messages
                        and not self.runtime_state.is_paused
                    ):
                        if pending_text is not None:
                            msg_cost = len(pending_text) + 32
                            if batch_chars + msg_cost > self.settings.max_batch_chars:
                                break
                            batch.append(pending_text)
                            batch_chars += msg_cost
                            dequeued_in_batch += 1
                            pending_text = None
                            continue

                        try:
                            next_msg = self.message_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break

                        msg_cost = len(next_msg) + 32
                        if batch_chars + msg_cost > self.settings.max_batch_chars:
                            pending_text = next_msg
                            break

                        batch.append(next_msg)
                        batch_chars += msg_cost
                        dequeued_in_batch += 1
                else:
                    if pending_text is not None:
                        first_msg = pending_text
                        pending_text = None
                    else:
                        first_msg = await self.message_queue.get()

                    if self.runtime_state.is_paused:
                        pending_text = first_msg
                        continue

                    batch = [first_msg]
                    batch_chars = len(first_msg) + 32
                    dequeued_in_batch = 1

                    end_time = loop.time() + self.settings.batch_window_seconds
                    while (
                        len(batch) < self.settings.max_batch_messages
                        and not self.runtime_state.is_paused
                    ):
                        remaining = end_time - loop.time()
                        if remaining <= 0:
                            break
                        try:
                            next_msg = await asyncio.wait_for(
                                self.message_queue.get(),
                                timeout=remaining,
                            )
                        except asyncio.TimeoutError:
                            break

                        msg_cost = len(next_msg) + 32
                        if batch_chars + msg_cost > self.settings.max_batch_chars:
                            pending_text = next_msg
                            break

                        batch.append(next_msg)
                        batch_chars += msg_cost
                        dequeued_in_batch += 1

                self.in_flight_batch_size = len(batch)
                try:
                    await self._process_batch(batch)
                except LLMExtractionFailedError as exc:
                    retry_batch = batch
                    retry_dequeued = dequeued_in_batch
                    dequeued_in_batch = 0
                    self.in_flight_batch_size = len(retry_batch)
                    logger.warning(
                        "⏳ Batch di %d messaggi mantenuto: ritento tra %.1fs (%s).",
                        len(retry_batch),
                        exc.retry_after,
                        exc,
                    )
                    await self._sleep(exc.retry_after)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Errore inatteso nel worker di elaborazione batch: %s", exc)
                    for _ in range(dequeued_in_batch):
                        self.message_queue.task_done()
                    dequeued_in_batch = 0
                    self.in_flight_batch_size = 0
                else:
                    for _ in range(dequeued_in_batch):
                        self.message_queue.task_done()
                    dequeued_in_batch = 0
                    self.in_flight_batch_size = 0
        except asyncio.CancelledError:
            unacked = dequeued_in_batch + retry_dequeued + (1 if pending_text is not None else 0)
            for _ in range(unacked):
                self.message_queue.task_done()
            pending_text = None
            retry_batch = []
            retry_dequeued = 0
            dequeued_in_batch = 0
            self.in_flight_batch_size = 0
            raise

    async def _resolve_destination_entity(self) -> None:
        if self.client is None:
            return
        try:
            entity = await self.client.get_input_entity(self.settings.destination_group)
            self.destination_target = entity
            self.destination_peer_id = get_peer_id(entity)
            logger.info("Gruppo destinazione risolto (peer_id=%s).", self.destination_peer_id)
        except ValueError:
            logger.warning(
                "Entità destinazione non presente in cache locale; eseguo get_dialogs(limit=50) mirato."
            )
            await self.client.get_dialogs(limit=50)
            entity = await self.client.get_input_entity(self.settings.destination_group)
            self.destination_target = entity
            self.destination_peer_id = get_peer_id(entity)
        except Exception as exc:
            logger.warning("Impossibile pre-risolvere DESTINATION_GROUP (%s); uso valore configurato.", exc)

    async def connection_watchdog(self) -> None:
        """Verifica periodicamente la connessione Telethon ed esce se irrecuperabile."""
        consecutive_failures = 0
        while True:
            await asyncio.sleep(self._watchdog_interval)
            if self.client is None:
                continue

            if self.client.is_connected():
                consecutive_failures = 0
                continue

            consecutive_failures += 1
            logger.warning(
                "Watchdog: client Telegram disconnesso (tentativo riconnessione %d/3).",
                consecutive_failures,
            )
            try:
                await self.client.connect()
                if self.client.is_connected():
                    consecutive_failures = 0
                    logger.info("Watchdog: connessione Telegram ripristinata.")
                    continue
            except Exception as exc:
                logger.error("Watchdog: tentativo di riconnessione fallito: %s", exc)

            if consecutive_failures >= 3:
                logger.critical(
                    "Watchdog: impossibile ripristinare la connessione dopo 3 tentativi. Arresto forzato."
                )
                self.unhealthy_fatal = True
                try:
                    await self.client.disconnect()
                except Exception:
                    pass
                return

    async def run(self) -> None:
        """Avvia client Telegram, server healthcheck, worker e watchdog."""
        self.settings.validate_required()

        if self.client is None:
            self.client = TelegramClient(
                StringSession(self.settings.session_string),
                self.settings.api_id,
                self.settings.api_hash,
                catch_up=True,
            )

        self.http_server, _ = start_web_server(health_check=self.get_health_status)
        self.client.add_event_handler(self.handle_incoming_message, events.NewMessage(incoming=True))

        try:
            await self.client.start()
            await self._resolve_destination_entity()
            self.worker_task = asyncio.create_task(self.message_worker(), name="offer-worker")
            self.watchdog_task = asyncio.create_task(self.connection_watchdog(), name="tg-watchdog")
            logger.info("Gestore Messaggi Telegram avviato con successo e in ascolto!")
            await self.client.run_until_disconnected()
            if self.unhealthy_fatal:
                raise RuntimeError("Client Telegram disconnesso in modo irrecuperabile.")
        finally:
            for task in (self.worker_task, self.watchdog_task):
                if task is not None and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

            await self.link_resolver.close()
            await self.llm_extractor.close()

            if self.http_server is not None:
                self.http_server.shutdown()
                self.http_server.server_close()

            if self.client is not None and self.client.is_connected():
                await self.client.disconnect()


async def main() -> None:
    settings = load_settings()
    app = OfferBotApp(settings)
    await app.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        logger.critical("Arresto fatale del servizio: %s", exc)
        sys.exit(1)
