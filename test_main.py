import unittest
from unittest.mock import MagicMock
from telethon.tl.types import MessageEntityTextUrl

# Importiamo la funzione pura dal tuo main
from main import split_multiple_offers, ALLOWED_DOMAINS

class TestMainEngineHardcore(unittest.TestCase):

    # ==========================================
    # 1. TEST SULLO SMEMBRAMENTO DEI MEGA-MESSAGGI
    # ==========================================
    def test_split_messaggio_vuoto_o_inutile(self):
        """Se arriva un messaggio senza link o vuoto, deve restituire lista vuota e non crashare."""
        self.assertEqual(split_multiple_offers(""), [])
        self.assertEqual(split_multiple_offers("Solo testo senza link e senza prezzo"), [])
        self.assertEqual(split_multiple_offers("C'è un prezzo 15€ ma niente link"), [])
        self.assertEqual(split_multiple_offers("C'è un http ma niente prezzo"), [])

    def test_split_singolo_perfetto(self):
        """Un'offerta singola deve passare liscia senza essere spezzata."""
        msg = "Tenda Naturehike a soli 15€! Compra qui: https://amzn.to/123"
        result = split_multiple_offers(msg)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0], msg)

    def test_split_buffer_intelligente_paragrafi_spezzati(self):
        """
        IL TEST DEFINITIVO: Il mittente scrive il prezzo in un paragrafo, 
        e mette il link 3 paragrafi più giù. Il bot DEVE ricomporli insieme.
        """
        msg = (
            "🔥 SUPER OFFERTONA 🔥\n\n"
            "Giacca a soli 45,00 €\n\n"
            "Bellissima, taglie disponibili\n\n"
            "Comprala subito qui: https://amzn.to/123nn"
            "➿➿➿\n\n" # Separatore della seconda offerta
            "Zaino a 20 €\n\n"
            "Link: https://amzn.to/456"
        )
        result = split_multiple_offers(msg)
        
        self.assertEqual(len(result), 2, "Deve aver trovato esattamente 2 offerte separate")
        self.assertIn("Giacca a soli 45,00 €", result[0])
        self.assertIn("https://amzn.to/123", result[0])
        self.assertIn("Zaino a 20 €", result[1])
        self.assertIn("https://amzn.to/456", result[1])

    def test_split_rete_di_sicurezza(self):
        """
        Un mega messaggio pieno di link ma SENZA a capo (tutto su una riga).
        Il 'coltello' non può tagliare. La rete di sicurezza deve salvare l'intero blocco.
        """
        msg = "Offerta 1 a 15€ https://amzn.to/1 Offerta 2 a 20€ https://amzn.to/2"
        result = split_multiple_offers(msg)
        
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0], msg)

    # ==========================================
    # 2. TEST SULLO SROTOLAMENTO DEI LINK NASCOSTI (Entities)
    # ==========================================
    def test_estrattore_entita_nascoste(self):
        """
        Simuliamo esattamente il blocco di codice che hai scritto in new_message_handler 
        per testare se srotola i link nascosti nel testo senza corrompere le parole.
        """
        testo_crudo = "Clicca qui e anche qua."
        
        ent1 = MessageEntityTextUrl(offset=7, length=3, url="https://amzn.to/123")
        ent2 = MessageEntityTextUrl(offset=19, length=3, url="https://zalando.it/scarpe")
        ent3 = MessageEntityTextUrl(offset=0, length=6, url="https://whatsapp.com/spam")
        
        entities = [ent1, ent2, ent3]
        
        hidden_links = []
        for ent in entities:
            if isinstance(ent, MessageEntityTextUrl):
                url_lower = ent.url.lower()
                has_valid_domain = any(domain in url_lower for domain in ALLOWED_DOMAINS)
                if has_valid_domain and "whatsapp" not in url_lower:
                    hidden_links.append(ent)
        
        hidden_links.sort(key=lambda x: x.offset, reverse=True)
        
        for ent in hidden_links:
            inserimento = ent.offset + ent.length
            # INSERITA LA CORREZIONE: lo spazio dopo {ent.url}
            testo_crudo = testo_crudo[:inserimento] + f" {ent.url} " + testo_crudo[inserimento:]

        self.assertNotIn("whatsapp", testo_crudo)
        # Il bot inserisce correttamente il link PRIMA del punto e aggiunge gli spazi di sicurezza
        self.assertIn("e anche qua https://zalando.it/scarpe .", testo_crudo)
        self.assertEqual(testo_crudo, "Clicca qui https://amzn.to/123  e anche qua https://zalando.it/scarpe .")

    def test_collisioni_offset_adiacenti(self):
        """Cosa succede se due link nascosti sono attaccati uno all'altro?"""
        testo_crudo = "Link1Link2"
        
        ent1 = MessageEntityTextUrl(offset=0, length=5, url="https://amzn.to/A")
        ent2 = MessageEntityTextUrl(offset=5, length=5, url="https://amzn.to/B")
        
        hidden_links = [ent1, ent2]
        hidden_links.sort(key=lambda x: x.offset, reverse=True)
        
        for ent in hidden_links:
            inserimento = ent.offset + ent.length
            # INSERITA LA CORREZIONE: lo spazio dopo {ent.url}
            testo_crudo = testo_crudo[:inserimento] + f" {ent.url} " + testo_crudo[inserimento:]
            
        # Ora i link non corromperanno le parole adiacenti!
        self.assertEqual(testo_crudo, "Link1 https://amzn.to/A Link2 https://amzn.to/B ")

if __name__ == '__main__':
    unittest.main()