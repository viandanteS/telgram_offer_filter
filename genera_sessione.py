import os
from pathlib import Path
from dotenv import load_dotenv
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

# Assicura che legga SEMPRE il .env dalla cartella principale del progetto
root_dir = Path(__file__).parent
env_path = root_dir / ".env"
load_dotenv(dotenv_path=env_path)

api_id_str = os.getenv("API_ID")
# Telethon richiede un int per API_ID, altrimenti può andare in errore
API_ID = int(api_id_str) if api_id_str and api_id_str.isdigit() else api_id_str
API_HASH = os.getenv("API_HASH")

if not API_ID or not API_HASH:
    print("ERRORE CRITICO: API_ID o API_HASH non trovati nel file .env principale!")
    exit(1)

print("Avvio generazione StringSession...")
with TelegramClient(StringSession(), API_ID, API_HASH) as client:
    print("\nEcco la tua StringSession. COPIALA E NON CONDIVIDERLA MAI CON NESSUNO:\n")
    print(client.session.save())