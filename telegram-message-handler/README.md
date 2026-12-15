# Telegram Message Handler Service

Microservizio asincrono per il monitoraggio in tempo reale di canali Telegram di offerte, sanitizzazione dei messaggi, estrazione strutturata tramite LLM (OpenRouter) e inoltro verso un gruppo di destinazione.

## Funzionalità principali
1. **Sanitizzazione avanzata (`sanitizer.py`)**:
   - Espansione sicura dei link nascosti (`MessageEntityTextUrl`) con offset UTF-16 corretti (`add_surrogate` / `del_surrogate`, immuni alle emoji).
   - Estrazione di URL validi dai bottoni inline (`reply_markup`).
   - Validazione rigorosa dell'hostname su domini Amazon/Zalando consentiti.
   - Normalizzazione Unicode `NFKC` (gestisce font stilizzati come `𝗢𝗙𝗙𝗘𝗥𝗧𝗔`) e rimozione footer spam/disclaimer.
2. **Risoluzione link, ASIN e CamelCamelCamel (`link_resolver.py`)**:
   - Risoluzione asincrona degli short-link (`amzn.to`, `amzn.eu`, `amzlink.to`, `a.co`, `zln.do`) con cache TTL.
   - Estrazione ASIN, rimozione dei parametri/tag affiliati altrui, applicazione opzionale di `AMAZON_AFFILIATE_TAG` (se assente invia link canonico pulito) e generazione automatica del link **CamelCamelCamel**.
3. **Filtro e Deduplicazione (`filters.py`, `deduplicator.py`)**:
   - Matching con word-boundary (`\b`) su `KEYWORDS` e `BLACK_LIST` escludendo gli URL.
   - Deduplicazione in-memory con TTL (24h) pre-LLM (ASIN/product key e hash testo) e post-LLM (con supporto nomi brevi).
4. **Estrazione LLM multi-provider resiliente (`llm_extractor.py`, `http_client.py`)**:
   - **Groq (primario)** con rotazione automatica sui modelli free (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`, `openai/gpt-oss-20b`) e **OpenRouter (fallback)** con auto-classificazione `429` (`upstream` 2-4-8-16-32s, `global_rpm`, `daily_rpd`) e quarantena `404`.
   - Connection pool HTTP condiviso con rigenerazione automatica su connessioni stantie.
   - `temperature=0.0`, schema JSON coerente (`{"offers": [...]}`) e ricalcolo matematico dello sconto su prezzi validi.
5. **Comandi Admin privati (`admin_commands.py`, `stats.py`)**:
   - Comandi accettati in chat privata da `ADMIN_USERNAME` (default `@jiinchuuriki95`) **oppure nei Messaggi Salvati** dal proprietario dello userbot (utile da telefono o Telegram Web): `/info`, `/status`, `/stats`, `/pause`, `/play`, `/keywords`, `/addkw`, `/delkw`, `/addbl`, `/delbl`, `/min_discount`, `/help`.
6. **Healthcheck reale, `/info` HTTP e Watchdog (`keep_alive_server.py`, `main.py`)**:
   - Endpoint `GET`/`HEAD` (`/`, `/health`) per Render e UptimeRobot: risponde `200` solo se Telethon è connesso e il worker è attivo, altrimenti `503`.
   - Endpoint `GET /info`: restituisce JSON leggibile (solo telemetria non sensibile: stato, coda, messaggi `in_flight`, provider, cooldown, statistiche giornaliere) interrogabile da browser/telefono.
   - `connection_watchdog` con ping MTProto periodico anti-connessioni zombie, riavvio automatico worker e gestione pulita `SIGTERM` per deploy zero-downtime.

## Requisiti
- Python 3.12 (fissato in `.python-version`, consigliato per wheel binaria `cryptg`)
- Credenziali Telegram (`API_ID`, `API_HASH`, `SESSION_STRING`)
- Almeno un provider LLM configurato (`GROQ_API_KEY` primario e/o `OPENROUTER_API_KEY` fallback)

## Configurazione
Copia `.env.example` in `.env` e compila le variabili richieste:
- `API_ID`, `API_HASH`, `SESSION_STRING`
- `DESTINATION_GROUP` (es. `-5158189522`)
- `ADMIN_USERNAME` (default `jiinchuuriki95`) e opzionale `ADMIN_USER_ID`
- `GROQ_API_KEY`, `GROQ_PRIMARY_MODEL`, `GROQ_FALLBACK_MODELS` (o `GROQ_MODELS`)
- `OPENROUTER_API_KEY`, `PRIMARY_MODEL`, `FALLBACK_MODELS`, `LLM_TEMPERATURE`
- `KEYWORDS`, `BLACK_LIST`, `MIN_DISCOUNT_PERCENT`
- `AMAZON_AFFILIATE_TAG` (opzionale)
- `BATCH_WINDOW_SECONDS=15.0`, `MAX_BATCH_CHARS=6000` (consigliati per il limite 8k TPM di Groq)

## Deploy su Render (Free Tier 750h/mese) + UptimeRobot
1. Crea un **Web Service** collegando il repo sul branch `llm-poweredv1.1` con **Root Directory** = `telegram-message-handler`.
2. **Build Command**: `pip install -r requirements.txt`
3. **Start Command**: `python main.py`
4. **Health Check Path**: `/health`
5. **Variabili d'ambiente su Render**: aggiungi tutte le chiavi del tuo `.env` + `PYTHON_VERSION=3.12.3` (supportato anche da `.python-version`).
6. **UptimeRobot**: monitor HTTP(s) o Keyword/HEAD ogni 5 minuti sull'URL Render (`/health`). Ricorda che le 750 ore gratuite di Render sono condivise tra tutti i Web Service Free dello stesso account.

## Avvio locale e test
```bash
pip install -r requirements.txt
python main.py
```

Esecuzione test:
```bash
pytest tests -v
```
