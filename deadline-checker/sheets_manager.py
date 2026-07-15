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
                
                # Se la scadenza è entro 7 giorni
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
