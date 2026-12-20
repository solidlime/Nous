"""tests/unit/test_voice_engine.py"""

from nous.domain.config.chat_config import ChatConfig
from nous.domain.config.session_config import SessionConfig


def test_default_is_chibi():
    assert SessionConfig().voice_engine == "chibi"


def test_irodori_accepted():
    assert SessionConfig(voice_engine="irodori").voice_engine == "irodori"


def test_invalid_falls_back_to_chibi():
    assert SessionConfig(voice_engine="bogus").voice_engine == "chibi"


def test_chat_config_flat_distribution():
    cfg = ChatConfig(voice_engine="irodori")
    assert cfg.voice_engine == "irodori"
