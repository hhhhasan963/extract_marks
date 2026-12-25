"""
unverified_db.py
----------------
قاعدة بيانات منفصلة (ملف SQLite مستقل) للطلاب غير الموثوقين، بجدول لكل فئة:

    files ← unknown_ids   (رقم غير موثوق: بلا رقم، رقم تقريبي، رقم مكرر لم يُدمج، رقم أقل من الحد الأدنى)
          ← unmarked      (رقمه سليم وبلا علامة: فارغة، أو نص «ليس علامة» كـ«ناجح/راسب/غير محدد»)

كل صف يحمل كل بيانات الصف في الملف (الرقم الخام والتقريبي، الاسم وملاحظته، نظري/عملي/نهائية، الصفحة، التسلسل، ترتيب
الصف) وكل ملف يحمل بيانات الملف نفسها التي في قاعدة العلامات الرئيسية (الكلية والقسم والمادة والسنة والفصل والعام
والدورة وتاريخ النتائج مع مصادرها)، لتُضاف لاحقاً إلى القاعدة الرئيسية بعد حلّ الرقم (مطابقة بالاسم أو مراجعة يدوية).
`review_status` و`assigned_university_id` و`review_note` لتتبّع المراجعة.

لا يعتمد على أي جدول في marks.db؛ يستورد من marks_db أدوات التواريخ والبصمة فقط.
"""
import csv
import io
import json
import os
import sqlite3

from marks_db import (DBLoadError, DuplicateFile, FACULTY_NAMES, SEMESTER_SQL, file_sha256, resolve_file_dates)
from marks_output import R_APPROX, R_DUP, R_LT_MIN, R_NO_ID

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    file_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256              TEXT NOT NULL UNIQUE,
    original_name       TEXT NOT NULL,
    source_type         TEXT NOT NULL CHECK (source_type IN ('pdf', 'html')),
    main_file_id        INTEGER,
    faculty             TEXT NOT NULL,
    faculty_name        TEXT NOT NULL,
    department_code     TEXT NOT NULL,
    department_name     TEXT NOT NULL,
    subject             TEXT NOT NULL,
    study_year          INTEGER NOT NULL,
    term                INTEGER CHECK (term IN (1, 2)),
    academic_year       TEXT NOT NULL,
    semester            INTEGER NOT NULL CHECK (semester IN (1, 2, 3)),
    semester_source     TEXT NOT NULL,
    semester_note       TEXT,
    results_date        TEXT NOT NULL,
    results_date_source TEXT NOT NULL,
    uploaded_by         INTEGER,
    min_id              INTEGER,
    rows_in_file        INTEGER NOT NULL,
    unknown_count       INTEGER NOT NULL,
    unmarked_count      INTEGER NOT NULL,
    warnings_json       TEXT
);
CREATE INDEX IF NOT EXISTS ix_unv_files_main ON files (main_file_id);

CREATE TABLE IF NOT EXISTS unknown_ids (
    id                     INTEGER PRIMARY KEY,
    file_id                INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    reason                 TEXT NOT NULL,
    notes                  TEXT,
    id_raw                 TEXT,
    id_approx              INTEGER,
    university_id          INTEGER,
    name                   TEXT,
    name_note              TEXT,
    theory, practical, total,
    total_source           TEXT,
    page                   INTEGER,
    seq                    INTEGER,
    row_in_file            INTEGER,
    review_status          TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'resolved', 'rejected')),
    assigned_university_id INTEGER,
    review_note            TEXT
);
CREATE INDEX IF NOT EXISTS ix_unknown_file ON unknown_ids (file_id);
CREATE INDEX IF NOT EXISTS ix_unknown_status ON unknown_ids (review_status);

CREATE TABLE IF NOT EXISTS unmarked (
    id            INTEGER PRIMARY KEY,
    file_id       INTEGER NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    university_id INTEGER NOT NULL,
    name          TEXT,
    name_note     TEXT,
    notes         TEXT,
    theory, practical, total,
    total_source  TEXT,
    page          INTEGER,
    seq           INTEGER,
    row_in_file   INTEGER,
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'resolved', 'rejected')),
    review_note   TEXT
);
CREATE INDEX IF NOT EXISTS ix_unmarked_file ON unmarked (file_id);
CREATE INDEX IF NOT EXISTS ix_unmarked_status ON unmarked (review_status);
"""

CATEGORIES = ('unknown_ids', 'unmarked')


def connect(path):
    """اتصال جاهز (مفاتيح أجنبية، WAL) مع إنشاء المخطط إن لم يوجد. استعمل اتصالاً لكل مهمة."""
    if path != ':memory:':
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    if path != ':memory:':
        conn.execute('PRAGMA journal_mode = WAL')
    conn.executescript(SCHEMA)
    return conn


def _common(r):
    return (r.get('name'), r.get('name_note') or '', r.get('theory'), r.get('practical'), r.get('total'),
            r.get('total_source'), r.get('page'), r.get('seq'), r.get('row_in_file'))


def collect_rows(result):
    """(unknown_rows, unmarked_rows) من النتيجة الموحّدة؛ كل عنصر (reason, notes, صف كامل) أو صف كامل.
    الفئات بالقواعد نفسها التي يسجَّل بها unknown_ids.csv: بلا رقم، تقريبي، مكرر (وأقل من الحد يسبق مكرراً)،
    وأقل من الحد الأدنى، وصفوف تالفة رقمها غير صالح؛ والطلاب بلا علامة."""
    min_id = result['min_id']
    unknown = []
    for r in result['unnumbered']:
        unknown.append((R_NO_ID, r['where'], r))
    for r in result['approx']:
        unknown.append((R_APPROX, '', r))
    for d in result['duplicates']:
        if min_id is not None and d['num'] < min_id:
            unknown.append((R_LT_MIN, f"ومكرر: {d['notes']}", d))
        else:
            unknown.append((R_DUP, d['notes'], d))
    for r in result['records']:
        if min_id is not None and r['num'] < min_id:
            unknown.append((R_LT_MIN, '', dict(r, id_raw=str(r['num']), id_approx=None)))
    for r in result['skipped']:
        if r['reason'] == 'رقم امتحاني غير صالح':
            unknown.append((R_NO_ID, r['reason'], r))
    return unknown, list(result['unmarked'])


def load_result(conn, result, *, faculty, path, original_name, uploaded_by=None, arrival_date=None,
                main_file_id=None, default_academic_year=None, default_semester=None, semester_pref=None,
                save_semester_note=True):
    """يخزّن الصفوف غير الموثوقة لملف (إن وُجدت) في معاملة واحدة. يرجع {'file_id', 'unknown', 'unmarked', ...}
    أو None إن لم يكن في الملف صف غير موثوق. يرفع DuplicateFile إن كانت بصمة الملف مخزَّنة هنا،
    وDBLoadError لسبب يمنع التخزين."""
    import datetime
    unknown, unmarked = collect_rows(result)
    if not unknown and not unmarked:
        return None
    meta = result['file_meta']
    if not meta.get('subject') or not meta.get('dept_csv'):
        raise DBLoadError('لا مادة/قسم معروفان لهذا الملف')
    try:
        study_year = int(result.get('mark_year') or meta.get('study_year'))
    except (TypeError, ValueError):
        raise DBLoadError('سنة المادة غير معروفة') from None
    arrival_date = arrival_date or datetime.date.today()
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
        warnings = [{'reason': i['reason'], 'details': i.get('details', [])} for i in result['issues']]
        file_id = conn.execute(
            'INSERT INTO files (sha256, original_name, source_type, main_file_id, faculty, faculty_name, '
            'department_code, department_name, subject, study_year, term, academic_year, semester, semester_source, '
            'semester_note, results_date, results_date_source, uploaded_by, min_id, rows_in_file, unknown_count, '
            'unmarked_count, warnings_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (sha, original_name, source_type, main_file_id, faculty, FACULTY_NAMES.get(faculty, faculty),
             meta['dept_csv'], result.get('dept_label') or meta['dept_csv'], meta['subject'], study_year,
             meta.get('term'), academic_year, sem, ssrc, snote if save_semester_note else None, rdate, rsrc, uploaded_by, result['min_id'],
             result['file_counts']['rows_in_file'], len(unknown), len(unmarked),
             json.dumps(warnings, ensure_ascii=False))).lastrowid
        conn.executemany(
            'INSERT INTO unknown_ids (file_id, reason, notes, id_raw, id_approx, university_id, name, name_note, '
            'theory, practical, total, total_source, page, seq, row_in_file) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            [(file_id, reason, notes or None, r.get('id_raw') or None, r.get('id_approx'), r.get('num'),
              *_common(r)) for reason, notes, r in unknown])
        conn.executemany(
            'INSERT INTO unmarked (file_id, university_id, notes, name, name_note, theory, practical, total, '
            'total_source, page, seq, row_in_file) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            [(file_id, r['num'], r.get('notes') or None, *_common(r)) for r in unmarked])
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'file_id': file_id, 'unknown': len(unknown), 'unmarked': len(unmarked), 'academic_year': academic_year,
            'semester': sem, 'semester_note': snote, 'results_date': rdate}


def delete_file(conn, file_id):
    """يحذف ملفاً وصفوفه غير الموثوقة. يرجع عدد الصفوف المحذوفة أو None إن لم يوجد."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        n = sum(conn.execute(f'SELECT count(*) FROM {t} WHERE file_id = ?', (file_id,)).fetchone()[0]
                for t in CATEGORIES)
        deleted = conn.execute('DELETE FROM files WHERE file_id = ?', (file_id,)).rowcount
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return n if deleted else None


def delete_for_main_file(conn, main_file_id):
    """يحذف ملفات هذه القاعدة المرتبطة بملف في قاعدة العلامات الرئيسية. يرجع عدد الصفوف المحذوفة."""
    ids = [r['file_id'] for r in conn.execute('SELECT file_id FROM files WHERE main_file_id = ?', (main_file_id,))]
    return sum((delete_file(conn, i) or 0) for i in ids)


def sync_from_main(conn, main_file_id, info):
    """ينسخ بيانات الملف المعدَّلة في القاعدة الرئيسية (marks_db.file_info) إلى ملفات هذه القاعدة المرتبطة بها."""
    with conn:
        return conn.execute(
            'UPDATE files SET subject = ?, study_year = ?, term = ?, academic_year = ?, semester = ?, '
            'semester_source = ?, semester_note = ?, results_date = ?, results_date_source = ? WHERE main_file_id = ?',
            (info['subject'], info['study_year'], info['term'], info['academic_year'], info['semester'],
             info['semester_source'], info['semester_note'], info['results_date'], info['results_date_source'],
             main_file_id)).rowcount


def counts(conn):
    """{'files', 'unknown_ids', 'unmarked', 'pending_unknown_ids', 'pending_unmarked'}"""
    out = {'files': conn.execute('SELECT count(*) FROM files').fetchone()[0]}
    for t in CATEGORIES:
        out[t] = conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
        out[f'pending_{t}'] = conn.execute(f"SELECT count(*) FROM {t} WHERE review_status = 'pending'").fetchone()[0]
    return out


_EXPORT = {
    'unknown_ids': ('SELECT u.file_id, f.original_name, f.subject, f.study_year, f.academic_year, ' + SEMESTER_SQL + ' AS semester, '
                    'u.reason, u.id_raw, u.id_approx, u.university_id, u.name, u.theory, u.practical, u.total, '
                    'u.notes, u.review_status, u.assigned_university_id FROM unknown_ids u JOIN files f USING (file_id)',
                    ['رقم الملف', 'اسم الملف', 'المادة', 'السنة', 'العام', 'الدورة', 'السبب', 'الرقم الخام',
                     'الرقم التقريبي', 'الرقم', 'الاسم', 'نظري', 'عملي', 'النهائية', 'ملاحظات', 'المراجعة',
                     'الرقم المعتمد']),
    'unmarked': ('SELECT u.file_id, f.original_name, f.subject, f.study_year, f.academic_year, ' + SEMESTER_SQL + ' AS semester, '
                 'u.university_id, u.name, u.theory, u.practical, u.total, u.notes, u.review_status '
                 'FROM unmarked u JOIN files f USING (file_id)',
                 ['رقم الملف', 'اسم الملف', 'المادة', 'السنة', 'العام', 'الدورة', 'الرقم', 'الاسم', 'نظري', 'عملي',
                  'النهائية', 'ملاحظات', 'المراجعة']),
}


def export_csv(conn, category, file_id=None, pending_only=False):
    """CSV (UTF-8 مع BOM) لفئة ('unknown_ids' | 'unmarked') كلها أو لملف محدد. يرجع BytesIO."""
    if category not in _EXPORT:
        raise DBLoadError(f'الفئة: {" أو ".join(CATEGORIES)}')
    q, header = _EXPORT[category]
    conds, args = [], []
    if file_id is not None:
        conds.append('u.file_id = ?'); args.append(file_id)
    if pending_only:
        conds.append("u.review_status = 'pending'")
    if conds:
        q += ' WHERE ' + ' AND '.join(conds)
    text = io.StringIO()
    w = csv.writer(text)
    w.writerow(header)
    for r in conn.execute(q + ' ORDER BY u.file_id, u.row_in_file, u.id', args):
        w.writerow([('' if v is None else v) for v in tuple(r)])
    buf = io.BytesIO(text.getvalue().encode('utf-8-sig'))
    buf.name = f'{category}.csv'
    return buf
