#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
export_app_data.py — يجمع نتائج سكربتات التقارير في ملف واحد app_reports.json داخل الـ Gist الرئيسي،
ليقرأه تطبيق Android ويعرضه. للقراءة من السكربتات فقط: لا يعدّل أي ملف آخر في الـ Gist.

يستدعي دوال السكربتات الموجودة مباشرة (نفس الأرقام تمامًا، بلا إعادة كتابة منطق الحساب):
  trade_stats.py          -> قسم "trade_stats" (تقرير موحّد لكل نوع + التفصيل + الخلاصة)
  market_regime_report.py -> قسم "market_regime" (نظام السوق × نوع الإشارة)
  trade_simulator.py      -> قسم "simulator" (إعدادات جاهزة: 7/10/30 يوم + منذ بداية السجل)
  paper_stats.py          -> قسم "paper" (مقارنة المحافظ الخمس + التفاصيل)

ضمانات السلامة:
  - الأرشيف الكامل دائمًا (السجل النشط + كل Gists الأرشيف عبر archive_gists_chain.json)؛
    أي فشل بجلب جزء منه يوقف ذلك القسم بدل نشر أرقام ناقصة (كما تفعل السكربتات الأصلية).
  - لا احتساب مزدوج: الصفقات المكررة بين النشط والأرشيف تُزال بهوية trade_id الثابتة
    (أو ببصمة المحتوى الكاملة للقديمة بلا معرف) قبل أي حساب في هذا الملف.
  - كل قسم معزول: فشل قسم لا يمنع بقية الأقسام. القسم الفاشل يُبقي آخر نسخة ناجحة موسومة stale
    بطابعها الزمني الأصلي وسبب الفشل، فلا يرى التطبيق صفحة فارغة ولا بيانات قديمة بطابع جديد.
  - الملف السابق app_reports.json يُقرأ قراءة كاملة (معالجة الاقتطاع عبر raw_url)؛
    التالف أو الفارغ أو المقتطع بلا سبيل لقراءته كاملًا يوقف التشغيل برمز خروج غير صفري
    ولا يُكتب فوقه، بدل معاملته كأنه غير موجود وفقدان النسخ الاحتياطية الصامت.
  - كل النصوص المنشورة (رسائل، ملاحظات، أخطاء) تُنقّى من الأسرار قبل الكتابة،
    وكل الأرقام تُتحقق منتهية (لا NaN/Infinity في JSON يقرأه التطبيق).
  - لا يكتب شيئًا إذا لم تتغير النتائج (إلا نبضة تحديث كل APP_EXPORT_HEARTBEAT ثانية).
  - لا يكتب إلا ملف app_reports.json، فلا يتعارض مع كتابات scanner.py.
  - رموز الخروج صريحة: 0 نجاح كامل، 1 فشل قسم أو أكثر أو قراءة/كتابة، 2 خطأ إعداد/استخدام.
    النشر الجزئي يحدث (مع وسم stale) لكنه يخرج بـ 1 فيظهر التشغيل أحمر لا أخضر صامتًا.

المتغيرات (Secrets): GIST_TOKEN, GIST_ID  (+ اختياري PAPER_GIST_ID, PAPER_GIST_TOKEN)
اختياري: APP_SIM_CAPITAL (400)، APP_SIM_SINCE ('YYYY-MM-DD HH:MM:SS' لحظة Reset)،
         APP_EXPORT_HEARTBEAT (600)

الاستخدام:
    python export_app_data.py
    python export_app_data.py --dry-run     # يبني ويطبع الحجم بدون كتابة
"""

import os
import re
import sys
import json
import time
import math
import datetime as dt
from urllib.parse import quote

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _env_secret(name):
    """قيمة سر من البيئة منقّاة من الفراغات الطرفية (سر منسوخ بسطر جديد زائد لا يكسر التفويض)."""
    value = os.environ.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _env_int(name, default, lo, hi):
    """عدد صحيح من البيئة ضمن مجال؛ الفاسد أو الخارج عن المجال يعود للافتراضي مع تحذير،
    بدل انهيار عند الاستيراد أو نبضة سالبة تكتب في كل تشغيل."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        print(f"⚠️ {name} غير صالح — استُخدم الافتراضي {default}.")
        return default
    if not lo <= value <= hi:
        print(f"⚠️ {name} خارج المجال [{lo}, {hi}] — استُخدم الافتراضي {default}.")
        return default
    return value


def _env_float(name, default, lo, hi):
    """عدد عشري من البيئة ضمن مجال (lo حصري)؛ الفاسد/غير المنتهي/الخارج يعود للافتراضي."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        print(f"⚠️ {name} غير صالح — استُخدم الافتراضي {default}.")
        return default
    if not math.isfinite(value) or not lo < value <= hi:
        print(f"⚠️ {name} خارج المجال ({lo}, {hi}] — استُخدم الافتراضي {default}.")
        return default
    return value


GIST_TOKEN = _env_secret("GIST_TOKEN")
GIST_ID = _env_secret("GIST_ID")
APP_FILE = "app_reports.json"
SCHEMA = 1
HEARTBEAT_SECONDS = _env_int("APP_EXPORT_HEARTBEAT", 600, 60, 86400)
SIM_CAPITAL = _env_float("APP_SIM_CAPITAL", 400.0, 0.0, 1e9)
SIM_SINCE = os.environ.get("APP_SIM_SINCE", "").strip()
SIM_DAYS = (7, 10, 30)

# متغير بيئة فارغ (Secret غير معرّف في workflow) يجب ألا يطغى على القيمة الافتراضية داخل paper_stats؛
# والقيمة الموجودة تُنقّى من الفراغات الطرفية قبل أن تقرأها السكربتات الأخرى.
for _k in ("PAPER_GIST_ID", "PAPER_GIST_TOKEN"):
    _v = _env_secret(_k)
    if _v:
        os.environ[_k] = _v
    else:
        os.environ.pop(_k, None)


# ---------------------------------------------------------------- تنقية الأسرار
def _redact_secrets(value):
    """يحجب قيم الأسرار المعروفة وأنماطها الشائعة من أي نص قبل طباعته أو نشره في ملف التطبيق.
    نفس منهج scanner.py المصحح، مع حجب معرفات الـ Gist والمحادثات أيضًا لأنها أسرار هنا
    وقد تظهر داخل روابط الطلبات في رسائل أخطاء السكربتات الأخرى."""
    text = "" if value is None else str(value)
    secret_values = set()
    for name in ("GIST_TOKEN", "GIST_ID", "PAPER_GIST_TOKEN", "PAPER_GIST_ID",
                 "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID",
                 "PAPER_TELEGRAM_TOKEN", "PAPER_TELEGRAM_CHAT_ID"):
        secret = os.environ.get(name)
        if secret and len(str(secret).strip()) >= 8:
            secret_values.add(str(secret).strip())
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


# أسباب الإغلاق الجديدة في scanner.py/paper_trading.py المصححين، بتسميتها العربية نفسها.
# سكربتات التقارير قد تطبع الرمز الخام؛ نستبدله بالتسمية مع إبقاء الرمز بين قوسين،
# ولا نكرر التسمية إن كانت موجودة أصلًا قبل الرمز.
_CLOSE_REASON_LABELS = {
    "BE_EXIT": "إغلاق عند التعادل",
    "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح",
}


def _label_close_reasons(text):
    for code, label in _CLOSE_REASON_LABELS.items():
        text = re.sub(r"(?<!" + re.escape(label) + r" \()\b" + code + r"\b",
                      f"{label} ({code})", text)
    return text


def _clean_text(text):
    return _label_close_reasons(_redact_secrets(text))


def _err_text(e):
    """صيغة تشخيصية آمنة للاستثناء: النوع والرسالة منقّاة، مقصوصة لطول معقول."""
    if isinstance(e, SystemExit):
        code = e.code
        text = code if isinstance(code, str) and code.strip() else f"توقّف السكربت (SystemExit: {code!r})"
    else:
        text = str(e).strip() or e.__class__.__name__
        text = f"{e.__class__.__name__}: {text}"
    return _redact_secrets(text)[:400]


# ---------------------------------------------------------------- أدوات عامة
def _headers():
    return {"Authorization": f"token {GIST_TOKEN}", "Accept": "application/vnd.github+json"}


def _gist_url():
    return f"https://api.github.com/gists/{quote(str(GIST_ID), safe='')}"


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s):
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def _is_finite_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _require_number(value, what):
    """رقم مطلوب في بيانات قسم: المفقود/الفاسد/غير المنتهي يفشل القسم صراحة (فيُبقى stale)
    بدل نشر صفر صامت يراه المستخدم رقمًا حقيقيًا."""
    if not _is_finite_number(value):
        raise ValueError(f"{what}: قيمة رقمية مفقودة أو غير صالحة")
    return float(value)


def _require_count(value, what):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{what}: عدّاد مفقود أو غير صالح")
    return value


def _require_messages(value, what):
    if not isinstance(value, list) or any(not isinstance(m, str) for m in value):
        raise ValueError(f"{what}: الرسائل ليست قائمة نصوص صالحة")
    return value


# ---------------------------------------------------------------- قراءة/كتابة ملف التطبيق
def _read_entry_text(entry):
    """المحتوى الكامل لملف app_reports.json من مدخل Gist، بمعالجة الاقتطاع.
    المقتطع أو الناقص عن الحجم المعلن يُجلب من raw_url مع التفويض؛ أي تعذّر يرفع
    استثناءً صريحًا ولا يرجع محتوى جزئيًا أبدًا."""
    if not isinstance(entry, dict):
        raise RuntimeError(f"{APP_FILE}: بيانات الملف غير صالحة")
    content = entry.get("content")
    size = entry.get("size") or 0
    if not _is_finite_number(size) or size < 0:
        size = 0
    if not entry.get("truncated") and isinstance(content, str) and content:
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    raw_url = entry.get("raw_url")
    if not raw_url:
        raise RuntimeError(f"{APP_FILE}: المحتوى مقتطع/فارغ/ناقص ولا يوجد raw_url لقراءته كاملًا")
    try:
        r = requests.get(raw_url, headers=_headers(), timeout=30)
        r.raise_for_status()
        r.encoding = "utf-8"
        text = r.text
    except Exception as e:
        raise RuntimeError(f"{APP_FILE}: فشلت القراءة الكاملة من raw_url: {_err_text(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise RuntimeError(f"{APP_FILE}: المحتوى المجلوب من raw_url أقصر من الحجم المعلن")
    if not text.strip():
        raise RuntimeError(f"{APP_FILE}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    return text


def read_previous():
    """يقرأ app_reports.json السابق كاملًا. غياب الملف فعلًا (أول تشغيل) يرجع {}؛
    فشل الشبكة أو الاقتطاع أو التلف يرفع استثناءً فلا نكتب فوق شيء لا نراه سليمًا."""
    try:
        r = requests.get(_gist_url(), headers=_headers(), timeout=20)
        r.raise_for_status()
        payload = r.json()
    except Exception as e:
        raise RuntimeError(f"تعذّرت قراءة الـ Gist: {_err_text(e)}") from e
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        raise RuntimeError("رد الـ Gist بلا قاموس ملفات صالح")
    if APP_FILE not in files:
        return {}
    text = _read_entry_text(files[APP_FILE])
    try:
        prev = json.loads(text)
    except Exception as e:
        raise RuntimeError(f"{APP_FILE}: محتوى JSON تالف — لن يُكتب فوقه: {_err_text(e)}") from e
    if not isinstance(prev, dict):
        raise RuntimeError(f"{APP_FILE}: المحتوى ليس قاموسًا — لن يُكتب فوقه")
    if "sections" in prev and not isinstance(prev["sections"], dict):
        raise RuntimeError(f"{APP_FILE}: حقل sections تالف — لن يُكتب فوقه")
    return prev


def write_file(text):
    """PATCH لملف واحد فقط مع إعادة محاولة للأخطاء العابرة (409/422/429/5xx/شبكة).
    أخطاء التفويض/الغياب (401/403/404) وغيرها من 4xx لا تُعاد. نص الخطأ منقّى من الأسرار،
    والنجاح يُتحقق من رد الـ API نفسه (وجود الملف في الرد) لا من رمز الحالة وحده."""
    body = {"files": {APP_FILE: {"content": text}}}
    last = None
    for attempt in range(1, 5):
        try:
            r = requests.patch(_gist_url(), headers=_headers(), json=body, timeout=30)
            if r.status_code == 200:
                try:
                    files = r.json().get("files") or {}
                except Exception:
                    files = {}
                if APP_FILE in files:
                    return True
                last = "رد 200 بلا تأكيد لوجود الملف المكتوب"
            else:
                last = f"HTTP {r.status_code}: {_redact_secrets(r.text)[:200]}"
                if r.status_code not in (409, 422, 429) and r.status_code < 500:
                    break
        except requests.RequestException as e:
            last = _err_text(e)
        if attempt < 4:
            time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(f"فشل كتابة {APP_FILE}: {last}")


# ---------------------------------------------------------------- إزالة التكرار بهوية الصفقة
def _trade_fingerprint(trade):
    return json.dumps(trade, sort_keys=True, ensure_ascii=False, default=str)


def _richness(trade):
    return sum(1 for v in trade.values() if v is not None and v != "" and v != [] and v != {})


def _dedupe_trades(trades, what):
    """إزالة النسخ المكررة بين السجل النشط والأرشيف حتى لا تُحتسب الصفقة مرتين.
    الهوية trade_id الثابت إن وُجد، وإلا بصمة المحتوى الكاملة (لا تُحذف صفقتان مختلفتان
    ولو اشتركتا في الرمز والوقت). عند اختلاف نسختين بنفس الهوية تُبقى الأغنى حقولًا
    (مثلًا النسخة المعبّأة بأثر رجعي) في موضع أول ظهور. يرجع (القائمة، عدد المحذوف)."""
    if not isinstance(trades, list) or any(not isinstance(t, dict) for t in trades):
        raise ValueError(f"{what}: قائمة الصفقات ليست قائمة قواميس صالحة")
    seen, merged, removed = {}, [], 0
    for t in trades:
        trade_id = t.get("trade_id")
        key = ("id", trade_id) if isinstance(trade_id, str) and trade_id else ("fp", _trade_fingerprint(t))
        if key in seen:
            removed += 1
            idx = seen[key]
            if _richness(t) > _richness(merged[idx]):
                merged[idx] = t
            continue
        seen[key] = len(merged)
        merged.append(t)
    return merged, removed


# ---------------------------------------------------------------- لقطة الصفقات (مرة واحدة)
_cache = {}


def _stats_snapshot():
    """السجل النشط + كل الأرشيف (نفس load_closed_trades في trade_stats.py)،
    بعد إزالة التكرار بهوية trade_id والتحقق البنيوي من القوائم."""
    if "err" in _cache:
        raise RuntimeError(_cache["err"])
    if "snap" not in _cache:
        try:
            import trade_stats
            trades, notes, _open_count = trade_stats.load_closed_trades()
            open_positions = trade_stats.load_open_positions()
            trades, removed = _dedupe_trades(trades, "trade_stats")
            open_positions, _removed_open = _dedupe_trades(open_positions, "open_positions")
            if not isinstance(notes, list) or any(not isinstance(n, str) for n in notes):
                raise ValueError("trade_stats: الملاحظات ليست قائمة نصوص صالحة")
            _cache["snap"] = (trades, notes, open_positions, removed)
        except BaseException as e:
            _cache["err"] = _err_text(e)
            raise
    return _cache["snap"]


# ---------------------------------------------------------------- الأقسام
def build_trade_stats():
    import trade_stats
    trades, notes, open_positions, removed = _stats_snapshot()
    messages, _per_trade = trade_stats.build_messages(trades, open_count=len(open_positions))
    return {"messages": _require_messages(messages, "trade_stats"), "notes": notes,
            "trades_count": len(trades), "open_count": len(open_positions),
            "duplicates_removed": removed}


def build_market_regime():
    import market_regime_report as mrr
    trades, _notes, _open, removed = _stats_snapshot()
    eligible = [t for t in trades if t.get("market_regime") in mrr.REGIME_LABELS]
    # الشفافية: كم من المؤهلة وُسمت market_regime_backfilled (عُبّئت بأثر رجعي لا لحظيًا)
    backfilled = sum(1 for t in eligible if t.get("market_regime_backfilled") is True)

    head = [f"📊 حسب نظام السوق — كل الأنواع مجتمعة",
            f"{len(eligible)} صفقة تملك market_regime من أصل {len(trades)}",
            f"منها {backfilled} موسومة market_regime_backfilled (معدّلة بأثر رجعي)"]
    for regime, label in mrr.REGIME_LABELS.items():
        subset = [t for t in eligible if t.get("market_regime") == regime]
        head.append(f"{label}: {mrr.format_summary(mrr.summarize(subset))}")
    messages = ["\n".join(head)]

    for ttype, tlabel in mrr.TYPE_LABELS.items():
        type_trades = [t for t in eligible if t.get("type") == ttype]
        lines = [f"{tlabel} — إجمالي {len(type_trades)} صفقة مؤهلة"]
        for regime, rlabel in mrr.REGIME_LABELS.items():
            subset = [t for t in type_trades if t.get("market_regime") == regime]
            lines.append(f"{rlabel}: {mrr.format_summary(mrr.summarize(subset))}")
        messages.append("\n".join(lines))

    messages.append("ملاحظة: PF والصافي محسوبان من النسب المئوية للصفقة (وليس من مبالغ $) — تقريبي.")
    return {"messages": messages, "eligible": len(eligible), "backfilled": backfilled,
            "duplicates_removed": removed}


def _pack_preset(key, label, text, res):
    if not isinstance(res, dict) or not isinstance(text, str):
        raise ValueError(f"simulator/{key}: نتيجة المحاكاة غير صالحة")
    by_type = {}
    for k, v in (res.get("by_type") or {}).items():
        if not isinstance(v, dict):
            raise ValueError(f"simulator/{key}: تفصيل النوع {k} غير صالح")
        by_type[k] = {"count": _require_count(v.get("count"), f"simulator/{key}/{k}.count"),
                      "profit": round(_require_number(v.get("profit"), f"simulator/{key}/{k}.profit"), 2),
                      "wins": _require_count(v.get("wins"), f"simulator/{key}/{k}.wins"),
                      "losses": _require_count(v.get("losses"), f"simulator/{key}/{k}.losses")}
    n = _require_count(res.get("n"), f"simulator/{key}.n")
    wins = _require_count(res.get("wins"), f"simulator/{key}.wins")
    losses = _require_count(res.get("losses"), f"simulator/{key}.losses")
    if wins + losses > n:
        raise ValueError(f"simulator/{key}: الرابحة+الخاسرة أكبر من عدد الصفقات")
    capital = _require_number(res.get("capital"), f"simulator/{key}.capital")
    if capital <= 0:
        raise ValueError(f"simulator/{key}: رأس المال غير موجب")
    return {
        "key": key, "label": label, "text": text,
        "res": {
            "n": n, "skipped": _require_count(res.get("skipped"), f"simulator/{key}.skipped"),
            "wins": wins, "losses": losses,
            "win_rate": _require_number(res.get("win_rate"), f"simulator/{key}.win_rate"),
            "capital": capital,
            "slot_amount": _require_number(res.get("slot_amount"), f"simulator/{key}.slot_amount"),
            "max_concurrent": _require_count(res.get("max_concurrent"), f"simulator/{key}.max_concurrent"),
            "total_profit": _require_number(res.get("total_profit"), f"simulator/{key}.total_profit"),
            "final_balance": _require_number(res.get("final_balance"), f"simulator/{key}.final_balance"),
            "by_type": by_type,
        },
    }


def build_simulator():
    import trade_simulator as ts
    trades, archives_found, fetch_error = ts.fetch_all_trades()
    if fetch_error:
        raise RuntimeError("تعذّر جلب جزء من الأرشيف — لن تُنشر محاكاة ناقصة")
    archives_found = _require_count(archives_found, "simulator.archives_found")
    trades, removed = _dedupe_trades(trades, "simulator")

    presets = []
    for d in SIM_DAYS:
        res = ts.simulate(trades, d, SIM_CAPITAL, ts.MAX_CONCURRENT, "all", False, "tp1",
                          debug=False, window_by="closed", since=None, since_mode="open")
        presets.append(_pack_preset(f"d{d}", f"{d} أيام", ts.format_message(d, res, archives_found), res))

    since, label, skipped_opened = None, "منذ بداية السجل", 0
    if SIM_SINCE:
        # إعداد مكتوب لكنه غير قابل للتحليل أو في المستقبل: خطأ إعداد صريح يفشل القسم
        # (فيُبقى stale) بدل نشر نافذة زمنية مختلفة بصمت.
        try:
            since = ts.parse_dt(SIM_SINCE)
        except Exception as e:
            raise ValueError(f"APP_SIM_SINCE غير قابل للتحليل: {_err_text(e)}") from e
        label = "منذ آخر Reset"
        since_aware = since if since.tzinfo else since.replace(tzinfo=dt.timezone.utc)
        if since_aware > _now():
            raise ValueError("APP_SIM_SINCE في المستقبل — لن تُنشر محاكاة بنافذة فارغة")
    if since is None:
        firsts = []
        for t in trades:
            try:
                firsts.append(ts.parse_dt(t["opened_at"]))
            except Exception:
                skipped_opened += 1
        since = min(firsts) if firsts else None
    if since is not None:
        res = ts.simulate(trades, 10, SIM_CAPITAL, ts.MAX_CONCURRENT, "all", False, "tp1",
                          debug=False, window_by="closed", since=since, since_mode="open")
        text = ts.format_message(10, res, archives_found)
        if skipped_opened:
            text += (f"\n⚠️ {skipped_opened} صفقة بلا opened_at صالح لم تدخل تحديد بداية السجل،"
                     " فقد تبدأ النافذة بعد أول صفقة فعلية.")
        presets.append(_pack_preset("since", label, text, res))

    return {"presets": presets, "capital": SIM_CAPITAL, "archives_found": archives_found,
            "duplicates_removed": removed, "since_skipped_opened_at": skipped_opened}


def build_paper():
    import paper_stats as ps
    trades, notes, balance, positions, sub_state = ps.load_all()
    trades, removed = _dedupe_trades(trades, "paper")
    positions, _removed_pos = _dedupe_trades(positions if positions is not None else [], "paper.positions")
    messages = _require_messages(
        ps.build_messages(trades, notes, balance, positions, None, sub_state, None), "paper")

    # الرصيد الرئيسي مطلوب صراحة: غيابه أو تلفه يفشل القسم (stale) بدل نشر أصفار
    # يقرأها المستخدم رأس مال وربحًا حقيقيين.
    if not isinstance(balance, dict) or not balance:
        raise ValueError("paper: رصيد المحفظة الرئيسية غير متاح")
    bal = {
        "available": _require_number(balance.get("available"), "paper.balance.available"),
        "initial_capital": _require_number(balance.get("initial_capital"), "paper.balance.initial_capital"),
        "realized_pnl_usd": _require_number(balance.get("realized_pnl_usd"), "paper.balance.realized_pnl_usd"),
        "open_count": len(positions),
    }
    if bal["initial_capital"] <= 0:
        raise ValueError("paper: رأس المال الابتدائي غير موجب")

    default_capital = _require_number(getattr(ps, "DEFAULT_CAPITAL", None), "paper.DEFAULT_CAPITAL")
    if default_capital <= 0:
        raise ValueError("paper: DEFAULT_CAPITAL غير موجب")

    valid = ps.prep(trades, None)
    by_pf = {k: [t for t in valid if t["_pf"] == k] for k in ps.PORTFOLIO_KEYS}
    compare = []
    for key, label in ps.PORTFOLIOS:
        r = ps.analyze(by_pf[key])
        if not isinstance(r, dict):
            raise ValueError(f"paper/{key}: نتيجة التحليل غير صالحة")
        if key == "main":
            cap = bal["initial_capital"]
        else:
            sub = (sub_state or {}).get(key[4:]) if isinstance(sub_state, dict) else None
            sub_bal = sub.get("balance") if isinstance(sub, dict) else None
            if isinstance(sub_bal, dict) and sub_bal:
                cap = _require_number(sub_bal.get("initial_capital"), f"paper/{key}.initial_capital")
                if cap <= 0:
                    raise ValueError(f"paper/{key}: رأس المال الابتدائي غير موجب")
            else:
                cap = default_capital
        n = _require_count(r.get("n"), f"paper/{key}.n")
        # محفظة بلا صفقات مغلقة بعد: analyze يرجع {"n": 0} فقط، فالأصفار
        # هنا عرض صادق لفراغها لا رقم مختلق، وn=0 يصرّح بذلك للتطبيق.
        compare.append({
            "key": key, "label": label,
            "n": n,
            "wr": _require_number(r.get("wr", 0.0 if n == 0 else None), f"paper/{key}.wr"),
            "mean": _require_number(r.get("mean", 0.0 if n == 0 else None), f"paper/{key}.mean"),
            "total_usd": _require_number(r.get("total_usd", 0.0 if n == 0 else None), f"paper/{key}.total_usd"),
            "cap": cap,
        })

    return {"messages": messages, "compare": compare, "balance": bal,
            "duplicates_removed": removed}


def build_market_now():
    """وضع السوق الحالي (BTCUSDT) بنفس منطق scanner.py، ليعرضه التطبيق في خانة الأداء.
    تعذّر الحساب (None) يُنشر unknown صراحة لا قيمة قديمة بطابع جديد، وقيمة خارج
    التسميات المعروفة تفشل القسم بدل عرضها للمستخدم."""
    import scanner
    regime = scanner.fetch_market_regime()
    if regime is not None and regime not in ("trending_up", "trending_down", "ranging"):
        raise ValueError(f"market_now: نظام سوق غير معروف: {_redact_secrets(regime)[:80]}")
    interval = scanner.INTERVAL
    if not isinstance(interval, str) or not interval:
        raise ValueError("market_now: إطار زمني غير صالح")
    return {"regime": regime or "unknown", "interval": interval}


BUILDERS = [
    ("trade_stats", build_trade_stats),
    ("market_regime", build_market_regime),
    ("simulator", build_simulator),
    ("paper", build_paper),
    ("market_now", build_market_now),
]


# ---------------------------------------------------------------- التحقق من بيانات القسم قبل النشر
def _validate_section(name, data):
    """تحقق بنيوي أخير قبل النشر: أنواع JSON فقط، أرقام منتهية، ونصوص منقّاة من الأسرار
    وموسومة أسباب الإغلاق الجديدة بالعربية. أي خلل يفشل القسم فيُبقى آخر نسخة سليمة stale."""
    if not isinstance(data, dict):
        raise ValueError(f"{name}: بيانات القسم ليست قاموسًا")

    def walk(value, path):
        if isinstance(value, str):
            return _clean_text(value)
        if isinstance(value, bool) or value is None or isinstance(value, int):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"{name}{path}: رقم غير منتهٍ لن يُنشر")
            return value
        if isinstance(value, (list, tuple)):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(value)]
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if not isinstance(k, str):
                    raise ValueError(f"{name}{path}: مفتاح غير نصي")
                out[_redact_secrets(k)] = walk(v, f"{path}.{k}")
            return out
        raise ValueError(f"{name}{path}: نوع غير قابل للنشر ({type(value).__name__})")

    return walk(data, "")


def _usable_stale(old):
    """آخر نسخة ناجحة صالحة بنيويًا لإبقائها stale، أو None. طابعها الأصلي يبقى كما هو."""
    if not isinstance(old, dict) or not old.get("ok"):
        return None
    core = {k: v for k, v in old.items() if k not in ("ok", "stale", "error", "updated_at")}
    try:
        core = _validate_section("stale", core)
    except Exception:
        return None
    core["updated_at"] = old.get("updated_at") if isinstance(old.get("updated_at"), str) else ""
    return core


# ---------------------------------------------------------------- التشغيل
def _strip(sections):
    return {k: {kk: vv for kk, vv in (v or {}).items() if kk != "updated_at"}
            for k, v in sections.items() if isinstance(v, dict)}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["-h"], ["--help"]):
        print("الاستخدام: python export_app_data.py [--dry-run]")
        return 0
    if args not in ([], ["--dry-run"]):
        # وسيط مجهول (مثل --dryrun بخطأ مطبعي) لا يتحول بصمت إلى كتابة فعلية
        print(f"❌ وسائط غير معروفة: {_redact_secrets(' '.join(args))[:120]} — الاستخدام: [--dry-run]")
        return 2
    dry = args == ["--dry-run"]
    if not GIST_TOKEN or not GIST_ID:
        print("❌ GIST_TOKEN أو GIST_ID غير موجودين.")
        return 2

    t0 = time.time()
    try:
        prev = read_previous()
    except Exception as e:
        print(f"❌ {_err_text(e)} — لم يُكتب شيء.")
        return 1
    prev_sections = prev.get("sections") or {}
    stamp = _iso(_now())

    sections, failed_names = {}, []
    for name, fn in BUILDERS:
        try:
            data = _validate_section(name, fn())
            data.update({"ok": True, "stale": False, "error": "", "updated_at": stamp})
            sections[name] = data
            print(f"✅ {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:   # يشمل SystemExit الصادر من السكربتات عند الفشل
            failed_names.append(name)
            msg = _err_text(e)
            print(f"⚠️ {name}: {msg}")
            old = _usable_stale(prev_sections.get(name))
            if old is not None:
                old.update({"ok": True, "stale": True, "error": msg})
                sections[name] = old
            else:
                sections[name] = {"ok": False, "stale": False, "error": msg, "updated_at": ""}

    if len(failed_names) == len(BUILDERS):
        print("❌ فشلت كل الأقسام — لم يُكتب شيء.")
        return 1

    new_core = json.dumps(_strip(sections), sort_keys=True, ensure_ascii=False, allow_nan=False)
    try:
        old_core = json.dumps(_strip(prev_sections), sort_keys=True, ensure_ascii=False,
                              allow_nan=False) if prev.get("schema") == SCHEMA else ""
    except (TypeError, ValueError):
        old_core = ""   # نسخة سابقة بأرقام غير منتهية: تُستبدل ولا توقف التشغيل
    prev_t = _parse_iso(prev.get("generated_at", ""))
    age = (_now() - prev_t).total_seconds() if prev_t else None
    if new_core == old_core and age is not None and 0 <= age < HEARTBEAT_SECONDS:
        print(f"⏭️ لا تغيير (عمر النسخة الحالية {age:.0f}ث) — تخطّي الكتابة.")
        return 1 if failed_names else 0

    payload = {"schema": SCHEMA, "generated_at": stamp,
               "duration_s": round(time.time() - t0, 1), "sections": sections,
               "partial": bool(failed_names), "failed_sections": failed_names}
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    print(f"📦 حجم {APP_FILE}: {len(text.encode('utf-8')):,} بايت | أقسام فاشلة: {len(failed_names)}")
    if dry:
        print("(dry-run) لم يُكتب شيء.")
        return 1 if failed_names else 0
    try:
        write_file(text)
    except Exception as e:
        print(f"❌ {_err_text(e)}")
        return 1
    print("💾 تم النشر.")
    if failed_names:
        print(f"⚠️ نُشر جزئيًا؛ أقسام فاشلة/قديمة: {', '.join(failed_names)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
