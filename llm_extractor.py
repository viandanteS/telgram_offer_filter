import os
import json
import logging
import re
from typing import List, Dict, Any
import httpx
from dotenv import load_dotenv
from filters import KEYWORDS

load_dotenv()

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
PRIMARY_MODEL = os.getenv("PRIMARY_MODEL", "openrouter/free")
logger = logging.getLogger(__name__)

async def extract_offers(text: str) -> List[Dict[str, Any]]:
    """
    Invia il testo ad OpenRouter per estrarre le informazioni delle offerte in formato JSON.
    Usa il model routing nativo per gestire i rate limit (429).
    """
    if not OPENROUTER_API_KEY:
        logger.error("OPENROUTER_API_KEY non configurata.")
        return []

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "X-Title": "AMAZON/ZALANDO RETRIEVER"
    }

    system_prompt = (
        "Sei un estrattore di dati preciso. Il tuo compito è estrarre TUTTE le offerte di prodotti dal messaggio fornito dall'utente.\n"
        "Il messaggio fornito potrebbe contenere offerte multiple e link associati (es: https://amzn.to/..., https://www.zalando.it/...).\n"
        "Devi rispondere ESCLUSIVAMENTE con un array JSON di oggetti. Non includere blocchi di codice markdown (es. ```json ... ```), "
        "non includere testo introduttivo o conclusivo. Se non ci sono offerte valide, rispondi con un array vuoto: [].\n\n"
        "Ogni oggetto dell'array deve avere esattamente queste chiavi:\n"
        '- "product_name": (stringa) il nome/titolo del prodotto\n'
        '- "full_price": (float) il prezzo di listino originale (0.0 se mancante)\n'
        '- "discounted_price": (float) il prezzo scontato corrente (0.0 se mancante)\n'
        '- "discount_percentage": (int) la percentuale di sconto, intero senza il simbolo % (0 se mancante. Se calcolabile da prezzo pieno e scontato, fallo)\n'
        '- "brand": (stringa) il brand del prodotto (in formato Title Case), o null se non specificato\n'
        '- "link": (stringa) l\'URL diretto al prodotto trovato nel testo vicino all\'offerta, o null se non presente\n'
    )
    
    # Deduplicazione delegata integralmente allo script Python principale per risparmiare token.

    payload = {
        "model": PRIMARY_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": text}
        ]
    }
    
    FALLBACK_MODELS_STR = os.getenv("FALLBACK_MODELS", "")
    FALLBACK_MODELS = [m.strip() for m in FALLBACK_MODELS_STR.split(",") if m.strip()]
    models_to_try = [PRIMARY_MODEL] + FALLBACK_MODELS

    url = "https://openrouter.ai/api/v1/chat/completions"
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        for current_model in models_to_try:
            payload["model"] = current_model
            
            # Aggiungi response_format solo se esplicitamente supportato
            if "gemini" in current_model or "gpt" in current_model:
                payload["response_format"] = {"type": "json_object"}
            else:
                payload.pop("response_format", None)

            try:
                response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                res_json = response.json()
                
                # Estrarre la risposta
                content = res_json['choices'][0]['message']['content'].strip()
                
                # Pulizia dei wrap markdown se il modello non ha rispettato il prompt
                match = re.search(r'\[\s*\{.*\}\s*\]', content, re.DOTALL)
                if match:
                    json_str = match.group(0)
                else:
                    # Proviamo anche se ha restituito un singolo oggetto anziché un array
                    match_single = re.search(r'\{\s*".*"\s*:\s*.*\}', content, re.DOTALL)
                    if match_single:
                        json_str = f"[{match_single.group(0)}]"
                    else:
                        json_str = content
                
                data = json.loads(json_str)
                if not isinstance(data, list):
                    if isinstance(data, dict):
                        data = [data]
                    else:
                        continue # Proviamo il prossimo modello se il formato è totalmente sballato
                
                # Validazione e pulizia finale
                validated_offers = []
                for item in data:
                    product_name = item.get("product_name")
                    if not product_name:
                        continue
                    
                    try:
                        full_price = float(item.get("full_price", 0.0) or 0.0)
                    except ValueError:
                        full_price = 0.0
                    try:
                        disc_price = float(item.get("discounted_price", 0.0) or 0.0)
                    except ValueError:
                        disc_price = 0.0
                    try:
                        disc_percent = int(item.get("discount_percentage", 0) or 0)
                    except ValueError:
                        disc_percent = 0
                    
                    brand = item.get("brand")
                    link = item.get("link")
                    
                    # Ricalcolo sconto se necessario
                    if disc_percent == 0 and full_price > 0 and disc_price > 0 and disc_price < full_price:
                        disc_percent = round(((full_price - disc_price) / full_price) * 100)
                        
                    # Filtro Python Infallibile: Scartiamo offerte con sconti inferiori al 50%
                    if disc_percent < 50:
                        logger.info(f"Scartato prodotto {product_name} per sconto insufficiente ({disc_percent}%)")
                        continue
                        
                    # Filtro Keyword: Scartiamo le offerte il cui nome o brand non contengono almeno una KEYWORD
                    text_to_check = f"{product_name} {brand}".lower()
                    if not any(k in text_to_check for k in KEYWORDS):
                        logger.info(f"Scartato prodotto '{product_name}' per assenza di keyword nel nome/brand (es: Spigen)")
                        continue
                    
                    validated_offers.append({
                        "product_name": product_name,
                        "full_price": full_price,
                        "discounted_price": disc_price,
                        "discount_percentage": disc_percent,
                        "brand": brand,
                        "link": link
                    })
                    
                return validated_offers
                
            except Exception as e:
                logger.warning(f"Modello {current_model} fallito ({e}). Tento il prossimo fallback se disponibile...")
                continue
                
    logger.error("Tutti i modelli in cascata hanno fallito l'estrazione.")
    return []
