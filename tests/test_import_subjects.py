"""اختبار import_subjects.py (استيراد المواد مسبقاً). تشغيل: python tests/test_import_subjects.py"""
import contextlib
import csv
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

import import_subjects as imp
import marks_db


def test_import():
    d = tempfile.mkdtemp()
    db = os.path.join(d, 'm.db')
    assert imp.main(['--from-subs-json', '--db', db]) == 0
    conn = marks_db.connect(db)
    n = conn.execute('SELECT count(*) FROM subjects').fetchone()[0]
    assert n > 100 and conn.execute('SELECT count(*) FROM subjects WHERE term IS NOT NULL').fetchone()[0] == 0
    assert imp.main(['--from-subs-json', '--db', db]) == 0                         # إعادة التشغيل لا تكرّر
    assert conn.execute('SELECT count(*) FROM subjects').fetchone()[0] == n
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        imp.main(['--template'])
    rows = list(csv.DictReader(io.StringIO(buf.getvalue())))
    assert {r['faculty'] for r in rows} == {'adab', 'elec', 'civil'} and all(not r['name'] for r in rows)
    p = os.path.join(d, 's.csv')
    open(p, 'w', encoding='utf-8-sig').write(
        'faculty,department_code,department_name,study_year,term,name\n'
        'civil,water,الهندسة المائية,4,الأول,خرسانة 3\n'
        'civil,water,,4,,مادة بلا فصل\n'
        'civil,topography,,,,\n'
        'civil,topography,,7,1,خطأ\n')
    assert imp.main([p, '--db', db]) == 1                                         # خطأ واحد (سنة 7) والباقي أُضيف
    got = {r['name']: r['term'] for r in conn.execute(
        "SELECT s.name, s.term FROM subjects s JOIN departments d USING (department_id) WHERE d.code = 'water'")}
    assert got == {'خرسانة 3': 1, 'مادة بلا فصل': None}


if __name__ == '__main__':
    test_import()
    print('ok   test_import')
    print('1 tests passed')
