# Telegram Message Handler Service

Questo microservizio si occupa di avviare un client Telegram in ascolto sui canali in ingresso. 
Ogni volta che arriva un messaggio:
1. Estrapola i link URL nascosti (solo se autorizzati).
2. Applica un pre-filtro tramite KEYWORDS e BLACK_LIST.
3. Se passa il filtro, il messaggio viene accodato in un sistema di batching per LLM.
4. OpenRouter elabora il batch ed estrae JSON strutturati con l'offerta.
5. Invia il risultato validato nel gruppo Telegram di destinazione.

## Requisiti
- Python 3.9+
- Credenziali API di OpenRouter

## Configurazione
Copia il file `.env.example` in `.env` e compila le variabili:
- `API_ID` e `API_HASH` di Telegram
- `SESSION_STRING` dell'utente o bot token se supportato
- `DESTINATION_GROUP` (es. -5158189522)
- `OPENROUTER_API_KEY`
- Eventuali Keyword e Blacklist

## Deploy su Render
1. Collega questo repository a Render come Web Service.
2. Build Command: `pip install -r requirements.txt`
3. Start Command: `python main.py`
4. Aggiungi tutte le variabili d'ambiente necessarie in Render Dashboard.
