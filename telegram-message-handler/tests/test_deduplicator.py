from __future__ import annotations

from deduplicator import Deduplicator


def test_dedup_pre_llm_asin_and_text_hash():
    now = 100.0
    dedup = Deduplicator(ttl_seconds=86400, clock=lambda: now)

    # Primo messaggio con testo A e ASIN B001 -> non duplicato
    is_dup, _ = dedup.is_pre_llm_duplicate("Super offerta giacca Columbia https://www.amazon.it/dp/B001", ["amazon:B001"])
    assert is_dup is False

    # Stesso testo identico -> duplicato per hash
    is_dup2, reason2 = dedup.is_pre_llm_duplicate("Super offerta giacca Columbia https://www.amazon.it/dp/B001", ["amazon:B001"])
    assert is_dup2 is True
    assert reason2 == "text_hash"

    # Registriamo l'invio dell'ASIN B001
    dedup.record_sent_offer("Columbia Giacca", 49.0, "Columbia", product_key="amazon:B001")

    # Altro canale con testo completamente diverso ma stesso ASIN -> duplicato pre-LLM!
    is_dup3, reason3 = dedup.is_pre_llm_duplicate("BOMBA PREZZO IMPERDIBILE https://www.amazon.it/dp/B001", ["amazon:B001"])
    assert is_dup3 is True
    assert reason3 == "product_key"

    # Messaggio multi-offerta con un ASIN vecchio e uno nuovo -> deve passare
    is_dup4, _ = dedup.is_pre_llm_duplicate("Combo B001 + B002", ["amazon:B001", "amazon:B002"])
    assert is_dup4 is False


def test_dedup_short_product_names_and_ttl_expiry():
    now = 1000.0
    dedup = Deduplicator(ttl_seconds=3600, clock=lambda: now)

    dedup.record_sent_offer("Nike Air Force 1", 55.0, "Nike")
    assert dedup.is_offer_duplicate("Scarpe Nike Air Force 1 '07", 55.2, "Nike") is True
    assert dedup.is_offer_duplicate("Nike Air Force 1", 90.0, "Nike") is False

    # Dopo scadenza TTL (3601s) non deve più risultare duplicato
    now += 3601.0
    assert dedup.is_offer_duplicate("Nike Air Force 1", 55.0, "Nike") is False
