"""اختبار نقاط الدخول (process_*) لكل معالج بقارئ مُحاكى: القارئ ← المستخرج ← marks_output. تشغيل: python tests/test_entry_points.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

import adab_processor
import civil_processor
import elec_processor
from marks_output import register_result
from result_schema import empty_file_meta
from validate_reader_output import validate


def row(i, num, name, th, pr, tot, src='file', **kw):
    r = dict(num=num, id_approx=None, id_raw='' if num is None else str(num), name=name, name_note='', damaged=False,
             theory=th, practical=pr, total=tot, total_source=src if tot is not None else None, mark_raw='',
             page=1, seq=None, row_in_file=i)
    r.update(kw)
    return r


def register(res):
    marks, failed, unknown = {}, [], []
    register_result(res, marks, failed, unknown, [])
    return marks, failed, unknown


def test_elec():
    meta = empty_file_meta()
    meta.update(subject='نظم', dept_csv='medical_electronics', study_year=4, academic_year_raw='2026-2025',
                semester_raw='الفصل الدراسي الثاني', evidence={'study_year': 'x', 'subject_raw': 'x',
                                                                'academic_year_raw': 'x', 'semester_raw': 'x'})
    meta['subject_raw'] = 'نظم'
    rows = [row(1, 213138, 'أحمد', 40, 25, 65), row(2, 213139, 'سارة', 'غياب', 7, 'غياب'),
            row(3, 213140, 'ليلى', 'تنزيل عام سابق تنزيل عام سابق', 'تنزيل عام سابق تنزيل عام سابق',
                'تنزيل عام سابق تنزيل عام سابق'),
            row(4, 213141, 'عمر', 50, None, 50), row(5, 450, 'صغير', 30, 5, 35)]
    errs, _ = validate(rows, meta, expect=('academic_year_raw', 'semester_raw'))
    assert not errs, errs
    elec_processor._read_pdf = lambda p: (rows, meta, None)
    res = elec_processor.process_elec('/tmp/x.pdf')
    recs = {r['num']: r for r in res['records']}
    assert recs[213139]['total'] == 'غائب' and recs[213139]['theory'] == 'غائب' and recs[213139]['practical'] == 7
    assert recs[213140]['total'] == 'تنزيل عام سابق' and recs[213140]['practical'] == 'تنزيل عام سابق'
    assert recs[213141]['practical'] is None and recs[213141]['total'] == 50
    assert res['file_meta']['semester'] == 2 and res['file_meta']['academic_year'] == '2025-2026'
    assert res['year'] == '4' and res['dept_label'] == 'medical_electronics' and res['min_id'] == 500
    marks, failed, unknown = register(res)
    assert any(u['reason'] == 'رقم أقل من 500' for u in unknown)
    elec_processor._read_pdf = lambda p: ([], None, 'ملف حملة')
    assert not elec_processor.process_elec('/tmp/y.pdf')['issues']                    # ملف الحملة صامت
    elec_processor._read_pdf = lambda p: ([], None, 'خطأ ما')
    assert elec_processor.process_elec('/tmp/y.pdf')['issues'][0]['reason'] == 'خطأ ما'


def test_adab_pdf():
    subs = adab_processor.load_subs_data()
    rows = [row(1, 15331, 'احمد', 20, 8, 28, 'computed_sum'), row(2, 15332, 'سارة', 30, 'غائب', 'غائب'),
            row(3, 450, 'صغير', 30, 5, 35, 'computed_sum')]
    adab_processor.extract_students = lambda p: rows
    path = '/tmp/س2 فر لسانيات عامة2.pdf'
    r_, meta, issues = adab_processor.read_pdf_adab(path, subs)
    errs, _ = validate(r_, meta)
    assert not errs, errs
    res = adab_processor.process_pdf_adab(path, subs)
    assert res['year'] == '2' and res['mark_year'] == '3' and all(x['year'] == '3' for x in res['records'])
    assert res['dept_label'] == 'اللغة الفرنسية' and res['min_id'] == 500
    assert not adab_processor.process_pdf_adab('/tmp/xx.pdf', subs)['ok']


def test_civil():
    def fake_any(pdf_path, suspects=None, locations=None, diagnostics=None, details=None, rows_out=None):
        base = dict(subject='خرسانة 3', year='4', dept='civil_general', page=1, id_raw='')
        rows_out += [
            dict(base, num=1001, id_raw='1001', name='أحمد', damaged=False, mark=50, mark_raw='50', seq=1, theory=40, practical=10),
            dict(base, num=1002, id_raw='1002', name='سارة', damaged=False, mark='محروم', mark_raw='', seq=2, theory='غائب', practical=None),
            dict(base, num=1002, id_raw='1002', name='سارة', damaged=False, mark=None, mark_raw='', seq=3, theory=None, practical=None),
            dict(base, num=1003, id_raw='1003', name='لغة', damaged=True, mark=60, mark_raw='60', seq=4, theory=None, practical=None),
        ]
        suspects.append((1003, 'لغة'))
        diagnostics['format'] = 1
        return [], None
    civil_processor.process_pdf_civil_any = fake_any
    civil_processor.report_registered_count_any = lambda p: 4
    res = civil_processor.process_civil('/tmp/fake.pdf')
    assert [(r['num'], r['total']) for r in res['records']] == [(1001, 50), (1002, 'محروم'), (1003, 60)]
    assert res['merged_count'] == 1 and res['suspects'] == [(1003, 'لغة')] and res['enrolled_count'] == 4
    assert res['dept_label'] == 'الهندسة المدنية العامة'
    assert not civil_processor.process_civil('/tmp/not_a_pdf.txt')['ok']


def test_elec_exam_number():
    """الرقم الامتحاني للكهربا: بادئة حرفية من رموز الأقسام (حتى 4 أحرف) ثم أرقام فقط."""
    p = elec_processor._parse_exam_number
    assert [p(x) for x in ('enn2002', 'enn1750', 'ENN1971', 'e1234', 'et5678', 'CO99', 'p 77', 'ennn1000', '2002', ' 15 ')] == [
        2002, 1750, 1971, 1234, 5678, 99, 77, 1000, 2002, 15]
    assert [p(x) for x in ('', 'x123', 'enn', 'e12a4', 'ab1234', 'ennnn12345x', '12-3', 'e-5')] == [0] * 8


def test_html_cell_values():
    """قراءة خلية HTML: الفارغ بأنواعه (None وNaN وpd.NA) ← None، والرقم والنص كما هما (متوافق مع pandas 3)."""
    import numpy as np
    import pandas as pd
    c = adab_processor._cell
    assert c(None) is None and c(float('nan')) is None and c(pd.NA) is None and c(np.nan) is None
    assert c(50) == 50 and c(np.int64(7)) == 7 and c(23.0) == 23 and c(np.float64(23.5)) == 23.5
    assert c('حجب') == 'حجب' and c('صفر') == 0


if __name__ == '__main__':
    for f in (test_elec, test_adab_pdf, test_civil, test_elec_exam_number, test_html_cell_values):
        f()
        print('ok  ', f.__name__)
    print('5 tests passed')
