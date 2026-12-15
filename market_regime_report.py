"""
market_regime_report.py
========================
يحمّل الأرشيف الكامل للصفقات المغلقة (الملف النشط closed_trades.json + كل ملفات
الأرشيف عبر archive_gists_chain.json -- أبدًا Gist واحد أو الملف النشط فقط)،
ويصنّف الصفقات التي تملك حقل market_regime (trending_up / trending_down / ranging)
حسب حالة السوق العام وقت فتح كل صفقة -- إجمالاً ولكل نوع إشارة (رسمية/مبكرة/انفجار/تجريبية).

منطق الربح/الخسارة الصافي موحّد عبر pnl.py (يدمج الإغلاق الجزئي مرجّحًا
بنسبته ثم يخصم TRADING_FEE_PCT)، والتصنيف فوز/خسارة/محايد حسب
BREAKEVEN_BAND_PCT (نفس الثوابت المستوردة من scanner.py).

ضمانات القراءة (الأحوط):
- المحتوى المقتطع (truncated) يُجلب كاملًا من raw_url بترويسة التفويض،
  ويُتحقق من حجمه مقابل الحجم المعلن. ملف موجود لكنه فارغ/تالف/ليس قائمة
  صفقات يوقف التقرير برمز خروج فاشل، ولا يُعامل كأنه فارغ فيخرج تقرير
  «صفر صفقة» ناجحًا فوق بيانات لم تُقرأ.
- سلسلة الأرشيف موجودة لكنها تالفة أو ليست قائمة معرفات نصية: إيقاف صريح.
  غيابها مع وجود ملفات أرشيف في الـGist الرئيسي لا يُهمل تلك الأرشيفات.
- لا احتساب مزدوج: تُزال النسخ المكررة بمعرف trade_id الثابت إن وُجد،
  وإلا ببصمة المحتوى الكاملة (نفس منطق _dedupe_trades في القلب)، فتداخل
  السجل النشط مع الأرشيف عند التدوير لا يضخّم العيّنة.
- الصفقات الموسومة market_regime_backfilled (عُبّئ نظامها بأثر رجعي) تُحتسب
  كما هي — هذا غرض التعبئة — لكن عددها يُعلن في التقرير تمييزًا لها.
- أسباب الإغلاق الجديدة BE_EXIT (إغلاق عند التعادل) وPROFIT_LOCK_EXIT
  (إغلاق عند وقف قفل الربح) تُعرض بالعربية في تفصيل أسباب الإغلاق.

رموز الخروج: 0 نجاح، 1 فشل جلب/قراءة البيانات، 2 إعداد ناقص (أسرار غائبة).
تشغيل: GIST_TOKEN و GIST_ID لازم يكونوا معرّفين.
    python3 market_regime_report.py
"""

import hashlib
import json
import os
import re
import sys

import scanner
from pnl import net_pnl_pct as _shared_net_pnl

TYPE_LABELS = {
    "official": "🔴 رسمية",
    "early": "🔵 مبكرة",
    "breakout": "🟠 انفجار",
    "experimental": "🟣 تجريبية",
}
REGIME_LABELS = {
    "trending_up": "📈 صاعد (trending_up)",
    "trending_down": "📉 نازل (trending_down)",
    "ranging": "➖ عرضي (ranging)",
}
REASON_LABELS = {
    "TP1": "هدف أول (TP1)",
    "TP2": "هدف ثانٍ (TP2)",
    "SL": "وقف خسارة (SL)",
    "SL_TRAIL": "وقف متتبّع بعد الجزئي (SL_TRAIL)",
    "BE_EXIT": "إغلاق عند التعادل (BE_EXIT)",
    "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح (PROFIT_LOCK_EXIT)",
    "REGIME_EXIT": "خروج احترازي لانقلاب السوق (REGIME_EXIT)",
    "REVERSAL_EXIT": "خروج لحارس الانعكاس (REVERSAL_EXIT)",
    "EXPIRED": "انتهاء صلاحية المراقبة (EXPIRED)",
}

_ARCHIVE_NAME_RE = re.compile(r"^" + re.escape(scanner.ARCHIVE_PREFIX) + r"\d+\.json$")


class ReportDataError(Exception):
    """بيانات موجودة لكن لا يمكن قراءتها كاملة وسليمة — لا تقرير فوقها."""


def _redact(value):
    """تنقية الأسرار من أي نص قبل طباعته (نفس دالة القلب إن توفرت)."""
    fn = getattr(scanner, "_redact_secrets", None)
    if callable(fn):
        return fn(value)
    text = "" if value is None else str(value)
    for name, secret in os.environ.items():
        if secret and len(secret) >= 8 and re.search(
                r"(TOKEN|SECRET|PASSWORD|API[_-]?KEY)", name, re.IGNORECASE):
            text = text.replace(secret, "[محجوب]")
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact(exc)}"


def get_full_content(file_meta, filename=""):
    """يرجع المحتوى الكامل لملف Gist، ويتجاوز حالة truncated عبر raw_url عند الحاجة.
    أي تعذّر للقراءة الكاملة يرفع ReportDataError؛ لا يرجع محتوى جزئيًا أبدًا."""
    if not isinstance(file_meta, dict):
        raise ReportDataError(f"{filename}: بيانات الملف غير صالحة")
    content = file_meta.get("content")
    size = file_meta.get("size") or 0
    if not isinstance(size, (int, float)) or isinstance(size, bool) or size < 0:
        size = 0
    if not file_meta.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not file_meta.get("truncated") and content is None and size == 0:
        return ""
    raw_url = file_meta.get("raw_url")
    if not raw_url:
        raise ReportDataError(f"{filename}: المحتوى مقتطع/غير صالح ولا يوجد raw_url")
    headers = scanner._gist_headers() if callable(getattr(scanner, "_gist_headers", None)) else None
    try:
        r = scanner.requests.get(raw_url, headers=headers, timeout=30)
        r.raise_for_status()
        r.encoding = "utf-8"
        text = r.text
    except Exception as e:
        raise ReportDataError(
            f"{filename}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise ReportDataError(f"{filename}: المحتوى المجلوب من raw_url أقصر من الحجم المعلن")
    return text


def load_json_file(files_dict, filename, default):
    """قيمة ملف JSON من قاموس ملفات Gist. الغائب فعلًا يرجع default؛ الموجود
    الفارغ أو التالف يرفع ReportDataError ولا يتنكّر في صورة «لا بيانات»."""
    meta = files_dict.get(filename)
    if meta is None:
        return default
    content = get_full_content(meta, filename)
    if not content.strip():
        raise ReportDataError(f"{filename}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        return json.loads(content)
    except Exception as e:
        raise ReportDataError(f"{filename}: محتوى JSON تالف: {_safe_error(e)}") from e


def _load_trade_list(files_dict, filename):
    """قائمة صفقات من ملف؛ الغائب قائمة فارغة، وأي شكل آخر غير قائمة قواميس خطأ صريح."""
    data = load_json_file(files_dict, filename, [])
    if not isinstance(data, list) or any(not isinstance(t, dict) for t in data):
        raise ReportDataError(f"{filename}: المحتوى ليس قائمة صفقات صالحة")
    return data


def _read_chain(main_files):
    """سلسلة معرفات Gists الأرشيف. غائبة مع أرشيفات في الرئيسي: يُدرج الرئيسي
    كي لا تُهمل؛ موجودة تالفة أو بعناصر غير نصية: ReportDataError."""
    chain = []
    if scanner.ARCHIVE_CHAIN_FILE in main_files:
        chain = load_json_file(main_files, scanner.ARCHIVE_CHAIN_FILE, [])
        if not isinstance(chain, list) or any(
                not isinstance(g, str) or not g for g in chain):
            raise ReportDataError(
                f"{scanner.ARCHIVE_CHAIN_FILE}: ليست قائمة معرفات نصية صالحة")
    # كما في _read_archive_chain بالقلب: أرشيفات الرئيسي لا تُهمل أبدًا ولو
    # وُجدت سلسلة لا تذكره (حالة ما قبل السلسلة أو سلسلة فارغة).
    if any(_ARCHIVE_NAME_RE.match(fn) for fn in main_files) \
            and scanner.GIST_ID not in chain:
        chain = [scanner.GIST_ID] + chain
    return chain


def _trade_fingerprint(t):
    try:
        raw = json.dumps(t, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = repr(sorted(t.items()))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def dedupe_trades(trades):
    """إزالة التكرار بـ trade_id الثابت إن وُجد، وإلا ببصمة المحتوى الكاملة.
    صفقتان مختلفتان بلا معرف لا تُحذف إحداهما إلا بتطابق كل الحقول."""
    seen, out = set(), []
    for t in trades:
        if not isinstance(t, dict):
            continue
        trade_id = t.get("trade_id")
        key = ("id", trade_id) if isinstance(trade_id, str) and trade_id \
            else ("fp", _trade_fingerprint(t))
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def load_full_archive():
    """يحمّل السجل النشط + كل ملفات الأرشيف عبر السلسلة الكاملة، بلا تكرار.
    يرفع ReportDataError/استثناء الجلب عند أي فشل جزئي بدل تقرير ناقص صامت."""
    main_files = scanner._gist_get_all_files()
    if not isinstance(main_files, dict) or not main_files:
        raise ReportDataError("تعذّر جلب ملفات الـGist الرئيسي أو جاءت فارغة")

    all_trades = list(_load_trade_list(main_files, scanner.CLOSED_GIST_FILE))

    seen_gist_ids = set()
    for gist_id in _read_chain(main_files):
        if gist_id in seen_gist_ids:
            continue
        seen_gist_ids.add(gist_id)
        archive_files = main_files if gist_id == scanner.GIST_ID \
            else scanner._gist_get_all_files_for(gist_id)
        if not isinstance(archive_files, dict) or not archive_files:
            raise ReportDataError(f"تعذّر جلب ملفات Gist الأرشيف {gist_id}")
        for fn in sorted(f for f in archive_files if _ARCHIVE_NAME_RE.match(f)):
            all_trades.extend(_load_trade_list(archive_files, fn))

    return dedupe_trades(all_trades)


def net_pnl_pct(t):
    # الحساب الموحّد (يدمج الإغلاق الجزئي إن وُجد) — انظر pnl.py
    return _shared_net_pnl(t, scanner.TRADING_FEE_PCT)


def classify(pnl):
    """win/loss حسب نطاق التعادل، neutral داخله، وunknown لما لا يمكن حسابه
    (لا يُخلط المجهول بالمحايد فيُخفي نقص البيانات)."""
    if pnl is None:
        return "unknown"
    if pnl > scanner.BREAKEVEN_BAND_PCT:
        return "win"
    if pnl < -scanner.BREAKEVEN_BAND_PCT:
        return "loss"
    return "neutral"


def summarize(trades):
    """dict فيه: العدد، نجاح%، متوسط ربح/خسارة، صافي/صفقة، الصافي الإجمالي، PF.
    الصافي الإجمالي وصافي/صفقة وPF تُحسب من كل النتائج القابلة للحساب
    (بما فيها المحايدة داخل نطاق التعادل) بنفس تعريف compute_stats في القلب:
    PF = مجموع النتائج الموجبة / |مجموع السالبة|. سابقًا كانت المحايدة
    تُستبعد من المجاميع وتُحسب المجهولة محايدة، فتنحرف الأرقام."""
    n = len(trades)
    if n == 0:
        return None
    wins, losses, neutral, unknown = [], [], 0, 0
    pnls = []
    for t in trades:
        pnl = net_pnl_pct(t)
        outcome = classify(pnl)
        if outcome == "unknown":
            unknown += 1
            continue
        pnls.append(pnl)
        if outcome == "win":
            wins.append(pnl)
        elif outcome == "loss":
            losses.append(pnl)
        else:
            neutral += 1

    gains = sum(p for p in pnls if p > 0)
    losses_sum = sum(-p for p in pnls if p < 0)
    return {
        "n": n,
        "computable": len(pnls),
        "wins": len(wins),
        "losses": len(losses),
        "neutral": neutral,
        "unknown": unknown,
        "avg_win": (sum(wins) / len(wins)) if wins else None,
        "avg_loss": (sum(losses) / len(losses)) if losses else None,
        "success_rate": (len(wins) / (len(wins) + len(losses)) * 100)
                        if (wins or losses) else None,
        "net_per_trade": (sum(pnls) / len(pnls)) if pnls else None,
        "total_net": sum(pnls) if pnls else None,
        "pf": (gains / losses_sum) if losses_sum > 0
              else (float("inf") if gains > 0 else None),
    }


def format_summary(s):
    if s is None or s["n"] < 5:
        n = s["n"] if s else 0
        return f"⚪ عيّنة صغيرة جدًا ({n} صفقة) — لا حكم"
    pf_txt = f"{s['pf']:.2f}" if s["pf"] not in (None, float("inf")) else ("∞" if s["pf"] == float("inf") else "—")
    succ = f"{s['success_rate']:.1f}%" if s["success_rate"] is not None else "—"
    net = f"{s['net_per_trade']:+.2f}%" if s["net_per_trade"] is not None else "—"
    total = f"{s['total_net']:+.2f}%" if s["total_net"] is not None else "—"
    avg_w = f"{s['avg_win']:+.2f}%" if s["avg_win"] is not None else "—"
    avg_l = f"{s['avg_loss']:+.2f}%" if s["avg_loss"] is not None else "—"
    extra = f" | غير قابلة للحساب {s['unknown']}" if s.get("unknown") else ""
    return (f"{s['n']} صفقة | نجاح {succ} | صافي/صفقة {net} | الصافي الإجمالي {total} | "
            f"PF {pf_txt} | متوسط ربح {avg_w} / خسارة {avg_l} | محايدة {s['neutral']}{extra}")


def reason_breakdown(trades):
    """عدد الصفقات حسب سبب الإغلاق، بأسماء عربية تشمل BE_EXIT وPROFIT_LOCK_EXIT."""
    counts = {}
    for t in trades:
        reason = t.get("closed_reason") or "UNKNOWN"
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def main():
    missing = [name for name in ("GIST_TOKEN", "GIST_ID") if not os.environ.get(name)]
    if missing:
        print(f"❌ متغيرات بيئة مطلوبة مفقودة: {', '.join(missing)}", file=sys.stderr)
        return 2

    print("📥 تحميل الأرشيف الكامل (الملف النشط + كل ملفات الأرشيف) ...")
    try:
        all_trades = load_full_archive()
    except Exception as e:
        print(f"❌ فشل تحميل الأرشيف كاملًا — لا تقرير فوق بيانات ناقصة: {_safe_error(e)}",
              file=sys.stderr)
        return 1
    print(f"✅ {len(all_trades)} صفقة إجمالاً (بعد إزالة أي تكرار بـ trade_id)")

    eligible = [t for t in all_trades if t.get("market_regime") in REGIME_LABELS]
    backfilled = sum(1 for t in eligible if t.get("market_regime_backfilled") is True)
    unknown_type = sum(1 for t in eligible if t.get("type") not in TYPE_LABELS)
    print(f"📋 {len(eligible)} صفقة تملك market_regime (من أصل {len(all_trades)})")
    if backfilled:
        print(f"↩️ منها {backfilled} موسومة market_regime_backfilled "
              f"(عُبّئ نظام سوقها بأثر رجعي)")
    if unknown_type:
        print(f"⚠️ منها {unknown_type} بنوع إشارة غير معروف/غائب: تدخل في إجمالي "
              f"النظام ولا تظهر في تفصيل الأنواع")
    print()

    print("═" * 45)
    print("📊 حسب نظام السوق -- كل الأنواع مجتمعة")
    print("═" * 45)
    for regime, label in REGIME_LABELS.items():
        subset = [t for t in eligible if t.get("market_regime") == regime]
        print(f"{label}: {format_summary(summarize(subset))}")

    print()
    print("═" * 45)
    print("📊 تفصيل حسب نوع الإشارة × نظام السوق")
    print("═" * 45)
    for ttype, tlabel in TYPE_LABELS.items():
        type_trades = [t for t in eligible if t.get("type") == ttype]
        print(f"\n{tlabel} -- إجمالي {len(type_trades)} صفقة مؤهلة")
        for regime, rlabel in REGIME_LABELS.items():
            subset = [t for t in type_trades if t.get("market_regime") == regime]
            print(f"   {rlabel}: {format_summary(summarize(subset))}")

    print()
    print("═" * 45)
    print("📊 أسباب إغلاق الصفقات المؤهلة")
    print("═" * 45)
    for reason, count in sorted(reason_breakdown(eligible).items(),
                                 key=lambda kv: (-kv[1], str(kv[0]))):
        print(f"   {REASON_LABELS.get(reason, f'غير معروف ({reason})')}: {count}")

    print("\n" + "═" * 45)
    print("ملاحظة: PF والصافي محسوبان من النسب المئوية للصفقة (وليس من مبالغ $)، "
          "بافتراض حجم متساوٍ تقريبي لكل صفقة -- تقريبي وليس دقيقًا 100%. "
          "نسبة النجاح من الصفقات الحاسمة فقط (خارج نطاق التعادل).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
