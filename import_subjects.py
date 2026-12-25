"""
import_subjects.py
------------------
إضافة المواد مسبقاً إلى قاعدة العلامات (marks.db) قبل رفع ملفاتها، فيُطابَق كل ملف مع مادته المسجَّلة (بصرف النظر عن
اختلاف الإملاء: ة/ه، ى/ي، الهمزات)، ويكون فصل المادة المسجَّل هو المعتمد. المادة بلا فصل (term فارغ) تُسجَّل بلا فصل.
المواد المسجَّلة مسبقاً لا تتكرر، وإعادة تشغيل السكربت على الملف نفسه آمنة.

    python import_subjects.py subjects.csv                  استيراد ملف CSV
    python import_subjects.py --from-subs-json              مواد الآداب من subs.json (بلا فصل)
    python import_subjects.py --template > subjects.csv     قالب بأقسام كل الكليات (يُملأ بالسنة والفصل والمادة)
    خيار --db مسار قاعدة العلامات (الافتراضي MARKS_DB_PATH في .env، وإلا <BOT_DATA_DIR>/marks.db)

أعمدة CSV (الصف الأول عناوينها): faculty, department_code, department_name, study_year, term, name
    faculty          adab | elec | civil
    department_code  ملف القسم كما يعرفه البوت (arabic، medical_electronics، water …)؛ يعرضها --template
    department_name  اسم القسم (اختياري؛ يُستعمل عند إنشاء القسم أول مرة)
    study_year       1 إلى 5
    term             1 أو 2 (أو الأول/الثاني)، أو فارغ إن لم يُعرف
    name             اسم المادة
"""
import argparse
import csv
import os
import sys

import config
import marks_db

FIELDS = ['faculty', 'department_code', 'department_name', 'study_year', 'term', 'name']


def adab_departments():
    import adab_processor
    return [('adab', code, name) for name, code in adab_processor.DEPT_MAPPING_HTML.items()]


def elec_departments():
    import elec_processor
    return [('elec', code, '') for code in sorted({c for _, c in elec_processor._DEPT_PATTERNS})]


def civil_departments():
    import civil_processor
    return [('civil', code, name) for code, name in civil_processor.DEPT_MAPPING_CIVIL.items()]


def template_rows():
    return [dict(zip(FIELDS, (f, code, name, '', '', ''))) for f, code, name in
            adab_departments() + elec_departments() + civil_departments()]


def subs_json_rows():
    """مواد الآداب من subs.json: {قسم: {سنة: [مواد]}} ← صفوف بلا فصل."""
    import adab_processor
    data = adab_processor.load_subs_data()
    if not data:
        sys.exit('تعذّر تحميل subs.json')
    names = {code: name for _, code, name in adab_departments()}
    rows = []
    for code, years in data.items():
        for year, subjects in years.items():
            for subject in subjects:
                rows.append({'faculty': 'adab', 'department_code': code, 'department_name': names.get(code, ''),
                             'study_year': year, 'term': '', 'name': subject})
    return rows


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = [dict(r, _line=i) for i, r in enumerate(csv.DictReader(f), start=2)]
    # صفوف القالب الفارغة (بلا سنة ولا فصل ولا مادة) تُتجاهل
    return [r for r in rows if any((r.get(k) or '').strip() for k in ('study_year', 'term', 'name'))]


def main(argv=None):
    ap = argparse.ArgumentParser(description='إضافة المواد مسبقاً إلى قاعدة العلامات')
    ap.add_argument('csv', nargs='?', help='ملف CSV للمواد')
    ap.add_argument('--from-subs-json', action='store_true', help='مواد الآداب من subs.json (بلا فصل)')
    ap.add_argument('--template', action='store_true', help='يطبع قالب CSV بأقسام كل الكليات')
    ap.add_argument('--db', default=config.env_path('MARKS_DB_PATH', os.path.join(config.DATA_DIR, 'marks.db')))
    a = ap.parse_args(argv)
    if a.template:
        w = csv.DictWriter(sys.stdout, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(template_rows())
        return 0
    if a.from_subs_json:
        rows = subs_json_rows()
    elif a.csv:
        rows = read_csv(a.csv)
    else:
        ap.error('حدّد ملف CSV أو --from-subs-json أو --template')
    conn = marks_db.connect(a.db)
    try:
        res = marks_db.import_subjects(conn, rows)
    finally:
        conn.close()
    print(f"أُضيفت {res['added']} مادة، ومسجَّلة سابقاً {res['existing']}، وأخطاء {len(res['errors'])} (قاعدة: {a.db})")
    for i, reason in res['errors']:
        print(f"  سطر {rows[i - 1].get('_line', i)}: {reason}", file=sys.stderr)
    return 1 if res['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
