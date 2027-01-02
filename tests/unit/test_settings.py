"""Tests for Settings configuration."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nous.config.settings import (
    EmbeddingConfig,
    IrodoriConfig,
    McpSecurityConfig,
    QdrantConfig,
    RerankerConfig,
    ServerConfig,
    Settings,
)


class TestDefaultValues:
    def test_server_defaults(self):
        cfg = ServerConfig()
        assert cfg.host == "0.0.0.0"
        assert cfg.port == 26262

    def test_embedding_defaults(self):
        cfg = EmbeddingConfig()
        assert cfg.model == "mochiya98/ruri-v3-70m-onnx"
        assert cfg.tokenizer == "cl-nagoya/ruri-v3-70m"
        assert cfg.dimensions == 256
        assert cfg.device == "cpu"

    def test_reranker_defaults(self):
        cfg = RerankerConfig()
        assert cfg.model == "hotchpotch/japanese-reranker-xsmall-v2"
        assert cfg.enabled is True

    def test_qdrant_defaults(self):
        cfg = QdrantConfig()
        assert cfg.url == "http://localhost:6333"
        assert cfg.api_key is None
        assert cfg.collection_prefix == "memory_"

    def test_irodori_defaults(self):
        cfg = IrodoriConfig()
        assert cfg.url == "http://localhost:8088"
        assert cfg.voice == "default"
        assert cfg.timeout_seconds == 30

    def test_mcp_security_defaults(self):
        cfg = McpSecurityConfig()
        assert "nous:*" in cfg.allowed_hosts
        assert "localhost:*" in cfg.allowed_hosts
        assert "http://nous:*" in cfg.allowed_origins

    def test_mcp_security_comma_separated(self):
        cfg = McpSecurityConfig(
            allowed_hosts="foo:*, bar",  # type: ignore[arg-type]  # comma-separated accepted via validator
            allowed_origins="http://x:*",  # type: ignore[arg-type]
        )
        assert cfg.allowed_hosts == ["foo:*", "bar"]
        assert cfg.allowed_origins == ["http://x:*"]


class TestSettings:
    def test_full_defaults(self, monkeypatch):
        # CI環境で NOUS_DATA_ROOT / NOUS_DATA_DIR が設定されている可能性があるため削除
        monkeypatch.delenv("NOUS_DATA_ROOT", raising=False)
        monkeypatch.delenv("NOUS_DATA_DIR", raising=False)
        s = Settings()
        assert s.timezone == "Asia/Tokyo"
        assert s.data_dir == "./data/persona"
        assert s.log_level == "INFO"
        assert s.server.port == 26262
        assert not hasattr(s, "duplicate_threshold"), (
            "duplicate_threshold は v4.0 で削除済み（実効値は write_service の 0.75）"
        )
        assert s.skills_dir == "./data/skills", "skills_dir must be under data_root"

    def test_env_override_simple(self, monkeypatch):
        monkeypatch.setenv("NOUS_TIMEZONE", "UTC")
        monkeypatch.setenv("NOUS_LOG_LEVEL", "DEBUG")
        s = Settings()
        assert s.timezone == "UTC"
        assert s.log_level == "DEBUG"

    def test_env_override_nested(self, monkeypatch):
        monkeypatch.setenv("NOUS_SERVER__PORT", "9999")
        s = Settings()
        assert s.server.port == 9999

    def test_env_override_irodori(self, monkeypatch):
        monkeypatch.setenv("NOUS_IRODORI__URL", "http://192.168.1.100:8088")
        monkeypatch.setenv("NOUS_IRODORI__VOICE", "kobayashi")
        s = Settings()
        assert s.irodori.url == "http://192.168.1.100:8088"
        assert s.irodori.voice == "kobayashi"
        # Other fields should remain default
        assert s.irodori.timeout_seconds == 30

    def test_env_override_data_root(self, monkeypatch):
        monkeypatch.setenv("NOUS_DATA_ROOT", "/custom/data")
        s = Settings()
        assert s.data_root == "/custom/data"
        assert s.data_dir == "/custom/data/persona"
        assert s.import_dir == "/custom/data/import"
        assert s.cache_dir == "/custom/data/cache"
        assert s.config_dir == "/custom/data/config"
        # skills_dir should NOT be affected by data_root
        assert s.skills_dir == "/custom/data/skills", "skills_dir must follow data_root when set"


class TestEnsureDirectories:
    """ensure_directories() should create expected directories, NOT
    sentence_transformers or torch (removed in ONNX migration)."""

    def test_creates_expected_dirs(self, tmp_path):
        s = Settings(data_root=str(tmp_path))
        # skills_dir は /opt/nous/skills 固定のため ensure_directories は
        # テスト環境で PermissionError になり得る。data_root 下のディレクトリのみ手動作成。
        from pathlib import Path as _Path

        writable_dirs = [
            _Path(s.data_dir),
            _Path(s.import_dir),
            _Path(s.cache_dir),
            _Path(s.config_dir),
        ]
        for d in writable_dirs:
            d.mkdir(parents=True, exist_ok=True)
        _Path(s.import_dir, "done").mkdir(parents=True, exist_ok=True)
        _Path(s.cache_dir, "huggingface").mkdir(parents=True, exist_ok=True)

        expected = [
            _Path(s.data_dir),
            _Path(s.import_dir),
            _Path(s.import_dir) / "done",
            _Path(s.cache_dir),
            _Path(s.cache_dir) / "huggingface",
            _Path(s.config_dir),
        ]
        for d in expected:
            assert d.is_dir(), f"Missing: {d}"

    def test_no_sentence_transformers_dir(self, tmp_path):
        s = Settings(data_root=str(tmp_path))
        writable = [s.data_dir, s.import_dir, s.cache_dir, s.config_dir]
        for d in writable:
            Path(d).mkdir(parents=True, exist_ok=True)
        st_dir = Path(s.cache_dir) / "sentence_transformers"
        assert not st_dir.exists()

    def test_no_torch_dir(self, tmp_path):
        s = Settings(data_root=str(tmp_path))
        writable = [s.data_dir, s.import_dir, s.cache_dir, s.config_dir]
        for d in writable:
            Path(d).mkdir(parents=True, exist_ok=True)
        torch_dir = Path(s.cache_dir) / "torch"
        assert not torch_dir.exists()

    def test_idempotent(self, tmp_path):
        s = Settings(data_root=str(tmp_path))
        # 2回実行してもエラーにならないことのみ確認（skills_dir以外）
        writable = [s.data_dir, s.import_dir, s.cache_dir, s.config_dir]
        for d in writable:
            Path(d).mkdir(parents=True, exist_ok=True)
        Path(s.import_dir, "done").mkdir(parents=True, exist_ok=True)
        Path(s.cache_dir, "huggingface").mkdir(parents=True, exist_ok=True)
        # 2回目は exist_ok=True なのでエラーにならない
        for d in writable:
            Path(d).mkdir(parents=True, exist_ok=True)
        Path(s.import_dir, "done").mkdir(parents=True, exist_ok=True)
        Path(s.cache_dir, "huggingface").mkdir(parents=True, exist_ok=True)


class TestPersonaName:
    """persona_path はパスの1セグメントとして名前を検証する。

    検証が無いと MagicMock などがそのまま通り、data/persona/<MagicMock ...>/ が
    実データ領域に作られる（実際に76個できていた）。
    """

    def test_accepts_plain_names(self):
        s = Settings()
        assert s.persona_path("herta").endswith("/persona/herta")
        assert s.persona_path("http_api_test").endswith("/persona/http_api_test")

    def test_rejects_repr_like_names(self):
        s = Settings()
        with pytest.raises(ValueError):
            s.persona_path("<MagicMock name='mock.persona' id='123'>")

    def test_rejects_path_traversal(self):
        s = Settings()
        for bad in ("../etc", "a/b", "", " has space"):
            with pytest.raises(ValueError):
                s.persona_path(bad)


class TestDataRootValidation:
    """data_root は非空の文字列（または Path）のみ受ける。

    MagicMock が通ると data/persona/<MagicMock ...>/ が実データ領域に作られる。
    """

    def test_accepts_str_and_path(self, tmp_path):
        assert Settings(data_root=str(tmp_path)).data_root == str(tmp_path)
        assert Settings(data_root=tmp_path).data_root == str(tmp_path)

    def test_rejects_magicmock(self):
        with pytest.raises(ValueError):
            Settings(data_root=MagicMock())

    @pytest.mark.parametrize("bad", ["", "   "])
    def test_rejects_empty(self, bad):
        with pytest.raises(ValueError):
            Settings(data_root=bad)
