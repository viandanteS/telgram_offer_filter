import unittest
import filters
from filters import evaluate_message

class TestBotFilters(unittest.TestCase):

    def setUp(self):
        # Reset dello stato prima di ogni test per evitare interferenze
        filters.SUPER_OFFERS_ACTIVE = False
        # Impostiamo keyword fisse per test prevedibili a prescindere dal .env locale
        filters.KEYWORDS = ["offerta", "amazon", "tenda"]
        filters.PREMIUM_BRANDS = ["columbia", "the north face"]
        filters.BLACKLIST = ["terminato", "esaurito"]

    # ==========================================
    # 1. TEST: PARSING E CALCOLO SCONTI (Generic)
    # ==========================================
    def test_sconto_esplicito_valido(self):
        msg = "Tenda da campeggio pazzesca! Sconto del 55% a soli 45€! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertTrue(is_valid)
        self.assertEqual(ctx.discount_percent, 55)

    def test_sconto_esplicito_invalido_troppo_basso(self):
        msg = "Tenda in offerta al 40% a soli 60€! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("insufficiente", reason)

    def test_sconto_matematico_valido(self):
        msg = "Ottima offerta amazon! Prima costava 100,00 €, ora a 40,00 €! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertTrue(is_valid)
        self.assertEqual(ctx.discount_percent, 60) # (100-40)/100 = 60%

    def test_sconto_matematico_invalido(self):
        msg = "Ottima offerta amazon! Da 100 € a 80 €! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertEqual(ctx.discount_percent, 20)
        self.assertIn("insufficiente", reason)

    def test_prezzi_alti_con_migliaia(self):
        msg = "Tenda spaziale amazon! Da 1.250,00 € passa a soli 500,00 € https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertTrue(is_valid)
        self.assertEqual(ctx.discount_percent, 60) # (1250-500)/1250 = 60%
        self.assertEqual(ctx.current_price, 500.0)
        self.assertEqual(ctx.old_price, 1250.0)

    # ==========================================
    # 2. TEST: PREMIUM BRANDS
    # ==========================================
    def test_premium_brand_sconto_valido(self):
        msg = "Zaino The North Face bellissimo! Passa da 200€ a 50€! (75%) https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertTrue(is_valid)
        self.assertEqual(ctx.brand_name, "The North Face")
        self.assertTrue(ctx.is_premium_brand)

    def test_premium_brand_sconto_invalido(self):
        # Per un premium serve almeno il 70%, qui è al 60% (da 100 a 40) - WAIT, The North Face necessita >= 70%
        # Proviamo con 60%
        msg = "Giacca The North Face passa da 100€ a 40€ (60% di sconto) https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("richiede 70%", reason)

    # ==========================================
    # 3. TEST: BLACKLIST E PAROLE CHIAVE
    # ==========================================
    def test_nessuna_parola_chiave_scartato(self):
        msg = "Prodotto misterioso. 100€ -> 20€ (80%). https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Nessuna parola chiave", reason)

    def test_blacklist_blocca_messaggio_valido(self):
        msg = "Super offerta tenda! Sconto 60%! Da 100€ a 40€. Peccato sia esaurito! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Blacklist", reason)

    def test_blacklist_blocca_premium_valido(self):
        msg = "Zaino The North Face a 10€ anziché 100€ (90%). Purtroppo è terminato. https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Blacklist", reason)

    # ==========================================
    # 4. TEST: SUPER OFFERS MODE (>90%)
    # ==========================================
    def test_super_offer_attiva_senza_keyword(self):
        filters.SUPER_OFFERS_ACTIVE = True
        # Niente parole chiave, ma 95% di sconto
        msg = "Prodotto sconosciuto. Da 1000€ a 50€! (95%) https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertTrue(is_valid)
        self.assertEqual(ctx.brand_name, "SUPER OFFERTA")

    def test_super_offer_disattiva_senza_keyword_scartato(self):
        filters.SUPER_OFFERS_ACTIVE = False
        msg = "Prodotto sconosciuto. Da 1000€ a 50€! (95%) https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Nessuna parola chiave", reason)

    def test_super_offer_attiva_bloccata_da_blacklist(self):
        filters.SUPER_OFFERS_ACTIVE = True
        msg = "Prodotto sconosciuto. Da 100€ a 5€! (95%). Ma è esaurito. https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Blacklist", reason)

    # ==========================================
    # 5. TEST: COMPORTAMENTI LIMITE ED ESTREMI
    # ==========================================
    def test_nessuno_sconto_scartato(self):
        msg = "Bellissima tenda amazon a 100€! Niente sconti. https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Nessuno sconto rilevato", reason)

    def test_recupero_link(self):
        msg = "Offerta assurda! 100€ -> 20€ https://www.amazon.it/dp/B08XYZ?ref=123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertTrue(is_valid)
        self.assertEqual(ctx.link, "https://www.amazon.it/dp/B08XYZ?ref=123")

    import unittest
import filters
from filters import evaluate_message

class TestBotFiltersHardcore(unittest.TestCase):

    def setUp(self):
        filters.SUPER_OFFERS_ACTIVE = False
        filters.KEYWORDS = ["offerta", "amazon", "tenda", "zaino"]
        filters.PREMIUM_BRANDS = ["columbia", "the north face"]
        filters.BLACKLIST = ["terminato", "esaurito", "fine scorte"]

    # ==========================================
    # 1. TEST ESTREMI SUI FORMATI DEI PREZZI
    # ==========================================
    def test_formati_prezzo_caotici(self):
        # Spazi strani, € messi prima, virgole e punti mischiati
        msg = "🔥 OFFERTA AMAZON! 🔥 Da €   1.299,00 crolla a 8,50€ !!! Incredibile. https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertEqual(ctx.old_price, 1299.0)
        self.assertEqual(ctx.current_price, 8.5)
        self.assertEqual(ctx.discount_percent, 99) # (1299 - 8.5) / 1299 = 99%

    def test_prezzi_inglesi_e_interi(self):
        # Formato USA (1,299.00) e prezzo intero senza decimali (15 €)
        msg = "Zaino in offerta: was € 1,299.00 now only 15 €! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertEqual(ctx.old_price, 1299.0)
        self.assertEqual(ctx.current_price, 15.0)
        self.assertEqual(ctx.discount_percent, 98)

    # ==========================================
    # 2. TEST CASE INSENSITIVITY (Maiuscole/Minuscole)
    # ==========================================
    def test_case_insensitivity_totale(self):
        # Testiamo se il bot riconosce brand e keyword scritti in CamelCase o mischiati
        msg = "Guarda questa oFfErTa su una fantastica felpa tHe NoRtH fAcE! Sconto del 75%! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertTrue(ctx.is_premium_brand)
        self.assertEqual(ctx.brand_name, "The North Face")
        self.assertEqual(ctx.discount_percent, 75)

    def test_blacklist_case_insensitive(self):
        msg = "Offerta amazon pazzesca! Sconto 80%! Peccato che sia eSaUrItO. https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        self.assertFalse(is_valid)
        self.assertIn("Blacklist", reason)

    # ==========================================
    # 3. TEST CONFLITTI E PRECEDENZE
    # ==========================================
    def test_conflitto_sconto_esplicito_vs_matematico(self):
        # Il testo dice 50%, ma la matematica dice 80% (da 100€ a 20€).
        # Dato che ExplicitPercentageExtractor è il primo della lista in build_filter_pipeline(),
        # DEVE vincere lo sconto esplicito (50%).
        msg = "Offerta amazon: Sconto del 50%! Da 100€ passa a 20€! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertEqual(ctx.discount_percent, 50)
        # Ma deve comunque aver catturato il prezzo corrente per la stampa a terminale
        self.assertEqual(ctx.current_price, 20.0)

    def test_sconto_matematico_senza_percentuale_esplicita(self):
        # Non c'è il simbolo % nel testo. Deve subentrare il MathPriceExtractor.
        msg = "Tenda amazon in super promo: costava 200,00€, ora la porti a casa con 60,00€! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertEqual(ctx.discount_percent, 70) # (200-60)/200 = 70%

    def test_assenza_totale_di_prezzi_ma_sconto_valido(self):
        # Nessun simbolo €, solo la percentuale. Il bot deve calcolare lo sconto e approvare.
        msg = "Zaino amazon clamoroso con uno sconto del 65% tramite coupon! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertEqual(ctx.discount_percent, 65)
        self.assertEqual(ctx.current_price, 0.0) # Non avendo trovato €, il prezzo resta 0.0 (che stamperà "N/D")

    # ==========================================
    # 4. TEST LOGICA "MAX / MIN" (Come da te richiesto)
    # ==========================================
    def test_logica_inversa_prezzi(self):
        # Hai impostato che il bot prende il max() come vecchio prezzo e min() come nuovo.
        # Anche se il messaggio è scritto "al contrario", il bot deve calcolare lo sconto correttamente.
        msg = "Offerta amazon! A soli 30€ invece che 150€! https://amzn.to/123"
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertEqual(ctx.old_price, 150.0)
        self.assertEqual(ctx.current_price, 30.0)
        self.assertEqual(ctx.discount_percent, 80)

    # ==========================================
    # 5. TEST MESSAGGIO SPORCO REALE (Telegram Style)
    # ==========================================
    def test_messaggio_reale_telegram(self):
        # Simuliamo un mega messaggio pieno di emoji, a capo multipli e formattazione sporca
        msg = """
        🚨 MEGA OFFERTA AMAZON 🚨
        
        🧥 Giacca Columbia Invernale da Uomo
        
        ❌ Prezzo precedente: € 229,99
        ✅ PREZZO BOMBA: 45,50 €
        
        👉 Clicca qui: https://amzn.to/123
        
        Affrettati prima che finisca!!!
        """
        is_valid, reason, ctx = evaluate_message(msg)
        
        self.assertTrue(is_valid)
        self.assertTrue(ctx.is_premium_brand)
        self.assertEqual(ctx.brand_name, "Columbia")
        self.assertEqual(ctx.old_price, 229.99)
        self.assertEqual(ctx.current_price, 45.50)
        self.assertEqual(ctx.discount_percent, 80)

    # ==========================================
    # 6. TEST LIMITI SUPER OFFERTE
    # ==========================================
    def test_limite_esatto_super_offerta(self):
        filters.SUPER_OFFERS_ACTIVE = True
        
        # Test 89% (Dovrebbe fallire se non ha keyword, o passare come generica se ha keyword)
        msg_89 = "Oggetto misterioso. Da 100€ a 11€. https://amzn.to/123"
        is_valid_89, _, ctx_89 = evaluate_message(msg_89)
        self.assertFalse(is_valid_89) # Scartato: No keyword e sconto < 90
        
        # Test 90% (Deve passare come SUPER OFFERTA anche senza keyword)
        msg_90 = "Oggetto misterioso. Da 100€ a 10€. https://amzn.to/123"
        is_valid_90, _, ctx_90 = evaluate_message(msg_90)
        self.assertTrue(is_valid_90)
        self.assertEqual(ctx_90.brand_name, "SUPER OFFERTA")

if __name__ == '__main__':
    unittest.main()