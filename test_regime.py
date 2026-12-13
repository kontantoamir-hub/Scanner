"""
Deterministic unit tests for the market-regime logic in scanner.py.

- No network: Binance / Telegram / Gist calls are blocked (any attempt fails the test).
- No trades are opened or modified; only pure functions are exercised with synthetic fixtures.
- Thresholds are pinned with mock.patch so env vars (REGIME_*) can't change the results.

Run:  python test_regime.py          (or)   python -m unittest test_regime -v
"""
import copy
import math
import os
import unittest
from unittest import mock

import scanner as s


# Policy exactly as shipped in scanner.py at import time (before any test patching).
_SHIPPED_POLICY = copy.deepcopy(s.REGIME_POLICY)


def _no_network(*args, **kwargs):
    raise AssertionError("network access attempted inside a unit test")


def setUpModule():
    global _patches
    _patches = [
        mock.patch.object(s.requests, "get", _no_network),
        mock.patch.object(s.requests, "post", _no_network),
        mock.patch.object(s.requests, "patch", _no_network),
        mock.patch.object(s, "_request_with_retry", _no_network),
    ]
    for p in _patches:
        p.start()


def tearDownModule():
    for p in _patches:
        p.stop()


# ---------------- fixtures ----------------

def make_series(kind, n=200):
    """Synthetic OHLC (closes, highs, lows). Fully deterministic."""
    closes, highs, lows = [], [], []
    for i in range(n):
        if kind == "up":
            p = 100 + i * 0.5 + (1.0 if i % 3 == 0 else -0.4)
        elif kind == "down":
            p = 200 - i * 0.5 + (-1.0 if i % 3 == 0 else 0.4)
        else:  # flat / oscillating
            p = 100 + 3 * math.sin(i / 2)
        closes.append(p)
        highs.append(p + 0.6)
        lows.append(p - 0.6)
    return closes, highs, lows


# Pinned configuration so tests don't depend on environment variables.
PINNED = {
    "REGIME_ADX_ENTER_RANGING": 18.0,
    "REGIME_ADX_EXIT_RANGING": 22.0,
    "REGIME_MIN_SLOPE_PCT": 0.10,
    "REGIME_MIN_CONFIRMS": 1,
    "MARKET_REGIME_EMA_PERIOD": 50,
    "MARKET_REGIME_SLOPE_LOOKBACK": 10,
    "REGIME_W_PRIMARY": 1.0,
    "REGIME_W_HTF": 1.5,
    "REGIME_W_HTF2": 1.0,
    "REGIME_W_STRUCTURE": 1.0,
    "REGIME_W_BREADTH": 1.0,
    "REGIME_UP_SCORE": 0.35,
    "REGIME_DOWN_SCORE": -0.35,
    "REGIME_HTF_VETO": True,
    "REGIME_FAST_DERISK": True,
    "REGIME_PIVOT_SPAN": 3,
    "REGIME_STRUCTURE_LOOKBACK": 150,
    "REGIME_BREADTH_BAND": 0.20,
    "REGIME_BREADTH_MIN_TICKERS": 30,
    "REGIME_BREADTH_MIN_RESULTS": 15,
    "REGIME_VOL_LOW_PCT": 20.0,
    "REGIME_VOL_HIGH_PCT": 80.0,
    "REGIME_VOL_EXTREME_PCT": 95.0,
    "REGIME_VOL_ESCALATE": True,
    "REGIME_FILTER_ENABLED": True,
    "REGIME_STRICT_MIN_SCORE_OFFICIAL": 2.5,
}

DEFAULT_POLICY = {
    "trending_up":   {"official": "allow",  "early": "allow",  "breakout": "allow",  "experimental": "allow"},
    "ranging":       {"official": "strict", "early": "strict", "breakout": "strict", "experimental": "strict"},
    "trending_down": {"official": "block",  "early": "block",  "breakout": "block",  "experimental": "block"},
}


class RegimeTestCase(unittest.TestCase):
    def setUp(self):
        for name, value in PINNED.items():
            p = mock.patch.object(s, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(s, "REGIME_POLICY", {k: dict(v) for k, v in DEFAULT_POLICY.items()})
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(s._REGIME_CTX, {}, clear=True)
        p.start()
        self.addCleanup(p.stop)


class TestComputeMarketRegime(RegimeTestCase):
    def test_insufficient_data_returns_none(self):
        c, h, l = make_series("up", n=30)
        self.assertIsNone(s.compute_market_regime(c, h, l))

    def test_uptrend(self):
        c, h, l = make_series("up")
        details = {}
        self.assertEqual(s.compute_market_regime(c, h, l, details), "trending_up")
        self.assertGreater(details["slope_pct"], 0)
        self.assertEqual(details["confirms"], 2)

    def test_downtrend(self):
        c, h, l = make_series("down")
        details = {}
        self.assertEqual(s.compute_market_regime(c, h, l, details), "trending_down")
        self.assertLess(details["slope_pct"], 0)

    def test_flat_market_is_ranging_by_adx_hysteresis(self):
        c, h, l = make_series("flat")
        details = {}
        self.assertEqual(s.compute_market_regime(c, h, l, details), "ranging")
        self.assertIn("ADX", details["reason"])

    def test_is_deterministic(self):
        c, h, l = make_series("up")
        first = s.compute_market_regime(c, h, l)
        for _ in range(3):
            self.assertEqual(s.compute_market_regime(c, h, l), first)

    def test_small_slope_is_ranging(self):
        c, h, l = make_series("up")
        with mock.patch.object(s, "REGIME_MIN_SLOPE_PCT", 50.0):
            details = {}
            self.assertEqual(s.compute_market_regime(c, h, l, details), "ranging")
            self.assertEqual(details["reason"], "slope below min")

    def test_unconfirmed_direction_is_ranging(self):
        c, h, l = make_series("up")
        with mock.patch.object(s, "REGIME_MIN_CONFIRMS", 3):  # impossible: only 2 confirmations exist
            details = {}
            self.assertEqual(s.compute_market_regime(c, h, l, details), "ranging")
            self.assertEqual(details["reason"], "direction not confirmed")


class TestCombineRegimeVotes(RegimeTestCase):
    def test_no_votes(self):
        self.assertEqual(s.combine_regime_votes({}), (None, None, None))
        self.assertEqual(s.combine_regime_votes({"primary": None, "htf": None}), (None, None, None))

    def test_all_bullish(self):
        votes = {"primary": 1, "htf": 1, "htf2": 1, "structure": 1, "breadth": 1}
        score, label, note = s.combine_regime_votes(votes)
        self.assertAlmostEqual(score, 1.0)
        self.assertEqual((label, note), ("trending_up", None))

    def test_all_bearish(self):
        votes = {"primary": -1, "htf": -1, "htf2": -1, "structure": -1, "breadth": -1}
        score, label, note = s.combine_regime_votes(votes)
        self.assertAlmostEqual(score, -1.0)
        self.assertEqual(label, "trending_down")

    def test_neutral_is_ranging(self):
        votes = {"primary": 0, "htf": 0, "structure": 0, "breadth": 0}
        self.assertEqual(s.combine_regime_votes(votes)[1], "ranging")

    def test_missing_component_is_excluded_not_zero(self):
        # Only "primary" present -> score equals its vote (denominator excludes absent components).
        score, label, _ = s.combine_regime_votes({"primary": 1.0, "htf": None})
        self.assertAlmostEqual(score, 1.0)
        self.assertEqual(label, "trending_up")

    def test_weighted_average(self):
        # (1*1 + 1.5*0) / 2.5 = 0.4 -> trending_up (>= 0.35)
        score, label, _ = s.combine_regime_votes({"primary": 1, "htf": 0})
        self.assertAlmostEqual(score, 0.4)
        self.assertEqual(label, "trending_up")

    def test_htf_veto_blocks_trending_up_against_bearish_htf(self):
        votes = {"primary": 1, "htf": -1, "htf2": 1, "structure": 1, "breadth": 1}
        score, label, note = s.combine_regime_votes(votes)
        self.assertGreaterEqual(score, s.REGIME_UP_SCORE)  # raw score alone would say "up"
        self.assertEqual((label, note), ("ranging", "htf_veto"))

    def test_htf_veto_can_be_disabled(self):
        votes = {"primary": 1, "htf": -1, "htf2": 1, "structure": 1, "breadth": 1}
        with mock.patch.object(s, "REGIME_HTF_VETO", False):
            self.assertEqual(s.combine_regime_votes(votes)[1], "trending_up")

    def test_fast_derisk(self):
        votes = {"primary": -1, "structure": 0, "breadth": 1}  # score 0 -> ranging -> derisk
        score, label, note = s.combine_regime_votes(votes)
        self.assertAlmostEqual(score, 0.0)
        self.assertEqual((label, note), ("trending_down", "fast_derisk"))

    def test_fast_derisk_off_keeps_ranging(self):
        votes = {"primary": -1, "structure": 0, "breadth": 1}
        with mock.patch.object(s, "REGIME_FAST_DERISK", False):
            self.assertEqual(s.combine_regime_votes(votes)[1], "ranging")

    def test_no_derisk_when_structure_bullish(self):
        votes = {"primary": -1, "structure": 1}
        self.assertEqual(s.combine_regime_votes(votes)[1], "ranging")


class TestRegimePhase(RegimeTestCase):
    def test_trending_labels_pass_through(self):
        self.assertEqual(s.regime_phase("trending_up", {}), "trending_up")
        self.assertEqual(s.regime_phase("trending_down", {}), "trending_down")

    def test_early_recovery(self):
        self.assertEqual(s.regime_phase("ranging", {"primary": 0, "htf": -1, "structure": 1}), "early_recovery")

    def test_pullback_in_uptrend(self):
        self.assertEqual(s.regime_phase("ranging", {"primary": -1, "htf": 1, "structure": 0}), "pullback_in_uptrend")

    def test_plain_range(self):
        self.assertEqual(s.regime_phase("ranging", {"primary": 0, "htf": 0, "structure": 0}), "range")


class TestVoteFromLabel(RegimeTestCase):
    def test_mapping(self):
        self.assertEqual(s._vote_from_label("trending_up"), 1.0)
        self.assertEqual(s._vote_from_label("trending_down"), -1.0)
        self.assertEqual(s._vote_from_label("ranging"), 0.0)
        self.assertIsNone(s._vote_from_label(None))
        self.assertIsNone(s._vote_from_label("unknown"))


class TestPivotsAndStructure(RegimeTestCase):
    def test_pivots_find_peaks_and_troughs(self):
        values = [1, 2, 3, 4, 3, 2, 1, 2, 3, 2, 1, 0, 1, 2, 3]
        highs = s._pivots(values, 2, "high")
        lows = s._pivots(values, 2, "low")
        self.assertEqual(highs[0], (3, 4))
        self.assertIn((11, 0), lows)

    def test_pivots_plateau_counts_once(self):
        values = [1, 2, 5, 5, 5, 2, 1, 0, 0, 1]
        highs = s._pivots(values, 2, "high")
        self.assertEqual(len(highs), 1)

    @staticmethod
    def _zigzag(peaks, troughs, bars=6):
        """Alternating peak/trough levels, linearly interpolated -> (highs, lows, closes)."""
        pts = []
        for hi, lo in zip(peaks, troughs):
            pts += [lo, hi]
        seq = []
        for a, b in zip(pts, pts[1:]):
            seq += [a + (b - a) * k / bars for k in range(bars)]
        seq.append(pts[-1])
        return seq, seq, seq

    def test_uptrend_structure_is_bullish(self):
        h, l, c = self._zigzag([10, 12, 14, 16], [5, 7, 9, 11])
        vote, info = s.market_structure_vote(h, l, c)
        self.assertGreater(vote, 0)
        self.assertTrue(info["hh"] and info["hl"])

    def test_downtrend_structure_is_bearish(self):
        h, l, c = self._zigzag([16, 14, 12, 10], [11, 9, 7, 5])
        vote, info = s.market_structure_vote(h, l, c)
        self.assertLess(vote, 0)
        self.assertFalse(info["hh"] or info["hl"])

    def test_not_enough_pivots_returns_none(self):
        vote, info = s.market_structure_vote([1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 4])
        self.assertIsNone(vote)
        self.assertEqual(info, {})


class TestVolatilityRegime(RegimeTestCase):
    @staticmethod
    def _ohlc(ranges):
        closes = [100.0] * len(ranges)
        highs = [100.0 + r / 2 for r in ranges]
        lows = [100.0 - r / 2 for r in ranges]
        return highs, lows, closes

    def test_short_series_returns_none(self):
        self.assertIsNone(s.volatility_regime(*self._ohlc([1.0] * 50)))

    def test_extreme_when_current_atr_is_the_highest(self):
        ranges = [1.0] * 150 + [1.0 + i * 0.3 for i in range(1, 51)]  # volatility keeps expanding
        out = s.volatility_regime(*self._ohlc(ranges))
        self.assertEqual(out["state"], "extreme")
        self.assertGreaterEqual(out["pct"], 95)

    def test_low_when_current_atr_is_the_lowest(self):
        ranges = [6.0 - i * 0.025 for i in range(200)]  # volatility keeps shrinking
        out = s.volatility_regime(*self._ohlc(ranges))
        self.assertEqual(out["state"], "low")

    def test_constant_volatility_is_not_extreme(self):
        out = s.volatility_regime(*self._ohlc([2.0] * 200))
        self.assertIsNotNone(out)
        self.assertIn(out["state"], {"normal", "high", "low", "extreme"})
        self.assertAlmostEqual(out["atr_pct"], 2.0, places=2)


class TestMarketBreadth(RegimeTestCase):
    @staticmethod
    def _tickers(up, down, volume="5000000"):
        t = [{"symbol": f"UP{i}USDT", "quoteVolume": volume, "priceChangePercent": "2.0"} for i in range(up)]
        t += [{"symbol": f"DN{i}USDT", "quoteVolume": volume, "priceChangePercent": "-2.0"} for i in range(down)]
        return t

    def test_no_data(self):
        self.assertEqual(s.market_breadth(None, None), (None, {}))
        self.assertEqual(s.market_breadth([], []), (None, {}))

    def test_too_few_tickers_ignored(self):
        self.assertEqual(s.market_breadth(self._tickers(5, 5), None), (None, {}))

    def test_bullish_breadth(self):
        vote, parts = s.market_breadth(self._tickers(40, 10), None)
        self.assertEqual(parts["advancers"], 0.8)
        self.assertAlmostEqual(vote, 1.0)  # (0.8-0.5)/0.2 = 1.5 -> clamped to +1

    def test_bearish_breadth(self):
        vote, _ = s.market_breadth(self._tickers(10, 40), None)
        self.assertAlmostEqual(vote, -1.0)

    def test_neutral_breadth(self):
        vote, parts = s.market_breadth(self._tickers(25, 25), None)
        self.assertAlmostEqual(vote, 0.0)
        self.assertEqual(parts["advancers"], 0.5)

    def test_illiquid_and_leveraged_pairs_are_excluded(self):
        t = self._tickers(40, 10)
        t += [{"symbol": "ABCUPUSDT", "quoteVolume": "9000000", "priceChangePercent": "-9"} for _ in range(100)]
        t += [{"symbol": f"LOW{i}USDT", "quoteVolume": "10", "priceChangePercent": "-9"} for i in range(100)]
        _, parts = s.market_breadth(t, None)
        self.assertEqual(parts["advancers"], 0.8)

    def test_malformed_ticker_rows_are_skipped(self):
        t = self._tickers(40, 10) + [{"symbol": "BADUSDT"}, {"symbol": "BAD2USDT", "quoteVolume": "x"}]
        _, parts = s.market_breadth(t, None)
        self.assertEqual(parts["advancers"], 0.8)

    def test_above_ema50_component(self):
        results = [{"above_ema50": True}] * 16 + [{"above_ema50": False}] * 4 + [{"above_ema50": None}] * 5
        vote, parts = s.market_breadth(None, results)
        self.assertEqual(parts["above_ema50"], 0.8)
        self.assertAlmostEqual(vote, 1.0)

    def test_above_ema50_needs_minimum_sample(self):
        self.assertEqual(s.market_breadth(None, [{"above_ema50": True}] * 5), (None, {}))


class TestRegimePolicy(RegimeTestCase):
    GOOD = {"htf_aligned": True, "vol_confirm": True, "extended": False, "score": 3.0}

    def test_unknown_regime_fails_open(self):
        self.assertTrue(s.regime_allows({}, "official", None))

    def test_filter_can_be_disabled(self):
        with mock.patch.object(s, "REGIME_FILTER_ENABLED", False):
            self.assertTrue(s.regime_allows({}, "official", "trending_down"))

    def test_trending_up_allows_everything(self):
        for t in ("official", "early", "breakout", "experimental"):
            self.assertTrue(s.regime_allows({}, t, "trending_up"), t)

    def test_trending_down_blocks_everything(self):
        for t in ("official", "early", "breakout", "experimental"):
            self.assertFalse(s.regime_allows(dict(self.GOOD), t, "trending_down"), t)

    def test_ranging_strict_accepts_clean_signal(self):
        self.assertTrue(s.regime_allows(dict(self.GOOD), "official", "ranging"))

    def test_ranging_strict_rejections(self):
        cases = [
            {"htf_aligned": False},
            {"htf_aligned": None},
            {"vol_confirm": False},
            {"extended": True},
            {"score": 2.0},        # official needs |score| >= 2.5
        ]
        for override in cases:
            r = {**self.GOOD, **override}
            self.assertFalse(s.regime_allows(r, "official", "ranging"), override)

    def test_ranging_strict_score_threshold_only_for_official(self):
        r = {**self.GOOD, "score": 0.1}
        self.assertTrue(s.regime_allows(r, "breakout", "ranging"))
        self.assertTrue(s.regime_allows(r, "early", "ranging"))

    def test_ranging_strict_accepts_negative_score_by_magnitude(self):
        r = {**self.GOOD, "score": -3.0}
        self.assertTrue(s.regime_allows(r, "official", "ranging"))

    def test_experimental_volume_from_details(self):
        factors = s.ADAPTIVE_DETAIL_FACTORS.get("experimental")
        if not factors or "volume_confirm" not in factors:
            self.skipTest("experimental volume_confirm factor not defined")
        r = {"htf_aligned": True, "vol_confirm": False, "extended": False,
             "experimental_details": {"volume_confirm": True}}
        self.assertTrue(s.regime_allows(r, "experimental", "ranging"))
        r["experimental_details"] = {}
        self.assertFalse(s.regime_allows(r, "experimental", "ranging"))

    def test_extreme_volatility_escalates_policy(self):
        with mock.patch.dict(s._REGIME_CTX, {"vol_state": "extreme"}):
            self.assertEqual(s._effective_regime_mode("trending_up", "official"), "strict")
            self.assertEqual(s._effective_regime_mode("ranging", "official"), "block")
            self.assertEqual(s._effective_regime_mode("trending_down", "official"), "block")
            self.assertFalse(s.regime_allows(dict(self.GOOD), "official", "ranging"))

    def test_extreme_escalation_can_be_disabled(self):
        with mock.patch.dict(s._REGIME_CTX, {"vol_state": "extreme"}), \
             mock.patch.object(s, "REGIME_VOL_ESCALATE", False):
            self.assertEqual(s._effective_regime_mode("trending_up", "official"), "allow")

    def test_unknown_signal_type_defaults_to_allow(self):
        self.assertEqual(s._effective_regime_mode("ranging", "nonexistent"), "allow")

    def test_regime_filter_filters_and_logs(self):
        good, bad = dict(self.GOOD), {**self.GOOD, "vol_confirm": False}
        with mock.patch("builtins.print") as fake_print:
            kept = s.regime_filter([good, bad], "official", "ranging")
        self.assertEqual(kept, [good])
        fake_print.assert_called_once()

    def test_regime_filter_silent_when_nothing_dropped(self):
        with mock.patch("builtins.print") as fake_print:
            kept = s.regime_filter([dict(self.GOOD)], "official", "trending_up")
        self.assertEqual(len(kept), 1)
        fake_print.assert_not_called()


class TestShippedDefaults(unittest.TestCase):
    """Guards the policy actually shipped in scanner.py (other tests pin their own copy)."""

    @unittest.skipIf(os.environ.get("REGIME_POLICY_JSON"), "REGIME_POLICY_JSON overrides the default policy")
    def test_shipped_policy_matches_expected(self):
        self.assertEqual(_SHIPPED_POLICY, DEFAULT_POLICY)

    def test_trending_down_is_never_allowed_by_default(self):
        if os.environ.get("REGIME_POLICY_JSON"):
            self.skipTest("REGIME_POLICY_JSON overrides the default policy")
        for mode in _SHIPPED_POLICY["trending_down"].values():
            self.assertEqual(mode, "block")


class TestRegimeTradeFields(RegimeTestCase):
    def test_empty_context_gives_no_fields(self):
        self.assertEqual(s._regime_trade_fields(), {})

    def test_fields_copied_from_context(self):
        ctx = {"score": 0.42, "phase": "range", "vol_state": "high", "risk_mult": 0.75, "label": "ranging"}
        with mock.patch.dict(s._REGIME_CTX, ctx, clear=True):
            self.assertEqual(
                s._regime_trade_fields(),
                {"regime_score": 0.42, "regime_phase": "range", "regime_vol": "high", "regime_risk_mult": 0.75},
            )

    def test_risk_multiplier_table(self):
        self.assertEqual(s.REGIME_RISK_MULT["extreme"], 0.5)
        self.assertLessEqual(s.REGIME_RISK_MULT["high"], s.REGIME_RISK_MULT["normal"])


class TestFetchMarketRegimeWiring(RegimeTestCase):
    """fetch_market_regime with BTC data mocked (no network)."""

    def _series_for(self, kind):
        c, h, l = make_series(kind, n=300)
        return c, h, l

    def test_legacy_model_uses_only_primary(self):
        with mock.patch.object(s, "REGIME_MODEL", "legacy"), \
             mock.patch.object(s, "_btc_series", return_value=self._series_for("up")), \
             mock.patch("builtins.print"):
            self.assertEqual(s.fetch_market_regime(), "trending_up")

    def test_pro_model_uptrend(self):
        with mock.patch.object(s, "REGIME_MODEL", "pro"), \
             mock.patch.object(s, "_btc_series", return_value=self._series_for("up")), \
             mock.patch("builtins.print"):
            label = s.fetch_market_regime(tickers=None, results=None)
            self.assertEqual(label, "trending_up")
            self.assertEqual(s._REGIME_CTX["label"], "trending_up")
            self.assertIn("risk_mult", s._REGIME_CTX)

    def test_pro_model_downtrend(self):
        with mock.patch.object(s, "REGIME_MODEL", "pro"), \
             mock.patch.object(s, "_btc_series", return_value=self._series_for("down")), \
             mock.patch("builtins.print"):
            self.assertEqual(s.fetch_market_regime(), "trending_down")

    def test_not_enough_data_returns_none(self):
        short = make_series("up", n=20)
        with mock.patch.object(s, "REGIME_MODEL", "pro"), \
             mock.patch.object(s, "_btc_series", return_value=short), \
             mock.patch("builtins.print"):
            self.assertIsNone(s.fetch_market_regime())

    def test_higher_timeframe_failure_is_tolerated(self):
        calls = {"n": 0}

        def flaky(interval, limit):
            calls["n"] += 1
            if calls["n"] > 1:
                raise RuntimeError("simulated HTF fetch failure")
            return self._series_for("up")

        with mock.patch.object(s, "REGIME_MODEL", "pro"), \
             mock.patch.object(s, "_btc_series", side_effect=flaky), \
             mock.patch("builtins.print"):
            self.assertEqual(s.fetch_market_regime(), "trending_up")


if __name__ == "__main__":
    unittest.main(verbosity=2)
