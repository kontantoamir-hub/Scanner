"""
pnl.py — حساب صافي ربح الصفقة % بطريقة موحّدة لكل التقارير.
يدمج الإغلاق الجزئي (partial_exit_price / partial_ratio) إن وُجد،
والصفقات القديمة بلا حقول الجزئي تُحسب كما كانت (دخول/خروج − العمولة).
ضعه في جذر المستودع بجانب scanner.py.
"""
import os

FEE_PCT = float(os.environ.get("TRADING_FEE_PCT", "0.2"))


def _f(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def net_pnl_pct(t, fee_pct=None):
    """صافي ربح الصفقة % بعد العمولة مع دمج الجزئي. يرجع None لو لا يمكن الحساب."""
    fee = FEE_PCT if fee_pct is None else fee_pct
    entry, exit_p = _f(t.get("entry")), _f(t.get("exit_price"))
    if not entry or not exit_p or entry <= 0 or exit_p <= 0:
        return None
    gross = (exit_p / entry - 1) * 100
    pe = _f(t.get("partial_exit_price"))
    if t.get("partial_done") and pe and pe > 0:
        ratio = _f(t.get("partial_ratio"))
        ratio = 0.5 if ratio is None else min(max(ratio, 0.0), 1.0)
        gross = ratio * ((pe / entry - 1) * 100) + (1 - ratio) * gross
    return gross - fee
