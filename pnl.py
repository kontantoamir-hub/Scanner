"""
pnl.py — حساب صافي ربح الصفقة % بطريقة موحّدة لكل التقارير.
يدمج الإغلاق الجزئي (partial_exit_price / partial_ratio) إن وُجد،
والصفقات القديمة بلا حقول الجزئي تُحسب كما كانت (دخول/خروج − العمولة).
ضعه في جذر المستودع بجانب scanner.py.

الواجهة العامة (ثابتة، تستوردها تقارير أخرى):
    FEE_PCT                     عمولة افتراضية % من TRADING_FEE_PCT (افتراضي 0.2)
    net_pnl_pct(t, fee_pct=None) -> float | None

قواعد الصرامة (الأحوط: لا رقم مُختلَق أبدًا):
- أي قيمة غير منتهية (NaN/Infinity) أو غير رقمية أو بولية في الدخول/الخروج
  أو العمولة تعني «لا يمكن الحساب» وترجع None، لا نتيجة مشوّهة.
- TRADING_FEE_PCT فاسدة أو خارج [0, 100) لا تُسقط الاستيراد ولا تُستخدم:
  تعود إلى الافتراضي 0.2 (نفس افتراضي scanner.py المصحح).
- partial_done=True بلا partial_exit_price صالح، أو بنسبة partial_ratio
  موجودة لكن خارج (0, 1) حصرًا: None. سابقًا كان الجزئي يُتجاهل بصمت أو
  تُقصّ النسبة إلى [0, 1] فيخرج رقم يبدو دقيقًا وهو ليس كذلك.
  غياب partial_ratio وحده يبقى على الافتراضي 0.5 (TM_PARTIAL_RATIO في القلب).
- partial_done بقيمة غامضة ليست True/False/None (مثل "false" نصًا، وكانت
  تُقرأ «نعم» بالصدفة): None بدل تخمين معناها.
"""
import math
import os

__all__ = ["FEE_PCT", "net_pnl_pct"]

_DEFAULT_FEE_PCT = 0.2
_DEFAULT_PARTIAL_RATIO = 0.5


def _f(v):
    """float منتهٍ من قيمة رقمية/نصية رقمية، وإلا None. البولي مرفوض صراحة."""
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _env_fee_pct():
    fee = _f(os.environ.get("TRADING_FEE_PCT", str(_DEFAULT_FEE_PCT)))
    if fee is None or not (0 <= fee < 100):
        return _DEFAULT_FEE_PCT
    return fee


FEE_PCT = _env_fee_pct()


def net_pnl_pct(t, fee_pct=None):
    """صافي ربح الصفقة % بعد العمولة مع دمج الجزئي مرجّحًا بنسبته.
    يرجع None لو لا يمكن الحساب بثقة (انظر قواعد الصرامة أعلى الملف)."""
    if not isinstance(t, dict):
        return None
    fee = FEE_PCT if fee_pct is None else _f(fee_pct)
    if fee is None or not (0 <= fee < 100):
        return None
    entry, exit_p = _f(t.get("entry")), _f(t.get("exit_price"))
    if entry is None or exit_p is None or entry <= 0 or exit_p <= 0:
        return None
    gross = (exit_p / entry - 1) * 100

    partial_done = t.get("partial_done")
    if partial_done is True:
        pe = _f(t.get("partial_exit_price"))
        if pe is None or pe <= 0:
            return None
        raw_ratio = t.get("partial_ratio")
        ratio = _DEFAULT_PARTIAL_RATIO if raw_ratio is None else _f(raw_ratio)
        if ratio is None or not (0 < ratio < 1):
            return None
        gross = ratio * ((pe / entry - 1) * 100) + (1 - ratio) * gross
    elif partial_done is not None and partial_done is not False:
        return None
    return gross - fee
