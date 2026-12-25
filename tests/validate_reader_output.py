"""
validate_reader_output.py
-------------------------
مدقّق مشترك لمخرجات القارئ (صفوف + file_meta). يُشغَّل على مخرجات كل معالج قبل التسليم.
لا يستورد أي معالج.

الاستعمال:
    from validate_reader_output import validate, stats
    errors, warnings = validate(rows, file_meta, expect=('academic_year_raw', 'semester_raw'))
    assert not errors, errors

    # أو من سطر الأوامر على ملف JSON فيه {"rows": [...], "file_meta": {...}}:
    python validate_reader_output.py dump.json --expect academic_year_raw semester_raw

expect: حقول file_meta التي يُنتظر وجودها في هذا النوع من الملفات؛ غيابها (None) يُعدّ خطأ.
"""
import datetime
import json
import re
import sys

ROW_KEYS = ('num', 'id_raw', 'id_approx', 'name', 'name_note', 'damaged', 'theory', 'practical',
            'total', 'total_source', 'mark_raw', 'page', 'seq', 'row_in_file')
META_KEYS = ('subject', 'subject_raw', 'dept_csv', 'study_year', 'term_raw', 'academic_year_raw', 'semester_raw',
             'results_date', 'enrolled_count', 'evidence')
EVIDENCE_FIELDS = ('study_year', 'term_raw', 'academic_year_raw', 'semester_raw', 'results_date')



def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_num_or_none(x):
    return x is None or _is_num(x)


def validate_row(r, i, errors, warnings):
    p = f'صف #{i}'
    for k in ROW_KEYS:
        if k not in r:
            errors.append(f'{p}: المفتاح «{k}» غير موجود')
    if any(k not in r for k in ROW_KEYS):
        return
    p = f"صف row_in_file={r['row_in_file']} (num={r['num']}, ص{r['page']})"

    if not (r['num'] is None or (_is_int(r['num']) and r['num'] > 0)):
        errors.append(f"{p}: num يجب أن يكون عدداً صحيحاً موجباً أو None، وجدت {r['num']!r}")
    if r['num'] is not None and r['id_approx'] is not None:
        errors.append(f'{p}: num و id_approx لا يجتمعان')
    for k in ('id_raw', 'name', 'name_note', 'mark_raw'):
        if not isinstance(r[k], str):
            errors.append(f'{p}: «{k}» يجب أن يكون نصاً (وجدت {type(r[k]).__name__}؛ استعمل \'\' للغياب)')
    if not isinstance(r['damaged'], bool):
        errors.append(f'{p}: damaged يجب أن يكون bool')
    for k in ('theory', 'practical', 'total'):
        v = r[k]
        if v is None or _is_num(v):
            if v is not None and (v < 0 or v > 100):
                warnings.append(f'{p}: «{k}»={v} خارج 0..100')
        elif isinstance(v, str):
            if not v.strip() or v != v.strip() or '  ' in v:
                errors.append(f'{p}: «{k}» نص فارغ أو فيه فراغات زائدة: {v!r} (الخلية الفارغة = None)')
            elif re.search(r'\d', v):
                warnings.append(f'{p}: «{k}» نص فيه أرقام {v!r}: هل هو رقم لم يُحلَّل أو نص مخفي؟')
        else:
            errors.append(f'{p}: «{k}» يجب أن يكون رقماً أو نصاً أو None، وجدت {type(v).__name__}')
    if r['page'] is not None and not (_is_int(r['page']) and r['page'] >= 1):
        errors.append(f"{p}: page يجب أن يكون عدداً ≥1 أو None")
    if r['seq'] is not None and not _is_int(r['seq']):
        errors.append(f"{p}: seq يجب أن يكون عدداً أو None")
    if not (_is_int(r['row_in_file']) and r['row_in_file'] >= 1):
        errors.append(f"{p}: row_in_file يجب أن يكون عدداً ≥1")

    # total_source
    if r['total'] is None and r['total_source'] is not None:
        errors.append(f"{p}: total=None لكن total_source={r['total_source']!r}")
    if r['total'] is not None and r['total_source'] not in ('file', 'computed_sum'):
        errors.append(f"{p}: total موجود وtotal_source={r['total_source']!r} (المسموح file/computed_sum)")
    if r['total_source'] == 'computed_sum':
        if not (_is_num(r['theory']) and _is_num(r['practical']) and _is_num(r['total'])):
            errors.append(f'{p}: computed_sum يتطلب theory وpractical وtotal رقمية كلها')
        elif abs((r['theory'] + r['practical']) - r['total']) > 1e-6:
            errors.append(f"{p}: computed_sum لكن {r['theory']}+{r['practical']} ≠ {r['total']}")
    # قاعدة العلامة الواحدة: practical=None وtheory فارغة ⇒ يجب أن تساوي total (تنبيه فقط)
    if r['practical'] is None and r['theory'] is None and r['total'] is not None:
        warnings.append(f'{p}: theory=None بينما total={r["total"]!r}؛ (theory تكون None فقط إن كانت خليتها فارغة)')
    # الاسم
    if r['name'] != r['name'].strip() or '\n' in r['name']:
        errors.append(f"{p}: الاسم فيه فراغات طرفية أو سطر جديد: {r['name']!r}")
    if re.search(r'\((?:له|منقطع)', r['name']):
        warnings.append(f"{p}: الاسم يبدو أنه ما زال يحمل ملاحظة: {r['name']!r}")


def validate_meta(meta, expect, errors, warnings):
    for k in META_KEYS:
        if k not in meta:
            errors.append(f'file_meta: المفتاح «{k}» غير موجود')
    if any(k not in meta for k in META_KEYS):
        return
    if meta['study_year'] is not None and not (_is_int(meta['study_year']) and 1 <= meta['study_year'] <= 5):
        errors.append(f"file_meta.study_year={meta['study_year']!r} (المسموح 1..5)")
    tr_ = meta['term_raw']
    if tr_ is not None and not (isinstance(tr_, str) and tr_.strip() and tr_ == tr_.strip()):
        errors.append(f"file_meta.term_raw={tr_!r} (نص حرفي غير فارغ أو None؛ لا تحوّله إلى 1/2)")
    for derived in ('term', 'semester', 'academic_year'):
        if derived in meta:
            errors.append(f"file_meta.{derived} حقل يحسبه المستخرج؛ يرجع القارئ {derived}_raw فقط")
    ay = meta['academic_year_raw']
    if ay is not None and not (isinstance(ay, str) and ay.strip() and ay == ay.strip()):
        errors.append(f"file_meta.academic_year_raw={ay!r} (نص حرفي غير فارغ أو None؛ لا تحوّله إلى YYYY-YYYY)")
    sr = meta['semester_raw']
    if sr is not None and not (isinstance(sr, str) and sr.strip() and sr == sr.strip()):
        errors.append(f"file_meta.semester_raw={sr!r} (نص حرفي غير فارغ أو None؛ لا تحوّله إلى رقم)")
    rd = meta['results_date']
    if rd is not None:
        try:
            datetime.date.fromisoformat(rd)
            if len(rd) != 10:
                raise ValueError
        except Exception:
            errors.append(f"file_meta.results_date={rd!r} (الصيغة 'YYYY-MM-DD' صالحة)")
    ec = meta['enrolled_count']
    if ec is not None and not (_is_int(ec) and ec >= 0):
        errors.append(f'file_meta.enrolled_count={ec!r}')
    ev = meta['evidence']
    if not isinstance(ev, dict):
        errors.append('file_meta.evidence يجب أن يكون dict')
        ev = {}
    for f in EVIDENCE_FIELDS + ('subject_raw',):
        if meta.get(f) not in (None, ''):
            if not (isinstance(ev.get(f), str) and ev[f].strip()):
                errors.append(f'file_meta.{f} مملوء لكن evidence[{f!r}] مفقود (النص الحرفي من الملف مطلوب)')
    if meta['term_raw'] is None and meta['semester_raw'] is None and ev.get('unresolved_term_or_semester'):
        warnings.append('term_raw وsemester_raw كلاهما None مع نص غير محسوم: يجب أن يكون هناك سؤال مفتوح للمالك')
    for f in expect:
        if meta.get(f) is None:
            errors.append(f'file_meta.{f} متوقع وجوده في هذا النوع من الملفات لكنه None ⇒ سؤال للمالك (لا تخمّن)')


def validate(rows, file_meta, expect=()):
    errors, warnings = [], []
    if not isinstance(rows, list):
        return ['rows يجب أن تكون list'], warnings
    seen = {}
    for i, r in enumerate(rows):
        validate_row(r, i, errors, warnings)
        rf = r.get('row_in_file')
        if rf in seen:
            errors.append(f'row_in_file={rf} مكرر (الصفان {seen[rf]} و{i})')
        else:
            seen[rf] = i
    if seen:
        ks = sorted(k for k in seen if _is_int(k))
        if ks and ks != list(range(ks[0], ks[0] + len(ks))):
            warnings.append('row_in_file ليس متسلسلاً بلا فجوات (مقبول، لكن تأكد أنه مقصود)')
    validate_meta(file_meta or {}, expect, errors, warnings)
    return errors, warnings


def stats(rows):
    """إحصاء تعبئة الحقول (لتقرير التحقق): رقمي / نصي / None لكل من النظري والعملي والنهائية."""
    out = {'rows': len(rows), 'num_none': sum(r.get('num') is None for r in rows)}
    for k in ('theory', 'practical', 'total'):
        vals = [r.get(k) for r in rows]
        out[k] = {'numeric': sum(_is_num(v) for v in vals),
                  'text': sum(isinstance(v, str) for v in vals),
                  'none': sum(v is None for v in vals)}
    return out


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('dump')
    ap.add_argument('--expect', nargs='*', default=[])
    a = ap.parse_args()
    d = json.load(open(a.dump, encoding='utf-8'))
    errs, warns = validate(d['rows'], d['file_meta'], a.expect)
    print('stats:', stats(d['rows']))
    for w in warns:
        print('WARN ', w)
    for e in errs:
        print('ERROR', e)
    print(f'{len(errs)} errors, {len(warns)} warnings')
    sys.exit(1 if errs else 0)
