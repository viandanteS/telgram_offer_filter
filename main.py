import datetime
import os
import asyncio
import re
import logging
import random
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.tl.types import MessageEntityTextUrl 
from telethon.sessions import StringSession
import collections
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# Importiamo i nostri moduli
import filters
from filters import pre_filter
from llm_extractor import extract_offers
from zalando_scraper import scrape_zalando_catalog
from sheets_manager import check_expirations, get_zalando_db, sync_zalando_db
from keep_alive_server import start_web_server

# Configura il logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

load_dotenv()

API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")
DESTINATION_GROUP = os.getenv("DESTINATION_GROUP", "me")
# Solo domini ammessi
ALLOWED_DOMAINS = ["amazon", "amzn", "amzlink", "zalando"]

try:
    DESTINATION_GROUP = int(DESTINATION_GROUP)
except ValueError:
    pass 

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH, catch_up=True)
message_queue = asyncio.Queue()

# Memoria per deduplicazione offerte via LLM (e via codice)
recent_sent_products = collections.deque(maxlen=30)

def is_duplicate(offer_name, offer_price, offer_brand, recent_list):
    """
    Controlla se l'offerta è un duplicato basandosi sul prezzo, sul brand
    e su una sovrapposizione significativa di parole nel titolo (escludendo il brand).
    """
    def get_meaningful_words(text, brand_name):
        text = text.lower().replace("-", " ").replace("/", " ")
        words = set(re.findall(r'\b\w{3,}\b', text))
        
        # Rimuoviamo le parole che fanno parte del brand per non falsare il conteggio
        brand_words = set(re.findall(r'\b\w{3,}\b', brand_name.lower()))
        return words - brand_words
        
    words1 = get_meaningful_words(offer_name, offer_brand)
    
    for recent in recent_list:
        # Se hanno stesso brand e prezzo quasi identico
        if abs(offer_price - recent["price"]) < 0.5 and offer_brand.lower() == recent["brand"].lower():
            words2 = get_meaningful_words(recent["name"], recent["brand"])
            intersection = words1.intersection(words2)
            # Se condividono almeno 3 parole significative oltre al brand
            if len(intersection) >= 3:
                return True
    return False

# --- JOB SCHEDULATORI ---
async def scrape_zalando_job():
    logger.info("Avvio del job pianificato di scraping Zalando...")
    urls_str = os.getenv("ZALANDO_URLS", "")
    if not urls_str:
        logger.warning("Nessun URL Zalando specificato in ZALANDO_URLS.")
        return
        
    # Eseguiamo la chiamata sincrona a Google Sheets in un thread separato per non bloccare Telethon
    db = await asyncio.to_thread(get_zalando_db)
    urls = [url.strip() for url in urls_str.split(",") if url.strip()]
    
    # Randomizziamo l'ordine di partenza dei cataloghi per non far capire a Zalando che siamo un bot ciclico
    random.shuffle(urls)
    
    all_scraped_products = []
    
    for url in urls:
        try:
            products = await scrape_zalando_catalog(url)
            # Rimuoviamo eventuali duplicati estratti dalla stessa URL
            unique_url_products = {}
            for p in products:
                link = p["link"]
                if link not in unique_url_products or p["discounted_price"] < unique_url_products[link]["discounted_price"]:
                    unique_url_products[link] = p
            all_scraped_products.extend(unique_url_products.values())
        except Exception as e:
            logger.error(f"Errore durante lo scraping dell'URL {url}: {e}")
            
    if not all_scraped_products:
        logger.info("Nessun prodotto trovato durante il giro Zalando. Termino.")
        return
        
    # Confronto con DB e Invio Alert
    for product in all_scraped_products:
        link = product["link"]
        title = product["title"]
        brand = product["brand"]
        full_p = product["full_price"]
        disc_p = product["discounted_price"]
        disc_percent = product["discount_percentage"]
        
        # Filtro base: ignoriamo prodotti senza link
        if not link:
            continue
            
        if link not in db:
            # Nuovo prodotto inserito in catalogo in saldo
            alert_msg = (
                f"🛍️ **NUOVO ARRIVO IN CATALOGO ZALANDO** 🛍️\n"
                f"🔥 **Prodotto:** {title}\n"
                f"🏷️ **Brand:** {brand.title()}\n"
                f"📈 **Sconto:** {disc_percent}%\n"
                f"💰 **Prezzo:** {disc_p:.2f}€ (anziché {full_p:.2f}€)\n"
                f"🔗 **Link:** {link}"
            )
            await client.send_message(DESTINATION_GROUP, alert_msg)
            logger.info(f"Alert NUOVO ARRIVO inviato per: {title}")
        else:
            old_price = db[link]["prezzo"]
            if disc_p < old_price:
                # Ulteriore calo di prezzo
                alert_msg = (
                    f"📉 **ULTERIORE RIBASSO ZALANDO RILEVATO** 📉\n"
                    f"🔥 **Prodotto:** {title}\n"
                    f"🏷️ **Brand:** {brand.title()}\n"
                    f"📈 **Sconto Attuale:** {disc_percent}%\n"
                    f"💰 **Nuovo Prezzo:** {disc_p:.2f}€ (era {old_price:.2f}€)\n"
                    f"🔗 **Link:** {link}"
                )
                await client.send_message(DESTINATION_GROUP, alert_msg)
                logger.info(f"Alert ULTERIORE RIBASSO inviato per: {title}")
                
    # Sincronizzazione massiva di Google Sheets (Wipe & Rewrite)
    await asyncio.to_thread(sync_zalando_db, all_scraped_products)

async def check_expirations_job():
    logger.info("Avvio del job pianificato di controllo scadenze Google Sheets...")
    try:
        items = await asyncio.to_thread(check_expirations)
        if items:
            msg = "⚠️ **RECAP PRODOTTI IN SCADENZA (Google Sheets)**\n"
            msg += "I seguenti prodotti scadono nei prossimi 7 giorni:\n\n"
            for item in items:
                msg += f"• **{item['nome']}** - Scadenza: {item['data']} ({item['giorni_rimasti']} giorni rimasti)\n"
            await client.send_message(DESTINATION_GROUP, msg)
            logger.info("Inviato recap scadenze a Telegram.")
        else:
            logger.info("Nessun prodotto in scadenza nei primi 7 giorni.")
    except Exception as e:
        logger.error(f"Errore durante il job di controllo scadenze: {e}")

# --- TELEGRAM WORKERS ---
async def message_worker():
    while True:
        try:
            # Attendiamo il primo messaggio
            event, text = await message_queue.get()
            messages = [(event, text)]
            
            # Attendiamo fino a 5 secondi per raccogliere eventuali altri messaggi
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
                
            # Creiamo il blocco di testo combinato
            combined_text = "\n\n--- NUOVO MESSAGGIO SEPARATO ---\n\n".join([m[1] for m in messages])
            
            logger.info(f"📤 Invio di un batch di {len(messages)} messaggi accodati all'LLM (OpenRouter)...")
            
            # Passiamo tutto all'LLM in un colpo solo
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
                
                # Controllo deduplicazione python robusto
                if is_duplicate(product_name, disc_p, brand, list(recent_sent_products)):
                    logger.info(f"Scartato prodotto duplicato via Python: {product_name}")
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
                logger.info(f"Alert Telegram inviato per: {product_name}")
                
                # Aggiungiamo il prodotto allo storico per evitare duplicati nei batch successivi
                recent_sent_products.append({"name": product_name, "price": disc_p, "brand": brand})
                
            # Segniamo come completati tutti i task prelevati dalla coda
            for _ in messages:
                message_queue.task_done()
                
        except Exception as e:
            logger.error(f"Errore durante l'elaborazione del batch di messaggi: {e}")

@client.on(events.NewMessage(incoming=True))
async def new_message_handler(event):
    testo_crudo = event.message.message
    if not testo_crudo:
        return

    # --- INIEZIONE DEI LINK NASCOSTI (Solo domini autorizzati) ---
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

    # Passiamo il messaggio intero al pre_filter (niente più split)
    if pre_filter(testo_crudo):
        logger.info("✅ Messaggio approvato dal pre_filter. Accodamento per batching LLM...")
        await message_queue.put((event, testo_crudo))
    else:
        # Mostriamo i primi 50 caratteri del messaggio scartato per debug
        snippet = testo_crudo.replace('\n', ' ')[:50]
        logger.info(f"🚫 Messaggio scartato dal pre_filter: '{snippet}...'")


async def main():
    # Avvia il server web per mantenere attivo il bot (keep-alive)
    start_web_server()
    
    # Avvia un singolo lavoratore asincrono per massimizzare il batching dei messaggi
    asyncio.create_task(message_worker())
    
    # Avvia il client Telethon
    await client.start()
    logger.info("Userbot avviato con successo! In ascolto per nuovi messaggi...")
    
    # Configura APScheduler per i job pianificati
    scheduler = AsyncIOScheduler()
    
    # Job 1: Scraping Zalando (intervallo impostato da env, default 2 ore)
    interval_hours = float(os.getenv("SCRAPE_INTERVAL_HOURS", 2.0))
    scheduler.add_job(scrape_zalando_job, 'interval', hours=interval_hours)
    
    # Job 2: Controllo Scadenze Sheets giornaliero (default ore 09:00)
    exp_time_str = os.getenv("CHECK_EXPIRATIONS_TIME", "09:00")
    try:
        hours, minutes = map(int, exp_time_str.split(":"))
        scheduler.add_job(check_expirations_job, 'cron', hour=hours, minute=minutes)
    except Exception:
        logger.error(f"Formato CHECK_EXPIRATIONS_TIME non valido: {exp_time_str}. Uso 09:00 come fallback.")
        scheduler.add_job(check_expirations_job, 'cron', hour=9, minute=0)
        
    scheduler.start()
    logger.info("Schedulatore APScheduler avviato.")
    
    # Eseguiamo un controllo all'avvio per assicurarci che funzionino subito
    asyncio.create_task(check_expirations_job())
    asyncio.create_task(scrape_zalando_job())
    
    await client.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(main())