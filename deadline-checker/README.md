# Deadline Checker Service

Questo microservizio si occupa di leggere il foglio Google contenente le scadenze dei prodotti e di inviare quotidianamente (all'orario stabilito) un resoconto ad una chat Telegram tramite l'account configurato.

## Requisiti
- Python 3.9+
- Credenziali API di Google (o `GOOGLE_CREDS_BASE64` o file `credentials.json` locale)

## Configurazione
Copia il file `.env.example` in `.env` e riempi i campi necessari:
- `API_ID` / `API_HASH` di Telegram
- `SESSION_STRING` generata
- `DESTINATION_GROUP`: l'ID del gruppo/chat destinazione

## Deploy su Render
1. Collega questo repository a Render.
2. Crea un nuovo Web Service.
3. Build Command: `pip install -r requirements.txt`
4. Start Command: `python main.py`
5. Aggiungi tutte le variabili d'ambiente nel pannello di Render.
