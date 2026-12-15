#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
إعادة ضبط شاملة (بدون نسخة احتياطية افتراضيًا) لبوت السكانر والمحفظة الوهمية.

الغرض كما كان: تصفير حالة السكانر (ذاكرة التنبيهات، الصفقات المفتوحة، السجل
النشط، الإحصائيات، سلسلة/فهرس الأرشيف، ملفات الأرشيف داخل الـGist الرئيسي
وGists الأرشيف المنفصلة) وتصفير المحفظة الوهمية (الرئيسية والمحافظ الفرعية
الأربع والصفقات والسجل والأرشيف) والبدء من رأس المال الأصلي. لا تُختلق صفقات
مغلقة ولا أسباب إغلاق (BE_EXIT/PROFIT_LOCK_EXIT) ولا trade_id: القوائم تُفرَّغ
فقط، فلا تنبيهات تُرسل من هذه الأداة أصلًا.

السلامة (أداة مدمرة):
- الوضع الافتراضي تجريبي (dry-run): قراءة وملخص وبصمة فقط، بلا أي كتابة.
- التنفيذ الفعلي يحتاج معًا: علم --execute ومتغير FULL_RESET_CONFIRM=RESET
  بالضبط. غياب أيٍّ منهما يعني صفر كتابة (ورمز خروج فاشل عند طلب التنفيذ
  بتأكيد خاطئ، قبل أي اتصال بالشبكة).
- فحص مسبق كامل للجهتين ولكل Gists الأرشيف قبل أول حذف: قراءة تعالج المحتوى
  المقتطع عبر raw_url، وترفض التالف/غير المتوقع بدل الكتابة فوقه أو حذفه.
  فشل أي فحص يوقف كل شيء والحالة كما هي.
- بصمة SHA-256 وملخص عددي قبل التدمير، وإعادة قراءة قبل الكتابة لكشف أي
  كتابة متداخلة من البوت الدوري منذ الفحص (وملف التشغيل يستعمل مجموعة
  التزامن نفسها market-scanner فينتظر دوره بدل التداخل).
- نسخة احتياطية افتراضية قبل التدمير: Gist خاص واحد فيه ملفات الحالة
  والأرشيف وبصماتها، يُنشأ قبل أي حذف وفشله يوقف التنفيذ. إلغاؤها صراحة
  فقط (FULL_RESET_BACKUP=0 أو --no-backup) لمن يقصد خسارة التاريخ بلا رجعة.
- ترتيب قابل لإعادة التنفيذ: حذف Gists الأرشيف المنفصلة أولًا والسلسلة ما
  زالت سليمة (404 = محذوف سلفًا = نجاح)، ثم تصفير الرئيسيين. أي فشل جزئي
  يرجع برمز غير صفري وإعادة التشغيل بالتأكيد نفسه تُكمل دون تضاعف.
- كل رسائل الخطأ منقّاة من الأسرار، ولا تُطبع محتويات الحالة أبدًا.

متغيرات البيئة:
- GIST_TOKEN / GIST_ID            : Gist السكانر (إلزامية)
- PAPER_GIST_ID                   : Gist المحفظة الوهمية (إلزامية؛ لا قيمة
                                    مكتوبة بالكود، تمامًا كما في paper_trading.py)
- PAPER_GIST_TOKEN                : اختياري، يرجع إلى GIST_TOKEN عند غيابه
- PAPER_CAPITAL / PAPER_SUB_CAPITAL: رأس المال (افتراضيًا 400 لكل منهما،
                                    بنفس مجال تحقق paper_trading.py)
- FULL_RESET_CONFIRM              : يجب أن يساوي RESET بالضبط للتنفيذ
- FULL_RESET_BACKUP               : النسخة الاحتياطية مفعّلة افتراضيًا؛
                                    0/false/no/off لإلغائها صراحة فقط
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time

import requests

# ---------------- أسماء ملفات الحالة (مطابقة scanner.py وpaper_trading.py) ----------------
GIST_FILENAME = "alerted_state.json"
POSITIONS_GIST_FILE = "open_positions.json"
CLOSED_GIST_FILE = "closed_trades.json"
STATS_GIST_FILE = "stats.json"
ARCHIVE_PREFIX = "closed_trades_archive_"
ARCHIVE_CHAIN_FILE = "archive_gists_chain.json"
ARCHIVE_INDEX_FILE = "archive_index.json"

SIGNAL_TYPES = ("official", "early", "breakout", "experimental")
PAPER_BALANCE_FILE = "paper_balance.json"
PAPER_POSITIONS_FILE = "paper_positions.json"
PAPER_CLOSED_FILE = "paper_closed_trades.json"
PAPER_SUB_STATE_FILE = "paper_sub_portfolios.json"
PAPER_ARCHIVE_PREFIX = "paper_closed_trades_archive_"
PAPER_ARCHIVE_CHAIN_FILE = "paper_archive_gists_chain.json"
PAPER_ARCHIVE_INDEX_FILE = "paper_archive_index.json"

CONFIRM_WORD = "RESET"
_GIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_API = "https://api.github.com/gists"


class ResetError(Exception):
    """خطأ تشغيلي صريح؛ exit_code يميّز الإعداد/التأكيد (2) عن الفشل (1)."""

    def __init__(self, message, exit_code=1):
        super().__init__(message)
        self.exit_code = exit_code


# ---------------- تنقية الأسرار (نفس منطق قلب البوت) ----------------

def _redact_secrets(value):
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


# ---------------- الإعدادات ----------------

class Config:
    def __init__(self, gist_token, gist_id, paper_token, paper_gist_id,
                 paper_capital, sub_capital):
        self.gist_token = gist_token
        self.gist_id = gist_id
        self.paper_token = paper_token
        self.paper_gist_id = paper_gist_id
        self.paper_capital = paper_capital
        self.sub_capital = sub_capital


def _capital(env, name):
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return 400.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ResetError(f"{name} ليس رقمًا صالحًا — أُلغي كل شيء قبل أي اتصال", 2)
    # نفس مجال paper_trading.py: موجب منتهٍ، فلا رصيد صفري/سالب/NaN يفسد الحالة
    if not math.isfinite(value) or not (0.01 <= value <= 1e12):
        raise ResetError(f"{name} خارج المجال المسموح (0.01..1e12) — أُلغي كل شيء", 2)
    return value


def load_config(env=None):
    env = os.environ if env is None else env
    gist_token = (env.get("GIST_TOKEN") or "").strip()
    gist_id = (env.get("GIST_ID") or "").strip()
    paper_gist_id = (env.get("PAPER_GIST_ID") or "").strip()
    paper_token = (env.get("PAPER_GIST_TOKEN") or "").strip() or gist_token
    missing = [n for n, v in (("GIST_TOKEN", gist_token), ("GIST_ID", gist_id),
                              ("PAPER_GIST_ID", paper_gist_id)) if not v]
    if missing:
        # أسماء فقط، لا قيم. PAPER_GIST_ID إلزامي: لا معرّف مكتوب بالكود قد
        # يصفّر Gist قديمًا/خاطئًا بصمت إذا غاب السر.
        raise ResetError(f"متغيرات إلزامية مفقودة: {' '.join(missing)}", 2)
    for name, gid in (("GIST_ID", gist_id), ("PAPER_GIST_ID", paper_gist_id)):
        if not _GIST_ID_RE.match(gid):
            raise ResetError(f"{name} بصيغة معرّف غير صالحة — أُلغي كل شيء", 2)
    if gist_id == paper_gist_id:
        raise ResetError("PAPER_GIST_ID يساوي GIST_ID — توقّف احترازيًا قبل أي كتابة", 2)
    return Config(gist_token, gist_id, paper_token, paper_gist_id,
                  _capital(env, "PAPER_CAPITAL"), _capital(env, "PAPER_SUB_CAPITAL"))


def _backup_requested(env, flag):
    if flag:
        return True
    raw = (env.get("FULL_RESET_BACKUP") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("", "1", "true", "yes", "on"):
        return True  # الافتراضي نسخة احتياطية: الحذف نهائي ولا رجعة فيه
    raise ResetError("FULL_RESET_BACKUP قيمة منطقية غامضة — أُلغي كل شيء", 2)


# ---------------- طبقة HTTP مع إعادة محاولة للعابر فقط ----------------

class GistClient:
    """كل العمليات هنا قابلة لإعادة التنفيذ (GET/PATCH تصفير/DELETE)، لذا
    إعادة المحاولة عند 429/5xx/انقطاع آمنة ولا تضاعف أثرًا."""

    def __init__(self, http=None, retry_delay=2.0):
        self.http = http or requests
        self.retry_delay = retry_delay

    @staticmethod
    def _headers(token):
        return {"Authorization": f"token {token}",
                "Accept": "application/vnd.github+json"}

    def _call(self, method, url, token, payload=None):
        last = None
        for attempt in range(1, 4):
            try:
                fn = getattr(self.http, method)
                kwargs = {"headers": self._headers(token), "timeout": 30}
                if payload is not None:
                    kwargs["json"] = payload
                resp = fn(url, **kwargs)
            except Exception as e:  # انقطاع شبكي عابر
                last = ResetError(f"فشل اتصال أثناء {method.upper()}: {_safe_error(e)}")
                resp = None
            if resp is not None and resp.status_code not in (429, 500, 502, 503, 504):
                return resp
            if resp is not None:
                last = ResetError(
                    f"HTTP {resp.status_code} أثناء {method.upper()}: "
                    f"{_redact_secrets(getattr(resp, 'text', ''))[:300]}")
            if attempt < 3 and self.retry_delay:
                time.sleep(self.retry_delay * attempt)
        raise last

    def get_gist(self, gist_id, token, allow_missing=False):
        resp = self._call("get", f"{_API}/{gist_id}", token)
        if resp.status_code == 404 and allow_missing:
            return None
        if resp.status_code != 200:
            raise ResetError(f"تعذّرت قراءة Gist ({gist_id}): HTTP {resp.status_code} - "
                             f"{_redact_secrets(resp.text)[:300]}")
        try:
            data = resp.json()
        except Exception as e:
            raise ResetError(f"رد Gist ({gist_id}) ليس JSON صالحًا: {_safe_error(e)}")
        files = data.get("files") if isinstance(data, dict) else None
        if not isinstance(files, dict):
            raise ResetError(f"رد Gist ({gist_id}) بلا قاموس ملفات صالح")
        return files

    def patch_gist(self, gist_id, token, files_payload):
        resp = self._call("patch", f"{_API}/{gist_id}", token, {"files": files_payload})
        if resp.status_code != 200:
            raise ResetError(f"فشل تصفير Gist ({gist_id}): HTTP {resp.status_code} - "
                             f"{_redact_secrets(resp.text)[:300]}")

    def delete_gist(self, gist_id, token):
        resp = self._call("delete", f"{_API}/{gist_id}", token)
        if resp.status_code in (204, 404):  # 404 = محذوف في محاولة سابقة
            return
        raise ResetError(f"تعذّر حذف Gist الأرشيف {gist_id}: HTTP {resp.status_code} - "
                         f"{_redact_secrets(resp.text)[:300]}")

    def create_backup_gist(self, token, files):
        resp = self._call("post", _API, token, {
            "description": "Scanner full-reset backup (private, opt-in)",
            "public": False,
            "files": {name: {"content": content} for name, content in files.items()},
        })
        if resp.status_code not in (200, 201):
            raise ResetError(f"فشل إنشاء النسخة الاحتياطية: HTTP {resp.status_code} - "
                             f"{_redact_secrets(resp.text)[:300]}")
        try:
            backup_id = resp.json().get("id")
        except Exception:
            backup_id = None
        if not backup_id:
            raise ResetError("أُنشئت نسخة احتياطية بلا معرّف في الرد — أُلغي التدمير احترازيًا")
        return backup_id

    def read_file_text(self, entry, name, token):
        """قراءة كاملة كقلب البوت: المقتطع يُجلب من raw_url، والناقص خطأ صريح."""
        if not isinstance(entry, dict):
            raise ResetError(f"{name}: بيانات الملف غير صالحة — لن يُكتب فوقه")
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
        if not raw_url or not str(raw_url).startswith("https://"):
            raise ResetError(f"{name}: المحتوى مقتطع/غير صالح ولا يوجد raw_url آمن")
        resp = self._call("get", raw_url, token)
        if resp.status_code != 200:
            raise ResetError(f"{name}: فشلت القراءة الكاملة من raw_url: HTTP {resp.status_code}")
        resp.encoding = "utf-8"
        text = resp.text
        if size and len(text.encode("utf-8")) < size:
            raise ResetError(f"{name}: المحتوى المجلوب من raw_url أقصر من الحجم المعلن")
        return text


# ---------------- التحقق من صيغ الحالة ----------------

def _parse_json(text, name):
    if not text.strip():
        raise ResetError(f"{name}: الملف موجود لكنه فارغ — رُفض اعتباره حالة فارغة")
    try:
        return json.loads(text)
    except Exception as e:
        raise ResetError(f"{name}: محتوى JSON تالف — لن يُكتب فوقه ({_safe_error(e)})")


def _check_kind(data, kind, name):
    if kind == "dict" and not isinstance(data, dict):
        raise ResetError(f"{name}: المحتوى ليس قاموسًا — لن يُكتب فوقه")
    if kind == "list" and (not isinstance(data, list)
                           or any(not isinstance(x, dict) for x in data)):
        raise ResetError(f"{name}: المحتوى ليس قائمة سجلات صالحة — لن يُكتب فوقه")
    if kind == "chain":
        # سلسلة نصية واحدة كانت ستُفكك أحرفًا وتُحذف كمعرّفات! نرفض أي صيغة
        # غير قائمة معرّفات نصية صالحة، قبل أي حذف.
        if not isinstance(data, list) or any(
                not isinstance(x, str) or not _GIST_ID_RE.match(x) for x in data):
            raise ResetError(f"{name}: سلسلة الأرشيف ليست قائمة معرّفات صالحة — أُلغي كل شيء")
    if kind == "balance":
        if not isinstance(data, dict) or not data:
            raise ResetError(f"{name}: الرصيد ليس قاموسًا غير فارغ — لن يُكتب فوقه")
        for field in ("initial_capital", "available", "realized_pnl_usd"):
            v = data.get(field)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                raise ResetError(f"{name}: حقل {field} مفقود/غير رقمي — لن يُكتب فوقه")
    if kind == "sub":
        if not isinstance(data, dict):
            raise ResetError(f"{name}: حالة المحافظ الفرعية ليست قاموسًا — لن يُكتب فوقها")
        for t, entry in data.items():
            if t not in SIGNAL_TYPES or not isinstance(entry, dict) \
                    or not isinstance(entry.get("positions", []), list):
                raise ResetError(f"{name}: مدخل محفظة فرعية غير متوقع ({t}) — لن يُكتب فوقه")
            if "balance" in entry:
                _check_kind(entry["balance"], "balance", f"{name}[{t}]")
    return data


SCANNER_SPEC = {
    GIST_FILENAME: "dict", POSITIONS_GIST_FILE: "list", CLOSED_GIST_FILE: "list",
    STATS_GIST_FILE: "dict", ARCHIVE_CHAIN_FILE: "chain", ARCHIVE_INDEX_FILE: "dict",
}
PAPER_SPEC = {
    PAPER_BALANCE_FILE: "balance", PAPER_POSITIONS_FILE: "list",
    PAPER_CLOSED_FILE: "list", PAPER_SUB_STATE_FILE: "sub",
    PAPER_ARCHIVE_CHAIN_FILE: "chain", PAPER_ARCHIVE_INDEX_FILE: "dict",
}


class Plan:
    """خطة جهة واحدة بعد فحصها كاملة: نصوص الملفات وبصمتها وأرشيفها."""

    def __init__(self, label, gist_id, token, spec, archive_prefix, index_file):
        self.label = label
        self.gist_id = gist_id
        self.token = token
        self.spec = spec
        self.archive_prefix = archive_prefix
        self.index_file = index_file
        self.texts = {}            # ملفات معروفة + أرشيف داخل الرئيسي: نص كامل
        self.parsed = {}
        self.archive_files = []    # داخل الـGist الرئيسي
        self.archive_gist_ids = []  # منفصلة، بعد استبعاد المحمي وتكرارها
        self.archive_gists = {}    # id -> {filename: text} بعد التحقق منها
        self.unknown_files = []    # لا تُلمس أبدًا
        self.missing_files = []
        self.fingerprint = ""

    def _fingerprint(self, gist_files):
        h = hashlib.sha256()
        for name in sorted(self.texts):
            h.update(name.encode()); h.update(b"\0")
            h.update(self.texts[name].encode("utf-8")); h.update(b"\0")
        for name in self.unknown_files:  # بصمة وجود/حجم فقط، بلا قراءة محتوى غريب
            entry = gist_files.get(name) or {}
            h.update(f"unknown:{name}:{entry.get('size')}".encode()); h.update(b"\0")
        for gid in sorted(self.archive_gists):
            for name in sorted(self.archive_gists[gid]):
                h.update(f"{gid}/{name}".encode()); h.update(b"\0")
                h.update(self.archive_gists[gid][name].encode("utf-8")); h.update(b"\0")
        return h.hexdigest()


def build_plan(client, label, gist_id, token, spec, archive_prefix, index_file, protected):
    plan = Plan(label, gist_id, token, spec, archive_prefix, index_file)
    gist_files = client.get_gist(gist_id, token)
    known_present = [n for n in spec if n in gist_files]
    plan.archive_files = sorted(n for n in gist_files if n.startswith(archive_prefix))
    if not known_present and not plan.archive_files:
        raise ResetError(
            f"[{label}] لا ملف حالة معروفًا في هذا الـGist — يبدو معرّفًا خاطئًا، أُلغي كل شيء")
    plan.missing_files = [n for n in spec if n not in gist_files]
    plan.unknown_files = sorted(
        n for n in gist_files if n not in spec and not n.startswith(archive_prefix))
    for name, kind in spec.items():
        if name in gist_files:
            text = client.read_file_text(gist_files[name], name, token)
            plan.texts[name] = text
            plan.parsed[name] = _check_kind(_parse_json(text, name), kind, name)
    for name in plan.archive_files:
        text = client.read_file_text(gist_files[name], name, token)
        _check_kind(_parse_json(text, name), "list", name)
        plan.texts[name] = text
    chain_file = [n for n, k in spec.items() if k == "chain"][0]
    seen = []
    for gid in plan.parsed.get(chain_file, []):
        if gid not in protected and gid not in seen:
            seen.append(gid)
    plan.archive_gist_ids = seen
    # التحقق من كل Gist أرشيف منفصل قبل حذف أي شيء: سلسلة فاسدة/مخترقة لا
    # يجوز أن تحذف Gist غريبًا. المقبول فقط: ملفات أرشيف هذه الجهة وفهرسها.
    for gid in plan.archive_gist_ids:
        files = client.get_gist(gid, token, allow_missing=True)
        if files is None:
            plan.archive_gists[gid] = {}  # محذوف سلفًا: إعادة تنفيذ آمنة
            continue
        texts = {}
        for name, entry in files.items():
            if not (name.startswith(archive_prefix) or name == index_file):
                raise ResetError(
                    f"[{label}] Gist الأرشيف {gid} يحوي ملفًا غير متوقع ({name}) — "
                    "رُفض حذفه وأُلغي كل شيء قبل أي تدمير")
            text = client.read_file_text(entry, name, token)
            kind = "dict" if name == index_file else "list"
            _check_kind(_parse_json(text, name), kind, name)
            texts[name] = text
        plan.archive_gists[gid] = texts
    plan.fingerprint = plan._fingerprint(gist_files)
    return plan


def _counts(plan, positions_file, closed_file):
    return (len(plan.parsed.get(positions_file, [])),
            len(plan.parsed.get(closed_file, [])))


def print_summary(scanner, paper):
    s_open, s_closed = _counts(scanner, POSITIONS_GIST_FILE, CLOSED_GIST_FILE)
    p_open, p_closed = _counts(paper, PAPER_POSITIONS_FILE, PAPER_CLOSED_FILE)
    sub_open = sum(len((paper.parsed.get(PAPER_SUB_STATE_FILE, {}).get(t) or {})
                       .get("positions") or []) for t in SIGNAL_TYPES)
    for plan, extra in (
            (scanner, f"{s_open} صفقة مفتوحة، {s_closed} بالسجل النشط"),
            (paper, f"{p_open} صفقة مفتوحة بالرئيسية، {sub_open} بالفرعية، "
                    f"{p_closed} بالسجل النشط")):
        print(f"📊 [{plan.label}] {extra}، {len(plan.archive_files)} ملف أرشيف "
              f"داخل الرئيسي، {len(plan.archive_gist_ids)} Gist أرشيف منفصل.")
        print(f"🔎 [{plan.label}] بصمة الحالة قبل التدمير SHA-256: {plan.fingerprint}")
        if plan.missing_files:
            print(f"ℹ️ [{plan.label}] ملفات حالة غائبة ستُنشأ فارغة: "
                  f"{' '.join(plan.missing_files)}")
        if plan.unknown_files:
            print(f"⚠️ [{plan.label}] ملفات غير معروفة لن تُلمس وستبقى: "
                  f"{' '.join(plan.unknown_files)}")


def _new_balance(capital):
    # نفس صيغة paper_trading._new_balance حرفيًا
    return {
        "initial_capital": capital,
        "available": capital,
        "realized_pnl_usd": 0.0,
        "wins": 0,
        "losses": 0,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _reset_payload(plan, fresh):
    payload = {name: {"content": json.dumps(value, ensure_ascii=False)}
               for name, value in fresh.items()}
    for name in plan.archive_files:
        payload[name] = None  # حذف ملفات الأرشيف داخل الرئيسي
    return payload


def _scanner_fresh():
    # نفس صيغة scanner.save_all_state لذاكرة التنبيهات الفارغة
    return {
        GIST_FILENAME: {"alerted": [], "btc_dominance_prev": None},
        POSITIONS_GIST_FILE: [],
        CLOSED_GIST_FILE: [],
        STATS_GIST_FILE: {},
        ARCHIVE_CHAIN_FILE: [],
        ARCHIVE_INDEX_FILE: {},
    }


def _paper_fresh(config):
    return {
        PAPER_BALANCE_FILE: _new_balance(config.paper_capital),
        PAPER_POSITIONS_FILE: [],
        PAPER_CLOSED_FILE: [],
        PAPER_SUB_STATE_FILE: {t: {"balance": _new_balance(config.sub_capital),
                                   "positions": []} for t in SIGNAL_TYPES},
        PAPER_ARCHIVE_CHAIN_FILE: [],
        PAPER_ARCHIVE_INDEX_FILE: {},
    }


def _make_backup(client, config, scanner, paper):
    files = {}
    manifest = {"created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "paper_capital": config.paper_capital,
                "paper_sub_capital": config.sub_capital, "sides": {}}
    for prefix, plan in (("scanner", scanner), ("paper", paper)):
        manifest["sides"][prefix] = {
            "fingerprint_sha256": plan.fingerprint,
            "archive_gist_ids": plan.archive_gist_ids,
            "unknown_files_not_backed_up": plan.unknown_files,
            "files": sorted(plan.texts),
        }
        for name, text in plan.texts.items():
            files[f"{prefix}__{name}"] = text
        for gid, texts in plan.archive_gists.items():
            for name, text in texts.items():
                files[f"{prefix}-archive-{gid}__{name}"] = text
    files["reset_backup_manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2)
    backup_id = client.create_backup_gist(config.gist_token, files)
    print(f"💾 أُنشئت نسخة احتياطية خاصة قبل التدمير، معرّفها: {backup_id}")
    return backup_id


def _verify_reset(client, config):
    """إعادة قراءة بعد الكتابة: النجاح لا يُعلن إلا بحالة مصفّرة فعلًا."""
    checks = (
        ("السكانر", config.gist_id, config.gist_token, SCANNER_SPEC,
         ARCHIVE_PREFIX, _scanner_fresh()),
        ("المحفظة الوهمية", config.paper_gist_id, config.paper_token, PAPER_SPEC,
         PAPER_ARCHIVE_PREFIX, _paper_fresh(config)),
    )
    for label, gid, token, spec, prefix, fresh in checks:
        files = client.get_gist(gid, token)
        leftovers = [n for n in files if n.startswith(prefix)]
        if leftovers:
            raise ResetError(f"[{label}] التحقق بعد التصفير: بقيت ملفات أرشيف {leftovers}")
        for name, expected in fresh.items():
            if name not in files:
                raise ResetError(f"[{label}] التحقق بعد التصفير: {name} غائب")
            data = _parse_json(client.read_file_text(files[name], name, token), name)
            if isinstance(expected, dict) and "initial_capital" in expected:
                ok = (data.get("initial_capital") == expected["initial_capital"]
                      and data.get("available") == expected["available"]
                      and data.get("realized_pnl_usd") == 0.0
                      and data.get("wins") == 0 and data.get("losses") == 0)
            elif name == PAPER_SUB_STATE_FILE:
                ok = all((data.get(t) or {}).get("positions") == []
                         and ((data.get(t) or {}).get("balance") or {})
                         .get("available") == config.sub_capital for t in SIGNAL_TYPES)
            else:
                ok = data == expected
            if not ok:
                raise ResetError(
                    f"[{label}] التحقق بعد التصفير: {name} ليس بالحالة المصفّرة المتوقعة "
                    "(كتابة متداخلة محتملة) — أعد التشغيل بالتأكيد نفسه")


def run(execute=False, backup=False, env=None, client=None):
    env = os.environ if env is None else env
    client = client or GistClient()
    if execute and (env.get("FULL_RESET_CONFIRM") or "") != CONFIRM_WORD:
        # قبل أي اتصال: تأكيد خاطئ/غائب لا يقرأ ولا يكتب شيئًا
        raise ResetError(
            f"التأكيد المكتوب غير صحيح: يلزم FULL_RESET_CONFIRM={CONFIRM_WORD} بالضبط "
            "مع --execute. لم يُلمس أي شيء.", 2)
    config = load_config(env)
    backup = _backup_requested(env, backup)
    protected = {config.gist_id, config.paper_gist_id}

    # فحص مسبق كامل للجهتين قبل أول حذف/كتابة: عطل جهة لا يترك الأخرى مصفّرة
    scanner = build_plan(client, "السكانر", config.gist_id, config.gist_token,
                         SCANNER_SPEC, ARCHIVE_PREFIX, ARCHIVE_INDEX_FILE, protected)
    paper = build_plan(client, "المحفظة الوهمية", config.paper_gist_id, config.paper_token,
                       PAPER_SPEC, PAPER_ARCHIVE_PREFIX, PAPER_ARCHIVE_INDEX_FILE, protected)
    shared = set(scanner.archive_gist_ids) & set(paper.archive_gist_ids)
    if shared:
        raise ResetError(f"Gists أرشيف مشتركة بين السلسلتين {sorted(shared)} — أُلغي كل شيء")
    print_summary(scanner, paper)

    if not execute:
        print("🧪 وضع تجريبي (الافتراضي): لم يُحذف ولم يُكتب أي شيء. للتنفيذ يلزم "
              f"--execute مع FULL_RESET_CONFIRM={CONFIRM_WORD} بالضبط.")
        return 0

    # كشف كتابة متداخلة: إعادة بناء البصمتين الآن؛ أي تغيّر منذ الفحص يوقفنا.
    # (لا CAS في Gist API، لذا الحاجز الأساسي مجموعة تزامن ملف التشغيل.)
    for plan, spec, prefix, index in (
            (scanner, SCANNER_SPEC, ARCHIVE_PREFIX, ARCHIVE_INDEX_FILE),
            (paper, PAPER_SPEC, PAPER_ARCHIVE_PREFIX, PAPER_ARCHIVE_INDEX_FILE)):
        now = build_plan(client, plan.label, plan.gist_id, plan.token,
                         spec, prefix, index, protected)
        if now.fingerprint != plan.fingerprint:
            raise ResetError(
                f"[{plan.label}] تغيّرت الحالة منذ الفحص (كتابة متداخلة من البوت؟) — "
                "أُلغي التدمير قبل أي كتابة، أعد التشغيل")

    if backup:
        _make_backup(client, config, scanner, paper)  # فشلها يوقف قبل التدمير

    # حذف الأرشيف المنفصل أولًا والسلسلة سليمة: فشل هنا يُعاد تشغيله فيجد
    # الباقي، والمحذوف سلفًا يرجع 404 فيُعدّ نجاحًا. الرئيسيان لم يُلمسا بعد.
    for plan in (scanner, paper):
        for gid in plan.archive_gist_ids:
            client.delete_gist(gid, plan.token)
            print(f"🗑️ [{plan.label}] حُذف Gist الأرشيف المنفصل: {gid}")

    try:
        client.patch_gist(config.gist_id, config.gist_token,
                          _reset_payload(scanner, _scanner_fresh()))
        print("✅ [السكانر] صُفّر الـGist الرئيسي بالكامل.")
        client.patch_gist(config.paper_gist_id, config.paper_token,
                          _reset_payload(paper, _paper_fresh(config)))
        print(f"✅ [المحفظة الوهمية] صُفّرت: الرئيسية {config.paper_capital:g}$ و"
              f"{len(SIGNAL_TYPES)} فرعية × {config.sub_capital:g}$.")
    except ResetError as e:
        raise ResetError(
            f"{e} — إعادة الضبط جزئية، أعد التشغيل بالتأكيد نفسه لإكمالها "
            "(قابلة لإعادة التنفيذ دون تضاعف)") from e

    _verify_reset(client, config)
    print("✅ تم وتُحقق منه: السكانر والمحفظة الوهمية بلا صفقات ولا سجل ولا أرشيف.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="تصفير شامل لحالة Scanner والمحفظة الوهمية (تجريبي افتراضيًا)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--execute", action="store_true",
                       help=f"تنفيذ فعلي؛ يلزم معه FULL_RESET_CONFIRM={CONFIRM_WORD}")
    group.add_argument("--dry-run", action="store_true",
                       help="قراءة وملخص وبصمة فقط (الافتراضي)")
    backup_group = parser.add_mutually_exclusive_group()
    backup_group.add_argument("--backup", action="store_true",
                              help="نسخة احتياطية خاصة قبل التدمير (الافتراضي)")
    backup_group.add_argument("--no-backup", action="store_true",
                              help="إلغاء النسخة الاحتياطية صراحة: خسارة التاريخ بلا رجعة")
    args = parser.parse_args(argv)
    env = dict(os.environ)
    if args.no_backup:
        env["FULL_RESET_BACKUP"] = "0"
    try:
        return run(execute=args.execute, backup=args.backup, env=env)
    except ResetError as e:
        print(f"❌ {_redact_secrets(e)}")
        return e.exit_code
    except Exception as e:  # لا traceback خام قد يحمل سرًا أو رابطًا
        print(f"❌ فشل غير متوقع: {_safe_error(e)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
