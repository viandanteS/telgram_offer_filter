from __future__ import annotations

from config import RuntimeState
from filters import OfferFilter


def test_offer_filter_word_boundaries_and_url_stripping():
    state = RuntimeState(
        keywords=["lg", "nike", "the north face"],
        black_list=["esaurita", "whatsapp"],
        min_discount_percent=50,
    )
    flt = OfferFilter(state)

    # "lg" non deve matchare dentro "largo" o dentro hash URL
    assert flt.pre_filter("Pantalone largo a 20€ https://amzn.to/lg123") is False
    assert flt.pre_filter("Monitor LG UltraGear 27 in sconto!") is True
    assert flt.pre_filter("Giacca The North Face 50%") is True
    assert flt.pre_filter("Nike Air Force ma è esaurita") is False


def test_offer_filter_runtime_updates_and_validation():
    state = RuntimeState(
        keywords=["columbia"],
        black_list=["cover"],
        min_discount_percent=50,
    )
    flt = OfferFilter(state)

    ok, reason = flt.is_valid_offer(
        {
            "product_name": "Giacca Columbia Powder",
            "brand": "Columbia",
            "discount_percentage": 55,
        }
    )
    assert ok is True
    assert reason is None

    state.set_min_discount(60)
    ok2, reason2 = flt.is_valid_offer(
        {
            "product_name": "Giacca Columbia Powder",
            "brand": "Columbia",
            "discount_percentage": 55,
        }
    )
    assert ok2 is False
    assert "sconto insufficiente" in (reason2 or "")

    state.add_keywords(["salomon"])
    assert flt.pre_filter("Scarpe Salomon Trail") is True
