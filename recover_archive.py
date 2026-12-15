#!/usr/bin/env python3
"""
استرجاع الصفقات التي ضاعت من Gist الأرشيف (بسبب إعادة كتابة archive_0008 بصفقات جديدة فقط).

الفكرة: يمرّ على كل تعديلات (revisions) كل Gist أرشيف في السلسلة، ويجمع كل صفقة
ظهرت يومًا في أي ملف أرشيف، ثم يطرح منها ما هو موجود الآن فعليًا (في أي Gist
أرشيف، أو في السجل النشط closed_trades.json، أو ما زال مفتوحًا في
open_positions.json). الباقي = الصفقات الضائعة، وتُكتب ملفات أرشيف جديدة فقط
داخل الـGist الذي ظهرت فيه آخر مرة تاريخيًا، دون لمس أي ملف موجود.

  python recover_archive.py                              # تجربة فقط (الافتراضي): لا كتابة أبدًا
  python recover_archive.py --apply --confirm RECOVER    # كتابة فعلية بعد تأكيد مكتوب صريح

المتغيرات: GIST_TOKEN, GIST_ID  |  اختياري: MAX_REVISIONS (افتراضي 150، حد أقصى 1000)

ضمانات السلامة (أداة كتابة خطيرة فوق حالة البوت):
- الوضع التجريبي هو الافتراضي؛ الكتابة تتطلب --apply مع --confirm RECOVER حرفيًا،
  وأي وسيط غير معروف يوقف التشغيل بدل تجاهله.
- هوية الصفقة هي trade_id الثابت إن وُجد (فلا تُسترجع نسخة قديمة من صفقة موجودة
  تغيّرت حقولها مثل closed_reason أو حقول الإطار الأعلى)، وإلا بصمة المحتوى
  الكاملة بعدد النسخ داخل الـGist الواحد كما في أرشفة scanner.py.
- قراءة صارمة كقراءة scanner.py: المحتوى المقتطع يُجلب كاملًا من raw_url،
  والفارغ أو التالف أو الأقصر من الحجم المعلن أو غير القائمة يوقف كل شيء
  قبل أي كتابة، ولا يُعامل كأنه فارغ.
- إن تجاوز تاريخ أي Gist حد MAX_REVISIONS يُرفض التشغيل صراحة بدل استرجاع
  جزئي صامت؛ ارفع الحد وأعد التشغيل.
- قبل الكتابة تُحسب بصمة (SHA-256) لملفات الأرشيف الحالية وتُعاد قراءة كل
  Gist مستهدف مباشرة قبل كتابته: أي تغيّر منذ الفحص (كتابة متداخلة من البوت
  الدوري مثلًا) يوقف الكتابة بدل الكتابة فوق ملف جديد بنفس الاسم.
- تُكتب مع الصفقات المسترجعة بصمة/بيان استرجاع (recover_manifest_*.json) فيه
  بصمات الملفات قبل الكتابة وبعدها، ثم تُتحقق الكتابة بإعادة القراءة: الملفات
  الجديدة مطابقة للمخطط والملفات القديمة لم تتغير. إعادة التشغيل بعد نجاح
  جزئي لا تكرر شيئًا لأن المسترجع صار موجودًا بالهوية نفسها.
- كل الأخطاء تخرج برمز غير صفري ورسالة منقّاة من الأسرار، بلا تتبع خام.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter

import requests

ARCHIVE_PREFIX = "closed_trades_archive_"
ARCHIVE_CHAIN_FILE = "archive_gists_chain.json"
ARCHIVE_INDEX_FILE = "archive_index.json"
CLOSED_GIST_FILE = "closed_trades.json"
POSITIONS_GIST_FILE = "open_positions.json"
MANIFEST_PREFIX = "recover_manifest_"
CHUNK = 150                      # نفس ARCHIVE_CHUNK_SIZE في scanner.py
MAX_FILES_PER_GIST = 300         # حد GitHub الفعلي لملفات الـGist الواحد
CONFIRM_PHRASE = "RECOVER"
API = "https://api.github.com"

# تُملأ من البيئة وقت التشغيل (لا وقت الاستيراد) كي تبقى قابلة للاختبار بالمحاكاة.
GIST_TOKEN = None
GIST_ID = None


class RecoverError(Exception):
    """خطأ متوقع يوقف الاسترجاع برسالة صريحة ورمز خروج غير صفري."""


# ---------------- تنقية الأسرار (نفس منطق scanner.py) ----------------

def _redact_secrets(value):
    """يحجب قيم الأسرار المعروفة وأنماطها الشائعة من أي نص قبل طباعته."""
    text = "" if value is None else str(value)
    secret_values = set()
    if GIST_TOKEN and len(str(GIST_TOKEN)) >= 8:
        secret_values.add(str(GIST_TOKEN))
    for name, secret in os.environ.items():
        if secret and len(secret) >= 8 and re.search(
                r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|PRIVATE[_-]?KEY)",
                name, re.IGNORECASE):
            secret_values.add(secret)
    for secret in sorted(secret_values, key=len, reverse=True):
        text = text.replace(secret, "[محجوب]")
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})"
                  r"\b", "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    text = re.sub(
        r"(?i)\b((?:access_token|auth_token|api_key|apikey|token|secret|password)=)"
        r"[^&\s'\"]+", r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


def _headers():
    return {"Authorization": f"token {GIST_TOKEN}",
            "Accept": "application/vnd.github+json"}


# ---------------- طبقة HTTP ----------------

def get_json(url, **params):
    """GET مع إعادة محاولة محدودة عند 429/5xx فقط؛ أي فشل آخر يرفع RecoverError."""
    last_err = None
    for attempt in range(3):
        try:
            r = requests.get(url, headers=_headers(),
                             params=params or None, timeout=30)
        except Exception as e:  # شبكة: إعادة محاولة محدودة ثم فشل صريح
            last_err = e
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            last_err = RecoverError(f"HTTP {r.status_code} عند القراءة")
            if attempt < 2:
                wait = 2 * (attempt + 1)
                try:
                    wait = min(30, max(wait, int(r.headers.get("Retry-After", 0))))
                except (TypeError, ValueError):
                    pass
                time.sleep(wait)
            continue
        if r.status_code != 200:
            raise RecoverError(
                f"HTTP {r.status_code} عند قراءة {_redact_secrets(url)}: "
                f"{_redact_secrets(getattr(r, 'text', ''))[:200]}")
        try:
            return r.json()
        except Exception as e:
            raise RecoverError(f"رد غير JSON من GitHub: {_safe_error(e)}") from e
    raise RecoverError(f"فشلت القراءة بعد إعادة المحاولة: {_safe_error(last_err)}")


def get_gist(gid):
    data = get_json(f"{API}/gists/{gid}")
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise RecoverError(f"رد Gist {gid[:8]}… بلا قاموس ملفات صالح")
    return data


def gist_version(gist_data):
    """أحدث نسخة (version) في تاريخ الـGist: بصمة تداخل سريعة قبل الكتابة."""
    history = gist_data.get("history") or []
    if history and isinstance(history[0], dict):
        return history[0].get("version")
    return None


# ---------------- قراءة صارمة (موازية لقراءة scanner.py) ----------------

def read_file_text(entry, name):
    """المحتوى الكامل لملف Gist أو RecoverError؛ لا محتوى جزئيًا أبدًا."""
    if not isinstance(entry, dict):
        raise RecoverError(f"{name}: بيانات الملف غير صالحة")
    content = entry.get("content")
    size = entry.get("size") or 0
    if not isinstance(size, (int, float)) or size < 0:
        size = 0
    if not entry.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not entry.get("truncated") and content is None and size == 0:
        return ""
    raw_url = entry.get("raw_url")
    if not raw_url:
        raise RecoverError(f"{name}: المحتوى مقتطع/ناقص ولا يوجد raw_url — توقف")
    try:
        r = requests.get(raw_url, headers=_headers(), timeout=30)
        r.raise_for_status()
        r.encoding = "utf-8"
        text = r.text
    except Exception as e:
        raise RecoverError(
            f"{name}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise RecoverError(f"{name}: المحتوى المجلوب أقصر من الحجم المعلن — توقف")
    return text


def read_json(entry, name):
    text = read_file_text(entry, name)
    if not text.strip():
        raise RecoverError(f"{name}: الملف موجود لكنه فارغ — لن يُعامل كغير موجود")
    try:
        return json.loads(text)
    except Exception as e:
        raise RecoverError(f"{name}: محتوى JSON تالف: {_safe_error(e)}") from e


def read_trade_list(entry, name):
    data = read_json(entry, name)
    if not isinstance(data, list):
        raise RecoverError(f"{name}: المحتوى ليس قائمة صفقات — توقف")
    if any(not isinstance(t, dict) for t in data):
        raise RecoverError(f"{name}: عناصر القائمة ليست صفقات صالحة — توقف")
    return data


def archive_names(files):
    return sorted(n for n in files if n.startswith(ARCHIVE_PREFIX))


def parse_archive_index(name):
    """رقم ملف الأرشيف أو RecoverError؛ اسم شاذ يوقف بدل تخمين ترقيم يصطدم."""
    suffix = name[len(ARCHIVE_PREFIX):]
    if not suffix.endswith(".json") or not suffix[:-5].isdigit():
        raise RecoverError(f"اسم ملف أرشيف غير صالح: {name} — توقف قبل أي كتابة")
    return int(suffix[:-5])


def read_archive_snapshot(files):
    """كل صفقات ملفات الأرشيف في لقطة واحدة، بقراءة صارمة لكل ملف."""
    trades = []
    for name in archive_names(files):
        parse_archive_index(name)
        trades.extend(read_trade_list(files[name], name))
    return trades


def files_fingerprint(files):
    """بصمة محتوى ملفات الأرشيف الحالية: {الاسم: sha256} وبصمة إجمالية."""
    per_file = {}
    for name in archive_names(files):
        text = read_file_text(files[name], name)
        per_file[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    joined = "\n".join(f"{n}:{h}" for n, h in sorted(per_file.items()))
    return per_file, hashlib.sha256(joined.encode("utf-8")).hexdigest()


# ---------------- هوية الصفقة ----------------

def fingerprint(trade):
    return json.dumps(trade, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def trade_key(trade):
    """trade_id الثابت أولًا؛ صفقات قديمة بلا معرف بهوية بصمة المحتوى الكاملة."""
    tid = trade.get("trade_id")
    if isinstance(tid, str) and tid:
        return ("id", tid)
    return ("fp", fingerprint(trade))


# ---------------- جمع التاريخ والحاضر ----------------

def archive_gist_ids(main_files):
    """سلسلة الأرشيف بقراءة صارمة (اقتطاع/تلف/نوع خاطئ = توقف)، بلا تكرار."""
    chain = []
    if ARCHIVE_CHAIN_FILE in main_files:
        chain = read_json(main_files[ARCHIVE_CHAIN_FILE], ARCHIVE_CHAIN_FILE)
        if not isinstance(chain, list) or any(
                not isinstance(g, str) or not g for g in chain):
            raise RecoverError(
                f"{ARCHIVE_CHAIN_FILE}: ليست قائمة معرفات صالحة — توقف")
    seen, deduped = set(), []
    for gid in chain:
        if gid not in seen:
            seen.add(gid)
            deduped.append(gid)
    if any(n.startswith(ARCHIVE_PREFIX) for n in main_files) \
            and GIST_ID not in seen:
        deduped.insert(0, GIST_ID)
    if not deduped:
        raise RecoverError(
            "لا سلسلة أرشيف ولا ملفات أرشيف في الـGist الرئيسي — "
            "تحقق من GIST_ID؛ لن يُعتبر هذا نجاحًا فارغًا")
    return deduped


def list_commits(gid, max_revisions):
    """كل تعديلات الـGist؛ تجاوز الحد يوقف صراحة بدل فحص جزئي صامت."""
    out, page = [], 1
    while True:
        chunk = get_json(f"{API}/gists/{gid}/commits", per_page=100, page=page)
        if not isinstance(chunk, list):
            raise RecoverError(f"رد تعديلات Gist {gid[:8]}… غير صالح")
        out.extend(chunk)
        if len(out) > max_revisions:
            raise RecoverError(
                f"تاريخ Gist {gid[:8]}… يتجاوز MAX_REVISIONS={max_revisions} — "
                "ارفع الحد وأعد التشغيل؛ الاسترجاع الجزئي مرفوض")
        if len(chunk) < 100:
            return out
        page += 1


def scan_history(gid, max_revisions):
    """يجمع ما ظهر يومًا في أرشيف Gist واحد.

    يرجع dict مفتاح الهوية -> {count, trade, last_seen, first_seen} حيث count
    أقصى نسخ متزامنة في لقطة واحدة (لصفقات البصمة؛ و1 دائمًا لصفقات
    trade_id)، وtrade أحدث نسخة محتوى ظهرت، وlast_seen طابع أحدث تعديل.
    """
    commits = list_commits(gid, max_revisions)
    commits = list(reversed(commits))  # الأقدم أولًا
    found = {}
    seq = 0
    for commit in commits:
        version = commit.get("version") if isinstance(commit, dict) else None
        if not version:
            raise RecoverError(f"تعديل بلا version في Gist {gid[:8]}… — توقف")
        committed_at = str(commit.get("committed_at") or "")
        files = get_gist_at(gid, version)
        snapshot_counts = Counter()
        for trade in read_archive_snapshot(files):
            key = trade_key(trade)
            snapshot_counts[key] += 1
            entry = found.get(key)
            if entry is None:
                entry = found[key] = {"count": 0, "trade": trade,
                                      "last_seen": committed_at,
                                      "first_seq": seq}
                seq += 1
            # الأحدث محتوىً يفوز: نسخة أخيرة بحقول مكتملة (closed_reason/
            # حقول إطار أعلى) لا تُستبدل بنسخة أقدم ناقصة.
            if committed_at >= entry["last_seen"]:
                entry["trade"] = trade
                entry["last_seen"] = committed_at
        for key, n in snapshot_counts.items():
            cap = 1 if key[0] == "id" else n
            found[key]["count"] = max(found[key]["count"], cap)
    return found, len(commits)


def get_gist_at(gid, version):
    data = get_json(f"{API}/gists/{gid}/{version}")
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise RecoverError(f"رد تعديل Gist {gid[:8]}… بلا ملفات صالحة")
    return data["files"]


def current_present_counts(main_files, chain, current_files_by_gid):
    """ما هو موجود الآن فعلًا: أرشيف كل السلسلة + السجل النشط + المفتوح.

    صفقة ما زالت في closed_trades.json أو open_positions.json ليست ضائعة
    ولو غابت عن الأرشيف؛ استرجاعها الآن يكررها حين يرحّلها البوت لاحقًا.
    """
    present = Counter()
    present_fps = {}
    def note(trade):
        key = trade_key(trade)
        if key[0] == "id":
            present_fps.setdefault(key, set()).add(fingerprint(trade))
        return key
    for gid in chain:
        for trade in read_archive_snapshot(current_files_by_gid[gid]):
            present[note(trade)] += 1
    for fname in (CLOSED_GIST_FILE, POSITIONS_GIST_FILE):
        if fname in main_files:
            for trade in read_trade_list(main_files[fname], fname):
                key = note(trade)
                # السجل النشط/المفتوح نسخة واحدة بالهوية؛ لا نضخّم العدد
                # فوق نسخ الأرشيف إن وُجدت الصفقة في المكانين معًا.
                present[key] = max(present[key], 1)
    return present, present_fps


def plan_recovery(history_by_gid, present, present_fps=None):
    """يحسب الضائع عالميًا ويوزّعه على Gist آخر ظهور تاريخي.

    لصفقات trade_id: نسخة واحدة عالميًا. لصفقات البصمة القديمة: أقصى عدد
    نسخ داخل Gist واحد (لا مجموع السلسلة) حتى لا تُكرَّر صفقة نُقلت بين
    Gists؛ المقابل الموثق: نسختان متطابقتان تمامًا في Gistين مختلفين
    تُحسبان واحدة، وهو نفس ما تفعله إزالة تكرار scanner.py بالبصمة.
    """
    union = {}  # key -> {count, trade, gid, last_seen, first_seq}
    for gid, found in history_by_gid.items():
        for key, entry in found.items():
            cur = union.get(key)
            if cur is None:
                union[key] = dict(entry, gid=gid)
                continue
            cur["count"] = max(cur["count"], entry["count"])
            cur["first_seq"] = min(cur["first_seq"], entry["first_seq"])
            if entry["last_seen"] >= cur["last_seen"]:
                cur.update(trade=entry["trade"], gid=gid,
                           last_seen=entry["last_seen"])
    missing_by_gid = {}
    changed_but_present = 0
    for key, entry in union.items():
        have = present.get(key, 0)
        if key[0] == "id" and have and fingerprint(entry["trade"]) not in \
                (present_fps or {}).get(key, set()):
            changed_but_present += 1
        missing = entry["count"] - have
        if missing > 0:
            bucket = missing_by_gid.setdefault(entry["gid"], [])
            bucket.extend([entry] * missing)
    for bucket in missing_by_gid.values():
        bucket.sort(key=lambda e: e["first_seq"])
    return missing_by_gid, changed_but_present




# ---------------- الكتابة الآمنة ----------------

def build_write_plan(gid, entries, current_files):
    """ملفات أرشيف جديدة فقط بترقيم بعد الأعلى الحالي، ضمن حد ملفات الـGist."""
    names = archive_names(current_files)
    idx = max((parse_archive_index(n) for n in names), default=0)
    new_files = {}
    trades = [e["trade"] for e in entries]
    for i in range(0, len(trades), CHUNK):
        idx += 1
        name = f"{ARCHIVE_PREFIX}{idx:04d}.json"
        if name in current_files:  # لا كتابة فوق موجود أبدًا
            raise RecoverError(f"{name} موجود أصلًا في Gist {gid[:8]}… — توقف")
        new_files[name] = json.dumps(trades[i:i + CHUNK],
                                     ensure_ascii=False, separators=(",", ":"))
    if len(current_files) + len(new_files) + 1 > MAX_FILES_PER_GIST:
        raise RecoverError(
            f"Gist {gid[:8]}… سيتجاوز حد {MAX_FILES_PER_GIST} ملفًا — "
            "لن تُكتب استعادة جزئية؛ يلزم تدوير أرشيف أولًا")
    return new_files


def patch_gist(gid, files_content):
    """PATCH واحد؛ عند غموض النتيجة تُتحقق الحالة بدل إعادة كتابة عمياء."""
    payload = {"files": {n: {"content": c} for n, c in files_content.items()}}
    try:
        r = requests.patch(f"{API}/gists/{gid}", headers=_headers(),
                           json=payload, timeout=60)
    except Exception as e:
        if _verify_written(gid, files_content, quiet=True):
            print(f"⚠️ غمض رد كتابة Gist {gid[:8]}… لكن التحقق أثبت نجاحها.")
            return
        raise RecoverError(
            f"فشلت كتابة Gist {gid[:8]}… ولم تثبت بالتحقق: "
            f"{_safe_error(e)} — أعد التشغيل، فالاسترجاع قابل لإعادة التنفيذ"
        ) from e
    if r.status_code not in (200, 201):
        if _verify_written(gid, files_content, quiet=True):
            print(f"⚠️ رد كتابة Gist {gid[:8]}… كان HTTP {r.status_code} "
                  "لكن التحقق أثبت نجاحها.")
            return
        raise RecoverError(
            f"HTTP {r.status_code} عند كتابة Gist {gid[:8]}…: "
            f"{_redact_secrets(getattr(r, 'text', ''))[:200]}")


def _verify_written(gid, files_content, quiet=False):
    """الملفات المكتوبة موجودة الآن بمحتوى مطابق حرفيًا للمخطط."""
    try:
        files = get_gist(gid)["files"]
        for name, content in files_content.items():
            if name not in files:
                return False
            if read_file_text(files[name], name) != content:
                return False
        return True
    except Exception:
        if quiet:
            return False
        raise


def apply_to_gist(gid, entries, scanned):
    """يكتب ضائع Gist واحد بعد إعادة فحص التداخل، ثم يتحقق من النتيجة.

    scanned: {version, per_file, overall} من وقت الفحص. أي تغيّر في نسخة
    الـGist أو بصمات ملفات أرشيفه منذ الفحص يعني كاتبًا متداخلًا (البوت
    الدوري) فيُوقف قبل الكتابة؛ إعادة التشغيل تعيد الحساب من الحالة الجديدة.
    """
    fresh = get_gist(gid)
    fresh_files = fresh["files"]
    fresh_per_file, fresh_overall = files_fingerprint(fresh_files)
    if gist_version(fresh) != scanned["version"] or \
            fresh_overall != scanned["overall"]:
        raise RecoverError(
            f"تغيّر Gist {gid[:8]}… منذ الفحص (كتابة متداخلة محتملة من "
            "البوت) — لم يُكتب شيء فيه؛ أعد التشغيل من جديد")
    new_files = build_write_plan(gid, entries, fresh_files)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest_name = f"{MANIFEST_PREFIX}{stamp}.json"
    if manifest_name in fresh_files:
        manifest_name = f"{MANIFEST_PREFIX}{stamp}_{scanned['overall'][:8]}.json"
    manifest = {
        "tool": "recover_archive.py",
        "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "gist": gid[:8] + "…",
        "recovered_trades": len(entries),
        "trade_ids": [e["trade"].get("trade_id") for e in entries
                      if isinstance(e["trade"].get("trade_id"), str)],
        "archive_files_before": scanned["per_file"],
        "archive_fingerprint_before": scanned["overall"],
        "new_files": {n: hashlib.sha256(c.encode("utf-8")).hexdigest()
                      for n, c in sorted(new_files.items())},
    }
    payload = dict(new_files)
    payload[manifest_name] = json.dumps(manifest, ensure_ascii=False, indent=1)
    patch_gist(gid, payload)
    # تحقق بعدي: الجديد مطابق، والقديم لم يمسّه أحد أثناء الكتابة.
    after_files = get_gist(gid)["files"]
    if not _verify_written(gid, payload, quiet=True):
        raise RecoverError(
            f"تحقق ما بعد كتابة Gist {gid[:8]}… فشل — افحص يدويًا قبل "
            "أي إعادة تشغيل")
    after_per_file, _ = files_fingerprint(after_files)
    for name, digest in scanned["per_file"].items():
        if after_per_file.get(name) != digest:
            raise RecoverError(
                f"الملف القديم {name} في Gist {gid[:8]}… تغيّر أثناء "
                "الاسترجاع — افحص يدويًا")
    print(f"✅ Gist {gid[:8]}…: كُتبت {len(entries)} صفقة في "
          f"{sorted(new_files)} + بيان {manifest_name}، وتُحقق منها.")
    return sorted(new_files)


def update_archive_index(chain, written_counts):
    """يحدّث archive_index.json في الرئيسي بعد نجاح الكتابة، كأرشفة البوت.

    فهرس موجود تالف يوقف التحديث صراحة (لا يُستبدل بصمت) لكنه لا يلغي
    استرجاعًا تم وتُحقق منه؛ الرسالة تقول ذلك ورمز الخروج غير صفري.
    """
    main = get_gist(GIST_ID)
    files = main["files"]
    index = {}
    if ARCHIVE_INDEX_FILE in files:
        index = read_json(files[ARCHIVE_INDEX_FILE], ARCHIVE_INDEX_FILE)
        if not isinstance(index, dict):
            raise RecoverError(
                f"{ARCHIVE_INDEX_FILE}: ليس قاموسًا — لم يُحدَّث الفهرس "
                "(الاسترجاع نفسه تم وتُحقق منه)")
    for gid in written_counts:
        target_files = files if gid == GIST_ID else get_gist(gid)["files"]
        index[gid] = {
            "last_updated": dt.datetime.now(dt.timezone.utc).isoformat(),
            "archive_files_count": len(archive_names(target_files)),
        }
    patch_gist(GIST_ID, {ARCHIVE_INDEX_FILE: json.dumps(
        index, ensure_ascii=False)})


# ---------------- التشغيل ----------------

def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="استرجاع صفقات الأرشيف الضائعة (تجربة افتراضيًا)")
    parser.add_argument("--apply", action="store_true",
                        help="كتابة فعلية؛ تتطلب --confirm RECOVER")
    parser.add_argument("--confirm", default="",
                        help=f"تأكيد مكتوب صريح: اكتب {CONFIRM_PHRASE}")
    args = parser.parse_args(argv)
    if args.apply and args.confirm != CONFIRM_PHRASE:
        parser.error(f"--apply يتطلب --confirm {CONFIRM_PHRASE} حرفيًا")
    if args.confirm and not args.apply:
        parser.error("--confirm بلا --apply: أضف --apply أو احذف التأكيد")
    return args


def max_revisions_from_env():
    raw = (os.environ.get("MAX_REVISIONS") or "").strip()
    if not raw:
        return 150
    try:
        value = int(raw)
    except ValueError:
        raise RecoverError(f"MAX_REVISIONS غير رقمي: {raw!r}")
    if not 1 <= value <= 1000:
        raise RecoverError("MAX_REVISIONS يجب أن يكون بين 1 و1000")
    return value


def run(argv=None):
    global GIST_TOKEN, GIST_ID
    args = parse_args(argv)
    GIST_TOKEN = os.environ.get("GIST_TOKEN")
    GIST_ID = os.environ.get("GIST_ID")
    if not GIST_TOKEN or not GIST_ID:
        raise RecoverError("GIST_TOKEN أو GIST_ID غير موجودين — توقف")
    max_revisions = max_revisions_from_env()
    print(f"🔎 وضع: {'كتابة فعلية مؤكدة' if args.apply else 'تجربة فقط (بدون كتابة)'}\n")

    main_data = get_gist(GIST_ID)
    main_files = main_data["files"]
    main_version = gist_version(main_data)
    chain = archive_gist_ids(main_files)

    history_by_gid, current_files_by_gid, scanned = {}, {}, {}
    for gid in chain:
        history, n_commits = scan_history(gid, max_revisions)
        history_by_gid[gid] = history
        current = main_data if gid == GIST_ID else get_gist(gid)
        current_files_by_gid[gid] = current["files"]
        per_file, overall = files_fingerprint(current["files"])
        scanned[gid] = {"version": gist_version(current),
                        "per_file": per_file, "overall": overall}
        print(f"═══ Gist {gid[:8]}… ═══ تعديلات مفحوصة: {n_commits} | "
              f"هويات ظهرت تاريخيًا: {len(history)} | بصمة الأرشيف الحالي: "
              f"{overall[:12]}…")

    present, present_fps = current_present_counts(
        main_files, chain, current_files_by_gid)
    missing_by_gid, changed = plan_recovery(history_by_gid, present, present_fps)
    total_missing = sum(len(v) for v in missing_by_gid.values())
    print(f"\nموجود الآن فعليًا: {sum(present.values())} نسخة | "
          f"ضائعة: {total_missing} | موجودة بهويتها لكن محتواها تغيّر "
          f"(لا تُسترجع): {changed}")
    for gid, entries in missing_by_gid.items():
        print(f"— Gist {gid[:8]}…: {len(entries)} ضائعة")
        for entry in entries[:5]:
            t = entry["trade"]
            print("  •", _redact_secrets(t.get("symbol")),
                  _redact_secrets(t.get("type")),
                  _redact_secrets(t.get("closed_reason")),
                  _redact_secrets(t.get("closed_at") or t.get("opened_at")))
        if len(entries) > 5:
            print(f"  … و{len(entries) - 5} أخرى")

    if not total_missing:
        print("لا صفقات ضائعة. لم يُكتب شيء.")
        return 0
    if not args.apply:
        print("\nلم يُكتب شيء (تجربة). للكتابة: "
              f"--apply --confirm {CONFIRM_PHRASE}")
        return 0

    # فحص تداخل شامل قبل أول كتابة: تغيّر أي Gist مستهدف أو الرئيسي منذ
    # الفحص يوقف الكل، فلا استرجاع نصفي بسبب بوت كتب أثناء فحصنا الطويل.
    for gid in list(missing_by_gid) + ([] if GIST_ID in missing_by_gid
                                       else [GIST_ID]):
        fresh = get_gist(gid)
        if gid == GIST_ID and gist_version(fresh) != main_version:
            raise RecoverError(
                "تغيّر الـGist الرئيسي أثناء الفحص (كتابة متداخلة من "
                "البوت) — لم يُكتب شيء إطلاقًا؛ أعد التشغيل")
        _, overall = files_fingerprint(fresh["files"])
        expected = scanned[gid]["overall"] if gid in scanned else None
        if gid == GIST_ID and gid not in scanned:
            expected = files_fingerprint(main_files)[1]
        if overall != expected:
            raise RecoverError(
                f"تغيّر Gist {gid[:8]}… أثناء الفحص (كتابة متداخلة) — "
                "لم يُكتب شيء إطلاقًا؛ أعد التشغيل")
    written = {}
    for gid, entries in missing_by_gid.items():
        written[gid] = apply_to_gist(gid, entries, scanned[gid])
    update_archive_index(chain, written)
    print(f"\n✅ اكتمل الاسترجاع: {total_missing} صفقة في "
          f"{len(written)} Gist، وحُدّث {ARCHIVE_INDEX_FILE}.")
    return 0


def main(argv=None):
    try:
        return run(argv)
    except RecoverError as e:
        print(f"❌ {_redact_secrets(e)}", file=sys.stderr)
        return 1
    except Exception as e:  # لا تتبع خام قد يحمل أسرارًا؛ رمز فشل صريح
        print(f"❌ خطأ غير متوقع: {_safe_error(e)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
