import os
import asyncio
import re
import logging
import collections
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.tl.types import MessageEntityTextUrl 
from telethon.sessions import StringSession

from filters import pre_filter
from llm_extractor import extract_offers
from keep_alive_server import start_web_server

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

load_dotenv()

API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")
DESTINATION_GROUP = os.getenv("DESTINATION_GROUP", "-5158189522")

try:
    DESTINATION_GROUP = int(DESTINATION_GROUP)
except ValueError:
    pass 

ALLOWED_DOMAINS = ["amazon", "amzn", "amzlink", "zalando"]

client = None
message_queue = asyncio.Queue()
recent_sent_products = collections.deque(maxlen=30)

def is_duplicate(offer_name, offer_price, offer_brand, recent_list):
    """
    Controlla se l'offerta è un duplicato.
    """
    def get_meaningful_words(text, brand_name):
        text = text.lower().replace("-", " ").replace("/", " ")
        words = set(re.findall(r'\b\w{3,}\b', text))
        brand_words = set(re.findall(r'\b\w{3,}\b', brand_name.lower()))
        return words - brand_words
        
    words1 = get_meaningful_words(offer_name, offer_brand)
    
    for recent in recent_list:
        if abs(offer_price - recent["price"]) < 0.5 and offer_brand.lower() == recent["brand"].lower():
            words2 = get_meaningful_words(recent["name"], recent["brand"])
            intersection = words1.intersection(words2)
            if len(intersection) >= 3:
                return True
    return False

async def message_worker():
    while True:
        try:
            event, text = await message_queue.get()
            messages = [(event, text)]
            
            end_time = asyncio.get_event_loop().time() + 5.0
            while True:
                remaining = end_time - asyncio.get_event_loop().time()
                if remaining <= 0:
                    break
                try:
                    ev, txt = await asyncio.wait_for(message_queue.get(), timeout=remaining)
                    messages.append((ev, txt))
                except asyncio.TimeoutError:
                    break
                    
            if not messages:
                continue
                
            combined_text = "\n\n--- NUOVO MESSAGGIO SEPARATO ---\n\n".join([m[1] for m in messages])
            logger.info(f"📤 Invio batch di {len(messages)} messaggi all'LLM...")
            
            offers = await extract_offers(combined_text)
            
            if not offers:
                logger.info(f"ℹ️ Nessuna offerta rilevata dall'LLM per questo batch.")
                
            for offer in offers:
                product_name = offer["product_name"]
                full_p = offer["full_price"]
                disc_p = offer["discounted_price"]
                disc_percent = offer["discount_percentage"]
                brand = offer["brand"] or "Generico"
                link = offer.get("link") or "N/D"
                
                if is_duplicate(product_name, disc_p, brand, list(recent_sent_products)):
                    logger.info(f"Scartato prodotto duplicato: {product_name}")
                    continue
                
                alert_msg = (
                    f"🔔 **NUOVA OFFERTA RILEVATA**\n"
                    f"🔥 **Prodotto:** {product_name}\n"
                    f"🏷️ **Brand:** {brand.title()}\n"
                    f"📈 **Sconto:** {disc_percent}%\n"
                    f"💰 **Prezzo:** {disc_p:.2f}€ (anziché {full_p:.2f}€)\n"
                    f"🔗 **Link:** {link}"
                )
                await client.send_message(DESTINATION_GROUP, alert_msg)
                logger.info(f"Alert inviato per: {product_name}")
                
                recent_sent_products.append({"name": product_name, "price": disc_p, "brand": brand})
                
            for _ in messages:
                message_queue.task_done()
                
        except Exception as e:
            logger.error(f"Errore worker: {e}")

async def new_message_handler(event):
    logger.info(f"📥 EVENTO RICEVUTO in chat_id: {event.chat_id}")
    testo_crudo = event.message.message
    if not testo_crudo:
        logger.info("  -> Scartato silenziosamente: il messaggio non contiene testo.")
        return

    if event.message.entities:
        hidden_links = []
        for ent in event.message.entities:
            if isinstance(ent, MessageEntityTextUrl):
                url_lower = ent.url.lower()
                has_valid_domain = any(domain in url_lower for domain in ALLOWED_DOMAINS)
                if has_valid_domain and "whatsapp" not in url_lower:
                    hidden_links.append(ent)
        
        hidden_links.sort(key=lambda x: x.offset, reverse=True)
        for ent in hidden_links:
            inserimento = ent.offset + ent.length
            testo_crudo = testo_crudo[:inserimento] + f" {ent.url} " + testo_crudo[inserimento:]

    if pre_filter(testo_crudo):
        logger.info("✅ Messaggio approvato dal pre_filter.")
        await message_queue.put((event, testo_crudo))
    else:
        snippet = testo_crudo.replace('\n', ' ')[:50]
        logger.info(f"🚫 Messaggio scartato: '{snippet}...'")


async def main():
    global client
    client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH, catch_up=True)
    client.add_event_handler(new_message_handler, events.NewMessage(incoming=True))
    start_web_server()
    asyncio.create_task(message_worker())
    await client.start()
    
    # Sincronizza la cache locale per assicurarsi di ricevere gli update dei gruppi
    logger.info("Sincronizzazione dialoghi in corso...")
    await client.get_dialogs()
    logger.info("Gestore Messaggi Telegram avviato con successo e in ascolto!")
    
    await client.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(main())
