"""
paper_trading.py — محفظة وهمية حقيقية (Paper Trading)
========================================================
منفصل بالكامل عن scanner.py: Gist خاص به + بوت Telegram خاص به، ولا يخزّن أي
شيء في Gist السكانر الأصلي. الملف الوحيد الذي يربطه بالسكانر هو استدعاء
الدالة run_cycle() من داخل scanner.py عند كل دورة فحص (لأن الإشارات الأربعة
—رسمية/مبكرة/انفجار/تجريبية— تُولَّد هناك فقط ولا يوجد مكان آخر يلتقطها).

المنطق:
- رأس مال وهمي ثابت = PAPER_CAPITAL (افتراضيًا 400$)
- حجم كل صفقة ثابت = PAPER_CAPITAL / PAPER_MAX_POSITIONS (افتراضيًا 400/8 = 50$)
- حد أقصى PAPER_MAX_POSITIONS صفقة مفتوحة في نفس الوقت (افتراضيًا 8)
- لو الرصيد المتاح < حجم الصفقة، أو عدد الصفقات المفتوحة وصل الحد الأقصى
  → الإشارة تُتفوّت بدون تنفيذ وهمي (نفس منطق التداول الحقيقي تمامًا)
- يدخل في كل الأنواع الأربعة (رسمية/مبكرة/انفجار/تجريبية) بدون استثناء
- الرصيد يتحرك فعليًا: يُخصم عند الفتح ويُعاد (+ الربح/الخسارة الصافية بعد
  عمولة التداول) عند الإغلاق — وليس مجرد تقرير نهائي

المحافظ الفرعية (Sub-portfolios) — تحديث:
- بجانب المحفظة الرئيسية أعلاه (تبقى كما هي بالضبط: تتداول كل الإشارات وترسل تيليجرام)،
  توجد 4 محافظ وهمية مستقلة، واحدة لكل نوع إشارة (official/early/breakout/experimental)،
  رأس مال كل واحدة SUB_CAPITAL (افتراضيًا 400$).
- كل إشارة من نوع معيّن تُحسب كصفقة داخل محفظة نوعها فقط، وعند إغلاقها يُحسب الربح/الخسارة
  من رصيد تلك المحفظة. المحافظ الفرعية لا ترسل أي شيء لتيليجرام (حساب داخلي فقط).
- كل محفظة فرعية مستقلة تمامًا عن الرئيسية وعن بعضها: امتلاء الرئيسية أو محفظة نوع آخر
  لا يمنع فتح صفقة في محفظة النوع (لذلك مقارنتها أنظف لجودة كل نوع).
- الحالة تُحفظ في ملف جديد واحد (paper_sub_portfolios.json) داخل نفس Gist المحفظة،
  والصفقات المغلقة تدخل نفس السجل النشط/الأرشيف مع الحقل "portfolio" (مثل "sub_early")؛
  الصفقات بدون هذا الحقل = المحفظة الرئيسية (توافق كامل مع الأرشيف القديم).
- حمايتا انقلاب السوق وحارس الانعكاس مطبقتان هنا بنفس منطق scanner.py وعتباته؛
  يمرّر scanner.py نظام السوق وكاشف الانعكاس إلى run_cycle (وسيطان اختياريان
  بتوافق رجعي)، فيقيس الأداء الورقي سياسة البوت الحقيقي كاملة.
- التنبيهات تُرسل بعد نجاح حفظ الحالة فقط («مرة واحدة على الأكثر» مثل scanner.py)،
  وكل صفقة تحمل trade_id ثابتًا، وإغلاق التعادل سببه BE_EXIT وقفل الربح PROFIT_LOCK_EXIT.
"""

import os
import time
import json
import math
import re
import uuid
import requests

# ---------------- إعدادات عامة ----------------
# محلل بيئة مركزي بسلوك متسق (نفس قاعدة scanner.py): القيمة السليمة داخل
# المجال تُستخدم كما هي، والفاسدة أو خارج المجال تعود للافتراضي الآمن مع تحذير
# صريح في السجل — لا انهيار عند الاستيراد ولا تعطيل صامت ولا قسمة على صفر.
def _env_raw(name, fallback_name=None):
    value = os.environ.get(name)
    if (value is None or value == "") and fallback_name:
        value = os.environ.get(fallback_name)
    return value


def _env_float(name, default, lo, hi, fallback_name=None):
    raw = _env_raw(name, fallback_name)
    if raw is None or raw == "":
        return float(default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        print(f"⚠️ [محفظة وهمية] {name}={raw!r} غير رقمي — استُخدم الافتراضي {default}")
        return float(default)
    if not math.isfinite(value) or not (lo <= value <= hi):
        print(f"⚠️ [محفظة وهمية] {name}={raw!r} خارج المجال [{lo}, {hi}] — استُخدم الافتراضي {default}")
        return float(default)
    return value


def _env_int(name, default, lo, hi, fallback_name=None):
    raw = _env_raw(name, fallback_name)
    if raw is None or raw == "":
        return int(default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        print(f"⚠️ [محفظة وهمية] {name}={raw!r} غير صحيح — استُخدم الافتراضي {default}")
        return int(default)
    if not (lo <= value <= hi):
        print(f"⚠️ [محفظة وهمية] {name}={raw!r} خارج المجال [{lo}, {hi}] — استُخدم الافتراضي {default}")
        return int(default)
    return value


def _env_bool(name, default=True):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return bool(default)
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    print(f"⚠️ [محفظة وهمية] {name}={raw!r} قيمة منطقية غامضة — استُخدم الافتراضي {default}")
    return bool(default)


PAPER_CAPITAL = _env_float("PAPER_CAPITAL", 400, 0.01, 1e12)
PAPER_MAX_POSITIONS = _env_int("PAPER_MAX_POSITIONS", 8, 1, 1000)
PAPER_POSITION_SIZE = round(PAPER_CAPITAL / PAPER_MAX_POSITIONS, 8)
# العمولة والسقف الزمني يطابقان scanner.py افتراضيًا: إن لم تُضبط قيمتا المحفظة
# الخاصتان تُقرأ قيمتا الماسح نفسهما حتى لا ينحرف القياس عن البوت الحقيقي بصمت.
PAPER_TRADING_FEE_PCT = _env_float("PAPER_TRADING_FEE_PCT", 0.2, 0, 100, fallback_name="TRADING_FEE_PCT")
PAPER_TIME_STOP_HOURS = _env_float("PAPER_TIME_STOP_HOURS", 96, 0.01, 24 * 365, fallback_name="TIME_STOP_HOURS")
# إطار شموع المراقبة نفسه الذي يبنيه scanner.py في monitor_map (لشمعة الفتح والفجوات)
MONITOR_INTERVAL = os.environ.get("MONITOR_INTERVAL", "5m")
if MONITOR_INTERVAL not in {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"}:
    print(f"⚠️ [محفظة وهمية] MONITOR_INTERVAL={MONITOR_INTERVAL!r} غير مدعوم — استُخدم 5m")
    MONITOR_INTERVAL = "5m"

# ---------------- محرك إدارة الصفقات (نفس ثوابت scanner.py — احتفظ بالقيم متطابقة) ----------------
# مراحل: Breakeven عند +1R -> إغلاق جزئي 50% عند TP1 (1.5R) -> Trailing على العداء بهدف TP2.
# المال هنا حقيقي وهمي: الجزئي يُرجع نصيبه من الرصيد فورًا، والباقي يُغلق لاحقًا (trailing/TP2/زمن).
TM_ENABLED = _env_bool("TM_ENABLED", True)
TM_BE_TRIGGER_R = _env_float("TM_BE_TRIGGER_R", 1.0, 0.01, 100)
TM_PARTIAL_TP_R = _env_float("TM_PARTIAL_TP_R", 1.5, 0.01, 100)
TM_PARTIAL_RATIO = _env_float("TM_PARTIAL_RATIO", 0.5, 0.01, 0.99)
TM_RUNNER_TP_R = _env_float("TM_RUNNER_TP_R", 1.5, 0.01, 100)
TM_TRAIL_R_MULT = _env_float("TM_TRAIL_R_MULT", 1.0, 0.01, 100)

# ---------------- حمايتا انقلاب السوق وحارس الانعكاس (مطابقة scanner.py) ----------------
# نفس أسماء متغيرات البيئة وافتراضياتها وعتباتها في البوت الحقيقي، حتى يقيس
# الأداء الورقي السياسة نفسها لا نسخة أخف منها. بيانات الانقلاب والانعكاس
# يمرّرها scanner.py إلى run_cycle؛ غيابها (مستدعٍ قديم) = لا فعل، كفشل
# كشف آمن في البوت الحقيقي، لا اختراع إشارة حماية.
REGIME_PROTECT_ENABLED = _env_bool("REGIME_PROTECT_ENABLED", True)
REGIME_PROTECT_ON = {x.strip() for x in os.environ.get("REGIME_PROTECT_ON", "trending_down").split(",") if x.strip()}
if not REGIME_PROTECT_ON or not REGIME_PROTECT_ON.issubset({"trending_up", "ranging", "trending_down"}):
    print(f"⚠️ [محفظة وهمية] REGIME_PROTECT_ON غير صالح {sorted(REGIME_PROTECT_ON)} — استُخدم الافتراضي trending_down")
    REGIME_PROTECT_ON = {"trending_down"}
REGIME_PROTECT_MIN_PROFIT_PCT = _env_float("REGIME_PROTECT_MIN_PROFIT_PCT", 0.4, 0, 1000)
REGIME_PROTECT_CLOSE_LOSS_R = _env_float("REGIME_PROTECT_CLOSE_LOSS_R", 0.5, 0, 10)
REVERSAL_CHECK_ENABLED = _env_bool("REVERSAL_CHECK_ENABLED", True)
REVERSAL_MIN_HOURS = _env_float("REVERSAL_MIN_HOURS", 2, 0, 10000)
REVERSAL_PROFIT_LOCK_R = _env_float("REVERSAL_PROFIT_LOCK_R", 0.5, 0, 10)
REVERSAL_EXIT_MAX_LOSS_R = _env_float("REVERSAL_EXIT_MAX_LOSS_R", 0.6, 0.000001, 10)
SCAN_INTERVAL = os.environ.get("SCAN_INTERVAL", "1h")
if SCAN_INTERVAL not in {"15m", "1h", "4h", "1d"}:
    print(f"⚠️ [محفظة وهمية] SCAN_INTERVAL={SCAN_INTERVAL!r} غير مدعوم — استُخدم 1h")
    SCAN_INTERVAL = "1h"

# ---------------- المحافظ الفرعية (واحدة لكل نوع إشارة) ----------------
SIGNAL_TYPES = ("official", "early", "breakout", "experimental")
SUB_ENABLED = _env_bool("PAPER_SUB_ENABLED", True)
SUB_CAPITAL = _env_float("PAPER_SUB_CAPITAL", 400, 0.01, 1e12)
# نفس منطق المحفظة الرئيسية افتراضيًا: 8 شرائح × 50$. يمكن تغييره بمتغيرات البيئة.
SUB_MAX_POSITIONS = _env_int("PAPER_SUB_MAX_POSITIONS", PAPER_MAX_POSITIONS, 1, 1000)
SUB_POSITION_SIZE = round(SUB_CAPITAL / SUB_MAX_POSITIONS, 8)
SUB_STATE_FILE = "paper_sub_portfolios.json"   # {type: {"balance": {...}, "positions": [...]}}

# ---------------- بوت Telegram الخاص بالمحفظة الوهمية (منفصل كليًا عن بوت السكانر) ----------------
# يمكن تجاوزهما عبر متغيرات بيئة PAPER_TELEGRAM_TOKEN / PAPER_TELEGRAM_CHAT_ID (GitHub Secrets)،
# والقيم هنا هي القيم التي أُنشئ بها البوت الجديد عبر BotFather.
PAPER_TELEGRAM_TOKEN = os.environ.get("PAPER_TELEGRAM_TOKEN", "")
PAPER_TELEGRAM_CHAT_ID = os.environ.get("PAPER_TELEGRAM_CHAT_ID", "")

# ---------------- Gist الخاص بالمحفظة الوهمية (منفصل كليًا عن Gist السكانر) ----------------
# GIST_TOKEN نفسه المستخدم في السكانر (توكن GitHub الشخصي بصلاحية gist) يُعاد استخدامه هنا
# تلقائيًا لأنه ينتمي لنفس الحساب ويملك صلاحية الكتابة على أي Gist خاص به — لا داعي لتوكن جديد،
# فقط PAPER_GIST_ID مختلف. ضبطه إلزامي عبر GitHub Secret PAPER_GIST_ID
# (كان معرّف Gist حقيقي مكتوبًا بالكود سابقًا — تسريب لمعرّف بيانات شخصي مع كل نسخة منشورة).
PAPER_GIST_TOKEN = os.environ.get("PAPER_GIST_TOKEN") or os.environ.get("GIST_TOKEN")
PAPER_GIST_ID = os.environ.get("PAPER_GIST_ID", "")

BALANCE_FILE = "paper_balance.json"
POSITIONS_FILE = "paper_positions.json"
CLOSED_FILE = "paper_closed_trades.json"          # السجل النشط: أحدث الصفقات فقط (قراءة سريعة)
ACTIVE_HISTORY_SIZE = 150  # عدد الصفقات المغلقة بالسجل النشط قبل ترحيل الأقدم للأرشيف (مثل السكانر الأصلي)

# ---------------- أرشيف الصفقات المغلقة (نفس منطق scanner.py بالضبط) ----------------
# بدل حذف الصفقات الأقدم من ACTIVE_HISTORY_SIZE نهائيًا، تُرحَّل لملفات أرشيف مرقّمة
# داخل Gist أرشيف مخصص (يبدأ بنفس الـGist الرئيسي، وينتقل تلقائيًا لـGist أرشيف جديد
# عند الاقتراب من حد GitHub الفعلي 300 ملف/Gist) — لا يُفقد أي شيء أبدًا.
ARCHIVE_PREFIX = "paper_closed_trades_archive_"    # بادئة ملفات الأرشيف المرقّمة
ARCHIVE_CHUNK_SIZE = 150                           # حد أقصى للصفقات بكل ملف أرشيف
ARCHIVE_CHAIN_FILE = "paper_archive_gists_chain.json"  # بالـGist الرئيسي: سلسلة معرّفات Gists الأرشيف (الأخير = النشط للكتابة)
ARCHIVE_INDEX_FILE = "paper_archive_index.json"    # فهرس صغير: أي Gist أرشيف آخر تحديث له
MAX_ARCHIVE_FILES_BEFORE_ROTATE = 280              # هامش أمان قبل حد GitHub (300 ملف/Gist)


class GistFetchError(Exception):
    pass


class GistContentError(Exception):
    """يُرفع عند تعذّر قراءة ملف JSON من Gist قراءة كاملة وسليمة — بدل اعتباره فارغًا
    (وكتابة فوقه = فقدان صفقات)."""
    pass


# ---------------- تنقية الأسرار من السجلات والتنبيهات ----------------
# رابط طلب تيليجرام يتضمن السر، ورسالة الاستثناء الخام قد تطبع الرابط كاملًا.
# كل رسائل الخطأ تمر هنا أولًا، مع بقاء نوع الخطأ ظاهرًا للتشخيص.

def _redact_secrets(value):
    """يحجب قيم الأسرار المعروفة وأنماطها الشائعة من أي نص قبل طباعته أو إرساله."""
    text = "" if value is None else str(value)
    secret_values = set()
    for secret in (PAPER_TELEGRAM_TOKEN, PAPER_GIST_TOKEN):
        if secret and len(str(secret)) >= 8:
            secret_values.add(str(secret))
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
    """صيغة تشخيصية آمنة للاستثناء: النوع والرسالة منقّاة من الأسرار."""
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


def _is_finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# ---------------- Gist helpers (نسخة مستقلة، تستهدف PAPER_GIST_ID فقط) ----------------

def _gist_headers():
    return {"Authorization": f"token {PAPER_GIST_TOKEN}", "Accept": "application/vnd.github+json"}


def _require_gist_config():
    """غياب إعدادات الحفظ خطأ صريح يوقف الدورة، لا دورة وهمية برأس مال جديد
    تُرسل رسائلها ثم يفشل حفظها بصمت وتتكرر من الصفر كل مرة."""
    if not PAPER_GIST_TOKEN or not PAPER_GIST_ID:
        raise GistFetchError(
            "PAPER_GIST_TOKEN/GIST_TOKEN أو PAPER_GIST_ID غير موجودين — أُوقفت دورة المحفظة الوهمية")


def _gist_get_all_files():
    _require_gist_config()
    try:
        r = requests.get(f"https://api.github.com/gists/{PAPER_GIST_ID}", headers=_gist_headers(), timeout=15)
        r.raise_for_status()
        files = r.json().get("files", {})
        if not isinstance(files, dict):
            raise ValueError("حقل files في رد Gist ليس قاموسًا")
        return files
    except GistFetchError:
        raise
    except Exception as e:
        raise GistFetchError(f"تعذّر قراءة ملفات Gist المحفظة الوهمية: {_safe_error(e)}") from e


def _read_json_value(entry, name="", expected_type=None):
    """مسار قراءة موحد لكل ملفات الحالة: المحتوى المقتطع يُجلب كاملًا من رابطه
    الخام ويُتحقق من طوله بالبايتات، والتالف أو فارغ المحتوى خطأ صريح —
    لا يُعتبر فارغًا أبدًا فلا يُكتب فوق حالة حقيقية. يرجع None فقط إن غاب
    الملف أصلًا (entry is None)، وهو الفراغ المشروع الوحيد."""
    if entry is None:
        return None
    if not isinstance(entry, dict):
        raise GistContentError(f"{name}: بيانات الملف في رد Gist ليست قاموسًا")

    def _parse(text):
        if text is None or str(text).strip() == "":
            raise ValueError("المحتوى فارغ")
        data = json.loads(text)
        if expected_type is not None and not isinstance(data, expected_type):
            raise ValueError(f"المحتوى ليس {expected_type.__name__}")
        return data

    content = entry.get("content")
    size = entry.get("size") or 0
    truncated = bool(entry.get("truncated"))
    if not truncated and content is not None:
        # تحقق الطول: محتوى أقصر من الحجم المعلن مقتطع ولو لم يُعلَّم كذلك
        if size and len(str(content).encode("utf-8")) < size:
            truncated = True
        else:
            try:
                return _parse(content)
            except Exception:
                truncated = True  # جرّب الرابط الخام قبل الحكم بالتلف
    raw_url = entry.get("raw_url")
    if not raw_url:
        raise GistContentError(f"{name}: المحتوى مقتطع/غير صالح ولا يوجد raw_url")
    try:
        r = requests.get(raw_url, headers=_gist_headers(), timeout=30)
        r.raise_for_status()
        r.encoding = "utf-8"
        if size and len(r.content) < size:
            raise ValueError(f"المحتوى الخام أقصر من الحجم المعلن ({len(r.content)} < {size})")
        return _parse(r.text)
    except GistContentError:
        raise
    except Exception as e:
        raise GistContentError(f"{name}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e


def _read_json_list(entry, name=""):
    data = _read_json_value(entry, name, list)
    return data if data is not None else []


def _read_json_dict(entry, name=""):
    return _read_json_value(entry, name, dict)


def _trade_fingerprint(trade):
    """بصمة محتوى كاملة للصفقة القديمة بلا معرف ثابت: لا يُحذف إلا المتطابق
    تمامًا في كل الحقول، فلا تضيع صفقتان مختلفتان تشتركان في الرمز والوقت."""
    try:
        return json.dumps(trade, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return repr(trade)


def _trade_key(trade):
    trade_id = trade.get("trade_id") if isinstance(trade, dict) else None
    if isinstance(trade_id, str) and trade_id:
        return ("id", trade_id)
    return ("fp", _trade_fingerprint(trade))


def _dedupe_trades(trades):
    seen, merged = set(), []
    for trade in trades or []:
        if not isinstance(trade, dict):
            continue
        key = _trade_key(trade)
        if key in seen:
            continue
        seen.add(key)
        merged.append(trade)
    return merged


def _gist_get_all_files_for(gist_id):
    """مثل _gist_get_all_files لكن لأي معرف Gist — يُستخدم لقراءة ملفات Gist أرشيف
    منفصل لو كان مختلفًا عن الـGist الرئيسي (PAPER_GIST_ID)."""
    if not PAPER_GIST_TOKEN or not gist_id:
        raise GistFetchError("توكن Gist أو معرف أرشيفه غير موجودين")
    try:
        r = requests.get(f"https://api.github.com/gists/{gist_id}", headers=_gist_headers(), timeout=15)
        r.raise_for_status()
        files = r.json().get("files", {})
        if not isinstance(files, dict):
            raise ValueError("حقل files في رد Gist ليس قاموسًا")
        return files
    except Exception as e:
        raise GistFetchError(f"تعذّر قراءة ملفات Gist أرشيف المحفظة الوهمية {gist_id}: {_safe_error(e)}") from e


def _create_new_gist(description="Paper Trading - أرشيف صفقات وهمية إضافي"):
    """ينشئ Gist خاص جديد (يبدأ بملف README بسيط) ويرجع معرفه — يُستخدم عند تدوير الأرشيف."""
    payload = {
        "description": description,
        "public": False,
        "files": {"README.md": {"content": "أرشيف صفقات مغلقة للمحفظة الوهمية — يُدار تلقائيًا، لا تعدّل يدويًا."}},
    }
    r = requests.post("https://api.github.com/gists", headers=_gist_headers(), json=payload, timeout=20)
    r.raise_for_status()
    return r.json()["id"]


def _read_archive_chain(main_gist_files):
    """سلسلة أرشيفات صارمة: الغياب = سلسلة فارغة مشروعة، والتلف خطأ صريح —
    لا تُستبدل بصمت فتصبح الأرشيفات القديمة غير قابلة للوصول."""
    entry = main_gist_files.get(ARCHIVE_CHAIN_FILE)
    if entry is None:
        return []
    chain = _read_json_list(entry, ARCHIVE_CHAIN_FILE)
    if not all(isinstance(x, str) and x for x in chain):
        raise GistContentError(f"{ARCHIVE_CHAIN_FILE}: عناصر السلسلة ليست معرفات نصية")
    return chain


def get_active_archive_gist(main_gist_files):
    """يرجع (معرف Gist الأرشيف النشط حاليًا للكتابة، سلسلة الـGists، ملفاته الحالية).
    ينشئ Gist أرشيف جديد تلقائيًا لو عدد ملفات الأرشيف بالنشط الحالي يقارب حد GitHub
    الفعلي (300 ملف/Gist) — بنفس منطق get_active_archive_gist في scanner.py."""
    chain = _read_archive_chain(main_gist_files)

    if not chain:
        new_id = _create_new_gist()
        return new_id, [new_id], {}

    active_id = chain[-1]
    active_files = main_gist_files if active_id == PAPER_GIST_ID else _gist_get_all_files_for(active_id)

    archive_count = sum(1 for fn in active_files if fn.startswith(ARCHIVE_PREFIX))
    if archive_count >= MAX_ARCHIVE_FILES_BEFORE_ROTATE:
        new_id = _create_new_gist()
        chain.append(new_id)
        return new_id, chain, {}

    return active_id, chain, active_files


def archive_overflow(overflow_trades, main_gist_files):
    """يوزّع الصفقات القديمة الفائضة على ملفات أرشيف مرقّمة داخل Gist أرشيف نشط،
    قابلًا لإعادة التنفيذ دون تضاعف: قبل الإلحاق تُقرأ ملفات وجهة الأرشيف
    ويُستبعد المؤرشف أصلًا بمعرفه أو بصمته الكاملة وبعدد النسخ.
    يرجع: (معرف Gist الأرشيف المستهدف, ملفات الأرشيف المطلوب كتابتها,
    ملفات إضافية للـGist الرئيسي [سلسلة الـGists + الفهرس] إن تغيّرت)."""
    main_updates = {}
    if not overflow_trades:
        return None, {}, main_updates

    old_chain = _read_archive_chain(main_gist_files)
    target_gist_id, chain, archive_files = get_active_archive_gist(main_gist_files)
    if chain != old_chain:
        main_updates[ARCHIVE_CHAIN_FILE] = json.dumps(chain, ensure_ascii=False)

    archive_names = sorted(fn for fn in archive_files if fn.startswith(ARCHIVE_PREFIX))
    # كل ما هو مؤرشف أصلًا في الوجهة، بعدّ النسخ حتى لا تُحذف نسخة مشروعة مكررة المحتوى
    already = {}
    for name in archive_names:
        for trade in _read_json_list(archive_files[name], name):
            if isinstance(trade, dict):
                key = _trade_key(trade)
                already[key] = already.get(key, 0) + 1
    remaining = []
    for trade in overflow_trades:
        if not isinstance(trade, dict):
            continue
        key = _trade_key(trade)
        if already.get(key, 0) > 0:
            already[key] -= 1
            continue
        remaining.append(trade)

    if archive_names:
        last_name = archive_names[-1]
        try:
            idx = int(last_name[len(ARCHIVE_PREFIX):].replace(".json", ""))
        except ValueError as e:
            raise GistContentError(f"{last_name}: رقم ملف الأرشيف غير صالح") from e
        last_content = _read_json_list(archive_files[last_name], last_name)
    else:
        idx = 1
        last_content = []

    files_to_write = {}
    space = ARCHIVE_CHUNK_SIZE - len(last_content)
    appended_to_last = False
    if space > 0 and remaining:
        last_content.extend(remaining[:space])
        remaining = remaining[space:]
        appended_to_last = True
        files_to_write[f"{ARCHIVE_PREFIX}{idx:04d}.json"] = json.dumps(
            last_content, ensure_ascii=False, separators=(",", ":")
        )
    elif not archive_names and not remaining:
        pass

    while remaining:
        idx += 1
        chunk = remaining[:ARCHIVE_CHUNK_SIZE]
        remaining = remaining[ARCHIVE_CHUNK_SIZE:]
        files_to_write[f"{ARCHIVE_PREFIX}{idx:04d}.json"] = json.dumps(
            chunk, ensure_ascii=False, separators=(",", ":")
        )

    # الفهرس مشتق: تلفه لا يوقف الحفظ ولا يُستبدل بصمت أعمى؛ يُعاد بناؤه
    # للهدف الحالي من ملفاته الفعلية مع تحذير، وتبقى مداخل غيره كما قُرئت إن صلحت.
    try:
        index_entry = main_gist_files.get(ARCHIVE_INDEX_FILE)
        index = _read_json_dict(index_entry, ARCHIVE_INDEX_FILE) if index_entry else {}
        if index is None:
            index = {}
    except GistContentError as e:
        print(f"⚠️ [محفظة وهمية] فهرس الأرشيف تالف وسيُعاد بناؤه للهدف الحالي: {_safe_error(e)}")
        index = {}
    new_files = len(files_to_write) - (1 if appended_to_last else 0)
    index[target_gist_id] = {
        "last_updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "archive_files_count": len(archive_names) + new_files,
    }
    main_updates[ARCHIVE_INDEX_FILE] = json.dumps(index, ensure_ascii=False)

    return target_gist_id, files_to_write, main_updates


def _gist_patch_files(files_dict, gist_id=None):
    """يحفظ عدة ملفات دفعة واحدة داخل Gist معيّن. الأخطاء الدائمة لا تُعاد،
    وزمن انتظار الخادم عند التقييد يُحترم بسقف، ورسائل الخطأ منقّاة من الأسرار."""
    target_id = gist_id or PAPER_GIST_ID
    if not PAPER_GIST_TOKEN or not target_id:
        print("❌ [محفظة وهمية] لا يمكن الحفظ — التوكن أو معرف الـGist غير موجودين.")
        return False
    payload = {"files": {fn: {"content": content} for fn, content in files_dict.items()}}
    last_err = None
    for attempt in range(1, 4):
        try:
            r = requests.patch(
                f"https://api.github.com/gists/{target_id}",
                headers=_gist_headers(), json=payload, timeout=20,
            )
            if r.ok:
                return True
            last_err = f"HTTP {r.status_code}: {_redact_secrets(r.text[:200])}"
            if r.status_code == 429:
                if attempt < 3:
                    try:
                        wait = min(60.0, max(1.0, float(r.headers.get("Retry-After", 5 * attempt))))
                    except (TypeError, ValueError):
                        wait = 5 * attempt
                    time.sleep(wait)
                continue
            if 400 <= r.status_code < 500:
                break  # خطأ دائم: إعادة المحاولة لن تصلحه
        except Exception as e:
            last_err = _safe_error(e)
        if attempt < 3:
            time.sleep(2 * attempt)
    print(f"❌ [محفظة وهمية] فشل الحفظ في Gist ({target_id}) نهائيًا: {last_err}")
    return False


# ---------------- تحميل/حفظ الحالة ----------------

def _validate_balance(balance, capital, name):
    """تحقق بنيوي صارم من رصيد محمّل: حقول رقمية منتهية ومجالات منطقية.
    التالف خطأ صريح يوقف كتابة فوقه، لا إعادة تهيئة صامتة برأس مال كامل."""
    if not isinstance(balance, dict) or not balance:
        raise GistContentError(f"{name}: الرصيد ليس قاموسًا غير فارغ")
    for field in ("initial_capital", "available", "realized_pnl_usd"):
        if not _is_finite_number(balance.get(field)):
            raise GistContentError(f"{name}: حقل {field} مفقود أو غير رقمي منتهٍ")
    if balance["initial_capital"] <= 0:
        raise GistContentError(f"{name}: رأس المال الابتدائي غير موجب")
    for field in ("wins", "losses"):
        value = balance.get(field, 0)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise GistContentError(f"{name}: حقل {field} ليس عددًا صحيحًا غير سالب")
        balance[field] = value
    counters = balance.get("signal_counters")
    if counters is not None and not isinstance(counters, dict):
        raise GistContentError(f"{name}: عدّادات الإشارات ليست قاموسًا")
    return balance


def _new_balance(capital):
    return {
        "initial_capital": capital,
        "available": capital,
        "realized_pnl_usd": 0.0,
        "wins": 0,
        "losses": 0,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def load_balance(gist_files):
    entry = gist_files.get(BALANCE_FILE)
    if entry is None:
        # غياب الملف وحده فراغ مشروع؛ لكن إن وُجدت صفقات أو سجل فغيابه تلف
        # لا أول تشغيل، وإعادة التهيئة عندها تمنح رأس مال مزدوجًا.
        if gist_files.get(POSITIONS_FILE) is not None or gist_files.get(CLOSED_FILE) is not None \
                or gist_files.get(SUB_STATE_FILE) is not None:
            raise GistContentError(
                f"{BALANCE_FILE} مفقود بينما توجد ملفات حالة أخرى — رُفضت إعادة التهيئة")
        return _new_balance(PAPER_CAPITAL)
    data = _read_json_dict(entry, BALANCE_FILE)
    return _validate_balance(data, PAPER_CAPITAL, BALANCE_FILE)


def load_positions(gist_files):
    entry = gist_files.get(POSITIONS_FILE)
    if entry is None:
        if gist_files.get(BALANCE_FILE) is not None or gist_files.get(CLOSED_FILE) is not None:
            raise GistContentError(
                f"{POSITIONS_FILE} مفقود بينما توجد ملفات حالة أخرى — رُفض اعتباره فارغًا")
        return []
    positions = _read_json_list(entry, POSITIONS_FILE)
    for pos in positions:
        if not isinstance(pos, dict):
            raise GistContentError(f"{POSITIONS_FILE}: عنصر صفقة ليس قاموسًا")
    return positions


def load_sub_state(gist_files):
    """يحمّل حالة المحافظ الفرعية الأربع مع عزل كل واحدة: تلف محفظة فرعية
    واحدة لا يجمّد البقية ولا الرئيسية، وحالتها الخام تُحفظ كما هي عند الحفظ
    فلا تُكتب فوقها حالة مهيأة من الصفر. الغياب الكلي وحده تهيئة مشروعة،
    وغياب نوع واحد مع وجود غيره تلف معزول لذلك النوع لا إعادة تهيئة صامتة."""
    entry = gist_files.get(SUB_STATE_FILE)
    if entry is None:
        return {t: {"balance": _new_balance(SUB_CAPITAL), "positions": []} for t in SIGNAL_TYPES}
    raw = _read_json_dict(entry, SUB_STATE_FILE)
    state = {}
    for t in SIGNAL_TYPES:
        sub_entry = raw.get(t)
        try:
            if not isinstance(sub_entry, dict):
                raise GistContentError(f"{SUB_STATE_FILE}[{t}]: مدخل المحفظة الفرعية مفقود أو ليس قاموسًا")
            balance = _validate_balance(sub_entry.get("balance"), SUB_CAPITAL, f"{SUB_STATE_FILE}[{t}]")
            positions = sub_entry.get("positions")
            if not isinstance(positions, list) or not all(isinstance(p, dict) for p in positions):
                raise GistContentError(f"{SUB_STATE_FILE}[{t}]: الصفقات ليست قائمة قواميس")
            state[t] = {"balance": balance, "positions": positions}
        except GistContentError as e:
            print(f"❌ [محفظة وهمية] محفظة فرعية تالفة عُزلت دون إيقاف البقية ({t}): {_safe_error(e)}")
            # الخام يُعاد كتابته حرفيًا عند الحفظ؛ والعلامة داخلية لا تُحفظ
            state[t] = {"balance": _new_balance(SUB_CAPITAL), "positions": [],
                        "_corrupt_raw": sub_entry, "_corrupt": True}
    return state


def _sub_state_for_save(sub_state):
    """صيغة الحفظ: المحفظة الفرعية التالفة تُكتب بخامها الأصلي حرفيًا."""
    out = {}
    for t in SIGNAL_TYPES:
        sub = sub_state.get(t) or {}
        if sub.get("_corrupt"):
            out[t] = sub.get("_corrupt_raw")
        else:
            out[t] = {"balance": sub.get("balance"), "positions": sub.get("positions", [])}
    return out


def _check_accounting_invariant(balance, positions, name):
    """ثابت المحاسبة: المتاح + المقفل في الصفقات المفتوحة = الابتدائي + المحقق.
    كسره يعني حالة مشوهة؛ يُصرَّح به ولا يُصلح صامتًا ولا يُمنح مال من العدم."""
    locked = 0.0
    for pos in positions or []:
        size = pos.get("size_usd") if isinstance(pos, dict) else None
        if _is_finite_number(size) and size > 0:
            locked += size
    expected = balance["initial_capital"] + balance["realized_pnl_usd"]
    actual = balance["available"] + locked
    tolerance = max(0.05, abs(expected) * 0.001)
    if abs(actual - expected) > tolerance:
        print(f"⚠️ [محفظة وهمية] ثابت المحاسبة مكسور في {name}: متاح+مقفل={actual:.2f} "
              f"بينما الابتدائي+المحقق={expected:.2f} — يلزم فحص الحالة يدويًا")
        return False
    return True


def _state_snapshot(gist_files):
    """بصمة ملفات الحالة كما قُرئت أول الدورة، لكشف كتابة متداخلة قبل الحفظ."""
    snapshot = {}
    for name in (BALANCE_FILE, POSITIONS_FILE, CLOSED_FILE, SUB_STATE_FILE,
                 ARCHIVE_CHAIN_FILE, ARCHIVE_INDEX_FILE):
        entry = gist_files.get(name)
        snapshot[name] = None if entry is None else (
            entry.get("size"), entry.get("truncated"), entry.get("content"))
    return snapshot


def _save_state(balance, positions, closed_now, gist_files, sub_state=None, sub_closed=None,
                snapshot=None):
    """حفظ قابل لإعادة التنفيذ دون تضاعف أو فقدان، بترتيب آمن:
    تسجيل سلسلة أرشيف جديد في الرئيسي أولًا حتى لا يضيع معرفه، ثم حفظ
    الأرشيف، ثم الرئيسي النهائي بالسجل المقتطع. فشل أي خطوة يبقي السجل
    كاملًا وتستكمل الدورة التالية دون ترحيل مزدوج. وكتابة متداخلة غيّرت
    الحالة منذ القراءة تُكتشف قبل الكتابة فلا تُمحو تحديثات غيرنا."""
    if snapshot is not None:
        try:
            current_files = _gist_get_all_files()
        except GistFetchError as e:
            print(f"❌ [محفظة وهمية] تعذّر التحقق من عدم تداخل الكتابة — أُلغي حفظ الدورة: {_safe_error(e)}")
            return False
        if _state_snapshot(current_files) != snapshot:
            print("❌ [محفظة وهمية] تغيّرت الحالة منذ قراءتها (تشغيل متداخل؟) — "
                  "أُلغي حفظ هذه الدورة حتى لا تُمحو تحديثات أخرى، وتُعاد المعالجة تاليًا")
            return False
        gist_files = current_files

    files = {
        BALANCE_FILE: json.dumps(balance, ensure_ascii=False, separators=(",", ":")),
        POSITIONS_FILE: json.dumps(positions, ensure_ascii=False, separators=(",", ":")),
    }
    if sub_state is not None:
        files[SUB_STATE_FILE] = json.dumps(_sub_state_for_save(sub_state),
                                           ensure_ascii=False, separators=(",", ":"))
    closed_all = _dedupe_trades(list(closed_now) + list(sub_closed or []))
    archive_plan = None
    if closed_all:
        entry = gist_files.get(CLOSED_FILE)
        try:
            history = _read_json_list(entry, CLOSED_FILE) if entry else []
        except GistContentError as e:
            print(f"❌ [محفظة وهمية] تعذّرت قراءة السجل النشط — أُلغي حفظ هذه الدورة كاملة: {_safe_error(e)}")
            return False
        # لا إلحاق مكرر: إغلاق حُفظ سابقًا وفشل ما بعده لا يدخل السجل مرتين
        known = {}
        for trade in history:
            if isinstance(trade, dict):
                key = _trade_key(trade)
                known[key] = known.get(key, 0) + 1
        for trade in closed_all:
            key = _trade_key(trade)
            if known.get(key, 0) > 0:
                known[key] -= 1
                continue
            history.append(trade)
        full_history = history

        if len(history) > ACTIVE_HISTORY_SIZE:
            overflow = history[:-ACTIVE_HISTORY_SIZE]
            trimmed = history[-ACTIVE_HISTORY_SIZE:]
            try:
                archive_gist_id, archive_files, main_updates = archive_overflow(overflow, gist_files)
            except Exception as e:
                # فشل قراءة/إنشاء الأرشيف لا يوقف الحفظ الرئيسي ولا يقتطع السجل
                print(f"❌ [محفظة وهمية] تعذّر ترحيل الأرشيف هذه الدورة (لم يُفقد شيء): {_safe_error(e)}")
                archive_gist_id, archive_files, main_updates = None, {}, {}
                trimmed = full_history
            if archive_gist_id:
                # حتى لو كانت ملفات الأرشيف فارغة لأن الفائض مؤرشف أصلًا،
                # الاقتطاع آمن وضروري حتى لا يبقى السجل متضخمًا للأبد
                archive_plan = (archive_gist_id, archive_files, main_updates, trimmed, full_history)
            else:
                files.update(main_updates)
                files[CLOSED_FILE] = json.dumps(full_history, ensure_ascii=False, separators=(",", ":"))
        else:
            files[CLOSED_FILE] = json.dumps(history, ensure_ascii=False, separators=(",", ":"))

    if archive_plan is not None:
        archive_gist_id, archive_files, main_updates, trimmed, full_history = archive_plan
        if archive_gist_id == PAPER_GIST_ID:
            files.update(main_updates)
            files.update(archive_files)
            files[CLOSED_FILE] = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
            return _gist_patch_files(files)
        # أرشيف منفصل: 1) سجّل السلسلة في الرئيسي حتى لا يضيع معرف أرشيف جديد
        chain_update = {k: v for k, v in main_updates.items() if k == ARCHIVE_CHAIN_FILE}
        if chain_update and not _gist_patch_files(chain_update):
            print("❌ [محفظة وهمية] فشل تسجيل سلسلة الأرشيف — لم يُكتب الأرشيف ولا اقتُطع السجل")
            files[CLOSED_FILE] = json.dumps(full_history, ensure_ascii=False, separators=(",", ":"))
            return _gist_patch_files(files)
        # 2) احفظ الأرشيف؛ فشله يبقي السجل كاملًا في الرئيسي
        if archive_files and not _gist_patch_files(archive_files, gist_id=archive_gist_id):
            print(f"❌ [محفظة وهمية] فشل حفظ ملفات الأرشيف بـGist منفصل ({archive_gist_id}) — "
                  f"أُبقي الفائض بالسجل النشط")
            files.update(main_updates)
            files[CLOSED_FILE] = json.dumps(full_history, ensure_ascii=False, separators=(",", ":"))
            return _gist_patch_files(files)
        # 3) الرئيسي النهائي بالسجل المقتطع والفهرس؛ فشله لا يضاعف شيئًا
        # لأن إعادة الترحيل تستبعد المؤرشف أصلًا بمعرفه/بصمته
        files.update(main_updates)
        files[CLOSED_FILE] = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
        return _gist_patch_files(files)

    return _gist_patch_files(files)


def load_full_closed_history():
    """يجمع السجل النشط + كل ملفات الأرشيف عبر السلسلة في لقطة كاملة مزالة
    التكرار بمعرف الصفقة أو بصمتها. تلف السلسلة أو غياب الإعدادات خطأ صريح،
    وملف أرشيف تالف يُصرَّح به ولا يُبتلع بصمت."""
    main_files = _gist_get_all_files()
    chain = _read_archive_chain(main_files)

    all_trades = []
    seen_gist_ids = set()
    for gist_id in chain:
        if gist_id in seen_gist_ids:
            continue
        seen_gist_ids.add(gist_id)
        files = main_files if gist_id == PAPER_GIST_ID else _gist_get_all_files_for(gist_id)
        for name in sorted(fn for fn in files if fn.startswith(ARCHIVE_PREFIX)):
            all_trades.extend(_read_json_list(files[name], name))

    if PAPER_GIST_ID not in seen_gist_ids:
        for name in sorted(fn for fn in main_files if fn.startswith(ARCHIVE_PREFIX)):
            all_trades.extend(_read_json_list(main_files[name], name))

    active_entry = main_files.get(CLOSED_FILE)
    if active_entry is not None:
        all_trades.extend(_read_json_list(active_entry, CLOSED_FILE))
    return _dedupe_trades(all_trades)


# ---------------- Telegram (بوت منفصل خاص بالمحفظة الوهمية) ----------------

def send_telegram(text, retries=2):
    """يرسل فورًا ويرجع معرف الرسالة. رد ناجح تعذّر تحليله لا يُعاد إرساله
    (وإلا تكررت الرسالة)، والأخطاء الدائمة لا تُعاد، والأسرار لا تظهر بالسجل."""
    if not PAPER_TELEGRAM_TOKEN or not PAPER_TELEGRAM_CHAT_ID:
        print("⚠️ [محفظة وهمية] PAPER_TELEGRAM_TOKEN/CHAT_ID غير موجودين — تخطي الإرسال.")
        return None
    url = f"https://api.telegram.org/bot{PAPER_TELEGRAM_TOKEN}/sendMessage"
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(url, data={"chat_id": PAPER_TELEGRAM_CHAT_ID, "text": text}, timeout=15)
            if resp.ok:
                try:
                    return resp.json().get("result", {}).get("message_id")
                except Exception as e:
                    print(f"[محفظة وهمية] قُبلت رسالة تيليجرام لكن تعذّر تحليل الرد ({_safe_error(e)}) "
                          f"— لن تُعاد حتى لا تتكرر")
                    return None
            print(f"[محفظة وهمية] رفض تيليجرام الإرسال (محاولة {attempt}): "
                  f"HTTP {resp.status_code} {_redact_secrets(resp.text[:200])}")
            if 400 <= resp.status_code < 500 and resp.status_code != 429:
                return None
        except Exception as e:
            print(f"[محفظة وهمية] خطأ إرسال تيليجرام (محاولة {attempt}): {_safe_error(e)}")
        if attempt < retries:
            time.sleep(2)
    return None


def _escape_html(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _edit_telegram_strike(message_id, original_text, result_text):
    if not PAPER_TELEGRAM_TOKEN or not PAPER_TELEGRAM_CHAT_ID or not message_id:
        return
    # قص بعد الهروب حتى يبقى النص كاملًا ضمن حد تيليجرام ولا ينكسر وسم الشطب
    suffix = f"\n\n{_escape_html(result_text)}"
    budget = 4096 - len("<s></s>") - len(suffix)
    escaped_original = _escape_html(original_text or "")
    if len(escaped_original) > budget:
        escaped_original = escaped_original[:max(0, budget - 1)] + "…"
    new_text = f"<s>{escaped_original}</s>{suffix}"
    try:
        requests.post(
            f"https://api.telegram.org/bot{PAPER_TELEGRAM_TOKEN}/editMessageText",
            data={"chat_id": PAPER_TELEGRAM_CHAT_ID, "message_id": message_id,
                  "text": new_text, "parse_mode": "HTML"},
            timeout=15,
        )
    except Exception as e:
        print(f"[محفظة وهمية] خطأ تعديل رسالة تيليجرام: {_safe_error(e)}")


# ---------------- تنبيهات مؤجلة: «مرة واحدة على الأكثر» ----------------
# تنبيهات تغيير الحالة (مراحل، إغلاقات، فتحات) تُجمَّع أثناء الدورة ولا تُرسل
# إلا بعد نجاح حفظ الحالة، فلا تتكرر عند فشل الحفظ. توقف نادر بعد الحفظ وقبل
# الإرسال قد يُضيع تنبيهًا بدل تكراره — نفس آلية scanner.py المعتمدة.

class _DeferredAlerts:
    def __init__(self):
        self.items = []  # (kind, payload) kind: send|strike|open

    def send(self, text):
        self.items.append(("send", text))

    def strike(self, message_id, original_text, result_text):
        self.items.append(("strike", (message_id, original_text, result_text)))

    def open(self, pos, text):
        """رسالة فتح: معرفها يُحفظ على الصفقة بعد الإرسال بحفظ ثانٍ صغير."""
        self.items.append(("open", (pos, text)))

    def flush(self):
        """يرسل بالترتيب الأصلي. يرجع True إن أُرسلت رسالة فتح واحدة على الأقل
        (فيحتاج معرفها حفظًا ثانيًا)."""
        sent_open = False
        for kind, payload in self.items:
            if kind == "send":
                send_telegram(payload)
            elif kind == "strike":
                _edit_telegram_strike(*payload)
            elif kind == "open":
                pos, text = payload
                pos["alert_message_id"] = send_telegram(text)
                pos["alert_text"] = text
                sent_open = True
                time.sleep(1)  # نفس احتياط حد تيليجرام المستخدم في السكانر الأصلي
        self.items = []
        return sent_open


# ---------------- أدوات مساعدة ----------------

def _hours_since(opened_at_str):
    try:
        t = time.strptime(opened_at_str, "%Y-%m-%d %H:%M:%S")
        return (time.time() - time.mktime(t)) / 3600
    except Exception:
        return 0


def _parse_opened_epoch_ms(opened_at_str):
    try:
        t = time.strptime(opened_at_str, "%Y-%m-%d %H:%M:%S")
        return int(time.mktime(t) * 1000)
    except Exception:
        return None


def _format_duration(hours):
    total_minutes = round(hours * 60)
    days, rem = divmod(total_minutes, 24 * 60)
    hrs, minutes = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} يوم" if days > 1 else "يوم")
    if hrs:
        parts.append(f"{hrs} ساعة")
    if not parts:
        parts.append(f"{minutes} دقيقة")
    return " و".join(parts)


TYPE_LABELS = {
    "official": "🟢 رسمية",
    "early": "🟡 مبكرة",
    "breakout": "🚀 انفجار",
    "experimental": "🧪 تجريبية",
}


def _normalize_signal(r, sig_type):
    """يستخرج entry/sl/tps/score من قاموس الإشارة r حسب نوعها ويتحقق منها:
    دخول ووقف موجبان منتهيان والوقف تحت الدخول، وأهداف منتهية فوق الدخول.
    إشارة فاسدة تُرفض صراحة بدل قسمة على صفر أو إغلاق رابح فوري وهمي."""
    if not isinstance(r, dict):
        return None
    if sig_type == "official":
        entry, sl, tps, score = r.get("entry"), r.get("sl"), r.get("tps"), r.get("score")
    elif sig_type == "early":
        entry, sl, tps, score = r.get("early_entry"), r.get("early_sl"), r.get("early_tps"), r.get("score")
    elif sig_type == "breakout":
        entry, sl, tps, score = r.get("breakout_entry"), r.get("breakout_sl"), r.get("breakout_tps"), r.get("breakout_score")
    elif sig_type == "experimental":
        entry, sl, tps, score = r.get("experimental_entry"), r.get("experimental_sl"), r.get("experimental_tps"), r.get("experimental_score")
    else:
        return None
    symbol = r.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        return None
    if not _is_finite_number(entry) or not _is_finite_number(sl):
        return None
    entry, sl = float(entry), float(sl)
    if entry <= 0 or sl <= 0 or sl >= entry:
        return None
    if not isinstance(tps, (list, tuple)) or not tps:
        return None
    clean_tps = []
    for tp in tps:
        if not _is_finite_number(tp) or float(tp) <= entry:
            return None
        clean_tps.append(float(tp))
    if score is not None and not _is_finite_number(score):
        score = None
    return {"symbol": symbol, "entry": entry, "sl": sl, "tps": clean_tps,
            "score": score, "type": sig_type}


# حقول تشخيصية تُحفظ مع كل صفقة وهمية وقت الدخول (لتحليلها لاحقًا في paper_stats.py).
# القيم تأتي من نتيجة analyze_symbol في scanner.py، وتُحفظ لكل الأنواع الأربعة (وليس فقط الرسمية/المبكرة)
DIAG_FIELDS = (
    "squeeze", "accumulation", "divergence", "momentum", "extended",
    "rsi_state", "macd_bull", "bb_state", "vol_confirm", "ranging",
    "near_resistance", "obv_confirm", "htf_aligned", "htf_bullish", "htf_bearish",
    "di_confirm", "momentum_agree", "trend_up", "atr_pct", "interval",
)


# عوامل breakout/experimental تأتي داخل details (الغياب = False) — تُسطَّح لحقول bool صريحة
# (نفس تعريف scanner.py: ADAPTIVE_DETAIL_FACTORS) لتحليلها في paper_stats/trade_stats.
DETAIL_FACTORS = {
    "breakout": ("trend_support", "macd_bull", "rsi_ok"),
    "experimental": ("trend_support", "volume_confirm", "mfi_bullish"),
}


def _diagnostics(r, sig, sig_type):
    """يبني الحقول التشخيصية الإضافية للصفقة (تُضاف فوق الحقول الأساسية)."""
    d = {k: r.get(k) for k in DIAG_FIELDS if k in r}
    d["initial_risk"] = sig["entry"] - sig["sl"]
    d["concurrent_signals"] = r.get("concurrent_signals", [])
    if isinstance(r.get("trade_id"), str) and r["trade_id"]:
        d["source_trade_id"] = r["trade_id"]
    if sig_type == "early":
        d["confidence"] = r.get("early_confidence")
    elif sig_type == "breakout":
        d["breakout_details"] = r.get("breakout_details")
    elif sig_type == "experimental":
        d["experimental_details"] = r.get("experimental_details")
    keys = DETAIL_FACTORS.get(sig_type)
    if keys:
        det = r.get(f"{sig_type}_details") or {}
        if not isinstance(det, dict):
            det = {}
        for k in keys:
            d[k] = bool(det.get(k))
    # درجة المحرك التكيفي وقت الدخول -> لاحقًا نقيس هل الترتيب يتنبأ فعلًا بالنتيجة
    adaptive = r.get("adaptive") if isinstance(r.get("adaptive"), dict) else {}
    per_type = adaptive.get(sig_type) if isinstance(adaptive.get(sig_type), dict) else {}
    d["adaptive_score"] = per_type.get("score")
    return d


def _bump_signal_counter(balance, sig_type, key):
    """عدّاد لكل نوع: seen (كل إشارة صالحة وصلت، مكررة أو لا) / taken /
    duplicate / missed_max_positions / missed_balance / invalid.
    يُحفظ داخل paper_balance.json (ملف موجود أصلًا، لا ملفات جديدة بالـGist)."""
    counters = balance.setdefault("signal_counters", {})
    if not isinstance(counters, dict):
        counters = balance["signal_counters"] = {}
    per_type = counters.setdefault(sig_type, {})
    if not isinstance(per_type, dict):
        per_type = counters[sig_type] = {}
    current = per_type.get(key, 0)
    per_type[key] = (current if isinstance(current, int) and not isinstance(current, bool) else 0) + 1


# ---------------- رسائل Telegram ----------------

def _format_open(pos):
    label = TYPE_LABELS.get(pos["type"], pos["type"])
    tp1 = pos["tps"][0]
    pct_target = (tp1 - pos["entry"]) / pos["entry"] * 100
    return (
        f"💼 دخول وهمي — {label}\n"
        f"{pos['symbol'].replace('USDT', '/USDT')}\n"
        f"الدخول: {pos['entry']:.6g}\n"
        f"SL: {pos['sl']:.6g}\n"
        f"TP1: {tp1:.6g} (+{pct_target:.2f}%)\n"
        f"حجم الصفقة: ${pos['size_usd']:.2f}\n"
        f"(إدارة آلية: تعادل عند +1R، جزئي عند TP1، Trailing على العداء)"
    )


def _format_mgmt(pos, text):
    """رسالة مرحلة إدارة موحّدة (تعادل/جزئي/trailing) للمحفظة الوهمية."""
    label = TYPE_LABELS.get(pos["type"], pos["type"])
    return f"{text}\n{pos['symbol'].replace('USDT', '/USDT')}\nالدخول: {pos['entry']:.6g} | SL الحالي: {pos['sl']:.6g} | {label}"


def _format_close(pos, exit_price, reason, pnl_usd, net_pct, balance, open_count):
    label = TYPE_LABELS.get(pos["type"], pos["type"])
    icon = "✅" if pnl_usd >= 0 else "❌"
    reason_ar = {
        "TP1": "تحقق الهدف TP1", "TP2": "تحقق الهدف الممتد TP2 (العداء)",
        "SL": "ضرب وقف الخسارة", "SL_TRAIL": "خروج العداء (تعادل/Trailing)",
        "BE_EXIT": "إغلاق عند التعادل", "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح",
        "EXPIRED": "انتهت صلاحية المراقبة (سقف زمني)",
        "REGIME_EXIT": "خروج احترازي — انقلاب السوق", "REVERSAL_EXIT": "خروج مبكر — انعكاس عملة الصفقة",
    }.get(reason, reason)
    opened_ms = _parse_opened_epoch_ms(pos.get("opened_at"))
    closed_ms = _parse_opened_epoch_ms(pos.get("closed_at"))
    if opened_ms and closed_ms and closed_ms >= opened_ms:
        duration = _format_duration((closed_ms - opened_ms) / 3600000)
    else:
        duration = _format_duration(_hours_since(pos.get("opened_at")))
    lines = [
        f"{icon} إغلاق وهمي — {label} — {reason_ar}",
        f"{pos['symbol'].replace('USDT', '/USDT')}",
        f"الدخول: {pos['entry']:.6g} | الخروج: {exit_price:.6g}",
    ]
    if pos.get("partial_done"):
        lines.append(
            f"النتيجة الصافية: {net_pct:+.2f}% → {pnl_usd:+.2f}$ (تشمل ربح الجزئي {pos.get('partial_pnl_usd', 0):+.2f}$)"
        )
    else:
        lines.append(f"النتيجة الصافية: {net_pct:+.2f}% → {pnl_usd:+.2f}$")
    lines.append(f"المدة: {duration}")
    lines.append(f"الرصيد المتاح الآن: ${balance['available']:.2f} | صفقات مفتوحة: {open_count}")
    return "\n".join(lines)


# ---------------- إغلاق الصفقات (إدارة آلية + TP / SL / سقف زمني) ----------------

def _paper_breakeven(pos):
    """سعر التعادل الصافي للمحفظة الوهمية (نفس معادلة scanner)."""
    return pos["entry"] * (1 + PAPER_TRADING_FEE_PCT / 100)


def _paper_pos_risk(pos):
    risk = pos.get("initial_risk")
    if _is_finite_number(risk) and risk > 0:
        return float(risk)
    entry, sl = pos.get("entry"), pos.get("sl")
    if _is_finite_number(entry) and _is_finite_number(sl) and entry > sl > 0:
        return float(entry - sl)
    return 0.0


def _position_invalid_reason(pos):
    """سبب تلف صفقة مفتوحة أو None إن سليمة. التالفة تُعزل وتبقى مفتوحة كما
    هي مع تحذير، ولا تجمّد المحفظة ولا تُحذف ولا تُغلق خطأً."""
    if not isinstance(pos, dict):
        return "ليست قاموسًا"
    if not isinstance(pos.get("symbol"), str) or not pos["symbol"]:
        return "رمز مفقود"
    if pos.get("type") not in SIGNAL_TYPES:
        return "نوع إشارة غير معروف"
    for field in ("entry", "sl", "size_usd"):
        if not _is_finite_number(pos.get(field)):
            return f"حقل {field} مفقود أو غير رقمي منتهٍ"
    if pos["entry"] <= 0 or pos["sl"] <= 0 or pos["size_usd"] <= 0:
        return "دخول أو وقف أو حجم غير موجب"
    tps = pos.get("tps")
    if not isinstance(tps, list) or not tps or not all(
            _is_finite_number(tp) and tp > 0 for tp in tps):
        return "أهداف مفقودة أو فاسدة"
    if _parse_opened_epoch_ms(pos.get("opened_at")) is None:
        return "وقت فتح غير قابل للقراءة"
    if pos.get("partial_done"):
        for field in ("partial_pnl_usd", "partial_ratio"):
            if not _is_finite_number(pos.get(field)):
                return f"حقل جزئي {field} فاسد"
        if not (0 < pos["partial_ratio"] < 1):
            return "نسبة إغلاق جزئي خارج المجال"
    return None


def _interval_ms(interval):
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}
    try:
        return int(interval[:-1]) * units[interval[-1]]
    except (TypeError, ValueError, KeyError, IndexError):
        return None


def _apply_paper_management(pos, balance, events, notify=True, alerts=None):
    """محرك الإدارة لشمعة واحدة (أو أحداث مرتبة تُعالج تباعًا): تعادل ثم جزئي
    ثم trailing، من قمة الشمعة الحالية وحدها. الوقف الذي ترفعه قمة شمعة لا
    يُفحص ضد قاعها نفسه؛ فحص الوقف مسؤولية الحلقة الزمنية قبل هذه الدالة.
    الجزئي محاسبة حقيقية: نصيبه يُرجع للرصيد فورًا مع ربحه."""
    if not TM_ENABLED:
        return
    risk = _paper_pos_risk(pos)
    if risk <= 0:
        return
    entry = float(pos["entry"])
    own_alerts = alerts is None and notify
    if own_alerts:
        alerts = _DeferredAlerts()

    for candle_open_ms, high, low in events:
        if not (_is_finite_number(high) and _is_finite_number(low)):
            continue
        pos["max_high"] = max(pos.get("max_high", entry) if _is_finite_number(pos.get("max_high")) else entry, high)
        pos["min_low"] = min(pos.get("min_low", entry) if _is_finite_number(pos.get("min_low")) else entry, low)

        # ─── المرحلة 1: Breakeven عند +TM_BE_TRIGGER_R ───
        if not pos.get("be_done") and high >= entry + risk * TM_BE_TRIGGER_R:
            be = _paper_breakeven(pos)
            if be > pos["sl"]:
                pos["sl_before_be"] = pos["sl"]
                pos["sl"] = be
            pos["be_done"] = True
            pos["be_triggered_at"] = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(candle_open_ms / 1000))
            if notify:
                alerts.send(_format_mgmt(pos, "🛡️ نقل وقف الخسارة للتعادل — الصفقة لم تعد قابلة للخسارة"))

        # ─── المرحلة 2: الإغلاق الجزئي عند TP1 الأصلي ───
        tp1_orig = pos.get("initial_tp1")
        if not _is_finite_number(tp1_orig):
            tp1_orig = pos["tps"][0] if pos.get("tps") else None
            if tp1_orig is not None:
                pos["initial_tp1"] = tp1_orig
        if (not pos.get("partial_done") and tp1_orig is not None
                and high >= tp1_orig and pos["size_usd"] > 0):
            partial_size = round(pos["size_usd"] * TM_PARTIAL_RATIO, 8)
            if 0 < partial_size < pos["size_usd"]:
                partial_net_pct = (tp1_orig - entry) / entry * 100 - PAPER_TRADING_FEE_PCT
                partial_pnl_usd = round(partial_size * partial_net_pct / 100, 8)
                balance["available"] = round(balance["available"] + partial_size + partial_pnl_usd, 8)
                balance["realized_pnl_usd"] = round(balance.get("realized_pnl_usd", 0.0) + partial_pnl_usd, 8)
                pos["size_usd"] = round(pos["size_usd"] - partial_size, 8)
                pos["partial_done"] = True
                pos["partial_exit_price"] = tp1_orig
                pos["partial_ratio"] = TM_PARTIAL_RATIO
                pos["partial_pnl_usd"] = partial_pnl_usd
                pos["partial_pnl_pct"] = round(partial_net_pct, 4)
                pos["partial_at"] = time.strftime(
                    "%Y-%m-%d %H:%M:%S", time.localtime(candle_open_ms / 1000))
                be = _paper_breakeven(pos)
                if be > pos["sl"]:
                    pos["sl"] = be
                    pos["be_done"] = True
                pos["tps"] = [tp1_orig + risk * TM_RUNNER_TP_R]
                if notify:
                    alerts.send(_format_mgmt(
                        pos,
                        f"💰 تحقق TP1 — أُغلق جزئي {int(TM_PARTIAL_RATIO * 100)}% "
                        f"({partial_pnl_usd:+.2f}$) والباقي عداء بهدف TP2 + Trailing"))

        # ─── المرحلة 3: Trailing Stop على العداء ───
        if pos.get("partial_done"):
            trail = pos.get("max_high", entry) - risk * TM_TRAIL_R_MULT
            if trail > pos["sl"]:
                pos["sl"] = trail
                if not pos.get("trail_activated"):
                    pos["trail_activated"] = True
                    if notify:
                        alerts.send(_format_mgmt(pos, f"📈 Trailing Stop مفعّل — يتبع السعر من مسافة {TM_TRAIL_R_MULT}R"))

    if own_alerts:
        alerts.flush()


def _check_positions(positions, balance, price_map, monitor_map, notify=True, alerts=None):
    """حلقة زمنية واحدة لكل صفقة، بنفس قواعد scanner.py: الشموع مرتبة، وكل
    شمعة تُحسم بالكامل قبل التالية — وقف بداية الشمعة أولًا (القاعدة
    المحافظة)، ثم مراحل الإدارة من قمتها، ثم هدفها، ولا احتساب بعد المهلة.
    شمعة الفتح تُعالج بإغلاقها فقط. عند غياب شموع جديدة يُفحص السعر الحالي.
    التنبيهات تُجمَّع في alerts ولا تُرسل هنا إلا إن لم تُمرَّر قائمة خارجية."""
    still_open, closed_now = [], []
    monitor_map = monitor_map or {}
    price_map = price_map or {}
    own_alerts = alerts is None and notify
    if own_alerts:
        alerts = _DeferredAlerts()
    step_ms = _interval_ms(MONITOR_INTERVAL)

    for pos in positions or []:
        # أُغلقت سابقًا ولم يُحفظ إغلاقها بالسجل: تُرحَّل دون إعادة تقييم أو إرسال
        if isinstance(pos, dict) and pos.get("closed_reason") \
                and pos.get("exit_price") is not None and pos.get("closed_at"):
            closed_now.append(pos)
            continue
        invalid = _position_invalid_reason(pos)
        if invalid:
            print(f"⚠️ [محفظة وهمية] صفقة مفتوحة تالفة عُزلت دون إيقاف التتبع "
                  f"({pos.get('symbol')!r} إن وجد): {invalid} — يلزم فحصها يدويًا")
            still_open.append(pos)
            continue

        symbol = pos["symbol"]
        price = price_map.get(symbol)
        price_is_current = _is_finite_number(price) and price > 0
        price = float(price) if price_is_current else None
        candles = monitor_map.get(symbol) or []
        if not isinstance(candles, (list, tuple)):
            candles = []
        last_close = None
        for k in reversed(candles):
            try:
                candidate = float(k[4])
                if math.isfinite(candidate) and candidate > 0:
                    last_close = candidate
                    break
            except Exception:
                continue
        if price is None:
            price = last_close

        opened_ms = _parse_opened_epoch_ms(pos.get("opened_at")) or 0
        opening_candle_ms = (opened_ms - opened_ms % step_ms) if (opened_ms and step_ms) else None
        if pos.get("monitor_cursor_ms") is None:
            cursor_ms = (opening_candle_ms - 1) if opening_candle_ms is not None else opened_ms
        else:
            try:
                cursor_ms = int(pos.get("monitor_cursor_ms"))
            except (TypeError, ValueError):
                cursor_ms = opened_ms

        raw_events = []
        seen = set()
        for k in candles:
            try:
                candle_open_ms = int(k[0])
                high, low, close = float(k[2]), float(k[3]), float(k[4])
            except Exception:
                continue
            if candle_open_ms <= cursor_ms or candle_open_ms in seen:
                continue
            if not all(math.isfinite(v) and v > 0 for v in (high, low, close)) or high < low:
                print(f"⚠️ [محفظة وهمية] شمعة مراقبة فاسدة لـ {symbol} عند {candle_open_ms} — أُوقف التقدم عندها")
                raw_events.append((candle_open_ms, None, None, None))
                seen.add(candle_open_ms)
                continue
            seen.add(candle_open_ms)
            if opening_candle_ms is not None and candle_open_ms == opening_candle_ms:
                high = low = close  # قمة/قاع شمعة الفتح قد يسبقان الدخول
            raw_events.append((candle_open_ms, high, low, close))
        raw_events.sort(key=lambda event: event[0])

        # فجوة داخلية: لا تقدّم فوق فترة غير مفحوصة قد تخفي ضرب وقف أو هدف
        events = []
        prev_open = None
        for event in raw_events:
            candle_open_ms = event[0]
            if step_ms and prev_open is not None and candle_open_ms > prev_open + step_ms + step_ms // 2:
                print(f"⚠️ [محفظة وهمية] فجوة شموع مراقبة لـ {symbol} بين {prev_open} و{candle_open_ms} "
                      f"— أُوقف التقدم عند الفجوة")
                break
            if event[1] is None:
                break
            events.append(event)
            prev_open = candle_open_ms

        expiry_ms = opened_ms + int(PAPER_TIME_STOP_HOURS * 3600 * 1000) if opened_ms else None
        closed = False
        exit_price = reason = None
        close_ms = None
        prev_candle_close = None
        processed_until = None

        for candle_open_ms, high, low, candle_close in events:
            # شمعة تبدأ بعد انتهاء المهلة لا تُحتسب للصفقة أصلًا
            if expiry_ms is not None and candle_open_ms >= expiry_ms:
                exit_price = prev_candle_close if prev_candle_close is not None else candle_close
                reason, close_ms, closed = "EXPIRED", candle_open_ms, True
                processed_until = candle_open_ms
                break
            # 1) الوقف القائم عند بداية الشمعة، قبل أي مرحلة تفعّلها قمتها
            sl_at_start = float(pos["sl"])
            if low <= sl_at_start:
                exit_price, close_ms, closed = sl_at_start, candle_open_ms, True
                if pos.get("partial_done"):
                    reason = "SL_TRAIL"
                elif pos.get("sl_before_reversal_lock") is not None and exit_price > pos["entry"]:
                    reason = "PROFIT_LOCK_EXIT"
                elif pos.get("be_done") or exit_price >= _paper_breakeven(pos):
                    reason = "BE_EXIT"
                else:
                    reason = "SL"
                processed_until = candle_open_ms
                break
            # 2) مراحل الإدارة من قمة هذه الشمعة وحدها
            _apply_paper_management(pos, balance, [(candle_open_ms, high, low)],
                                    notify=notify, alerts=alerts)
            # 3) الهدف القائم بعد إدارة هذه الشمعة
            tp = pos["tps"][0] if pos.get("tps") else None
            if tp is not None and high >= tp:
                exit_price, close_ms, closed = float(tp), candle_open_ms, True
                reason = "TP2" if pos.get("partial_done") else "TP1"
                processed_until = candle_open_ms
                break
            prev_candle_close = candle_close
            processed_until = candle_open_ms

        # لا شموع جديدة: السعر الحالي الطازج وحده يكفي للحسم
        if not closed and not events and price_is_current:
            if price <= pos["sl"]:
                exit_price, closed = price, True
                if pos.get("partial_done"):
                    reason = "SL_TRAIL"
                elif pos.get("sl_before_reversal_lock") is not None and exit_price > pos["entry"]:
                    reason = "PROFIT_LOCK_EXIT"
                elif pos.get("be_done") or exit_price >= _paper_breakeven(pos):
                    reason = "BE_EXIT"
                else:
                    reason = "SL"
            else:
                tp = pos["tps"][0] if pos.get("tps") else None
                if tp is not None and price >= tp:
                    if TM_ENABLED and not pos.get("partial_done") and _paper_pos_risk(pos) > 0:
                        _apply_paper_management(
                            pos, balance, [(int(time.time() * 1000), price, price)],
                            notify=notify, alerts=alerts)
                        tp = pos["tps"][0] if pos.get("tps") else None
                    if tp is not None and price >= tp:
                        exit_price, closed = float(tp), True
                        reason = "TP2" if pos.get("partial_done") else "TP1"

        if not closed:
            if processed_until is not None:
                pos["monitor_cursor_ms"] = processed_until
            pos["monitor_last_checked_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            hours_open = _hours_since(pos.get("opened_at"))
            if hours_open >= PAPER_TIME_STOP_HOURS:
                if price is not None:
                    exit_price, reason, closed = price, "EXPIRED", True
                else:
                    print(f"⚠️ [محفظة وهمية] {symbol} تجاوزت سقفها الزمني بلا سعر ولا شموع — "
                          f"بقيت مفتوحة حتى يتوفر سعر، لا إغلاق بسعر مخترع")

        if not closed:
            still_open.append(pos)
            continue

        # ---- المحاسبة النهائية (تشمل ربح الجزئي المحفوظ على الصفقة) ----
        final_net_pct = (exit_price - pos["entry"]) / pos["entry"] * 100 - PAPER_TRADING_FEE_PCT
        final_pnl_usd = round(pos["size_usd"] * final_net_pct / 100, 8)
        partial_pnl_usd = pos.get("partial_pnl_usd", 0.0) if _is_finite_number(pos.get("partial_pnl_usd")) else 0.0
        total_pnl_usd = round(final_pnl_usd + partial_pnl_usd, 8)

        balance["available"] = round(balance["available"] + pos["size_usd"] + final_pnl_usd, 8)
        balance["realized_pnl_usd"] = round(balance.get("realized_pnl_usd", 0.0) + final_pnl_usd, 8)
        if total_pnl_usd >= 0:
            balance["wins"] = balance.get("wins", 0) + 1
        else:
            balance["losses"] = balance.get("losses", 0) + 1
        balance["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

        ratio = pos.get("partial_ratio") or 0.0
        if pos.get("partial_done") and _is_finite_number(pos.get("partial_pnl_pct")):
            blended_pct = ratio * pos["partial_pnl_pct"] + (1 - ratio) * final_net_pct
        else:
            blended_pct = final_net_pct

        pos["closed_reason"] = reason
        pos["closed_at"] = (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(close_ms / 1000))
            if close_ms else time.strftime("%Y-%m-%d %H:%M:%S")
        )
        pos["exit_price"] = exit_price
        pos["pnl_pct"] = round(blended_pct, 4)
        pos["pnl_usd"] = total_pnl_usd
        if processed_until is not None:
            pos["monitor_cursor_ms"] = processed_until

        if notify:
            closed_ids = {id(p) for p in closed_now}
            open_count = max(0, sum(1 for p in positions if id(p) not in closed_ids) - 1)
            result_text = _format_close(pos, exit_price, reason, total_pnl_usd, blended_pct,
                                         balance, open_count=open_count)
            alerts.send(result_text)
            alerts.strike(pos.get("alert_message_id"), pos.get("alert_text", ""), result_text)

        closed_now.append(pos)

    if own_alerts:
        alerts.flush()
    return still_open, closed_now



# ---------------- حمايتا انقلاب السوق وحارس الانعكاس ----------------

def _finalize_paper_close(pos, balance, exit_price, reason, notify=True, alerts=None, open_count=0):
    """محاسبة إغلاق فوري بالسعر الحالي (حماية)، تشمل ربح الجزئي إن وجد،
    بنفس معادلات الإغلاق في _check_positions. التنبيه مؤجل حتى الحفظ."""
    final_net_pct = (exit_price - pos["entry"]) / pos["entry"] * 100 - PAPER_TRADING_FEE_PCT
    final_pnl_usd = round(pos["size_usd"] * final_net_pct / 100, 8)
    partial_pnl_usd = pos.get("partial_pnl_usd", 0.0) if _is_finite_number(pos.get("partial_pnl_usd")) else 0.0
    total_pnl_usd = round(final_pnl_usd + partial_pnl_usd, 8)
    balance["available"] = round(balance["available"] + pos["size_usd"] + final_pnl_usd, 8)
    balance["realized_pnl_usd"] = round(balance.get("realized_pnl_usd", 0.0) + final_pnl_usd, 8)
    if total_pnl_usd >= 0:
        balance["wins"] = balance.get("wins", 0) + 1
    else:
        balance["losses"] = balance.get("losses", 0) + 1
    balance["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    ratio = pos.get("partial_ratio") or 0.0
    if pos.get("partial_done") and _is_finite_number(pos.get("partial_pnl_pct")):
        blended_pct = ratio * pos["partial_pnl_pct"] + (1 - ratio) * final_net_pct
    else:
        blended_pct = final_net_pct
    pos["closed_reason"] = reason
    pos["closed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    pos["exit_price"] = exit_price
    pos["pnl_pct"] = round(blended_pct, 4)
    pos["pnl_usd"] = total_pnl_usd
    pos["monitor_exit_interval"] = MONITOR_INTERVAL
    if notify and alerts is not None:
        result_text = _format_close(pos, exit_price, reason, total_pnl_usd, blended_pct,
                                     balance, open_count=open_count)
        silent = pos.get("alert_message_id") is None and pos.get("type") == "early"
        if not silent:
            alerts.send(result_text)
        alerts.strike(pos.get("alert_message_id"), pos.get("alert_text", ""), result_text)
    return pos


def _apply_paper_protections(positions, balance, price_map, market_regime=None,
                             reversal_detector=None, notify=True, alerts=None):
    """نفس حمايتي scanner.py وبنفس الترتيب: انقلاب السوق ثم حارس الانعكاس،
    بعد معالجة شموع المراقبة وقبل فتح صفقات جديدة. الأسعار الحالية فقط
    (لا قاع تاريخي)، والفرصة الواحدة لكل حماية تُستهلك عند فعل فعلي فقط.
    يرجع (المتبقية مفتوحة، المُغلقة الآن)."""
    price_map = price_map or {}
    still_open = list(positions or [])
    closed_now = []

    def _open_count():
        return max(0, len(still_open) - 1)

    # 1) حماية انقلاب السوق
    if REGIME_PROTECT_ENABLED and market_regime is not None and market_regime in REGIME_PROTECT_ON:
        remaining, protected = [], []
        for pos in still_open:
            if (not isinstance(pos, dict) or pos.get("closed_reason")
                    or pos.get("regime_protected") or pos.get("be_done")
                    or _position_invalid_reason(pos)):
                remaining.append(pos)
                continue
            symbol, entry, sl = pos.get("symbol"), pos.get("entry"), pos.get("sl")
            price = price_map.get(symbol)
            if not _is_finite_number(price) or price <= 0:
                remaining.append(pos)
                continue
            price = float(price)
            risk = _paper_pos_risk(pos)
            pct = (price - entry) / entry * 100
            if pct >= REGIME_PROTECT_MIN_PROFIT_PCT:
                new_sl = entry * (1 + PAPER_TRADING_FEE_PCT / 100)
                if sl < new_sl < price:
                    pos["sl_before_regime_protect"] = sl
                    pos["sl"] = new_sl
                    pos["regime_protected"] = True
                    pos["be_done"] = True
                    pos["regime_protected_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    pos["regime_protected_regime"] = market_regime
                    protected.append(symbol)
                remaining.append(pos)
                continue
            if (REGIME_PROTECT_CLOSE_LOSS_R > 0 and risk > 0 and price > sl
                    and (entry - price) >= risk * REGIME_PROTECT_CLOSE_LOSS_R):
                pos["regime_protected_regime"] = market_regime
                still_open = remaining + [pos]  # لحساب عدد المفتوحة في الرسالة
                closed_now.append(_finalize_paper_close(
                    pos, balance, price, "REGIME_EXIT", notify=notify,
                    alerts=alerts, open_count=_open_count()))
                continue
            remaining.append(pos)
        still_open = remaining
        if protected and notify and alerts is not None:
            alerts.send(
                f"🛡️ [محفظة وهمية] انقلاب السوق ({market_regime}) — نُقل وقف الخسارة "
                f"إلى نقطة التعادل لـ {len(protected)} صفقة رابحة:\n"
                + "\n".join(str(x).replace("USDT", "/USDT") for x in protected))

    # 2) حارس الانعكاس المحلي
    if REVERSAL_CHECK_ENABLED and reversal_detector is not None and still_open:
        remaining = []
        for pos in still_open:
            if (not isinstance(pos, dict) or pos.get("reversal_acted")
                    or pos.get("closed_reason") or _position_invalid_reason(pos)
                    or _hours_since(pos.get("opened_at", "")) < REVERSAL_MIN_HOURS):
                remaining.append(pos)
                continue
            symbol, entry = pos.get("symbol"), pos.get("entry")
            price = price_map.get(symbol)
            risk = _paper_pos_risk(pos)
            if not _is_finite_number(price) or price <= 0 or risk <= 0:
                remaining.append(pos)
                continue
            price = float(price)
            try:
                detected, why = reversal_detector(symbol, pos.get("interval", SCAN_INTERVAL))
            except Exception as e:
                print(f"⚠️ [محفظة وهمية] حارس الانعكاس {symbol}: فشل الفحص بأمان: {_safe_error(e)}")
                detected, why = False, ""
            if not detected:
                remaining.append(pos)
                continue
            silent = pos.get("alert_message_id") is None and pos.get("type") == "early"
            current_sl = float(pos.get("sl") or 0)

            def _record_action():
                pos["reversal_acted"] = True
                pos["reversal_detected_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                pos["reversal_reason"] = why

            peak = pos.get("max_high", max(price, entry))
            if not _is_finite_number(peak):
                peak = max(price, entry)
            peak_gain_r = (float(peak) - entry) / risk
            if peak_gain_r >= REVERSAL_PROFIT_LOCK_R:
                new_sl = max(current_sl, entry + (float(peak) - entry) * 0.5)
                if new_sl >= price:
                    _record_action()
                    still_open = remaining + [pos]
                    closed_now.append(_finalize_paper_close(
                        pos, balance, price, "REVERSAL_EXIT", notify=notify,
                        alerts=alerts, open_count=_open_count()))
                    continue
                if new_sl > current_sl:
                    _record_action()
                    pos["sl_before_reversal_lock"] = pos["sl"]
                    pos["sl"] = new_sl
                    if notify and alerts is not None and not silent:
                        alerts.send(_format_mgmt(
                            pos, f"🚨 انعكاس محلي ({why}) — قفل ربح بنقل الوقف"))
                remaining.append(pos)
                continue
            current_loss_r = (entry - price) / risk
            if 0 < current_loss_r < REVERSAL_EXIT_MAX_LOSS_R and price > current_sl:
                _record_action()
                still_open = remaining + [pos]
                closed_now.append(_finalize_paper_close(
                    pos, balance, price, "REVERSAL_EXIT", notify=notify,
                    alerts=alerts, open_count=_open_count()))
                continue
            if not pos.get("be_done"):
                be = _paper_breakeven(pos)
                if current_sl < be < price:
                    _record_action()
                    pos["sl_before_be"] = pos["sl"]
                    pos["sl"] = be
                    pos["be_done"] = True
                    pos["be_triggered_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    if notify and alerts is not None and not silent:
                        alerts.send(_format_mgmt(
                            pos, "🛡️ نقل وقف الخسارة للتعادل — حماية انعكاس احتياطية"))
            remaining.append(pos)
        still_open = remaining
    return still_open, closed_now


# ---------------- فتح صفقات جديدة ----------------

def _open_new(positions, balance, fresh, fresh_early, fresh_breakout, fresh_experimental,
              only_type=None, max_positions=None, position_size=None, notify=True,
              portfolio=None, alerts=None):
    """يفتح صفقات وهمية للإشارات الجديدة.
    الافتراضي = المحفظة الرئيسية (كل الأنواع + تيليجرام مؤجل لما بعد الحفظ).
    للمحافظ الفرعية: only_type=النوع، notify=False، portfolio="sub_<type>".
    ترتيب أولوية الأنواع ثابت كما صُمم (رسمية ثم مبكرة ثم انفجار ثم تجريبية)
    ونفس العملة قد تحجز خانة لكل نوع: تغيير ذلك سياسة توزيع لا إصلاح خطأ،
    وموثق قرارًا للمستخدم في التقرير."""
    max_positions = PAPER_MAX_POSITIONS if max_positions is None else max_positions
    position_size = PAPER_POSITION_SIZE if position_size is None else position_size
    tag = f"[محفظة وهمية — {portfolio}]" if portfolio else "[محفظة وهمية]"
    own_alerts = alerts is None and notify
    if own_alerts:
        alerts = _DeferredAlerts()

    candidates = []
    for r in fresh or []:
        candidates.append((r, "official"))
    for r in fresh_early or []:
        candidates.append((r, "early"))
    for r in fresh_breakout or []:
        candidates.append((r, "breakout"))
    for r in fresh_experimental or []:
        candidates.append((r, "experimental"))
    if only_type:
        candidates = [(r, t) for r, t in candidates if t == only_type]

    for r, sig_type in candidates:
        sig = _normalize_signal(r, sig_type)
        if sig is None:
            _bump_signal_counter(balance, sig_type, "invalid")
            print(f"{tag} إشارة {sig_type} فاسدة القيم — رُفضت دون فتح")
            continue
        _bump_signal_counter(balance, sig_type, "seen")
        if any(isinstance(p, dict) and p.get("symbol") == sig["symbol"]
               and p.get("type") == sig_type for p in positions):
            _bump_signal_counter(balance, sig_type, "duplicate")
            print(f"{tag} {sig['symbol']} ({sig_type}) مفتوحة أصلًا — تخطي المكرر")
            continue
        if len(positions) >= max_positions:
            _bump_signal_counter(balance, sig_type, "missed_max_positions")
            print(f"{tag} الحد الأقصى للصفقات المفتوحة ({max_positions}) — "
                  f"تفويت {sig['symbol']} ({sig_type})")
            continue
        if balance["available"] < position_size - 1e-9:
            _bump_signal_counter(balance, sig_type, "missed_balance")
            print(f"{tag} رصيد غير كافٍ (${balance['available']:.2f}) — "
                  f"تفويت {sig['symbol']} ({sig_type})")
            continue

        balance["available"] = round(balance["available"] - position_size, 8)
        pos = {
            "trade_id": uuid.uuid4().hex,
            "symbol": sig["symbol"],
            "entry": sig["entry"],
            "sl": sig["sl"],
            "tps": sig["tps"],
            "score": sig["score"],
            "type": sig_type,
            "size_usd": position_size,
            "initial_size_usd": position_size,
            "initial_risk": sig["entry"] - sig["sl"],
            "initial_tp1": sig["tps"][0],
            "opened_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mgmt_engine": "tm_v1" if TM_ENABLED else "off",
            "be_done": False,
            "partial_done": False,
            "trail_activated": False,
            "max_high": sig["entry"],
            "min_low": sig["entry"],
            "initial_sl": sig["sl"],
        }
        if portfolio:
            pos["portfolio"] = portfolio
        pos.update(_diagnostics(r, sig, sig_type))
        _bump_signal_counter(balance, sig_type, "taken")
        positions.append(pos)
        if notify:
            alerts.open(pos, _format_open(pos))

    if own_alerts:
        alerts.flush()


def _run_sub_portfolios(gist_files, price_map, monitor_map, fresh, fresh_early,
                        fresh_breakout, fresh_experimental, market_regime=None,
                        reversal_detector=None):
    """يشغّل دورة كاملة لكل محفظة فرعية مع عزل كل واحدة: فشل نوع واحد أو تلفه
    لا يجمّد البقية ولا الرئيسية، وحالته السابقة تبقى كما هي."""
    import copy
    state = load_sub_state(gist_files)
    closed_all = []
    for t in SIGNAL_TYPES:
        sub = state[t]
        if sub.get("_corrupt"):
            print(f"💼 [محفظة فرعية {t}] تالفة ومعزولة — تُركت حالتها الخام دون تغيير")
            continue
        snapshot = copy.deepcopy(sub)
        try:
            sub["positions"], closed = _check_positions(
                sub["positions"], sub["balance"], price_map, monitor_map, notify=False)
            sub["positions"], protected_closed = _apply_paper_protections(
                sub["positions"], sub["balance"], price_map,
                market_regime=market_regime, reversal_detector=reversal_detector,
                notify=False)
            closed.extend(protected_closed)
            _open_new(sub["positions"], sub["balance"], fresh, fresh_early,
                      fresh_breakout, fresh_experimental,
                      only_type=t, max_positions=SUB_MAX_POSITIONS,
                      position_size=SUB_POSITION_SIZE,
                      notify=False, portfolio=f"sub_{t}")
        except Exception as e:
            print(f"❌ [محفظة وهمية] فشلت دورة المحفظة الفرعية {t} ({_safe_error(e)}) — "
                  f"استُعيدت حالتها السابقة دون مساس بالبقية")
            state[t] = snapshot
            continue
        _check_accounting_invariant(sub["balance"], sub["positions"], f"محفظة فرعية {t}")
        closed_all.extend(closed)
        b = sub["balance"]
        print(f"💼 [محفظة فرعية {t}] متاح: ${b['available']:.2f} | مفتوحة: {len(sub['positions'])} "
              f"| أُغلقت الآن: {len(closed)} | ربح/خسارة متراكم: {b.get('realized_pnl_usd', 0):+.2f}$")
    return state, closed_all


# ---------------- نقطة الدخول: تُستدعى مرتين من scanner.py لكل دورة ----------------

def load_context():
    """يجلب ملفات Gist المحفظة الوهمية مرة واحدة لكل دورة. غياب الإعدادات أو
    فشل الجلب يرجع None مع خطأ صريح في السجل — لا دورة وهمية برأس مال جديد."""
    try:
        return _gist_get_all_files()
    except GistFetchError as e:
        print(f"❌ [محفظة وهمية] فشل جلب Gist ({_safe_error(e)}) — تخطي دورة المحفظة الوهمية هذه المرة.")
        return None


def get_open_symbols(gist_files):
    """الصفقات المفتوحة حاليًا لضمها لخريطة شموع المراقبة في scanner.py.
    تلف الرئيسية لا يمنع الفرعية والعكس، ولا إزالة لتكرار الرموز حتى لا
    تُسقط الصفقة الأقدم فتفوت شموعها."""
    if gist_files is None:
        return []
    combined = []
    try:
        combined.extend(p for p in load_positions(gist_files) if isinstance(p, dict))
    except Exception as e:
        print(f"⚠️ [محفظة وهمية] تعذّر قراءة صفقات الرئيسية المفتوحة: {_safe_error(e)}")
    if SUB_ENABLED:
        try:
            sub_state = load_sub_state(gist_files)
            for t in SIGNAL_TYPES:
                if not sub_state[t].get("_corrupt"):
                    combined.extend(p for p in sub_state[t]["positions"] if isinstance(p, dict))
        except Exception as e:
            print(f"⚠️ [محفظة وهمية] تعذّر قراءة صفقات المحافظ الفرعية المفتوحة: {_safe_error(e)}")
    return combined


def _persist_alert_ids(balance, positions, sub_state):
    """حفظ ثانٍ صغير لمعرفات رسائل الفتح بعد إرسالها، بعد التحقق أن الحالة
    المحفوظة ما زالت حالتنا (نفس معرفات الصفقات) فلا نمحو كتابة متداخلة.
    فشله لا يكرر أي تنبيه؛ أقصى أثره فقدان شطب رسالة الفتح عند الإغلاق."""
    try:
        current = _gist_get_all_files()
        saved_positions = load_positions(current)
        ours = {p.get("trade_id") for p in positions if isinstance(p, dict)}
        theirs = {p.get("trade_id") for p in saved_positions if isinstance(p, dict)}
        if ours != theirs:
            print("⚠️ [محفظة وهمية] تغيّرت الصفقات المحفوظة قبل حفظ معرفات الرسائل — تُركت دون كتابة")
            return False
    except Exception as e:
        print(f"⚠️ [محفظة وهمية] تعذّر التحقق قبل حفظ معرفات الرسائل: {_safe_error(e)}")
        return False
    files = {
        BALANCE_FILE: json.dumps(balance, ensure_ascii=False, separators=(",", ":")),
        POSITIONS_FILE: json.dumps(positions, ensure_ascii=False, separators=(",", ":")),
    }
    if sub_state is not None:
        files[SUB_STATE_FILE] = json.dumps(_sub_state_for_save(sub_state),
                                           ensure_ascii=False, separators=(",", ":"))
    return _gist_patch_files(files)


def run_cycle(gist_files, price_map, monitor_map, fresh, fresh_early,
              fresh_breakout, fresh_experimental, market_regime=None,
              reversal_detector=None):
    """
    يُستدعى مرة واحدة من داخل scanner.py في main(). التنبيهات تُجمَّع ولا
    تُرسل إلا بعد نجاح الحفظ («مرة واحدة على الأكثر»)، وفشل الحفظ صريح في
    السجل ويرجع False ولا تُرسل أي تنبيهات عن تغييرات لم تُحفظ.
    """
    if gist_files is None:
        return False
    snapshot = _state_snapshot(gist_files)
    try:
        balance = load_balance(gist_files)
        positions = load_positions(gist_files)
    except GistContentError as e:
        print(f"❌ [محفظة وهمية] حالة رئيسية تالفة — أُوقفت الدورة دون كتابة فوقها: {_safe_error(e)}")
        return False
    _check_accounting_invariant(balance, positions, "المحفظة الرئيسية")

    alerts = _DeferredAlerts()
    positions, closed_now = _check_positions(
        positions, balance, price_map, monitor_map, notify=True, alerts=alerts)
    positions, protected_closed = _apply_paper_protections(
        positions, balance, price_map, market_regime=market_regime,
        reversal_detector=reversal_detector, notify=True, alerts=alerts)
    closed_now.extend(protected_closed)
    _open_new(positions, balance, fresh, fresh_early, fresh_breakout,
              fresh_experimental, notify=True, alerts=alerts)

    sub_state, sub_closed = None, []
    if SUB_ENABLED:
        try:
            sub_state, sub_closed = _run_sub_portfolios(
                gist_files, price_map, monitor_map, fresh, fresh_early,
                fresh_breakout, fresh_experimental, market_regime=market_regime,
                reversal_detector=reversal_detector)
        except Exception as e:
            print(f"❌ [محفظة وهمية] فشلت دورة المحافظ الفرعية ({_safe_error(e)}) — تُترك حالتها السابقة دون تغيير.")
            sub_state, sub_closed = None, []

    print(f"💼 [محفظة وهمية] رصيد متاح: ${balance['available']:.2f} | صفقات مفتوحة: {len(positions)} "
          f"| أُغلقت الآن: {len(closed_now)} | ربح/خسارة متراكم: {balance.get('realized_pnl_usd', 0):+.2f}$")

    saved = _save_state(balance, positions, closed_now, gist_files,
                        sub_state=sub_state, sub_closed=sub_closed, snapshot=snapshot)
    if not saved:
        print("❌ [محفظة وهمية] فشل حفظ الحالة — حُجبت كل تنبيهات الدورة وستُعاد "
              "المعالجة حتميًا في الدورة التالية من الحالة المحفوظة")
        return False
    if alerts.flush():
        _persist_alert_ids(balance, positions, sub_state)
    return True
