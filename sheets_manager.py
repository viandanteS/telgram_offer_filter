import os
import json
import base64
import logging
from datetime import datetime, date
import gspread
from google.oauth2.service_account import Credentials
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# Scope richiesti per Google Sheets e Drive
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

def get_gspread_client():
    """
    Ritorna un client gspread autenticato.
    Gestisce la codifica Base64 per Render o un file credentials.json locale.
    """
    creds_b64 = os.getenv("GOOGLE_CREDS_BASE64")
    if creds_b64:
        try:
            creds_json = base64.b64decode(creds_b64).decode("utf-8")
            creds_dict = json.loads(creds_json)
            creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
            return gspread.authorize(creds)
        except Exception as e:
            logger.error(f"Errore nella decodifica delle credenziali base64: {e}")
            
    # Fallback al file locale credentials.json
    creds_file = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")
    if os.path.exists(creds_file):
        try:
            return gspread.service_account(filename=creds_file)
        except Exception as e:
            logger.error(f"Errore caricando il file di credenziali {creds_file}: {e}")
            
    logger.warning("Credenziali Google Sheets non trovate. Il monitoraggio scadenze non sarà disponibile.")
    return None

def check_expirations() -> list[dict]:
    """
    Controlla il foglio delle scadenze (Sheet 1) e restituisce
    la lista degli articoli con scadenza entro i prossimi 7 giorni.
    Ogni articolo nella lista è rappresentato da un dizionario:
    {"nome": "Nome Articolo", "data": "GG/MM/AAAA", "giorni_rimasti": delta}
    """
    client = get_gspread_client()
    if not client:
        return []
        
    spreadsheet_name = os.getenv("SHEET_NAME_EXPIRATIONS", "ScadenzeBot")
    try:
        sheet = client.open(spreadsheet_name).sheet1
        records = sheet.get_all_values()
        
        if not records:
            return []
            
        # Rimuoviamo l'header se presente
        first_row = records[0]
        start_idx = 1 if any("nome" in str(cell).lower() or "scadenza" in str(cell).lower() for cell in first_row) else 0
        
        items_in_expiration = []
        today = date.today()
        
        for row in records[start_idx:]:
            if len(row) < 2:
                continue
            nome_articolo = row[0].strip()
            data_scadenza_str = row[1].strip()
            
            if not nome_articolo or not data_scadenza_str:
                continue
                
            # Parsing della data nel formato GG/MM/AAAA
            try:
                data_scadenza_str_clean = data_scadenza_str.replace("-", "/").replace(".", "/")
                data_scadenza = datetime.strptime(data_scadenza_str_clean, "%d/%m/%Y").date()
                
                delta = (data_scadenza - today).days
                
                # Se la scadenza è entro 7 giorni (comprese quelle scadute oggi, delta >= 0)
                if 0 <= delta <= 7:
                    items_in_expiration.append({
                        "nome": nome_articolo,
                        "data": data_scadenza_str,
                        "giorni_rimasti": delta
                    })
            except ValueError:
                logger.warning(f"Formato data non valido per l'articolo '{nome_articolo}': {data_scadenza_str}")
                
        return items_in_expiration
        
    except Exception as e:
        logger.error(f"Errore durante l'apertura o lettura del Google Sheet {spreadsheet_name}: {e}")
        return []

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
        # Crea il foglio se non esiste
        try:
            sheet = client.open(spreadsheet_name).sheet1
        except gspread.exceptions.SpreadsheetNotFound:
            logger.error(f"Spreadsheet {spreadsheet_name} non trovato.")
            return {}
            
        records = sheet.get_all_values()
        if not records or len(records) <= 1:
            return {}
            
        db = {}
        # Ignoriamo l'header (URL, Titolo, Prezzo Scontato, Sconto %, Data Ultimo Aggiornamento)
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
        logger.error(f"Errore durante la lettura di ZalandoDB: {e}")
        return {}

def sync_zalando_db(products: list[dict]):
    """
    Sovrascrive l'intero foglio ZalandoDB con lo snapshot attuale.
    Elimina automaticamente i prodotti vecchi che non sono più in catalogo o in saldo.
    """
    client = get_gspread_client()
    if not client:
        return
        
    spreadsheet_name = os.getenv("SHEET_NAME_ZALANDO", "ZalandoDB")
    try:
        sheet = client.open(spreadsheet_name).sheet1
        
        # Preparazione matrice dati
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
            
        # Pulisce il foglio e lo aggiorna in sole 2 chiamate API
        sheet.clear()
        sheet.update("A1", values)
        logger.info(f"ZalandoDB aggiornato con successo: {len(products)} articoli salvati.")
        
    except Exception as e:
        logger.error(f"Errore durante la sincronizzazione di ZalandoDB: {e}")
