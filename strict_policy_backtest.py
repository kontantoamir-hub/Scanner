#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
strict_policy_backtest.py
=========================
يجيب على: "لو طبّقنا شروط سياسة strict (المستخدمة اليوم في السوق العرضي) على السوق الصاعد،
هل كانت الصفقات التي تمر منها أفضل من التي تُحجب؟" — بأثر رجعي على صفقاتك المسجّلة.

شروط strict مطابقة لـ regime_allows() في scanner.py المصحح:
  1) htf_aligned == True (توافق شرائي صارم في الإطار الأعلى)
  2) تأكيد الحجم: vol_confirm (وللتجريبية: vol_confirm أو volume_confirm
     المسطّح أو من experimental_details)
  3) غير ممتدة: extended ليست True
  4) للرسمية فقط: |score| >= REGIME_STRICT_MIN_SCORE_OFFICIAL (افتراضي 2.5)

صرامة الحقول: قيمة غائبة أو ليست بولية صريحة (htf_aligned=None عند تعذّر
الفحص، أو "false" نصًا) تعني «مجهول» تُستبعد وتُعدّ بسببها، لا تُقرأ
فشلًا أو نجاحًا بالتخمين. وscore الرسمية الغائب/التالف مجهول كذلك.

يحمّل الأرشيف الكامل عبر backtest_exit_rules.load_all_trades (قراءة صارمة
تعالج الاقتطاع، إزالة تكرار trade_id بين النشط والأرشيف، تنقية أسرار)،
ويحسب الصافي عبر pnl.net_pnl_pct (جزئي مرجّحًا والعمولة مرة واحدة).
لا يعتمد على regime_type_diagnostics بعد الآن (اختلاف منهجي مقصود وموثّق:
كان يرث تجهيزه الصامت الذي يُسقط صفقات بلا عدّ ويمرّر صافيًا قد يكون
None فينهار التحليل؛ التجهيز هنا محلي وكل استبعاد معدود مصرّح به).
للقراءة فقط: لا يكتب شيئًا في الـ Gist ولا يرسل تنبيهات.

ماذا يطبع لكل نوع إشارة (ثم الكل):
  - الصفقات المسجّلة، التي كانت ستمر، والتي كانت ستُحجب (مع n وصافي/صفقة وPF)
  - الفرق (مرّت − حُجبت) مع هامش ثقة 95% وفحص ثبات بين نصف الفترة الأول والثاني
  - أسباب الحجب وأسباب الاستبعاد بالمجهول، وأسباب الإغلاق بالعربية
  - أثر كل شرط على حدة (لمعرفة أيها يصنع الفرق)
  - فحص سلامة: كم صفقة ranging المسجّلة كانت ستمر من strict
    (يُتوقع ~100% للصفقات بعد تفعيل السياسة)

حدود مهمة:
  - الصفقات الأقدم التي لا تحمل الحقول اللازمة تُستبعد (مجهول) ويظهر عددها وسببها.
  - لا نظر للمستقبل: صفقة فتحها/إغلاقها في المستقبل أو إغلاقها قبل فتحها
    تُستبعد وتُعدّ.
  - الاختبار يقيس الأثر على الصفقات المسجّلة فقط. تحرير الشرائح لو حُجبت
    صفقات كان قد يغيّر ما يُفتح لاحقًا، فلا تفاعل بين الصفقات هنا.
  - سياسة strict الحقيقية تتشدد أكثر عند تقلب السوق extreme، ولا تُحاكى هنا.
  - معنى htf_aligned تشدّد في scanner.py المصحح (توافق شرائي صارم)؛
    صفقات سُجلت بمعنى أقدم قد لا تكون قابلة للمقارنة تمامًا.
  - عتبة score من بيئة اليوم؛ لو تغيّرت تاريخيًا فالمحاكاة بعتبة واحدة.
  - هذه البيانات نفسها التي اقترحت الفكرة، فالنتيجة فرضية تحتاج تأكيدًا على صفقات جديدة.

المتغيرات: GIST_TOKEN, GIST_ID
(+ REGIME_STRICT_MIN_SCORE_OFFICIAL, MIN_SIDE_N, MIN_TRADES_FOR_VERDICT,
   TRADING_FEE_PCT, BREAKEVEN_BAND_PCT, ALLOW_PARTIAL عبر backtest_exit_rules)
قيمة بيئة فاسدة تعود للافتراضي مع تحذير، لا تُسقط الاستيراد.

الاستخدام:
    python strict_policy_backtest.py
    python strict_policy_backtest.py --regime trending_up --since "2026-09-17 22:00:00"

رموز الخروج: 0 نجاح، 1 فشل بيانات/لا عيّنة/نتائج ناقصة، 2 مدخلات غير صالحة.
"""

import os
import sys
import math
import argparse
import statistics
import datetime as dt

import backtest_exit_rules as bt
from pnl import net_pnl_pct

STRICT_MIN_SCORE_OFFICIAL = bt._env_float(
    "REGIME_STRICT_MIN_SCORE_OFFICIAL", 2.5, 0, 10)
MIN_SIDE = bt._env_int("MIN_SIDE_N", 20, 1, 100000)
MIN_N = bt.MIN_N
SEP = bt.SEP

COND_LABELS = {
    "htf": "توافق إطار أعلى",
    "volume": "تأكيد الحجم",
    "extended": "غير ممتدة (extended ليست True)",
    "score": f"score ≥ {STRICT_MIN_SCORE_OFFICIAL} (الرسمية فقط)",
}
UNKNOWN_LABELS = {
    "htf_unknown": "htf_aligned غائب/غير بولي (لم يُفحص أو تالف)",
    "volume_unknown": "حقل تأكيد الحجم غائب/غير بولي",
    "extended_unknown": "extended غائب/غير بولي",
    "score_unknown": "score الرسمية غائب/غير رقمي",
}
EXCLUSION_LABELS = {
    "bad_entry_exit": "دخول/خروج غير صالح",
    "bad_opened_at": "opened_at غير صالح",
    "bad_closed_at": "closed_at غير صالح",
    "closed_before_open": "إغلاق قبل الفتح",
    "future_trade": "فتح/إغلاق في المستقبل",
    "net_uncomputable": "صافي غير قابل للحساب (حقول جزئي تالفة غالبًا)",
    "type_unknown": "نوع إشارة غير معروف",
    "no_regime": "بلا market_regime معروف",
    "before_since": "قبل --since",
    "other_regime": "في نظام سوق آخر غير المطلوب",
}


def _is_bool(v):
    return isinstance(v, bool)


# ---------------------------------------------------------------- تقييم strict
def conditions(t):
    """يرجع (قاموس {شرط: True/False} | None, سبب المجهول | None).
    الغائب/غير البولي مجهول يُستبعد ويُعدّ، لا فشل مُخمَّن."""
    if not _is_bool(t.get("htf_aligned")):
        return None, "htf_unknown"
    if not _is_bool(t.get("extended")):
        return None, "extended_unknown"
    ttype = t.get("type", "official")
    vol_sources = [t.get("vol_confirm")]
    if ttype == "experimental":
        vol_sources.append(t.get("volume_confirm"))
        details = t.get("experimental_details")
        if isinstance(details, dict):
            vol_sources.append(details.get("volume_confirm"))
    bool_sources = [v for v in vol_sources if _is_bool(v)]
    if not bool_sources:
        return None, "volume_unknown"
    cond = {
        "htf": t["htf_aligned"] is True,
        "volume": any(bool_sources),
        "extended": t["extended"] is not True,
    }
    if ttype == "official":
        score = bt._num(t.get("score"))
        if score is None:
            return None, "score_unknown"
        cond["score"] = abs(score) >= STRICT_MIN_SCORE_OFFICIAL
    return cond, None


def classify(group):
    """يقسّم المجموعة إلى (مرّت، حُجبت، مجهول) مع _cond و_failed و_unknown."""
    passed, blocked, unknown = [], [], []
    for t in group:
        cond, why = conditions(t)
        if cond is None:
            t["_unknown"] = why
            unknown.append(t)
            continue
        t["_cond"] = cond
        t["_failed"] = [k for k, ok in cond.items() if not ok]
        (blocked if t["_failed"] else passed).append(t)
    return passed, blocked, unknown


# ---------------------------------------------------------------- تجهيز الصفقات
def _parse_wall(s):
    if not isinstance(s, str):
        return None
    try:
        return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def prep(trades, since=None, now=None):
    """يضيف _net (جزئي مرجّحًا، عمولة مرة) و_opened، ويرجع
    (القابلة للحساب, عدّادات الاستبعاد بالسبب). لا إسقاط صامت."""
    if now is None:
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    offset = dt.timedelta(hours=bt.OPENED_AT_UTC_OFFSET_H)
    out, skipped = [], {}
    for t in trades:
        def skip(why):
            skipped[why] = skipped.get(why, 0) + 1

        if t.get("type", "official") not in bt.TYPES:
            skip("type_unknown")
            continue
        if t.get("market_regime") not in bt.REGIMES:
            skip("no_regime")
            continue
        entry, exit_p = bt._num(t.get("entry")), bt._num(t.get("exit_price"))
        if not entry or not exit_p or entry <= 0 or exit_p <= 0:
            skip("bad_entry_exit")
            continue
        opened = _parse_wall(t.get("opened_at"))
        if opened is None:
            skip("bad_opened_at")
            continue
        closed = _parse_wall(t.get("closed_at")) if t.get("closed_at") is not None else None
        if t.get("closed_at") is not None and closed is None:
            skip("bad_closed_at")
            continue
        if closed is not None and closed < opened:
            skip("closed_before_open")
            continue
        # المستقبل يُقاس بعد تحويل ساعة الحائط إلى UTC كـ backtest_exit_rules
        if opened - offset > now or (closed is not None and closed - offset > now):
            skip("future_trade")
            continue
        if since is not None and opened < since:
            skip("before_since")
            continue
        net = net_pnl_pct(t, bt.FEE_PCT)
        if net is None or not math.isfinite(net):
            skip("net_uncomputable")
            continue
        rec = {**t, "_net": net, "_opened": opened}
        rec["type"] = t.get("type", "official")
        out.append(rec)
    return out, skipped


# ---------------------------------------------------------------- إحصاء المقارنة
def analyze(group):
    """n ونجاح وصافي وهامش ثقة وPF (إجمالي موجب/إجمالي سالب، كل الصفقات)."""
    nets = [t["_net"] for t in group]
    n = len(nets)
    if n == 0:
        return {"n": 0}
    mean = sum(nets) / n
    sd = statistics.stdev(nets) if n >= 2 else 0.0
    se = sd / math.sqrt(n) if n >= 2 else 0.0
    gross_profit = sum(x for x in nets if x > 0)
    gross_loss = -sum(x for x in nets if x < 0)
    return {
        "n": n,
        "wr": sum(1 for x in nets if x > bt.BE_BAND) / n * 100,
        "mean": mean, "lo": mean - 1.96 * se, "hi": mean + 1.96 * se,
        "pf": (gross_profit / gross_loss) if gross_loss > 0 else None,
    }


def _icon(r):
    if r["n"] < MIN_N:
        return "⚪"
    if r["lo"] > 0:
        return "🟢"
    if r["hi"] < 0:
        return "🔴"
    return "🟡"


def _pf_text(r):
    return f"PF {r['pf']:.2f}" if r.get("pf") is not None else "PF ∞ (بلا خسارة)"


def welch(a, b):
    """الفرق (متوسط a − متوسط b) مع هامش ثقة 95%، أو None."""
    if len(a) < 2 or len(b) < 2:
        return None
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    se = math.sqrt(statistics.variance(a) / len(a) + statistics.variance(b) / len(b))
    diff = ma - mb
    return diff, diff - 1.96 * se, diff + 1.96 * se


def diff_icon(na, nb, lo, hi):
    if na < MIN_SIDE or nb < MIN_SIDE:
        return "⚪"
    if lo > 0:
        return "🟢"
    if hi < 0:
        return "🔴"
    return "🟡"


def halves_text(passed, blocked, group):
    """فحص الثبات: فرق (مرّت − حُجبت) في نصف الفترة الأول والثاني
    (حسب وقت الفتح). الثبات اتساق إشارة النصفين، موجبًا كان أو سالبًا.
    يرجع (النص, ثابت | None)."""
    ordered = sorted(group, key=lambda t: t["_opened"])
    cut = len(ordered) // 2
    first_ids = {id(t) for t in ordered[:cut]}
    out, diffs = [], []
    for name, in_first in (("النصف الأول", True), ("النصف الثاني", False)):
        pick = (lambda t: id(t) in first_ids) if in_first \
            else (lambda t: id(t) not in first_ids)
        a = [t["_net"] for t in passed if pick(t)]
        b = [t["_net"] for t in blocked if pick(t)]
        if len(a) >= 5 and len(b) >= 5:
            diff = sum(a) / len(a) - sum(b) / len(b)
            out.append(f"{name}: {diff:+.2f}% (مرّت {len(a)} / حُجبت {len(b)})")
            diffs.append(diff)
        else:
            out.append(f"{name}: — (عيّنة صغيرة)")
    if len(diffs) == 2 and all(abs(d) > 1e-12 for d in diffs):
        stable = (diffs[0] > 0) == (diffs[1] > 0)
    else:
        stable = None
    label = {True: "ثبات ✔", False: "ثبات ✘", None: "ثبات —"}[stable]
    return " | ".join(out) + f" → {label}", stable


def line(label, grp):
    r = analyze(grp)
    if r["n"] == 0:
        return f"{label}: n=0"
    return (f"{label}: n={r['n']} | نجاح {r['wr']:.0f}% | صافي {r['mean']:+.2f}% "
            f"[{r['lo']:+.2f}, {r['hi']:+.2f}] | {_pf_text(r)} {_icon(r)}")


def _counted(items, labels):
    counts = {}
    for k in items:
        counts[k] = counts.get(k, 0) + 1
    return " | ".join(f"{labels.get(k, k)}: {v}"
                       for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))


# ---------------------------------------------------------------- الأقسام
def type_block(title, group, with_conditions=True):
    lines = [SEP, title, SEP]
    passed, blocked, unknown = classify(group)
    lines.append(f"المسجّلة القابلة للحساب: {len(group)} | "
                 f"مجهولة الحقول (مستبعدة): {len(unknown)}")
    if unknown:
        lines.append("أسباب المجهول: " + _counted(
            [t["_unknown"] for t in unknown], UNKNOWN_LABELS))
    known = passed + blocked
    if not known:
        return lines + ["لا صفقات قابلة للتقييم."], None

    lines.append(line("كل المقيَّمة", known))
    lines.append(line("كانت ستمر (strict)", passed))
    lines.append(line("كانت ستُحجب", blocked))
    lines.append("أسباب إغلاق المقيَّمة: " + _counted(
        [t.get("closed_reason") for t in known],
        {k: f"{v} ({k})" for k, v in bt.REASON_LABELS.items()}))

    verdict = None
    res = welch([t["_net"] for t in passed], [t["_net"] for t in blocked])
    if res:
        diff, lo, hi = res
        ic = diff_icon(len(passed), len(blocked), lo, hi)
        lines.append(f"الفرق (مرّت − حُجبت): {diff:+.2f}% [{lo:+.2f}, {hi:+.2f}] {ic}")
        halves, stable = halves_text(passed, blocked, known)
        lines.append(halves)
        verdict = (ic, diff, stable)
        if len(passed) < MIN_SIDE or len(blocked) < MIN_SIDE:
            lines.append(f"⚪ أحد الطرفين أقل من {MIN_SIDE} صفقة — لا استنتاج.")
    else:
        lines.append("لا مقارنة: أحد الطرفين أقل من صفقتين.")

    if passed:
        before = sum(t["_net"] for t in known)
        after = sum(t["_net"] for t in passed)
        lines.append(f"لو طُبّق strict: مجموع الصافي {before:+.1f}% ({len(known)} صفقة) "
                     f"→ {after:+.1f}% ({len(passed)} صفقة)")

    if blocked:
        why = {}
        for t in blocked:
            for k in t["_failed"]:
                why[k] = why.get(k, 0) + 1
        lines.append("أسباب الحجب (قد تجتمع): " + " | ".join(
            f"{COND_LABELS[k]} ✘ {v}"
            for k, v in sorted(why.items(), key=lambda kv: -kv[1])))

    if with_conditions and len(known) >= MIN_N:
        lines.append("")
        lines.append("— أثر كل شرط على حدة (الصفقات المقيَّمة) —")
        for key in ("htf", "volume", "extended", "score"):
            ok = [t for t in known if t["_cond"].get(key) is True]
            no = [t for t in known if t["_cond"].get(key) is False]
            if not ok and not no:
                continue
            res = welch([t["_net"] for t in ok], [t["_net"] for t in no])
            tail = ""
            if res:
                diff, lo, hi = res
                tail = (f" | الفرق {diff:+.2f}% [{lo:+.2f}, {hi:+.2f}] "
                        f"{diff_icon(len(ok), len(no), lo, hi)}")
            lines.append(f"{COND_LABELS[key]}:\n"
                         f"   ✔ n={len(ok)} صافي {analyze(ok).get('mean', 0):+.2f}%"
                         f" | ✘ n={len(no)} صافي {analyze(no).get('mean', 0):+.2f}%{tail}")
    return lines, verdict


def sanity_block(valid):
    """في ranging تُطبَّق strict فعليًا اليوم: الصفقات المسجّلة بعد تفعيل
    السياسة يجب أن تمر منها تقريبًا كلها، وإلا فشروط الاختبار تختلف عن البوت
    أو العيّنة من قبل التفعيل أو معنى الحقول تغيّر تاريخيًا."""
    g = [t for t in valid if t.get("market_regime") == "ranging"]
    passed, blocked, unknown = classify(g)
    known = len(passed) + len(blocked)
    lines = [SEP, "🧪 فحص سلامة (ranging: strict مطبّقة فعليًا اليوم)", SEP]
    if not known:
        return lines + [f"لا صفقات ranging قابلة للتقييم "
                        f"(مجهولة الحقول: {len(unknown)})."]
    lines.append(f"مرّ {len(passed)} من {known} ({len(passed) / known * 100:.0f}%) | "
                  f"مستبعدة بمجهول الحقول: {len(unknown)}")
    if unknown:
        lines.append("أسباب المجهول: " + _counted(
            [t["_unknown"] for t in unknown], UNKNOWN_LABELS))
    if known < MIN_N:
        lines.append(f"⚪ عيّنة سلامة صغيرة ({known}/{MIN_N}) — النسبة إرشادية فقط.")
    elif len(passed) / known < 0.9:
        lines.append("ملاحظة: النسبة أقل من 90% — صفقات قبل تفعيل سياسة strict، "
                     "أو شروط الاختبار تختلف عن البوت، أو معنى htf_aligned تغيّر. "
                     "تحقق قبل الاعتماد على النتائج أعلاه.")
    return lines


# ---------------------------------------------------------------- التشغيل
def parse_since(s):
    """--since بساعة حائط opened_at نفسها (المقارنة حائط بحائط)."""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt)
        except (TypeError, ValueError):
            continue
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--regime", choices=bt.REGIMES, default="trending_up")
    ap.add_argument("--since", default=None,
                    help="فقط الصفقات المفتوحة بعد هذا الوقت 'YYYY-MM-DD HH:MM:SS'")
    args = ap.parse_args(argv)
    since = parse_since(args.since) if args.since else None
    if args.since and since is None:
        print("❌ صيغة --since غير صحيحة، المطلوب: 'YYYY-MM-DD HH:MM:SS' أو 'YYYY-MM-DD'",
              file=sys.stderr)
        return 2

    try:
        trades, notes = bt.load_all_trades()
    except bt.DataError as e:
        print(f"❌ {bt._redact_secrets(e)}", file=sys.stderr)
        return 1
    print("📥 مصدر البيانات: Gist (النشط + كل الأرشيف)")
    for n in notes:
        print(f"   - {n}")
    print(f"   إجمالي المحمَّل بعد إزالة التكرار: {len(trades)} صفقة")

    valid, skipped = prep(trades, since)
    group = [t for t in valid if t.get("market_regime") == args.regime]
    other = len(valid) - len(group)
    print(f"   قابلة للحساب: {len(valid)} | في {args.regime}: {len(group)}")
    if skipped or other:
        counts = dict(skipped)
        if other:
            counts["other_regime"] = other
        print("   مستبعدة/خارج النطاق (معدودة بالسبب): " + " | ".join(
            f"{EXCLUSION_LABELS.get(k, k)}: {v}"
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    if not group:
        print(f"❌ لا توجد صفقات قابلة للحساب في نظام {args.regime}.",
              file=sys.stderr)
        return 1

    verdicts = {}
    out = []
    for ttype in bt.TYPES:
        sub = [t for t in group if t["type"] == ttype]
        if not sub:
            continue
        lines, v = type_block(f"{bt.TYPE_SHORT[ttype]} × {args.regime}", sub,
                              with_conditions=True)
        out.append("\n".join(lines))
        verdicts[ttype] = v
    lines, v = type_block(f"📊 كل الأنواع × {args.regime}", group,
                          with_conditions=True)
    out.append("\n".join(lines))
    verdicts["ALL"] = v

    summary = [SEP, "🏁 الخلاصة", SEP]
    for k, v in verdicts.items():
        name = "الكل" if k == "ALL" else bt.TYPE_SHORT[k]
        if v is None:
            summary.append(f"{name}: لا مقارنة")
        else:
            ic, diff, stable = v
            note = {"🟢": "strict يحسّن بثقة 95%", "🔴": "strict يضر بثقة 95%",
                    "🟡": "غير حاسم", "⚪": "عيّنة صغيرة"}[ic]
            stable_text = {True: "ثبات ✔", False: "ثبات ✘",
                           None: "ثبات غير محسوم"}[stable]
            summary.append(f"{name}: {ic} الفرق {diff:+.2f}% — {note} | {stable_text}")
    summary += ["",
                "كيف تقرأها: 🟢 مع ثبات ✔ ومع طرفين كل منهما n ≥ "
                f"{MIN_SIDE} = مرشّحة لتسجيل strict_pass على الصفقات الجديدة ثم التطبيق لاحقًا.",
                "أي نتيجة أخرى = لا تغيّر السياسة بناءً على هذا الاختبار وحده.",
                "تحذير: اختبرنا عدة أنواع وشروط، وبعض الفروق ستظهر بالصدفة."]
    if bt.LOAD_PARTIAL:
        summary.append("⚠️ هذه النتائج ناقصة (ALLOW_PARTIAL=1) وسيخرج التشغيل برمز فاشل.")
    out.append("\n".join(summary))
    out.append("\n".join(sanity_block(valid)))
    print("\n\n".join(out))
    return 1 if bt.LOAD_PARTIAL else 0


if __name__ == "__main__":
    sys.exit(main())
