"""Tests for ProviderConfig reasoning fields (R1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from nous.domain.config.provider_config import ProviderConfig


class TestProviderConfigReasoning:
    def test_defaults(self):
        """reasoning_enabled は False, reasoning_effort は "medium" がデフォルト."""
        cfg = ProviderConfig()
        assert cfg.reasoning_enabled is False
        assert cfg.reasoning_effort == "medium"

    def test_reasoning_enabled_can_be_set(self):
        cfg = ProviderConfig(reasoning_enabled=True)
        assert cfg.reasoning_enabled is True

    @pytest.mark.parametrize("effort", ["low", "medium", "high", "max"])
    def test_valid_efforts_accepted(self, effort: str):
        cfg = ProviderConfig(reasoning_effort=effort)
        assert cfg.reasoning_effort == effort

    def test_invalid_effort_clamped_to_medium(self):
        """許容値以外の reasoning_effort は既定 "medium" へ clamp（raise しない）."""
        cfg = ProviderConfig(reasoning_effort="ultra")
        assert cfg.reasoning_effort == "medium"

    def test_to_safe_dict_includes_reasoning(self):
        """to_safe_dict に新フィールドが含まれる."""
        cfg = ProviderConfig(reasoning_enabled=True, reasoning_effort="high")
        d = cfg.to_safe_dict()
        assert d["reasoning_enabled"] is True
        assert d["reasoning_effort"] == "high"


class TestProviderConfigTemperature:
    def test_temperature_rounded_to_two_decimals(self):
        """3桁以上の temperature は小数点2桁に丸められる.

        Python の round は banker's rounding + float 表現の影響を受ける:
        round(0.725, 2) == 0.72（0.725 は実際には 0.72499... として格納される）。
        """
        cfg = ProviderConfig(temperature=0.725)
        assert cfg.temperature == 0.72

    def test_temperature_clamp_still_applies_after_round(self):
        cfg = ProviderConfig(temperature=5.0)
        assert cfg.temperature == 2.0
        cfg2 = ProviderConfig(temperature=-1.0)
        assert cfg2.temperature == 0.0

    @pytest.mark.parametrize("value", [0.7, 0.725, 1.23456, 0.123456789])
    def test_temperature_always_at_most_two_decimals(self, value: float):
        cfg = ProviderConfig(temperature=value)
        assert cfg.temperature == round(cfg.temperature, 2)


class TestProviderConfigCost:
    """金額表示（#213 A）。「0 円」と「分からない」を混ぜないことが主眼。"""

    def test_no_price_configured_returns_none(self):
        cfg = ProviderConfig()
        assert cfg.estimate_cost({"prompt_tokens": 1000, "completion_tokens": 500}) is None

    def test_null_usage_returns_none(self):
        cfg = ProviderConfig(price_input_per_1m=1.0, price_output_per_1m=2.0)
        assert cfg.estimate_cost(None) is None
        assert cfg.estimate_cost({}) is None

    def test_computes_from_both_prices(self):
        cfg = ProviderConfig(price_input_per_1m=3.0, price_output_per_1m=15.0)
        # 1M 入力 $3 + 0.5M 出力 $7.5
        cost = cfg.estimate_cost({"prompt_tokens": 1_000_000, "completion_tokens": 500_000})
        assert cost == pytest.approx(10.5)

    def test_input_price_alone_is_enough(self):
        cfg = ProviderConfig(price_input_per_1m=2.0)
        cost = cfg.estimate_cost({"prompt_tokens": 500_000, "completion_tokens": 999})
        assert cost == pytest.approx(1.0)

    def test_missing_token_keys_are_treated_as_zero(self):
        cfg = ProviderConfig(price_input_per_1m=10.0)
        assert cfg.estimate_cost({"completion_tokens": 0}) == 0.0

    @pytest.mark.parametrize("junk", ["abc", None, [], {}, "123x"])
    def test_non_numeric_tokens_do_not_raise(self, junk):
        """provider 差し替えで値の型が変わっても、金額表示のためにターンを落とさない。"""
        cfg = ProviderConfig(price_input_per_1m=1.0)
        assert cfg.estimate_cost({"prompt_tokens": junk, "completion_tokens": junk}) == 0.0

    def test_negative_prices_rejected(self):
        # ``ge=0.0`` は pydantic の検証なので、型を特定して固定する。
        with pytest.raises(ValidationError):
            ProviderConfig(price_input_per_1m=-1.0)
