#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
moja_funded_simulator.py
=========================
محاكاة: "لو دخلت بصفقات بوت السكانر (scanner.py) على حساب MOJA Funded
الممول (Crypto Spot, 2-Step Challenge) — هل كنت راح أربح التحدي أو أخسره؟"

المصدر: يحمّل الأرشيف الكامل للصفقات المغلقة (journal النشط closed_trades.json
+ سلسلة أرشيف الصفقات القديمة closed_trades_archive_000N.json عبر
archive_gists_chain.json/archive_index.json) — أبدًا الـ journal النشط لوحده.
للقراءة فقط: لا يكتب شيئًا في الـ Gist ولا يرسل تنبيهات.

قواعد MOJA Funded (من https://mojafunded.com/precios/ بتاريخ 2026-09-27 كما
وثّقها الملف الأصلي)، كلها ثابتة بغض النظر عن حجم الحساب ($5K...$200K):
    - Profit Target: Phase 1 = 8% | Phase 2 = 5%
    - Max Daily Loss = 5%   (من رصيد بداية اليوم)
    - Max Total Loss = 10%  (من رأس مال بداية المرحلة)
    - Min Trading Days = 7 أيام تداول فعلية (فيها صفقة واحدة على الأقل)
    - Trading Period = بدون حد زمني (Unlimited)

⚠️ افتراضات وتصحيحات منهجية مصرّح بها (العتبات أعلاه لم تتغير):
  1) المخاطرة RISK_PER_TRADE_PCT (افتراضي 1.0%) هي الخسارة عند ضرب الوقف
     الابتدائي، لا حجم المركز: حجم المركز = مبلغ المخاطرة ÷ مسافة الوقف %،
     وربح الصفقة = مبلغ المخاطرة × مضاعف المخاطرة R (الصافي% ÷ مسافة الوقف%).
     الصيغة الأصلية كانت تضرب مبلغ المخاطرة في العائد% مباشرة، فخسارة وقف
     ‎-2%‎ كانت تخسر 0.02% من الرصيد فقط — هدف 8% شبه مستحيل وحدّا الخسارة
     لا يُلمسان أبدًا. صفقة بلا initial_risk/sl صالح تُستبعد وتُعدّ.
  2) سبوت بلا رافعة: حجم المركز لا يتجاوز الرصيد الحالي ولو كانت مسافة
     الوقف أصغر من نسبة المخاطرة (المخاطرة الفعلية عندئذ أقل من المطلوبة).
  3) الصافي من pnl.py الموحّد: الإغلاق الجزئي مرجّح بنسبته والعمولة
     TRADING_FEE_PCT مرة واحدة. جزئي تالف = صفقة مستبعدة معدودة، لا رقم مختلق.
  4) الترتيب الزمني بوقت الفتح opened_at ويوم التداول يوم الفتح (الأصلي كان
     يرتّب بوقت الإغلاق رغم توثيقه العكس). تبسيط مصرّح به باقٍ: صفقة واحدة
     تلو الأخرى بلا تزامن، والخسارة اليومية تُفحص عند إغلاق كل صفقة من
     الرصيد المحقق فقط (لا عائمة داخل اليوم — غير قابلة للمعرفة من السجل).
     OPENED_AT_UTC_OFFSET_HOURS يحوّل يوم الفتح إلى UTC إن كان التسجيل محليًا.
  5) كل مرحلة حساب جديد: عند نجاح Phase 1 يعود الرصيد لحجم الحساب الابتدائي
     وتُصفّر أيام التداول، وحدّ الخسارة الكلية يُقاس من بداية المرحلة الحالية
     (الأصلي كان يركّب الرصيد عبر المرحلتين ويقيس الكلية من البداية الأولى).
  6) الفشل يُفحص قبل النجاح عند تحققهما في الصفقة نفسها (الأحوط)، وبلوغ
     الهدف قبل اكتمال أيام التداول لا يحسم شيئًا حتى يكتمل الشرطان معًا.
  7) قراءة صارمة: المقتطع يُجلب كاملًا من raw_url مع تحقق الحجم، والتالف أو
     متعذّر القراءة يوقف المحاكاة برمز فاشل إلا مع ALLOW_PARTIAL=1 فيُصرّح
     بالنقص. إزالة التكرار بـ trade_id الثابت بين النشط والأرشيف.
     لا صفقات مطابقة للفلتر نتيجة مشروعة برمز 0؛ كل الصفقات تالفة رمز فاشل.

الاستخدام:
    export GIST_TOKEN=xxxx
    export GIST_ID=xxxx                 # الـ Gist الرئيسي (نفس متغيرات scanner.py)
    export ARCHIVE_GIST_ID=xxxx         # (اختياري) لو الأرشيف بجست منفصل معروف
    python3 moja_funded_simulator.py --account 5000 --risk 1.0 --signal-type all \
        --from-date 2026-09-17
"""

import os
import re
import sys
import json
import math
import argparse
from datetime import datetime, timedelta, timezone

try:
    import requests
except ImportError:  # الاستيراد للاختبار لا يسقط؛ main يتحقق قبل الشبكة
    requests = None

from pnl import net_pnl_pct, FEE_PCT

# =========================== CONFIG (عدّل هنا) ===========================

TRADING_FEE_PCT = FEE_PCT      # من pnl.py: TRADING_FEE_PCT بافتراضي 0.2 وبفحص مجال
DEFAULT_RISK_PER_TRADE_PCT = 1.0  # افتراض: مخاطرة 1% من الرصيد الحالي عند الوقف لكل صفقة
DEFAULT_ACCOUNT_SIZE = 5000.0

# قواعد MOJA Funded (ثابتة لكل الأحجام حسب صفحة /precios/)
PHASE1_TARGET_PCT = 8.0
PHASE2_TARGET_PCT = 5.0
MAX_DAILY_LOSS_PCT = 5.0
MAX_TOTAL_LOSS_PCT = 10.0
MIN_TRADING_DAYS = 7

GIST_API = "https://api.github.com/gists/{gist_id}"
ACTIVE_FILE = "closed_trades.json"
ARCHIVE_PREFIX = "closed_trades_archive_"
ARCHIVE_CHAIN_FILE = "archive_gists_chain.json"
ARCHIVE_INDEX_FILE = "archive_index.json"

ALLOW_PARTIAL = os.environ.get("ALLOW_PARTIAL", "0").strip() == "1"

TYPES = ("official", "early", "breakout", "experimental")
# أسماء عربية كانت في مساعدة الأصلي لكن القيم المخزنة إنجليزية، فالفلتر العربي
# كان يطابق صفر صفقة بصمت. الآن تُترجم صراحة.
TYPE_ALIASES = {"all": "all", "الكل": "all", "رسمية": "official", "مبكرة": "early",
                "انفجار": "breakout", "تجريبية": "experimental",
                **{t: t for t in TYPES}}
CLOSED_REASON_AR = {
    "TP": "تحقق الهدف", "TP1": "تحقق الهدف TP1", "TP2": "تحقق الهدف الممتد TP2 (العداء)",
    "SL": "ضرب وقف الخسارة", "SL_TRAIL": "خروج العداء (وقف متحرك)",
    "BE_EXIT": "إغلاق عند التعادل", "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح",
    "EXPIRED": "انتهت صلاحية المراقبة (سقف زمني)",
    "REGIME_EXIT": "خروج احترازي — انقلاب السوق",
    "REVERSAL_EXIT": "خروج مبكر — انعكاس عملة الصفقة",
}

# ===========================================================================


def _env_offset_hours():
    raw = os.environ.get("OPENED_AT_UTC_OFFSET_HOURS", "0")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        v = None
    if v is None or not math.isfinite(v) or not (-14.0 <= v <= 14.0):
        print("⚠️ إعداد غير صالح OPENED_AT_UTC_OFFSET_HOURS — استُخدم 0")
        return 0.0
    return v


OPENED_AT_UTC_OFFSET_H = _env_offset_hours()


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
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})",
                  "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    text = re.sub(r"(?i)\b((?:access_token|auth_token|api_key|apikey|token|secret|password)=)"
                  r"[^&\s'\"]+", r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


def _short_id(gist_id):
    gid = str(gist_id or "")
    return f"{gid[:8]}…" if len(gid) > 8 else gid


class DataError(RuntimeError):
    """بيانات مصدر تالفة/ناقصة: المحاكاة تتوقف بدل نتيجة مضللة."""


# ---------------------------------------------------------------- قراءة Gist صارمة
def gh_headers():
    token = os.environ.get("GIST_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"token {token}"
    return headers


def fetch_gist_files(gist_id):
    """قاموس ملفات الـ Gist الخام (filename -> entry)؛ أي فشل DataError منقّى."""
    if requests is None:
        raise DataError("يلزم تثبيت المكتبة: pip install requests")
    try:
        r = requests.get(GIST_API.format(gist_id=gist_id), headers=gh_headers(), timeout=30)
        r.raise_for_status()
        files = r.json().get("files", {})
    except Exception as e:
        raise DataError(f"تعذّر جلب Gist {_short_id(gist_id)}: {_safe_error(e)}") from e
    if not isinstance(files, dict):
        raise DataError(f"رد Gist {_short_id(gist_id)} بلا قاموس ملفات صالح")
    return files


def _read_file_text(entry, filename):
    """المحتوى الكامل: المقتطع/الناقص عن الحجم المعلن يُجلب من raw_url، وأي تعذّر
    DataError — لا محتوى جزئي ولا فارغ يُعامل كأنه «لا صفقات»."""
    if not isinstance(entry, dict):
        raise DataError(f"{filename}: بيانات الملف غير صالحة")
    content = entry.get("content")
    size = entry.get("size")
    size = size if isinstance(size, (int, float)) and not isinstance(size, bool) and size >= 0 else 0
    if not entry.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not entry.get("truncated") and content is None and size == 0:
        return ""
    raw_url = entry.get("raw_url")
    if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
        raise DataError(f"{filename}: المحتوى مقتطع/غير صالح ولا يوجد raw_url آمن")
    try:
        rr = requests.get(raw_url, headers=gh_headers(), timeout=30)
        rr.raise_for_status()
        rr.encoding = "utf-8"
        text = rr.text
    except Exception as e:
        raise DataError(f"{filename}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise DataError(f"{filename}: المحتوى المجلوب أقصر من الحجم المعلن")
    return text


def _read_json(entry, filename):
    text = _read_file_text(entry, filename)
    if not text.strip():
        raise DataError(f"{filename}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        return json.loads(text)
    except Exception as e:
        raise DataError(f"{filename}: محتوى JSON تالف: {_safe_error(e)}") from e


def _read_trade_list(entry, filename):
    data = _read_json(entry, filename)
    if not isinstance(data, list):
        raise DataError(f"{filename}: المحتوى ليس قائمة صفقات")
    if any(not isinstance(t, dict) for t in data):
        raise DataError(f"{filename}: عناصر القائمة ليست صفقات صالحة")
    return data


def _trade_key(t):
    trade_id = t.get("trade_id")
    if isinstance(trade_id, str) and trade_id:
        return ("id", trade_id)
    return ("fp", json.dumps(t, sort_keys=True, ensure_ascii=False, default=str))


def _richness(t):
    return sum(1 for v in t.values() if v is not None and v != "")


def dedupe_trades(trades):
    """لا احتساب مزدوج بين النشط والأرشيف: trade_id الثابت إن وُجد، وإلا بصمة
    المحتوى الكاملة. عند تكرار المعرف تُبقى النسخة الأغنى، وعند التعادل الأخيرة
    (النشط يُقرأ أخيرًا). يرجع (الصفقات، عدد المكرر المحذوف)."""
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


def _archive_gist_ids(main_files, main_gist_id):
    """معرفات جسوت الأرشيف بصيغتها الحقيقية: السلسلة قائمة معرفات، والفهرس
    قاموس مفاتيحه المعرفات (قيمه تواريخ/أعداد — الأصلي كان يلتقطها كمعرفات).
    ملف موجود تالف مشكلة صريحة. الرئيسي يُدرج إن حمل ملفات أرشيف بنفسه."""
    ids, problems = [], []
    if ARCHIVE_CHAIN_FILE in main_files:
        try:
            chain = _read_json(main_files[ARCHIVE_CHAIN_FILE], ARCHIVE_CHAIN_FILE)
            if not isinstance(chain, list) or any(
                    not isinstance(x, str) or not x for x in chain):
                raise DataError(f"{ARCHIVE_CHAIN_FILE}: ليس قائمة معرفات صالحة")
            ids.extend(chain)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
    if ARCHIVE_INDEX_FILE in main_files:
        try:
            index = _read_json(main_files[ARCHIVE_INDEX_FILE], ARCHIVE_INDEX_FILE)
            if not isinstance(index, dict):
                raise DataError(f"{ARCHIVE_INDEX_FILE}: ليس قاموسًا")
            ids.extend(str(k) for k in index.keys() if k)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
    env_archive = os.environ.get("ARCHIVE_GIST_ID")
    if env_archive:
        ids.append(env_archive)
    if any(fn.startswith(ARCHIVE_PREFIX) for fn in main_files):
        ids.append(main_gist_id)
    ordered = list(dict.fromkeys(ids))
    return ordered, problems


def load_full_trade_archive():
    """الأرشيف الكامل: النشط + كل ملفات الأرشيف عبر السلسلة/الفهرس، بلا تكرار.
    أي جزء تالف/متعذّر يوقف المحاكاة إلا مع ALLOW_PARTIAL=1 فيُصرّح بالنقص."""
    main_gist_id = os.environ.get("GIST_ID")
    if not os.environ.get("GIST_TOKEN") or not main_gist_id:
        raise DataError("GIST_TOKEN أو GIST_ID غير موجودين في متغيرات البيئة.")

    print(f"[1/3] تحميل الـ Gist الرئيسي ({_short_id(main_gist_id)}) ...")
    main_files = fetch_gist_files(main_gist_id)
    if ACTIVE_FILE not in main_files:
        raise DataError(f"لم يُعثر على '{ACTIVE_FILE}' في الـ Gist الرئيسي — "
                        "تحقق أن GIST_ID هو جست البوت الصحيح.")
    archive_ids, problems = _archive_gist_ids(main_files, main_gist_id)
    print(f"      جسوت أرشيف للفحص: {len(archive_ids)}")

    archived = []
    for gid in archive_ids:
        try:
            files = main_files if gid == main_gist_id else fetch_gist_files(gid)
            names = sorted(fn for fn in files if fn.startswith(ARCHIVE_PREFIX))
            if not names:
                raise DataError(f"Gist أرشيف {_short_id(gid)} بلا أي ملف أرشيف")
            cnt = 0
            for nm in names:
                part = _read_trade_list(files[nm], nm)
                cnt += len(part)
                archived.extend(part)
            print(f"      [{'الرئيسي' if gid == main_gist_id else _short_id(gid)}] "
                  f"{len(names)} ملف أرشيف | {cnt} صفقة")
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))

    if problems:
        msg = "⚠️ فشل جلب جزء من الأرشيف:\n   - " + "\n   - ".join(problems)
        if ALLOW_PARTIAL:
            print(msg + "\n   (ALLOW_PARTIAL=1 → ستكمل المحاكاة بنتائج ناقصة مصرّح بها)")
        else:
            raise DataError(msg + "\nتوقّف لتجنّب نتيجة مضللة. أعد المحاولة أو ضع ALLOW_PARTIAL=1.")

    active = _read_trade_list(main_files[ACTIVE_FILE], ACTIVE_FILE)
    print(f"[2/3] journal نشط: {len(active)} صفقة | مؤرشفة: {len(archived)} صفقة")
    trades, removed = dedupe_trades(archived + active)
    if removed:
        print(f"      أُزيل {removed} سجل مكرر بـ trade_id/بصمة المحتوى (نشط/أرشيف)")
    print(f"[3/3] الإجمالي بعد الدمج وإزالة التكرار: {len(trades)} صفقة")
    return trades


# ---------------------------------------------------------------- تجهيز الصفقات
def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def parse_opened(trade):
    """وقت الفتح بصيغة البوت 'YYYY-MM-DD HH:MM:SS' (أو ISO قريبة)، مُعادًا
    كوقت ساذج بتوقيت UTC بعد طرح إزاحة التسجيل. None إن تعذّر."""
    raw = trade.get("opened_at")
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    parsed = None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    return parsed - timedelta(hours=OPENED_AT_UTC_OFFSET_H)


def parse_closed(trade):
    raw = trade.get("closed_at")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.strptime(raw.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed - timedelta(hours=OPENED_AT_UTC_OFFSET_H)


def risk_distance_pct(trade):
    """مسافة الوقف الابتدائي % من الدخول، أو None إن لم تكن صالحة (0 < مخاطرة < دخول)."""
    entry = _num(trade.get("entry"))
    if not entry or entry <= 0:
        return None
    risk = _num(trade.get("initial_risk"))
    if not risk or not (0 < risk < entry):
        sl = _num(trade.get("sl"))
        risk = (entry - sl) if (sl and 0 < sl < entry) else None
    return (risk / entry * 100.0) if risk else None


def closed_reason_ar(reason):
    if not isinstance(reason, str) or not reason:
        return "غير مسجّل"
    return CLOSED_REASON_AR.get(reason, reason)


# ---------------------------------------------------------------- المحاكاة
def simulate(trades, account_size, risk_pct, signal_type_filter="all",
             from_date=None, to_date=None, now=None):
    """يحاكي المرحلتين ويطبع الحكم. يرجع قاموس نتيجة فيه status:
    passed / failed / undecided / no_trades، والرصيد والمرحلة والمحتسبة
    والاستبعادات معدودة بالسبب. مدخلات غير صالحة ترفع ValueError."""
    if not math.isfinite(account_size) or account_size <= 0:
        raise ValueError("حجم الحساب يجب أن يكون مبلغًا موجبًا منتهيًا")
    if not math.isfinite(risk_pct) or not (0 < risk_pct <= 100):
        raise ValueError("نسبة المخاطرة يجب أن تكون في (0, 100]")
    if from_date and to_date and from_date > to_date:
        raise ValueError("--from-date بعد --to-date")
    wanted = TYPE_ALIASES.get(str(signal_type_filter or "all").strip().lower())
    if wanted is None:
        raise ValueError(f"نوع إشارة غير معروف: {signal_type_filter}")
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)

    excl = {}

    def drop(reason):
        excl[reason] = excl.get(reason, 0) + 1

    prepared = []
    for t in trades:
        if not isinstance(t, dict):
            drop("سجل ليس صفقة")
            continue
        ttype = t.get("type", "official")
        if ttype not in TYPES:
            drop("نوع إشارة غير معروف/مفقود")
            continue
        if wanted != "all" and ttype != wanted:
            drop("خارج فلتر نوع الإشارة")
            continue
        opened = parse_opened(t)
        if opened is None:
            drop("بلا وقت فتح صالح")
            continue
        closed = parse_closed(t)
        if opened > now or (closed and closed > now):
            drop("زمن في المستقبل")
            continue
        if closed and closed < opened:
            drop("إغلاق قبل الفتح")
            continue
        if from_date and opened.date() < from_date:
            drop("قبل --from-date")
            continue
        if to_date and opened.date() > to_date:
            drop("بعد --to-date")
            continue
        net = net_pnl_pct(t, TRADING_FEE_PCT)
        if net is None or not math.isfinite(net):
            drop("صافي غير قابل للحساب (أسعار/جزئي تالفة)")
            continue
        sl_pct = risk_distance_pct(t)
        if not sl_pct:
            drop("بلا مسافة وقف ابتدائي صالحة (initial_risk/sl)")
            continue
        prepared.append((opened, t, net, sl_pct))
    prepared.sort(key=lambda x: x[0])

    result = {"status": "no_trades", "balance": account_size, "phase": 1,
              "trading_days": 0, "included": len(prepared), "exclusions": excl}
    if not prepared:
        print("لا توجد صفقات محتسبة في المحاكاة.")
        for reason, count in sorted(excl.items(), key=lambda kv: -kv[1]):
            print(f"   مستبعدة ({reason}): {count}")
        return result

    balance = account_size
    phase = 1
    phase_start_balance = account_size
    day_start_balance = account_size
    current_day = None
    trading_days = set()
    reasons = {}

    print("\n" + "=" * 70)
    period_str = ""
    if from_date or to_date:
        period_str = f" | من {from_date or 'البداية'} إلى {to_date or 'اليوم'}"
    print(f"محاكاة تحدي MOJA Funded — حساب ${account_size:,.0f} | "
          f"مخاطرة عند الوقف/صفقة: {risk_pct}% | نوع الإشارة: {wanted}{period_str}")
    print(f"صفقات محتسبة: {len(prepared)} | عمولة مطبقة مرة واحدة: {TRADING_FEE_PCT}%")
    for reason, count in sorted(excl.items(), key=lambda kv: -kv[1]):
        print(f"   مستبعدة ({reason}): {count}")
    print("=" * 70)

    for opened, trade, net_pct, sl_pct in prepared:
        day_key = opened.date()
        if day_key != current_day:
            current_day = day_key
            day_start_balance = balance
        trading_days.add(day_key)
        label = closed_reason_ar(trade.get("closed_reason"))
        reasons[label] = reasons.get(label, 0) + 1

        # حجم المركز من مبلغ المخاطرة ومسافة الوقف، بسقف الرصيد (سبوت بلا رافعة)
        risk_amount = balance * (risk_pct / 100.0)
        notional = min(balance, risk_amount / (sl_pct / 100.0))
        pnl_amount = notional * (net_pct / 100.0)
        balance += pnl_amount

        daily_loss_pct = ((day_start_balance - balance) / day_start_balance * 100.0
                          if day_start_balance > 0 else 0.0)
        total_loss_pct = (phase_start_balance - balance) / phase_start_balance * 100.0
        phase_gain_pct = (balance - phase_start_balance) / phase_start_balance * 100.0

        # الفشل قبل النجاح عند تحققهما معًا (الأحوط)
        if daily_loss_pct >= MAX_DAILY_LOSS_PCT:
            print(f"\n❌ فشل التحدي (Phase {phase}) بتاريخ {day_key} — "
                  f"تجاوز Max Daily Loss ({daily_loss_pct:.2f}% ≥ {MAX_DAILY_LOSS_PCT}%)")
            print(f"   الرصيد عند الفشل: ${balance:,.2f}")
            result.update(status="failed", balance=balance, phase=phase,
                          trading_days=len(trading_days), reasons=reasons)
            return result
        if total_loss_pct >= MAX_TOTAL_LOSS_PCT:
            print(f"\n❌ فشل التحدي (Phase {phase}) بتاريخ {day_key} — "
                  f"تجاوز Max Total Loss ({total_loss_pct:.2f}% ≥ {MAX_TOTAL_LOSS_PCT}%)")
            print(f"   الرصيد عند الفشل: ${balance:,.2f}")
            result.update(status="failed", balance=balance, phase=phase,
                          trading_days=len(trading_days), reasons=reasons)
            return result

        target_pct = PHASE1_TARGET_PCT if phase == 1 else PHASE2_TARGET_PCT
        if phase_gain_pct >= target_pct and len(trading_days) >= MIN_TRADING_DAYS:
            if phase == 1:
                print(f"\n✅ نجاح Phase 1 بتاريخ {day_key} — ربح {phase_gain_pct:.2f}% "
                      f"(الهدف {target_pct}%) بعد {len(trading_days)} أيام تداول")
                # المرحلة الثانية حساب جديد بحجم الحساب الابتدائي
                phase = 2
                balance = account_size
                phase_start_balance = account_size
                day_start_balance = account_size
                current_day = None
                trading_days = set()
            else:
                print(f"\n🏆 نجاح Phase 2 — التحدي بالكامل ناجح بتاريخ {day_key} — "
                      f"ربح {phase_gain_pct:.2f}% (الهدف {target_pct}%) بعد "
                      f"{len(trading_days)} أيام تداول")
                print(f"   الرصيد النهائي: ${balance:,.2f}")
                print("   الحساب مؤهل للتمويل (funded) حسب قواعد MOJA Funded.")
                result.update(status="passed", balance=balance, phase=phase,
                              trading_days=len(trading_days), reasons=reasons)
                return result

    print("\n⏳ انتهت بيانات الصفقات المتاحة والتحدي لم يُحسم بعد.")
    print(f"   المرحلة الحالية: Phase {phase} | الرصيد: ${balance:,.2f} "
          f"({(balance - phase_start_balance) / phase_start_balance * 100:+.2f}% في هذه المرحلة)")
    print(f"   أيام التداول المحتسبة في هذه المرحلة: {len(trading_days)}/{MIN_TRADING_DAYS}")
    if reasons:
        print("   أسباب إغلاق الصفقات المحتسبة: " + " | ".join(
            f"{k}: {v}" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])))
    result.update(status="undecided", balance=balance, phase=phase,
                  trading_days=len(trading_days), reasons=reasons)
    return result


def _parse_date_arg(value, flag):
    if value is None or str(value).strip() == "":
        return None
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"{flag} يجب أن يكون بصيغة YYYY-MM-DD (استلمت: {value})")


def main(argv=None):
    parser = argparse.ArgumentParser(description="محاكاة تحدي MOJA Funded بصفقات بوت السكانر")
    parser.add_argument("--account", type=float, default=DEFAULT_ACCOUNT_SIZE,
                         help="حجم الحساب الممول بالدولار (5000, 10000, 25000, 50000, 100000, 200000)")
    parser.add_argument("--risk", type=float, default=DEFAULT_RISK_PER_TRADE_PCT,
                         help="نسبة المخاطرة عند الوقف من الرصيد الحالي لكل صفقة (%%)")
    parser.add_argument("--signal-type", type=str, default="all",
                         help="فلترة حسب نوع الإشارة: all/official/early/breakout/experimental "
                              "(أو بالعربية: رسمية/مبكرة/انفجار/تجريبية)")
    parser.add_argument("--from-date", type=str, default=None,
                         help="بداية المحاكاة بصيغة YYYY-MM-DD (مثال: 2026-09-17) — فارغ لكل التاريخ")
    parser.add_argument("--to-date", type=str, default=None,
                         help="نهاية المحاكاة بصيغة YYYY-MM-DD (اختياري)")
    args = parser.parse_args(argv)

    try:
        from_date = _parse_date_arg(args.from_date, "--from-date")
        to_date = _parse_date_arg(args.to_date, "--to-date")
        if not math.isfinite(args.account) or args.account <= 0:
            raise ValueError("--account يجب أن يكون مبلغًا موجبًا منتهيًا")
        if not math.isfinite(args.risk) or not (0 < args.risk <= 100):
            raise ValueError("--risk يجب أن يكون في (0, 100]")
        if from_date and to_date and from_date > to_date:
            raise ValueError("--from-date بعد --to-date")
        if TYPE_ALIASES.get(str(args.signal_type).strip().lower()) is None:
            raise ValueError(f"--signal-type غير معروف: {args.signal_type}")
    except ValueError as e:
        print(f"خطأ: {_redact_secrets(e)}", file=sys.stderr)
        return 2

    try:
        trades = load_full_trade_archive()
    except DataError as e:
        print(f"❌ {_redact_secrets(e)}", file=sys.stderr)
        return 1
    result = simulate(trades, args.account, args.risk, args.signal_type,
                      from_date=from_date, to_date=to_date)
    if result["status"] == "no_trades" and trades:
        # صفر محتسبة: مشروع إن كان بسبب الفلتر/النطاق، فاشل إن كانت كلها تالفة
        benign = {"خارج فلتر نوع الإشارة", "قبل --from-date", "بعد --to-date"}
        if any(reason not in benign for reason in result["exclusions"]):
            print("❌ كل الصفقات المحمّلة غير قابلة للمحاكاة — راجع أسباب الاستبعاد أعلاه.",
                  file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
