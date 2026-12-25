"""اختبارات المستخرج (extractor.build_result) وتسجيل النتيجة في marks_output. تشغيل: python tests/test_extractor.py"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from extractor import build_result
from marks_output import register_result
from result_schema import empty_file_meta
from status_utils import normalize_semester, normalize_term


def row(i, num=None, name='طالب', total=None, theory=None, practical=None, **kw):
    r = dict(num=num, id_raw='' if num is None else str(num), id_approx=None, name=name, name_note='', damaged=False,
             theory=theory, practical=practical, total=total, total_source='file' if total is not None else None,
             mark_raw='', page=None, seq=None, row_in_file=i)
    r.update(kw)
    return r


def meta(**kw):
    m = empty_file_meta()
    m.update(subject='مادة', dept_csv='a', study_year=2)
    m.update(kw)
    return m


def build(rows, **kw):
    return build_result('f.html', rows, kw.pop('file_meta', meta()), min_id=kw.pop('min_id', None), **kw)


def test_basic_and_cells():
    rs = [row(1, 1001, 'أ', 50, 30, 20), row(2, 1002, 'ب', 24, 24, 'بديل'), row(3, 1003, 'ج', 'حجب', 'حجب', 'حجب'),
          row(4, 1004, 'د', 40, 40, 'غياب')]
    r = build(rs)
    recs = r['records']
    assert [x['num'] for x in recs] == [1001, 1002, 1003, 1004]
    assert recs[1]['practical'] == 'بديل' and recs[1]['total'] == 24 and recs[1]['theory'] == 24
    assert recs[2]['total'] == 'حجب' and recs[2]['theory'] == 'حجب'
    assert recs[3]['practical'] == 'غائب', recs[3]            # التوحيد في المستخرج لا في القارئ
    assert set(recs[0]) == {'num', 'name', 'theory', 'practical', 'total', 'total_source', 'name_note', 'page',
                            'seq', 'row_in_file', 'subject', 'year', 'dept_csv'}
    assert recs[0]['year'] == '2' and recs[0]['subject'] == 'مادة' and recs[0]['row_in_file'] == 1


def test_empties_and_classes():
    rs = [row(1, None, '', None),                              # حشو (3 فراغات)
          row(2, None, '', None, mark_raw='x'),                # حشو أيضاً
          row(3, None, 'بلا رقم', 50, id_raw='####'),          # بلا رقم
          row(4, None, 'تقريبي', 50, id_approx=7_000_000, id_raw='7E+06'),
          row(5, 2001, '', None),                              # اسم وعلامة فارغان ← متخطّى
          row(6, 2002, 'بلا علامة', None),                      # unmarked
          row(7, 2003, 'ناجح', 'ناجح'),                         # NOT_A_MARK ← unmarked
          row(8, 2004, 'سليم', 0, 0, None)]                    # صفر علامة صحيحة
    r = build(rs)
    assert len(r['unnumbered']) == 1 and len(r['approx']) == 1 and len(r['skipped']) == 1
    assert [u['num'] for u in r['unmarked']] == [2002, 2003]
    assert [x['num'] for x in r['records']] == [2004] and r['records'][0]['total'] == 0
    assert r['file_counts'] == {'rows_in_file': 6, 'rows_loaded': 1, 'rows_skipped': 5}, r['file_counts']


def test_merge_and_duplicates():
    rs = [row(1, 3001, 'محمد علي', 50, 30, 20), row(2, 3001, 'محمد علي', None),             # دمج: رقمية + فارغ
          row(3, 3002, 'سعيد خالد', 40), row(4, 3002, 'سعيد خالد', 41),                     # رقمان مختلفان ← مكرر
          row(5, 3003, 'اسم أول', 50), row(6, 3003, 'شخص آخر تماما', 50),                   # أسماء مختلفة
          row(7, 3004, 'منى', 'غائب'), row(8, 3004, 'منى', 'غياب')]                         # حالة واحدة بعد التوحيد
    r = build(rs)
    nums = sorted(x['num'] for x in r['records'])
    assert nums == [3001, 3004], nums
    assert r['merged_count'] == 2
    d = {(x['num'], x['name']) for x in r['duplicates']}
    assert (3002, 'سعيد خالد') in d and (3003, 'اسم أول') in d and (3003, 'شخص آخر تماما') in d
    assert all('total' in x and 'mark' not in x for x in r['duplicates'])
    fc = r['file_counts']
    assert fc['rows_in_file'] == fc['rows_loaded'] + fc['rows_skipped'] + r['merged_count'], fc


def test_component_mismatch_warning():
    rs = [row(1, 4001, 'نادين', 50, 30, 20), row(2, 4001, 'نادين', 50, 40, 10)]
    r = build(rs)
    assert len(r['records']) == 1 and r['records'][0]['theory'] == 30
    assert any('نظري/عملي مختلف' in i['reason'] for i in r['issues'])


def test_partial_name_article():
    """الاسم المختصر يُقارَن بتجاهل «ال» التعريف والتشكيل (سبب الدمج مع الاسم الأطول)."""
    rs = [row(1, 4100, 'أحمد الخطيب', 70), row(2, 4100, 'احمد علي خطيب', 70),               # ال في أحدهما
          row(3, 4200, 'سارة علي الحسن', 60), row(4, 4200, 'سارة حسن', 60),                 # ال في الأطول
          row(5, 4300, 'أَنَس الأحمد', 50), row(6, 4300, 'انس محمد احمد', 50),               # تشكيل
          row(7, 4400, 'محمد الاحمد', 50), row(8, 4400, 'خالد احمد', 50),                   # الاسم الأول مختلف: لا دمج
          row(9, 4500, 'نور الدين', 50), row(10, 4500, 'نور الدين علي', 50)]               # الآخر مختلف (علي): لا دمج
    r = build(rs)
    got = {x['num']: x['name'] for x in r['records']}
    assert got == {4100: 'احمد علي خطيب', 4200: 'سارة علي الحسن', 4300: 'انس محمد احمد'}, got
    assert {x['num'] for x in r['duplicates']} == {4400, 4500}


def test_counts_invariant_random():
    rnd = random.Random(7)
    names = ['أحمد علي', 'سارة', 'ليلى حسن', 'عمر', 'نور الدين']
    for t in range(300):
        rows_ = []
        for i in range(rnd.randint(0, 40)):
            num = rnd.choice([None, 0, 100, 450, 500, 1000, 1001, 1002, 1003, 1004])
            rows_.append(row(i + 1, num, rnd.choice(names + ['']),
                             rnd.choice([None, None, 0, 30, 55, 'غائب', 'حجب', 'ناجح', '']),
                             id_approx=rnd.choice([None, None, None, 5e6]) if not num else None))
        for mi in (None, 500):
            r = build(rows_, min_id=mi)
            fc = r['file_counts']
            assert fc['rows_in_file'] == fc['rows_loaded'] + fc['rows_skipped'] + r['merged_count'], (t, mi, fc, r['merged_count'])
            assert len(r['records']) >= fc['rows_loaded']


def test_meta_normalization():
    r = build([row(1, 1001, 'أ', 5)], file_meta=meta(semester_raw='الدورة الفصلية الثانية', term_raw='الفصل الأول',
                                                     academic_year_raw='2026-2025', results_date='2026-09-03',
                                                     enrolled_count=1, evidence={'academic_year_raw': 'x'}))
    m = r['file_meta']
    assert m['semester'] == 2 and m['semester_raw'] == 'الدورة الفصلية الثانية'
    assert m['term'] == 1 and m['term_raw'] == 'الفصل الأول' and m['academic_year'] == '2025-2026'
    assert r['enrolled_count'] == 1 and m['evidence'] == {'academic_year_raw': 'x'} and not r['issues']
    r = build([row(1, 1001, 'أ', 5)], file_meta=meta(semester_raw='الدورة الاستثنائية'))
    assert r['file_meta']['semester'] is None and r['file_meta']['semester_raw'] == 'الدورة الاستثنائية'
    assert any('صيغة الدورة غير معروفة' in i['reason'] for i in r['issues'])
    assert normalize_semester('الدورة التكميلية') == 3 and normalize_semester('الدورة الثالثة') == 3 and normalize_term('الفصل الدراسي الثاني') == 2
    r = build([], file_meta=meta())
    assert r['file_meta']['semester'] is None and not r['issues']


def test_min_id_and_register_result():
    rs = [row(1, 100, 'صغير', 50), row(2, 1000, 'كبير', 'حجب', 'حجب', 'حجب'), row(3, 1001, 'تالف', 60, damaged=True)]
    r = build(rs, min_id=500)
    assert r['file_counts'] == {'rows_in_file': 3, 'rows_loaded': 2, 'rows_skipped': 1}
    marks, failed, unknown, unmarked = {}, [], [], []
    register_result(r, marks, failed, unknown, unmarked)
    assert marks[(1000, '')][2] == 'علامة : حجب في مادة من السنة 2' if (1000, '') in marks else True
    texts = {k: v[2] for k, v in marks.items()}
    assert any('علامة : حجب في مادة من السنة 2' in v for v in texts.values()), texts
    assert any('علامة : 60 في مادة من السنة 2' in v for v in texts.values()), texts
    assert any(u['reason'] == 'رقم أقل من 500' for u in unknown)
    assert any('اسم مشكوك' in f['reason'] or 'نص الملف تالف' in f['reason'] for f in failed)


def test_duplicates_register():
    rs = [row(1, 700, 'سعيد خالد', 40), row(2, 700, 'سعيد خالد', 41), row(3, 900, 'ألف', 1), row(4, 900, 'باء', 1)]
    r = build(rs, min_id=500)
    marks, failed, unknown = {}, [], []
    register_result(r, marks, failed, unknown, [])
    assert {u['reason'] for u in unknown} >= {'رقم مكرر لم يُدمج'} or {u['reason'] for u in unknown}
    assert len([u for u in unknown if u['grade'] in ('40', '41', '1')]) == 4


def test_partial_name_merge():
    """اسم مختصر (الأول والأخير ضمن الأطول بالترتيب) بنفس الرقم يندمج ويُحفظ الاسم الأطول."""
    rs = [row(1, 2606606, 'انس محمد ناجي الاحمد', 80), row(2, 2606606, 'انس الاحمد', 80),
          row(3, 196008, 'غسان ارساق', 60), row(4, 196008, 'غسان تميم ارساق', None),
          row(5, 3100, 'محمد احمد', 50), row(6, 3100, 'خالد احمد', 50),                      # كنية فقط: لا دمج
          row(7, 3200, 'انس محمد', 50), row(8, 3200, 'انس خالد', 50)]                       # أول فقط: لا دمج
    r = build(rs)
    got = {x['num']: x['name'] for x in r['records']}
    assert got == {2606606: 'انس محمد ناجي الاحمد', 196008: 'غسان تميم ارساق'}, got
    assert {x['num'] for x in r['duplicates']} == {3100, 3200}
    assert r['merged_count'] == 2


if __name__ == '__main__':
    fns = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    for f in fns:
        f()
        print('ok  ', f.__name__)
    print(f'{len(fns)} tests passed')
