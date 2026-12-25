"""
marks_db.py
-----------
قاعدة بيانات العلامات (SQLite): المخطط، تحميل «النتيجة الموحّدة» (extractor.build_result) كملف، حذف الملف وتعديله،
البحث بالاسم، وتصدير CSV من القاعدة. ملف قاعدة واحد لكل الكليات والأقسام.

    faculties ← departments ← subjects ← files ← marks → students ← student_names (+ student_names_fts)

القواعد:
  • الملف وحدة التتبع والحذف: كل علامة تعرف ملفها (حذف الملف يحذف علاماته).
  • هوية الطالب = (الرقم الجامعي، القسم). لا يدخل القاعدة إلا الطالب ذو الرقم الموثوق.
  • theory / practical / total: رقم أو نص (حالة) كما في الملف. status عمود محسوب = total حين يكون نصاً.
  • تحميل الملف كله في معاملة واحدة؛ أي فشل يتراجع كل شيء.

التواريخ والعام والدورة: المكتوب في الملف، وإلا افتراضي من تاريخ الوصول (انظر «إعدادات يعدّلها الأدمن» أدناه).
المواد: تُسجَّل مسبقاً (import_subjects.py) وتُطابَق بالاسم بعد التطبيع؛ المسجَّلة مسبقاً هي المرجع.

الاستعمال:
    from contextlib import closing
    with closing(marks_db.connect(path)) as conn:
        info = marks_db.load_result(conn, result, faculty='adab', path=file_path,
                                    original_name=name, uploaded_by=user_id)
"""
import csv
import datetime
import difflib
import hashlib
import io
import json
import os
import re
import sqlite3
import unicodedata

from status_utils import SEMESTER_NAMES, normalize_semester, normalize_term

# ══════════════════════════════════════════════════════════════════════
#  إعدادات يعدّلها الأدمن (كل القواعد الافتراضية في هذا القسم)
# ══════════════════════════════════════════════════════════════════════

# أسماء الكليات (مفتاح الكلية في البوت ← الاسم المخزَّن)
FACULTY_NAMES = {
    'adab':  'كلية الآداب',
    'elec':  'كلية الهندسة الكهربائية والإلكترونية',
    'civil': 'كلية الهندسة المدنية',
    'elom':  'كلية العلوم',
}

# المادة غير الموجودة في subjects: True = تُنشأ تلقائياً من بيانات الملف، False = يفشل التحميل برسالة تطلب إضافتها
AUTO_CREATE_SUBJECTS = True

# الدورة الافتراضية بحسب شهر وصول الملف: شهر ← 1 (أول) | 2 (ثاني) | 3 (ثالث/تكميلي). تُحفظ الدورة رقماً.
SEMESTER_BY_MONTH = {1: 1, 2: 1, 3: 1, 4: 1, 5: 1,
                     6: 2, 7: 2, 8: 2, 9: 2,
                     10: 3, 11: 3, 12: 3}

# كليات يحسم وقت وصول الملف دورتها (دورة الوقت هي المعتمدة، والمكتوب في الملف يُقارَن به فقط ويُنبَّه عند الاختلاف).
# الكليات الأخرى: المكتوب في الملف هو المعتمد، ويُنبَّه أيضاً عند مخالفته لدورة وقت الوصول.
SEMESTER_DECIDED_BY_ARRIVAL = {'elec'}


def default_semester(date):
    """الدورة (1|2|3) لتاريخ."""
    return SEMESTER_BY_MONTH[date.month]


def default_academic_year(date):
    """العام الدراسي الافتراضي لتاريخ: (السنة−1)–السنة."""
    return f'{date.year - 1}-{date.year}'


# قيم مصادر الحقول المشتقة (تُخزَّن في files): file = مكتوب في الملف، header = ترويسة الملف، default = افتراضي،
# arrival = تاريخ وصول الملف (رسالة تلغرام)، user = تعديل يدوي.
SRC_FILE, SRC_DEFAULT, SRC_HEADER, SRC_ARRIVAL, SRC_USER = 'file', 'default', 'header', 'arrival', 'user'

# ══════════════════════════════════════════════════════════════════════
#  المخطط
# ══════════════════════════════════════════════════════════════════════

SCHEMA = """
CREATE TABLE IF NOT EXISTS faculties (
    faculty_id  INTEGER PRIMARY KEY,
    code        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (
    department_id INTEGER PRIMARY KEY,
    faculty_id    INTEGER NOT NULL REFERENCES faculties(faculty_id),
    code          TEXT NOT NULL,
    name          TEXT NOT NULL,
    UNIQUE (faculty_id, code)
);

CREATE TABLE IF NOT EXISTS subjects (
    subject_id    INTEGER PRIMARY KEY,
    department_id INTEGER NOT NULL REFERENCES departments(department_id),
    study_year    INTEGER NOT NULL,
    term          INTEGER CHECK (term IN (1, 2)),
    name          TEXT NOT NULL,
    name_norm     TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_subjects ON subjects (department_id, study_year, COALESCE(term, 0), name_norm);

CREATE TABLE IF NOT EXISTS files (
    file_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256              TEXT NOT NULL UNIQUE,
    original_name       TEXT NOT NULL,
    source_type         TEXT NOT NULL CHECK (source_type IN ('pdf', 'html')),
    subject_id          INTEGER NOT NULL REFERENCES subjects(subject_id),
    academic_year       TEXT NOT NULL,
    semester            INTEGER NOT NULL CHECK (semester IN (1, 2, 3)),
    semester_source     TEXT NOT NULL,
    semester_note       TEXT,
    results_date        TEXT NOT NULL,
    results_date_source TEXT NOT NULL,
    uploaded_by         INTEGER,
    rows_in_file        INTEGER NOT NULL,
    rows_loaded         INTEGER NOT NULL,
    rows_skipped        INTEGER NOT NULL,
    warnings_json       TEXT
);
CREATE INDEX IF NOT EXISTS ix_files_subject ON files (subject_id);

CREATE TABLE IF NOT EXISTS students (
    student_id    INTEGER PRIMARY KEY,
    university_id INTEGER NOT NULL,
    department_id INTEGER NOT NULL REFERENCES departments(department_id),
    name          TEXT NOT NULL,
    name_locked   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (university_id, department_id)
);

CREATE TABLE IF NOT EXISTS student_names (
    name_id    INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    name_norm  TEXT NOT NULL,
    cnt        INTEGER NOT NULL DEFAULT 1,
    UNIQUE (student_id, name)
);
CREATE INDEX IF NOT EXISTS ix_names_student ON student_names (student_id);

CREATE VIRTUAL TABLE IF NOT EXISTS student_names_fts USING fts5(
    name_norm, content='student_names', content_rowid='name_id');

CREATE TRIGGER IF NOT EXISTS trg_names_ai AFTER INSERT ON student_names BEGIN
    INSERT INTO student_names_fts(rowid, name_norm) VALUES (new.name_id, new.name_norm);
END;
CREATE TRIGGER IF NOT EXISTS trg_names_ad AFTER DELETE ON student_names BEGIN
    INSERT INTO student_names_fts(student_names_fts, rowid, name_norm) VALUES ('delete', old.name_id, old.name_norm);
END;
CREATE TRIGGER IF NOT EXISTS trg_names_au AFTER UPDATE OF name_norm ON student_names BEGIN
    INSERT INTO student_names_fts(student_names_fts, rowid, name_norm) VALUES ('delete', old.name_id, old.name_norm);
    INSERT INTO student_names_fts(rowid, name_norm) VALUES (new.name_id, new.name_norm);
END;

-- theory / practical / total بلا نوع محدد: تقبل رقماً أو نصاً (حالة) كما في الملف.
-- status = total حين يكون نصاً (عمود محسوب، لا يُخزَّن).
CREATE TABLE IF NOT EXISTS marks (
    mark_id     INTEGER PRIMARY KEY,
    file_id     INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES students(student_id),
    theory,
    practical,
    total,
    status      TEXT GENERATED ALWAYS AS (CASE WHEN typeof(total) = 'text' THEN total END) VIRTUAL,
    page        INTEGER,
    row_in_file INTEGER NOT NULL,
    UNIQUE (file_id, row_in_file)
);
CREATE INDEX IF NOT EXISTS ix_marks_student ON marks (student_id);
"""


class DuplicateFile(Exception):
    """الملف (بصمته) موجود في القاعدة؛ .file_id رقم الملف الموجود."""

    def __init__(self, file_id):
        super().__init__(f'الملف مرفوع سابقاً (رقم الملف {file_id})')
        self.file_id = file_id


class DBLoadError(Exception):
    """سبب يمنع تحميل الملف (رسالة جاهزة للمستخدم)."""


def connect(path):
    """اتصال جاهز (مفاتيح أجنبية، WAL) مع إنشاء المخطط إن لم يوجد. استعمل اتصالاً لكل مهمة."""
    if sqlite3.sqlite_version_info < (3, 31, 0):
        raise RuntimeError(f'يتطلب SQLite 3.31 فأعلى (الموجود {sqlite3.sqlite_version})')
    if path != ':memory:':
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)       # المعاملات تُدار يدوياً
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    if path != ':memory:':
        conn.execute('PRAGMA journal_mode = WAL')
    conn.executescript(SCHEMA)
    return conn


# ══════════════════════════════════════════════════════════════════════
#  أدوات
# ══════════════════════════════════════════════════════════════════════

_TASHKEEL = re.compile('[\u064B-\u065F\u0670\u0640]')


def normalize_name(text):
    """تطبيع الاسم للبحث والتخزين: بلا تشكيل/تطويل، أ إ آ ٱ ← ا، ى ← ي، ة ← ه، مسافات مقلّصة. لا يحذف «ال» ولا «ابن/بنت».
    يجب استعمالها نفسها عند التخزين وعند البحث."""
    t = unicodedata.normalize('NFKC', str(text or ''))
    t = _TASHKEEL.sub('', t)
    t = re.sub('[\u0623\u0625\u0622\u0671]', '\u0627', t).replace('\u0649', '\u064A').replace('\u0629', '\u0647')
    return re.sub(r'\s+', ' ', t).strip()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


SEMESTER_PREFS = ('auto', 'arrival', 'file')


def resolve_file_dates(file_meta, arrival_date, faculty=None, *, default_academic_year_override=None,
                       default_semester_override=None, semester_pref=None):
    """يحدّد (results_date, results_date_source, academic_year, semester, semester_source, semester_note).
    تاريخ النتائج: ترويسة الملف، وإلا تاريخ وصول الملف. العام: المكتوب في الملف، وإلا (السنة−1)–السنة من تاريخ الوصول.
    الدورة (1|2|3): كليات SEMESTER_DECIDED_BY_ARRIVAL تُعتمد فيها دورة وقت الوصول؛ غيرها يُعتمد المكتوب في الملف، وإلا
    دورة وقت الوصول افتراضياً. أي اختلاف بين المكتوب ودورة وقت الوصول (أو صيغة مكتوبة غير معروفة) يعطي semester_note
    (تنبيه يظهر للمستخدم).
    semester_pref: None/'auto' = القاعدة أعلاه حسب الكلية؛ 'arrival' = دورة وقت الوصول دائماً؛ 'file' = المكتوب في الملف
    وإلا دورة وقت الوصول. مع 'arrival' و'file' لا ملاحظة اختلاف، فقط إن لم تُوجد الدورة في الملف."""
    results_date = file_meta.get('results_date')
    if results_date:
        rdate, rsrc = datetime.date.fromisoformat(results_date), SRC_HEADER
    else:
        rdate, rsrc = arrival_date, SRC_ARRIVAL
    academic_year = (file_meta.get('academic_year') or default_academic_year_override
                     or default_academic_year(arrival_date))

    arrival_sem = default_semester_override or default_semester(arrival_date)
    written, raw = file_meta.get('semester'), file_meta.get('semester_raw')
    note = None
    by_arrival = (faculty in SEMESTER_DECIDED_BY_ARRIVAL) if semester_pref in (None, 'auto') else semester_pref == 'arrival'
    if by_arrival:
        sem, ssrc = arrival_sem, SRC_ARRIVAL
        if written and written != arrival_sem:
            note = (f'الدورة المكتوبة في الملف ({SEMESTER_NAMES[written]}) تخالف دورة وقت وصول الملف '
                    f'({SEMESTER_NAMES[arrival_sem]}) فاعتُمدت دورة وقت الوصول')
        elif raw and not written:
            note = f'صيغة الدورة في الملف غير معروفة ({raw}) فاعتُمدت دورة وقت وصول الملف ({SEMESTER_NAMES[arrival_sem]})'
    elif written:
        sem, ssrc = written, SRC_FILE
        if written != arrival_sem:
            note = (f'الدورة المكتوبة في الملف ({SEMESTER_NAMES[written]}) تخالف دورة وقت وصول الملف '
                    f'({SEMESTER_NAMES[arrival_sem]}) فاعتُمد المكتوب')
    else:
        sem, ssrc = arrival_sem, SRC_DEFAULT
        if not raw:
            note = f'لا يوجد نص للفصل في الملف فاعتُمدت دورة وقت وصول الملف ({SEMESTER_NAMES[arrival_sem]})'
        else:
            note = f'صيغة الدورة في الملف غير معروفة ({raw}) فاعتُمدت دورة وقت وصول الملف ({SEMESTER_NAMES[arrival_sem]})'
    if semester_pref in ('arrival', 'file'):  # اختيار صريح: لا ملاحظة اختلاف، فقط عند عدم إيجاد الدورة في الملف
        used = f'فاعتُمدت دورة وقت وصول الملف ({SEMESTER_NAMES[arrival_sem]})'
        if written:
            note = None
        elif raw:
            note = f'صيغة الدورة في الملف غير معروفة ({raw}) {used}'
        else:
            note = f'لا يوجد نص للفصل في الملف {used}'
    return rdate.isoformat(), rsrc, academic_year, sem, ssrc, note


# ══════════════════════════════════════════════════════════════════════
#  التحميل
# ══════════════════════════════════════════════════════════════════════

def _faculty_id(conn, faculty):
    row = conn.execute('SELECT faculty_id FROM faculties WHERE code = ?', (faculty,)).fetchone()
    if row:
        return row['faculty_id']
    return conn.execute('INSERT INTO faculties (code, name) VALUES (?, ?)',
                        (faculty, FACULTY_NAMES.get(faculty, faculty))).lastrowid


def _department_id(conn, faculty_id, code, name):
    row = conn.execute('SELECT department_id FROM departments WHERE faculty_id = ? AND code = ?',
                       (faculty_id, code)).fetchone()
    if row:
        return row['department_id']
    return conn.execute('INSERT INTO departments (faculty_id, code, name) VALUES (?, ?, ?)',
                        (faculty_id, code, name or code)).lastrowid


def _subject_id(conn, department_id, study_year, term, name, exact_term=False):
    """يرجع (subject_id, ملاحظة أو None). المطابقة على (القسم، السنة، الاسم بعد التطبيع) فتتطابق صيغ الإملاء المختلفة.
    المادة المسجَّلة مسبقاً هي المرجع: فصل الملف المخالف لا ينشئ مادة جديدة (ملاحظة فقط)، والمادة المسجَّلة بلا فصل
    تبقى بلا فصل. المادة غير الموجودة تُنشأ من بيانات الملف (AUTO_CREATE_SUBJECTS) أو يفشل التحميل.
    exact_term=True (تعديل يدوي للفصل): لا يُقبل إلا فصل مطابق، وإلا تُنشأ مادة بهذا الفصل."""
    norm = normalize_name(name)
    rows = conn.execute('SELECT subject_id, term FROM subjects WHERE department_id = ? AND study_year = ? '
                        'AND name_norm = ? ORDER BY subject_id', (department_id, study_year, norm)).fetchall()
    chosen = next((r for r in rows if term is not None and r['term'] == term), None)
    if chosen is None and rows and not exact_term:
        chosen = next((r for r in rows if r['term'] is None), rows[0])
    if chosen is not None:
        note = None
        if term is not None and chosen['term'] is not None and chosen['term'] != term:
            note = f'فصل المادة في الملف ({term}) يخالف المسجَّل ({chosen["term"]}) فاعتُمد المسجَّل'
        return chosen['subject_id'], note
    if not AUTO_CREATE_SUBJECTS:
        raise DBLoadError(f'المادة «{name}» (السنة {study_year}) غير معرّفة في subjects؛ أضفها قبل رفع ملفها')
    return conn.execute('INSERT INTO subjects (department_id, study_year, term, name, name_norm) VALUES (?, ?, ?, ?, ?)',
                        (department_id, study_year, term, name, norm)).lastrowid, None


def add_subject(conn, faculty, department_code, study_year, name, term=None, department_name=None):
    """يضيف مادة مسبقاً (وكلية/قسماً إن لم يوجدا). يرجع (subject_id, created). المادة المكررة (نفس القسم والسنة والفصل
    والاسم بعد التطبيع) لا تُكرَّر؛ والمادة بلا فصل تُسجَّل بلا فصل."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        dept_id = _department_id(conn, _faculty_id(conn, faculty), department_code, department_name)
        norm = normalize_name(name)
        row = conn.execute('SELECT subject_id FROM subjects WHERE department_id = ? AND study_year = ? '
                           'AND COALESCE(term, 0) = ? AND name_norm = ?', (dept_id, study_year, term or 0, norm)).fetchone()
        if row:
            conn.execute('COMMIT')
            return row['subject_id'], False
        sid = conn.execute('INSERT INTO subjects (department_id, study_year, term, name, name_norm) VALUES (?,?,?,?,?)',
                           (dept_id, study_year, term, name, norm)).lastrowid
        conn.execute('COMMIT')
        return sid, True
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def import_subjects(conn, rows):
    """استيراد مواد دفعة واحدة. rows: قواميس بمفاتيح faculty, department_code, department_name (اختياري),
    study_year, term (اختياري: 1/2/الأول/الثاني أو فارغ), name. يرجع {'added', 'existing', 'errors': [(رقم الصف، السبب)]}.
    الصف غير الصالح لا يمنع بقية الصفوف."""
    out = {'added': 0, 'existing': 0, 'errors': []}
    for i, r in enumerate(rows, start=1):
        try:
            faculty = str(r.get('faculty') or '').strip()
            dept = str(r.get('department_code') or '').strip()
            name = str(r.get('name') or '').strip()
            if not (faculty and dept and name):
                raise DBLoadError('الكلية والقسم والمادة مطلوبة')
            try:
                year = int(str(r.get('study_year') or '').strip())
            except ValueError:
                raise DBLoadError('السنة رقم من 1 إلى 5') from None
            if not 1 <= year <= 5:
                raise DBLoadError('السنة رقم من 1 إلى 5')
            term_raw = str(r.get('term') or '').strip()
            term = normalize_term(term_raw) if term_raw else None
            if term_raw and term is None:
                raise DBLoadError(f'الفصل «{term_raw}»: 1 أو 2 أو فارغ')
            _, created = add_subject(conn, faculty, dept, year, name, term,
                                     str(r.get('department_name') or '').strip() or None)
            out['added' if created else 'existing'] += 1
        except DBLoadError as e:
            out['errors'].append((i, str(e)))
    return out


def _refresh_primary_names(conn, student_ids):
    """الاسم الأساسي: الأكثر تكراراً، ثم الأطول، ثم الأحدث (إلا إن كان name_locked = 1)."""
    for sid in student_ids:
        locked = conn.execute('SELECT name_locked FROM students WHERE student_id = ?', (sid,)).fetchone()
        if locked is None or locked['name_locked']:
            continue
        best = conn.execute('SELECT name FROM student_names WHERE student_id = ? '
                            'ORDER BY cnt DESC, length(name) DESC, name_id DESC LIMIT 1', (sid,)).fetchone()
        if best:
            conn.execute('UPDATE students SET name = ? WHERE student_id = ?', (best['name'], sid))


def load_result(conn, result, *, faculty, path, original_name, uploaded_by=None, arrival_date=None,
                default_academic_year=None, default_semester=None, semester_pref=None, save_semester_note=True):
    """يحمّل «النتيجة الموحّدة» كملف واحد في معاملة واحدة. يرجع {'file_id', 'rows_loaded', 'rows_skipped', ...}.
    يرفع DuplicateFile إن كانت بصمة الملف موجودة، وDBLoadError لسبب يمنع التحميل."""
    arrival_date = arrival_date or datetime.date.today()
    meta = result['file_meta']
    min_id = result['min_id']
    records = [r for r in result['records'] if min_id is None or r['num'] >= min_id]
    if not meta.get('subject') or not meta.get('dept_csv'):
        raise DBLoadError('لا مادة/قسم معروفان لهذا الملف')
    try:
        study_year = int(result.get('mark_year') or meta.get('study_year'))
    except (TypeError, ValueError):
        raise DBLoadError('سنة المادة غير معروفة') from None

    sha = file_sha256(path)
    source_type = 'html' if original_name.lower().endswith(('.html', '.htm')) else 'pdf'
    rdate, rsrc, academic_year, sem, ssrc, snote = resolve_file_dates(
        meta, arrival_date, faculty, default_academic_year_override=default_academic_year,
        default_semester_override=default_semester, semester_pref=semester_pref)

    conn.execute('BEGIN IMMEDIATE')
    try:
        dup = conn.execute('SELECT file_id FROM files WHERE sha256 = ?', (sha,)).fetchone()
        if dup:
            raise DuplicateFile(dup['file_id'])
        faculty_id = _faculty_id(conn, faculty)
        dept_id = _department_id(conn, faculty_id, meta['dept_csv'], result.get('dept_label'))
        subject_id, subject_note = _subject_id(conn, dept_id, study_year, meta.get('term'), meta['subject'])

        counts = {'unnumbered': len(result['unnumbered']), 'approx': len(result['approx']),
                  'duplicates': len(result['duplicates']), 'unmarked': len(result['unmarked']),
                  'skipped': len(result['skipped']), 'below_min': len(result['records']) - len(records)}
        warnings = {'issues': [{'reason': i['reason'], 'details': i.get('details', [])} for i in result['issues']],
                    'counts': counts}
        if subject_note:
            warnings['issues'].append({'reason': subject_note, 'details': []})
        fc = result['file_counts']
        file_id = conn.execute(
            'INSERT INTO files (sha256, original_name, source_type, subject_id, academic_year, semester, '
            'semester_source, semester_note, results_date, results_date_source, uploaded_by, rows_in_file, '
            'rows_loaded, rows_skipped, warnings_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (sha, original_name, source_type, subject_id, academic_year, sem, ssrc, snote if save_semester_note else None, rdate, rsrc,
             uploaded_by, fc['rows_in_file'], fc['rows_loaded'], fc['rows_skipped'],
             json.dumps(warnings, ensure_ascii=False))).lastrowid

        students, name_counts, mark_rows = {}, {}, []
        for r in records:
            sid = students.get(r['num'])
            if sid is None:
                row = (conn.execute('SELECT student_id FROM students WHERE university_id = ? AND department_id = ?',
                                    (r['num'], dept_id)).fetchone()
                )
                sid = row['student_id'] if row else conn.execute(
                    'INSERT INTO students (university_id, department_id, name) VALUES (?, ?, ?)',
                    (r['num'], dept_id, r['name'] or str(r['num']))).lastrowid
                students[r['num']] = sid
            if r['name']:
                name_counts[(sid, r['name'])] = name_counts.get((sid, r['name']), 0) + 1
            mark_rows.append((file_id, sid, r['theory'], r['practical'], r['total'], r['page'], r['row_in_file']))
        for (sid, name), cnt in name_counts.items():
            conn.execute('INSERT INTO student_names (student_id, name, name_norm, cnt) VALUES (?,?,?,?) '
                         'ON CONFLICT (student_id, name) DO UPDATE SET cnt = cnt + excluded.cnt',
                         (sid, name, normalize_name(name), cnt))
        conn.executemany('INSERT INTO marks (file_id, student_id, theory, practical, total, page, row_in_file) '
                         'VALUES (?,?,?,?,?,?,?)', mark_rows)
        _refresh_primary_names(conn, set(students.values()))
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'file_id': file_id, 'rows_loaded': len(mark_rows), 'rows_skipped': fc['rows_skipped'],
            'academic_year': academic_year, 'semester': sem, 'semester_source': ssrc, 'semester_note': snote,
            'results_date': rdate, 'results_date_source': rsrc, 'subject_note': subject_note}


# ══════════════════════════════════════════════════════════════════════
#  حذف وتعديل وتصدير وبحث
# ══════════════════════════════════════════════════════════════════════

def delete_file(conn, file_id):
    """يحذف الملف وعلاماته (معاملة واحدة). يرجع عدد العلامات المحذوفة، أو None إن لم يوجد الملف."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        n = conn.execute('SELECT count(*) FROM marks WHERE file_id = ?', (file_id,)).fetchone()[0]
        deleted = conn.execute('DELETE FROM files WHERE file_id = ?', (file_id,)).rowcount
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return n if deleted else None


def update_file(conn, file_id, *, subject_id=None, semester=None, academic_year=None, results_date=None):
    """تعديل حقول الملف دون حذفه (الدورة رقم 1|2|3)؛ ما يُعدَّل يصبح مصدره 'user'. يرجع True إن وُجد الملف."""
    sets, args = [], []
    if subject_id is not None:
        sets.append('subject_id = ?'); args.append(subject_id)
    if semester is not None:
        sets += ['semester = ?', 'semester_source = ?', 'semester_note = NULL']; args += [semester, SRC_USER]
    if academic_year is not None:
        sets.append('academic_year = ?'); args.append(academic_year)
    if results_date is not None:
        sets += ['results_date = ?', 'results_date_source = ?']; args += [results_date, SRC_USER]
    if not sets:
        return conn.execute('SELECT 1 FROM files WHERE file_id = ?', (file_id,)).fetchone() is not None
    with conn:
        return conn.execute(f'UPDATE files SET {", ".join(sets)} WHERE file_id = ?', (*args, file_id)).rowcount > 0


# مفاتيح أمر التعديل (الإنكليزية والعربية) ← الحقل
EDIT_KEYS = {'semester': 'semester', 'الدورة': 'semester', 'دورة': 'semester',
             'academic_year': 'academic_year', 'العام': 'academic_year', 'عام': 'academic_year',
             'results_date': 'results_date', 'التاريخ': 'results_date', 'تاريخ': 'results_date',
             'subject': 'subject', 'المادة': 'subject', 'مادة': 'subject',
             'year': 'study_year', 'السنة': 'study_year', 'سنة': 'study_year',
             'term': 'term', 'الفصل': 'term', 'فصل': 'term'}


def parse_edit_args(text):
    """'semester=ثاني عام=2025-2026 subject=اسم مادة بمسافات' ← {'semester': 'ثاني', 'academic_year': ..., 'subject': ...}.
    القيمة تمتد حتى المفتاح التالي (أو الفاصل = أو :). يرفع DBLoadError لمفتاح غير معروف أو تكرار."""
    keys = '|'.join(sorted(map(re.escape, EDIT_KEYS), key=len, reverse=True))
    pat = re.compile(rf'(?:^|\s)({keys})\s*[=:]\s*(.*?)(?=\s+(?:{keys})\s*[=:]|$)', re.S)
    out, pos = {}, 0
    text = (text or '').strip()
    for m in pat.finditer(text):
        if text[pos:m.start()].strip():
            raise DBLoadError(f'نص غير مفهوم: {text[pos:m.start()].strip()}')
        field, value = EDIT_KEYS[m.group(1)], m.group(2).strip()
        if not value:
            raise DBLoadError(f'قيمة فارغة للحقل «{m.group(1)}»')
        if field in out:
            raise DBLoadError(f'الحقل «{m.group(1)}» مكرر')
        out[field] = value
        pos = m.end()
    if text[pos:].strip():
        raise DBLoadError(f'نص غير مفهوم: {text[pos:].strip()}')
    return out


def edit_file(conn, file_id, changes):
    """يعدّل حقول ملف دون حذفه (معاملة واحدة). changes: قاموس من parse_edit_args أو مفاتيحه:
    semester | academic_year | results_date | subject | study_year | term.
    الدورة والتاريخ المعدَّلان يصبح مصدرهما 'user' ويُمسح semester_note. يرجع قائمة وصف التغييرات؛
    يرفع DBLoadError لقيمة غير صالحة أو ملف غير موجود (ولا يُعدَّل شيء)."""
    row = conn.execute('SELECT f.*, s.department_id, s.name AS subject_name, s.study_year, s.term '
                       'FROM files f JOIN subjects s USING (subject_id) WHERE f.file_id = ?', (file_id,)).fetchone()
    if not row:
        raise DBLoadError(f'لا يوجد ملف برقم {file_id}')
    if not changes:
        raise DBLoadError('لا تغييرات')
    sets, args, done = [], [], []
    if 'semester' in changes:
        sem = normalize_semester(changes['semester'])
        if not sem:
            raise DBLoadError('الدورة يجب أن تكون: 1 أو 2 أو 3 (أول، ثاني، تكميلي)')
        sets += ['semester = ?', 'semester_source = ?', 'semester_note = NULL']; args += [sem, SRC_USER]
        done.append(f'الدورة: {SEMESTER_NAMES[row["semester"]]} ← {SEMESTER_NAMES[sem]}')
    if 'academic_year' in changes:
        ay = changes['academic_year'].replace(' ', '')
        m = re.fullmatch(r'(\d{4})-(\d{4})', ay)
        if not m or int(m.group(2)) != int(m.group(1)) + 1:
            raise DBLoadError('العام الدراسي بصيغة 2025-2026')
        sets.append('academic_year = ?'); args.append(ay)
        done.append(f'العام: {row["academic_year"]} ← {ay}')
    if 'results_date' in changes:
        try:
            d = datetime.date.fromisoformat(changes['results_date'].strip())
        except ValueError:
            raise DBLoadError('التاريخ بصيغة 2026-09-17') from None
        sets += ['results_date = ?', 'results_date_source = ?']; args += [d.isoformat(), SRC_USER]
        done.append(f'تاريخ النتائج: {row["results_date"]} ← {d.isoformat()}')
    new_subject = any(k in changes for k in ('subject', 'study_year', 'term'))
    conn.execute('BEGIN IMMEDIATE')
    try:
        if new_subject:
            name = changes.get('subject', row['subject_name'])
            try:
                year = int(changes.get('study_year', row['study_year']))
            except ValueError:
                raise DBLoadError('السنة رقم من 1 إلى 5') from None
            if not 1 <= year <= 5:
                raise DBLoadError('السنة رقم من 1 إلى 5')
            term = row['term']
            if 'term' in changes:
                term = normalize_term(changes['term'])
                if term is None:
                    raise DBLoadError('الفصل: 1 أو 2 (أو الأول/الثاني)')
            sid, _ = _subject_id(conn, row['department_id'], year, term, name, exact_term='term' in changes)
            if sid != row['subject_id']:
                sets.append('subject_id = ?'); args.append(sid)
                done.append(f'المادة: {row["subject_name"]} (س{row["study_year"]}) ← {name} (س{year}'
                            f'{"" if term is None else f", فصل {term}"})')
        if not sets:
            conn.execute('ROLLBACK')
            return ['لا تغيير: القيم نفسها']
        conn.execute(f'UPDATE files SET {", ".join(sets)} WHERE file_id = ?', (*args, file_id))
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    return done


def file_info(conn, file_id):
    return conn.execute(
        'SELECT f.*, s.name AS subject, s.study_year, s.term, d.name AS department, fa.name AS faculty '
        'FROM files f JOIN subjects s USING (subject_id) JOIN departments d USING (department_id) '
        'JOIN faculties fa USING (faculty_id) WHERE f.file_id = ?', (file_id,)).fetchone()


# عرض الدورة في التصدير بالاسم (القاعدة تحفظ الرقم)
SEMESTER_SQL = 'CASE f.semester ' + ' '.join(f"WHEN {k} THEN '{v}'" for k, v in SEMESTER_NAMES.items()) + ' END'


def export_marks_csv(conn, file_ids=None):
    """CSV (UTF-8 مع BOM) لعلامات الملفات المحددة (أو كلها) كتصدير من القاعدة. يرجع BytesIO."""
    q = ('SELECT m.file_id, st.university_id, st.name, m.theory, m.practical, m.total, sub.name AS subject, '
         'sub.study_year, ' + SEMESTER_SQL + ' AS semester, f.academic_year, d.name AS department '
         'FROM marks m JOIN students st USING (student_id) JOIN files f USING (file_id) '
         'JOIN subjects sub USING (subject_id) JOIN departments d ON d.department_id = sub.department_id')
    args = ()
    if file_ids:
        q += f' WHERE m.file_id IN ({",".join("?" * len(file_ids))})'
        args = tuple(file_ids)
    text = io.StringIO()
    w = csv.writer(text)
    w.writerow(['رقم الملف', 'الرقم الجامعي', 'الاسم', 'نظري', 'عملي', 'النهائية', 'المادة', 'السنة', 'الدورة',
                'العام الدراسي', 'القسم'])
    for r in conn.execute(q + ' ORDER BY m.file_id, m.row_in_file', args):
        w.writerow([('' if v is None else v) for v in tuple(r)])
    buf = io.BytesIO(text.getvalue().encode('utf-8-sig'))
    buf.name = 'marks.csv'
    return buf


def search_names(conn, query, department_id=None, limit=5):
    """بحث بالاسم: FTS5 (عبارة متتالية ثم كل الكلمات بأي ترتيب) ثم get_close_matches احتياطاً.
    يرجع [(student_id, الاسم الأساسي)] حتى limit."""
    q = normalize_name(query)
    if not q:
        return []
    words = [w for w in re.split(r'\s+', q) if w]
    esc = lambda w: '"' + w.replace('"', '""') + '"'                     # noqa: E731
    dept_sql, dept_args = (' AND st.department_id = ?', (department_id,)) if department_id else ('', ())
    base = ('SELECT DISTINCT st.student_id, st.name FROM student_names_fts f '
            'JOIN student_names n ON n.name_id = f.rowid JOIN students st ON st.student_id = n.student_id '
            'WHERE student_names_fts MATCH ?' + dept_sql + ' ORDER BY bm25(student_names_fts) LIMIT ?')
    for match in (esc(q), ' AND '.join(esc(w) for w in words)):
        rows = conn.execute(base, (match, *dept_args, limit)).fetchall()
        if rows:
            return [(r['student_id'], r['name']) for r in rows]
    cand = conn.execute('SELECT n.name_norm, st.student_id, st.name FROM student_names n '
                        'JOIN students st USING (student_id)' + (' WHERE st.department_id = ?' if department_id else ''),
                        dept_args).fetchall()
    by_norm = {}
    for r in cand:
        by_norm.setdefault(r['name_norm'], (r['student_id'], r['name']))
    out = []
    for norm in difflib.get_close_matches(q, list(by_norm), n=limit, cutoff=0.8):
        if by_norm[norm] not in out:
            out.append(by_norm[norm])
    return out
