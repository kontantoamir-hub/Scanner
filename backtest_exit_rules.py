#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backtest_exit_rules.py
======================
يجيب على سؤال واحد: "لو كنت أستخدم قاعدة خروج مختلفة (Break-even / Trailing / Time-stop)
بدل قاعدة البوت الحالية، هل كانت النتيجة أفضل على صفقاتي الفعلية؟"

كيف يعمل:
  1) يحمّل الأرشيف الكامل للصفقات المغلقة: closed_trades.json (النشط) + كل ملفات
     closed_trades_archive_NNNN.json عبر archive_gists_chain.json و archive_index.json
     (نفس تنظيم scanner.py). القراءة صارمة: المحتوى المقتطع يُجلب كاملًا من raw_url
     مع التحقق من الحجم والمضيف، وأي ملف فارغ/تالف/غير قائمة يوقف التشغيل برمز
     فاشل (ALLOW_PARTIAL=1 يطبع التقرير الناقص لكنه يبقى رمز خروج فاشلًا).
     تُزال النسخ المكررة بين النشط والأرشيف بمعرف trade_id الثابت إن وُجد،
     وإلا ببصمة المحتوى الكاملة.
  2) لكل صفقة لها market_regime: يجلب شموع المراقبة من Binance من شمعة الفتح
     حتى السقف الزمني، ويعيد تشغيل كل قاعدة خروج على نفس الشموع
     (مقارنة مزدوجة paired: نفس الصفقات لكل القواعد).
  3) يطبع لكل market_regime (ثم لكل regime × نوع إشارة): عدد الصفقات، نسبة النجاح،
     صافي/صفقة، R، PF، والفرق عن خط الأساس Δ مع هامش ثقة 95% وفحص ثبات
     (النصف الأول مقابل الثاني زمنيًا). كل استبعاد معدود ومصرّح بسببه بالعربية.

خط الأساس (baseline) = محرك إدارة الصفقة الحالي في scanner.py المصحح، لا
"TP1 كامل + SL" كما كان سابقًا (اختلاف منهجي مقصود وموثّق: النسخة القديمة
كانت تقارن القواعد بخط أساس لا يطابق البوت منذ تفعيل الإدارة):
  - Breakeven عند +TM_BE_TRIGGER_R×R (افتراضي 1R): الوقف إلى سعر التعادل الصافي.
  - إغلاق جزئي TM_PARTIAL_RATIO (افتراضي النصف) عند TP1 الأصلي
    (initial_tp1 إن وُجد، لأن tps[0] بعد الجزئي يصبح هدف العدّاء)،
    والباقي عدّاء بهدف TP1 + TM_RUNNER_TP_R×R (افتراضي +1.5R).
  - Trailing بعد الجزئي بمسافة TM_TRAIL_R_MULT×R (افتراضي 1R) تحت أعلى قمة.
  - سقف زمني TIME_STOP_HOURS (افتراضي 96 ساعة).
  القواعد البديلة تعديلات على هذا المحرك بنفس عتباتها البحثية الأصلية:
  be_XR يقدّم عتبة التعادل إلى X، وtime_Xh يغيّر السقف، وbe+tpYR يغيّر TP1
  إلى Y×R (ويبقى الجزئي والعدّاء)، وقاعدة trail(noTP) وحدها تلغي الهدف
  والجزئي وتبقي تعادلًا وتتبعًا على كامل المركز كما صُممت أصلًا.
  إن كان TM_ENABLED=0 في البيئة فخط الأساس بلا إدارة (TP1 كامل + SL + سقف).

افتراضات المحاكاة (مطابقة لـ scanner.py: check_open_positions):
  - ترتيب زمني صارم بلا نظر للمستقبل: كل شمعة تُحسم قبل التي بعدها، وشمعة
    تبدأ عند/بعد السقف الزمني لا تُحتسب (الخروج بإغلاق الشمعة السابقة).
  - القاعدة المحافظة داخل الشمعة: الوقف القائم عند بدايتها يُفحص أولًا ضد
    قاعها، ثم مراحل الإدارة والهدف من قمتها، والوقف الجديد لا يسري إلا
    من الشمعة التالية لأن ترتيب القمة والقاع داخل الشمعة غير معروف.
  - شمعة الفتح تُعالج بإغلاقها فقط (high=low=close) لأن قمتها وقاعها قد
    يسبقان الدخول.
  - فجوة شموع داخلية تستبعد الصفقة وتُعدّ، بدل تخطي فترة لم تُفحص قد
    تخفي ضرب وقف/هدف.
  - الخروج عند سعر الوقف/الهدف نفسه (بدون slippage)، والخروج الزمني عند
    إغلاق آخر شمعة بدأت قبل السقف.
  - الصافي مرجّح بالإغلاق الجزئي إن حدث، والعمولة TRADING_FEE_PCT
    (افتراضي 0.2%) تُخصم مرة واحدة فقط (نفس صيغة pnl.py).
  - الـ SL الأصلي يُعاد بناؤه من initial_risk. غيابه مع وقف منقول
    (تعادل/جزئي/قفل) يعني مخاطرة غير قابلة للاسترجاع فتُستبعد الصفقة
    وتُعدّ، بدل اشتقاق مخاطرة وهمية من وقف التعادل.
  - opened_at يُعتبر UTC (تشغيل GitHub Actions). لو مختلف:
    OPENED_AT_UTC_OFFSET_HOURS (ويُطبَّق على --since أيضًا لأنه بنفس الساعة).
  - أسباب الإغلاق تُعرض بالعربية، بما فيها BE_EXIT وPROFIT_LOCK_EXIT
    وSL_TRAIL وTP2. حمايتا انقلاب السوق والانعكاس (REGIME_EXIT /
    REVERSAL_EXIT) لا تُحاكيان هنا وتُستبعدان من فحص الأمانة بعدّ صريح.

المتغيرات المطلوبة: GIST_TOKEN, GIST_ID
اختياري:
    TRADING_FEE_PCT (0.2) | BREAKEVEN_BAND_PCT (0.1) | MIN_TRADES_FOR_VERDICT (30)
    TIME_STOP_HOURS (96)  | MONITOR_INTERVAL (5m)    | ALLOW_PARTIAL (0)
    CANDLE_CACHE_DIR (.candle_cache) | OPENED_AT_UTC_OFFSET_HOURS (0)
    TM_ENABLED (1) | TM_BE_TRIGGER_R (1.0) | TM_PARTIAL_RATIO (0.5)
    TM_RUNNER_TP_R (1.5) | TM_TRAIL_R_MULT (1.0)
قيمة بيئة فاسدة/خارج المجال لا تُسقط الاستيراد ولا تُستخدم بصمت:
تعود للافتراضي مع تحذير مطبوع.

الاستخدام:
    python backtest_exit_rules.py
    python backtest_exit_rules.py --since "2026-09-17 22:00:00"   # بعد آخر Reset
    python backtest_exit_rules.py --regime ranging --type breakout
    python backtest_exit_rules.py --limit 40                      # تجربة سريعة (أحدث 40 صفقة)
    python backtest_exit_rules.py --dump results.json             # نتائج كل صفقة لكل قاعدة

للقراءة فقط: لا يكتب شيئًا في الـ Gist ولا يرسل تنبيهات.
رموز الخروج: 0 نجاح، 1 فشل بيانات/لا عيّنة محسومة/نتائج ناقصة،
2 مدخلات غير صالحة.
"""

import os
import re
import sys
import json
import math
import time
import argparse
import statistics
import datetime as dt
import concurrent.futures
import urllib.parse

import requests


# ---------------------------------------------------------------- تنقية الأسرار
def _redact_secrets(value):
    """يحجب قيم الأسرار المعروفة وأنماطها الشائعة من أي نص قبل طباعته."""
    text = "" if value is None else str(value)
    secret_values = set()
    for name, secret in os.environ.items():
        if secret and len(secret) >= 8 and re.search(
                r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|PRIVATE[_-]?KEY)",
                name, re.IGNORECASE):
            secret_values.add(secret)
    for secret in sorted(secret_values, key=len, reverse=True):
        text = text.replace(secret, "[محجوب]")
    text = re.sub(r"(api\.telegram\.org/bot)[^/\s'\"]+", r"\1[محجوب]", text)
    text = re.sub(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b", "[محجوب]", text)
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
                  "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    text = re.sub(
        r"(?i)\b((?:access_token|auth_token|api_key|apikey|token|secret|password)=)[^&\s'\"]+",
        r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


# ---------------------------------------------------------------- الإعدادات
def _env_float(name, default, lo, hi, lo_exclusive=False, hi_exclusive=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = None
    ok = value is not None and math.isfinite(value)
    if ok:
        ok = (value > lo if lo_exclusive else value >= lo) and \
             (value < hi if hi_exclusive else value <= hi)
    if not ok:
        print(f"⚠️ {name}={_redact_secrets(raw)!r} غير صالح — يُستخدم الافتراضي {default}")
        return default
    return value


def _env_int(name, default, lo, hi):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw, 10)
    except (TypeError, ValueError):
        value = None
    if value is None or not (lo <= value <= hi):
        print(f"⚠️ {name}={_redact_secrets(raw)!r} غير صالح — يُستخدم الافتراضي {default}")
        return default
    return value


def _env_bool(name, default):
    raw = os.environ.get(name)
    if raw is None:
        return default
    lowered = raw.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    print(f"⚠️ {name}={_redact_secrets(raw)!r} غير صالح — يُستخدم الافتراضي {default}")
    return default


GIST_TOKEN = os.environ.get("GIST_TOKEN")
GIST_ID = os.environ.get("GIST_ID")

FEE_PCT = _env_float("TRADING_FEE_PCT", 0.2, 0, 100, hi_exclusive=True)
BE_BAND = _env_float("BREAKEVEN_BAND_PCT", 0.1, 0, 100)
MIN_N = _env_int("MIN_TRADES_FOR_VERDICT", 30, 1, 100000)
MAX_HOURS = _env_float("TIME_STOP_HOURS", 96, 0, 100000, lo_exclusive=True)
ALLOW_PARTIAL = _env_bool("ALLOW_PARTIAL", False)
CACHE_DIR = os.environ.get("CANDLE_CACHE_DIR", ".candle_cache")
OPENED_AT_UTC_OFFSET_H = _env_float("OPENED_AT_UTC_OFFSET_HOURS", 0, -24, 24)

# إعدادات محرك الإدارة بنفس أسماء scanner.py وافتراضياته ومجالاته
TM_ENABLED = _env_bool("TM_ENABLED", True)
TM_BE_TRIGGER_R = _env_float("TM_BE_TRIGGER_R", 1.0, 0, 10, lo_exclusive=True)
TM_PARTIAL_RATIO = _env_float("TM_PARTIAL_RATIO", 0.5, 0, 1,
                              lo_exclusive=True, hi_exclusive=True)
TM_RUNNER_TP_R = _env_float("TM_RUNNER_TP_R", 1.5, 0, 20, lo_exclusive=True)
TM_TRAIL_R_MULT = _env_float("TM_TRAIL_R_MULT", 1.0, 0, 10, lo_exclusive=True)

BASE_URL = "https://data-api.binance.vision/api/v3"
INTERVAL_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
               "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
               "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
               "12h": 43_200_000, "1d": 86_400_000}
_raw_interval = os.environ.get("MONITOR_INTERVAL", "5m")
if _raw_interval not in INTERVAL_MS:
    print(f"⚠️ MONITOR_INTERVAL={_redact_secrets(_raw_interval)!r} غير مدعوم — يُستخدم 5m")
    _raw_interval = "5m"
CANDLE_INTERVAL = _raw_interval
CANDLE_MS = INTERVAL_MS[CANDLE_INTERVAL]

ACTIVE_FILE = "closed_trades.json"
ARCHIVE_PREFIX = "closed_trades_archive_"
ARCHIVE_NAME_RE = re.compile(r"^closed_trades_archive_\d{4}\.json$")
ARCHIVE_CHAIN_FILE = "archive_gists_chain.json"
ARCHIVE_INDEX_FILE = "archive_index.json"
_GIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,24}$")
_RAW_HOSTS = {"gist.githubusercontent.com", "raw.githubusercontent.com"}

# هل كانت آخر قراءة أرشيف ناقصة بتصريح ALLOW_PARTIAL؟ المستدعي يحوّلها
# لرمز خروج فاشل بعد طباعة التقرير، فلا تظهر نتيجة ناقصة كنجاح أخضر.
LOAD_PARTIAL = False

TYPES = ("official", "early", "breakout", "experimental")
TYPE_SHORT = {"official": "رسمية", "early": "مبكرة", "breakout": "انفجار", "experimental": "تجريبية"}
REGIMES = ("trending_up", "ranging", "trending_down")
REGIME_LABEL = {"trending_up": "📈 صاعد (trending_up)", "ranging": "➖ عرضي (ranging)",
                "trending_down": "📉 نازل (trending_down)"}

REASON_LABELS = {
    "SL": "ضرب وقف الخسارة",
    "BE_EXIT": "إغلاق عند التعادل",
    "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح",
    "SL_TRAIL": "إغلاق العدّاء عند الوقف المتحرك/التعادل",
    "TP1": "تحقق الهدف الأول TP1",
    "TP2": "تحقق هدف العدّاء TP2",
    "EXPIRED": "انتهاء السقف الزمني",
    "REGIME_EXIT": "إغلاق حماية انقلاب السوق",
    "REVERSAL_EXIT": "إغلاق حماية الانعكاس",
    "UNRESOLVED": "غير محسومة بعد",
}


def reason_label(reason):
    return REASON_LABELS.get(reason, f"سبب غير معروف ({reason})" if reason else "بلا سبب مسجل")


# ---------------------------------------------------------------- قواعد الخروج
# be_r         : عتبة نقل الوقف للتعادل بـR (بدل TM_BE_TRIGGER_R)
# trail_act_r  : تفعيل تتبع على كامل المركز عند +X×R (قاعدة no_tp فقط)
# trail_r      : مسافة التتبع = Y×R تحت أعلى قمة
# no_tp        : إلغاء الهدف والجزئي (يبقى الوقف والتعادل والتتبع والسقف)
# tp_r         : TP1 مختلف = Z×R بدل TP1 الأصلي (يبقى الجزئي والعدّاء)
# time_h       : سقف زمني بالساعات (لا يتجاوز TIME_STOP_HOURS)
# أضف/عدّل قواعدك هنا — "baseline" لا يُحذف (هو محرك إدارة البوت الحالي).
RULES = {
    "baseline": {},
    "be_0.5R": {"be_r": 0.5},
    "be_0.7R": {"be_r": 0.7},
    "time_24h": {"time_h": 24},
    "time_36h": {"time_h": 36},
    "time_48h": {"time_h": 48},
    "be0.5R+time36h": {"be_r": 0.5, "time_h": 36},
    "be0.7R+trail1.0R(noTP)": {"be_r": 0.7, "trail_act_r": 0.7, "trail_r": 1.0, "no_tp": True},
    "be0.7R+tp1.5R": {"be_r": 0.7, "tp_r": 1.5},
    "be0.7R+tp2R": {"be_r": 0.7, "tp_r": 2.0},
}

SEP = "═" * 31


class DataError(Exception):
    """بيانات أرشيف تالفة/ناقصة: التشغيل يفشل صراحة بدل نتيجة مضللة."""


class CandleError(Exception):
    """فشل جلب شموع صفقة واحدة، مع سبب استبعاد معدود."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


# ---------------------------------------------------------------- تحميل الأرشيف الكامل
def _gist_headers():
    return {"Authorization": f"token {GIST_TOKEN}", "Accept": "application/vnd.github+json"}


def _fetch_gist_files(gist_id):
    if not isinstance(gist_id, str) or not _GIST_ID_RE.match(gist_id):
        raise DataError(f"معرف Gist غير صالح: {_redact_secrets(gist_id)!r}")
    try:
        r = requests.get(f"https://api.github.com/gists/{gist_id}",
                         headers=_gist_headers(), timeout=30)
        r.raise_for_status()
        files = r.json().get("files")
    except DataError:
        raise
    except Exception as e:
        raise DataError(f"تعذّر جلب Gist {gist_id[:8]}…: {_safe_error(e)}") from e
    if not isinstance(files, dict) or not files:
        raise DataError(f"رد Gist {gist_id[:8]}… بلا قاموس ملفات صالح")
    return files


def _read_file_text(entry, name):
    """المحتوى الكامل لملف Gist: المقتطع أو الناقص عن الحجم المعلن يُجلب من
    raw_url (https ومضيف GitHub الخام فقط، لأن الطلب يحمل ترويسة التفويض)
    ويُتحقق من حجمه. أي تعذّر يرفع DataError ولا يرجع محتوى جزئيًا/فارغًا."""
    if not isinstance(entry, dict):
        raise DataError(f"{name}: بيانات الملف غير صالحة")
    content = entry.get("content")
    size = entry.get("size") or 0
    if not isinstance(size, (int, float)) or isinstance(size, bool) or size < 0:
        size = 0
    if not entry.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not entry.get("truncated") and content is None and size == 0:
        return ""
    raw_url = entry.get("raw_url")
    parsed = urllib.parse.urlparse(raw_url) if isinstance(raw_url, str) else None
    if not parsed or parsed.scheme != "https" or parsed.hostname not in _RAW_HOSTS:
        raise DataError(f"{name}: المحتوى مقتطع/غير صالح ولا يوجد raw_url آمن")
    try:
        rr = requests.get(raw_url, headers=_gist_headers(), timeout=30)
        rr.raise_for_status()
        rr.encoding = "utf-8"
        text = rr.text
    except Exception as e:
        raise DataError(f"{name}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise DataError(f"{name}: المحتوى المجلوب من raw_url أقصر من الحجم المعلن")
    return text


def _read_json(entry, name):
    """JSON كامل سليم أو DataError: الفارغ/التالف لا يُستبدل بقيمة افتراضية."""
    text = _read_file_text(entry, name)
    if not text.strip():
        raise DataError(f"{name}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        return json.loads(text)
    except Exception as e:
        raise DataError(f"{name}: محتوى JSON تالف: {_safe_error(e)}") from e


def _read_trade_list(entry, name):
    data = _read_json(entry, name)
    if not isinstance(data, list) or any(not isinstance(t, dict) for t in data):
        raise DataError(f"{name}: المحتوى ليس قائمة صفقات صالحة")
    return data


def _trade_fingerprint(t):
    return json.dumps(t, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def _dedupe(trades):
    """إزالة تكرار النشط/الأرشيف: بمعرف trade_id الثابت إن وُجد (نسخة
    الأرشيف والنشط للصفقة نفسها قد تختلفان في حقول لاحقة فلا تكفي بصمة
    المحتوى)، وإلا ببصمة المحتوى الكاملة للصفقات القديمة بلا معرف."""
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
    return out, len(trades) - len(out)


def load_all_trades():
    """السجل النشط + كل ملفات الأرشيف (الرئيسي + سلسلة/فهرس Gists الأرشيف).
    أي جزء تالف/متعذّر يرفع DataError، إلا بتصريح ALLOW_PARTIAL=1 فيُكمل
    بنتائج ناقصة مصرّح بها ويُعلَّم LOAD_PARTIAL ليخرج التشغيل فاشلًا."""
    global LOAD_PARTIAL
    LOAD_PARTIAL = False
    if not GIST_TOKEN or not GIST_ID:
        raise DataError("GIST_TOKEN أو GIST_ID غير موجودين في متغيرات البيئة.")
    if not _GIST_ID_RE.match(GIST_ID):
        raise DataError("GIST_ID غير صالح الصيغة.")

    main_files = _fetch_gist_files(GIST_ID)
    if ACTIVE_FILE not in main_files:
        raise DataError(f"لم يُعثر على '{ACTIVE_FILE}' في الـ Gist الرئيسي.")

    problems, notes, trades = [], [], []

    ids = []
    if ARCHIVE_CHAIN_FILE in main_files:
        try:
            chain = _read_json(main_files[ARCHIVE_CHAIN_FILE], ARCHIVE_CHAIN_FILE)
            if not isinstance(chain, list) or any(
                    not isinstance(g, str) or not _GIST_ID_RE.match(g) for g in chain):
                raise DataError(f"{ARCHIVE_CHAIN_FILE}: ليست قائمة معرفات صالحة")
            ids.extend(chain)
        except DataError as e:
            problems.append(str(e))
    if ARCHIVE_INDEX_FILE in main_files:
        try:
            index = _read_json(main_files[ARCHIVE_INDEX_FILE], ARCHIVE_INDEX_FILE)
            if not isinstance(index, dict) or any(
                    not _GIST_ID_RE.match(str(k)) for k in index):
                raise DataError(f"{ARCHIVE_INDEX_FILE}: ليس فهرس معرفات صالحًا")
            ids.extend(str(k) for k in index)
        except DataError as e:
            problems.append(str(e))
    # ملفات أرشيف داخل الرئيسي نفسه تُقرأ دائمًا ولو لم تذكره السلسلة
    ids.append(GIST_ID)
    ids = list(dict.fromkeys(ids))
    notes.append(f"عدد Gists الأرشيف المفحوصة: {len(ids)}")

    for gid in ids:
        try:
            files = main_files if gid == GIST_ID else _fetch_gist_files(gid)
            bad_names = [fn for fn in files
                         if fn.startswith(ARCHIVE_PREFIX) and not ARCHIVE_NAME_RE.match(fn)]
            if bad_names:
                raise DataError(f"أسماء ملفات أرشيف غير صالحة: {sorted(bad_names)[:5]}")
            names = sorted(fn for fn in files if ARCHIVE_NAME_RE.match(fn))
            cnt = 0
            for nm in names:
                part = _read_trade_list(files[nm], nm)
                cnt += len(part)
                trades.extend(part)
            notes.append(f"[{'الرئيسي' if gid == GIST_ID else gid[:8] + '…'}] "
                         f"{len(names)} ملف أرشيف | {cnt} صفقة")
        except DataError as e:
            problems.append(f"Gist {gid[:8]}…: {e}")

    if problems:
        msg = "فشل جلب جزء من الأرشيف:\n   - " + "\n   - ".join(problems)
        if ALLOW_PARTIAL:
            LOAD_PARTIAL = True
            print(f"⚠️ {msg}\n   (ALLOW_PARTIAL=1 → سيكمل بنتائج ناقصة "
                  f"وسيخرج التشغيل برمز فاشل)")
            notes.append("⚠️ النتائج ناقصة بسبب فشل جلب بعض الأرشيف")
        else:
            raise DataError(msg + "\nتوقّف لتجنّب نتائج مضلّلة. أعد المحاولة "
                                  "أو ضع ALLOW_PARTIAL=1 لعرض ناقص مصرّح به.")

    active = _read_trade_list(main_files[ACTIVE_FILE], ACTIVE_FILE)
    notes.append(f"{ACTIVE_FILE} (النشط): {len(active)} صفقة")
    trades.extend(active)

    trades, removed = _dedupe(trades)
    if removed:
        notes.append(f"حُذف {removed} سجل مكرر (بمعرف trade_id أو بصمة المحتوى)")
    return trades, notes


# ---------------------------------------------------------------- الوقت والشموع
def parse_ts_ms(s):
    if not isinstance(s, str):
        return None
    try:
        t = dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    t = t.replace(tzinfo=dt.timezone.utc) - dt.timedelta(hours=OPENED_AT_UTC_OFFSET_H)
    return int(t.timestamp() * 1000)


def _http_get_klines(params, retries=4):
    """طلب klines مع إعادة محاولة. يرجع None لو رفض Binance الطلب (400:
    رمز غير موجود غالبًا). أخطاء الشبكة/الحد بعد المحاولات ترفع CandleError."""
    last = None
    for attempt in range(retries):
        try:
            r = requests.get(f"{BASE_URL}/klines", params=params, timeout=30)
            if r.status_code == 400:
                return None
            if r.status_code in (418, 429) or r.status_code >= 500:
                try:
                    wait = int(r.headers.get("Retry-After", 5 * (attempt + 1)))
                except (TypeError, ValueError):
                    wait = 5 * (attempt + 1)
                last = f"HTTP {r.status_code}"
                time.sleep(min(max(wait, 0), 60))
                continue
            r.raise_for_status()
            try:
                used = int(r.headers.get("X-MBX-USED-WEIGHT-1M", 0) or 0)
            except (TypeError, ValueError):
                used = 0
            if used >= 900:
                time.sleep(30)
            data = r.json()
            if not isinstance(data, list):
                raise CandleError("candle_fetch_error", "رد klines ليس قائمة")
            return data
        except CandleError:
            raise
        except requests.RequestException as e:
            last = _safe_error(e)
            time.sleep(2 * (attempt + 1))
        except ValueError as e:  # JSON تالف في الرد
            last = _safe_error(e)
            time.sleep(2 * (attempt + 1))
    raise CandleError("candle_fetch_error",
                      f"فشل جلب klines ({params.get('symbol')}): {last}")


def _validate_candles(rows, start_open_ms, end_ms, now_ms):
    """يحوّل صفوفًا خامًا/مخزنة إلى شموع مرتبة بلا تكرار، أو يرفع
    CandleError. كل شمعة: [open_ms, close_ms, o, h, l, c] بقيم منتهية
    موجبة وh/l يحويان o/c. الشموع غير المغلقة بعد تُحذف (لا نظر للمستقبل)."""
    out, seen = [], set()
    for k in rows:
        try:
            o_ms, c_ms = int(k[0]), int(k[6]) if len(k) > 6 else int(k[1])
            o, h, l, c = float(k[1]), float(k[2]), float(k[3]), float(k[4]) \
                if len(k) > 6 else (float(k[2]), float(k[3]), float(k[4]), float(k[5]))
        except (TypeError, ValueError, IndexError):
            raise CandleError("candle_bad_data", "شمعة بصيغة غير صالحة")
        if o_ms < start_open_ms or o_ms > end_ms or c_ms > now_ms or o_ms in seen:
            continue
        if not all(math.isfinite(v) and v > 0 for v in (o, h, l, c)) \
                or h < max(o, c) or l > min(o, c) or h < l or c_ms <= o_ms:
            raise CandleError("candle_bad_data", "شمعة بقيم OHLC غير صالحة")
        seen.add(o_ms)
        out.append([o_ms, c_ms, o, h, l, c])
    out.sort(key=lambda x: x[0])
    return out


def _check_gaps(candles, opened_ms, expiry_ms):
    """فجوة داخلية قبل السقف الزمني = فترة لم تُفحص قد تخفي خروجًا:
    الصفقة تُستبعد وتُعدّ بدل محاكاة فوق ثقب."""
    prev = None
    for open_ms, *_ in candles:
        if open_ms >= expiry_ms:
            break
        if prev is not None and open_ms - prev > CANDLE_MS * 3 // 2:
            raise CandleError("candle_gap", "فجوة شموع داخلية قبل السقف الزمني")
        prev = open_ms
    opening_open_ms = opened_ms - opened_ms % CANDLE_MS
    if candles and candles[0][0] > opening_open_ms + CANDLE_MS // 2:
        raise CandleError("candle_gap", "شمعة الفتح مفقودة أو أول شمعة بعدها بفجوة")


def fetch_candles(symbol, opened_ms, end_ms):
    """شموع مغلقة من شمعة الفتح حتى end_ms (أو الآن). يرجع None لو الرمز
    غير موجود، ويرفع CandleError عند فشل/فجوة/بيانات تالفة. النتائج
    المكتملة تُخزَّن محليًا وتُتحقق عند القراءة كأي مصدر غير موثوق."""
    now_ms = int(time.time() * 1000)
    end_ms = min(end_ms, now_ms)
    start_open_ms = opened_ms - opened_ms % CANDLE_MS
    expiry_ms = opened_ms + int(MAX_HOURS * 3_600_000)
    cache_ok = end_ms < now_ms - 3_600_000
    path = os.path.join(CACHE_DIR,
                        f"{symbol}_{CANDLE_INTERVAL}_{start_open_ms}_{end_ms}.json")
    if cache_ok and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            candles = _validate_candles(cached, start_open_ms, end_ms, now_ms)
            _check_gaps(candles, opened_ms, expiry_ms)
            return candles
        except Exception:
            pass  # مخزن تالف/مسموم: يُتجاهل ويُجلب من المصدر

    raw, cursor = [], start_open_ms
    while cursor <= end_ms:
        batch = _http_get_klines({"symbol": symbol, "interval": CANDLE_INTERVAL,
                                  "startTime": cursor, "endTime": end_ms, "limit": 1000})
        if batch is None:
            return None
        if not batch:
            break
        raw.extend(batch)
        if len(batch) < 1000:
            break
        try:
            cursor = int(batch[-1][0]) + CANDLE_MS
        except (TypeError, ValueError, IndexError):
            raise CandleError("candle_bad_data", "شمعة أخيرة بصيغة غير صالحة")
        time.sleep(0.05)

    candles = _validate_candles(raw, start_open_ms, end_ms, now_ms)
    _check_gaps(candles, opened_ms, expiry_ms)

    if cache_ok and candles:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(candles, f, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError:
            pass
    return candles


# ---------------------------------------------------------------- محاكاة قاعدة خروج
def _rule_params(rule):
    """يترجم قاعدة بحثية إلى معلمات محرك الإدارة (انظر توثيق رأس الملف)."""
    if rule.get("no_tp"):
        return {"be_r": rule.get("be_r"), "partial_ratio": 0.0, "tp_r": None,
                "runner_tp_r": None, "trail_act_r": rule.get("trail_act_r"),
                "trail_r": rule.get("trail_r"), "trail_after_partial": False}
    if not TM_ENABLED:
        return {"be_r": rule.get("be_r"), "partial_ratio": 0.0,
                "tp_r": rule.get("tp_r"), "runner_tp_r": None,
                "trail_act_r": None, "trail_r": None, "trail_after_partial": False}
    return {"be_r": rule.get("be_r", TM_BE_TRIGGER_R),
            "partial_ratio": TM_PARTIAL_RATIO, "tp_r": rule.get("tp_r"),
            "runner_tp_r": TM_RUNNER_TP_R, "trail_act_r": None,
            "trail_r": TM_TRAIL_R_MULT, "trail_after_partial": True}


def simulate(entry, sl0, tp1, opened_ms, candles, rule,
             fee_pct=FEE_PCT, max_hours=MAX_HOURS):
    """يحاكي قاعدة خروج على شموع مرتبة زمنيًا. يرجع قاموسًا:
    {exit, reason, partial_price, partial_ratio, exit_open_ms}
    أو exit=None مع reason=UNRESOLVED لو انتهت الشموع قبل أي خروج
    وقبل السقف الزمني. الترتيب داخل الشمعة محافظ: وقف بدايتها أولًا،
    ثم الإدارة والهدف من قمتها، والوقف الجديد من الشمعة التالية."""
    risk = entry - sl0
    if risk <= 0 or entry <= 0:
        return {"exit": None, "reason": "UNRESOLVED", "partial_price": None,
                "partial_ratio": 0.0, "exit_open_ms": None}
    p = _rule_params(rule)
    if rule.get("no_tp"):
        tp_target = None
    elif p["tp_r"]:
        tp_target = entry + p["tp_r"] * risk
    else:
        tp_target = tp1
    tp1_eff = tp_target
    time_h = min(rule.get("time_h", max_hours), max_hours)
    expiry_ms = opened_ms + int(time_h * 3_600_000)
    be_price = entry * (1 + fee_pct / 100.0)
    opening_open_ms = opened_ms - opened_ms % CANDLE_MS

    stop = sl0
    max_high = entry
    be_done = False
    trail_active = False
    partial_price = None
    prev_close = None

    def result(exit_price, reason, open_ms):
        return {"exit": exit_price, "reason": reason,
                "partial_price": partial_price,
                "partial_ratio": p["partial_ratio"] if partial_price is not None else 0.0,
                "exit_open_ms": open_ms}

    for open_ms, _close_ms, _o, high, low, close in sorted(candles, key=lambda x: x[0]):
        if open_ms < opening_open_ms:
            continue
        # شمعة تبدأ عند/بعد السقف لا تُحتسب: الخروج بإغلاق السابقة
        if open_ms >= expiry_ms:
            if prev_close is None:
                break
            return result(prev_close, "EXPIRED", open_ms)
        if open_ms == opening_open_ms and opened_ms > opening_open_ms:
            high = low = close  # شمعة الفتح بإغلاقها فقط
        # 1) الوقف القائم عند بداية الشمعة أولًا (محافظ)
        if low <= stop:
            if partial_price is not None:
                reason = "SL_TRAIL"
            elif trail_active and stop > be_price:
                reason = "PROFIT_LOCK_EXIT"
            elif be_done or stop >= be_price:
                reason = "BE_EXIT"
            else:
                reason = "SL"
            return result(stop, reason, open_ms)
        # 2) مراحل الإدارة من قمة هذه الشمعة (تسري من التالية)
        if high > max_high:
            max_high = high
        reached_r = (max_high - entry) / risk
        if p["be_r"] is not None and not be_done and reached_r >= p["be_r"]:
            stop = max(stop, be_price)
            be_done = True
        if (p["partial_ratio"] > 0 and partial_price is None
                and tp1_eff is not None and high >= tp1_eff):
            partial_price = tp1_eff
            stop = max(stop, be_price)
            be_done = True
            tp_target = tp1_eff + p["runner_tp_r"] * risk
        if p["trail_r"] is not None:
            if p["trail_after_partial"] and partial_price is not None:
                candidate = max_high - p["trail_r"] * risk
                if candidate > stop:
                    stop = candidate
                    trail_active = True
            elif p["trail_act_r"] is not None and reached_r >= p["trail_act_r"]:
                candidate = max_high - p["trail_r"] * risk
                if candidate > stop:
                    stop = candidate
                    trail_active = True
        # 3) الهدف القائم بعد إدارة هذه الشمعة (TP1 أو هدف العدّاء)
        if tp_target is not None and high >= tp_target:
            return result(tp_target,
                          "TP2" if partial_price is not None else "TP1", open_ms)
        prev_close = close
        # 4) آخر شمعة بدأت قبل السقف: الخروج بإغلاقها (كما في القلب)
        if open_ms + CANDLE_MS >= expiry_ms:
            return result(close, "EXPIRED", open_ms)
    return {"exit": None, "reason": "UNRESOLVED", "partial_price": partial_price,
            "partial_ratio": p["partial_ratio"] if partial_price is not None else 0.0,
            "exit_open_ms": None}


def net_pct(entry, exit_price, partial_price=None, partial_ratio=0.0, fee_pct=FEE_PCT):
    """صافي % مرجّحًا بالإغلاق الجزئي إن وُجد، والعمولة مرة واحدة
    (نفس صيغة pnl.net_pnl_pct)."""
    gross = (exit_price / entry - 1.0) * 100.0
    if partial_price is not None and partial_ratio:
        gross = partial_ratio * ((partial_price / entry - 1.0) * 100.0) \
            + (1.0 - partial_ratio) * gross
    return gross - fee_pct


# ---------------------------------------------------------------- تجهيز الصفقات
def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


EXCLUSION_LABELS = {
    "type_unknown": "نوع إشارة غير معروف",
    "no_regime": "بلا market_regime معروف",
    "bad_symbol": "رمز غير صالح",
    "bad_entry": "سعر دخول غير صالح",
    "bad_tp": "هدف TP1 الأصلي غير صالح/غير قابل للاسترجاع",
    "risk_unknown": "مخاطرة أصلية غير قابلة للاسترجاع",
    "bad_opened_at": "opened_at غير صالح",
    "future_open": "فتح في المستقبل",
    "bad_closed_at": "closed_at قبل الفتح أو في المستقبل",
    "bad_partial_fields": "حقول إغلاق جزئي مسجلة تالفة",
    "before_since": "قبل --since",
    "filtered_regime": "خارج نظام السوق المطلوب",
    "filtered_type": "خارج نوع الإشارة المطلوب",
    "over_limit": "خارج --limit",
    "symbol_not_found": "رمز بلا شموع (مشطوب/غير موجود)",
    "candle_fetch_error": "فشل جلب الشموع",
    "candle_gap": "فجوة شموع",
    "candle_bad_data": "بيانات شموع تالفة",
    "unresolved": "غير محسومة بعد (شموع لا تغطي السقف)",
}


def prepare_trade(t, now_ms=None):
    """يرجع (dict جاهز | None, سبب الاستبعاد). كل رفض معدود بسببه."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    ttype = t.get("type", "official")
    if ttype not in TYPES:
        return None, "type_unknown"
    if t.get("market_regime") not in REGIMES:
        return None, "no_regime"
    symbol = t.get("symbol")
    if not isinstance(symbol, str) or not _SYMBOL_RE.match(symbol):
        return None, "bad_symbol"
    entry = _num(t.get("entry"))
    if not entry or entry <= 0:
        return None, "bad_entry"
    # TP1 الأصلي: initial_tp1 أولًا، لأن tps[0] بعد الجزئي هدف العدّاء
    partial_done = t.get("partial_done")
    if partial_done is True:
        pe, ratio = _num(t.get("partial_exit_price")), t.get("partial_ratio")
        ratio = TM_PARTIAL_RATIO if ratio is None else _num(ratio)
        if not pe or pe <= 0 or ratio is None or not (0 < ratio < 1):
            return None, "bad_partial_fields"
    elif partial_done is not None and partial_done is not False:
        return None, "bad_partial_fields"
    if t.get("initial_tp1") is not None:
        tp1 = _num(t.get("initial_tp1"))
    elif partial_done is True:
        tp1 = None  # tps[0] صار هدف العدّاء، والأصلي ضاع
    else:
        tps = t.get("tps")
        tp1 = _num(tps[0]) if isinstance(tps, (list, tuple)) and tps else None
    if not tp1 or tp1 <= entry:
        return None, "bad_tp"
    risk = _num(t.get("initial_risk"))
    if not risk or risk <= 0:
        # بديل فقط لو الوقف لم يُنقل قط: وقف تعادل/قفل يعطي مخاطرة وهمية
        moved = partial_done is True or t.get("be_done") \
            or t.get("sl_before_be") is not None \
            or t.get("sl_before_reversal_lock") is not None \
            or t.get("closed_reason") in ("BE_EXIT", "PROFIT_LOCK_EXIT", "SL_TRAIL")
        sl = _num(t.get("sl"))
        risk = (entry - sl) if (not moved and sl and 0 < sl < entry) else None
    if not risk or risk <= 0 or risk >= entry:
        return None, "risk_unknown"
    opened_ms = parse_ts_ms(t.get("opened_at"))
    if opened_ms is None:
        return None, "bad_opened_at"
    if opened_ms > now_ms:
        return None, "future_open"
    if t.get("closed_at") is not None:
        closed_ms = parse_ts_ms(t.get("closed_at"))
        if closed_ms is None or closed_ms < opened_ms or closed_ms > now_ms:
            return None, "bad_closed_at"
    return {
        "symbol": symbol, "type": ttype, "regime": t["market_regime"],
        "entry": entry, "sl0": entry - risk, "tp1": tp1,
        "risk_pct": risk / entry * 100.0,
        "opened_ms": opened_ms, "opened_at": t.get("opened_at"),
        "trade_id": t.get("trade_id") if isinstance(t.get("trade_id"), str) else None,
        "recorded_reason": t.get("closed_reason"),
        "recorded_partial": partial_done is True,
    }, None


def process_trade(p):
    """يرجع (سجل | None, سبب الاستبعاد | None). فشل صفقة لا يُسقط الكل."""
    try:
        candles = fetch_candles(p["symbol"], p["opened_ms"],
                                p["opened_ms"] + int(MAX_HOURS * 3_600_000) + CANDLE_MS)
    except CandleError as e:
        return None, e.reason
    if not candles:
        return None, "symbol_not_found"
    res = {}
    for name, rule in RULES.items():
        sim = simulate(p["entry"], p["sl0"], p["tp1"], p["opened_ms"], candles, rule)
        if sim["exit"] is None:
            res[name] = None
        else:
            n = net_pct(p["entry"], sim["exit"], sim["partial_price"],
                        sim["partial_ratio"])
            res[name] = {"exit": sim["exit"], "reason": sim["reason"],
                         "reason_label": reason_label(sim["reason"]),
                         "partial_price": sim["partial_price"],
                         "partial_ratio": sim["partial_ratio"],
                         "net": n, "r": n / p["risk_pct"]}
    return {**p, "res": res}, None


# ---------------------------------------------------------------- الإحصاء
def mean_ci(vals):
    n = len(vals)
    if n == 0:
        return None
    m = sum(vals) / n
    sd = statistics.stdev(vals) if n >= 2 else 0.0
    se = sd / math.sqrt(n) if n >= 2 else 0.0
    return m, m - 1.96 * se, m + 1.96 * se


def rule_stats(recs, name):
    nets = [r["res"][name]["net"] for r in recs]
    rs = [r["res"][name]["r"] for r in recs]
    if not nets:
        return {"n": 0, "wr": 0.0, "mean": 0.0, "mean_r": 0.0, "pf": None}
    wins = [x for x in nets if x > BE_BAND]
    # PF: إجمالي الربح الموجب / إجمالي الخسارة السالبة (كل الصفقات،
    # لا استبعاد منطقة التعادل من البسط والمقام كما كان سابقًا)
    gross_profit = sum(x for x in nets if x > 0)
    gross_loss = -sum(x for x in nets if x < 0)
    return {
        "n": len(nets), "wr": len(wins) / len(nets) * 100,
        "mean": sum(nets) / len(nets), "mean_r": sum(rs) / len(rs),
        "pf": (gross_profit / gross_loss) if gross_loss > 0 else None,
    }


def delta_stats(recs, name):
    """الفرق (قاعدة − baseline) لكل صفقة، مع هامش ثقة وفحص ثبات بين نصفَي الفترة."""
    diffs = [r["res"][name]["net"] - r["res"]["baseline"]["net"] for r in recs]
    m = mean_ci(diffs)
    if m is None:
        return None
    mean, lo, hi = m
    half = len(diffs) // 2
    first, second = diffs[:half], diffs[half:]
    stable = None
    if len(first) >= 5 and len(second) >= 5:
        a, b = sum(first) / len(first), sum(second) / len(second)
        if abs(a) < 1e-12 and abs(b) < 1e-12:
            stable = None  # القاعدة لم تغيّر أي نتيجة
        else:
            stable = (a > 0 and b > 0) or (a < 0 and b < 0)
    if len(diffs) < MIN_N:
        icon = "⚪"
    elif lo > 0:
        icon = "🟢"
    elif hi < 0:
        icon = "🔴"
    else:
        icon = "🟡"
    return {"mean": mean, "lo": lo, "hi": hi, "icon": icon, "stable": stable, "n": len(diffs)}


def fmt_pf(pf):
    return "∞ (بلا خسارة)" if pf is None else f"{pf:.2f}"


def print_group(title, recs, detailed=True):
    """recs مرتبة زمنيًا حسب opened_ms (مهم لفحص الثبات)."""
    n = len(recs)
    print(f"\n{SEP}\n{title} — n={n}\n{SEP}")
    if n == 0:
        print("لا صفقات.")
        return []
    base = rule_stats(recs, "baseline")
    print(f"خط الأساس (محرك إدارة البوت): نجاح {base['wr']:.0f}% | صافي/صفقة {base['mean']:+.2f}% | "
          f"R {base['mean_r']:+.2f} | PF {fmt_pf(base['pf'])}")
    if n < MIN_N:
        print(f"⚪ عيّنة صغيرة ({n}/{MIN_N}) — لا مقارنة بين القواعد (أي فرق هنا ضجيج غالبًا).")
        return []
    if not detailed:
        return []
    winners = []
    for name in RULES:
        if name == "baseline":
            continue
        s, d = rule_stats(recs, name), delta_stats(recs, name)
        st = {True: "ثبات ✔", False: "ثبات ✘", None: "ثبات —"}[d["stable"]]
        print(f"{name}: نجاح {s['wr']:.0f}% | صافي {s['mean']:+.2f}% | R {s['mean_r']:+.2f} | PF {fmt_pf(s['pf'])}\n"
              f"    Δ مقابل خط الأساس {d['mean']:+.2f}% [{d['lo']:+.2f}, {d['hi']:+.2f}] {d['icon']} | {st}")
        if d["icon"] == "🟢" and d["stable"]:
            winners.append((name, d["mean"]))
    return winners


# ---------------------------------------------------------------- التشغيل
def parse_since(s):
    """--since بنفس ساعة opened_at، فيُطبَّق عليه نفس إزاحة UTC."""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            t = dt.datetime.strptime(s, fmt)
        except (TypeError, ValueError):
            continue
        t = t.replace(tzinfo=dt.timezone.utc) - dt.timedelta(hours=OPENED_AT_UTC_OFFSET_H)
        return t
    return None


def _positive_int(value):
    try:
        ivalue = int(value, 10)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"ليس عددًا صحيحًا: {value!r}")
    if ivalue <= 0:
        raise argparse.ArgumentTypeError("يجب أن يكون أكبر من صفر")
    return ivalue


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=None, help="فقط الصفقات المفتوحة بعد هذا الوقت (مثلاً لحظة Reset)")
    ap.add_argument("--regime", choices=REGIMES, default=None)
    ap.add_argument("--type", choices=TYPES, default=None)
    ap.add_argument("--limit", type=_positive_int, default=None, help="أحدث N صفقة فقط (للتجربة السريعة)")
    ap.add_argument("--workers", type=_positive_int, default=4)
    ap.add_argument("--dump", default=None, help="مسار ملف JSON لحفظ نتائج كل صفقة")
    args = ap.parse_args(argv)
    if args.workers > 16:
        print("⚠️ --workers أكبر من 16 — يُستخدم 16 حماية لحد Binance")
        args.workers = 16

    since_dt = parse_since(args.since) if args.since else None
    if args.since and since_dt is None:
        print("❌ صيغة --since غير صحيحة، المطلوب: 'YYYY-MM-DD HH:MM:SS' أو 'YYYY-MM-DD'",
              file=sys.stderr)
        return 2
    since_ms = int(since_dt.timestamp() * 1000) if since_dt else None

    try:
        trades, notes = load_all_trades()
    except DataError as e:
        print(f"❌ {_redact_secrets(e)}", file=sys.stderr)
        return 1
    print("📥 مصدر البيانات: Gist (النشط + كل الأرشيف)")
    for n in notes:
        print(f"   - {n}")
    print(f"   إجمالي المحمَّل بعد إزالة التكرار: {len(trades)} صفقة")

    now_ms = int(time.time() * 1000)
    prepared, skipped = [], {}
    for t in trades:
        p, why = prepare_trade(t, now_ms=now_ms)
        if p is None:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        if since_ms is not None and p["opened_ms"] < since_ms:
            skipped["before_since"] = skipped.get("before_since", 0) + 1
            continue
        if args.regime and p["regime"] != args.regime:
            skipped["filtered_regime"] = skipped.get("filtered_regime", 0) + 1
            continue
        if args.type and p["type"] != args.type:
            skipped["filtered_type"] = skipped.get("filtered_type", 0) + 1
            continue
        prepared.append(p)
    prepared.sort(key=lambda p: p["opened_ms"])
    if args.limit and len(prepared) > args.limit:
        skipped["over_limit"] = len(prepared) - args.limit
        prepared = prepared[-args.limit:]
    print(f"   مؤهلة للمحاكاة: {len(prepared)}")
    if skipped:
        print("   مستبعدة (معدودة بالسبب): " + " | ".join(
            f"{EXCLUSION_LABELS.get(k, k)}: {v}"
            for k, v in sorted(skipped.items(), key=lambda kv: -kv[1])))
    if not prepared:
        print("❌ لا توجد صفقات مؤهلة (تحتاج market_regime + entry + "
              "initial_risk + TP1 أصلي).", file=sys.stderr)
        return 1

    print(f"⏳ جلب الشموع ({CANDLE_INTERVAL}) ومحاكاة {len(RULES)} قاعدة لكل صفقة…")
    records, sim_skipped = [], {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, (rec, why) in enumerate(pool.map(process_trade, prepared), 1):
            if rec is None:
                sim_skipped[why] = sim_skipped.get(why, 0) + 1
            else:
                records.append(rec)
            if i % 25 == 0 or i == len(prepared):
                print(f"   {i}/{len(prepared)}")

    # مقارنة مزدوجة عادلة: فقط الصفقات التي حُسمت تحت كل القواعد
    paired = [r for r in records if all(v is not None for v in r["res"].values())]
    unresolved = len(records) - len(paired)
    if unresolved:
        sim_skipped["unresolved"] = unresolved
    paired.sort(key=lambda r: r["opened_ms"])
    print(f"✅ محاكاة مكتملة: {len(paired)} صفقة محسومة تحت كل القواعد")
    if sim_skipped:
        print("   مستبعدة من المقارنة (معدودة بالسبب): " + " | ".join(
            f"{EXCLUSION_LABELS.get(k, k)}: {v}"
            for k, v in sorted(sim_skipped.items(), key=lambda kv: -kv[1])))
    if not paired:
        print("❌ لا صفقات محسومة لإجراء المقارنة.", file=sys.stderr)
        return 1

    # فحص أمانة المحاكاة: هل خط الأساس يعيد إنتاج النتائج المسجّلة فعلًا؟
    comparable_reasons = ("TP1", "TP2", "SL", "BE_EXIT", "PROFIT_LOCK_EXIT",
                          "SL_TRAIL", "EXPIRED")
    comparable = [r for r in paired if r["recorded_reason"] in comparable_reasons]
    external = [r for r in paired
                if r["recorded_reason"] in ("REGIME_EXIT", "REVERSAL_EXIT")]
    other_reason = len(paired) - len(comparable) - len(external)
    if comparable:
        ok = sum(1 for r in comparable
                 if r["res"]["baseline"]["reason"] == r["recorded_reason"])
        partial_ok = sum(1 for r in comparable
                         if (r["res"]["baseline"]["partial_price"] is not None)
                         == r["recorded_partial"])
        rate = ok / len(comparable) * 100
        print(f"🔎 أمانة المحاكاة: خط الأساس طابق سبب الإغلاق المسجّل في "
              f"{ok}/{len(comparable)} صفقة ({rate:.0f}%)، وطابق حدوث الإغلاق "
              f"الجزئي في {partial_ok}/{len(comparable)}.")
        print(f"   مستبعدة من الفحص بعدّ صريح: حماية انقلاب/انعكاس "
              f"{len(external)} | سبب مسجل آخر/غائب {other_reason}.")
        if rate < 90:
            print("   ⚠️ أقل من 90%: النتائج أدناه غير موثوقة. راجع المنطقة الزمنية "
                  "(OPENED_AT_UTC_OFFSET_HOURS) أو إعدادات TM_* أو فجوات الشموع "
                  "قبل الاعتماد على أي استنتاج.")

    # ---- التقارير ----
    print_group("📊 الكل (كل الأنظمة والأنواع)", paired, detailed=False)
    all_winners = {}
    for regime in REGIMES:
        if args.regime and regime != args.regime:
            continue
        group = [r for r in paired if r["regime"] == regime]
        all_winners[regime] = print_group(REGIME_LABEL[regime], group)
        for ttype in TYPES:
            sub = [r for r in group if r["type"] == ttype]
            if sub:
                print_group(f"{REGIME_LABEL[regime]} × {TYPE_SHORT[ttype]}", sub)

    # ---- الخلاصة ----
    print(f"\n{SEP}\n🏁 الخلاصة (على مستوى نظام السوق، n ≥ {MIN_N})\n{SEP}")
    for regime, winners in all_winners.items():
        if not winners:
            print(f"{REGIME_LABEL[regime]}: لا قاعدة أثبتت تفوقًا ثابتًا على خط الأساس → أبقِ قاعدة البوت الحالية.")
        else:
            best = ", ".join(f"{n} ({d:+.2f}%/صفقة)" for n, d in sorted(winners, key=lambda x: -x[1]))
            print(f"{REGIME_LABEL[regime]}: مرشّحة للتجربة على المحفظة الورقية: {best}")
    print("\nتحذيرات:")
    print(f"- اختبرنا {len(RULES) - 1} قاعدة في عدة خلايا: بعض نتائج 🟢 ستظهر بالصدفة. اعتمد فقط ما ثبت بالنصفين (ثبات ✔) "
          f"وأعد الفحص لاحقًا على صفقات جديدة قبل التطبيق.")
    print("- المحاكاة تفترض تنفيذًا بسعر الوقف/الهدف نفسه بدون slippage، ولا تحاكي حمايتي انقلاب السوق والانعكاس.")
    print("- الصفقات المغلقة فقط (المفتوحة حاليًا غير مشمولة)، والفرق Δ تقريبي (فاصل ثقة 95% طبيعي).")
    if LOAD_PARTIAL:
        print("- ⚠️ هذه النتائج ناقصة (ALLOW_PARTIAL=1) وسيخرج التشغيل برمز فاشل.")

    if args.dump:
        try:
            with open(args.dump, "w", encoding="utf-8") as f:
                json.dump(paired, f, ensure_ascii=False)
        except OSError as e:
            print(f"❌ تعذّر حفظ --dump: {_safe_error(e)}", file=sys.stderr)
            return 1
        print(f"💾 حُفظت نتائج {len(paired)} صفقة في {args.dump}")
    return 1 if LOAD_PARTIAL else 0


if __name__ == "__main__":
    sys.exit(main())
