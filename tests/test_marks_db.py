"""اختبارات marks_db (المخطط، التحميل، الحذف، البحث، التصدير). تشغيل: python tests/test_marks_db.py"""
import datetime
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

import marks_db as db
from extractor import build_result
from result_schema import empty_file_meta

TMP = tempfile.mkdtemp()


def make_file(content):
    path = os.path.join(TMP, f'f{abs(hash(content))}.html')
    with open(path, 'w') as f:
        f.write(content)
    return path


def row(i, num, name, th, pr, tot, src='file'):
    return dict(num=num, id_approx=None, id_raw=str(num), name=name, name_note='', damaged=False, theory=th,
                practical=pr, total=tot, total_source=src if tot is not None else None, mark_raw='', page=1,
                seq=None, row_in_file=i)


def result(rows, *, min_id=None, subject='اللسانيات', dept='french', year=2, **meta_kw):
    m = empty_file_meta()
    m.update(subject=subject, dept_csv=dept, study_year=year, **meta_kw)
    return build_result('x.html', rows, m, dept_label='اللغة الفرنسية', min_id=min_id)


def load(conn, res, content, name='a.html', **kw):
    return db.load_result(conn, res, faculty=kw.pop('faculty', 'adab'), path=make_file(content), original_name=name,
                          arrival_date=kw.pop('arrival_date', datetime.date(2026, 9, 20)), **kw)


def test_load_basic():
    conn = db.connect(':memory:')
    res = result([row(1, 1001, 'محمد احمد', 30, 20, 50), row(2, 1002, 'سارة', 'غائب', 7, 'غائب'),
                  row(3, 1003, 'ليلى', 40, None, 40)],
                 academic_year_raw='2025-2026', semester_raw='الدورة الفصلية الثانية', results_date='2026-09-17')
    info = load(conn, res, 'one')
    assert info['rows_loaded'] == 3 and info['results_date_source'] == 'header' and info['semester'] == 2
    assert info['semester_source'] == 'file' and info['academic_year'] == '2025-2026' and info['semester_note'] is None
    marks = {r['university_id']: r for r in conn.execute(
        'SELECT st.university_id, m.* FROM marks m JOIN students st USING (student_id)')}
    assert (marks[1001]['theory'], marks[1001]['practical'], marks[1001]['total'], marks[1001]['status']) == (30, 20, 50, None)
    assert (marks[1002]['theory'], marks[1002]['total'], marks[1002]['status']) == ('غائب', 'غائب', 'غائب')
    assert marks[1003]['practical'] is None and marks[1003]['total'] == 40
    f = db.file_info(conn, info['file_id'])
    assert f['subject'] == 'اللسانيات' and f['department'] == 'اللغة الفرنسية' and f['faculty'] == 'كلية الآداب'
    assert (f['rows_in_file'], f['rows_loaded'], f['rows_skipped']) == (3, 3, 0)


def test_duplicate_file_and_rollback():
    conn = db.connect(':memory:')
    res = result([row(1, 1001, 'أ', 1, None, 1)])
    info = load(conn, res, 'same')
    try:
        load(conn, res, 'same')
        raise AssertionError('expected DuplicateFile')
    except db.DuplicateFile as e:
        assert e.file_id == info['file_id']
    db.AUTO_CREATE_SUBJECTS = False
    try:
        load(conn, result([row(1, 2001, 'ب', 1, None, 1)], subject='مادة جديدة'), 'other')
        raise AssertionError('expected DBLoadError')
    except db.DBLoadError:
        pass
    finally:
        db.AUTO_CREATE_SUBJECTS = True
    assert conn.execute('SELECT count(*) FROM files').fetchone()[0] == 1
    assert conn.execute('SELECT count(*) FROM students WHERE university_id = 2001').fetchone()[0] == 0


def test_students_names_and_min_id():
    conn = db.connect(':memory:')
    load(conn, result([row(1, 1001, 'محمد احمد', 1, None, 1), row(2, 100, 'صغير', 5, None, 5)], min_id=500), 'f1')
    load(conn, result([row(1, 1001, 'محمد أحمد', 2, None, 2)], subject='مادة ثانية'), 'f2')
    load(conn, result([row(1, 1001, 'محمد احمد', 3, None, 3)], subject='مادة ثالثة'), 'f3')
    assert conn.execute('SELECT count(*) FROM students').fetchone()[0] == 1          # 100 أقل من الحد: لا يدخل
    st = conn.execute('SELECT * FROM students').fetchone()
    names = {r['name']: r['cnt'] for r in conn.execute('SELECT * FROM student_names')}
    assert names == {'محمد احمد': 2, 'محمد أحمد': 1} and st['name'] == 'محمد احمد'   # الأكثر تكراراً
    assert conn.execute('SELECT count(*) FROM marks').fetchone()[0] == 3
    f = conn.execute('SELECT rows_skipped, rows_loaded FROM files WHERE file_id = 1').fetchone()
    assert (f['rows_loaded'], f['rows_skipped']) == (1, 1)
    conn.execute('UPDATE students SET name_locked = 1, name = ? WHERE 1', ('اسم مثبّت',))
    load(conn, result([row(1, 1001, 'محمد احمد الكبير', 4, None, 4)], subject='مادة رابعة'), 'f4')
    assert conn.execute('SELECT name FROM students').fetchone()[0] == 'اسم مثبّت'


def test_date_rules():
    conn = db.connect(':memory:')
    # بلا ترويسة: تاريخ وصول الملف (أيلول) ← دورة ثاني افتراضية، والعام (2025-2026)
    i1 = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='م1'), 'a1', arrival_date=datetime.date(2026, 9, 20))
    assert (i1['results_date'], i1['results_date_source'], i1['semester'], i1['semester_source'], i1['academic_year']) == (
        '2026-09-20', 'arrival', 2, 'default', '2025-2026')
    # الوصول في تشرين الأول ← تكميلي؛ وفي شباط ← أول (العام الحالي −1)
    assert load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='م1b'), 'a1b', arrival_date=datetime.date(2026, 10, 5))['semester'] == 3
    i1c = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='م1c'), 'a1c', arrival_date=datetime.date(2027, 2, 3))
    assert (i1c['semester'], i1c['academic_year']) == (1, '2026-2027')
    # دورة مكتوبة تخالف الافتراضي ← تُعتمد المكتوبة مع ملاحظة
    i2 = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='م2', semester_raw='الدورة الفصلية الأولى',
                           results_date='2026-09-17'), 'a2')
    assert i2['semester'] == 1 and i2['semester_source'] == 'file' and 'تخالف دورة وقت وصول الملف' in i2['semester_note'] \
        and i2['semester_note'].endswith('فاعتُمد المكتوب')
    assert i2['results_date_source'] == 'header'
    # كلية يحسم وقت الوصول دورتها (الكهربا): المعتمد دورة الوقت، والمكتوب المخالف ينبَّه عليه، والمطابق لا تنبيه
    e1 = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='ك1', semester_raw='الفصل الدراسي الأول'), 'e1x', faculty='elec')
    assert (e1['semester'], e1['semester_source']) == (2, 'arrival') and 'فاعتُمدت دورة وقت الوصول' in e1['semester_note']
    e2 = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='ك2', semester_raw='الفصل الدراسي الثاني'), 'e2x', faculty='elec')
    assert (e2['semester'], e2['semester_source'], e2['semester_note']) == (2, 'arrival', None)
    # صيغة دورة غير معروفة ← الافتراضي مع ملاحظة
    i3 = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='م3', semester_raw='الدورة الاستثنائية'), 'a3')
    assert i3['semester_source'] == 'default' and 'غير معروفة' in i3['semester_note']
    # العام: صيغ مختلفة من الكليات تتوحّد (مقلوب، سنة مفردة)
    for k, (raw, want) in enumerate([('2026-2025', '2025-2026'), ('٢٠٢٦', '2025-2026'), ('2024-2025', '2024-2025')]):
        i = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject=f'ع{k}', academic_year_raw=raw), f'ay{k}')
        assert i['academic_year'] == want, (raw, i['academic_year'])


def test_delete_update_subject_term():
    conn = db.connect(':memory:')
    i1 = load(conn, result([row(1, 1001, 'أ', 1, None, 1), row(2, 1002, 'ب', 2, None, 2)]), 'd1')
    assert db.update_file(conn, i1['file_id'], semester=3, results_date='2026-10-01')
    f = db.file_info(conn, i1['file_id'])
    assert (f['semester'], f['semester_source'], f['results_date_source']) == (3, 'user', 'user')
    assert db.delete_file(conn, i1['file_id']) == 2
    assert conn.execute('SELECT count(*) FROM marks').fetchone()[0] == 0 and db.delete_file(conn, 999) is None
    # الفصل: المادة المسجَّلة هي المرجع؛ فصل الملف المخالف لا ينشئ مادة جديدة (ملاحظة فقط)
    load(conn, result([row(1, 5, 'أ', 1, None, 1)], subject='ماده'), 't1')
    load(conn, result([row(1, 5, 'أ', 1, None, 2)], subject='ماده', term_raw='الفصل الأول'), 't2')
    i3 = load(conn, result([row(1, 5, 'أ', 1, None, 3)], subject='ماده', term_raw='الفصل الثاني'), 't3')
    assert [r['term'] for r in conn.execute('SELECT term FROM subjects WHERE name = ?', ('ماده',))] == [None]


def test_subjects_seeding():
    conn = db.connect(':memory:')
    sid, created = db.add_subject(conn, 'adab', 'french', 2, 'اللسانيات العامة 2', term=1, department_name='اللغة الفرنسية')
    assert created and db.add_subject(conn, 'adab', 'french', 2, 'اللسانيات العامه 2', term=1) == (sid, False)
    sid2, created2 = db.add_subject(conn, 'adab', 'french', 2, 'مادة بلا فصل')
    assert created2 and conn.execute('SELECT term FROM subjects WHERE subject_id = ?', (sid2,)).fetchone()[0] is None
    res = db.import_subjects(conn, [
        {'faculty': 'adab', 'department_code': 'french', 'study_year': '3', 'term': 'الثاني', 'name': 'مادة ثالثة'},
        {'faculty': 'adab', 'department_code': 'french', 'study_year': '2', 'term': '1', 'name': 'اللسانيات العامة 2'},
        {'faculty': 'elec', 'department_code': 'medical_electronics', 'department_name': 'نظم', 'study_year': '9', 'name': 'س'},
        {'faculty': 'elec', 'department_code': 'medical_electronics', 'study_year': '4', 'term': 'صيفي', 'name': 'س'},
        {'faculty': '', 'department_code': 'x', 'study_year': '1', 'name': 'س'},
        {'faculty': 'elec', 'department_code': 'medical_electronics', 'study_year': '4', 'name': 'نظم التحكم'}])
    assert (res['added'], res['existing'], [e[0] for e in res['errors']]) == (2, 1, [3, 4, 5]), res
    # الملف يرتبط بالمادة المسجَّلة مسبقاً رغم اختلاف الإملاء، ويحترم الفصل المسجَّل
    n_before = conn.execute('SELECT count(*) FROM subjects').fetchone()[0]
    info = load(conn, result([row(1, 1, 'أ', 1, None, 1)], subject='اللسانيات العامه 2', term_raw='الفصل الثاني'), 'sd1')
    assert conn.execute('SELECT count(*) FROM subjects').fetchone()[0] == n_before
    f = db.file_info(conn, info['file_id'])
    assert (f['subject'], f['term']) == ('اللسانيات العامة 2', 1)                      # الاسم والفصل المسجَّلان
    import json
    assert 'يخالف المسجَّل' in json.loads(f['warnings_json'])['issues'][0]['reason']
    # مادة غير مسجَّلة: تُنشأ من الملف (أو يفشل التحميل في الوضع الصارم)
    db.AUTO_CREATE_SUBJECTS = False
    try:
        load(conn, result([row(1, 2, 'ب', 1, None, 1)], subject='مادة غير مسجلة'), 'sd2')
        raise AssertionError('strict')
    except db.DBLoadError:
        pass
    finally:
        db.AUTO_CREATE_SUBJECTS = True
    load(conn, result([row(1, 2, 'ب', 1, None, 1)], subject='مادة غير مسجلة', term_raw='الفصل الأول'), 'sd3')
    assert conn.execute("SELECT term FROM subjects WHERE name = 'مادة غير مسجلة'").fetchone()[0] == 1
    # الحالات النصية تُخزَّن موحَّدة
    load(conn, result([row(1, 3, 'ج', 'غياب', None, 'غياب')], subject='موحّدة'), 'sd4')
    m = conn.execute("SELECT theory, total, status FROM marks WHERE student_id = (SELECT student_id FROM students WHERE university_id = 3)").fetchone()
    assert tuple(m) == ('غائب', 'غائب', 'غائب')


def test_search_and_export():
    conn = db.connect(':memory:')
    load(conn, result([row(1, 1001, 'محمد أحمد بن ابراهيم', 1, None, 1), row(2, 1002, 'سارة خالد', 2, 'بديل', 2)]), 's1')
    assert db.normalize_name('الأحمدُ  إبراهيمة') == 'الاحمد ابراهيمه'
    assert [n for _, n in db.search_names(conn, 'محمد احمد')] == ['محمد أحمد بن ابراهيم']        # عبارة متتالية
    assert [n for _, n in db.search_names(conn, 'ابراهيم محمد')] == ['محمد أحمد بن ابراهيم']     # أي ترتيب
    assert [n for _, n in db.search_names(conn, 'ساره خالد')] == ['سارة خالد']                    # تطبيع التاء
    assert [n for _, n in db.search_names(conn, 'سارة خالدد')] == ['سارة خالد']                   # تقريب إملائي
    assert db.search_names(conn, 'لا أحد') == []
    text = db.export_marks_csv(conn).getvalue().decode('utf-8-sig')
    lines = text.strip().splitlines()
    assert len(lines) == 3 and 'بديل' in lines[2] and ',ثاني,' in lines[1] and lines[1].startswith('1,1001,محمد أحمد بن ابراهيم,1,,1,')


def test_edit_file():
    conn = db.connect(':memory:')
    i1 = load(conn, result([row(1, 1001, 'أ', 1, None, 1)], subject='م1', semester_raw='الدورة الفصلية الأولى',
                           results_date='2026-09-17'), 'e1')
    p = db.parse_edit_args('semester=الثانية عام=2025-2026 subject=اسم مادة جديد بمسافات سنة=3 فصل=الأول')
    assert p == {'semester': 'الثانية', 'academic_year': '2025-2026', 'subject': 'اسم مادة جديد بمسافات',
                 'study_year': '3', 'term': 'الأول'}, p
    assert db.parse_edit_args('الدورة: تكميلي تاريخ=2026-10-01') == {'semester': 'تكميلي', 'results_date': '2026-10-01'}
    for bad in ('x=1', 'semester=', 'semester=ثاني semester=أول', 'كلام semester=ثاني'):
        try:
            db.parse_edit_args(bad)
            raise AssertionError(bad)
        except db.DBLoadError:
            pass
    done = db.edit_file(conn, i1['file_id'], p)
    assert len(done) == 3 and any('المادة' in d for d in done)
    f = db.file_info(conn, i1['file_id'])
    assert (f['semester'], f['semester_source'], f['semester_note'], f['subject'], f['study_year'], f['term']) == (
        2, 'user', None, 'اسم مادة جديد بمسافات', 3, 1)
    assert db.edit_file(conn, i1['file_id'], {'results_date': '2026-10-01'}) and \
        db.file_info(conn, i1['file_id'])['results_date_source'] == 'user'
    assert db.edit_file(conn, i1['file_id'], {'subject': 'اسم مادة جديد بمسافات'}) == ['لا تغيير: القيم نفسها']
    assert db.edit_file(conn, i1['file_id'], {'semester': 'ثاني'}) == ['الدورة: ثاني ← ثاني']      # تأكيد يدوي (المصدر user)
    for bad in ({'semester': 'ربيعي'}, {'academic_year': '2025-2027'}, {'results_date': '2026/10/01'},
                {'study_year': '9'}, {'term': '3'}, {}):
        try:
            db.edit_file(conn, i1['file_id'], bad)
            raise AssertionError(bad)
        except db.DBLoadError:
            pass
    try:
        db.edit_file(conn, 999, {'semester': 'أول'})
        raise AssertionError('missing file')
    except db.DBLoadError:
        pass
    assert db.file_info(conn, i1['file_id'])['results_date'] == '2026-10-01'            # الفشل لا يعدّل شيئاً
    db.AUTO_CREATE_SUBJECTS = False
    try:
        db.edit_file(conn, i1['file_id'], {'subject': 'غير موجودة'})
        raise AssertionError('strict subjects')
    except db.DBLoadError:
        pass
    finally:
        db.AUTO_CREATE_SUBJECTS = True
    assert db.file_info(conn, i1['file_id'])['subject'] == 'اسم مادة جديد بمسافات'


if __name__ == '__main__':
    fns = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    for f in fns:
        f()
        print('ok  ', f.__name__)
    print(f'{len(fns)} tests passed')
