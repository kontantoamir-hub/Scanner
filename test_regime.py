"""
Deterministic unit tests for the market-regime logic in scanner.py.

- No network: Binance / Telegram / Gist calls are blocked (any attempt fails the test).
- No real trades or state: only pure functions and fully mocked wiring are exercised
  with synthetic fixtures (analyze_symbol / protect_positions_on_regime_flip run with
  every fetch and Telegram sender mocked).
- Thresholds are pinned with mock.patch so env vars (REGIME_*) can't change the results.

Import safety: importing scanner reads configuration (and secret *names*) from the
environment and imports paper_trading, but performs no network or file I/O. To keep
the shipped defaults deterministic -- and to keep real secrets out of this process's
scanner globals -- every scanner/paper configuration variable is removed from the
environment for the duration of the import only, then restored unchanged. The tests
below therefore always exercise the defaults exactly as shipped, whatever the
caller's shell or CI environment contains. (If another test module imported scanner
first, its already-captured configuration wins; tests.yml runs this module first.)

HTF semantics pinned here (scanner.py, corrected core): ``htf_aligned`` is strict
long-only alignment -- True only when the higher timeframe is bullish
(``htf_bullish``). A bearish HTF that agrees with a local downtrend sets
``htf_bearish=True`` and ``htf_aligned=False``; a neutral HTF sets both False;
a failed/unmapped/insufficient HTF check leaves all three None and records the
reason in ``htf_error``. The official score adjustment still rewards agreement
with the *local* trend, independently of ``htf_aligned``.

Run:  python test_regime.py          (or)   python -m unittest test_regime -v
"""
import copy
import math
import os
import socket
import sys
import unittest
from unittest import mock

# Configuration prefixes scanner.py / paper_trading.py read at import time.
# Scrubbed only while importing scanner (restored right after), so neither a
# stray REGIME_* override nor a real TELEGRAM_/GIST_/PAPER_ secret in the
# caller's environment can leak into -- or change -- these tests.
_ENV_PREFIXES = (
    "REGIME_", "MARKET_REGIME_", "SCAN_", "OFFICIAL_", "ADAPTIVE_",
    "TELEGRAM_", "GIST_", "PAPER_", "TM_",
)
_SCANNER_PREIMPORTED = "scanner" in sys.modules
_POLICY_ENV_PRESENT = "REGIME_POLICY_JSON" in os.environ
_saved_env = {k: v for k, v in os.environ.items() if k.startswith(_ENV_PREFIXES)}
_name = None
for _name in _saved_env:
    del os.environ[_name]
try:
    import scanner as s
finally:
    os.environ.update(_saved_env)
    del _saved_env, _name


# Policy exactly as shipped in scanner.py at import time (before any test patching).
_SHIPPED_POLICY = copy.deepcopy(s.REGIME_POLICY)
_SHIPPED = {
    "REGIME_MODEL": s.REGIME_MODEL,
    "REGIME_FILTER_ENABLED": s.REGIME_FILTER_ENABLED,
    "OFFICIAL_USE_REGIME": s.OFFICIAL_USE_REGIME,
    "INTERVAL": s.INTERVAL,
    "HTF_MAP": dict(s.HTF_MAP),
    "REGIME_RISK_MULT": dict(s.REGIME_RISK_MULT),
}


def _no_network(*args, **kwargs):
    raise AssertionError("network access attempted inside a unit test")


def setUpModule():
    global _patches
    # Block every requests entry point (not just get/post/patch), the shared
    # retry helper, and raw sockets, so no code path -- Binance, Telegram,
    # Gist, derivatives -- can reach the network from these tests.
    _patches = [
        mock.patch.object(s.requests, name, _no_network)
        for name in ("get", "post", "patch", "put", "delete", "head",
                     "options", "request")
    ] + [
        mock.patch.object(s.requests.Session, "request", _no_network),
        mock.patch.object(s, "_request_with_retry", _no_network),
        mock.patch.object(socket, "create_connection", _no_network),
        mock.patch.object(socket.socket, "connect", _no_network),
    ]
    started = []
    try:
        for p in _patches:
            p.start()
            started.append(p)
    except Exception:
        for p in reversed(started):
            p.stop()
        raise


def tearDownModule():
    for p in reversed(_patches):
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
    # Wiring / HTF / flip-protection configuration the tests below rely on.
    # Pinned for the same reason as the thresholds: a caller's SCAN_INTERVAL,
    # REGIME_MODEL or REGIME_PROTECT_* must not change what is being tested.
    "REGIME_MODEL": "pro",
    "INTERVAL": "1h",
    "SCAN_LIMIT": 400,
    "REGIME_FETCH_LIMIT": 1000,
    "ADX_THRESHOLD": 20,
    "HTF_MAP": {"15m": "1h", "1h": "4h", "4h": "1d", "1d": "1w"},
    "LIQUIDITY_FLOOR": 1_000_000,
    "REGIME_RISK_MULT": {"low": 1.0, "normal": 1.0, "high": 0.75, "extreme": 0.5},
    "REGIME_PROTECT_ENABLED": True,
    "REGIME_PROTECT_ON": {"trending_down"},
    "REGIME_PROTECT_MIN_PROFIT_PCT": 0.4,
    "REGIME_PROTECT_CLOSE_LOSS_R": 0.5,
    "TRADING_FEE_PCT": 0.2,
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

    def test_exact_minimum_length_is_accepted(self):
        # min_len = EMA50 + slope lookback + 1 = 61 with the pinned config.
        c, h, l = make_series("up", n=60)
        self.assertIsNone(s.compute_market_regime(c, h, l))
        c, h, l = make_series("up", n=61)
        self.assertEqual(s.compute_market_regime(c, h, l), "trending_up")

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

    def test_htf_veto_is_symmetric_for_trending_down(self):
        votes = {"primary": -1, "htf": 1, "htf2": -1, "structure": -1, "breadth": -1}
        score, label, note = s.combine_regime_votes(votes)
        self.assertLessEqual(score, s.REGIME_DOWN_SCORE)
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

    def test_no_derisk_when_htf_bullish(self):
        votes = {"primary": -1, "htf": 1, "structure": 0, "breadth": 0}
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

    def test_constant_volatility_ties_at_the_top_percentile(self):
        # Documented scanner behaviour (not a wish): the percentile counts
        # samples <= current, so a perfectly constant ATR ties with the whole
        # history at pct=100 and classifies as "extreme". Pinned exactly so a
        # future change to the tie handling is a deliberate, visible decision.
        out = s.volatility_regime(*self._ohlc([2.0] * 200))
        self.assertEqual(out["state"], "extreme")
        self.assertEqual(out["pct"], 100.0)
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
        # The corrected scanner defines this factor; assert it outright
        # instead of skipping (a skip would silently lose this coverage).
        self.assertIn("volume_confirm", s.ADAPTIVE_DETAIL_FACTORS["experimental"])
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

    # The import-time env scrub (see module docstring) guarantees these are
    # the shipped defaults even if the caller's environment sets REGIME_*;
    # the only exception is scanner having been imported by another module
    # first with a policy override already applied.
    _policy_overridden = _SCANNER_PREIMPORTED and _POLICY_ENV_PRESENT

    @unittest.skipIf(_policy_overridden,
                     "scanner was pre-imported with REGIME_POLICY_JSON applied")
    def test_shipped_policy_matches_expected(self):
        self.assertEqual(_SHIPPED_POLICY, DEFAULT_POLICY)

    @unittest.skipIf(_policy_overridden,
                     "scanner was pre-imported with REGIME_POLICY_JSON applied")
    def test_trending_down_is_never_allowed_by_default(self):
        for mode in _SHIPPED_POLICY["trending_down"].values():
            self.assertEqual(mode, "block")

    @unittest.skipIf(_SCANNER_PREIMPORTED,
                     "scanner was pre-imported; shipped defaults not observable")
    def test_shipped_regime_defaults(self):
        self.assertEqual(_SHIPPED["REGIME_MODEL"], "pro")
        self.assertTrue(_SHIPPED["REGIME_FILTER_ENABLED"])
        self.assertTrue(_SHIPPED["OFFICIAL_USE_REGIME"])
        self.assertEqual(_SHIPPED["INTERVAL"], "1h")
        self.assertEqual(_SHIPPED["HTF_MAP"],
                         {"15m": "1h", "1h": "4h", "4h": "1d", "1d": "1w"})
        self.assertEqual(_SHIPPED["REGIME_RISK_MULT"]["extreme"], 0.5)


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
        self.assertEqual(s.REGIME_RISK_MULT,
                         {"low": 1.0, "normal": 1.0, "high": 0.75, "extreme": 0.5})


class TestFetchMarketRegimeWiring(RegimeTestCase):
    """fetch_market_regime with BTC data mocked (no network)."""

    def _series_for(self, kind):
        c, h, l = make_series(kind, n=300)
        return c, h, l

    def test_legacy_model_uses_only_primary(self):
        with mock.patch.object(s, "REGIME_MODEL", "legacy"), \
             mock.patch.object(s, "_btc_series",
                               return_value=self._series_for("up")) as btc, \
             mock.patch("builtins.print"):
            self.assertEqual(s.fetch_market_regime(), "trending_up")
        btc.assert_called_once_with("1h", 400)  # INTERVAL, SCAN_LIMIT only
        self.assertEqual(s._REGIME_CTX, {})     # legacy fills no pro context

    def test_pro_model_uptrend(self):
        with mock.patch.object(s, "REGIME_MODEL", "pro"), \
             mock.patch.object(s, "_btc_series",
                               return_value=self._series_for("up")) as btc, \
             mock.patch("builtins.print"):
            label = s.fetch_market_regime(tickers=None, results=None)
            self.assertEqual(label, "trending_up")
            self.assertEqual(s._REGIME_CTX["label"], "trending_up")
            self.assertIn("risk_mult", s._REGIME_CTX)
        # Primary on the scanner interval with the deep fetch, then the two
        # higher timeframes (1h -> 4h -> 1d) at SCAN_LIMIT.
        self.assertEqual(btc.call_args_list,
                         [mock.call("1h", 1000), mock.call("4h", 400),
                          mock.call("1d", 400)])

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


class TestNetworkGuard(RegimeTestCase):
    """The module fixture really blocks the network (not just by convention)."""

    def test_requests_and_retry_helper_are_blocked(self):
        with self.assertRaises(AssertionError):
            s.requests.get("https://example.invalid")
        with self.assertRaises(AssertionError):
            s.requests.request("GET", "https://example.invalid")
        with self.assertRaises(AssertionError):
            s._request_with_retry("https://example.invalid")

    def test_raw_sockets_are_blocked(self):
        with self.assertRaises(AssertionError):
            socket.create_connection(("example.invalid", 443), timeout=1)


def _klines(kind, n=100):
    """Synthetic Binance-style kline rows for a make_series() shape."""
    closes, highs, lows = make_series(kind, n=n)
    return [[i * 3_600_000, str(c), str(h), str(l), str(c), "1000",
             (i + 1) * 3_600_000 - 1] for i, (c, h, l) in enumerate(zip(closes, highs, lows))]


class TestHigherTimeframeAlignment(RegimeTestCase):
    """analyze_symbol HTF fields: strict long-only htf_aligned (corrected core).

    Every fetch/indicator is mocked; the HTF computation itself (EMA20/50,
    EMA50 slope, price vs EMA50, ADX > ADX_THRESHOLD) runs for real on
    synthetic HTF klines.
    """

    def _analyze(self, trend_up=True, score=2.0, htf_kind="up", interval="1h",
                 htf_klines=None, htf_error=None):
        n = 100
        ind = {
            "closes": [100.0] * n, "highs": [100.6] * n, "lows": [99.4] * n,
            "vols": [1000.0] * n, "obv": [0.0] * n,
            "bb_upper": [101.0] * n, "bb_lower": [99.0] * n,
            "macd": [0.1] * n, "signal": [0.0] * n, "ema50": [99.0] * n,
            "rsi": [50.0] * n,
        }
        r = {"score": score, "trend_up": trend_up, "macd_bull": trend_up,
             "divergence": False, "resistance": None, "vol_confirm": True,
             "ranging": False, "di_confirm": True, "near_resistance": False,
             "obv_confirm": True, "extended": False, "rsi_state": 0,
             "momentum_agree": True,
             "bb_state": 0}
        exp = {"triggered": False, "score": 0, "details": {}, "context": {},
               "vp_levels": []}
        fetch_htf = mock.Mock(
            side_effect=htf_error) if htf_error else mock.Mock(
            return_value=htf_klines if htf_klines is not None else _klines(htf_kind))
        with mock.patch.object(s, "fetch_klines", return_value=_klines("flat")), \
             mock.patch.object(s, "drop_unclosed_candle", side_effect=lambda k: k), \
             mock.patch.object(s, "compute_indicators", return_value=ind), \
             mock.patch.object(s, "score_at", return_value=dict(r)), \
             mock.patch.object(s, "atr_percent", return_value=1.0), \
             mock.patch.object(s, "volatility_squeeze", return_value=False), \
             mock.patch.object(s, "silent_accumulation", return_value=False), \
             mock.patch.object(s, "momentum_strength", return_value=False), \
             mock.patch.object(s, "breakout_detect", return_value=False), \
             mock.patch.object(s, "experimental_confluence", return_value=exp), \
             mock.patch.object(s, "resistance_levels", return_value=[]), \
             mock.patch.object(s, "fetch_klines_cached", fetch_htf), \
             mock.patch("builtins.print") as fake_print:
            result = s.analyze_symbol(
                {"symbol": "TESTUSDT", "priceChangePercent": "1.0"}, interval)
        self.assertIsNotNone(
            result, f"analyze_symbol returned None; printed: {fake_print.call_args_list}")
        return result, fetch_htf

    def test_bullish_htf_aligns_long(self):
        r, fetch_htf = self._analyze(trend_up=True, htf_kind="up")
        fetch_htf.assert_called_once_with("TESTUSDT", "4h", 100)  # 1h -> 4h
        self.assertTrue(r["htf_checked"])
        self.assertIs(r["htf_bullish"], True)
        self.assertIs(r["htf_bearish"], False)
        self.assertIs(r["htf_aligned"], True)
        self.assertIsNone(r["htf_error"])
        self.assertEqual(r["score"], 2.5)  # local-trend agreement bonus

    def test_bearish_htf_never_aligns_even_with_local_downtrend(self):
        # The corrected semantics: agreement with a local *down*trend is
        # recorded in htf_bearish, but htf_aligned (long-only) stays False.
        r, _ = self._analyze(trend_up=False, score=0.0, htf_kind="down")
        self.assertTrue(r["htf_checked"])
        self.assertIs(r["htf_bullish"], False)
        self.assertIs(r["htf_bearish"], True)
        self.assertIs(r["htf_aligned"], False)
        self.assertIsNone(r["htf_error"])
        # Score adjustment still rewards local-trend agreement (-0.5 here:
        # it deepens a downtrend score, it does not create a long signal).
        self.assertEqual(r["score"], -0.5)

    def test_bullish_htf_aligns_despite_local_downtrend(self):
        r, _ = self._analyze(trend_up=False, score=0.0, htf_kind="up")
        self.assertIs(r["htf_aligned"], True)
        self.assertIs(r["htf_bearish"], False)
        self.assertEqual(r["score"], 0.5)  # local disagreement penalty, sign-flipped

    def test_bearish_htf_against_local_uptrend(self):
        r, _ = self._analyze(trend_up=True, htf_kind="down")
        self.assertIs(r["htf_aligned"], False)
        self.assertIs(r["htf_bearish"], True)
        self.assertEqual(r["score"], 1.5)

    def test_neutral_htf_is_checked_but_not_aligned(self):
        r, _ = self._analyze(trend_up=True, htf_kind="flat")
        self.assertTrue(r["htf_checked"])
        self.assertIs(r["htf_bullish"], False)
        self.assertIs(r["htf_bearish"], False)
        self.assertIs(r["htf_aligned"], False)
        self.assertIsNone(r["htf_error"])

    def test_bullish_and_bearish_are_never_both_true(self):
        for kind in ("up", "down", "flat"):
            r, _ = self._analyze(htf_kind=kind)
            self.assertFalse(r["htf_bullish"] and r["htf_bearish"], kind)
            self.assertIs(r["htf_aligned"], r["htf_bullish"], kind)

    def test_insufficient_htf_candles_fail_closed(self):
        r, _ = self._analyze(htf_klines=_klines("up", n=55))
        self.assertFalse(r["htf_checked"])
        self.assertIsNone(r["htf_aligned"])
        self.assertIsNone(r["htf_bullish"])
        self.assertIsNone(r["htf_bearish"])
        self.assertEqual(r["htf_error"], "insufficient_htf_candles")
        self.assertEqual(r["score"], 1.5)  # explicit penalty, not silent pass

    def test_non_finite_htf_candles_fail_closed(self):
        bad = _klines("up")
        bad[-1][4] = "nan"
        r, _ = self._analyze(htf_klines=bad)
        self.assertFalse(r["htf_checked"])
        self.assertIsNone(r["htf_aligned"])
        self.assertEqual(r["htf_error"], "insufficient_htf_candles")

    def test_htf_fetch_failure_fails_closed(self):
        r, _ = self._analyze(htf_error=RuntimeError("simulated fetch failure"))
        self.assertFalse(r["htf_checked"])
        self.assertIsNone(r["htf_aligned"])
        self.assertEqual(r["htf_error"], "RuntimeError")
        self.assertEqual(r["score"], 1.5)

    def test_unmapped_interval_fails_closed_without_fetching(self):
        r, fetch_htf = self._analyze(interval="2h")
        fetch_htf.assert_not_called()
        self.assertFalse(r["htf_checked"])
        self.assertIsNone(r["htf_aligned"])
        self.assertEqual(r["htf_error"], "no_htf_mapping")
        self.assertEqual(r["score"], 1.5)

    def test_no_potential_long_skips_htf_fetch(self):
        # No candidate at all: HTF is not fetched (no wasted request) and the
        # fields stay unchecked/None, which main()'s eligibility rejects.
        r, fetch_htf = self._analyze(trend_up=False, score=-2.0)
        fetch_htf.assert_not_called()
        self.assertFalse(r["htf_checked"])
        self.assertIsNone(r["htf_aligned"])
        self.assertIsNone(r["htf_error"])
        self.assertEqual(r["score"], -2.0)

    def test_strict_regime_uses_long_only_alignment(self):
        bearish, _ = self._analyze(trend_up=False, score=3.0, htf_kind="down")
        bullish, _ = self._analyze(trend_up=True, score=3.0, htf_kind="up")
        for result, expected in ((bearish, False), (bullish, True)):
            candidate = {**result, "vol_confirm": True, "extended": False,
                         "score": 3.0}
            self.assertIs(s.regime_allows(candidate, "official", "ranging"),
                          expected)


class TestRegimeFlipProtection(RegimeTestCase):
    """protect_positions_on_regime_flip with Telegram senders mocked."""

    def _pos(self, **over):
        pos = {"symbol": "TESTUSDT", "entry": 100.0, "sl": 90.0,
               "initial_risk": 10.0, "type": "official",
               "opened_at": "2026-12-15 00:00:00",
               "alert_message_id": 7, "alert_text": "entry alert"}
        pos.update(over)
        return pos

    def _protect(self, positions, regime, prices):
        with mock.patch.object(s, "send_telegram") as send, \
             mock.patch.object(s, "edit_telegram_strike") as edit, \
             mock.patch("builtins.print"):
            still, closed = s.protect_positions_on_regime_flip(
                positions, regime, prices)
        return still, closed, send, edit

    def test_winning_position_moves_sl_to_net_breakeven_once(self):
        pos = self._pos()
        still, closed, send, _ = self._protect([pos], "trending_down",
                                               {"TESTUSDT": 101.0})
        self.assertEqual((still, closed), ([pos], []))
        self.assertAlmostEqual(pos["sl"], 100.2)  # entry + TRADING_FEE_PCT
        self.assertEqual(pos["sl_before_regime_protect"], 90.0)
        self.assertTrue(pos["regime_protected"] and pos["be_done"])
        self.assertEqual(pos["regime_protected_regime"], "trending_down")
        send.assert_called_once()

    def test_losing_position_closes_at_half_r(self):
        pos = self._pos()
        still, closed, send, edit = self._protect([pos], "trending_down",
                                                  {"TESTUSDT": 94.0})
        self.assertEqual((still, closed), ([], [pos]))
        self.assertEqual(pos["closed_reason"], "REGIME_EXIT")
        self.assertEqual(pos["exit_price"], 94.0)
        send.assert_called_once()
        edit.assert_called_once()

    def test_small_loss_is_left_alone(self):
        pos = self._pos()
        still, closed, send, edit = self._protect([pos], "trending_down",
                                                  {"TESTUSDT": 98.0})
        self.assertEqual((still, closed), ([pos], []))
        self.assertEqual(pos["sl"], 90.0)
        self.assertNotIn("regime_protected", pos)
        send.assert_not_called()
        edit.assert_not_called()

    def test_no_action_outside_protect_regimes_or_when_disabled(self):
        for regime in (None, "ranging", "trending_up"):
            pos = self._pos()
            still, closed, send, _ = self._protect([pos], regime,
                                                   {"TESTUSDT": 94.0})
            self.assertEqual((still, closed), ([pos], []), regime)
            send.assert_not_called()
        pos = self._pos()
        with mock.patch.object(s, "REGIME_PROTECT_ENABLED", False):
            still, closed, send, _ = self._protect([pos], "trending_down",
                                                   {"TESTUSDT": 94.0})
        self.assertEqual((still, closed), ([pos], []))
        send.assert_not_called()

    def test_already_protected_or_breakeven_positions_untouched(self):
        for over in ({"regime_protected": True}, {"be_done": True}):
            pos = self._pos(**over)
            still, closed, send, _ = self._protect([pos], "trending_down",
                                                   {"TESTUSDT": 94.0})
            self.assertEqual((still, closed), ([pos], []), over)
            send.assert_not_called()

    def test_missing_price_is_left_alone(self):
        pos = self._pos()
        still, closed, send, _ = self._protect([pos], "trending_down", {})
        self.assertEqual((still, closed), ([pos], []))
        send.assert_not_called()

    def test_winner_with_sl_already_above_breakeven_not_marked(self):
        pos = self._pos(sl=100.5)
        still, closed, send, _ = self._protect([pos], "trending_down",
                                               {"TESTUSDT": 101.0})
        self.assertEqual((still, closed), ([pos], []))
        self.assertEqual(pos["sl"], 100.5)
        self.assertNotIn("regime_protected", pos)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
