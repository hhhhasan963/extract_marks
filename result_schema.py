"""
result_schema.py
----------------
شكل «النتيجة الموحّدة» التي ترجعها معالجات الكليات (process_pdf_adab / process_html_adab / process_elec /
process_civil) ويستهلكها marks_output.register_result ومصدِّر القاعدة. لا يستورد أي معالج.

مفاتيح النتيجة (كلها موجودة دائماً؛ القوائم فارغة والقيم الفردية '' أو None):
    ok             معلومة فقط (لا يعتمد عليها process_single_job).
    records        [dict] علامات الطلاب الموثوقين، كل عنصر:
                     num (int) · name · theory · practical · total · total_source · name_note
                     page · seq · row_in_file · subject · year (رقم نصاً بلا «س») · dept_csv
                   theory / practical / total: رقم، أو نص (حالة: غائب، حجب…)، أو None (خلية فارغة).
                   total_source: 'file' | 'computed_sum' | None.
    issues         تقارير بصيغة failed_subjects (تُضاف أولاً إلى التقرير).
    suspects       [(num, name)]                       تحذير فقط، الطالب في records.
    كل القوائم التالية عناصرها قواميس بكل بيانات الصف (ROW_FIELDS: num, id_raw, id_approx, name, name_note, theory,
    practical, total, total_source, page, seq, row_in_file, mark_raw, damaged) مضافاً إليها ما يخص القائمة:
    unnumbered     بلا رقم قابل للقراءة؛ + where («رقم امتحاني غير صالح (م 5، صفحة 2)» أو '').
    approx         رقم تقريبي (آداب فقط).
    duplicates     رقم مكرر لم يُدمج (المدمج بصمت لا يدخل)؛ + notes.
    unmarked       رقمه سليم وبلا علامة (كل الكليات)؛ + subject, year, dept, notes.
    empty_names    [(num, total)]                      علامة مسجَّلة باسم تالف/فارغ (تنبيه مستقل).
    merged_count   عدد الصفوف التي أُسقطت بالدمج الصامت (لفحص الاكتمال).
    skipped        صفوف تالفة (كل الكليات)؛ + reason.
    enrolled_count «المسجل» في الملف؛ None إن لم يوجد.
    file_meta      بيانات الملف بعد التوحيد (FILE_META_KEYS): subject, subject_raw, dept_csv, study_year,
                   term_raw, term (1|2|None), academic_year_raw, academic_year ('YYYY-YYYY'|None), semester_raw, semester (1|2|3|None),
                   results_date, enrolled_count, evidence.
    file_counts    {'rows_in_file','rows_loaded','rows_skipped'} لجدول files:
                   rows_in_file = rows_loaded + rows_skipped + merged_count.
    subject / dept_csv / dept_label / year / mark_year / source
    min_id         الحد الأدنى للرقم؛ None = بلا حد (ملفات HTML).
"""

import os

from marks_output import MIN_VALID_ID


# مفاتيح file_meta التي يرجعها كل قارئ (انظر READER_CONTRACT.md). المستخرج يضيف: term وacademic_year وsemester.
READER_META_KEYS = ('subject', 'subject_raw', 'dept_csv', 'study_year', 'term_raw', 'academic_year_raw',
                    'semester_raw', 'results_date', 'enrolled_count', 'evidence')
FILE_META_KEYS = READER_META_KEYS + ('term', 'academic_year', 'semester')


def make_issue(source, reason, subject_raw='', subject_resolved='', dept='', year='', details=None):
    return {'file': os.path.basename(source), 'reason': reason,
            'subject_raw': subject_raw, 'subject_resolved': subject_resolved,
            'dept': dept, 'year': year, 'details': details or []}


def empty_file_meta():
    """file_meta بكل مفاتيح عقد القارئ (القيمة None أو '' عند الغياب). تستعمله كل المعالجات لبناء ما ترجعه."""
    return {'subject': '', 'subject_raw': '', 'dept_csv': '', 'study_year': None, 'term_raw': None,
            'academic_year_raw': None, 'semester_raw': None, 'results_date': None, 'enrolled_count': None,
            'evidence': {}}


def make_result(source, **kw):
    base = {
        'ok': False, 'records': [], 'issues': [],
        'suspects': [], 'unnumbered': [], 'approx': [], 'duplicates': [],
        'unmarked': [], 'skipped': [], 'empty_names': [], 'merged_count': 0, 'enrolled_count': None,
        'file_meta': {}, 'file_counts': {'rows_in_file': 0, 'rows_loaded': 0, 'rows_skipped': 0},
        'subject': '', 'dept_csv': '', 'dept_label': '', 'year': '', 'mark_year': '',
        'min_id': MIN_VALID_ID, 'source': source,
    }
    base.update(kw)
    return base
