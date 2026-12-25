"""
elec_processor.py
-----------------
معالجة ملفات PDF لكلية الهندسة الكهربائية.

يستخرج بيانات الطلاب من الجداول الداخلية للـ PDF
(القسم والسنة والمادة مستخرجة من نص الصفحة وليس من اسم الملف).

تصحيح الأسماء يتم عبر name_fixer.py المشترك بين الكليات.

الاستخدام:
    from elec_processor import process_elec      # النتيجة الموحّدة (result_schema.py)
    from elec_processor import read_elec         # (rows, file_meta, issues): انظر READER_CONTRACT.md
"""

import difflib
import re
import pdfplumber

from name_fixer import name_from_cell_ex, strip_name_notes
from pdf_names import page_lines, cell_text_ex
from result_schema import empty_file_meta, make_result, make_issue
from extractor import build_result


# ══════════════════════════════════════════════
# تصحيح أحرف اسم المادة — خاص بالكهربا
#
# المشكلة: PDF يخزن بعض الكلمات بأحرف مضاعفة بعد العكس (اا، لل)
# مثال: 'الداارت' → 'الدارات' ، 'اإللكترونية' → 'الإلكترونية'
#
# لإضافة كلمة جديدة: 'الكلمة_الخاطئة': 'الكلمة_الصحيحة',
# ══════════════════════════════════════════════

_SUBJECT_WORD_FIXES = {
    'الداارت':            'الدارات',
    'الداارة':            'الدارة',
    'داارت':              'دارات',
    'داارة':              'دارة',
    'اإللكترونية':        'الإلكترونية',
    'اإللكترونيات':       'الإلكترونيات',
    'وااللكترونية':       'والإلكترونية',
    'اإللكترونية-عام':    'الإلكترونية-عام',
}


def _fix_subject_letters(subject: str) -> str:
    """ينظف اسم المادة من الأحرف المضاعفة الناتجة عن تخزين PDF."""
    words = subject.split()
    return ' '.join(_SUBJECT_WORD_FIXES.get(w, w) for w in words)


# ══════════════════════════════════════════════
# تحليل الرقم الامتحاني
# ══════════════════════════════════════════════

# البادئة الحرفية للرقم الامتحاني: رمز القسم (c, e, m, p, d, co, ct, en, et …) وقد تمتد بحروف إضافية (enn …).
# المقبول: حتى 4 أحرف لاتينية من حروف رموز الأقسام ثم أرقام فقط؛ أي شيء آخر (حرف غريب، رقم بحرف داخله) رقم غير صالح.
_EXAM_PREFIX_LETTERS = 'cemdpotn'
_EXAM_NUMBER_RE = re.compile(rf'(?:[{_EXAM_PREFIX_LETTERS}]{{1,4}}\s*)?(\d+)', re.I)


def _parse_exam_number(exam_number):
    """يحوّل الرقم الامتحاني (قد يحتوي بادئة حرفية مثل e/et/enn) إلى عدد صحيح؛ 0 إن لم يكن رقماً صالحاً."""
    m = _EXAM_NUMBER_RE.fullmatch(str(exam_number).strip())
    return int(m.group(1)) if m else 0


# ══════════════════════════════════════════════
# توحيد الأحرف — للبحث فقط وليس للعرض
# ══════════════════════════════════════════════

def _normalize_arabic(text):
    """
    يوحّد أشكال الأحرف للمقارنة والبحث فقط.
    لا يُطبَّق على أسماء الطلاب أو المواد النهائية.
    """
    text = re.sub(r'[\u0623\u0625\u0622\u0627]', '\u0627', text)
    text = re.sub(r'[\u0629\u0647]',             '\u0647', text)
    text = re.sub(r'[\u064a\u0649]',             '\u064a', text)
    return text


# ══════════════════════════════════════════════
# أنماط الأقسام والسنوات
# ══════════════════════════════════════════════

_DEPT_PATTERNS = [
    (r'الميكاترونيكس',              'mechatronics'),
    (r'ا+ل+\u0643ترونيات الطبيه',  'medical_electronics'),
    (r'الحواسيب',                   'computers'),
    (r'ا+ل+\u0643ترونيه-عام',      'electronics'),
    (r'التحكم\s+و.+تمته',          'control_automation'),
    (r'القياده الكهربائيه',        'electric_drives'),
    (r'الاتصالات|االتصاالت',       'communications'),
    (r'نظم القدره الكهربائيه',     'power_systems'),
    (r'النظم\s+\S*كترونيه',        'electronic_systems'),
]

_YEAR_PATTERNS = [
    (r'\u0627+\u0644?\u0648\u0644\u064a',           '1'),
    (r'\u0627\u0644\u062b\u0627\u0646\u064a\u0647', '2'),
    (r'\u0627\u0644\u062b\u0627\u0644\u062b\u0647', '3'),
    (r'\u0627\u0644\u0631\u0627\u0628\u0639\u0647', '4'),
    (r'\u0627\u0644\u0627\u0631\u0628\u0639\u0647', '4'),
    (r'\u0627\u0644\u062e\u0627\u0645\u0633\u0647', '5'),
]


def _get_dept(dept_name):
    norm = _normalize_arabic(dept_name)
    for pattern, val in _DEPT_PATTERNS:
        if re.search(pattern, norm):
            return val
    return None


def _get_year(year_raw):
    norm = _normalize_arabic(year_raw)
    for pattern, val in _YEAR_PATTERNS:
        if re.search(pattern, norm):
            return val
    return None


def _extract_dept_year(line_reversed):
    """يستخرج القسم والسنة من سطر معكوس."""
    for pattern in [
        r'(.+?)\s*-\s*السنة\s+(\S+)',
        r'(\S+(?:\s+\S+){0,4})\s*-\s*السنة\s+(\S+)',
    ]:
        m = re.search(pattern, line_reversed)
        if m:
            d = _get_dept(m.group(1).strip())
            y = _get_year(m.group(2).strip())
            if d and y:
                return d, y
    return None, None


# ══════════════════════════════════════════════
# مساعدات قراءة الخلايا
# ══════════════════════════════════════════════

_INDIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
_NUMBER_RE = re.compile(r'\d+(?:\.\d+)?')


def _parse_number(text):
    """رقم كما هو مطبوع: int إن لم يكن فيه فاصلة عشرية وإلا float. أي نص آخر (حالة، فراغ، رقم مع حروف) ← None.
    لا تقريب ولا تحويل ولا حساب."""
    t = str(text or '').strip().translate(_INDIC_DIGITS)
    if t.endswith('*'):                       # 48* ⇒ 48 (النجمة لا تُخزَّن)
        t = t[:-1].strip()
    if not _NUMBER_RE.fullmatch(t):
        return None
    return float(t) if '.' in t else int(t)


def _cell_txt(page, cells, idx):
    """نص الخلية رقم idx بمواقع الحروف ('' إن لم توجد الخلية)."""
    if not cells or idx >= len(cells) or not cells[idx]:
        return ''
    return cell_text_ex(page, cells[idx])[0]


def _norm_cell_text(txt):
    """تنظيف الفراغات فقط (طرفية ومتكررة)؛ لا توحيد ولا تصحيح للنص."""
    return re.sub(r'\s+', ' ', txt or '').strip()


def _cell_value(page, cells, idx):
    """ما طُبع في الخلية رقم idx كما هو: رقم (int/float)، أو نص كما طُبع (غائب، محروم، حجب…)، أو None إن كانت فارغة.
    خلية غير موجودة منفصلةً لأنها مدموجة مع ما قبلها (يظهر نص الحالة ممتداً على النهائية والنظري والعملي معاً):
    القيمة المطبوعة فيها هي نص الخلية الممتدة التي تغطيها."""
    txt = ''
    if cells and idx < len(cells):
        c = cells[idx]
        if c is None:
            for j in range(idx - 1, 0, -1):
                if cells[j]:
                    c = cells[j]
                    break
        if c:
            txt = _norm_cell_text(cell_text_ex(page, c)[0])
    if not txt:
        return None
    n = _parse_number(txt)
    return txt if n is None else n


def _name_note(page, bbox):
    """نص الملاحظة التي يحذفها تنظيف الاسم (منقطع، له طلب…) بلا أقواس؛ '' إن لم توجد.
    يقارن نص الخلية قبل strip_name_notes وبعده (بلا تعديل على name_fixer)."""
    if not bbox:
        return ''
    txt = cell_text_ex(page, bbox)[0]
    if not txt:
        return ''
    if re.search(r'\d', txt):      # كما تفعل name_from_cell_ex: الأرقام داخل الاسم نص مخفي تالف
        txt = re.sub(r'\s+', ' ', re.sub(r'\d+', ' ', txt)).strip()
    cleaned = strip_name_notes(txt)
    if cleaned == txt:
        return ''
    sm = difflib.SequenceMatcher(None, txt, cleaned, autojunk=False)
    removed = ''.join(txt[i1:i2] for tag, i1, i2, _j1, _j2 in sm.get_opcodes() if tag in ('delete', 'replace'))
    return re.sub(r'\s+', ' ', re.sub(r'[()\[\]\-\u2013\u2212]+', ' ', removed)).strip()


# «الفصل الدراسي <الأول/الثاني> <سنة>-<سنة>» في الترويسة = دورة التقديم (قرار المالك).
_SEMESTER_RE = re.compile(r'الفصل\s+الدراسي\s+(\S+)(.*)$')


def _parse_semester_line(line):
    """يرجع (semester_raw, academic_year_raw, evidence_text, unresolved) من سطر الترويسة (نصه المنطقي كما يعطيه page_lines).
    semester_raw = جزء الدورة حرفياً («الفصل الدراسي الثاني») دون تحويل (يوحّده المستخرج المشترك).
    academic_year_raw = السنتان بترتيبهما المطبوع («2026-2025»)؛ يوحّدهما المستخرج المشترك."""
    m = _SEMESTER_RE.search(line)
    if not m:
        return None, None, '', {}
    unresolved = {}
    semester_raw = line[m.start():m.end(1)].strip()
    years = re.findall(r'\d{4}', m.group(2).translate(_INDIC_DIGITS))
    academic_year_raw = '-'.join(years) if years else None
    return semester_raw, academic_year_raw, m.group(0).strip(), unresolved


# ══════════════════════════════════════════════
# عناوين أعمدة الجدول: نحدّد الأعمدة من العناوين لا من أرقام ثابتة
# ══════════════════════════════════════════════

_HEADER_LABELS = {_normalize_arabic(k): v for k, v in {
    'م': 'seq',
    'الرقم الامتحاني': 'exam',
    'الاسم والشهرة': 'name',
    'العملي': 'practical',
    'النظري': 'theory',
    'العلامة النهائية': 'final',
    'النتيجة': 'result',
}.items()}

# الترتيب المثبَت على الملفات الحقيقية (من اليسار لليمين في الجدول كما يقرؤه pdfplumber).
# 'final' = (عمود الكتابة، عمود الرقم): عنوان «العلامة النهائية» يمتد على عمودين؛ أيهما الرقم يُثبَت من البيانات (انظر _read_pdf).
_EXPECTED_LAYOUT = {'result': 0, 'final': (1, 2), 'theory': 3, 'practical': 4, 'name': 5, 'exam': 6, 'seq': 7}
_COL_FINAL_WORDS, _COL_FINAL_NUM = _EXPECTED_LAYOUT['final']
_COL_THEORY, _COL_PRACTICAL = _EXPECTED_LAYOUT['theory'], _EXPECTED_LAYOUT['practical']


def _table_layout(page, table_obj):
    """يقرأ صف العناوين (آخر خلية فيه «م») ويرجع {المفتاح: رقم العمود} ('final' ← (من، إلى))؛ None إن لم يوجد صف عناوين."""
    for row in table_obj.rows:
        cells = row.cells
        if not cells or len(cells) < 7:
            continue
        texts = [re.sub(r'\s+', ' ', _normalize_arabic(cell_text_ex(page, c)[0])).strip() if c else '' for c in cells]
        if texts[-1] != _normalize_arabic('م'):
            continue
        layout = {}
        for i, t in enumerate(texts):
            key = _HEADER_LABELS.get(t)
            if key:
                if key in layout:
                    return {'_duplicate': key}
                layout[key] = i
        if 'final' in layout:
            start = end = layout['final']
            while end + 1 < len(texts) and not texts[end + 1]:     # خلايا العنوان الفارغة بعده = بقية عموده المدمج
                end += 1
            layout['final'] = (start, end)
        return layout
    return None


# ══════════════════════════════════════════════
# كشف ملفات الحملة
# ══════════════════════════════════════════════

def _is_grades_file(pages_raw_text):
    """
    يميّز ملفات العلامات عن ملفات الحملة (قاعة الامتحان).
    ملفات الحملة: تحتوي 'قاعة' + 'الرقم الجامعي' بدون علامات.
    """
    combined_rev = (' '.join(pages_raw_text))[::-1]
    has_marks = any(x in combined_rev for x in ['ناجح', 'راسب', 'غياب', 'غائب'])
    has_hall  = 'قاعة' in combined_rev and 'الرقم الجامعي' in combined_rev
    if has_hall and not has_marks:
        return False
    return True


# ══════════════════════════════════════════════
# الدالة الرئيسية
# ══════════════════════════════════════════════

_ABSENT_VALUES = {
    'غائب', 'غياب', 'إيقاف', 'حجب', 'محروم', 'ناجح سابقا',
    'إيقاف تسجيل', 'ايقاف', 'مراجعة', 'تنزيل سابق', 'إيقاف عام',
    'نقل', 'نقل متماثل', 'ترقين قيد', 'لم يسجل', 'نقل من تشرين',
    'ناجح سابقاً', 'تحويل', 'محروم ', 'إيقاف ', '',
}


def _status_text(page, cells):
    """
    نص الحالة غير الرقمية (غياب / محروم / حجب / ناجح سابقاً / تنزيل عام سابق / له علامة سابقة …)
    كما هو مرسوم في الملف (توحّد صيغته لاحقاً canon_status_text؛ وما ليس في جدول التوحيد يُخزَّن كما هو).
    نقرأه بمواقع الحروف (نص الخلية الخام مقلوب فلا يطابق الكلمات العربية).
    الأولوية: عمود العلامة النهائية ثم النظري ثم العملي ثم عمود العلامة كتابةً.
    يرجع '' إن لم نجد نصاً صالحاً.
    """
    if not cells:
        return ''
    for idx in (2, 3, 4, 1):
        if idx >= len(cells):
            continue
        txt = cell_text_ex(page, cells[idx])[0]
        if not txt or txt.replace('.', '').isdigit() or 'فقط' in txt:
            continue       # فارغ، أو رقم، أو علامة مكتوبة بالكلمات («ثلاث و ستون فقط»)
        return txt
    return ''


def _read_pdf(pdf_path):
    """
    يقرأ ملف PDF لكلية الكهربا ويرجع صفوف القارئ بلا أي حكم على التكرار أو الفراغ:
    الدمج والتصنيف كلهما في المستخرج المشترك.

    يرجع: (rows, file_meta, error)
      rows:      list of dict بمفاتيح صف القارئ كلها (READER_CONTRACT.md): num (None = بلا رقم موثوق)، id_raw،
                 id_approx، name، name_note، damaged، theory، practical، total (رقم أو نص كما طُبع أو None للفارغة)،
                 total_source، mark_raw، page، seq، row_in_file.
      file_meta: قاموس بيانات الملف (subject, subject_raw, dept_csv, study_year, term_raw, academic_year_raw,
                 semester_raw, results_date, enrolled_count, evidence) أو None عند الخطأ
      error:     None إذا نجح، أو نص الخطأ إذا فشل
    """
    rows    = []
    dept    = None
    year    = None
    subject = None
    raw_sub = ''
    evidence = {}                 # الحقل ← «ص<n>: النص الحرفي»
    year_src = subject_src = sem_src = None
    semester_raw = academic_year_raw = None
    unresolved = {}
    file_layout = None
    layout_conflict = False

    try:
        with pdfplumber.open(pdf_path) as pdf:
            all_rows  = []
            pages_raw = []

            for page in pdf.pages:
                text = page.extract_text() or ''
                pages_raw.append(text)

                # الترويسة (القسم/السنة/المادة/الفصل): أسطر بترتيب منطقي جاهز من مواقع الحروف.
                # (يكفي قراءتها حتى نجد الأربعة؛ لا حاجة لإعادة العملية في كل صفحة)
                if dept is None or year is None or subject is None or sem_src is None:
                    lines = page_lines(page)
                    if not lines:   # احتياط: نص الصفحة الخام مقلوباً
                        lines = [l.strip()[::-1] for l in text.splitlines() if l.strip()]

                    for rev in lines:
                        if dept is None:
                            d, y = _extract_dept_year(rev)
                            if d and y:
                                dept = d
                                year = y
                                year_src = f'ص{page.page_number}: {rev}'

                        if subject is None:
                            sm = re.search(r'جامع[هة] حلب\s+(.+)', rev)
                            if sm:
                                raw_sub = re.sub(r'^\d+\s*', '', sm.group(1)).strip()
                                subject = _fix_subject_letters(raw_sub)
                                subject_src = f'ص{page.page_number}: {rev}'

                        if sem_src is None:
                            sem, ay, ev, unres = _parse_semester_line(rev)
                            if ev:
                                semester_raw, academic_year_raw, unresolved = sem, ay, unres
                                sem_src = f'ص{page.page_number}: {ev}'

                # الجداول: نحتفظ بحدود خلايا كل صف لقراءة الأسماء بمواقع الحروف
                for table_obj in page.find_tables():
                    lay = _table_layout(page, table_obj)
                    if lay is not None:
                        if file_layout is None:
                            file_layout = lay
                        elif lay != file_layout:
                            layout_conflict = True
                    data = table_obj.extract()
                    table_rows = table_obj.rows
                    for ri, row in enumerate(data):
                        cells = table_rows[ri].cells if ri < len(table_rows) else None
                        all_rows.append((page, row, cells))

            if not _is_grades_file(pages_raw):
                return [], None, 'ملف حملة'

            if not dept or not year or not subject:
                missing = []
                if not dept:    missing.append('القسم')
                if not year:    missing.append('السنة')
                if not subject: missing.append('المادة')
                return [], None, f'تعذّر استخراج: {" و".join(missing)}'

            # أعمدة الجدول تُحدَّد من العناوين؛ أي اختلاف عن الترتيب المثبَت ← سؤال حرِج (لا نخمّن)
            if file_layout is None:
                return [], None, 'تعذّر تحديد عناوين أعمدة الجدول (سؤال حرِج: لا يمكن إثبات أي عمود نظري/عملي/نهائي)'
            if layout_conflict or file_layout != _EXPECTED_LAYOUT:
                return [], None, (f'ترتيب أعمدة الجدول يختلف عن المعتمد أو بين صفحات الملف (سؤال حرِج): {file_layout}')

            bad_final_cols = 0
            for page_obj, row, cells in all_rows:
                if not row or len(row) < 7:
                    continue
                last_cell = str(row[-1] or '').strip()
                if not last_cell.isdigit():
                    continue

                exam_raw  = str(row[6] or '').strip()
                name_raw  = str(row[5] or '').strip()
                final_num = str(row[2] or '').strip()

                name_bbox = cells[5] if cells and len(cells) > 5 else None
                name, damaged = name_from_cell_ex(page_obj, name_bbox, name_raw)
                num  = _parse_exam_number(exam_raw)

                mark = None
                if final_num and final_num not in _ABSENT_VALUES:
                    try:
                        mark = int(float(final_num))
                    except Exception:
                        mark = None

                # total: رقم كما هو مطبوع (بلا تقريب)، أو نص الحالة كما هو (بلا توحيد: يوحّده المستخرج المشترك)،
                # أو None إن كانت الخلية فارغة (بلا علامة؛ لا تُحوَّل إلى «غائب»)
                if mark is not None:
                    total = _parse_number(final_num)
                    if total is None:
                        total = mark
                else:
                    total = _norm_cell_text(_status_text(page_obj, cells)) or None

                # إثبات أن عمود الرقم النهائي رقم وعمود الكتابة كتابة (العنوان يغطي العمودين معاً)
                if ('فقط' in _cell_txt(page_obj, cells, _COL_FINAL_NUM)
                        or _parse_number(_cell_txt(page_obj, cells, _COL_FINAL_WORDS)) is not None):
                    bad_final_cols += 1

                rows.append({
                    'num':          num or None,
                    'id_raw':       exam_raw,
                    'id_approx':    None,
                    'name':         name,
                    'name_note':    _name_note(page_obj, name_bbox),
                    'damaged':      damaged,
                    'theory':       _cell_value(page_obj, cells, _COL_THEORY),
                    'practical':    _cell_value(page_obj, cells, _COL_PRACTICAL),
                    'total':        total,
                    'total_source': 'file' if total is not None else None,
                    'mark_raw':     final_num,
                    'page':         page_obj.page_number,
                    'seq':          int(last_cell),
                    'row_in_file':  len(rows) + 1,
                })

            if bad_final_cols:
                return [], None, (f'عمودا العلامة النهائية (الرقم/الكتابة) لا يطابقان الترتيب المثبَت في {bad_final_cols} صفاً '
                                  f'(سؤال حرِج)')

    except Exception as e:
        return [], None, f'خطأ في قراءة الملف: {e}'

    evidence['study_year'] = year_src
    evidence['subject_raw'] = subject_src
    if semester_raw is not None:
        evidence['semester_raw'] = sem_src
    if academic_year_raw is not None:
        evidence['academic_year_raw'] = sem_src
    for k, v in unresolved.items():
        evidence['unresolved_' + k] = f'{sem_src}' if sem_src else v

    file_meta = empty_file_meta()
    file_meta.update({
        'subject':        subject,
        'subject_raw':    raw_sub,
        'dept_csv':       dept,
        'study_year':     int(year),
        'academic_year_raw': academic_year_raw,
        'semester_raw':   semester_raw,
        'evidence':       evidence,
    })                                    # فصل المادة وتاريخ النتائج و«المسجل» غير مطبوعة في ملفات الكهربا ← None
    return rows, file_meta, None


# ══════════════════════════════════════════════
# نقاط الدخول
# ══════════════════════════════════════════════

def read_elec(pdf_path):
    """نقطة التسليم الموحّدة: ترجع (rows, file_meta, issues).
    ملف الحملة صامت (rows=[] وissues=[])؛ وعند الفشل rows=[] وissues فيها السبب."""
    rows, file_meta, error = _read_pdf(pdf_path)

    if error == 'ملف حملة':                       # صامت (لا issue)
        return [], empty_file_meta(), []
    if error:
        return [], empty_file_meta(), [make_issue(pdf_path, error)]
    if not rows:
        return [], file_meta, [make_issue(pdf_path, 'لم تُستخرج بيانات من الملف')]
    return rows, file_meta, []


def process_elec(pdf_path):
    """يرجع النتيجة الموحّدة (انظر result_schema.py)."""
    rows, meta, issues = read_elec(pdf_path)
    if not rows and not ((meta or {}).get('subject') and meta.get('dept_csv')):
        return make_result(pdf_path, issues=issues)
    return build_result(pdf_path, rows, meta, issues=issues)
