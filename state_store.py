"""
state_store.py
---------------
طبقة التخزين الدائم لبوت استخراج العلامات.
يستخدمها bot.py (الجلسات، الدفعات، سجلات الملفات، الأرقام غير المعروفة).

التخزين: 4 ملفات JSON على Volume دائم (المسار من متغير البيئة BOT_DATA_DIR،
افتراضياً /data):
    jobs.json        — كل سجلات الملفات (queued/processing/done/failed...)
    batches.json     — الدفعة الحالية غير المُرسَلة لكل مستخدم
    unknown_ids.json — الأرقام غير المعروفة/المشكوك بها، تراكمية داخل الجلسة الحالية
                        لكل مستخدم فقط (تُصفَّر عند إرسالها بآخر دفعة بالجلسة)
    unmarked.json    — الطلاب بلا علامة (رقمهم سليم)، بنفس نمط unknown_ids

⚠️ لا يوجد أي os.makedirs استباقي — لا بـ init() ولا بأي مكان آخر إلا لحظة
الكتابة الفعلية الأولى (داخل _atomic_write_json).

كل الكتابة تتم بطريقة آمنة (atomic: كتابة لملف مؤقت ثم استبدال).
كل الدوال محمية بقفل عام واحد (threading.RLock).
"""

import os
import json
import uuid
import tempfile
import threading
import logging
from datetime import datetime

import config

log = logging.getLogger(__name__)


# ══════════════════════════════════════════════
# إعدادات
# ══════════════════════════════════════════════

DATA_DIR = config.DATA_DIR
JOBS_FILE = os.path.join(DATA_DIR, 'jobs.json')
BATCHES_FILE = os.path.join(DATA_DIR, 'batches.json')
UNKNOWN_FILE = os.path.join(DATA_DIR, 'unknown_ids.json')
UNMARKED_FILE = os.path.join(DATA_DIR, 'unmarked.json')

# ⚠️ يجب أن تطابق هذه القيمة MAX_ATTEMPTS الموجودة بـ bot.py تماماً.
MAX_ATTEMPTS = 5

_lock = threading.RLock()

_jobs = {}      # job_id(str) -> job dict
_batches = {}   # str(user_id) -> {'marks','failed','files','count'}
_unknown = {}   # str(user_id) -> [rows...]
_unmarked = {}  # str(user_id) -> [rows...]


# ══════════════════════════════════════════════
# أدوات مساعدة داخلية
# ══════════════════════════════════════════════

def _now():
    return datetime.now().isoformat(timespec='seconds')


def _atomic_write_json(path, data):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=d, prefix='.tmp_', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.remove(tmp_path)
        except Exception:
            pass
        raise


def _load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        log.error(f"⚠️ فشل قراءة {path}: {e} — سيُستخدم قاموس فارغ.")
        return default


def _save_jobs():
    _atomic_write_json(JOBS_FILE, _jobs)


def _save_batches():
    _atomic_write_json(BATCHES_FILE, _batches)


def _save_unknown():
    _atomic_write_json(UNKNOWN_FILE, _unknown)


def _save_unmarked():
    _atomic_write_json(UNMARKED_FILE, _unmarked)


def _get_batch(user_id):
    key = str(user_id)
    if key not in _batches:
        _batches[key] = {'marks': [], 'failed': [], 'files': [], 'count': 0}
    return _batches[key]


# ══════════════════════════════════════════════
# التهيئة
# ══════════════════════════════════════════════

def init():
    global _jobs, _batches, _unknown, _unmarked
    with _lock:
        _jobs = _load_json(JOBS_FILE, {})
        _batches = _load_json(BATCHES_FILE, {})
        _unknown = _load_json(UNKNOWN_FILE, {})
        _unmarked = _load_json(UNMARKED_FILE, {})

        changed = False
        for job in _jobs.values():
            if job.get('status') == 'processing':
                job['status'] = 'queued'
                changed = True
        if changed:
            try:
                _save_jobs()
            except Exception as e:
                log.error(f"⚠️ فشل حفظ jobs.json عند تصحيح الحالات المعلّقة بالإقلاع: {e}")

        log.info(f"✅ state_store: تم تحميل {len(_jobs)} سجل ملف من {DATA_DIR}")


# ══════════════════════════════════════════════
# تسجيل ملف جديد + كشف التكرار
# ══════════════════════════════════════════════

def register_job(user_id, chat_id, message_id, file_name, file_path, faculty, message_ts=None):
    with _lock:
        job_id = uuid.uuid4().hex
        _jobs[job_id] = {
            'job_id': job_id,
            'user_id': user_id,
            'chat_id': chat_id,
            'message_id': message_id,
            'file_name': file_name,
            'file_path': file_path,
            'faculty': faculty,
            'message_ts': message_ts,
            'status': 'queued',
            'attempts': 0,
            'created_at': _now(),
            'started_at': None,
            'finished_at': None,
            'result_summary': None,
            'crash_reason': None,
        }
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند تسجيل ملف جديد: {e}")
            del _jobs[job_id]
            return None
        return job_id


def check_duplicate(file_name):
    with _lock:
        candidates = [
            j for j in _jobs.values()
            if j['file_name'] == file_name and j['status'] not in ('cancelled', 'file_missing')
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda j: j['created_at'], reverse=True)
        return dict(candidates[0])


# ══════════════════════════════════════════════
# قراءة سجل/سجلات
# ══════════════════════════════════════════════

def get_job(job_id):
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


def get_job_by_filename(file_name, user_id=None):
    with _lock:
        candidates = [j for j in _jobs.values() if j['file_name'] == file_name]
        if user_id is not None:
            candidates = [j for j in candidates if j['user_id'] == user_id]
        if not candidates:
            return None
        candidates.sort(key=lambda j: j['created_at'], reverse=True)
        return dict(candidates[0])


# ══════════════════════════════════════════════
# انتقالات الحالة
# ══════════════════════════════════════════════

def mark_processing(job_id):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job['status'] = 'processing'
        job['started_at'] = _now()
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند mark_processing: {e}")


def mark_crashed(job_id, error_message):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return 'failed_permanent'
        job['attempts'] = job.get('attempts', 0) + 1
        job['crash_reason'] = str(error_message)[:500]
        job['finished_at'] = _now()
        job['status'] = 'failed_permanent' if job['attempts'] >= MAX_ATTEMPTS else 'queued'
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند mark_crashed: {e}")
        return job['status']


def mark_done_success(job_id, records_count):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job['status'] = 'done_success'
        job['finished_at'] = _now()
        job['result_summary'] = f'{records_count} سجل مستخرج'
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند mark_done_success: {e}")


def mark_done_data_issue(job_id, reasons):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job['status'] = 'done_data_issue'
        job['finished_at'] = _now()
        uniq = list(dict.fromkeys(reasons))[:5]
        job['result_summary'] = '؛ '.join(uniq) if uniq else 'مشكلة بيانات غير محددة'
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند mark_done_data_issue: {e}")


def mark_file_missing(job_id, reason):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job['status'] = 'file_missing'
        job['finished_at'] = _now()
        job['crash_reason'] = reason
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند mark_file_missing: {e}")


def cancel_queued_jobs(user_id):
    with _lock:
        count = 0
        for job in _jobs.values():
            if job['user_id'] == user_id and job['status'] == 'queued':
                job['status'] = 'cancelled'
                job['finished_at'] = _now()
                count += 1
        if count:
            try:
                _save_jobs()
            except Exception as e:
                log.error(f"⚠️ فشل حفظ jobs.json عند cancel_queued_jobs: {e}")
        return count


def reset_job_for_reprocess(job_id):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job['status'] = 'queued'
        job['attempts'] = 0
        job['started_at'] = None
        job['finished_at'] = None
        job['crash_reason'] = None
        try:
            _save_jobs()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ jobs.json عند reset_job_for_reprocess: {e}")


# ══════════════════════════════════════════════
# حذف السجلات (يدوي أو تلقائي) — مرتبط بحذف الملفات فعلياً من القرص
# ══════════════════════════════════════════════

def delete_jobs_by_file_path(file_path):
    """يحذف كل سجل بـ jobs.json يشاور على هذا المسار. يرجع عدد السجلات المحذوفة.
    يُستخدم من bot.py بعد حذف الملف فعلياً من القرص (يدوياً عبر /clear_uploads
    أو تلقائياً بالتنظيف اليومي) — حتى لا تبقى سجلات "يتيمة" بلا ملف حقيقي."""
    with _lock:
        to_delete = [jid for jid, j in _jobs.items() if j.get('file_path') == file_path]
        for jid in to_delete:
            del _jobs[jid]
        if to_delete:
            try:
                _save_jobs()
            except Exception as e:
                log.error(f"⚠️ فشل حفظ jobs.json عند delete_jobs_by_file_path: {e}")
        return len(to_delete)


# ══════════════════════════════════════════════
# استعلامات الإقلاع وأوامر إعادة المعالجة
# ══════════════════════════════════════════════

def get_startup_queue():
    with _lock:
        pending = [j for j in _jobs.values() if j['status'] == 'queued']
        pending.sort(key=lambda j: (j.get('attempts', 0), j.get('created_at', '')))
        return [dict(j) for j in pending]


def get_jobs_for_reprocess(user_id):
    with _lock:
        jobs = [
            j for j in _jobs.values()
            if j['user_id'] == user_id and j['status'] in ('done_success', 'done_data_issue')
        ]
        jobs.sort(key=lambda j: j.get('finished_at') or '')
        return [dict(j) for j in jobs]


def get_jobs_for_reprocess_fail(user_id):
    with _lock:
        jobs = [
            j for j in _jobs.values()
            if j['user_id'] == user_id and j['status'] == 'failed_permanent'
        ]
        jobs.sort(key=lambda j: j.get('finished_at') or '')
        return [dict(j) for j in jobs]


def has_pending_jobs(user_id):
    with _lock:
        return any(
            j['user_id'] == user_id and j['status'] in ('queued', 'processing')
            for j in _jobs.values()
        )


# ══════════════════════════════════════════════
# الدفعة الحالية — غير تراكمية بين الدفعات
# ══════════════════════════════════════════════

def append_batch_result(user_id, job_id, file_name, marks_rows, failed_rows):
    with _lock:
        batch = _get_batch(user_id)
        batch['marks'].extend(marks_rows)
        batch['failed'].extend(failed_rows)
        batch['files'].append({'name': file_name, 'had_issue': bool(failed_rows)})
        batch['count'] += 1
        try:
            _save_batches()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ batches.json عند append_batch_result: {e}")


def get_current_batch(user_id):
    with _lock:
        batch = _get_batch(user_id)
        return {
            'marks': list(batch['marks']),
            'failed': list(batch['failed']),
            'files': [dict(f) for f in batch['files']],
            'count': batch['count'],
        }


def clear_current_batch(user_id):
    with _lock:
        _batches[str(user_id)] = {'marks': [], 'failed': [], 'files': [], 'count': 0}
        try:
            _save_batches()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ batches.json عند clear_current_batch: {e}")


# ══════════════════════════════════════════════
# الأرقام المجهولة — تراكمية داخل الجلسة الحالية فقط
# ══════════════════════════════════════════════

def append_unknown_ids(user_id, rows):
    if not rows:
        return
    with _lock:
        key = str(user_id)
        _unknown.setdefault(key, [])
        _unknown[key].extend(rows)
        try:
            _save_unknown()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ unknown_ids.json: {e}")


def get_all_unknown_ids(user_id):
    with _lock:
        return list(_unknown.get(str(user_id), []))


def clear_unknown_ids(user_id):
    """تُستدعى بعد إرسال الأرقام المجهولة بآخر دفعة بالجلسة (عند خلوّ الطابور)،
    حتى لا تبقى تتراكم عبر جلسات لاحقة بعد إرسالها فعلياً."""
    with _lock:
        key = str(user_id)
        if key in _unknown:
            _unknown[key] = []
            try:
                _save_unknown()
            except Exception as e:
                log.error(f"⚠️ فشل حفظ unknown_ids.json عند clear_unknown_ids: {e}")


# ══════════════════════════════════════════════
# ملخص لأمر /status
# ══════════════════════════════════════════════

def get_status_summary(user_id):
    with _lock:
        user_jobs = [j for j in _jobs.values() if j['user_id'] == user_id]
        queued = sum(1 for j in user_jobs if j['status'] == 'queued')
        retrying = sum(1 for j in user_jobs if j['status'] == 'queued' and j.get('attempts', 0) > 0)
        processing_job = next((j for j in user_jobs if j['status'] == 'processing'), None)
        failed_permanent = sum(1 for j in user_jobs if j['status'] == 'failed_permanent')
        data_issue = sum(1 for j in user_jobs if j['status'] == 'done_data_issue')
        batch = _get_batch(user_id)
        return {
            'queued': queued,
            'retrying': retrying,
            'processing_file': processing_job['file_name'] if processing_job else None,
            'current_batch_count': batch['count'],
            'failed_permanent': failed_permanent,
            'data_issue': data_issue,
        }


# ══════════════════════════════════════════════
# الطلاب بلا علامة — تراكمية داخل الجلسة الحالية (نفس نمط الأرقام المجهولة)
# ══════════════════════════════════════════════

def append_unmarked(user_id, rows):
    if not rows:
        return
    with _lock:
        key = str(user_id)
        _unmarked.setdefault(key, [])
        _unmarked[key].extend(rows)
        try:
            _save_unmarked()
        except Exception as e:
            log.error(f"⚠️ فشل حفظ unmarked.json: {e}")


def get_all_unmarked(user_id):
    with _lock:
        return list(_unmarked.get(str(user_id), []))


def clear_unmarked(user_id):
    """تُستدعى بعد إرسال ملف «بلا علامة» بآخر دفعة بالجلسة."""
    with _lock:
        key = str(user_id)
        if key in _unmarked:
            _unmarked[key] = []
            try:
                _save_unmarked()
            except Exception as e:
                log.error(f"⚠️ فشل حفظ unmarked.json عند clear_unmarked: {e}")
