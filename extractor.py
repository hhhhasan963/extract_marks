"""
extractor.py
------------
المستخرج المشترك: يستقبل صفوف «القارئ» (عقد القارئ) و«file_meta» ويرجع «النتيجة الموحّدة» (result_schema.make_result)
كما يتوقعها marks_output.register_result ومصدِّر القاعدة. لا يعرف أي كلية ولا شكل الملف، ولا يستورد أي معالج.

صف القارئ (dict) — العقد الكامل في READER_CONTRACT.md:
    num          عدد صحيح أو None (بلا رقم موثوق). 0 يُعامَل None.
    id_raw       نص الرقم كما ظهر في الملف (للتبليغ).
    id_approx    الرقم التقريبي (علمي 7E+05) أو None.  إن وُجد يكون num = None.
    name         نص الاسم ('' إن كان فارغاً).   name_note: الملاحظة المُزالة من الاسم ('' إن لم توجد).
    damaged      True إن كان نص الاسم تالفاً (يُسجَّل تحذير «اسم مشكوك»).
    theory, practical, total
                 ما طُبع في الخلية: رقم، أو نص (حالة)، أو None (خلية فارغة). النص يُوحَّد هنا (canon_status_text).
    total_source 'file' | 'computed_sum' | None.
    mark_raw     نص خام للتبليغ في الصفوف المتخطّاة.
    page, seq    الموقع (للتبليغ).   row_in_file: عدّاد فريد لكل صف في الملف.

file_meta: عقد القارئ (result_schema.READER_META_KEYS)؛ يوحِّد المستخرج الدورة (semester_raw ← semester: 1|2|3) والفصل
(term_raw ← term) والعام (academic_year_raw ← academic_year) بقواميس status_utils. الافتراضيات (عام/دورة/تاريخ غائبة) ليست من شأن المستخرج: يضعها مصدِّر القاعدة.
"""
from name_fixer import same_name
from result_schema import READER_META_KEYS, empty_file_meta, make_issue, make_result
from marks_output import MIN_VALID_ID
from status_utils import (canon_status_text, is_not_a_mark, normalize_academic_year, normalize_semester,
                          normalize_term)


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def _value(v):
    """قيمة خلية العلامة: رقم، أو نص موحَّد، أو None (خلية فارغة أو نوع غير مدعوم)."""
    if isinstance(v, str):
        t = v.strip()
        return canon_status_text(t) if t else None
    return v if _is_num(v) else None


def _row_fields(r, name, total, id_raw):
    """كل بيانات الصف (للقوائم التي تُحفظ لاحقاً: بلا رقم، تقريبي، مكرر، بلا علامة، متخطّى)."""
    return {'num': r.get('num') or None, 'id_raw': id_raw, 'id_approx': r.get('id_approx'), 'name': name,
            'name_note': str(r.get('name_note') or ''), 'theory': _value(r.get('theory')),
            'practical': _value(r.get('practical')), 'total': total,
            'total_source': r.get('total_source') if total is not None else None, 'page': r.get('page'),
            'seq': r.get('seq'), 'row_in_file': r.get('row_in_file'), 'mark_raw': str(r.get('mark_raw') or '').strip(),
            'damaged': bool(r.get('damaged'))}


def merge_cluster(rows):
    """يدمج صفوفاً لنفس الطالب (نفس الرقم + اسم متشابه). يرجع (الصف الناتج, سبب) أو (None, سبب الرفض).
    قاعدة الدمج على total: رقمية + أي نص/فارغ ← تُحفظ الرقمية. رقمان مختلفان أو حالتان مختلفتان ← لا دمج."""
    nums = [r['total'] for r in rows if _is_num(r['total'])]
    if nums:
        if len(set(nums)) > 1:
            return None, 'علامتان رقميتان مختلفتان'
        return next(r for r in rows if _is_num(r['total'])), 'علامة رقمية + نص/فارغ → تُحفظ الرقمية'
    texts = {r['total'] for r in rows if r['total'] is not None}
    if len(texts) > 1:
        return None, 'حالتان مختلفتان'
    return next((r for r in rows if r['total'] is not None), rows[0]), 'حالة واحدة مكررة → سجل واحد'


def _normalize_meta(source, file_meta, issues):
    """file_meta بعد التوحيد (كل المفاتيح موجودة). الصيغة غير المعروفة للدورة/الفصل تبقى خاماً + ملاحظة في التقرير."""
    m = empty_file_meta()
    m.update({k: v for k, v in (file_meta or {}).items() if k in READER_META_KEYS})
    m['evidence'] = dict(m.get('evidence') or {})
    m['semester'] = normalize_semester(m['semester_raw'])
    m['term'] = normalize_term(m['term_raw'])
    m['academic_year'] = normalize_academic_year(m['academic_year_raw'])
    for raw_key, val_key, label in (('semester_raw', 'semester', 'الدورة'), ('term_raw', 'term', 'فصل المادة'),
                                    ('academic_year_raw', 'academic_year', 'العام الدراسي')):
        if m[raw_key] and m[val_key] is None:
            issues.append(make_issue(
                source, f'ملاحظة: صيغة {label} غير معروفة للقاموس — أضفها إلى status_utils.py',
                m['subject'], dept=m['dept_csv'], details=[f'النص في الملف: {m[raw_key]}']))
    return m


def build_result(source, rows, file_meta, *, dept_label=None, year=None, mark_year=None,
                 min_id=MIN_VALID_ID, issues=None):
    issues = list(issues or [])
    meta = _normalize_meta(source, file_meta, issues)
    subject, dept_csv, enrolled_count = meta['subject'], meta['dept_csv'], meta['enrolled_count']
    year = str(year if year is not None else (meta['study_year'] if meta['study_year'] is not None else ''))
    dept_label = dept_label if dept_label is not None else dept_csv
    ryear = str(mark_year if mark_year is not None else year)         # سنة المادة المعتمدة في نص العلامة
    skipped, unnumbered, approx, cands, rows_in_file = [], [], [], [], 0

    # ── 1) الخانات الفارغة (رقم، اسم، علامة نهائية) ──
    for r in rows:
        num = r.get('num') or None
        name = (r.get('name') or '').strip()
        total = _value(r.get('total'))
        id_raw = str(r.get('id_raw') or '')
        no_num, no_name, no_mark = num is None, not name, total is None
        empties = no_num + no_name + no_mark
        if empties == 3:
            continue                                    # حشو، لا طالب
        rows_in_file += 1
        fields = _row_fields(r, name, total, id_raw)
        if empties == 2:
            skipped.append(dict(fields, mark_raw=str(r.get('mark_raw') or ''),
                                reason='رقم امتحاني غير صالح' if no_num else 'اسم وعلامة فارغان'))
            continue
        if no_num:
            if r.get('id_approx') is not None:
                approx.append(fields)
            else:
                where = f"م {r['seq']}، صفحة {r['page']}" if r.get('seq') and r.get('page') else ''
                unnumbered.append(dict(fields, where=f'رقم امتحاني غير صالح ({where})' if where else ''))
            continue
        cands.append(dict(fields, id_raw=id_raw or str(num)))

    # ── 2) التكرار بالرقم داخل الملف ──
    groups = {}
    for i, c in enumerate(cands):
        groups.setdefault(c['num'], []).append(i)
    replace, drop, kept_dups, merged_count, mismatch = {}, set(), [], 0, []
    for num, idxs in groups.items():
        if len(idxs) < 2:
            continue
        clusters = []
        for i in idxs:
            for cl in clusters:
                if same_name(cands[cl[0]]['name'], cands[i]['name']):
                    cl.append(i)
                    break
            else:
                clusters.append([i])
        for cl in clusters:
            if len(cl) < 2:
                continue
            members = [cands[i] for i in cl]
            merged, why = merge_cluster(members)
            if merged is None:
                drop.update(cl)
                kept_dups += [(cands[i], why) for i in cl]
            else:
                if len({(m['theory'], m['practical']) for m in members if _is_num(m['total'])}) > 1:
                    mismatch.append(f"{merged['num']} — {merged['name']}: نظري/عملي مختلف بين الصفوف (حُفظ الصف الأول)")
                longest = max((m['name'] for m in members), key=lambda n: len(n.split()))
                replace[cl[0]] = dict(merged, name=longest)          # أطول صيغة للاسم
                drop.update(cl[1:])
                merged_count += len(cl) - 1
        if len(clusters) > 1:                           # أسماء مختلفة بنفس الرقم: لا يُسجَّل أي منها
            for cl in clusters:
                i = cl[0]
                if i in drop and i not in replace:      # مجموعة لم تُدمج: سبقت كتابتها بسببها الخاص
                    continue
                drop.add(i)                             # مفردة، أو مجموعة دُمجت (يُحفظ سجلها المدموج مكرراً)
                kept_dups.append((replace.pop(i, cands[i]), 'أسماء مختلفة بنفس الرقم'))
    duplicates = [dict(c, notes=why) for c, why in kept_dups]
    if mismatch:
        issues.append(make_issue(source, 'تحذير: نظري/عملي مختلف بين صفين مدموجين لنفس الطالب', subject,
                                 dept=dept_csv, year=ryear, details=mismatch))

    # ── 3) التصنيف النهائي للناجين ──
    records, unmarked, suspects, empty_names = [], [], [], []
    for i, c in enumerate(cands):
        if i in drop and i not in replace:
            continue
        c = replace.get(i, c)
        if c['total'] is None or is_not_a_mark(c['total']):
            unmarked.append(dict(c, subject=subject, year=ryear, dept=dept_csv,
                                 notes=(f"نص الملف: {c['total']}" if c['total'] is not None
                                        else (f"نص غير مقروء: {c['mark_raw']}" if c.get('mark_raw') else ''))))
            continue
        records.append({'num': c['num'], 'name': c['name'], 'theory': c['theory'], 'practical': c['practical'],
                        'total': c['total'], 'total_source': c['total_source'], 'name_note': c['name_note'],
                        'page': c['page'], 'seq': c['seq'], 'row_in_file': c['row_in_file'],
                        'subject': subject, 'year': ryear, 'dept_csv': dept_csv})
        if not c['name']:
            empty_names.append((c['num'], c['total']))
        elif c['damaged']:
            suspects.append((c['num'], c['name']))

    # ── 4) عدّادات جدول files (rows_in_file = rows_loaded + rows_skipped + merged_count) ──
    below_min = sum(1 for r in records if min_id is not None and r['num'] < min_id)
    file_counts = {'rows_in_file': rows_in_file,
                   'rows_loaded': len(records) - below_min,
                   'rows_skipped': (len(skipped) + len(unnumbered) + len(approx) + len(duplicates)
                                    + len(unmarked) + below_min)}

    return make_result(
        source, ok=True, records=records, issues=issues, suspects=suspects, unnumbered=unnumbered,
        approx=approx, duplicates=duplicates, unmarked=unmarked, skipped=skipped, empty_names=empty_names,
        merged_count=merged_count, enrolled_count=enrolled_count, file_meta=meta, file_counts=file_counts,
        subject=subject, dept_csv=dept_csv, dept_label=dept_label, year=year, mark_year=ryear, min_id=min_id)
