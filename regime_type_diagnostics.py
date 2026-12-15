#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
regime_type_diagnostics.py
==========================
يجيب على: "لماذا يخسر نوع إشارة معيّن (افتراضيًا: المبكرة) في نظام سوق معيّن (افتراضيًا: trending_up)؟"

يحمّل الأرشيف الكامل (closed_trades.json + كل ملفات الأرشيف عبر archive_gists_chain.json و
archive_index.json) باستخدام نفس دالة التحميل في backtest_exit_rules.py (يجب أن يكون الملفان
في نفس المجلد). للقراءة فقط: لا يكتب شيئًا في الـ Gist ولا يجلب شموعًا.

ماذا يطبع:
  1) المقارنة: المجموعة المستهدفة (النوع × النظام) مقابل نفس النوع في باقي الأنظمة.
  2) بنية الربح/الخسارة: متوسط الربح، متوسط الخسارة، نسبة النجاح المطلوبة للتعادل، وطرق الإغلاق.
  3) التقسيمات: العوامل ✔/✘، مستوى الثقة، عدد الشروط، RSI/Bollinger، score، مسافة SL وTP1،
     نسبة الهدف للمخاطرة (R:R)، ساعة الدخول، التزامن مع أنواع أخرى، حالة النظام (regime_*).
  4) ترتيب أقوى الفروق بين ✔ و✘ مع هامش ثقة 95%.

تنبيهات مهمة:
  - الحقول التشخيصية (العوامل/التزامن/regime_*) تظهر فقط للصفقات المسجّلة بعد إضافتها؛
    الصفقات الأقدم تُستبعد من ذلك التقسيم فقط (يظهر عددها).
  - كل تقسيم يعرض n. أقل من MIN_TRADES_FOR_VERDICT (30) = ⚪ عيّنة صغيرة، لا تبنِ عليه قرارًا.
  - عند فحص عشرات التقسيمات ستظهر بعض الفروق "المهمة" بالصدفة. اعتبر النتيجة فرضية للاختبار
    على صفقات جديدة، وليست حقيقة.

المتغيرات: GIST_TOKEN, GIST_ID (+ اختياري: TRADING_FEE_PCT, BREAKEVEN_BAND_PCT,
           MIN_TRADES_FOR_VERDICT, ALLOW_PARTIAL, MIN_SIDE_N لحدّ كل طرف في ترتيب الفروق، افتراضي 20،
           OPENED_AT_UTC_OFFSET_HOURS إن كان opened_at مسجلًا بتوقيت محلي لا UTC)

تصحيحات منهجية مصرّح بها (لا تغيير في العتبات البحثية ولا حدود التقسيمات):
  - إزالة التكرار بـ trade_id الثابت قبل أي حساب (النشط والأرشيف قد يحملان الصفقة نفسها
    بصيغتين مختلفتين قليلًا فلا يكفي تطابق المحتوى الكامل الذي يعتمده التحميل).
  - كل استبعاد معدود ومصرّح به بسبب: نوع غير معروف، أسعار غير صالحة، صافي غير قابل
    للحساب (جزئي تالف مثلًا)، زمن مستقبلي أو إغلاق قبل الفتح، وغياب حقل التقسيم.
  - نسبة النجاح المطلوبة للتعادل تراعي حصة صفقات التعادل (كانت تفترض أن كل غير
    الرابحة خاسرة فتُبالغ في المطلوب عند وجود تعادلات).
  - تركيبة شروط early وعددها يشترطان اكتمال الأعلام الأربعة (المجهول ليس غائبًا).
  - لا صفقات في المجموعة المستهدفة نتيجة مشروعة برمز خروج 0، أما البيانات التالفة
    أو فشل التحميل فيوقفان التشغيل برمز فاشل.

الاستخدام:
    python regime_type_diagnostics.py
    python regime_type_diagnostics.py --type early --regime trending_up
    python regime_type_diagnostics.py --type breakout --regime trending_up
    python regime_type_diagnostics.py --since "2026-09-17 22:00:00"
"""

import os
import re
import sys
import json
import math
import argparse
import statistics
import datetime as dt

import backtest_exit_rules as bt
from pnl import net_pnl_pct

SEP = "═" * 31
_CONFIG_WARNINGS = []


def _finite(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _sane(name, value, default, lo, hi, integer=False):
    """ثابت قادم من backtest_exit_rules أو البيئة: الفاسد/الخارج عن المجال يعود
    للافتراضي مع تحذير مصرّح، لا انهيار عند الاستيراد ولا قلب صامت للتصنيف."""
    v = _finite(value)
    if v is None or not (lo <= v <= hi):
        _CONFIG_WARNINGS.append(f"⚠️ إعداد غير صالح {name} — استُخدم الافتراضي {default}")
        v = float(default)
    return int(v) if integer else v


FEE_PCT = _sane("TRADING_FEE_PCT", getattr(bt, "FEE_PCT", None), 0.2, 0.0, 99.999)
BE_BAND = _sane("BREAKEVEN_BAND_PCT", getattr(bt, "BE_BAND", None), 0.1, 0.0, 100.0)
MIN_N = _sane("MIN_TRADES_FOR_VERDICT", getattr(bt, "MIN_N", None), 30, 1, 100000, integer=True)
# حدّ كل طرف في ترتيب الفروق: أقل من 2 يجعل التباين غير معرّف، والفاسد لا يُسقط الاستيراد
MIN_SIDE_N = _sane("MIN_SIDE_N", os.environ.get("MIN_SIDE_N", "20"), 20, 2, 100000, integer=True)
# إزاحة opened_at عن UTC بالساعات (نفس متغير backtest_exit_rules): ساعة الدخول
# تُعرض بتوقيت UTC بعد طرحها، أما --since فيُقارن بصيغة التسجيل كما هي.
OPENED_AT_UTC_OFFSET_H = _sane(
    "OPENED_AT_UTC_OFFSET_HOURS",
    getattr(bt, "OPENED_AT_UTC_OFFSET_H", os.environ.get("OPENED_AT_UTC_OFFSET_HOURS", "0")),
    0.0, -14.0, 14.0)

# ---------------------------------------------------------------- تنقية الأسرار
_SECRET_ENV_RE = re.compile(
    r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|PRIVATE[_-]?KEY)", re.I)


def _redact_secrets(value):
    """يحجب أي سرّ معروف القيمة أو بصيغة معروفة من أي نص قبل طباعته."""
    text = str(value)
    values = {os.environ.get(n) for n in ("GIST_TOKEN", "TELEGRAM_TOKEN")}
    values |= {v for n, v in os.environ.items()
               if v and len(v) >= 8 and _SECRET_ENV_RE.search(n)}
    for secret in sorted((v for v in values if v and len(str(v)) >= 8),
                         key=lambda v: len(str(v)), reverse=True):
        text = text.replace(str(secret), "[محجوب]")
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
                  "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    text = re.sub(r"(?i)\b((?:access_token|auth_token|api_key|apikey|token|secret|password)=)"
                  r"[^&\s'\"]+", r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


# أسباب الإغلاق كما يكتبها قلب البوت المصحح بترجمتها؛ غير المعروف يُعرض كما هو.
CLOSED_REASON_AR = {
    "TP": "تحقق الهدف", "TP1": "تحقق الهدف TP1", "TP2": "تحقق الهدف الممتد TP2 (العداء)",
    "SL": "ضرب وقف الخسارة", "SL_TRAIL": "خروج العداء (وقف متحرك)",
    "BE_EXIT": "إغلاق عند التعادل", "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح",
    "EXPIRED": "انتهت صلاحية المراقبة (سقف زمني)",
    "REGIME_EXIT": "خروج احترازي — انقلاب السوق",
    "REVERSAL_EXIT": "خروج مبكر — انعكاس عملة الصفقة",
}


def closed_reason_ar(reason):
    if not isinstance(reason, str) or not reason:
        return "غير مسجّل"
    return CLOSED_REASON_AR.get(reason, reason)


def _trade_key(t):
    trade_id = t.get("trade_id")
    if isinstance(trade_id, str) and trade_id:
        return ("id", trade_id)
    return ("fp", json.dumps(t, sort_keys=True, ensure_ascii=False, default=str))


def _richness(t):
    return sum(1 for v in t.values() if v is not None and v != "")


def dedupe_trades(trades):
    """لا احتساب مزدوج بين النشط والأرشيف: الهوية trade_id الثابت إن وُجد، وإلا
    بصمة المحتوى الكاملة للقديم بلا معرف. عند تكرار المعرف تُبقى النسخة الأغنى
    بالحقول، وعند التعادل الأخيرة. يرجع (الصفقات، عدد المكرر المحذوف، عدد غير الصالحة)."""
    pos, out, invalid = {}, [], 0
    for t in trades:
        if not isinstance(t, dict):
            invalid += 1
            continue
        key = _trade_key(t)
        if key in pos:
            idx = pos[key]
            if _richness(t) >= _richness(out[idx]):
                out[idx] = t
            continue
        pos[key] = len(out)
        out.append(t)
    return out, len(trades) - invalid - len(out), invalid

FLAG_KEYS = [
    ("squeeze", "انضغاط تقلب (Squeeze)"),
    ("accumulation", "تراكم صامت (Accumulation)"),
    ("divergence", "دايفرجنس (Divergence)"),
    ("momentum", "زخم (Momentum)"),
    ("extended", "امتداد زائد (Overextension)"),
    ("vol_confirm", "تأكيد الحجم"),
    ("obv_confirm", "تأكيد OBV"),
    ("htf_aligned", "توافق فريم أعلى"),
    ("di_confirm", "تأكيد +DI/-DI"),
    ("momentum_agree", "اتفاق EMA/MACD"),
    ("macd_bull", "MACD إيجابي"),
    ("trend_up", "اتجاه EMA صاعد"),
    ("ranging", "سوق عرضي للعملة (ADX منخفض)"),
    ("near_resistance", "قرب مقاومة"),
]
RSI_LABELS = {1: "تشبع بيعي (RSI<35)", 0: "محايد", -1: "تشبع شرائي (RSI>65)"}
BB_LABELS = {1: "عند الحد السفلي", 0: "منتصف النطاق", -1: "عند الحد العلوي"}
TYPE_SHORT = bt.TYPE_SHORT


# ---------------------------------------------------------------- تجهيز الصفقات
def _parse(s):
    if not isinstance(s, str):
        return None
    try:
        return dt.datetime.strptime(s.strip(), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def prep(trades, since=None, now=None):
    """يضيف لكل صفقة: _net (صافي% بعد الرسوم والجزئي مرجّحًا والعمولة مرة واحدة)،
    _h (مدة بالساعات)، _opened، _rr (الهدف/المخاطرة)، _sl_pct، _tp_pct.
    يرجع (الصفقات القابلة للحساب، قاموس الاستبعادات معدودة بالسبب) — لا اختفاء صامت."""
    now = now or dt.datetime.now()
    out, excl = [], {}

    def drop(reason):
        excl[reason] = excl.get(reason, 0) + 1

    for t in trades:
        if not isinstance(t, dict):
            drop("سجل ليس صفقة")
            continue
        ttype = t.get("type", "official")
        if ttype not in bt.TYPES:
            drop("نوع إشارة غير معروف/مفقود")
            continue
        entry, exit_p = bt._num(t.get("entry")), bt._num(t.get("exit_price"))
        if not entry or not exit_p or entry <= 0 or exit_p <= 0:
            drop("أسعار دخول/خروج غير صالحة")
            continue
        net = net_pnl_pct(t, FEE_PCT)
        if net is None or not math.isfinite(net):
            # جزئي تالف أو عمولة غير صالحة: لا رقم مختلق ولا انهيار لاحق في الإحصاء
            drop("صافي غير قابل للحساب (جزئي/عمولة تالفة)")
            continue
        opened, closed = _parse(t.get("opened_at")), _parse(t.get("closed_at"))
        if (opened and opened > now) or (closed and closed > now):
            drop("زمن في المستقبل")
            continue
        if opened and closed and closed < opened:
            drop("إغلاق قبل الفتح")
            continue
        if since:
            if opened is None:
                drop("بلا وقت فتح صالح مع --since")
                continue
            if opened < since:
                drop("قبل --since")
                continue
        risk = bt._num(t.get("initial_risk"))
        if not risk or not (0 < risk < entry):
            sl = bt._num(t.get("sl"))
            risk = (entry - sl) if (sl and 0 < sl < entry) else None
        tps = t.get("tps")
        tp1 = bt._num(tps[0]) if isinstance(tps, (list, tuple)) and tps else None
        rec = {**t,
               "_net": net,
               "_h": (closed - opened).total_seconds() / 3600 if opened and closed else None,
               "_opened": opened,
               "_sl_pct": (risk / entry * 100) if risk else None,
               "_tp_pct": ((tp1 - entry) / entry * 100) if tp1 and tp1 > entry else None,
               "_rr": ((tp1 - entry) / risk) if (tp1 and tp1 > entry and risk) else None}
        rec["type"] = ttype
        out.append(rec)
    return out, excl


# ---------------------------------------------------------------- الإحصاء
def analyze(group):
    n = len(group)
    res = {"n": n}
    if n == 0:
        return res
    nets = [t["_net"] for t in group]
    wins = [x for x in nets if x > BE_BAND]
    losses = [x for x in nets if x < -BE_BAND]
    mean = sum(nets) / n
    sd = statistics.stdev(nets) if n >= 2 else 0.0
    se = sd / math.sqrt(n) if n >= 2 else 0.0
    gl = -sum(losses)
    avg_win = sum(wins) / len(wins) if wins else None
    avg_loss = sum(losses) / len(losses) if losses else None
    flat = n - len(wins) - len(losses)
    # المطلوب للتعادل يراعي حصة التعادل: wr*avg_win = (1-wr-flat/n)*|avg_loss|
    be_wr = None
    if wins and losses:
        be_wr = (1 - flat / n) * abs(avg_loss) / (avg_win + abs(avg_loss)) * 100
    res.update({
        "wins": len(wins), "losses": len(losses), "flat": flat,
        "wr": len(wins) / n * 100, "mean": mean, "lo": mean - 1.96 * se, "hi": mean + 1.96 * se,
        "pf": (sum(wins) / gl) if gl > 0 else None,
        "avg_win": avg_win, "avg_loss": avg_loss,
        "be_wr": be_wr,
    })
    return res


def icon(r):
    if r["n"] < MIN_N:
        return "⚪"
    if r["lo"] > 0:
        return "🟢"
    if r["hi"] < 0:
        return "🔴"
    return "🟡"


def pf_text(r):
    if r.get("pf") is not None:
        return f"PF {r['pf']:.2f}"
    # لا خسائر: «∞» مضللة إن لم توجد أرباح أصلًا (كلها تعادل)
    return "PF بلا خسائر" if r.get("wins") else "PF —"


def fmt_group(label, subset):
    r = analyze(subset)
    if r["n"] == 0:
        return None
    if r["n"] < MIN_N:
        return f"{label}: {r['n']} ⚪ عيّنة صغيرة (رابحة {r['wins']} / خاسرة {r['losses']} | صافي {r['mean']:+.2f}%)"
    return f"{label}: {r['n']} | نجاح {r['wr']:.0f}% | صافي {r['mean']:+.2f}% | {pf_text(r)} {icon(r)}"


def section(title, rows):
    rows = [x for x in rows if x]
    return ["", f"— {title} —"] + rows if rows else []


def bucket_rows(group, fn, order, indent="  "):
    d, excluded = {}, 0
    for t in group:
        b = fn(t)
        if b is None:
            excluded += 1
        else:
            d.setdefault(b, []).append(t)
    rows = [fmt_group(f"{indent}{b}", d[b]) for b in order if b in d]
    if excluded:
        rows.append(f"{indent}(مستبعدة من هذا التقسيم لغياب/فساد الحقل: {excluded})")
    return rows


# ---------------------------------------------------------------- الأقسام
def header_block(ttype, regime, G, C_other, all_regime):
    lines = [SEP, f"🔬 تشخيص: {TYPE_SHORT.get(ttype, ttype)} × {regime}", SEP]
    for label, grp in ((f"المستهدفة ({TYPE_SHORT.get(ttype, ttype)} في {regime})", G),
                       (f"نفس النوع في باقي الأنظمة", C_other),
                       (f"كل الأنواع في {regime}", all_regime)):
        r = analyze(grp)
        if r["n"] == 0:
            lines.append(f"{label}: لا صفقات")
        else:
            lines.append(f"{label}: n={r['n']} | نجاح {r['wr']:.0f}% | صافي {r['mean']:+.2f}% "
                         f"[{r['lo']:+.2f}, {r['hi']:+.2f}] | {pf_text(r)} {icon(r)}")
    return lines


def payoff_block(G):
    r = analyze(G)
    lines = ["", "— بنية الربح/الخسارة —"]
    if r["n"] == 0:
        return lines + ["لا صفقات."]
    avg_w = f"{r['avg_win']:+.2f}%" if r["avg_win"] is not None else "—"
    avg_l = f"{r['avg_loss']:+.2f}%" if r["avg_loss"] is not None else "—"
    lines.append(f"رابحة {r['wins']} (متوسط {avg_w}) | خاسرة {r['losses']} (متوسط {avg_l})"
                 + (f" | تعادل {r['flat']}" if r["flat"] else ""))
    if r["be_wr"] is not None:
        gap = r["wr"] - r["be_wr"]
        lines.append(f"نجاح فعلي {r['wr']:.1f}% | مطلوب للتعادل {r['be_wr']:.1f}% | الفجوة {gap:+.1f} نقطة"
                     + (" ← أقل من المطلوب" if gap < 0 else ""))
    reasons = {}
    for t in G:
        k = closed_reason_ar(t.get("closed_reason"))
        reasons.setdefault(k, []).append(t)
    for k, lst in sorted(reasons.items(), key=lambda kv: -len(kv[1])):
        m = sum(x["_net"] for x in lst) / len(lst)
        lines.append(f"  إغلاق {k}: {len(lst)} ({len(lst) / len(G) * 100:.0f}%) | متوسط {m:+.2f}%")
    hs = [t["_h"] for t in G if t["_h"] is not None]
    if hs:
        lines.append(f"متوسط مدة الصفقة {sum(hs) / len(hs):.1f}س"
                     + (f" (بلا مدة صالحة: {len(G) - len(hs)})" if len(hs) < len(G) else ""))
    return lines


def split_blocks(ttype, G, regime=None):
    out = []
    rows, missing = [], {}
    for key, label in FLAG_KEYS:
        yes = [t for t in G if t.get(key) is True]
        no = [t for t in G if t.get(key) is False]
        missing[key] = len(G) - len(yes) - len(no)
        if yes or no:
            rows.append(fmt_group(f"{label} ✔", yes))
            rows.append(fmt_group(f"{label} ✘", no))
    missing_total = {k: v for k, v in missing.items() if v}
    if missing_total:
        label_of = dict(FLAG_KEYS)
        rows.append("  (مستبعدة لغياب الحقل: " + "، ".join(
            f"{label_of[k]} {v}" for k, v in missing_total.items()) + ")")
    out += section("حسب العوامل (✔ حاضر / ✘ غائب) — الصفقات الأقدم بلا هذه الحقول تُستبعد وتُعدّ", rows)

    for key, labels, title in (("rsi_state", RSI_LABELS, "حسب حالة RSI"), ("bb_state", BB_LABELS, "حسب حالة بولينجر")):
        d, excluded = {}, 0
        for t in G:
            v = t.get(key)
            # البولي True يساوي 1 رقميًا لكنه ليس حالة RSI/BB؛ الصارم: int حقيقي فقط
            if isinstance(v, int) and not isinstance(v, bool) and v in labels:
                d.setdefault(labels[v], []).append(t)
            else:
                excluded += 1
        rows = [fmt_group(f"  {lab}", lst) for lab, lst in d.items()]
        if excluded:
            rows.append(f"  (مستبعدة لغياب/فساد الحقل: {excluded})")
        out += section(title, rows)

    if ttype == "early":
        out += section("حسب مستوى الثقة", bucket_rows(G, lambda t: t.get("confidence"),
                                                       ["مؤكدة قوية", "مؤكدة", "احتمالية"]))
        # المجهول ليس غائبًا: العدد والتركيبة يشترطان اكتمال الأعلام الأربعة
        combo, src, incomplete = {}, {}, 0
        for t in G:
            flags = [t.get(k) for k in ("squeeze", "accumulation", "divergence", "momentum")]
            if not all(isinstance(f, bool) for f in flags):
                incomplete += 1
                continue
            n = sum(1 for f in flags if f is True)
            combo.setdefault(f"{n} شروط", []).append(t)
            names = [k for k, f in zip(("squeeze", "accumulation", "divergence", "momentum"), flags) if f]
            if names:
                src.setdefault("+".join(names), []).append(t)
        combo_rows = [fmt_group(f"  {k}", combo[k]) for k in sorted(combo)]
        if incomplete:
            combo_rows.append(f"  (مستبعدة لعدم اكتمال الأعلام الأربعة: {incomplete})")
        out += section("حسب عدد الشروط المتحققة", combo_rows)
        out += section("حسب مصدر الإشارة (تركيبة الشروط)",
                       [fmt_group(f"  {k}", v) for k, v in sorted(src.items(), key=lambda kv: -len(kv[1]))])

    def sb(t):
        s = bt._num(t.get("score"))
        if s is None:
            return None
        s = abs(s)
        return "3.5+" if s >= 3.5 else "2.5-3.49" if s >= 2.5 else "1.5-2.49" if s >= 1.5 else "<1.5"
    out += section("حسب الـ score", bucket_rows(G, sb, ["<1.5", "1.5-2.49", "2.5-3.49", "3.5+"]))

    def slb(t):
        p = t["_sl_pct"]
        if p is None:
            return None
        return "<1%" if p < 1 else "1-2%" if p < 2 else "2-3%" if p < 3 else "3-5%" if p < 5 else "5%+"
    out += section("حسب مسافة وقف الخسارة (SL%)", bucket_rows(G, slb, ["<1%", "1-2%", "2-3%", "3-5%", "5%+"]))

    def tpb(t):
        p = t["_tp_pct"]
        if p is None:
            return None
        return "<1.2%" if p < 1.2 else "1.2-2%" if p < 2 else "2-3%" if p < 3 else "3%+"
    out += section("حسب مسافة الهدف TP1%", bucket_rows(G, tpb, ["<1.2%", "1.2-2%", "2-3%", "3%+"]))

    def rrb(t):
        x = t["_rr"]
        if x is None:
            return None
        return "<0.6" if x < 0.6 else "0.6-0.9" if x < 0.9 else "0.9-1.1" if x < 1.1 else "1.1+"
    out += section("حسب نسبة الهدف للمخاطرة (TP1 ÷ SL) — يُقلَّم الهدف عند أقرب مقاومة",
                   bucket_rows(G, rrb, ["<0.6", "0.6-0.9", "0.9-1.1", "1.1+"]))

    def hr(t):
        o = t["_opened"]
        if not o:
            return None
        utc_hour = (o - dt.timedelta(hours=OPENED_AT_UTC_OFFSET_H)).hour
        return ["00-06", "06-12", "12-18", "18-24"][utc_hour // 6]
    out += section("حسب ساعة الدخول (UTC بعد طرح OPENED_AT_UTC_OFFSET_HOURS)",
                   bucket_rows(G, hr, ["00-06", "06-12", "12-18", "18-24"]))

    d, excluded = {}, 0
    for t in G:
        c = t.get("concurrent_signals")
        if not isinstance(c, (list, tuple)) or any(x not in bt.TYPES for x in c):
            excluded += 1
            continue
        uniq = sorted(set(c))
        b = "منفردة" if not uniq else "مع " + "+".join(TYPE_SHORT.get(x, x) for x in uniq)
        d.setdefault(b, []).append(t)
    rows = [fmt_group(f"  {b}", d[b]) for b in sorted(d)]
    if excluded:
        rows.append(f"  (مستبعدة لغياب/فساد concurrent_signals: {excluded})")
    out += section("حسب التزامن مع أنواع أخرى", rows)

    for key, title in (("regime_phase", "حسب مرحلة السوق (regime_phase)"), ("regime_vol", "حسب تقلب السوق (regime_vol)")):
        d, excluded = {}, 0
        for t in G:
            v = t.get(key)
            if isinstance(v, str) and v:
                d.setdefault(v, []).append(t)
            else:
                excluded += 1
        rows = [fmt_group(f"  {k}", v) for k, v in sorted(d.items(), key=lambda kv: -len(kv[1]))]
        if excluded:
            rows.append(f"  (مستبعدة لغياب/فساد الحقل: {excluded})")
        out += section(title, rows)

    def rsb(t):
        s = bt._num(t.get("regime_score"))
        if s is None:
            return None
        return "<0.35" if s < 0.35 else "0.35-0.6" if s < 0.6 else "0.6+"
    out += section(f"حسب درجة نظام السوق (regime_score) داخل {regime or 'النظام المستهدف'}",
                   bucket_rows(G, rsb, ["<0.35", "0.35-0.6", "0.6+"]))
    return out


def ranking_block(G):
    """أقوى الفروق بين ✔ و✘ لكل عامل (Welch)، بشرط n ≥ MIN_SIDE_N لكل طرف."""
    rows = []
    for key, label in FLAG_KEYS:
        yes = [t["_net"] for t in G if t.get(key) is True]
        no = [t["_net"] for t in G if t.get(key) is False]
        if len(yes) < MIN_SIDE_N or len(no) < MIN_SIDE_N:
            continue
        diff = sum(yes) / len(yes) - sum(no) / len(no)
        se = math.sqrt(statistics.variance(yes) / len(yes) + statistics.variance(no) / len(no))
        lo, hi = diff - 1.96 * se, diff + 1.96 * se
        ic = "🟢" if lo > 0 else ("🔴" if hi < 0 else "🟡")
        rows.append((abs(diff), f"{label}: حاضر n={len(yes)} مقابل غائب n={len(no)} | الفرق {diff:+.2f}% "
                                f"[{lo:+.2f}, {hi:+.2f}] {ic}"))
    lines = ["", f"— ترتيب أقوى الفروق (✔ مقابل ✘، كل طرف n ≥ {MIN_SIDE_N}) —"]
    if not rows:
        return lines + ["لا عامل يحقق شرط العيّنة في الطرفين."]
    rows.sort(key=lambda x: -x[0])
    lines += [r for _, r in rows[:8]]
    lines.append("(🟢 = وجود العامل أفضل بثقة 95% | 🔴 = أسوأ | 🟡 = غير حاسم. الفرق الموجب = الحاضر أفضل)")
    return lines


# ---------------------------------------------------------------- التشغيل
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--type", choices=bt.TYPES, default="early")
    ap.add_argument("--regime", choices=bt.REGIMES, default="trending_up")
    ap.add_argument("--since", default=None,
                    help="فقط الصفقات المفتوحة منذ هذا الوقت شاملًا 'YYYY-MM-DD HH:MM:SS' (بصيغة تسجيل opened_at)")
    args = ap.parse_args(argv)
    since = _parse(args.since) if args.since else None
    if args.since and since is None:
        print("❌ صيغة --since غير صحيحة، المطلوب: 'YYYY-MM-DD HH:MM:SS'", file=sys.stderr)
        return 2
    for w in _CONFIG_WARNINGS:
        print(w)

    try:
        trades, notes = bt.load_all_trades()
    except SystemExit as e:
        # تحميل الأرشيف يوقف نفسه عند التالف: نعيد رسالته منقّاة برمز فاشل
        msg = _redact_secrets(e.code) if isinstance(e.code, str) else "فشل تحميل الأرشيف"
        print(f"❌ {msg}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"❌ فشل تحميل الأرشيف: {_safe_error(e)}", file=sys.stderr)
        return 1
    if not isinstance(trades, list):
        print("❌ مصدر البيانات لم يرجع قائمة صفقات.", file=sys.stderr)
        return 1
    print("📥 مصدر البيانات: Gist (النشط + كل الأرشيف)")
    for n in notes or []:
        print(f"   - {_redact_secrets(n)}")
    print(f"   إجمالي المحمَّل: {len(trades)} صفقة")
    trades, dup_removed, invalid = dedupe_trades(trades)
    if dup_removed:
        print(f"   أُزيل {dup_removed} سجل مكرر بـ trade_id/بصمة المحتوى (نشط/أرشيف)")
    if invalid:
        print(f"   أُزيل {invalid} سجل ليس صفقة")

    valid, excl = prep(trades, since)
    for reason, count in sorted(excl.items(), key=lambda kv: -kv[1]):
        print(f"   مستبعدة ({reason}): {count}")
    G = [t for t in valid if t["type"] == args.type and t.get("market_regime") == args.regime]
    C_other = [t for t in valid if t["type"] == args.type and t.get("market_regime") in bt.REGIMES
               and t.get("market_regime") != args.regime]
    all_regime = [t for t in valid if t.get("market_regime") == args.regime]
    no_regime = sum(1 for t in valid if t["type"] == args.type and t.get("market_regime") not in bt.REGIMES)
    print(f"   قابلة للحساب: {len(valid)} | المجموعة المستهدفة: {len(G)} | "
          f"من نفس النوع بلا market_regime صالح (مستبعدة من المقارنة): {no_regime}")
    if not G:
        # نتيجة مشروعة لا خطأ بيانات: التشخيص اكتمل والجواب «لا صفقات»
        print("لا توجد صفقات في المجموعة المستهدفة — لا تشخيص ممكنًا لهذا التركيب بعد.")
        return 0

    lines = header_block(args.type, args.regime, G, C_other, all_regime)
    lines += payoff_block(G)
    lines += split_blocks(args.type, G, args.regime)
    lines += ranking_block(G)
    lines += ["", "تحذيرات:",
              "- عدد التقسيمات كبير، فبعض الفروق 🟢/🔴 ستظهر بالصدفة. اعتبرها فرضيات تُختبر على صفقات جديدة.",
              "- الصفقات المغلقة فقط. الحقول التشخيصية متاحة للصفقات الأحدث فقط (راجع n والمستبعدات في كل قسم)."]
    print(_redact_secrets("\n".join(lines)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
