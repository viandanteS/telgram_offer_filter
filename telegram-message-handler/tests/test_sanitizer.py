from __future__ import annotations

from telethon.helpers import add_surrogate
from telethon.tl.types import (
    InlineButtonTypeUrl,
    KeyboardInlineButton,
    KeyboardInlineButtonRow,
    MessageEntityTextUrl,
    ReplyInlineMarkup,
)

from sanitizer import (
    expand_hidden_links,
    extract_allowed_urls,
    is_allowed_url,
    prepare_message_text,
    sanitize_text,
)


def test_is_allowed_url_strict_hostname():
    assert is_allowed_url("https://www.amazon.it/dp/B09V3KXJPB") is True
    assert is_allowed_url("https://amzn.to/3AbCdEf") is True
    assert is_allowed_url("https://www.zalando.it/nike-air.html") is True
    assert is_allowed_url("https://t.me/offerte_amazon_italia") is False
    assert is_allowed_url("https://instagram.com/zalando_deals") is False
    assert is_allowed_url("https://evil-amazon.it.attacker.com/dp/123") is False
    assert is_allowed_url("javascript:alert(1)") is False


def test_expand_hidden_links_utf16_with_emojis():
    text = "🔥🔥 Super Giacca Columbia — Vedi offerta qui!"
    surrogate = add_surrogate(text)
    target = "qui"
    offset_utf16 = surrogate.index(target)
    length_utf16 = len(target)

    ent = MessageEntityTextUrl(
        offset=offset_utf16,
        length=length_utf16,
        url="https://amzn.to/columbia",
    )
    spam_ent = MessageEntityTextUrl(
        offset=0,
        length=2,
        url="https://t.me/spam_channel",
    )

    expanded = expand_hidden_links(text, entities=[ent, spam_ent])
    assert "https://amzn.to/columbia" in expanded
    assert "qui https://amzn.to/columbia !" in expanded
    assert "t.me/spam_channel" not in expanded


def test_expand_inline_keyboard_buttons():
    markup = ReplyInlineMarkup(
        rows=[
            KeyboardInlineButtonRow(
                buttons=[
                    KeyboardInlineButton(
                        text="🛒 Compra su Amazon",
                        type=InlineButtonTypeUrl(url="https://amzn.to/btn123"),
                    ),
                    KeyboardInlineButton(
                        text="Canale WhatsApp",
                        type=InlineButtonTypeUrl(url="https://whatsapp.com/channel/1"),
                    ),
                ]
            )
        ]
    )
    expanded = expand_hidden_links("Offerta Nike 49€", entities=None, reply_markup=markup)
    assert "https://amzn.to/btn123" in expanded
    assert "whatsapp.com" not in expanded


def test_sanitize_text_nfkc_and_footer_removal():
    raw = (
        "𝗢𝗙𝗙𝗘𝗥𝗧𝗔 𝗡𝗜𝗞𝗘\u200b\n"
        "Prezzo 49,99€ https://www.amazon.it/dp/B012345678\n"
        "Seguici su WhatsApp: https://whatsapp.com/channel/abc\n"
        "In qualità di Affiliato Amazon, ricevo un guadagno dagli acquisti idonei.\n"
    )
    cleaned = sanitize_text(raw)
    assert "OFFERTA NIKE" in cleaned
    assert "\u200b" not in cleaned
    assert "https://www.amazon.it/dp/B012345678" in cleaned
    assert "WhatsApp" not in cleaned
    assert "Affiliato Amazon" not in cleaned


def test_prepare_message_text_end_to_end():
    raw = "💣 𝗡𝗜𝗞𝗘 Air Force a 45€ 👉 clicca\nSeguici sul canale Telegram: https://t.me/foo"
    surrogate = add_surrogate(raw)
    idx = surrogate.index("clicca")
    ent = MessageEntityTextUrl(offset=idx, length=6, url="https://amzn.to/nike45")
    prepared = prepare_message_text(raw, entities=[ent])
    assert "NIKE Air Force" in prepared
    assert "https://amzn.to/nike45" in prepared
    assert "t.me/foo" not in prepared
    assert extract_allowed_urls(prepared) == ["https://amzn.to/nike45"]
