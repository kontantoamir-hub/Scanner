#!/usr/bin/env python3
# اختبارات تجميد الرسمية/المبكرة الأصليتين والقياس الظلي لرسمية-2/مبكرة-2
# (قرار Hiho في 28 ديسمبر 2026) — محاكاة محلية، بلا شبكة وبلا مسح حي.
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flag_log  # noqa: E402
import scanner  # noqa: E402

CTX = {
    "market_regime": "trending_up", "prev_alerted": set(), "open_positions": [],
    "strong_symbols": set(), "frozen_types": scanner.FROZEN_TYPES,
    "adaptive_pass": lambda r, t: True,
    "regime_allows": lambda r, t, m: True,
    "meets_min_profit": lambda e, tps: bool(e and tps),
    "engine_key": lambda s, t: f"v1:{s}" + ("" if t == "official" else f":{t}"),
    "official_use_adaptive": False, "official_use_regime": True,
}
EMPTY = {t: [] for t in flag_log.TYPES}


def result(**kw):
    r = {"symbol": "AAAUSDT", "score": 2.0, "early_gate_score": 0.5,
         "atr_pct": 1.2, "entry": 100.0, "sl": 97.0, "tps": [104.5], "rr": 1.5,
         "early_entry": 100.0, "early_sl": 96.0, "early_tps": [106.0],
         "early_rr": 1.5, "early_confidence": "مؤكدة",
         "breakout_entry": 100.0, "breakout_sl": 97.0, "breakout_tps": [104.5],
         "breakout_rr": 1.5, "breakout_score": 2, "breakout_details": {},
         "experimental_entry": 100.0, "experimental_sl": 97.0,
         "experimental_tps": [104.5], "experimental_rr": 1.5,
         "experimental_score": 5, "experimental_details": {},
         "experimental_context": {},
         "trend_up": True, "vol_confirm": True, "vol_ratio": 1.8,
         "persistent": True, "ranging": False, "near_resistance": False,
         "divergence": False, "extended": False, "squeeze": False,
         "squeeze_trend_filtered": False, "accumulation": True,
         "momentum": True, "htf_checked": True, "htf_bearish": False,
         "htf_aligned": True, "rsi": 58.0, "adx": 24.0,
         "breakout": True, "experimental": True}
    r.update(kw)
    return r


class GateBoundaries(unittest.TestCase):
    def test_official_v2_atr_cap_boundary(self):
        self.assertTrue(scanner.shadow_official_pass(result(atr_pct=2.999)))
        self.assertFalse(scanner.shadow_official_pass(result(atr_pct=3.0)))
        self.assertFalse(scanner.shadow_official_pass(result(atr_pct=3.5)))
        self.assertFalse(scanner.shadow_official_pass(result(atr_pct=None)))

    def test_early_v2_volume_boundary(self):
        self.assertTrue(scanner.shadow_early_pass(result(vol_ratio=1.0001)))
        self.assertFalse(scanner.shadow_early_pass(result(vol_ratio=1.0)))
        self.assertFalse(scanner.shadow_early_pass(result(vol_ratio=0.9)))
        self.assertFalse(scanner.shadow_early_pass(result(vol_ratio=None)))

    def test_shadow_eligible_derives_from_originals_only(self):
        strong = [result(symbol="A", atr_pct=1.0), result(symbol="B", atr_pct=4.0)]
        early = [result(symbol="C", vol_ratio=2.0), result(symbol="D", vol_ratio=0.5)]
        off2, early2 = scanner.shadow_eligible(strong, early)
        self.assertEqual([r["symbol"] for r in off2], ["A"])
        self.assertEqual([r["symbol"] for r in early2], ["C"])


class FrozenFlagLog(unittest.TestCase):
    def test_frozen_originals_logged_not_accepted(self):
        r = result()
        eligible = dict(EMPTY, official=[r], early=[r])
        recs = flag_log.build_records([r], eligible, dict(EMPTY), CTX)
        by_type = {x["type"]: x for x in recs}
        for t in ("official", "early"):
            self.assertFalse(by_type[t]["accepted"], t)
            self.assertEqual(by_type[t]["reasons"], ["frozen"], t)
            self.assertIn("vol_ratio", by_type[t]["indicators"], t)

    def test_shadow_accepted_and_gate_reasons(self):
        ok = result(symbol="OKUSDT")
        bad_atr = result(symbol="BADUSDT", atr_pct=3.0)
        bad_vol = result(symbol="LOWUSDT", vol_ratio=1.0)
        eligible = dict(EMPTY, official_v2=[ok], early_v2=[ok])
        fresh = dict(EMPTY, official_v2=[ok], early_v2=[ok])
        recs = flag_log.build_records([ok, bad_atr, bad_vol], eligible, fresh, CTX)
        accepted = {(x["symbol"], x["type"]) for x in recs if x["accepted"]}
        self.assertEqual(accepted, {("OKUSDT", "official_v2"),
                                    ("OKUSDT", "early_v2")})
        reasons = {(x["symbol"], x["type"]): x["reasons"] for x in recs}
        self.assertIn("atr_cap_3", reasons[("BADUSDT", "official_v2")])
        self.assertIn("vol_ratio_low", reasons[("LOWUSDT", "early_v2")])


class ShadowPositions(unittest.TestCase):
    def test_open_shadow_types_and_no_alert_fields(self):
        positions = []
        scanner.open_new_positions(positions, [result()], shadow=True)
        scanner.open_new_early_positions(positions, [result()], shadow=True)
        self.assertEqual([p["type"] for p in positions],
                         ["official_v2", "early_v2"])
        for p in positions:
            self.assertTrue(p["shadow"])
            self.assertIsNone(p["alert_message_id"])
            self.assertIsNone(p["alert_text"])

    def test_breakout_experimental_unchanged(self):
        positions = []
        scanner.open_new_breakout_positions(positions, [result()])
        scanner.open_new_experimental_positions(positions, [result()])
        self.assertEqual([p["type"] for p in positions],
                         ["breakout", "experimental"])
        self.assertFalse(any(p.get("shadow") for p in positions))

    def test_shadow_close_sends_no_telegram(self):
        positions = []
        scanner.open_new_positions(positions, [result()], shadow=True)
        with mock.patch.object(scanner, "send_telegram") as send, \
                mock.patch.object(scanner, "edit_telegram_strike") as edit:
            still, closed = scanner.check_open_positions(
                positions, {"AAAUSDT": 90.0}, {})
        self.assertEqual(still, [])
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["type"], "official_v2")
        send.assert_not_called()
        edit.assert_called()  # بلا معرف رسالة: لا إرسال فعلي داخلها

    def test_save_shadow_separate_files(self):
        shadow = []
        scanner.open_new_positions(shadow, [result()], shadow=True)
        closed_shadow = [dict(shadow[0], closed_reason="SL", exit_price=97.0,
                              closed_at="2026-12-28 20:00:00")]
        captured = {}

        def fake_patch(files, gist_id=None):
            captured.update(files)
            return True

        with mock.patch.object(scanner, "_gist_patch_files", fake_patch):
            scanner.save_all_state(set(), None, [], [], {},
                                   shadow_positions=[],
                                   shadow_closed_delta=closed_shadow)
        self.assertIn(scanner.SHADOW_CLOSED_GIST_FILE, captured)
        saved_closed = json.loads(captured[scanner.SHADOW_CLOSED_GIST_FILE])
        self.assertEqual(saved_closed[0]["type"], "official_v2")
        # لا اختلاط: لا ملف مغلقات أصلية ولا صفقات مفتوحة أصلية بالظلية
        self.assertNotIn(scanner.CLOSED_GIST_FILE, captured)
        self.assertNotIn(scanner.POSITIONS_GIST_FILE, captured)


if __name__ == "__main__":
    unittest.main()
