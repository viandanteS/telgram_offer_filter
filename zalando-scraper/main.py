import os
import asyncio
import random
import logging
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# Moduli locali
from zalando_scraper import scrape_zalando_catalog
from sheets_manager import get_zalando_db, sync_zalando_db
from keep_alive_server import start_web_server

# Configura log
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

load_dotenv()

API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")
DESTINATION_GROUP = os.getenv("DESTINATION_GROUP", "-5469141668")

try:
    DESTINATION_GROUP = int(DESTINATION_GROUP)
except (ValueError, TypeError):
    pass 

client = None

async def scrape_zalando_job():
    logger.info("Avvio del job pianificato di scraping Zalando...")
    urls_str = os.getenv("ZALANDO_URLS", "")
    if not urls_str:
        logger.warning("Nessun URL Zalando specificato in ZALANDO_URLS.")
        return
        
    db = await asyncio.to_thread(get_zalando_db)
    urls = [url.strip() for url in urls_str.split(",") if url.strip()]
    random.shuffle(urls)
    
    all_scraped_products = []
    
    for url in urls:
        try:
            products = await scrape_zalando_catalog(url)
            unique_url_products = {}
            for p in products:
                link = p["link"]
                if link not in unique_url_products or p["discounted_price"] < unique_url_products[link]["discounted_price"]:
                    unique_url_products[link] = p
            all_scraped_products.extend(unique_url_products.values())
        except Exception as e:
            logger.error(f"Errore durante lo scraping dell'URL {url}: {e}")
            
    if not all_scraped_products:
        logger.info("Nessun prodotto trovato durante il giro Zalando.")
        return
        
    for product in all_scraped_products:
        link = product["link"]
        title = product["title"]
        brand = product["brand"]
        full_p = product["full_price"]
        disc_p = product["discounted_price"]
        disc_percent = product["discount_percentage"]
        
        if not link:
            continue
            
        if link not in db:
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
                
    await asyncio.to_thread(sync_zalando_db, all_scraped_products)

async def main():
    global client
    client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH, catch_up=True)
    start_web_server()
    await client.start()
    logger.info("Client Telethon avviato per Zalando Scraper!")
    
    scheduler = AsyncIOScheduler()
    
    # Scheduler impostato a 6 ore (richiesta utente)
    interval_hours = 6.0
    scheduler.add_job(scrape_zalando_job, 'interval', hours=interval_hours)
        
    scheduler.start()
    logger.info("Schedulatore avviato ogni 6 ore.")
    
    # Esecuzione immediata all'avvio
    asyncio.create_task(scrape_zalando_job())
    
    await client.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(main())
