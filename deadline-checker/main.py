import os
import asyncio
import logging
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# Moduli locali
from sheets_manager import check_expirations
from keep_alive_server import start_web_server

# Configura log
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

load_dotenv()

API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")
DESTINATION_GROUP = os.getenv("DESTINATION_GROUP")

try:
    DESTINATION_GROUP = int(DESTINATION_GROUP)
except (ValueError, TypeError):
    pass 

client = None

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

async def main():
    global client
    client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH, catch_up=True)
    start_web_server()
    await client.start()
    logger.info("Client Telethon avviato! In ascolto...")
    
    scheduler = AsyncIOScheduler()
    exp_time_str = os.getenv("CHECK_EXPIRATIONS_TIME", "09:00")
    try:
        hours, minutes = map(int, exp_time_str.split(":"))
        scheduler.add_job(check_expirations_job, 'cron', hour=hours, minute=minutes)
    except Exception:
        logger.error(f"Formato CHECK_EXPIRATIONS_TIME non valido. Uso 09:00 come fallback.")
        scheduler.add_job(check_expirations_job, 'cron', hour=9, minute=0)
        
    scheduler.start()
    logger.info("Schedulatore avviato.")
    
    # Esecuzione istantanea all'avvio
    asyncio.create_task(check_expirations_job())
    
    await client.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(main())
