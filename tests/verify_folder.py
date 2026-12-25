"""
verify_folder.py — فحص معالج على مجلد ملفات حقيقية بالمدقّق الرسمي والمستخرج.

    python tests/verify_folder.py civil  <مجلد>          # أو: adab_html | adab_pdf | elec
    python tests/verify_folder.py civil  <مجلد> --report out.md

لكل ملف: يشغّل read_* ← المدقّق الرسمي (validate) ← المستخرج (build_result) ويفحص:
  rows_in_file = rows_loaded + rows_skipped + merged_count ، وبلا أخطاء مدقّق، ويعرض إحصاء رقمي/نصي/None لكل حقل
  وfile_meta المُطبَّع (semester/term بعد القاموس) وملاحظات التقرير (issues).
لا يعدّل شيئاً. يرجع رمز خروج 1 إن وُجد خطأ.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

from extractor import build_result            # noqa: E402
from validate_reader_output import stats, validate   # noqa: E402

EXTS = {'civil': ('.pdf',), 'elec': ('.pdf',), 'adab_pdf': ('.pdf',), 'adab_html': ('.html', '.htm')}


def get_reader(name):
    if name == 'adab_html':
        import adab_processor as m
        return m.read_html_adab, 'adab_processor.read_html_adab', None
    if name == 'adab_pdf':
        import adab_processor as m
        subs = m.load_subs_data()
        return (lambda p: m.read_pdf_adab(p, subs)), 'adab_processor.read_pdf_adab', 'MIN'
    if name == 'elec':
        import elec_processor as m
        return m.read_elec, 'elec_processor.read_elec', 'MIN'
    import civil_processor as m
    return m.read_civil, 'civil_processor.read_civil', 'MIN'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('processor', choices=sorted(EXTS))
    ap.add_argument('folder')
    ap.add_argument('--report')
    a = ap.parse_args()
    try:
        reader, label, min_mode = get_reader(a.processor)
    except AttributeError as e:
        sys.exit(f'الدالة غير موجودة بعد: {e}')
    from marks_output import MIN_VALID_ID
    min_id = MIN_VALID_ID if min_mode else None
    files = sorted(f for f in os.listdir(a.folder) if f.lower().endswith(EXTS[a.processor]))
    out, bad = [f'# فحص {a.processor} ({label}) — {len(files)} ملف', '',
                '| الملف | صفوف | نظري ر/ن/∅ | عملي ر/ن/∅ | total ر/ن/∅ | أخطاء مدقّق | عدّادات | ملاحظات |',
                '|---|---|---|---|---|---|---|---|'], 0
    totals = 0
    for f in files:
        path = os.path.join(a.folder, f)
        try:
            rows, meta, issues = reader(path)
        except Exception as e:                                   # noqa: BLE001
            out.append(f'| {f} | — | — | — | — | استثناء: {type(e).__name__}: {e} | — | — |')
            bad += 1
            continue
        errs, warns = validate(rows, meta)
        res = build_result(path, rows, meta, min_id=min_id, issues=issues)
        fc = res['file_counts']
        inv = fc['rows_in_file'] == fc['rows_loaded'] + fc['rows_skipped'] + res['merged_count']
        st = stats(rows)
        cell = lambda k: f"{st[k]['numeric']}/{st[k]['text']}/{st[k]['none']}"        # noqa: E731
        note = '؛ '.join(i['reason'] for i in res['issues'])[:90]
        out.append(f"| {f} | {st['rows']} | {cell('theory')} | {cell('practical')} | {cell('total')} | "
                   f"{len(errs)} | {'✓' if inv else '✗ ' + str(fc)} | {note} |")
        if errs or not inv:
            bad += 1
            out += [f'|  ↳ | {e[:150]} |||||||' for e in errs[:5]]
        totals += st['rows']
        m = res['file_meta']
        out.append(f"|  ↳ meta | {m['academic_year']} · {m['semester_raw']!r}→{m['semester']} · "
                   f"{m['term_raw']!r}→{m['term']} · {m['results_date']} |||||||")
    out += ['', f'المجموع: {totals} صفاً · ملفات بها مشاكل: {bad}']
    text = '\n'.join(out)
    print(text)
    if a.report:
        open(a.report, 'w', encoding='utf-8').write(text + '\n')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
