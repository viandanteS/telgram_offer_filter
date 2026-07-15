import os
from dotenv import load_dotenv

load_dotenv()

# Carichiamo le keyword e la blacklist dal file .env
KEYWORDS = [kw.strip().lower() for kw in os.getenv("KEYWORDS", "offerta,sconto,promo,amazon").split(",") if kw.strip()]
BLACK_LIST = [b.strip().lower() for b in os.getenv("BLACK_LIST", "").split(",") if b.strip()]

def pre_filter(text: str) -> bool:
    """
    Ritorna True se il messaggio merita di essere inviato all'LLM.
    Il controllo viene fatto solo tramite le KEYWORDS.
    La blacklist ha priorità (se c'è una parola in blacklist, ritorna False).
    """
    if not text:
        return False

    text_lower = text.lower()
    
    # 1. Controllo Blacklist
    if any(b in text_lower for b in BLACK_LIST):
        return False
        
    # 2. Controllo Keywords
    if any(k in text_lower for k in KEYWORDS):
        return True
        
    return False
