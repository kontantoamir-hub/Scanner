#!/usr/bin/env python3
# اختبار تسجيل مكوّنات الدرجة في سجل الأعلام — محاكاة، لا شبكة.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flag_log  # noqa: E402

CTX = {
    "market_regime": "ranging", "prev_alerted": set(), "open_positions": [],
    "strong_symbols": set(),
    "adaptive_pass": lambda r, t: True,
    "regime_allows": lambda r, t, m: True,
    "meets_min_profit": lambda e, tps: bool(e and tps),
    "engine_key": lambda s, t: f"v1:{s}" + ("" if t == "official" else f":{t}"),
    "official_use_adaptive": False, "official_use_regime": True,
}
EMPTY = {t: [] for t in flag_log.TYPES}

r = {"symbol": "AAAUSDT", "score": 2.0, "early_gate_score": 0.5, "atr_pct": 1.2,
     "entry": 100.0, "tps": [103.0], "rr": 1.5,
     "rsi": 58.25, "rsi_state": 0, "macd_bull": True, "macd_hist": 0.0012,
     "ema_diff_pct": 0.4, "bb_state": 0, "bb_pos": 0.72, "vol_confirm": True,
     "vol_ratio": 1.8, "trend_up": True, "momentum_agree": True, "adx": 24.5,
     "plus_di": 28.0, "minus_di": 12.0, "di_confirm": True, "ranging": False,
     "obv_confirm": True, "divergence": False, "near_resistance": False,
     "extended": False, "persistent": True, "squeeze": False,
     "squeeze_trend_filtered": False, "accumulation": True, "momentum": True,
     "mfi": 61.0, "htf_aligned": True, "breakout_score": 2,
     "experimental_score": 5, "early_confidence": 3,
     "breakout_details": {"macd_bull": True, "junk": "x"},
     "experimental_details": {"vp_strong": True},
     "htf_checked": True, "htf_bearish": False,
     "early_entry": None, "early_tps": [], "breakout": False,
     "experimental": False}

recs = [x for x in flag_log.build_records(
    [r], dict(EMPTY, official=[r]), dict(EMPTY, official=[r]), CTX)
    if x["type"] == "official"]
assert len(recs) == 1 and recs[0]["accepted"] is True
ind = recs[0]["indicators"]
for key in ("rsi", "macd_hist", "bb_pos", "vol_ratio", "adx", "plus_di",
            "minus_di", "mfi", "ema_diff_pct"):
    assert ind[key] == r[key], (key, ind.get(key))
assert ind["macd_bull"] is True and ind["obv_confirm"] is True
assert ind["breakout_details"] == {"macd_bull": True}  # النص يُنقّى
assert ind["experimental_details"] == {"vp_strong": True}

# نتيجة قديمة الشكل بلا أي مكوّنات: لا كسر، وحقل فارغ
old = {"symbol": "BBBUSDT", "score": 2.0, "atr_pct": 1.0, "entry": 10.0,
       "tps": [11.0], "rr": 1.5, "htf_checked": True, "htf_bearish": False}
recs = flag_log.build_records([old], EMPTY, dict(EMPTY, official=[old]), CTX)
assert recs[0]["indicators"] == {}

print("indicator logging: all passed")
