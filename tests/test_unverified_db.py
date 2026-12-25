"""اختبارات unverified_db (قاعدة الطلاب غير الموثوقين). تشغيل: python tests/test_unverified_db.py"""
import datetime
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

import marks_db
import unverified_db as unv
from extractor import build_result
from marks_output import register_result
from result_schema import empty_file_meta

TMP = tempfile.mkdtemp()


def make_file(content):
    path = os.path.join(TMP, f'u{abs(hash(content))}.pdf')
    with open(path, 'w') as f:
        f.write(content)
    return path


def row(i, num, name, th, pr, tot, **kw):
    r = dict(num=num, id_approx=None, id_raw='' if num is None else str(num), name=name, name_note='', damaged=False,
             theory=th, practical=pr, total=tot, total_source='file' if tot is not None else None, mark_raw='',
             page=2, seq=i, row_in_file=i)
    r.update(kw)
    return r


def sample(min_id=500, **meta_kw):
    rows = [row(1, 1001, 'موثوق', 30, 20, 50),
            row(2, None, 'بلا رقم', 40, None, 40, id_raw='####'),
            row(3, None, 'تقريبي', 10, 5, 15, id_raw='7E+06', id_approx=7_000_000),
            row(4, 2001, 'مكرر أول', 60, None, 60), row(5, 2001, 'شخص آخر تماما', 61, None, 61),
            row(6, 450, 'صغير', 30, 5, 35),
            row(7, 3001, 'بلا علامة', None, None, None, mark_raw='؟'),
            row(8, 3002, 'ناجح فقط', 'ناجح', None, 'ناجح'),
            row(9, None, '', None, None, 70, id_raw='x'),                  # بلا رقم وبلا اسم: متخطّى برقم غير صالح
            row(10, 4001, '', None, None, None)]                          # اسم وعلامة فارغان: تقرير فقط
    m = empty_file_meta()
    m.update(subject='نظم', dept_csv='medical_electronics', study_year=4, term_raw='الفصل الأول', semester_raw='الدورة الفصلية الثانية',
             academic_year_raw='2025-2026', results_date='2026-09-17', **meta_kw)
    return build_result('x.pdf', rows, m, dept_label='نظم إلكترونية', min_id=min_id)


def test_collect_and_load():
    res = sample()
    conn = unv.connect(':memory:')
    info = unv.load_result(conn, res, faculty='elec', path=make_file('a'), original_name='نظم.pdf', uploaded_by=7,
                           main_file_id=42, arrival_date=datetime.date(2026, 9, 20))
    assert info['unknown'] == 6 and info['unmarked'] == 2
    f = conn.execute('SELECT * FROM files').fetchone()
    assert (f['main_file_id'], f['faculty'], f['faculty_name'], f['department_code'], f['department_name'], f['subject'],
            f['study_year'], f['term'], f['academic_year'], f['semester'], f['semester_source'], f['results_date'],
            f['results_date_source'], f['uploaded_by'], f['min_id'], f['rows_in_file']) == (
        42, 'elec', 'كلية الهندسة الكهربائية والإلكترونية', 'medical_electronics', 'نظم إلكترونية', 'نظم', 4, 1, '2025-2026', 2,
        'arrival', '2026-09-17', 'header', 7, 500, 10)
    reasons = sorted((r['reason'], r['name']) for r in conn.execute('SELECT * FROM unknown_ids'))
    from marks_output import R_APPROX, R_DUP, R_LT_MIN, R_NO_ID
    assert reasons == sorted([(R_NO_ID, 'بلا رقم'), (R_APPROX, 'تقريبي'), (R_DUP, 'مكرر أول'), (R_DUP, 'شخص آخر تماما'),
                              (R_LT_MIN, 'صغير'), (R_NO_ID, '')]), reasons
    r = conn.execute("SELECT * FROM unknown_ids WHERE name = 'تقريبي'").fetchone()
    assert (r['id_raw'], r['id_approx'], r['university_id'], r['theory'], r['practical'], r['total'], r['page'], r['seq'],
            r['row_in_file'], r['review_status']) == ('7E+06', 7000000, None, 10, 5, 15, 2, 3, 3, 'pending')
    r = conn.execute("SELECT * FROM unknown_ids WHERE name = 'صغير'").fetchone()
    assert (r['reason'], r['university_id'], r['id_raw'], r['theory'], r['practical'], r['total']) == (R_LT_MIN, 450, '450', 30, 5, 35)
    r = conn.execute("SELECT * FROM unknown_ids WHERE name = 'بلا رقم'").fetchone()
    assert r['id_raw'] == '####' and 'غير صالح' in r['notes'] and r['university_id'] is None
    um = {r['university_id']: r for r in conn.execute('SELECT * FROM unmarked')}
    assert um[3001]['total'] is None and um[3001]['notes'] == 'نص غير مقروء: ؟'
    assert (um[3002]['total'], um[3002]['theory'], um[3002]['notes']) == ('ناجح', 'ناجح', 'نص الملف: ناجح')


def test_matches_csv_outputs():
    """نفس الصفوف التي تذهب إلى unknown_ids.csv وunmarked.csv تذهب إلى هذه القاعدة (عدداً وسبباً)."""
    res = sample()
    marks, failed, unknown, unmarked = {}, [], [], []
    register_result(res, marks, failed, unknown, unmarked)
    conn = unv.connect(':memory:')
    unv.load_result(conn, res, faculty='elec', path=make_file('b'), original_name='n.pdf')
    assert conn.execute('SELECT count(*) FROM unknown_ids').fetchone()[0] == len(unknown)
    assert conn.execute('SELECT count(*) FROM unmarked').fetchone()[0] == len(unmarked)
    assert sorted(u['reason'] for u in unknown) == sorted(r['reason'] for r in conn.execute('SELECT reason FROM unknown_ids'))


def test_none_duplicate_and_errors():
    conn = unv.connect(':memory:')
    clean = build_result('x.pdf', [row(1, 1001, 'أ', 1, None, 1)], dict(empty_file_meta(), subject='م', dept_csv='electric_drives', study_year=1))
    assert unv.load_result(conn, clean, faculty='adab', path=make_file('c'), original_name='c.pdf') is None
    res = sample()
    unv.load_result(conn, res, faculty='elec', path=make_file('d'), original_name='d.pdf')
    try:
        unv.load_result(conn, res, faculty='elec', path=make_file('d'), original_name='d.pdf')
        raise AssertionError('expected DuplicateFile')
    except marks_db.DuplicateFile as e:
        assert e.file_id == 1
    bad = sample()
    bad['file_meta'] = dict(bad['file_meta'], subject='')
    try:
        unv.load_result(conn, bad, faculty='elec', path=make_file('e'), original_name='e.pdf')
        raise AssertionError('expected DBLoadError')
    except marks_db.DBLoadError:
        pass
    assert conn.execute('SELECT count(*) FROM files').fetchone()[0] == 1


def test_delete_sync_export_counts():
    conn = unv.connect(':memory:')
    i1 = unv.load_result(conn, sample(), faculty='elec', path=make_file('f'), original_name='f.pdf', main_file_id=5)
    unv.load_result(conn, sample(), faculty='elec', path=make_file('g'), original_name='g.pdf', main_file_id=6)
    c = unv.counts(conn)
    assert (c['files'], c['unknown_ids'], c['unmarked'], c['pending_unknown_ids']) == (2, 12, 4, 12)
    conn.execute("UPDATE unknown_ids SET review_status = 'resolved', assigned_university_id = 999 WHERE name = 'بلا رقم'")
    assert unv.counts(conn)['pending_unknown_ids'] == 10
    # مزامنة تعديل الملف الرئيسي
    main = marks_db.connect(':memory:')
    res = sample()
    mi = marks_db.load_result(main, res, faculty='elec', path=make_file('f'), original_name='f.pdf')
    marks_db.edit_file(main, mi['file_id'], {'semester': 'تكميلي', 'results_date': '2026-10-01'})
    assert unv.sync_from_main(conn, 5, marks_db.file_info(main, mi['file_id'])) == 1
    f = conn.execute('SELECT semester, semester_source, results_date FROM files WHERE main_file_id = 5').fetchone()
    assert tuple(f) == (3, 'user', '2026-10-01')
    # تصدير
    text = unv.export_csv(conn, 'unmarked', file_id=i1['file_id']).getvalue().decode('utf-8-sig').strip().splitlines()
    assert len(text) == 3 and 'ناجح' in text[2] + text[1]
    pend = unv.export_csv(conn, 'unknown_ids', pending_only=True).getvalue().decode('utf-8-sig').strip().splitlines()
    assert len(pend) == 1 + 10
    try:
        unv.export_csv(conn, 'x')
        raise AssertionError('category')
    except marks_db.DBLoadError:
        pass
    # حذف
    assert unv.delete_for_main_file(conn, 5) == 8
    assert unv.counts(conn)['files'] == 1 and unv.delete_file(conn, 999) is None
    assert unv.counts(conn)['unknown_ids'] == 6


if __name__ == '__main__':
    fns = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    for f in fns:
        f()
        print('ok  ', f.__name__)
    print(f'{len(fns)} tests passed')
