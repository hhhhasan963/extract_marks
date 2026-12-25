"""
بوت تلغرام لاستخراج علامات الطلاب من ملفات PDF/HTML (كلية الآداب وكلية الهندسة الكهربائية وكلية الهندسة المدنية).

الإعدادات في ملف `.env` بجانب هذا الملف (انظر `.env.example` وشرح كل متغير فيه): BOT_TOKEN (إلزامي)، MAIN_ADMIN_ID،
BOT_DATA_DIR، BOT_USERS، CIVIL_USER_IDS، BOT_LOG_DIR، MARKS_DB_PATH، UNVERIFIED_DB_PATH، BATCH_SIZE، SEND_MARKS_CSV …

المسؤول الرئيسي وحده يدير المستخدمين: /adduser /removeuser /users، ويعيد تحميل تصحيحات الأسماء: /reload_corrections.
"""

import config  # يحمّل .env قبل بقية الوحدات
import os
import logging
import time
import shutil
import threading
import queue
import itertools
from contextlib import closing
from datetime import datetime, timedelta
from html import escape as _esc

import telebot

from adab_processor import load_subs_data, process_pdf_adab, process_html_adab
from elec_processor import process_elec
from civil_processor import process_civil
import marks_db
import migrate_codes
import unverified_db
from result_schema import make_issue
from marks_output import register_result, generate_csv, generate_report, generate_unknown_ids, generate_unmarked, add_conflict_warnings

import state_store as ss
import access
import botlog
import name_fixer

log = logging.getLogger('bot')


# ══════════════════════════════════════════════
# إعدادات البوت
# ══════════════════════════════════════════════

FACULTY_NAMES = {
    'adab': 'كلية الآداب والعلوم الانسانية',
    'elec': 'كلية الهندسة الكهربائية',
    'civil': 'كلية الهندسة المدنية',
    'elom': 'كلية العلوم',
}

BATCH_SIZE = config.env_int('BATCH_SIZE', 10)
MAX_ATTEMPTS = 5              # يطابق state_store.MAX_ATTEMPTS
PROGRESS_EDIT_MIN_GAP = 2.0
UPLOAD_RETENTION_DAYS = config.env_int('UPLOAD_RETENTION_DAYS', 2)               # التنظيف اليومي التلقائي
DEFAULT_CLEAR_UPLOADS_HOURS = config.env_int('CLEAR_UPLOADS_HOURS', 24)         # الافتراضي لأمر /clear_uploads اليدوي
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
CAPTION_SAFE_LIMIT = 1000

# قاعدة بيانات العلامات (مصدر الحقيقة). marks.csv تصدير منها عند الطلب (/export_file)، ولا يُرسَل تلقائياً بعد كل دفعة
# إلا إذا فُعِّل هنا.
DB_PATH = config.env_path('MARKS_DB_PATH', os.path.join(ss.DATA_DIR, 'marks.db'))
# قاعدة منفصلة للطلاب غير الموثوقين (unknown_ids وunmarked) بكل بياناتهم، لإضافتها لاحقاً إلى القاعدة الرئيسية.
UNVERIFIED_DB_PATH = config.env_path('UNVERIFIED_DB_PATH', os.path.join(ss.DATA_DIR, 'unverified.db'))
SEND_MARKS_CSV = config.env_bool('SEND_MARKS_CSV', False)

MEMORY_LIMIT_MB = config.env_int('MEMORY_LIMIT_MB', None)     # سقف ذاكرة داخلي (لينكس فقط)؛ فارغ = بلا سقف
REQUIRE_MOUNT = config.env_bool('BOT_REQUIRE_MOUNT', False)    # للخوادم: حذّر إن لم يكن مسار التخزين Mount حقيقياً


# ══════════════════════════════════════════════
# رسائل البوت
# ══════════════════════════════════════════════

BOT_WELCOME = """مرحباً بك في بوت استخراج العلامات! 📚

استخدم /help لشرح طريقة العمل والملفات التي تصلك وكل الأوامر.

أرسل ملفات PDF أو HTML الآن لبدء المعالجة مباشرة."""

HELP_TEXT = """📖 <b>دليل البوت</b>

<b>كيف يعمل؟</b>
أرسل ملفات النتائج (PDF، أو HTML لكلية الآداب) مباشرة بلا أي أمر. يعالجها البوت على دفعات من {batch_size} ملفات،
وتظهر رسالة مثبّتة بتقدّم الجلسة. تُحفظ علامات كل ملف في قاعدة البيانات (ويظهر رقم الملف [#رقم] في الرسالة الختامية؛ والطلاب غير الموثوقين يُحفظون بكل بياناتهم في قاعدة منفصلة، ورقمهم غ#رقم). بعد كل دفعة يصلك report.txt، ومع آخر دفعة في الجلسة يصلك unknown_ids.csv وunmarked.csv (تجميعيان لكل الجلسة).

<b>الملفات التي تصلك</b>
• <b>قاعدة البيانات</b> — العلامات (نظري، عملي، نهائية، أو الحالة) مع المادة والعام والدورة وتاريخ النتائج. لتصدير ملف كـ CSV: /export_file رقم_الملف.
• <b>report.txt</b> — تقرير الملاحظات: صفوف تالفة، أسماء مشكوك بها، مواد غير معروفة، سنة مختلفة، نقص في عدد الطلاب، وتضارب العلامات بين ملفين.
• <b>unknown_ids.csv</b> (وجدول <b>unknown_ids</b> في قاعدة غير الموثوقين) — طلاب لا يوجد لهم رقم جامعي موثوق (فارغ أو ####)، وأرقام مكررة لم تُدمج، وأرقام أقل من 500.
• <b>unmarked.csv</b> (وجدول <b>unmarked</b> في قاعدة غير الموثوقين) — طلاب رقمهم سليم وبلا علامة (فارغة، أو «ناجح/راسب/غير محدد»). لا يُسجَّلون في قاعدة العلامات.
الملفان الأخيران يُرسَلان فقط إن وُجد فيهما شيء؛ راجعهما مع التقرير قبل الاعتماد على القاعدة.

<b>أسماء الملفات</b>
• آداب: السنة من الاسم (س1…س4) ورمز القسم (فل، ثا، عل، فر، ك، ع) ثم المادة، مثل: س1 ع نحو1.pdf
• كهرباء ومدني: السنة والمادة من ترويسة الملف، والقسم من رمز اسم الملف (co اتصالات، en نظم إلكترونية، d قيادة).
البوت لا يقبل الملف نفسه مرتين في الجلسة الواحدة.

<b>الأوامر</b>
<b>/start</b> — ترحيب وعرض كليتك.
<b>/help</b> — هذا الدليل.
<b>/status</b> — حالتك الحالية: تقدّم الجلسة، الملفات المنتظرة وقيد المعالجة، ما فيه ملاحظات، وما فشل نهائياً.
<b>/file</b> — تفاصيل ملف (الحالة، المحاولات، آخر خطأ). رُدّ به على رسالة الملف أو اكتب: /file اسم_الملف.pdf
<b>/reprocess</b> — إعادة معالجة ملف تمت معالجته. رُدّ به على الملف أو اكتب اسمه؛ وبلا رد ولا اسم يعيد كل ملفاتك المعالجة.
<b>/reprocess_fail</b> — مثله للملفات التي فشلت نهائياً (بعد {max_attempts} محاولات)؛ يصفّر عداد المحاولات.
<b>/stop</b> — يلغي الملفات التي لم تبدأ معالجتها فقط؛ ما قيد المعالجة يُكمل.
<b>/export_file رقم_الملف</b> — يصدّر علامات ملف من القاعدة كـ CSV.
<b>/edit_file رقم_الملف [الحقل=القيمة …]</b> — (للمسؤول) بلا حقول يعرض بيانات الملف في القاعدة، ومعها يعدّلها دون حذف الملف. الحقول: semester=أول|ثاني|تكميلي (أو 1|2|3)، academic_year=2025-2026، results_date=2026-09-17، subject=اسم المادة، year=سنة المادة، term=1|2. مثال: /edit_file 12 semester=تكميلي results_date=2026-10-01
<b>/delete_file رقم_الملف</b> — (للمسؤول) يحذف ملفاً وعلاماته (وطلابه غير الموثوقين المرتبطين به) من القاعدتين، مثلاً قبل إعادة رفعه.
<b>/export_unverified [unknown_ids|unmarked] [رقم_ملف_غ] [pending]</b> — بلا وسائط يعرض أعداد قاعدة غير الموثوقين؛ ومعها يصدّر الفئة CSV (كلها، أو ملفاً محدداً، أو غير المراجَعة فقط).
<b>/delete_unverified رقم_ملف_غ</b> — (للمسؤول) يحذف ملفاً من قاعدة غير الموثوقين.
<b>/clear_uploads [ساعات]</b> — يحذف الملفات المخزّنة الأقدم من العدد (افتراضياً 24 ساعة) مع سجلاتها. ⚠️ عام: يشمل ملفات كل المستخدمين.

<b>إن ظهر خطأ</b>
اقرأ report.txt أولاً. إن فشل ملف نهائياً فاستخدم /file لمعرفة السبب ثم /reprocess_fail بعد التصحيح.""".format(
    batch_size=BATCH_SIZE, max_attempts=MAX_ATTEMPTS)

ADMIN_HELP_TEXT = """🔧 <b>أوامر المسؤول الرئيسي</b>

<b>/users</b> — قائمة المستخدمين المصرّح لهم وكلية كل منهم.
<b>/adduser رقم adab|elec|civil</b> — إضافة مستخدم وربطه بكليته (adab آداب، elec كهرباء، civil مدني). مثال: /adduser 123456789 civil
<b>/removeuser رقم</b> — حذف مستخدم (لا يمكن حذف المسؤول الرئيسي).
<b>/reload_corrections</b> — إعادة تحميل name_corrections.json بلا إعادة تشغيل. تُستعمل بعد إضافة تصحيح لكلمة اسم خاطئة.

<b>ملاحظات</b>
• المستخدمون يُحفظون في users.json ضمن مجلد البيانات؛ ويُبذَر من متغير BOT_USERS (مثل 123:adab,456:elec) عند التشغيل.
• أي خطأ غير متوقع في البوت يصلك هنا مباشرة (بفاصل 30 ثانية على الأقل بين رسالتين)، والتفاصيل في bot.log.
• تصحيح مادة غير معروفة يتم بتعديل subs.json؛ وتصحيح كلمات الأسماء بـname_corrections.json ثم /reload_corrections.
• /clear_uploads يؤثر على ملفات الجميع."""

UNAUTHORIZED_MSG = "⛔ غير مصرح لك باستخدام هذا البوت."
NO_DATA_MSG = "⚠️ لم يُستخرج أي بيانات من ملفات هذه الدفعة."

STATUS_AR = {
    'queued': 'بانتظار المعالجة',
    'processing': 'قيد المعالجة الآن',
    'done_success': 'تمت معالجته بنجاح',
    'done_data_issue': 'تمت معالجته مع ملاحظات موثقة بالتقرير',
    'failed_permanent': f'فشل نهائياً بعد {MAX_ATTEMPTS} محاولات',
    'file_missing': 'فُقد الملف (تجاوز فترة الاحتفاظ أو حُذف) — يحتاج إعادة إرسال',
    'cancelled': 'أُلغي بواسطة /stop',
}


# ══════════════════════════════════════════════
# تحميل subs.json
# ══════════════════════════════════════════════


SUBS_DATA = load_subs_data()


# ══════════════════════════════════════════════
# سقف ذاكرة داخلي (اختياري) + تشخيص التخزين
# ══════════════════════════════════════════════

def apply_memory_limit():
    if MEMORY_LIMIT_MB is None:
        return
    try:
        import resource
        limit_bytes = MEMORY_LIMIT_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
        log.info(f"✅ تم تفعيل سقف ذاكرة داخلي: {MEMORY_LIMIT_MB} MB")
    except Exception as e:
        log.warning(f"⚠️ تعذر تفعيل سقف الذاكرة الداخلي: {e}")


def log_storage_diagnostics():
    path = ss.DATA_DIR
    exists = os.path.isdir(path)
    is_mount = os.path.ismount(path) if exists else False
    log.info(f"📁 مسار التخزين الدائم: {path} | المجلد موجود: {exists} | Mount حقيقي: {is_mount}")
    if REQUIRE_MOUNT and exists and not is_mount:
        log.warning("⚠️ تنبيه: المسار موجود لكنه ليس Mount point حقيقي — تأكد أن الـ Volume "
              "مربوط فعلاً بهذا المسار.")


# ══════════════════════════════════════════════
# إعداد البوت
# ══════════════════════════════════════════════

TOKEN = config.env_str('BOT_TOKEN')

bot = telebot.TeleBot(TOKEN or 'unset', parse_mode='HTML')

job_queue = queue.PriorityQueue()
_priority_seq = itertools.count()  # كاسر تعادل — يحافظ على ترتيب الوصول (FIFO) بين ملفات نفس الأولوية

progress_messages = {}   # user_id -> {'message_id', 'chat_id', 'last_edit', 'last_text'}
progress_lock = threading.Lock()

sessions = {}             # user_id -> {'total': int, 'done': int}
session_lock = threading.Lock()


def is_authorized(user_id):
    return access.is_authorized(user_id)


def _job_priority(file_name):
    """أولوية أعلى (رقم أصغر) لملفات html/htm — تُعالج قبل pdf عند وجود الاثنين
    بالطابور بنفس الوقت. السبب: النظام الخارجي بيحفظ أول علامة ناجحة توصله
    ويرفض أي تحديث لاحق لنفس المادة الناجحة — وملفات html عادة أدق من pdf
    (فيها حلقات البحث)، فلازم توصل النظام الخارجي أول."""
    lower = (file_name or '').lower()
    if lower.endswith('.html') or lower.endswith('.htm'):
        return 0
    return 1


def enqueue_job(job_id, file_name=None):
    job_queue.put((_job_priority(file_name), next(_priority_seq), job_id))


# ══════════════════════════════════════════════
# تخزين الملفات الدائم + التنظيف
# ══════════════════════════════════════════════

def save_uploaded_file(file_info):
    """
    تحميل الملف من تيليغرام وحفظه بشكل دائم: <DATA_DIR>/uploads/<YYYY-MM-DD>/<file_id>_<file_name>
    التخزين الدائم ضروري لعمل /reprocess ولإعادة المحاولة
    الصحيحة عند الانهيار. التنظيف يتم تلقائياً (يومي) أو يدوياً (/clear_uploads).
    """
    file_id = file_info.file_id
    file_name = file_info.file_name or f'temp_{file_id}.pdf'

    date_str = datetime.now().strftime('%Y-%m-%d')
    upload_dir = os.path.join(ss.DATA_DIR, 'uploads', date_str)
    os.makedirs(upload_dir, exist_ok=True)

    file_path = os.path.join(upload_dir, f'{file_id}_{file_name}')
    if os.path.exists(file_path):
        return file_path

    tg_file = bot.get_file(file_id)
    downloaded = bot.download_file(tg_file.file_path)
    with open(file_path, 'wb') as f:
        f.write(downloaded)

    return file_path


def cleanup_old_uploads():
    """تنظيف يومي تلقائي: يحذف مجلدات uploads/<تاريخ> الأقدم من UPLOAD_RETENTION_DAYS،
    ويحذف سجلات jobs.json المرتبطة بها عبر state_store."""
    uploads_root = os.path.join(ss.DATA_DIR, 'uploads')
    if not os.path.isdir(uploads_root):
        return

    cutoff = datetime.now().date() - timedelta(days=UPLOAD_RETENTION_DAYS)
    removed_folders = 0
    removed_jobs = 0

    for name in os.listdir(uploads_root):
        full = os.path.join(uploads_root, name)
        if not os.path.isdir(full):
            continue
        try:
            folder_date = datetime.strptime(name, '%Y-%m-%d').date()
        except ValueError:
            continue
        if folder_date < cutoff:
            try:
                file_paths = [os.path.join(full, fn) for fn in os.listdir(full)]
            except Exception:
                file_paths = []
            try:
                shutil.rmtree(full)
                removed_folders += 1
                for fp in file_paths:
                    removed_jobs += ss.delete_jobs_by_file_path(fp)
            except Exception as e:
                log.warning(f"⚠️ فشل حذف مجلد الرفعات القديم {full}: {e}")

    if removed_folders:
        log.info(f"🧹 تنظيف يومي: حذف {removed_folders} مجلد و {removed_jobs} سجل مرتبط "
              f"(أقدم من {UPLOAD_RETENTION_DAYS} يوم/أيام).")


def cleanup_loop():
    while True:
        try:
            cleanup_old_uploads()
        except Exception as e:
            log.error(f"⚠️ خطأ أثناء التنظيف الدوري: {e}", exc_info=True)
        time.sleep(CLEANUP_INTERVAL_SECONDS)


def clear_uploads_older_than(hours):
    """حذف يدوي عبر /clear_uploads — بدقة الساعات، عام لكل المستخدمين."""
    uploads_root = os.path.join(ss.DATA_DIR, 'uploads')
    deleted_files = 0
    deleted_jobs = 0
    if not os.path.isdir(uploads_root):
        return 0, 0

    cutoff_time = time.time() - hours * 3600

    for date_folder in os.listdir(uploads_root):
        folder_path = os.path.join(uploads_root, date_folder)
        if not os.path.isdir(folder_path):
            continue
        for fname in os.listdir(folder_path):
            fpath = os.path.join(folder_path, fname)
            try:
                if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff_time:
                    os.remove(fpath)
                    deleted_files += 1
                    deleted_jobs += ss.delete_jobs_by_file_path(fpath)
            except Exception as e:
                log.warning(f"⚠️ فشل حذف {fpath}: {e}")
        try:
            if not os.listdir(folder_path):
                os.rmdir(folder_path)
        except Exception:
            pass

    return deleted_files, deleted_jobs


# ══════════════════════════════════════════════
# عداد الجلسة — إجمالي/منجز لكل مستخدم، بالذاكرة (يُعاد بناؤه تلقائياً)
# ══════════════════════════════════════════════

def _start_new_session(user_id):
    with session_lock:
        sessions[user_id] = {'total': 1, 'done': 0}


def _increment_session_total(user_id):
    with session_lock:
        s = sessions.setdefault(user_id, {'total': 0, 'done': 0})
        s['total'] += 1


def _increment_session_done(user_id):
    with session_lock:
        s = sessions.setdefault(user_id, {'total': 0, 'done': 0})
        s['done'] += 1
        return s['done'], s['total']


def _get_session_counts(user_id):
    with session_lock:
        s = sessions.get(user_id, {'total': 0, 'done': 0})
        return s['done'], s['total']


# ══════════════════════════════════════════════
# رسالة التقدم — مثبّتة، رسالة جديدة لكل جلسة
# ══════════════════════════════════════════════

def update_progress(user_id, chat_id, text, new_session=False):
    with progress_lock:
        info = progress_messages.get(user_id)
        now = time.time()

        if new_session or info is None:
            try:
                msg = bot.send_message(chat_id, text)
            except Exception as e:
                log.warning(f"تعذر إرسال رسالة التقدم: {e}")
                return
            try:
                bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
            except Exception as e:
                log.warning(f"تعذر تثبيت رسالة التقدم: {e}")
            progress_messages[user_id] = {
                'message_id': msg.message_id, 'chat_id': chat_id,
                'last_edit': now, 'last_text': text,
            }
            return

        if info['last_text'] == text:
            return
        if now - info['last_edit'] < PROGRESS_EDIT_MIN_GAP:
            return

        try:
            bot.edit_message_text(text, chat_id=info['chat_id'], message_id=info['message_id'])
            info['last_edit'] = now
            info['last_text'] = text
        except Exception as e:
            log.warning(f"تعذر تعديل رسالة التقدم: {e}")


def finish_session_progress(user_id, chat_id):
    """تُستدعى عند خلوّ طابور المستخدم — تحوّل رسالة التقدم لحالة "لا يوجد شيء"
    وتصفّر عداد الجلسة تحضيراً لجلسة تالية."""
    update_progress(user_id, chat_id, "✅ لا يوجد ملفات قيد المعالجة حالياً.")
    with session_lock:
        sessions.pop(user_id, None)


# ══════════════════════════════════════════════
# إرسال دفعة
# ══════════════════════════════════════════════

def _build_batch_summary_text(count, files):
    lines = []
    for f in files:
        marker = " ⚠️" if f.get('had_issue') else ""
        lines.append(f"• {_esc(f['name'])}{marker}")
    names_block = "\n".join(lines)
    if SEND_MARKS_CSV:
        return f"✅ <b>تم إرسال نتائج {count} ملف:</b>\n{names_block}"
    return f"✅ <b>تمت معالجة {count} ملف وحفظ علاماتها في القاعدة:</b>\n{names_block}"


def flush_batch(user_id, chat_id, is_final):
    """is_final=True يعني: هذه آخر دفعة بالجلسة (الطابور فارغ لهذا المستخدم) —
    عندها فقط تُرسل الأرقام المجهولة التراكمية، وتُصفَّر بعد الإرسال."""
    batch = ss.get_current_batch(user_id)
    count = batch.get('count', 0)
    if count == 0:
        return

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    marks_rows = batch.get('marks', [])
    failed_rows = add_conflict_warnings(list(batch.get('failed', [])), marks_rows)    # تنبيه التضارب بين ملفات الدفعة
    files = batch.get('files', [])

    summary_text = _build_batch_summary_text(count, files)
    summary_sent_with_csv = False

    if marks_rows and SEND_MARKS_CSV:
        csv_buf = generate_csv(marks_rows)
        csv_buf.name = f'marks_{timestamp}.csv'
        base_caption = f'📊 علامات دفعة ({len(marks_rows)} سجل من {count} ملف)'
        combined_caption = f"{base_caption}\n\n{summary_text}"

        if len(combined_caption) <= CAPTION_SAFE_LIMIT:
            caption_to_use = combined_caption
            summary_sent_with_csv = True
        else:
            caption_to_use = base_caption

        try:
            bot.send_document(chat_id, csv_buf, caption=caption_to_use)
        except Exception as e:
            log.warning(f"فشل إرسال CSV للمستخدم {user_id}: {e}")
    elif not marks_rows:
        try:
            bot.send_message(chat_id, NO_DATA_MSG)
        except Exception:
            pass

    if failed_rows:
        rep_buf = generate_report(failed_rows)
        if rep_buf:
            rep_buf.name = f'report_{timestamp}.txt'
            try:
                bot.send_document(chat_id, rep_buf, caption=f'⚠️ تقرير الأخطاء ({len(failed_rows)} مشكلة)')
            except Exception as e:
                log.warning(f"فشل إرسال التقرير للمستخدم {user_id}: {e}")

    if is_final:
        unknown_rows = ss.get_all_unknown_ids(user_id)
        if unknown_rows:
            unk_buf = generate_unknown_ids(unknown_rows)
            if unk_buf:
                unk_buf.name = f'unknown_ids_{timestamp}.csv'
                try:
                    bot.send_document(chat_id, unk_buf,
                                       caption=f'🔢 أرقام غير معروفة أو مشكوك بها (إجمالي الجلسة: {len(unknown_rows)} سجل)')
                except Exception as e:
                    log.warning(f"فشل إرسال الأرقام المجهولة للمستخدم {user_id}: {e}")
        ss.clear_unknown_ids(user_id)

        unmarked_all = ss.get_all_unmarked(user_id)
        if unmarked_all:
            um_buf = generate_unmarked(unmarked_all)
            if um_buf:
                um_buf.name = f'unmarked_{timestamp}.csv'
                try:
                    bot.send_document(chat_id, um_buf,
                                       caption=f'🈳 طلاب بلا علامة (إجمالي الجلسة: {len(unmarked_all)} سجل)')
                except Exception as e:
                    log.warning(f"فشل إرسال ملف بلا علامة للمستخدم {user_id}: {e}")
        ss.clear_unmarked(user_id)

    if not summary_sent_with_csv:
        try:
            bot.send_message(chat_id, summary_text)
        except Exception:
            pass

    ss.clear_current_batch(user_id)


# ══════════════════════════════════════════════
# معالجة ملف واحد
# ══════════════════════════════════════════════

def _finalize_job_progress(user_id, chat_id, file_name):
    """يُستدعى بعد أي نتيجة نهائية للملف (نجاح/ملاحظة بيانات/فشل نهائي).
    يحدّث عداد الجلسة، يقرر الإرسال (دفعة كاملة أو نهاية الجلسة)، ويحدّث رسالة التقدم."""
    done, total = _increment_session_done(user_id)
    is_final = not ss.has_pending_jobs(user_id)

    batch = ss.get_current_batch(user_id)
    batch_count = batch.get('count', 0)
    if batch_count > 0 and (batch_count >= BATCH_SIZE or is_final):
        flush_batch(user_id, chat_id, is_final=is_final)

    if is_final:
        finish_session_progress(user_id, chat_id)
    else:
        update_progress(user_id, chat_id, f"✅ تمت معالجة ({done}/{total}): {file_name}")


def _arrival_date(job):
    """تاريخ وصول الملف (رسالة تلغرام التي حملته؛ للرسالة المعاد توجيهها تاريخ الأصل) بتوقيت الخادم، أو None."""
    ts = job.get('message_ts')
    return datetime.fromtimestamp(ts).date() if ts else None


def _store_in_db(result, faculty, file_path, file_name, user_id, failed_subjects, arrival_date=None):
    """يخزّن نتيجة الملف: العلامات الموثوقة في قاعدة العلامات، وغير الموثوقة (unknown_ids وunmarked) في قاعدتها المنفصلة.
    يرجع وسماً للرسالة الختامية مثل «[#12 غ#5]» (رقم الملف في القاعدة الرئيسية وفي قاعدة غير الموثوقين) أو ''،
    وتُضاف المشاكل إلى failed_subjects."""
    def issue(reason):
        return make_issue(file_path, reason, result['subject'], dept=result['dept_csv'], year=result['year'])

    main_id = unv_id = None
    if result['records']:
        try:
            with closing(marks_db.connect(DB_PATH)) as conn:
                info = marks_db.load_result(conn, result, faculty=faculty, path=file_path,
                                            original_name=file_name, uploaded_by=user_id,
                                            arrival_date=arrival_date)
            main_id = info['file_id']
            for note in (info['semester_note'], info['subject_note']):      # تنبيهات تظهر في التقرير
                if note:
                    failed_subjects.append(issue(f'تنبيه: {note}'))
        except marks_db.DuplicateFile as e:
            failed_subjects.append(issue(f'{e}؛ لإعادة تحميله احذفه بـ /delete_file {e.file_id} ثم أعد معالجته'))
            return ''
        except marks_db.DBLoadError as e:
            failed_subjects.append(issue(f'لم تُحفظ العلامات في القاعدة: {e}'))
            return ''
        except Exception as e:
            log.exception(f'استثناء أثناء حفظ {file_name} في القاعدة', extra={'no_alert': True})
            failed_subjects.append(issue(f'خطأ في حفظ القاعدة: {e}'))
            return ''
    try:
        with closing(unverified_db.connect(UNVERIFIED_DB_PATH)) as conn:
            info = unverified_db.load_result(conn, result, faculty=faculty, path=file_path, original_name=file_name,
                                             uploaded_by=user_id, arrival_date=arrival_date, main_file_id=main_id)
        unv_id = info['file_id'] if info else None
        if info and main_id is None and info['semester_note']:               # لا علامات موثوقة: التنبيه من هنا
            failed_subjects.append(issue(f"تنبيه: {info['semester_note']}"))
    except marks_db.DuplicateFile as e:
        failed_subjects.append(issue(f'الطلاب غير الموثوقين لهذا الملف محفوظون سابقاً (رقم الملف غ#{e.file_id})؛ '
                                     f'لإعادة تحميله احذفه بـ /delete_unverified {e.file_id} ثم أعد معالجته'))
    except marks_db.DBLoadError as e:
        failed_subjects.append(issue(f'لم يُحفظ الطلاب غير الموثوقين: {e}'))
    except Exception as e:
        log.exception(f'استثناء أثناء حفظ غير الموثوقين من {file_name}', extra={'no_alert': True})
        failed_subjects.append(issue(f'خطأ في حفظ قاعدة غير الموثوقين: {e}'))
    parts = ([f'#{main_id}'] if main_id else []) + ([f'غ#{unv_id}'] if unv_id else [])
    return f"[{' '.join(parts)}]" if parts else ''


def process_single_job(job_id):
    job = ss.get_job(job_id)
    if not job:
        return
    if job.get('status') == 'cancelled':
        return

    user_id = job['user_id']
    chat_id = job['chat_id']
    file_name = job['file_name']
    file_path = job['file_path']
    faculty = job.get('faculty') or access.faculty_of(user_id, 'adab')

    if not os.path.exists(file_path):
        ss.mark_file_missing(job_id, 'الملف غير موجود على القرص (تجاوز فترة الاحتفاظ أو حُذف)')
        try:
            bot.send_message(chat_id, f"⚠️ فُقد الملف <b>{_esc(file_name)}</b>. الرجاء إعادة إرساله.")
        except Exception:
            pass
        _finalize_job_progress(user_id, chat_id, file_name)
        return

    ss.mark_processing(job_id)
    done, total = _get_session_counts(user_id)
    update_progress(user_id, chat_id, f"🔄 جاري معالجة ({done + 1}/{total}): {file_name}")

    marks_index = {}
    failed_subjects = []
    unknown_rows = []
    unmarked_rows = []
    db_label = ''

    crashed = False
    crash_reason = None

    try:
        fname_lower = file_name.lower()
        if faculty == 'elec':
            result = process_elec(file_path)
        elif faculty == 'civil':
            result = process_civil(file_path)
        elif fname_lower.endswith('.html') or fname_lower.endswith('.htm'):
            result = process_html_adab(file_path)
        else:
            result = process_pdf_adab(file_path, SUBS_DATA)
        register_result(result, marks_index, failed_subjects, unknown_rows, unmarked_rows)
        db_label = _store_in_db(result, faculty, file_path, file_name, user_id, failed_subjects,
                                _arrival_date(job))
    except MemoryError as e:
        crashed = True
        crash_reason = f'نفاد ذاكرة (MemoryError): {e}'
    except Exception as e:
        crashed = True
        crash_reason = str(e)
        log.exception(f'استثناء أثناء معالجة {file_name}', extra={'no_alert': True})
    # لا حذف للملف هنا بأي حال — التخزين دائم، والتنظيف مركزي (يومي أو يدوي).

    if crashed:
        new_status = ss.mark_crashed(job_id, crash_reason)
        log.error(f"❌ انهيار أثناء معالجة {file_name}: {crash_reason} — الحالة: {new_status}")
        if new_status == 'queued':
            enqueue_job(job_id, file_name)  # محاولة لاحقة — الملف لا يزال موجوداً على القرص
            return  # لسا ما انتهت الجلسة لهذا الملف تحديداً
        else:
            try:
                bot.send_message(
                    chat_id,
                    f"🛑 فشلت معالجة <b>{_esc(file_name)}</b> بعد {MAX_ATTEMPTS} محاولات.\n"
                    f"استخدم /reprocess_fail لإعادة المحاولة يدوياً لاحقاً."
                )
            except Exception:
                pass
            _finalize_job_progress(user_id, chat_id, file_name)
            return

    records_count = len(marks_index)
    had_issue = bool(failed_subjects)
    if had_issue and records_count == 0:
        ss.mark_done_data_issue(job_id, [f['reason'] for f in failed_subjects])
    else:
        ss.mark_done_success(job_id, records_count)

    if unknown_rows:
        ss.append_unknown_ids(user_id, unknown_rows)
    if unmarked_rows:
        ss.append_unmarked(user_id, unmarked_rows)

    shown_name = f'{file_name} {db_label}' if db_label else file_name
    ss.append_batch_result(user_id, job_id, shown_name, list(marks_index.values()), failed_subjects)

    _finalize_job_progress(user_id, chat_id, file_name)


def worker_loop():
    while True:
        _priority, _seq, job_id = job_queue.get()
        try:
            process_single_job(job_id)
        except Exception as e:
            log.error(f"[worker] خطأ غير متوقع أثناء معالجة job {job_id}: {e}", exc_info=True)
        finally:
            job_queue.task_done()


# ══════════════════════════════════════════════
# أدوات مشتركة للأوامر
# ══════════════════════════════════════════════

def extract_target_filename(message):
    if message.reply_to_message and message.reply_to_message.document:
        return message.reply_to_message.document.file_name
    parts = message.text.split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip():
        return parts[1].strip()
    return None


def describe_duplicate_status(dup):
    status = dup.get('status')
    if status in ('queued', 'processing'):
        return "موجود حالياً بقائمة الانتظار أو قيد المعالجة، الرجاء الانتظار."
    if status == 'done_success':
        return "تمت معالجته وإرسال نتائجه سابقاً. لإعادة المعالجة، رُدّ على الملف بـ /reprocess."
    if status == 'done_data_issue':
        return "تمت معالجته سابقاً وسُجلت مشكلة بيانات بالتقرير. بعد تصحيح المشكلة، رُدّ عليه بـ /reprocess."
    if status == 'failed_permanent':
        return f"فشلت معالجته {MAX_ATTEMPTS} مرات سابقاً. رُدّ عليه بـ /reprocess_fail لإعادة المحاولة."
    return "موجود مسبقاً بالنظام."


def format_job_details(job):
    status_ar = STATUS_AR.get(job['status'], job['status'])
    lines = [
        f"📄 <b>{_esc(job['file_name'])}</b>",
        f"الحالة: {status_ar}",
        f"عدد محاولات الانهيار: {job.get('attempts', 0)}/{MAX_ATTEMPTS}",
    ]
    if job.get('started_at'):
        lines.append(f"وقت البدء: {job['started_at']}")
    if job.get('finished_at'):
        lines.append(f"وقت الانتهاء: {job['finished_at']}")
    if job.get('crash_reason'):
        lines.append(f"آخر سبب انهيار: {job['crash_reason']}")
    if job.get('result_summary'):
        lines.append(f"ملخص النتيجة: {job['result_summary']}")
    return "\n".join(lines)


# ══════════════════════════════════════════════
# أوامر البوت
# ══════════════════════════════════════════════

@bot.message_handler(commands=['start'])
def handle_start(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    faculty_code = access.faculty_of(user_id)
    faculty_name = FACULTY_NAMES.get(faculty_code, faculty_code)
    bot.reply_to(message, f'🏛️ كليتك: <b>{faculty_name}</b>\n\n{BOT_WELCOME}')


@bot.message_handler(commands=['help'])
def handle_help(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    bot.reply_to(message, HELP_TEXT)
    if access.is_main_admin(user_id):
        bot.send_message(message.chat.id, ADMIN_HELP_TEXT)


@bot.message_handler(commands=['status'])
def handle_status(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return

    summary = ss.get_status_summary(user_id)
    done, total = _get_session_counts(user_id)
    session_line = f"{done}/{total}" if total > 0 else "لا توجد جلسة نشطة حالياً"
    fresh_queued = max(0, summary.get('queued', 0) - summary.get('retrying', 0))

    text = (
        f"📋 <b>حالتك الحالية:</b>\n\n"
        f"🔄 تقدّم الجلسة الحالية: {session_line}\n"
        f"📥 بانتظار المعالجة لأول مرة: {fresh_queued}\n"
        f"🔁 بانتظار إعادة محاولة (بعد انهيار سابق): {summary.get('retrying', 0)}\n"
        f"⚙️ قيد المعالجة الآن: {_esc(summary.get('processing_file') or 'لا شيء')}\n"
        f"📦 بالدفعة الحالية (لم تُرسَل بعد): {summary.get('current_batch_count', 0)}/{BATCH_SIZE}\n"
        f"⚠️ ملفات فيها ملاحظات بالتقرير: {summary.get('data_issue', 0)}\n"
        f"🛑 فشلت نهائياً (يحتاج /reprocess_fail): {summary.get('failed_permanent', 0)}\n"
        f"🌐 حجم طابور المعالجة العام (كل المستخدمين): {job_queue.qsize()}"
    )
    bot.reply_to(message, text)


@bot.message_handler(commands=['stop'])
def handle_stop(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    count = ss.cancel_queued_jobs(user_id)
    bot.reply_to(
        message,
        f"🛑 تم إلغاء {count} ملف(ات) لم تبدأ معالجتها بعد.\n"
        f"أي ملف قيد المعالجة حالياً سيُكمل حتى النهاية بشكل طبيعي."
    )


@bot.message_handler(commands=['file'])
def handle_file_cmd(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return

    file_name = extract_target_filename(message)
    if not file_name:
        return

    job = ss.get_job_by_filename(file_name, user_id=user_id)
    if not job:
        bot.reply_to(message, f"❓ لا يوجد سجل لملف باسم: {_esc(file_name)}")
        return

    bot.reply_to(message, format_job_details(job))


@bot.message_handler(commands=['reprocess'])
def handle_reprocess(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return

    file_name = extract_target_filename(message)

    if file_name:
        job = ss.get_job_by_filename(file_name, user_id=user_id)
        if not job or job['status'] not in ('done_success', 'done_data_issue'):
            bot.reply_to(message, f"❓ لا يوجد ملف مناسب لإعادة المعالجة بهذا الاسم: {_esc(file_name)}")
            return
        ss.reset_job_for_reprocess(job['job_id'])
        enqueue_job(job['job_id'], job['file_name'])
        bot.reply_to(message, f"🔄 تمت إعادة جدولة: {_esc(file_name)}")
        return

    jobs = ss.get_jobs_for_reprocess(user_id)
    if not jobs:
        bot.reply_to(message, "لا توجد ملفات سابقة (ناجحة أو ذات ملاحظات) لإعادة معالجتها.")
        return
    for job in jobs:
        ss.reset_job_for_reprocess(job['job_id'])
        enqueue_job(job['job_id'], job['file_name'])
    bot.reply_to(message, f"🔄 تمت إعادة جدولة {len(jobs)} ملف(ات).")


@bot.message_handler(commands=['reprocess_fail'])
def handle_reprocess_fail(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return

    file_name = extract_target_filename(message)

    if file_name:
        job = ss.get_job_by_filename(file_name, user_id=user_id)
        if not job or job['status'] != 'failed_permanent':
            bot.reply_to(message, f"❓ لا يوجد ملف بحالة \"فشل نهائي\" بهذا الاسم: {_esc(file_name)}")
            return
        ss.reset_job_for_reprocess(job['job_id'])
        enqueue_job(job['job_id'], job['file_name'])
        bot.reply_to(message, f"🔄 تمت إعادة جدولة (محاولات مصفَّرة): {_esc(file_name)}")
        return

    jobs = ss.get_jobs_for_reprocess_fail(user_id)
    if not jobs:
        bot.reply_to(message, "لا توجد ملفات فشلت نهائياً حالياً.")
        return
    for job in jobs:
        ss.reset_job_for_reprocess(job['job_id'])
        enqueue_job(job['job_id'], job['file_name'])
    bot.reply_to(message, f"🔄 تمت إعادة جدولة {len(jobs)} ملف(ات) (محاولات مصفَّرة).")


@bot.message_handler(commands=['clear_uploads'])
def handle_clear_uploads(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return

    parts = message.text.split(maxsplit=1)
    hours = DEFAULT_CLEAR_UPLOADS_HOURS
    if len(parts) > 1:
        try:
            hours = max(0, int(parts[1].strip()))
        except ValueError:
            bot.reply_to(message, "⚠️ الرجاء إدخال عدد ساعات صحيح، مثال: /clear_uploads 6")
            return

    deleted_files, deleted_jobs = clear_uploads_older_than(hours)
    bot.reply_to(
        message,
        f"🧹 تم حذف {deleted_files} ملف من القرص و {deleted_jobs} سجل مرتبط "
        f"(الأقدم من {hours} ساعة). هذا الحذف يشمل ملفات كل المستخدمين."
    )


@bot.message_handler(commands=['export_file'])
def handle_export_file(message):
    if not is_authorized(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "⚠️ الصيغة: /export_file رقم_الملف")
        return
    with closing(marks_db.connect(DB_PATH)) as conn:
        info = marks_db.file_info(conn, int(parts[1]))
        if not info:
            bot.reply_to(message, f"⚠️ لا يوجد ملف برقم {parts[1]}.")
            return
        buf = marks_db.export_marks_csv(conn, [int(parts[1])])
    buf.name = f'marks_file_{parts[1]}.csv'
    bot.send_document(message.chat.id, buf, caption=f"📊 {info['subject']} — {info['academic_year']} ({marks_db.SEMESTER_NAMES[info['semester']]}) — {info['rows_loaded']} علامة")


def _file_info_text(info):
    src = {'file': 'من الملف', 'default': 'افتراضي', 'header': 'ترويسة الملف',
           'arrival': 'تاريخ وصول الملف', 'user': 'يدوي'}
    note = f"\nملاحظة الدورة: {_esc(info['semester_note'])}" if info['semester_note'] else ''
    term = f"، الفصل {info['term']}" if info['term'] else ''
    return (f"📄 <b>الملف {info['file_id']}</b> — {_esc(info['original_name'])}\n"
            f"الكلية: {_esc(info['faculty'])} — القسم: {_esc(info['department'])}\n"
            f"المادة: {_esc(info['subject'])} (السنة {info['study_year']}{term})\n"
            f"العام الدراسي: {info['academic_year']}\n"
            f"الدورة: {marks_db.SEMESTER_NAMES[info['semester']]} ({info['semester']}، {src.get(info['semester_source'], info['semester_source'])}){note}\n"
            f"تاريخ النتائج: {info['results_date']} ({src.get(info['results_date_source'], info['results_date_source'])})\n"
            f"الصفوف: {info['rows_in_file']} (حُمِّل {info['rows_loaded']}، مُتخطّى {info['rows_skipped']})")


@bot.message_handler(commands=['edit_file'])
def handle_edit_file(message):
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "⚠️ الصيغة: /edit_file رقم_الملف [الحقل=القيمة …]\nالحقول: semester، academic_year، "
                              "results_date، subject، year، term (أو بالعربية: الدورة، العام، التاريخ، المادة، السنة، الفصل)")
        return
    file_id = int(parts[1])
    try:
        with closing(marks_db.connect(DB_PATH)) as conn:
            if len(parts) == 2:
                info = marks_db.file_info(conn, file_id)
                if not info:
                    bot.reply_to(message, f"⚠️ لا يوجد ملف برقم {file_id}.")
                    return
                bot.reply_to(message, _file_info_text(info))
                return
            done = marks_db.edit_file(conn, file_id, marks_db.parse_edit_args(parts[2]))
            info = marks_db.file_info(conn, file_id)
        with closing(unverified_db.connect(UNVERIFIED_DB_PATH)) as uconn:
            unverified_db.sync_from_main(uconn, file_id, info)
    except marks_db.DBLoadError as e:
        bot.reply_to(message, f"⚠️ {_esc(str(e))}")
        return
    log.info('عدّل المسؤول %s الملف %s: %s', message.from_user.id, file_id, '؛ '.join(done))
    bot.reply_to(message, "✅ تم التعديل:\n" + "\n".join(f"• {_esc(d)}" for d in done) + "\n\n" + _file_info_text(info))


@bot.message_handler(commands=['export_unverified'])
def handle_export_unverified(message):
    if not is_authorized(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split()[1:]
    if not parts:
        with closing(unverified_db.connect(UNVERIFIED_DB_PATH)) as conn:
            c = unverified_db.counts(conn)
        bot.reply_to(message, (f"📋 <b>قاعدة غير الموثوقين</b>\nملفات: {c['files']}\n"
                               f"unknown_ids: {c['unknown_ids']} (غير مراجَع {c['pending_unknown_ids']})\n"
                               f"unmarked: {c['unmarked']} (غير مراجَع {c['pending_unmarked']})\n\n"
                               "للتصدير: /export_unverified unknown_ids|unmarked [رقم_ملف_غ] [pending]"))
        return
    category, file_id, pending = parts[0], None, False
    for p in parts[1:]:
        if p == 'pending':
            pending = True
        elif p.isdigit() and file_id is None:
            file_id = int(p)
        else:
            bot.reply_to(message, "⚠️ الصيغة: /export_unverified unknown_ids|unmarked [رقم_ملف_غ] [pending]")
            return
    try:
        with closing(unverified_db.connect(UNVERIFIED_DB_PATH)) as conn:
            buf = unverified_db.export_csv(conn, category, file_id, pending)
    except marks_db.DBLoadError as e:
        bot.reply_to(message, f"⚠️ {_esc(str(e))}")
        return
    buf.name = f"{category}{'_غ' + str(file_id) if file_id else ''}.csv"
    bot.send_document(message.chat.id, buf, caption=f"📋 {category}")


@bot.message_handler(commands=['delete_unverified'])
def handle_delete_unverified(message):
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "⚠️ الصيغة: /delete_unverified رقم_ملف_غ")
        return
    with closing(unverified_db.connect(UNVERIFIED_DB_PATH)) as conn:
        n = unverified_db.delete_file(conn, int(parts[1]))
    if n is None:
        bot.reply_to(message, f"⚠️ لا يوجد ملف غ#{parts[1]}.")
    else:
        log.info('حذف المسؤول %s الملف غ#%s من قاعدة غير الموثوقين (%s صف)', message.from_user.id, parts[1], n)
        bot.reply_to(message, f"🗑️ حُذف الملف غ#{parts[1]} و{n} صفاً.")


@bot.message_handler(commands=['delete_file'])
def handle_delete_file(message):
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "⚠️ الصيغة: /delete_file رقم_الملف")
        return
    with closing(marks_db.connect(DB_PATH)) as conn:
        n = marks_db.delete_file(conn, int(parts[1]))
    if n is None:
        bot.reply_to(message, f"⚠️ لا يوجد ملف برقم {parts[1]}.")
    else:
        with closing(unverified_db.connect(UNVERIFIED_DB_PATH)) as uconn:
            u = unverified_db.delete_for_main_file(uconn, int(parts[1]))
        log.info('حذف المسؤول %s الملف %s من القاعدة (%s علامة، %s غير موثوق)', message.from_user.id, parts[1], n, u)
        extra = f" و{u} صفاً من غير الموثوقين" if u else ''
        bot.reply_to(message, f"🗑️ حُذف الملف {parts[1]} و{n} علامة{extra}.")


@bot.message_handler(commands=['users'])
def handle_users(message):
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    lines = [f"{uid} — {FACULTY_NAMES.get(fac, fac)}" for uid, fac in access.list_users().items()]
    bot.reply_to(message, "👥 <b>المستخدمون:</b>\n" + "\n".join(lines))


@bot.message_handler(commands=['adduser'])
def handle_adduser(message):
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split()
    if len(parts) != 3 or parts[2] not in access.FACULTIES or not parts[1].lstrip('-').isdigit():
        bot.reply_to(message, "⚠️ الصيغة: /adduser رقم_المستخدم adab|elec|civil")
        return
    access.add_user(int(parts[1]), parts[2])
    log.info('أضاف المسؤول المستخدم %s (%s)', parts[1], parts[2])
    bot.reply_to(message, f"✅ تمت إضافة {parts[1]} ({FACULTY_NAMES[parts[2]]}).")


@bot.message_handler(commands=['removeuser'])
def handle_removeuser(message):
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].lstrip('-').isdigit():
        bot.reply_to(message, "⚠️ الصيغة: /removeuser رقم_المستخدم")
        return
    if access.remove_user(int(parts[1])):
        log.info('حذف المسؤول المستخدم %s', parts[1])
        bot.reply_to(message, f"🗑️ تم حذف {parts[1]}.")
    else:
        bot.reply_to(message, "❓ المستخدم غير موجود أو هو المسؤول الرئيسي.")


@bot.message_handler(commands=['reload_corrections'])
def handle_reload_corrections(message):
    """يعيد تحميل name_corrections.json بلا إعادة تشغيل البوت (للمسؤول الرئيسي)."""
    if not access.is_main_admin(message.from_user.id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    count = name_fixer.reload_corrections()
    log.info('المسؤول أعاد تحميل name_corrections.json (%d تصحيح)', count)
    bot.reply_to(message, f"✅ تم تحميل {count} تصحيح من name_corrections.json.")


@bot.message_handler(content_types=['document'])
def handle_document(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return

    doc = message.document
    file_name = doc.file_name or f'file_{doc.file_id}'
    lower = file_name.lower()
    if not (lower.endswith('.pdf') or lower.endswith('.html') or lower.endswith('.htm')):
        bot.reply_to(message, '⚠️ يرجى إرسال ملفات PDF أو HTML فقط.')
        return

    dup = ss.check_duplicate(file_name)
    if dup is not None:
        status_msg = describe_duplicate_status(dup)
        bot.reply_to(message, f"⚠️ الملف <b>{_esc(file_name)}</b> {status_msg}")
        return

    try:
        file_path = save_uploaded_file(doc)
    except Exception as e:
        bot.reply_to(message, f'❌ فشل تحميل الملف:\n{str(e)}')
        return

    was_idle = not ss.has_pending_jobs(user_id)

    faculty = access.faculty_of(user_id, 'adab')
    origin = getattr(message, 'forward_origin', None)
    message_ts = getattr(origin, 'date', None) or message.date
    job_id = ss.register_job(user_id, message.chat.id, message.message_id, file_name, file_path, faculty,
                             message_ts=message_ts)
    if not job_id:
        bot.reply_to(message, '❌ تعذر تسجيل الملف بالنظام، حاول مرة أخرى.')
        return

    enqueue_job(job_id, file_name)

    if was_idle:
        _start_new_session(user_id)
        update_progress(user_id, message.chat.id, "📥 استلام الملفات... (1 حتى الآن)", new_session=True)
    else:
        _increment_session_total(user_id)
        done, total = _get_session_counts(user_id)
        update_progress(user_id, message.chat.id, f"📥 استلام الملفات... ({total} حتى الآن، اكتمل {done})")


@bot.message_handler(content_types=['photo'])
def handle_photo(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    bot.reply_to(message, '⚠️ يرجى إرسال ملفات PDF أو HTML فقط، وليست صور.')


@bot.message_handler(func=lambda m: True)
def handle_other(message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        bot.reply_to(message, UNAUTHORIZED_MSG)
        return
    bot.reply_to(message, '📄 أرسل لي ملفات PDF أو HTML لبدء المعالجة، أو استخدم /help لعرض الأوامر.')


# ══════════════════════════════════════════════
# الإقلاع
# ══════════════════════════════════════════════

def load_startup_queue():
    jobs = ss.get_startup_queue()
    missing_by_user = {}

    for job in jobs:
        if not os.path.exists(job['file_path']):
            ss.mark_file_missing(job['job_id'], 'الملف غير موجود على القرص عند الإقلاع')
            entry = missing_by_user.setdefault(job['user_id'], {'chat_id': job['chat_id'], 'names': []})
            entry['names'].append(job['file_name'])
            continue
        enqueue_job(job['job_id'], job['file_name'])

    for user_id, info in missing_by_user.items():
        names_list = "\n".join(f"• {_esc(n)}" for n in info['names'])
        try:
            bot.send_message(
                info['chat_id'],
                f"⚠️ الملفات التالية فُقدت (تجاوزت فترة الاحتفاظ أو انقطعت الخدمة)، الرجاء إعادة إرسالها:\n{names_list}"
            )
        except Exception as e:
            log.warning(f"تعذر إشعار المستخدم {user_id} بالملفات المفقودة: {e}")

    # بناء عداد الجلسة الأولي لكل مستخدم عنده ملفات مسترجعة بالطابور
    counts_by_user = {}
    for job in jobs:
        if os.path.exists(job['file_path']):
            counts_by_user[job['user_id']] = counts_by_user.get(job['user_id'], 0) + 1
    for uid, total in counts_by_user.items():
        with session_lock:
            sessions[uid] = {'total': total, 'done': 0}

    if jobs:
        total_missing = sum(len(v['names']) for v in missing_by_user.values())
        log.info(f"📋 تم استرجاع {job_queue.qsize()} ملف(ات) من جلسة سابقة للطابور ({total_missing} فُقدت)")


# ══════════════════════════════════════════════
# تشغيل البوت
# ══════════════════════════════════════════════

def _alert_main_admin(text):
    bot.send_message(access.MAIN_ADMIN_ID, text, parse_mode=None)


def main():
    botlog.setup_logging()
    if not TOKEN:
        log.critical('متغير البيئة BOT_TOKEN غير مضبوط.', extra={'no_alert': True})
        raise SystemExit(1)

    access.load()
    try:
        migrate_codes.run_once((DB_PATH, UNVERIFIED_DB_PATH))      # رموز الأقسام القديمة (.csv) ← الجديدة
    except Exception:
        log.exception('تعذّر ترحيل رموز الأقسام القديمة')
    botlog.set_alert_sender(_alert_main_admin)
    log.info('تشغيل البوت | المستخدمون: %s | حجم الدفعة: %s | حد المحاولات: %s | احتفاظ: %s يوم',
             list(access.list_users().keys()), BATCH_SIZE, MAX_ATTEMPTS, UPLOAD_RETENTION_DAYS)

    apply_memory_limit()
    ss.init()
    log_storage_diagnostics()
    load_startup_queue()

    worker = threading.Thread(target=worker_loop, daemon=True)
    worker.start()

    cleaner = threading.Thread(target=cleanup_loop, daemon=True)
    cleaner.start()

    try:
        bot.infinity_polling(timeout=60, long_polling_timeout=60)
    except KeyboardInterrupt:
        log.info('تم إيقاف البوت.')
    except Exception:
        log.exception('توقف البوت بسبب خطأ')
        raise


if __name__ == '__main__':
    main()
