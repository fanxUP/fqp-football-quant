"""Tests for odds conversion and debiasing functions."""

from __future__ import annotations

import pytest

from scripts.odds_conversion import (
    fallback_probabilities,
    implied_probabilities,
    normalize_probabilities,
    overround,
    shin_method,
)


class TestImpliedProbabilities:
    def test_basic_conversion(self):
        result = implied_probabilities({"3": 2.0, "1": 3.5, "0": 4.0})
        assert result["3"] == 0.5
        assert result["1"] == pytest.approx(1.0 / 3.5)
        assert result["0"] == 0.25

    def test_skips_zero_odds(self):
        result = implied_probabilities({"3": 2.0, "1": 0, "0": 4.0})
        assert "1" not in result
        assert len(result) == 2

    def test_skips_none_odds(self):
        result = implied_probabilities({"3": 2.0, "1": None, "0": 4.0})
        assert "1" not in result


class TestNormalizeProbabilities:
    def test_sums_to_one(self):
        result = normalize_probabilities({"3": 2.0, "1": 3.5, "0": 4.0})
        assert sum(result.values()) == pytest.approx(1.0)

    def test_preserves_order(self):
        """Favorite should remain favorite after normalization."""
        odds = {"3": 1.8, "1": 3.5, "0": 5.0}
        result = normalize_probabilities(odds)
        assert result["3"] > result["1"] > result["0"]

    def test_raises_on_invalid_odds(self):
        with pytest.raises(ValueError):
            normalize_probabilities({"3": 0, "1": 0, "0": 0})


class TestOverround:
    def test_overround_positive_for_market_odds(self):
        """Market odds should have overround > 0 (margin exists)."""
        o = overround({"3": 1.8, "1": 3.5, "0": 5.0})
        assert o > 0.0

    def test_overround_is_float(self):
        o = overround({"3": 2.0, "1": 3.5, "0": 4.0})
        assert isinstance(o, float)


class TestShinMethod:
    def test_probabilities_sum_to_one(self):
        odds = {"3": 1.8, "1": 3.5, "0": 5.0}
        result = shin_method(odds)
        assert sum(result.values()) == pytest.approx(1.0)

    def test_all_probabilities_positive(self):
        odds = {"3": 1.8, "1": 3.5, "0": 5.0}
        result = shin_method(odds)
        for v in result.values():
            assert v > 0

    def test_two_outcome_market(self):
        """Should handle two-outcome markets (e.g., over/under)."""
        result = shin_method({"over": 1.9, "under": 1.9})
        assert sum(result.values()) == pytest.approx(1.0)


def test_fallback_preserves_historical_probabilities():
    assert fallback_probabilities({"3": 1.8, "1": 3.5, "0": 5.0}) == pytest.approx(
        {"3": 0.5705969154443161, "1": 0.2600099380936043, "0": 0.1693931464620796},
        abs=1e-12,
    )


@pytest.mark.parametrize("prices", [(3, 3, 3), (4, 4, 4), (1.1, 1.1, 1.1), (1.9, 1.9)])
def test_fallback_normalizes_boundary_prices(prices):
    odds = {str(i): price for i, price in enumerate(prices)}
    assert fallback_probabilities(odds) == pytest.approx(normalize_probabilities(odds))
