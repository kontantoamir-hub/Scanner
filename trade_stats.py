#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
trade_stats.py  (نسخة موحّدة)
=============================
تقرير واحد يدمج:
  (أ) تقرير الربحية (كان في pnl_report.py): متوسط الربح/الخسارة، نسبة النجاح مقابل نسبة
      التعادل، الصافي المتوقع لكل صفقة مع هامش ثقة 95%، Profit Factor، الحكم، "وضعية البوت".
  (ب) التفصيل حسب المؤشرات/العوامل (كان في trade_stats.py) — لكن كل سطر تفصيلي الآن يعرض
      "صافي/صفقة" بعد الرسوم وليس نسبة النجاح فقط، وأي مجموعة أقل من MIN_TRADES_FOR_VERDICT
      صفقة تُعلَّم بـ ⚪ عيّنة صغيرة بدل عرض نسبة قد تكون ضجيجًا.

كل الأرقام تُقرأ من لقطة واحدة (السجل النشط + كل الأرشيف عبر archive_gists_chain.json).
للقراءة والعرض فقط — لا يعدّل شيئًا في scanner.py أو في الـ Gist.

المتغيرات المطلوبة (نفس Secrets):
    GIST_TOKEN, GIST_ID
اختياري:
    TELEGRAM_TOKEN, TELEGRAM_CHAT_ID   إرسال التقرير عبر تيليجرام (رسالة لكل قسم)
    TRADING_FEE_PCT                    الرسوم (دخول+خروج)، افتراضي 0.2
    BREAKEVEN_BAND_PCT                 نطاق التعادل حول الصفر، افتراضي 0.1
    MIN_TRADES_FOR_VERDICT             أقل عدد صفقات لإصدار حكم، افتراضي 30
    ALLOW_PARTIAL                      لو 1: يكمل حتى لو فشل جلب Gist أرشيف (افتراضي 0 = يتوقف)
    HISTORY_MAX                        عدد التعديلات المفحوصة في وضع --history (افتراضي 60)

وضع فحص التاريخ:  python trade_stats.py --history  (يطبع عدد الصفقات في كل تعديل للـ Gist)
"""

import os
import re
import sys
import json
import math
import statistics
import datetime as dt

import requests

from pnl import net_pnl_pct

# ---------------------------------------------------------------- تنقية الأسرار
_SECRET_ENV_RE = re.compile(
    r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|PRIVATE[_-]?KEY)", re.I)


def _redact_secrets(value):
    """يحجب أي سرّ معروف القيمة أو بصيغة معروفة من أي نص قبل طباعته/إرساله."""
    text = str(value)
    values = {os.environ.get(n) for n in ("TELEGRAM_TOKEN", "GIST_TOKEN")}
    values |= {v for n, v in os.environ.items()
               if v and len(v) >= 8 and _SECRET_ENV_RE.search(n)}
    for secret in sorted((v for v in values if v and len(str(v)) >= 8),
                         key=lambda v: len(str(v)), reverse=True):
        text = text.replace(str(secret), "[محجوب]")
    text = re.sub(r"(api\.telegram\.org/bot)[^/\s'\"]+", r"\1[محجوب]", text)
    text = re.sub(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b", "[محجوب]", text)
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
                  "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    text = re.sub(r"(?i)\b((?:access_token|auth_token|api_key|apikey|token|secret|password)=)"
                  r"[^&\s'\"]+", r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


def _env_float(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        val = None
    if val is None or not math.isfinite(val) or not (minimum <= val <= maximum):
        print(f"⚠️ إعداد بيئة غير صالح {name} — استُخدم الافتراضي {default}")
        return float(default)
    return val


def _env_int(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        val = int(str(raw).strip(), 10)
    except (TypeError, ValueError):
        val = None
    if val is None or not (minimum <= val <= maximum):
        print(f"⚠️ إعداد بيئة غير صالح {name} — استُخدم الافتراضي {default}")
        return int(default)
    return val


# ---------------------------------------------------------------- الإعدادات
GIST_TOKEN = os.environ.get("GIST_TOKEN")
GIST_ID = os.environ.get("GIST_ID")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

CLOSED_GIST_FILE = "closed_trades.json"
ARCHIVE_PREFIX = "closed_trades_archive_"
ARCHIVE_CHAIN_FILE = "archive_gists_chain.json"
ARCHIVE_INDEX_FILE = "archive_index.json"
OPEN_POSITIONS_GIST_FILE = "open_positions.json"

# قيم فاسدة/خارج المجال تعود للافتراضي مع تحذير، لا انهيار عند الاستيراد ولا
# عمولة سالبة أو نطاق تعادل سالب يقلب تصنيف الربح/الخسارة بصمت.
TRADING_FEE_PCT = _env_float("TRADING_FEE_PCT", 0.2, 0.0, 100.0)
BREAKEVEN_BAND_PCT = _env_float("BREAKEVEN_BAND_PCT", 0.1, 0.0, 100.0)
MIN_TRADES_FOR_VERDICT = _env_int("MIN_TRADES_FOR_VERDICT", 30, 1, 100000)
ALLOW_PARTIAL = os.environ.get("ALLOW_PARTIAL", "0").strip() == "1"

PNL_KEYS = ("net_pnl_pct", "pnl_pct", "profit_pct", "net_profit_pct",
            "realized_pnl_pct", "result_pct", "pnl_percent", "profit_percent")
ENTRY_KEYS = ("entry", "entry_price", "open_price", "buy_price")
EXIT_KEYS = ("exit_price", "close_price", "closed_price", "sell_price", "exit")

TYPES = [
    ("official", "🔴 رسمية"),
    ("early", "🔵 مبكرة"),
    ("breakout", "🟠 انفجار"),
    ("experimental", "🟣 تجريبية"),
]
TYPE_KEYS = {k for k, _ in TYPES}
TYPE_SHORT = {"official": "رسمية", "early": "مبكرة", "breakout": "انفجار", "experimental": "تجريبية"}

# أسباب الإغلاق كما يكتبها قلب البوت المصحح (scanner.py/paper_trading.py) بترجمتها؛
# سبب غير معروف يُعرض كما هو (لا يُخفى ولا يُخمَّن).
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

# الأنواع التي تُحسب لها الأعلام الخام (squeeze/accumulation/...) وتفصيل "بدون مؤشر إضافي"
RAW_TYPES = ("official", "early")

INDICATOR_KEYS = ["squeeze", "accumulation", "divergence", "momentum", "extended"]
INDICATOR_LABELS = {
    "squeeze": "انضغاط تقلب (Squeeze)",
    "accumulation": "تراكم صامت (Accumulation)",
    "divergence": "دايفرجنس (Divergence)",
    "momentum": "زخم (Momentum)",
    "extended": "امتداد زائد (Overextension)",
}

BREAKOUT_FACTOR_KEYS = ["trend_support", "macd_bull", "rsi_ok"]
BREAKOUT_FACTOR_LABELS = {
    "trend_support": "دعم اتجاه EMA7/14",
    "macd_bull": "MACD إيجابي",
    "rsi_ok": "RSI في نطاق صحي",
}

EXPERIMENTAL_FACTOR_KEYS = ["trend_support", "volume_confirm", "mfi_bullish"]
EXPERIMENTAL_FACTOR_LABELS = {
    "trend_support": "دعم اتجاه EMA7/14",
    "volume_confirm": "تأكيد حجم + OBV",
    "mfi_bullish": "تدفق أموال صاعد (MFI)",
}

EARLY_FACTOR_KEYS = ["accumulation", "divergence", "momentum", "squeeze"]
EARLY_FACTOR_LABELS = {
    "accumulation": "تراكم صامت (Accumulation)",
    "divergence": "دايفرجنس (Divergence)",
    "momentum": "زخم (Momentum)",
    "squeeze": "انضغاط تقلب (Squeeze)",
}
EARLY_COMBO_LABELS = {1: "مؤشر واحد", 2: "مؤشرين", 3: "3 مؤشرات", 4: "4 مؤشرات"}

BASE_INDICATOR_KEYS = [
    "rsi_state", "macd_bull", "bb_state", "vol_confirm",
    "ranging", "near_resistance", "obv_confirm", "htf_aligned",
]
BASE_INDICATOR_LABELS = {
    "rsi_state": "RSI",
    "macd_bull": "MACD إيجابي",
    "bb_state": "بولينجر",
    "vol_confirm": "تأكيد الحجم",
    "ranging": "سوق عرضي (ADX منخفض)",
    "near_resistance": "قرب مقاومة",
    "obv_confirm": "تأكيد OBV",
    "htf_aligned": "توافق فريم أعلى",
}

SEP = "═" * 31
THIN = "─" * 31


# ---------------------------------------------------------------- تحميل البيانات
def _headers():
    return {"Authorization": f"token {GIST_TOKEN}", "Accept": "application/vnd.github+json"}


class DataError(RuntimeError):
    """بيانات مصدر تالفة/ناقصة: التقرير يتوقف بدل أرقام صامتة خاطئة."""


def _fetch_gist_files(gist_id):
    try:
        r = requests.get(f"https://api.github.com/gists/{gist_id}",
                         headers=_headers(), timeout=30)
        r.raise_for_status()
        files = r.json().get("files", {})
    except Exception as e:
        raise DataError(f"تعذّر جلب Gist {_short_id(gist_id)}: {_safe_error(e)}") from e
    if not isinstance(files, dict):
        raise DataError(f"رد Gist {_short_id(gist_id)} بلا قاموس ملفات صالح")
    return files


def _short_id(gist_id):
    gid = str(gist_id or "")
    return f"{gid[:8]}…" if len(gid) > 8 else gid


def _read_file_text(file_entry, filename):
    """المحتوى الكامل لملف Gist: المقتطع/الناقص عن الحجم المعلن يُجلب من raw_url،
    وأي تعذّر يرفع DataError — لا محتوى جزئي ولا فارغ يُعامل كأنه «لا صفقات»."""
    if not isinstance(file_entry, dict):
        raise DataError(f"{filename}: بيانات الملف غير صالحة")
    content = file_entry.get("content")
    size = file_entry.get("size")
    size = size if isinstance(size, (int, float)) and not isinstance(size, bool) and size >= 0 else 0
    if not file_entry.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not file_entry.get("truncated") and content is None and size == 0:
        return ""
    raw_url = file_entry.get("raw_url")
    if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
        raise DataError(f"{filename}: المحتوى مقتطع/غير صالح ولا يوجد raw_url آمن")
    try:
        rr = requests.get(raw_url, headers=_headers(), timeout=30)
        rr.raise_for_status()
        rr.encoding = "utf-8"
        text = rr.text
    except Exception as e:
        raise DataError(f"{filename}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise DataError(f"{filename}: المحتوى المجلوب أقصر من الحجم المعلن")
    return text


def _read_json_file(file_entry, filename):
    text = _read_file_text(file_entry, filename)
    if not text.strip():
        raise DataError(f"{filename}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        return json.loads(text)
    except Exception as e:
        raise DataError(f"{filename}: محتوى JSON تالف: {_safe_error(e)}") from e


def _read_trade_list(file_entry, filename):
    data = _read_json_file(file_entry, filename)
    if not isinstance(data, list):
        raise DataError(f"{filename}: المحتوى ليس قائمة صفقات")
    if any(not isinstance(t, dict) for t in data):
        raise DataError(f"{filename}: عناصر القائمة ليست صفقات صالحة")
    return data


def _archive_names(files):
    return sorted(fn for fn in files if fn.startswith(ARCHIVE_PREFIX))


def _find_archive_gist_ids(main_files):
    """يرجع (المعرفات مرتبة بلا تكرار، المشاكل). سلسلة/فهرس موجود لكن تالف مشكلة
    صريحة لا تُبتلع: ابتلاعها يعني أرشيفًا مفقودًا وأرقامًا منحازة بصمت."""
    ids, problems = [], []
    if ARCHIVE_CHAIN_FILE in main_files:
        try:
            chain = _read_json_file(main_files[ARCHIVE_CHAIN_FILE], ARCHIVE_CHAIN_FILE)
            if not isinstance(chain, list) or any(
                    not isinstance(x, str) or not x for x in chain):
                raise DataError(f"{ARCHIVE_CHAIN_FILE}: ليس قائمة معرفات صالحة")
            ids.extend(chain)
        except Exception as e:
            problems.append(_safe_error(e) if not isinstance(e, DataError) else str(e))
    if ARCHIVE_INDEX_FILE in main_files:
        try:
            index = _read_json_file(main_files[ARCHIVE_INDEX_FILE], ARCHIVE_INDEX_FILE)
            if not isinstance(index, dict):
                raise DataError(f"{ARCHIVE_INDEX_FILE}: ليس قاموسًا")
            ids.extend(str(k) for k in index.keys() if k)
        except Exception as e:
            problems.append(_safe_error(e) if not isinstance(e, DataError) else str(e))
    seen, ordered = set(), []
    for gid in ids:
        if gid not in seen:
            seen.add(gid)
            ordered.append(gid)
    return ordered, problems


def _trade_key(t):
    trade_id = t.get("trade_id")
    if isinstance(trade_id, str) and trade_id:
        return ("id", trade_id)
    return ("fp", json.dumps(t, sort_keys=True, ensure_ascii=False, default=str))


def _richness(t):
    return sum(1 for v in t.values() if v is not None and v != "")


def _dedupe(trades):
    """لا احتساب مزدوج بين النشط والأرشيف: الهوية trade_id الثابت إن وُجد، وإلا
    بصمة المحتوى الكاملة للقديم بلا معرف. عند تكرار المعرف تُبقى النسخة الأغنى
    بالحقول (قد تحمل وسم تعديل بأثر رجعي)، وعند التعادل الأخيرة (النشط يُقرأ أخيرًا)."""
    pos, out = {}, []
    for t in trades:
        key = _trade_key(t)
        if key in pos:
            idx = pos[key]
            if _richness(t) >= _richness(out[idx]):
                out[idx] = t
            continue
        pos[key] = len(out)
        out.append(t)
    return out, len(trades) - len(out)


def load_closed_trades():
    """السجل النشط + كل ملفات الأرشيف في لقطة واحدة من الـGist الرئيسي.
    يرجع (الصفقات، ملاحظات، عدد المفتوحة من اللقطة نفسها أو None إن تعذّر معرفته).
    أي جزء تالف/مفقود يوقف التقرير إلا مع ALLOW_PARTIAL=1 فيُصرَّح بالنقص."""
    if not GIST_TOKEN or not GIST_ID:
        raise DataError("GIST_TOKEN أو GIST_ID غير موجودين في متغيرات البيئة.")

    main_files = _fetch_gist_files(GIST_ID)
    if CLOSED_GIST_FILE not in main_files:
        raise DataError(f"لم يتم العثور على '{CLOSED_GIST_FILE}' داخل الـ Gist. "
                        f"الملفات المتوفرة: {sorted(main_files.keys())[:20]}")

    all_trades, problems, notes = [], [], []

    for name in _archive_names(main_files):
        try:
            part = _read_trade_list(main_files[name], name)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
            continue
        notes.append(f"[الرئيسي] {name}: {len(part)} صفقة")
        all_trades.extend(part)

    archive_ids, chain_problems = _find_archive_gist_ids(main_files)
    problems.extend(chain_problems)
    notes.append(f"عدد Gists الأرشيف في السلسلة: {len(archive_ids)}")
    for aid in archive_ids:
        if aid == GIST_ID:
            continue
        try:
            files = _fetch_gist_files(aid)
            names = _archive_names(files)
            if not names:
                raise DataError(f"Gist أرشيف {_short_id(aid)} بلا أي ملف أرشيف")
            count = 0
            for name in names:
                part = _read_trade_list(files[name], name)
                count += len(part)
                all_trades.extend(part)
            notes.append(f"[أرشيف {_short_id(aid)}] {count} صفقة")
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))

    # النشط والمفتوحة من اللقطة نفسها: لا إعادة جلب قد ترى حالة أحدث/أقدم.
    active = _read_trade_list(main_files[CLOSED_GIST_FILE], CLOSED_GIST_FILE)
    notes.append(f"{CLOSED_GIST_FILE} (النشط): {len(active)} صفقة")
    all_trades.extend(active)

    open_count = None
    if OPEN_POSITIONS_GIST_FILE in main_files:
        try:
            open_count = len(_read_trade_list(
                main_files[OPEN_POSITIONS_GIST_FILE], OPEN_POSITIONS_GIST_FILE))
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
    else:
        notes.append(f"{OPEN_POSITIONS_GIST_FILE} غير موجود — عدد المفتوحة غير معروف")

    if problems:
        msg = "⚠️ فشل جلب/قراءة جزء من البيانات:\n   - " + "\n   - ".join(problems)
        if ALLOW_PARTIAL:
            print(msg + "\n   (ALLOW_PARTIAL=1 → سيكمل بنتائج ناقصة مصرَّح بها)")
            notes.append("⚠️ النتائج ناقصة بسبب فشل قراءة بعض البيانات")
        else:
            raise DataError(msg + "\nتوقّف لتجنّب تقرير مضلّل. أعد المحاولة أو ضع ALLOW_PARTIAL=1.")

    all_trades, removed = _dedupe(all_trades)
    if removed:
        notes.append(f"تم حذف {removed} سجل مكرر (بهوية trade_id أو تطابق تام)")
    return all_trades, notes, open_count


def load_open_positions():
    """للتوافق فقط؛ main يستخدم عدد المفتوحة من لقطة load_closed_trades نفسها."""
    try:
        files = _fetch_gist_files(GIST_ID)
        if OPEN_POSITIONS_GIST_FILE not in files:
            return []
        return _read_trade_list(files[OPEN_POSITIONS_GIST_FILE], OPEN_POSITIONS_GIST_FILE)
    except Exception as e:
        print(f"⚠️ تعذّر جلب الصفقات المفتوحة حاليًا: {_safe_error(e)}")
        return []


# ---------------------------------------------------------------- الحسابات
def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        val = float(v)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _partial_valid(trade):
    """جزئي منفّذ فعلًا يحتاج سعرًا صالحًا ونسبة في (0,1)؛ غير ذلك النتيجة
    مجهولة (None) لا رقمًا محسوبًا بتجاهل الجزئي أو بافتراض نسبة."""
    if not trade.get("partial_done"):
        return True
    pe = _num(trade.get("partial_exit_price"))
    ratio = _num(trade.get("partial_ratio"))
    return bool(pe and pe > 0 and ratio is not None and 0 < ratio < 1)


def get_pnl(trade):
    """الصافي% مرجّحًا بالجزئي وناقص العمولة مرة واحدة. الحساب من الدخول/الخروج
    (عبر pnl.net_pnl_pct) هو المرجع لأنه متسق مع العمولة الحالية ويدمج الجزئي؛
    الحقول الجاهزة احتياط أخير فقط (قد تكون قديمة أو قبل الجزئي أو بعمولة أخرى).
    افتراض واجهة pnl.py الحالية: net_pnl_pct(trade, fee) يرجع None عند تعذّر
    الحساب ويدمج partial_exit_price/partial_ratio — ونتحقق من الجزئي قبل ندائه
    لأن نسخته الحالية تتجاهل جزئيًا بسعر فاسد وتفترض نسبة 0.5 عند غيابها."""
    if not isinstance(trade, dict) or not _partial_valid(trade):
        return None, None
    p = net_pnl_pct(trade, TRADING_FEE_PCT)
    if p is not None and math.isfinite(p):
        return p, "computed"
    entry = next((v for v in (_num(trade.get(k)) for k in ENTRY_KEYS) if v), None)
    exit_ = next((v for v in (_num(trade.get(k)) for k in EXIT_KEYS) if v), None)
    if entry and exit_ and entry > 0 and exit_ > 0 and not trade.get("partial_done"):
        return (exit_ / entry - 1) * 100 - TRADING_FEE_PCT, "computed"
    for key in PNL_KEYS:
        val = _num(trade.get(key))
        if val is not None:
            return val, f"field:{key}"
    return None, None


def has_pnl(trade):
    return get_pnl(trade)[0] is not None


def classify(trade):
    p, _ = get_pnl(trade)
    if p is None:
        return None
    if p > BREAKEVEN_BAND_PCT:
        return "win"
    if p < -BREAKEVEN_BAND_PCT:
        return "loss"
    return "flat"


def _t_crit_975(df):
    """قيمة t الحرجة 97.5% تقريبًا (أدق من 1.96 الثابتة للعيّنات الصغيرة)."""
    if df < 1:
        return 0.0
    table = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
             7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 12: 2.179, 15: 2.131,
             20: 2.086, 25: 2.060, 30: 2.042, 40: 2.021, 60: 2.000, 120: 1.980}
    if df in table:
        return table[df]
    lower = max(k for k in table if k < df) if df < 120 else 120
    return table[lower] if df < 120 else 1.96


def analyze(group):
    pnls, missing = [], 0
    for t in group:
        p, _ = get_pnl(t)
        if p is None:
            missing += 1
        else:
            pnls.append(p)

    n = len(pnls)
    res = {"total": len(group), "n": n, "missing": missing}
    if n == 0:
        return res

    wins = [p for p in pnls if p > BREAKEVEN_BAND_PCT]
    losses = [p for p in pnls if p < -BREAKEVEN_BAND_PCT]
    flat = n - len(wins) - len(losses)

    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    mean = sum(pnls) / n
    sd = statistics.stdev(pnls) if n >= 2 else 0.0
    se = sd / math.sqrt(n) if n >= 2 else 0.0

    # PF على كل الموجب مقابل كل السالب، لا على ما تجاوز نطاق التعادل فقط:
    # استبعاد صفقات التعادل الصغيرة الموجبة/السالبة كان ينفخ PF أو يصغّره.
    gross_win = sum(p for p in pnls if p > 0)
    gross_loss = abs(sum(p for p in pnls if p < 0))
    pf = (gross_win / gross_loss) if gross_loss > 0 else None
    be_wr = (abs(avg_loss) / (avg_win + abs(avg_loss)) * 100) if (wins and losses) else None

    res.update({
        "wins": len(wins), "losses": len(losses), "flat": flat,
        "avg_win": avg_win, "avg_loss": avg_loss,
        "win_rate": len(wins) / n * 100,
        "be_wr": be_wr,
        "mean": mean, "total_pnl": sum(pnls),
        "lo": mean - _t_crit_975(n - 1) * se, "hi": mean + _t_crit_975(n - 1) * se,
        "pf": pf,
    })
    return res


def verdict(r):
    n, mean = r["n"], r["mean"]
    if n < MIN_TRADES_FOR_VERDICT:
        lean = "إيجابي" if mean > 0 else ("سلبي" if mean < 0 else "محايد (صفر)")
        return f"⚪ عيّنة صغيرة ({n}/{MIN_TRADES_FOR_VERDICT}) — لا حكم بعد، الاتجاه الأولي {lean}"
    if r["lo"] > 0:
        return "🟢 إيجابي (بثقة تقريبية 95%)"
    if r["hi"] < 0:
        return "🔴 سلبي (بثقة تقريبية 95%)"
    return "🟡 غير حاسم — هامش الثقة يشمل الصفر، يلزم صفقات أكثر"


def bot_status(r):
    """وضعية البوت من Profit Factor: (أيقونة، اسم)."""
    pf = r.get("pf")
    if pf is None:
        # لا أي نتيجة سالبة: ممتاز فقط إن وُجد ربح فعلي، وإلا تعادل/لا بيانات.
        if r.get("total_pnl", 0) > 1e-9:
            return "🟢🟢", "ممتاز (بدون خسائر)"
        return ("⚪", "تعادل (بلا ربح أو خسارة)") if r.get("n") else ("⚪", "لا بيانات كافية")
    if pf < 1:
        return "🔴", "خاسر"
    if pf == 1:
        return "⚪", "تعادل"
    if pf < 1.3:
        return "🟡", "رابح ضعيف"
    if pf <= 2:
        return "🟢", "رابح جيد"
    return "🟢🟢", "ممتاز"


def pf_text(r):
    if r.get("pf") is not None:
        return f"PF {r['pf']:.2f}"
    return "PF ∞" if r.get("total_pnl", 0) > 1e-9 else "PF —"


def status_line(r):
    icon, name = bot_status(r)
    txt = f"🤖 الوضعية: {icon} {name} ({pf_text(r)})"
    if r["n"] < MIN_TRADES_FOR_VERDICT:
        txt += " ⚪ لكن العيّنة صغيرة"
    return txt


# ---------------------------------------------------------------- بناء الأقسام
def overall_block(title, group):
    """قسم كامل لنوع (أو للكل): ربحية + وضعية + حكم. يرجع (الأسطر، نتيجة التحليل)."""
    r = analyze(group)
    lines = [SEP, f"{title} — {r['total']} صفقة", SEP]
    if r["missing"]:
        lines.append(f"⚠️ {r['missing']} صفقة بدون بيانات ربح/خسارة (استُبعدت من الحساب)")
    if r["n"] == 0:
        lines.append("لا توجد بيانات ربح/خسارة قابلة للحساب.")
        return lines, r

    lines.append(status_line(r))
    if r["wins"]:
        lines.append(f"رابحة {r['wins']} | متوسط {r['avg_win']:+.2f}%")
    else:
        lines.append("رابحة 0")
    if r["losses"]:
        lines.append(f"خاسرة {r['losses']} | متوسط {r['avg_loss']:+.2f}%")
    else:
        lines.append("خاسرة 0")
    if r["flat"]:
        lines.append(f"تعادل (±{BREAKEVEN_BAND_PCT}%) {r['flat']}")
    lines.append(f"نجاح فعلي {r['win_rate']:.1f}%" +
                 (f" | مطلوب للتعادل {r['be_wr']:.1f}%" if r["be_wr"] is not None else ""))
    lines.append(f"صافي/صفقة {r['mean']:+.2f}% (95%: {r['lo']:+.2f}% إلى {r['hi']:+.2f}%)")
    lines.append(f"الصافي الإجمالي {r['total_pnl']:+.2f}%")
    lines.append(f"الحكم: {verdict(r)}")
    return lines, r


def group_line(label, subset):
    """سطر تفصيلي لمجموعة فرعية. أقل من MIN_TRADES_FOR_VERDICT => ⚪ عيّنة صغيرة."""
    r = analyze(subset)
    if r["n"] == 0:
        return None
    if r["n"] < MIN_TRADES_FOR_VERDICT:
        return (f"{label}: {r['n']} ⚪ عيّنة صغيرة (رابحة {r['wins']} / "
                f"خاسرة {r['losses']} / تعادل {r['flat']})")
    if r["lo"] > 0:
        icon = "🟢"
    elif r["hi"] < 0:
        icon = "🔴"
    else:
        icon = "🟡"
    return f"{label}: {r['n']} | نجاح {r['win_rate']:.0f}% | صافي {r['mean']:+.2f}% {icon}"


def base_state_label(key, value):
    if isinstance(value, bool) and key in ("rsi_state", "bb_state"):
        return "غير معروف"
    if key == "rsi_state":
        return {1: "تشبع بيعي (RSI<35)", -1: "تشبع شرائي (RSI>65)", 0: "محايد"}.get(value, "غير معروف")
    if key == "bb_state":
        return {1: "عند الحد السفلي", -1: "عند الحد العلوي", 0: "منتصف النطاق"}.get(value, "غير معروف")
    if value is True:
        return "حاضر"
    if value is False:
        return "غائب"
    return "لم يُفحص"


def _section(title, rows):
    rows = [r for r in rows if r]
    if not rows:
        return []
    return ["", f"— {title} —"] + rows


def details_lines(ttype, group):
    """التفصيل حسب المؤشرات/العوامل لنوع واحد فقط (لا يختلط نوع بآخر)."""
    group = [t for t in group if has_pnl(t)]
    out = []

    if ttype in RAW_TYPES:
        ind_lists = {k: [] for k in INDICATOR_KEYS}
        no_ind = []
        base_lists = {k: {} for k in BASE_INDICATOR_KEYS}
        no_basedata = 0

        for t in group:
            inds = [k for k in INDICATOR_KEYS if t.get(k) is True]
            if inds:
                for k in inds:
                    ind_lists[k].append(t)
            else:
                no_ind.append(t)
                if not any(k in t for k in BASE_INDICATOR_KEYS):
                    no_basedata += 1
                else:
                    for k in BASE_INDICATOR_KEYS:
                        if k in t:
                            base_lists[k].setdefault(base_state_label(k, t.get(k)), []).append(t)

        rows = [group_line(INDICATOR_LABELS[k], ind_lists[k]) for k in INDICATOR_KEYS]
        rows.append(group_line("بدون مؤشر إضافي", no_ind))
        out += _section("حسب المؤشر", rows)

        if no_ind:
            with_data = len(no_ind) - no_basedata
            if with_data > 0:
                rows = []
                for k in BASE_INDICATOR_KEYS:
                    states = base_lists[k]
                    if not states:
                        continue
                    rows.append(f"{BASE_INDICATOR_LABELS[k]}:")
                    for label, lst in states.items():
                        ln = group_line(f"  • {label}", lst)
                        if ln:
                            rows.append(ln)
                out += _section(f"تفصيل 'بدون مؤشر إضافي' ({with_data} صفقة تحوي بيانات)", rows)
                if no_basedata:
                    out.append(f"(ملاحظة: {no_basedata} صفقة أقدم من تحديث الحفظ التشخيصي فاستُبعدت من هذا التفصيل فقط)")
            else:
                out += ["", f"(كل صفقات 'بدون مؤشر إضافي' الـ{len(no_ind)} أقدم من تحديث الحفظ التشخيصي — "
                            f"ستظهر البيانات تدريجيًا مع الصفقات الجديدة)"]

        if ttype == "early":
            single = {k: [] for k in EARLY_FACTOR_KEYS}
            combo = {n: [] for n in (1, 2, 3, 4)}
            no_factor = 0
            for t in group:
                f = t.get("factors")
                if not isinstance(f, list) or not f or not all(isinstance(x, str) for x in f):
                    no_factor += 1
                    continue
                n = len(f)
                if n == 1 and f[0] in single:
                    single[f[0]].append(t)
                if n in combo:
                    combo[n].append(t)
            out += _section("نجاح كل مؤشر لوحده (بدون أي مؤشر ثانٍ معه)",
                            [group_line(EARLY_FACTOR_LABELS[k], single[k]) for k in EARLY_FACTOR_KEYS])
            out += _section("حسب عدد المؤشرات المتعاونة معًا",
                            [group_line(EARLY_COMBO_LABELS[n], combo[n]) for n in (1, 2, 3, 4)])
            if no_factor:
                out.append(f"(ملاحظة: {no_factor} صفقة مبكرة أقدم من إضافة حقل factors فاستُبعدت من هذا التفصيل فقط)")

        # حالة الإطار الأعلى بالحقول الجديدة: فئات متنافية، والخطأ/التناقض يُعرض
        # ولا يُحسب توافقًا. الصفقات القديمة بلا الحقول تقع في «غير مسجّلة».
        htf_lists = {"صاعد": [], "هابط": [], "محايد": [], "خطأ فحص": [],
                     "بيانات متناقضة": [], "غير مسجّلة": []}
        for t in group:
            bull, bear, err = t.get("htf_bullish"), t.get("htf_bearish"), t.get("htf_error")
            if err:
                htf_lists["خطأ فحص"].append(t)
            elif bull is True and bear is True:
                htf_lists["بيانات متناقضة"].append(t)
            elif bull is True:
                htf_lists["صاعد"].append(t)
            elif bear is True:
                htf_lists["هابط"].append(t)
            elif bull is False and bear is False:
                htf_lists["محايد"].append(t)
            else:
                htf_lists["غير مسجّلة"].append(t)
        if any(htf_lists[k] for k in ("صاعد", "هابط", "محايد", "خطأ فحص", "بيانات متناقضة")):
            out += _section("حسب حالة الإطار الأعلى (HTF)",
                            [group_line(k, v) for k, v in htf_lists.items() if v])

    elif ttype == "breakout":
        lists = {k: [] for k in BREAKOUT_FACTOR_KEYS}
        for t in group:
            det = t.get("breakout_details") if isinstance(t.get("breakout_details"), dict) else {}
            for k in BREAKOUT_FACTOR_KEYS:
                if det.get(k) is True:
                    lists[k].append(t)
        out += _section("حسب عوامل جودة الانفجار",
                        [group_line(BREAKOUT_FACTOR_LABELS[k], lists[k]) for k in BREAKOUT_FACTOR_KEYS])

    elif ttype == "experimental":
        lists = {k: [] for k in EXPERIMENTAL_FACTOR_KEYS}
        for t in group:
            det = t.get("experimental_details") if isinstance(t.get("experimental_details"), dict) else {}
            for k in EXPERIMENTAL_FACTOR_KEYS:
                if det.get(k) is True:
                    lists[k].append(t)
        out += _section("حسب عوامل جودة التجريبية",
                        [group_line(EXPERIMENTAL_FACTOR_LABELS[k], lists[k]) for k in EXPERIMENTAL_FACTOR_KEYS])

    return out


def duration_hours(trade):
    try:
        t0 = dt.datetime.strptime(trade["opened_at"], "%Y-%m-%d %H:%M:%S")
        t1 = dt.datetime.strptime(trade["closed_at"], "%Y-%m-%d %H:%M:%S")
        hours = (t1 - t0).total_seconds() / 3600
        return hours if hours >= 0 else None
    except Exception:
        return None


def per_trade_line(t):
    outcome = classify(t)
    if outcome is None:
        return None
    ttype = t.get("type", "official")
    pnl, _ = get_pnl(t)
    dur = duration_hours(t)
    if ttype == "breakout":
        det = t.get("breakout_details") if isinstance(t.get("breakout_details"), dict) else {}
        names = [BREAKOUT_FACTOR_LABELS[k] for k in BREAKOUT_FACTOR_KEYS if det.get(k) is True]
    elif ttype == "experimental":
        det = t.get("experimental_details") if isinstance(t.get("experimental_details"), dict) else {}
        names = [EXPERIMENTAL_FACTOR_LABELS[k] for k in EXPERIMENTAL_FACTOR_KEYS if det.get(k) is True]
    else:
        names = [INDICATOR_LABELS[k] for k in INDICATOR_KEYS if t.get(k) is True] or ["بدون مؤشر إضافي"]
    outcome_ar = {"win": "✅ ربح", "loss": "❌ خسارة", "flat": "⚪ تعادل"}[outcome]
    return (f"{t.get('symbol', '?')} | نوع: {TYPE_SHORT.get(ttype, ttype)} | score: {t.get('score', '?')} | "
            f"{outcome_ar} | عائد: {pnl:+.2f}% | إغلاق: {closed_reason_ar(t.get('closed_reason'))}"
            f"{' | جزئي ✔' if t.get('partial_done') else ''} | "
            f"مدة: {'%.0fس' % dur if dur is not None else '—'} | "
            f"المؤشرات: {'، '.join(names) if names else 'بدون عوامل مسجّلة'}")


def diagnostics_report(trades):
    """تشخيص للّوق فقط (لا يُرسل لتيليجرام): طرق الإغلاق لكل نوع، عدد صفقات الجزئي،
    وأكبر الخسائر مع تفاصيلها لمعرفة لماذا تجاوزت خسارة بعضها حجم الـ SL المتوقع (1R)."""
    valid = [t for t in trades if t.get("type") in TYPE_KEYS and has_pnl(t)]
    print("\n— تشخيص: طرق الإغلاق لكل نوع —")
    for ttype, label in TYPES:
        grp = [t for t in valid if t.get("type") == ttype]
        if not grp:
            continue
        by = {}
        for t in grp:
            k = t.get("closed_reason", "?")
            by.setdefault(k, []).append(get_pnl(t)[0])
        parts = [f"{closed_reason_ar(k)} {len(v)} (متوسط {sum(v) / len(v):+.2f}%)" for k, v in sorted(by.items(), key=lambda kv: -len(kv[1]))]
        print(f"{label} ({len(grp)}): " + " | ".join(parts))

    backfilled = [t for t in valid if t.get("market_regime_backfilled") is True]
    print(f"صفقات موسومة معدّلة بأثر رجعي (market_regime_backfilled): {len(backfilled)} من {len(valid)}")

    partial = [t for t in valid if t.get("partial_done")]
    print(f"\nصفقات دخلها الإغلاق الجزئي: {len(partial)} من {len(valid)}")
    for t in partial[:10]:
        print(f"  {t.get('symbol')} | {t.get('type')} | إغلاق {closed_reason_ar(t.get('closed_reason'))} | صافي مدمج {get_pnl(t)[0]:+.2f}%")

    print("\n— أكبر 8 خسائر —")
    for t in sorted(valid, key=lambda x: get_pnl(x)[0])[:8]:
        entry, sl = _num(t.get("entry")), _num(t.get("sl"))
        risk = _num(t.get("initial_risk"))
        if not risk and entry and sl:
            risk = entry - sl
        risk_pct = (risk / entry * 100) if (risk and entry) else None
        pnl = get_pnl(t)[0]
        r_mult = f"{pnl / risk_pct:+.1f}R" if risk_pct else "?"
        print(f"{t.get('symbol')} | {t.get('type')} | صافي {pnl:+.2f}% ({r_mult}) | "
              f"مخاطرة أصلية {('%.2f%%' % risk_pct) if risk_pct else '?'} | "
              f"إغلاق {closed_reason_ar(t.get('closed_reason'))} | مدة {('%.0fس' % duration_hours(t)) if duration_hours(t) is not None else '—'} | "
              f"regime {t.get('market_regime', '—')} | be_done {t.get('be_done')} | "
              f"دخول {t.get('entry')} → خروج {t.get('exit_price')}")


def build_messages(trades, open_count=None):
    """يرجع قائمة رسائل (كل قسم رسالة مستقلة) لتُطبع وتُرسل بالترتيب."""
    valid = [t for t in trades if t.get("type") in TYPE_KEYS]
    skipped = [t for t in trades if t.get("type") not in TYPE_KEYS]
    print(f"🔎 loaded={len(trades)} | valid={len(valid)} | skipped(type)={len(skipped)}")
    print("   أنواع مستبعدة:", {str(t.get('type')) for t in skipped})
    if not valid:
        msg = "لا توجد صفقات مغلقة بعد في السجل."
        if skipped:
            msg += f"\n⚠️ {len(skipped)} سجل مستبعد لنوع غير معروف (لم يدخل أي رقم)"
        msg += (f"\n🔄 مفتوحة حاليًا: {open_count} صفقة" if open_count is not None
                else "\n🔄 عدد المفتوحة غير معروف")
        return [msg], []

    all_lines, all_r = overall_block("📊 الكل", valid)

    # --- رأس التقرير ---
    backfilled = sum(1 for t in valid if t.get("market_regime_backfilled") is True)
    head = ["📊 تقرير الصفقات الموحّد",
            f"المغلقة: {len(valid)}" + (f" | 🔄 المفتوحة: {open_count}" if open_count is not None
                                        else " | 🔄 المفتوحة: غير معروف"),
            f"الرسوم المحسوبة: {TRADING_FEE_PCT}% لكل صفقة (مرة واحدة، والجزئي مرجّح بنسبته)"]
    if skipped:
        head.append(f"⚠️ {len(skipped)} سجل مستبعد لنوع غير معروف — لم يدخل أي رقم أعلاه")
    if backfilled:
        head.append(f"ملاحظة: {backfilled} صفقة موسومة معدّلة بأثر رجعي "
                    f"(market_regime_backfilled) — محسوبة كغيرها ومميَّزة بالوسم فقط")
    if all_r["n"]:
        icon, name = bot_status(all_r)
        head += ["", f"🤖 وضعية البوت العامة: {icon} {name} ({pf_text(all_r)})"]
    messages = ["\n".join(head)]

    # --- قسم لكل نوع: ربحية + تفصيل ---
    results = []
    for ttype, label in TYPES:
        group = [t for t in valid if t.get("type") == ttype]
        if not group:
            continue
        lines, r = overall_block(label, group)
        lines += details_lines(ttype, group)
        messages.append("\n".join(lines))
        results.append((label, r))

    # --- الكل ---
    messages.append("\n".join(all_lines))
    results.append(("📊 الكل", all_r))

    # --- الخلاصة + دليل الوضعية ---
    summ = [SEP, "🏁 الخلاصة", SEP]
    for label, r in results:
        if r["n"] == 0:
            summ.append(f"{label}: لا بيانات")
            continue
        icon, name = bot_status(r)
        state = "⚪ عيّنة صغيرة" if r["n"] < MIN_TRADES_FOR_VERDICT else f"{icon} {name}"
        summ.append(f"{label} {r['n']} | {r['mean']:+.2f}% | {pf_text(r)} | {state}")
    summ += ["", "— دليل وضعية البوت (PF) —",
             "🔴 أقل من 1: خاسر",
             "🟡 من 1 إلى 1.3: رابح ضعيف",
             "🟢 من 1.3 إلى 2: رابح جيد",
             "🟢🟢 فوق 2: ممتاز",
             f"⚪ أقل من {MIN_TRADES_FOR_VERDICT} صفقة: لا حكم نهائي",
             "",
             "ملاحظة: الأرقام مبنية على الصفقات المغلقة فقط، والهامش الإحصائي تقريبي."]
    messages.append("\n".join(summ))

    per_trade = [ln for ln in (per_trade_line(t) for t in valid) if ln]
    return messages, per_trade


# ---------------------------------------------------------------- تيليجرام
def _split_message(text, limit=3800):
    """يقسّم نصًا طويلًا على حدود الأسطر (حد تيليجرام 4096 حرفًا)."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    lines = []
    for line in text.split("\n"):
        while len(line) > limit:
            lines.append(line[:limit])
            line = line[limit:]
        lines.append(line)
    for line in lines:
        if cur and len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


def send_telegram(messages):
    """يرجع عدد الأجزاء الفاشلة؛ الفشل لا يُبتلع برمز خروج صفري."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("ℹ️ تيليجرام غير مهيأ — التقرير في السجل فقط")
        return 0
    failures = 0
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for msg in messages:
        for part in _split_message(msg):
            try:
                resp = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": part}, timeout=15)
                if resp.status_code != 200:
                    failures += 1
                    print(f"⚠️ تيليجرام رفض الرسالة ({resp.status_code}): "
                          f"{_redact_secrets(resp.text[:200])}")
            except Exception as e:
                failures += 1
                print("تعذّر إرسال التقرير عبر تيليجرام:", _safe_error(e))
    return failures


# ---------------------------------------------------------------- فحص تاريخ التعديلات (--history)
HISTORY_MAX = _env_int("HISTORY_MAX", 60, 1, 1000)


def _list_commits(gist_id):
    """آخر HISTORY_MAX تعديل للـ Gist (الأحدث أولًا)."""
    out, page = [], 1
    while len(out) < HISTORY_MAX:
        r = requests.get(f"https://api.github.com/gists/{gist_id}/commits",
                         headers=_headers(), params={"per_page": 100, "page": page}, timeout=30)
        r.raise_for_status()
        chunk = r.json()
        if not isinstance(chunk, list):
            raise DataError("رد قائمة التعديلات ليس قائمة")
        if not chunk:
            break
        out.extend(chunk)
        if len(chunk) < 100:
            break
        page += 1
    return out[:HISTORY_MAX]


def _count_trades_in(files):
    counts = {}
    for name, entry in files.items():
        if name == CLOSED_GIST_FILE or name.startswith(ARCHIVE_PREFIX):
            try:
                counts[name] = len(_read_trade_list(entry, name))
            except Exception:
                counts[name] = None
    return counts


def history_report():
    """يمرّ على تعديلات الـ Gist الرئيسي وGists الأرشيف، ويطبع عدد الصفقات في كل تعديل،
    ويعلّم ⚠️ أي تعديل نقص فيه العدد عن التعديل الذي قبله."""
    if not GIST_TOKEN or not GIST_ID:
        raise DataError("GIST_TOKEN أو GIST_ID غير موجودين في متغيرات البيئة.")

    main_files = _fetch_gist_files(GIST_ID)
    archive_ids, chain_problems = _find_archive_gist_ids(main_files)
    failures = len(chain_problems)
    for problem in chain_problems:
        print(f"⚠️ {problem}")
    ids = [GIST_ID] + [g for g in archive_ids if g != GIST_ID]
    print(f"🕓 فحص تاريخ التعديلات (آخر {HISTORY_MAX} تعديل لكل Gist)\n")

    for gid in ids:
        label = "الرئيسي" if gid == GIST_ID else f"أرشيف {gid[:8]}…"
        try:
            commits = _list_commits(gid)
        except Exception as e:
            failures += 1
            print(f"[{label}] تعذّر جلب التعديلات: {_safe_error(e)}\n")
            continue
        commits.reverse()  # الأقدم أولًا
        print(f"═══ [{label}] — {len(commits)} تعديل ═══")
        prev_total = None
        for c in commits:
            ver = c.get("version", "")
            when = (c.get("committed_at") or "")[:19].replace("T", " ")
            try:
                r = requests.get(f"https://api.github.com/gists/{gid}/{ver}",
                                 headers=_headers(), timeout=30)
                r.raise_for_status()
                counts = _count_trades_in(r.json().get("files", {}))
            except Exception as e:
                failures += 1
                print(f"{when} | {ver[:7]} | تعذّر القراءة: {_safe_error(e)}")
                continue
            if any(v is None for v in counts.values()):
                failures += 1
                print(f"{when} | {ver[:7]} | ⚠️ ملف تالف/مقتطع — العدد غير موثوق: {counts}")
                prev_total = None
                continue
            total = sum(v for v in counts.values() if v is not None)
            delta = "" if prev_total is None else f"{total - prev_total:+d}"
            flag = " ⚠️ نقص" if prev_total is not None and total < prev_total else ""
            detail = ", ".join(f"{k.replace(ARCHIVE_PREFIX, 'archive_')}={v}" for k, v in counts.items())
            print(f"{when} | {ver[:7]} | الإجمالي {total} {delta}{flag} | {detail}")
            prev_total = total
        print()
    return failures


def main():
    """رمز الخروج صريح: 0 نجاح كامل، 1 فشل بيانات/إرسال/فحص تاريخ."""
    try:
        if "--history" in sys.argv:
            return 1 if history_report() else 0
        trades, notes, open_count = load_closed_trades()
    except DataError as e:
        print(f"❌ {_redact_secrets(e)}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"❌ فشل غير متوقع: {_safe_error(e)}", file=sys.stderr)
        return 1

    print("📥 مصدر البيانات: Gist (النشط + كل الأرشيف)")
    for n in notes:
        print(f"   - {n}")
    print(f"   إجمالي المحمَّل: {len(trades)} صفقة\n")

    messages, per_trade = build_messages(trades, open_count=open_count)
    print("\n\n".join(messages))
    print("\n— تفصيل كل صفقة —")
    for line in per_trade:
        print(line)
    try:
        diagnostics_report(trades)
    except Exception as e:
        print(f"⚠️ تعذّر طباعة التشخيص: {_safe_error(e)}")

    # التفصيل الكامل لكل صفقة يبقى في سجل GitHub Actions فقط (لا يُرسل لتيليجرام)
    return 1 if send_telegram(messages) else 0


if __name__ == "__main__":
    sys.exit(main())
