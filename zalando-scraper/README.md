# Zalando Scraper Service

Questo microservizio si occupa di eseguire periodicamente (ogni 6 ore) lo scraping del catalogo Zalando (basato sugli URL configurati). 
Confronta i prezzi e i nuovi arrivi con il database su Google Sheets (`ZalandoDB`) e notifica eventuali riduzioni di prezzo o nuovi inserimenti sul gruppo Telegram dedicato.

## Requisiti
- Python 3.9+
- Dipendenze Playwright: Dopo l'installazione è necessario lanciare `playwright install` (e `playwright install-deps` su linux).
- Credenziali API di Google (o `GOOGLE_CREDS_BASE64` o file `credentials.json` locale)

## Configurazione
Copia il file `.env.example` in `.env` e riempi i campi:
- `API_ID` e `API_HASH` di Telegram
- `SESSION_STRING`
- `DESTINATION_GROUP` (-5469141668)
- `ZALANDO_URLS` separati da virgola
- `GOOGLE_CREDS_BASE64` (per accedere a GSheets)

## Deploy su Render
1. Usa questo repository per creare un Web Service su Render.
2. Build Command: `pip install -r requirements.txt && playwright install chromium && playwright install-deps`
3. Start Command: `python main.py`
4. Aggiungi tutte le variabili d'ambiente nel pannello di Render.
