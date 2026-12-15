from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SERVICE_DIR = TESTS_DIR.parent
for _path in (str(SERVICE_DIR), str(TESTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from config import Settings  # noqa: E402


def make_test_settings(**overrides) -> Settings:
    defaults = {
        "api_id": 123456,
        "api_hash": "test_hash",
        "session_string": "test_session",
        "destination_group": -5158189522,
        "admin_username": "jiinchuuriki95",
        "admin_user_id": None,
        "groq_api_key": "",
        "groq_primary_model": "openai/gpt-oss-120b",
        "groq_fallback_models": ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
        "openrouter_api_key": "test_openrouter_key",
        "primary_model": "openrouter/free",
        "fallback_models": ["fallback/model-a"],
        "llm_temperature": 0.0,
        "keywords": ["columbia", "nike", "the north face", "stussy"],
        "black_list": ["scaduta", "esaurita", "whatsapp"],
        "min_discount_percent": 50,
        "amazon_affiliate_tag": None,
        "batch_window_seconds": 0.05,
        "max_batch_messages": 8,
        "max_batch_chars": 8000,
        "max_queue_size": 500,
        "dedup_ttl_seconds": 86400,
    }
    defaults.update(overrides)
    return Settings(**defaults)
