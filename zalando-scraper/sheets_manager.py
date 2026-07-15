import os
import json
import base64
import logging
from datetime import datetime
import gspread
from google.oauth2.service_account import Credentials
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

def get_gspread_client():
    creds_b64 = os.getenv("GOOGLE_CREDS_BASE64")
    if creds_b64:
        try:
            creds_json = base64.b64decode(creds_b64).decode("utf-8")
            creds_dict = json.loads(creds_json)
            creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
            return gspread.authorize(creds)
        except Exception as e:
            logger.error(f"Errore nella decodifica base64: {e}")
            
    creds_file = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")
    if os.path.exists(creds_file):
        try:
            return gspread.service_account(filename=creds_file)
        except Exception as e:
            logger.error(f"Errore caricando credenziali file: {e}")
            
    return None

def get_zalando_db() -> dict:
    """
    Legge il foglio ZalandoDB e ritorna un dizionario:
    { "link_prodotto": {"titolo": "...", "prezzo": 45.0, "sconto": 50} }
    """
    client = get_gspread_client()
    if not client:
        return {}
        
    spreadsheet_name = os.getenv("SHEET_NAME_ZALANDO", "ZalandoDB")
    try:
        try:
            sheet = client.open(spreadsheet_name).sheet1
        except gspread.exceptions.SpreadsheetNotFound:
            logger.error(f"Spreadsheet {spreadsheet_name} non trovato.")
            return {}
            
        records = sheet.get_all_values()
        if not records or len(records) <= 1:
            return {}
            
        db = {}
        for row in records[1:]:
            if len(row) < 4:
                continue
            link = row[0].strip()
            titolo = row[1].strip()
            try:
                prezzo = float(row[2].replace(",", "."))
                sconto = int(row[3])
            except ValueError:
                continue
                
            db[link] = {
                "titolo": titolo,
                "prezzo": prezzo,
                "sconto": sconto
            }
        return db
        
    except Exception as e:
        logger.error(f"Errore lettura ZalandoDB: {e}")
        return {}

def sync_zalando_db(products: list[dict]):
    """
    Sovrascrive l'intero foglio ZalandoDB con lo snapshot attuale.
    """
    client = get_gspread_client()
    if not client:
        return
        
    spreadsheet_name = os.getenv("SHEET_NAME_ZALANDO", "ZalandoDB")
    try:
        sheet = client.open(spreadsheet_name).sheet1
        
        header = ["URL", "Titolo", "Prezzo Scontato", "Sconto %", "Prezzo Pieno", "Data Ultimo Aggiornamento"]
        values = [header]
        
        oggi = datetime.now().strftime("%d/%m/%Y %H:%M")
        for p in products:
            values.append([
                p["link"],
                p["title"],
                f"{p['discounted_price']:.2f}".replace(".", ","),
                str(p["discount_percentage"]),
                f"{p['full_price']:.2f}".replace(".", ","),
                oggi
            ])
            
        sheet.clear()
        sheet.update("A1", values)
        logger.info(f"ZalandoDB aggiornato con {len(products)} articoli.")
        
    except Exception as e:
        logger.error(f"Errore sincronizzazione ZalandoDB: {e}")
