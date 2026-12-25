"""
marks_output.py
---------------
من «نتائج المعالجات» إلى «ملفات الإخراج» — دون تلغرام ودون أي معالج كلية:
  1) تجميع العلامات:         update_marks            (مفتاح السجل = (الرقم الجامعي، ملف القسم)).
  2) الأرقام المجهولة:       add_unknown_id + ثوابت الأسباب R_* + MIN_VALID_ID + UNKNOWN_IDS_HEADERS.
  3) تسجيل السجلات الموحّدة:  register_records (الحلقة المشتركة؛ min_id=None لملفات HTML)
                              و register_result (تسجّل النتيجة الموحّدة كاملة: التقرير ثم العلامات ثم المجهولة).
  4) تنبيه الأسماء المشكوك:  add_suspect_warning + SUSPECT_REASON + SUSPECT_MAX_SHOWN.
  5) بلا علامة:              add_unmarked + UNMARKED_HEADERS (ملف unmarked.csv: رقمه سليم وعلامته فارغة؛ لا يختلط بـunknown_ids).
  6) توليد الملفات:          generate_csv (marks) و generate_report (report) و generate_unknown_ids (unknown_ids)
                              و generate_unmarked (unmarked).

كل الدوال تعتمد على الوسائط الممرَّرة فقط (لا حالة عامة). لا يستورد هذا الملف شيئاً من bot.py.
ملفات HTML لا تخضع لحد MIN_VALID_ID ولا لأي حد آخر: register_records(..., min_id=None).
"""

import csv
import os
import re
from datetime import datetime
from io import BytesIO, StringIO


# ══════════════════════════════════════════
# تجميع العلامات
# ══════════════════════════════════════════


def update_marks(marks_index, sid, name, mark_str, dept_file):
    if not sid:
        return
    key = (sid, dept_file or '')
    if key in marks_index:
        row = marks_index[key]
        if mark_str not in row[2]:
            row[2] += f'\n{mark_str}'
    else:
        marks_index[key] = [sid, name, mark_str, dept_file or '']


# ══════════════════════════════════════════
# الأرقام المجهولة
# ══════════════════════════════════════════


UNKNOWN_IDS_HEADERS = ['reason', 'id_raw', 'id_approx', 'name', 'grade', 'subject', 'dept_csv', 'year',
                       'pdf_file', 'notes']


UNMARKED_HEADERS = ['id', 'name', 'subject', 'dept_csv', 'year', 'pdf_file', 'notes']


R_NO_ID = 'بلا رقم موثوق (#### أو فارغ)'
R_APPROX = 'رقم علمي تقريبي'
R_DUP = 'رقم مكرر لم يُدمج'
R_LT_MIN = 'رقم أقل من 500'
MIN_VALID_ID = 500


def add_unknown_id(unknown_rows, reason, id_raw, id_approx, name, grade, subject, dept_csv, year, pdf_file,
                   notes=''):
    base = os.path.basename(pdf_file)
    for rec in unknown_rows:
        if (rec['reason'] == reason and rec['name'] == name and rec['subject'] == subject
                and rec['pdf_file'] == base and rec['grade'] == str(grade) and rec['id_raw'] == id_raw):
            return
    unknown_rows.append({
        'reason': reason,
        'id_raw': id_raw,
        'id_approx': '' if id_approx is None else str(id_approx),
        'name': name,
        'grade': str(grade),
        'subject': subject,
        'dept_csv': dept_csv,
        'year': year,
        'pdf_file': base,
        'notes': notes,
    })

def _where(r):
    """موقع الصف للتقرير: «م 5 (ص2) — » أو '' إن لم يعرف القارئ الموقع (آداب/كهرباء)."""
    if r.get('seq') and r.get('page'):
        return f"م {r['seq']} (ص{r['page']}) — "
    return ''


def _where_note(r):
    return f" (م {r['seq']}، صفحة {r['page']})" if r.get('seq') and r.get('page') else ''


def add_unmarked(unmarked_rows, u, source):
    """طالب رقمه سليم وبلا علامة (عنصر من result['unmarked']) ← صف في unmarked.csv (بلا تكرار)."""
    base = os.path.basename(source)
    for rec in unmarked_rows:
        if rec['id'] == str(u['num']) and rec['subject'] == u['subject'] and rec['pdf_file'] == base:
            return
    unmarked_rows.append({
        'id': str(u['num']),
        'name': u['name'],
        'subject': u['subject'],
        'dept_csv': u['dept'],
        'year': u['year'],
        'pdf_file': base,
        'notes': u.get('notes', ''),
    })


# ══════════════════════════════════════════
# تسجيل السجلات الموحّدة (مشتركة بين الكليات الثلاث وملفات HTML)
# ══════════════════════════════════════════

def register_records(records, marks_index, unknown_rows, source_path, min_id=MIN_VALID_ID):
    """
    يسجّل records الموحّدة (قواميس: num, name, total, subject, year, dept_csv, … انظر result_schema.py) — كل num عدد صحيح:
      - num < min_id  ← صف في unknown_rows بسبب R_LT_MIN (ولا يدخل marks_index).
      - غير ذلك       ← علامة في marks_index بالنص «علامة : {total} في {subject} من السنة {year}».
    min_id=None يُلغي الحد كلياً (تستعمله ملفات HTML: لا تخضع لحد MIN_VALID_ID ولا لأي حد آخر).
    """
    for r in records:
        num, name, mark, subject, year, dept_csv = r['num'], r['name'], r['total'], r['subject'], r['year'], r['dept_csv']
        if min_id is not None and num < min_id:
            add_unknown_id(unknown_rows, R_LT_MIN, str(num), num, name, mark, subject, dept_csv, year, source_path)
            continue
        mark_str = f'علامة : {mark} في {subject} من السنة {year}'
        update_marks(marks_index, num, name, mark_str, dept_csv)



# ══════════════════════════════════════════
# تنبيه الأسماء المشكوك بها
# ══════════════════════════════════════════


SUSPECT_REASON = 'تحذير: نص الملف تالف — قراءة بعض الأسماء غير مضمونة (راجعها يدوياً)'
SUSPECT_MAX_SHOWN = 60


def add_suspect_warning(failed_subjects, pdf_path, suspects, subject='', dept='', year=''):
    """
    ينبّه بالتقرير إلى أسماء نص خلاياها تالف في الـPDF (أحرف خفية فاسدة).
    لا يفشّل الملف: العلامات تُستخرج كالمعتاد، والتنبيه فقط ليراجع المستخدم هذه الأسماء.
    """
    if not suspects:
        return
    details = [f'عدد الأسماء المشكوك بها: {len(suspects)}']
    details += [f'{sid} — {name}' for sid, name in suspects[:SUSPECT_MAX_SHOWN]]
    if len(suspects) > SUSPECT_MAX_SHOWN:
        details.append(f'... و{len(suspects) - SUSPECT_MAX_SHOWN} أخرى')
    failed_subjects.append({
        'file': os.path.basename(pdf_path),
        'reason': SUSPECT_REASON,
        'subject_raw': subject, 'subject_resolved': '',
        'dept': dept, 'year': str(year),
        'details': details,
    })

# ══════════════════════════════════════════
# تسجيل النتيجة الموحّدة كاملة (مشتركة بين الكليات الثلاث وملفات HTML)
# ══════════════════════════════════════════

def register_result(result, marks_index, failed_subjects, unknown_rows, unmarked_rows=None):
    """
    يسجّل النتيجة الموحّدة (انظر result_schema.py): أولاً التقرير ثم العلامات ثم الأرقام المجهولة
    ثم الطلاب بلا علامة (unmarked_rows؛ اختياري).
    """
    source, subject = result['source'], result['subject']
    dept_csv, dept_label = result['dept_csv'], result['dept_label']
    year, mark_year = result['year'], result['mark_year'] or result['year']
    records, skipped, unmarked = result['records'], result['skipped'], result['unmarked']
    fname = os.path.basename(source)

    # ── التقرير ──
    failed_subjects.extend(result['issues'])
    add_suspect_warning(failed_subjects, source, result['suspects'], subject, dept_label, year)

    if skipped:
        details = [f'عدد الصفوف المتخطّاة: {len(skipped)} (ما رقمه غير مقروء منها مُدرَج أيضاً في unknown_ids.csv)']
        details += [f'{_where(r)}{r.get("name") or "—"} — '
                    f'رقم: {r.get("id_raw") or "—"} — {r.get("reason")}'
                    for r in skipped[:SUSPECT_MAX_SHOWN]]
        if len(skipped) > SUSPECT_MAX_SHOWN:
            details.append(f'... و{len(skipped) - SUSPECT_MAX_SHOWN} أخرى')
        failed_subjects.append({'file': fname, 'reason': 'تحذير: صفوف تعذّر تسجيلها (راجعها يدوياً)',
                                'subject_raw': subject, 'subject_resolved': '', 'dept': dept_label,
                                'year': year, 'details': details})

    if unmarked:
        details = [f'عدد الطلاب بلا علامة في الملف: {len(unmarked)} (التفاصيل في ملف unmarked.csv)']
        failed_subjects.append({'file': fname, 'reason': 'ملاحظة: طلاب بلا علامة في الملف (لم يُسجَّلوا)',
                                'subject_raw': subject, 'subject_resolved': '', 'dept': dept_label,
                                'year': year, 'details': details})

    empty_names = result['empty_names']
    if empty_names:
        details = [f'عدد الطلاب باسم تالف أو فارغ: {len(empty_names)} (علاماتهم سُجّلت في marks.csv باسم فارغ؛ صحّح الاسم يدوياً)']
        details += [f'{n} — علامة {m}' for n, m in empty_names[:SUSPECT_MAX_SHOWN]]
        if len(empty_names) > SUSPECT_MAX_SHOWN:
            details.append(f'... و{len(empty_names) - SUSPECT_MAX_SHOWN} أخرى')
        failed_subjects.append({'file': fname, 'reason': 'تنبيه: اسم تالف أو فارغ لطلاب في الملف',
                                'subject_raw': subject, 'subject_resolved': '', 'dept': dept_label,
                                'year': year, 'details': details})

    # فحص الاكتمال: السجلات + المتخطّى + الفارغ يجب أن تساوي «المسجل» في الملف
    enrolled = result['enrolled_count']
    got = (len(records) + len(skipped) + len(unmarked) + len(result['duplicates'])
           + len(result['unnumbered']) + len(result['approx']) + result['merged_count'])
    if enrolled is not None and enrolled != got:
        failed_subjects.append({
            'file': fname, 'reason': 'تحذير: عدد الطلاب المستخرج لا يطابق «المسجل» في الملف',
            'subject_raw': subject, 'subject_resolved': '', 'dept': dept_label, 'year': year,
            'details': [f'المسجل في الملف: {enrolled}',
                        f'المستخرج: {got} (علامات {len(records)} + متخطّى {len(skipped)} + بلا رقم {len(result["unnumbered"]) + len(result["approx"])} '
                        f'+ بلا علامة {len(unmarked)} + مكرر {len(result["duplicates"])} + مدموج {result["merged_count"]})']})

    # ── العلامات والأرقام المجهولة ──
    register_records(records, marks_index, unknown_rows, source, min_id=result['min_id'])

    for r in result['unnumbered']:
        add_unknown_id(unknown_rows, R_NO_ID, r['id_raw'], None, r['name'], r['total'], subject, dept_csv, mark_year,
                       source, notes=r['where'])
    for r in result['approx']:
        add_unknown_id(unknown_rows, R_APPROX, r['id_raw'], r['id_approx'], r['name'], r['total'], subject, dept_csv,
                       mark_year, source)
    min_id = result['min_id']
    for d in result['duplicates']:
        if min_id is not None and d['num'] < min_id:          # «أقل من الحد» يسبق «مكرر»
            add_unknown_id(unknown_rows, R_LT_MIN, d['id_raw'], d['num'], d['name'], d['total'],
                           subject, dept_csv, mark_year, source, notes=f"ومكرر: {d['notes']}")
            continue
        add_unknown_id(unknown_rows, R_DUP, d['id_raw'], d['num'], d['name'], d['total'],
                       subject, dept_csv, mark_year, source, notes=d['notes'])
    # unmarked (رقمه سليم وعلامته فارغة) لا يدخل unknown_ids.csv: ذاك الملف للأرقام فقط.
    for row in skipped:
        if row['reason'] != 'رقم امتحاني غير صالح':      # الرقم سليم: الصف التالف يُبلَّغ في التقرير فقط
            continue
        reason = R_NO_ID
        add_unknown_id(unknown_rows, reason, row['id_raw'], None, row['name'], row['mark_raw'],
                       subject, dept_csv, year, source,
                       notes=row['reason'] + _where_note(row))
    if unmarked_rows is not None:
        for u in unmarked:
            add_unmarked(unmarked_rows, u, source)



# ══════════════════════════════════════════
# توليد الملفات
# ══════════════════════════════════════════


# ══════════════════════════════════════════
# التضارب بين ملفين في الجلسة (فحص بالدفعة، تنبيه فقط)
# ══════════════════════════════════════════

CONFLICT_REASON = 'تحذير: علامتان مختلفتان للطالب نفسه في المادة نفسها بين ملفين (راجعها قبل الاستيراد)'
DUPLICATE_FILE_REASON = 'ملاحظة: علامة مكررة بالنص نفسه للطالب نفسه في المادة نفسها (ملف رُفع أكثر من مرة؟)'
_MARK_LINE_RE = re.compile(r'^علامة : (.+?) في (.+) من السنة (\S+)$')


def find_cross_file_conflicts(marks_rows):
    """
    يفحص صفوف الدفعة [(الرقم, الاسم, نص العلامات, القسم)] — وهي مضمومة من عدة ملفات بلا دمج — بحثاً عن نفس
    (الرقم، القسم، المادة، السنة) بأكثر من علامة.
    يرجع (conflicts, repeats): conflicts = [(sid, name, dept, subject, year, [علامات مختلفة])]؛
    repeats = عدد التكرارات المتطابقة تماماً. لا يغيّر الصفوف.
    """
    seen = {}                                         # (sid, dept, subject, year) -> [(mark, name), ...]
    for row in marks_rows:
        sid, name, text, dept = row[0], row[1], row[2], row[3]
        for line in str(text).split('\n'):
            m = _MARK_LINE_RE.match(line.strip())
            if m:
                seen.setdefault((sid, dept, m.group(2), m.group(3)), []).append((m.group(1), name))
    conflicts, repeats = [], 0
    for (sid, dept, subject, year), items in seen.items():
        if len(items) < 2:
            continue
        marks = list(dict.fromkeys(mk for mk, _ in items))
        if len(marks) > 1:
            conflicts.append((sid, items[0][1], dept, subject, year, marks))
        else:
            repeats += len(items) - 1
    return conflicts, repeats


def add_conflict_warnings(failed_rows, marks_rows):
    """يضيف إلى failed_rows (نسخة من قائمة تقرير الدفعة) تنبيه التضارب والتكرار المتطابق إن وُجدا. يرجع القائمة نفسها."""
    conflicts, repeats = find_cross_file_conflicts(marks_rows)
    if conflicts:
        details = [f'عدد حالات التضارب: {len(conflicts)}']
        details += [f'{sid} — {name or "(بلا اسم)"} — {subject} (س{year}، {dept}): ' + ' / '.join(str(x) for x in marks)
                    for sid, name, dept, subject, year, marks in conflicts[:SUSPECT_MAX_SHOWN]]
        if len(conflicts) > SUSPECT_MAX_SHOWN:
            details.append(f'... و{len(conflicts) - SUSPECT_MAX_SHOWN} أخرى')
        failed_rows.append({'file': 'عدة ملفات في الدفعة', 'reason': CONFLICT_REASON, 'subject_raw': '',
                            'subject_resolved': '', 'dept': '', 'year': '', 'details': details})
    if repeats:
        failed_rows.append({'file': 'عدة ملفات في الدفعة', 'reason': DUPLICATE_FILE_REASON, 'subject_raw': '',
                            'subject_resolved': '', 'dept': '', 'year': '',
                            'details': [f'عدد السطور المكررة بالنص نفسه: {repeats}']})
    return failed_rows


def generate_csv(rows):
    text_buf = StringIO()
    writer = csv.writer(text_buf)
    writer.writerow(['الرقم الجامعي', 'اسم الطالب', 'العلامات', 'القسم'])
    for row in rows:
        writer.writerow(row[:4])
    content = '\ufeff' + text_buf.getvalue()
    buffer = BytesIO(content.encode('utf-8'))
    buffer.name = 'marks.csv'
    return buffer


def generate_report(failed_subjects):
    if not failed_subjects:
        return None

    lines = [f'تقرير المواد غير المحلولة — {datetime.now().strftime("%Y-%m-%d %H:%M")}', '=' * 70, '']

    by_reason = {}
    for item in failed_subjects:
        by_reason.setdefault(item['reason'], []).append(item)

    for reason, items in by_reason.items():
        lines.append(f'■ {reason} ({len(items)} ملف):')
        lines.append('─' * 60)
        for item in items:
            lines.append(f'  الملف:    {item["file"]}')
            if item.get('subject_raw'):
                lines.append(f'  المستخرج: {item["subject_raw"]}')
            if item.get('subject_resolved') and item['subject_resolved'] != item['subject_raw']:
                lines.append(f'  الحل:     {item["subject_resolved"]}')
            if item.get('dept'):
                lines.append(f'  القسم:    {item["dept"]} — س{item["year"]}')
            for d in item.get('details', []):
                lines.append(f'    {d}')
            lines.append('')
        lines.append('')

    content = '\n'.join(lines)
    buffer = BytesIO(content.encode('utf-8'))
    buffer.name = 'report.txt'
    return buffer


def generate_unknown_ids(unknown_rows):
    if not unknown_rows:
        return None
    text_buf = StringIO()
    writer = csv.DictWriter(text_buf, fieldnames=UNKNOWN_IDS_HEADERS)
    writer.writeheader()
    writer.writerows(unknown_rows)
    content = '\ufeff' + text_buf.getvalue()
    buffer = BytesIO(content.encode('utf-8'))
    buffer.name = 'unknown_ids.csv'
    return buffer


def generate_unmarked(unmarked_rows):
    if not unmarked_rows:
        return None
    text_buf = StringIO()
    writer = csv.DictWriter(text_buf, fieldnames=UNMARKED_HEADERS)
    writer.writeheader()
    writer.writerows(unmarked_rows)
    content = '\ufeff' + text_buf.getvalue()
    buffer = BytesIO(content.encode('utf-8'))
    buffer.name = 'unmarked.csv'
    return buffer
