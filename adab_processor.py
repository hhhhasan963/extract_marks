"""
adab_processor.py
-----------------
معالج ملفات كلية الآداب (PDF وHTML). يقرأ الملف ويرجّع **نتيجة منظَّمة** دون أن يعرف شيئاً عن تلغرام
أو عن تجميع العلامات أو تصدير CSV — هذا كله في bot.py (كما في elec_processor و civil_processor).

نقاط الدخول:
    load_subs_data()                       ← قاموس المواد من subs.json
    process_pdf_adab(pdf_path, subs_data)  ← النتيجة الموحّدة (dict؛ انظر result_schema.py)
    process_html_adab(html_path)           ← النتيجة الموحّدة (min_id=None: ملفات HTML بلا حد أدنى)

القارئان read_pdf_adab / read_html_adab يرجعان (rows, file_meta, issues) بعقد القارئ (READER_CONTRACT.md)، ثم يمرّر
process_* النتيجة إلى المستخرج المشترك extractor.build_result الذي يصنّف الفارغ والمكرر ويوحّد الحالات والدورة.
القارئ هنا لا يحكم على التكرار ولا على الفراغ ولا يوحّد النص.
"""

import json
import logging
import os
import re
from io import StringIO

import pdfplumber

from name_fixer import name_from_cell_ex, strip_name_notes
from pdf_names import cell_text_ex
from status_utils import classify_status, status_clean
from result_schema import empty_file_meta, make_issue, make_result
from marks_output import MIN_VALID_ID
from extractor import build_result
from subject_resolver import (
    parse_filename,
    resolve_subject,
    is_explicitly_unknown,
    year_warning_needed,
    DEPT_MAPPING,
)

log = logging.getLogger(__name__)


# ══════════════════════════════════════════
# تحميل subs.json
# ══════════════════════════════════════════


def load_subs_data():
    paths_to_try = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'subs.json'),
        'subs.json',
    ]
    for path in paths_to_try:
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            log.error(f"❌ subs.json تالف: {e} — سيعمل بالقاموس فقط")
            return None
        problems = _validate_subs(data)
        if problems is None:
            log.error("❌ subs.json ليس قاموساً في المستوى الأول — سيعمل بالقاموس فقط")
            return None
        if problems:
            log.warning("⚠️  subs.json: بنية غير متوقعة (%d مشكلة) — قد تظهر مواد غير محلولة؛ أمثلة: %s",
                        len(problems), '؛ '.join(problems[:3]))
        log.info(f"✅ تم تحميل subs.json: {path}")
        return data
    log.warning("⚠️  subs.json غير موجود — سيعمل بالقاموس فقط")
    return None


def _validate_subs(data):
    """يفحص بنية subs.json: {'<رمز القسم>': {'1'..'5': [اسم مادة، ...]}}.
    يرجع None إن لم يكن dict، وإلا قائمة المشاكل (فارغة = سليم)."""
    if not isinstance(data, dict):
        return None
    problems = []
    for dept, years in data.items():
        if not isinstance(years, dict):
            problems.append(f'{dept}: القيمة ليست قاموس سنوات')
            continue
        for y, subjects in years.items():
            if not str(y).isdigit():
                problems.append(f'{dept}: مفتاح سنة غير رقمي «{y}»')
            elif not isinstance(subjects, list) or not all(isinstance(x, str) for x in subjects):
                problems.append(f'{dept}/{y}: ليست قائمة أسماء مواد')
    return problems


# ══════════════════════════════════════════
# استخراج بيانات الطلاب من PDF
# ══════════════════════════════════════════


def parse_int(val):
    def _one(txt):
        txt = txt.strip()
        if 'E+' in txt or 'e+' in txt:
            return int(float(txt)), True
        return int(txt), False

    try:
        return _one(str(val).replace('\n', ''))
    except Exception:
        pass
    # خلية فيها نص ترويسة ملتصق + الرقم على سطر آخر (مثل «الجامعي\n3565»: كلمة من ترويسة عمود
    # متكسّرة بسطرين نزلت إلى أول صف بيانات). نأخذ الرقم إن كان وحيداً، وإلا يبقى الصف كما هو.
    found = []
    for line in str(val).splitlines():
        try:
            found.append(_one(line))
        except Exception:
            pass
    return found[0] if len(found) == 1 else (None, False)


def detect_format(tables):
    for table in tables:
        if not table:
            continue
        header = table[0]
        if not header or len(header) < 3:
            continue
        h = [str(c or '').replace('\n', ' ').strip() for c in header]
        if len(header) >= 4:
            return '4col_new' if 'مقر' in h[0] else '4col_old'
        return '3col'
    return '3col'


def _column_bounds(table_obj):
    """حدود x لكل عمود، مأخوذة من أي صف فيه خلية هذا العمود."""
    bounds = {}
    for row in table_obj.rows:
        for j, c in enumerate(row.cells):
            if c is not None and j not in bounds:
                bounds[j] = (c[0], c[2])
    return bounds


def _cell_bbox(table_obj, row_idx, col_idx, bounds=None):
    """
    حدود خلية (صف، عمود) في جدول pdfplumber، أو None إن لم تتوفر.
    إن كانت الخلية ناقصة (None) لأن حدود الجدول غير منتظمة (يحدث في آخر صف بالصفحة مثلاً)
    نبنيها من حدود العمود (من الصفوف الأخرى) والامتداد العمودي للصف نفسه.
    """
    try:
        cells = table_obj.rows[row_idx].cells
        c = cells[col_idx]
        if c is not None:
            return c
        if bounds and col_idx in bounds:
            existing = [x for x in cells if x is not None]
            if existing:
                return (bounds[col_idx][0], min(x[1] for x in existing),
                        bounds[col_idx][1], max(x[3] for x in existing))
    except Exception:
        pass
    return None


def _complete_row(page, table_obj, row_idx, row, bounds):
    """
    يعيد الصف بعد ملء قيمه الناقصة (None) بقراءة حروفها بموضعها، إن كان فيه خلية واحدة على الأقل مقروءة.
    الصف الفارغ كله أو الخلية التي لا حروف فيها يبقيان كما هما.
    """
    if not row or all(v is None for v in row) or all(v is not None for v in row):
        return row
    out = list(row)
    for j, v in enumerate(row):
        if v is None:
            bb = _cell_bbox(table_obj, row_idx, j, bounds)
            if bb:
                txt, _ = cell_text_ex(page, bb)
                out[j] = txt or None
    return out


_HEADER_WORDS = {'الرقم', 'الجامعي', 'الرقمالجامعي', 'العلامة', 'اسمالطالب', 'الاسم', 'الاسموالشهرة',
                 'النظري', 'العملي', 'المقر', 'مقرالجامعي'}


def _is_header_row(row):
    """صف ترويسة الجدول: خلية على الأقل نصها (بلا فراغات) كلمة عنوان معروفة، بالاتجاه العادي أو المعكوس
    (بعض الملفات تخزّن الترويسة بحروف كل كلمة معكوسة). الصف غير الترويسة بلا رقم يصل المستخرج ليحكم عليه."""
    for cell in row:
        words = str(cell or '').split()
        if not words:
            continue
        straight = ''.join(words)
        per_word = ''.join(w[::-1] for w in words)     # كل كلمة معكوسة الحروف (ترتيب الكلمات سليم)
        whole = straight[::-1]
        if straight in _HEADER_WORDS or per_word in _HEADER_WORDS or whole in _HEADER_WORDS:
            return True
    return False


# ══════════════════════════════════════════
# معالجة HTML
# ══════════════════════════════════════════


DEPT_MAPPING_HTML = {
    'اللغة العربية': 'arabic',
    'اللغة الانكليزية': 'english',
    'اللغة الفرنسية': 'french',
    'اللغة الفارسية': 'persian',
    'الجغرافية': 'geography',
    'التاريخ': 'history',
    'الفلسفة': 'philosophy',
    'الآثار': 'archaeology',
    'علم الاجتماع': 'sociology',
    'اللغة التركية': 'turkish',
    'علم الحياة': 'biology',
    'الرياضيات': 'math',
    'الكيمياء': 'chemistry',
    'الفيزياء': 'physics',
    'الجيلوجيا': 'geology',
    'الاحصاء الرياضي': 'statistics',
}


def _dept_label(code):
    """اسم القسم العربي: أقسام الآداب من DEPT_MAPPING وأقسام العلوم من خريطة HTML (المعكوسة)، وإلا الرمز نفسه."""
    return DEPT_MAPPING.get(code) or {v: k for k, v in DEPT_MAPPING_HTML.items()}.get(code, code)


def _cell(v):
    """قيمة خلية HTML جاهزة: NaN/فارغ ← None، «صفر» ← 0، numpy ← بايثون، عشري صحيح ← int."""
    import numpy as np
    import pandas as pd
    if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, str):
        v = v.strip()
        if not v:
            return None
        if v == 'صفر':
            return 0
        try:
            return int(v)
        except ValueError:
            return v
    if isinstance(v, float) and v == int(v):
        return int(v)
    return v


# ══════════════════════════════════════════════
# نقاط الدخول الموحّدة: القارئ (read_*) ← المستخرج المشترك (extractor.build_result)
# ══════════════════════════════════════════════

def process_pdf_adab(pdf_path, subs_data):
    """يرجع النتيجة الموحّدة (انظر result_schema.py)."""
    rows, meta, issues = read_pdf_adab(pdf_path, subs_data)
    if not rows and not meta['subject']:                 # فشل قبل معرفة المادة (اسم ملف غير مفهوم، قسم مجهول…)
        return make_result(pdf_path, issues=issues)
    info = parse_filename(pdf_path, subs_data) or {}
    dept_label = _dept_label(meta['dept_csv'])
    mark_year = str(meta['study_year']) if meta['study_year'] else None      # سنة المادة المعتمدة (subs.json، وإلا سنة الملف)
    result = build_result(pdf_path, rows, meta, dept_label=dept_label, year=info.get('year'),
                          mark_year=mark_year, min_id=MIN_VALID_ID, issues=issues)
    return result


def process_html_adab(html_path):
    """يرجع النتيجة الموحّدة؛ ملفات HTML بلا حد أدنى للرقم (min_id=None)."""
    rows, meta, issues = read_html_adab(html_path)
    result = build_result(html_path, rows, meta, dept_label=_dept_label(meta['dept_csv']) if meta.get('dept_csv') else '',
                          min_id=None, issues=issues)
    result['ok'] = bool(meta.get('subject'))
    return result


# ══════════════════════════════════════════════
# قارئ آداب HTML: صفوف + file_meta + issues (READER_CONTRACT.md)
# ══════════════════════════════════════════════

_STAR_NUM_RE = re.compile(r'^(\d+(?:\.\d+)?)\*$')
_FORMAT_YEAR = {'الاول ': 1, 'الثاني ': 2, 'الثالث ': 3, 'الرابع ': 4}              # كما في _process_html_adab


def _printed_value(v):
    """ما طُبع في الخلية كما هو: رقم (int/float بلا تقريب؛ «صفر» ← 0؛ «48*» ← 48 والنجمة لا تُخزَّن)،
    أو نص كما هو بعد _cell (بلا توحيد)، أو None إن كانت الخلية فارغة."""
    c = _cell(v)
    if c is None or isinstance(c, bool):
        return None
    if isinstance(c, (int, float)):
        return c
    m = _STAR_NUM_RE.match(c)
    if m:
        t = m.group(1)
        return float(t) if '.' in t else int(t)
    if re.fullmatch(r'\d+\.\d+', c):
        return float(c)
    return c


def _html_name_note(raw, clean):
    """الملاحظة المحذوفة من طرف الاسم (بادئة/لاحقة فقط)؛ '' إن لم يتغير الاسم أو لم يسهل التقاطها."""
    norm = ' '.join((raw or '').split())
    if not norm or not clean or norm == clean:
        return ''
    if norm.startswith(clean):
        return norm[len(clean):].strip(' -()')
    if norm.endswith(clean):
        return norm[:-len(clean)].strip(' -()')
    return ''


def _html_rows(df, mark_col, suffixes):
    """صفوف القارئ. الأعمدة تُقرأ من الترويسة: «نظري»/«عملي» إن وُجدا، كل خلية كما هي مطبوعة (رقم أو نص أو None للفارغة)؛
    وفي تخطيط «العلامة» الوحيد: theory = total = ما طُبع (رقماً أو نصاً)، وpractical = None."""
    rows, n = [], 0
    for suffix in suffixes:
        c_num, c_name, c_mark = f'الرقم الجامعي{suffix}', f'اسم الطالب{suffix}', f'{mark_col}{suffix}'
        c_th, c_pr = f'نظري{suffix}', f'عملي{suffix}'
        if c_num not in df.columns:
            continue
        for i in range(len(df)):
            num, name, mark = _cell(df[c_num].iloc[i]), _cell(df[c_name].iloc[i]), _cell(df[c_mark].iloc[i])
            # مكان فارغ في آخر الجدول (ليس صفاً): يُتجاهل كلياً ولا يُعدّ في row_in_file
            if (num is None and name is None and mark is None
                    and (c_th not in df.columns or _cell(df[c_th].iloc[i]) is None)
                    and (c_pr not in df.columns or _cell(df[c_pr].iloc[i]) is None)):
                continue
            is_int = isinstance(num, int) and not isinstance(num, bool)
            raw_name = '' if name is None else str(name)
            clean = '' if name is None else strip_name_notes(raw_name)
            total = _printed_value(mark)
            if c_th in df.columns:
                theory = _printed_value(df[c_th].iloc[i])
            elif mark_col == 'العلامة':
                theory = total
            else:
                theory = None
            practical = _printed_value(df[c_pr].iloc[i]) if c_pr in df.columns else None
            n += 1
            rows.append({
                'num': (num or None) if is_int else None,
                'id_raw': '' if num is None else str(num),
                'id_approx': None,
                'name': clean,
                'name_note': _html_name_note(raw_name, clean),
                'damaged': False,
                'theory': theory, 'practical': practical,
                'total': total, 'total_source': 'file' if total is not None else None,
                'mark_raw': '', 'page': None, 'seq': None,
                'row_in_file': n,
            })
    return rows


def _smallest_cell_with(table, needle):
    """نص أصغر خلية في الجدول تحوي needle (فراغاتها مضغوطة) أو ''."""
    best = ''
    for td in table.find_all(['td', 'th']):
        t = ' '.join(td.get_text(' ', strip=True).split())
        if needle in t and (not best or len(t) < len(best)):
            best = t
    return best


def _html_header_meta(table0, meta, subject_text, year_num):
    """يملأ العام والدورة والتاريخ من الترويسة حرفياً؛ ما لا يُفهم ← None + evidence['unresolved_…'] (سؤال للمالك)."""
    import datetime
    ev = meta['evidence']
    full = ' '.join(table0.get_text(' ', strip=True).replace('\u200e', '').replace('\u200f', '').split())

    # المادة والسنة؛ الدليل = السطر المعني حرفياً من الترويسة
    if subject_text:
        m = re.search(r'علامات\s+مقرر\s+.+?(?=\s+لطلاب|$)', full)
        if m and subject_text in m.group(0):
            meta['subject_raw'], ev['subject_raw'] = subject_text, m.group(0)
    if year_num:
        m = re.search(r'لطلاب\s+الصف\s+\S+\s+قسم\s+.+?(?=\s+You\s+see|$)', full)
        if m:
            meta['study_year'], ev['study_year'] = year_num, m.group(0)

    sem_line = re.search(r'الدورة\s+(?:الفصلية\s+)?\S+(?:\s*/\s*العام\s+الدراسي\s+\d{4}\s*-\s*\d{4})?', full)

    # العام الدراسي
    m = re.search(r'العام\s+الدراسي\s+(\d{4})\s*-\s*(\d{4})', full)
    if m:
        meta['academic_year_raw'] = f'{m.group(1)}-{m.group(2)}'
        ev['academic_year_raw'] = sem_line.group(0) if sem_line and m.group(0) in sem_line.group(0) else m.group(0)

    # الدورة الفصلية = دورة التقديم: النص الحرفي (جزء الدورة فقط) بلا تحويل
    m = (re.search(r'الدورة\s+.{1,40}?(?=\s*/|\s+العام\s+الدراسي)', full)
         or re.search(r'الدورة\s+(?:الفصلية\s+)?\S+', full))
    if m:
        meta['semester_raw'] = ' '.join(m.group(0).split())
        ev['semester_raw'] = sem_line.group(0) if sem_line else m.group(0)

    # تاريخ أخذ العلامات (أو «أخذ النتائج من نظام الأتمتة»): يوم/شهر/سنة، يُكتب سنة/شهر/يوم أو يوم/شهر/سنة (قرار المالك)
    m = re.search(r'تاريخ\s+أخذ\s+(?:العلامات|النتائج)[^\d]*?(\d{1,4}/\d{1,2}/\d{1,4})', full)
    if m:
        a, b, c = m.group(1).split('/')
        try:
            if len(a) == 4 and len(c) <= 2:
                d = datetime.date(int(a), int(b), int(c))
            elif len(c) == 4 and len(a) <= 2:
                d = datetime.date(int(c), int(b), int(a))
            else:
                d = None
        except ValueError:
            d = None
        if d:
            meta['results_date'] = d.isoformat()
            ev['results_date'] = m.group(0)
        else:
            ev['unresolved_results_date'] = m.group(0)


def read_html_adab(html_path):
    """قارئ ملفات آداب HTML: يرجع (rows, file_meta, issues). عند الفشل rows=[] وissues فيها السبب."""
    from bs4 import BeautifulSoup
    import pandas as pd

    meta = empty_file_meta()
    try:
        with open(html_path, 'r', encoding='cp1256') as f:
            html_content = f.read()
    except Exception as e:
        return [], meta, [make_issue(html_path, f'فشل قراءة الملف: {e}')]

    try:
        soup = BeautifulSoup(html_content, 'html.parser')
        tables = soup.find_all('table')
        if len(tables) < 2:
            raise ValueError('عدد الجداول أقل من 2')

        nas = pd.read_html(StringIO(tables[0].prettify()))[0]
        db = nas.to_string(index=False)
        sub = db.split(" مقرر ")[1].split("  لطلاب ")[0]
        after_sub = db.split(" مقرر ")[1].split("  لطلاب ")[1]
        year = after_sub.split("قسم ")[0].split("الصف ")[1]
        department = after_sub.split("قسم ")[1].split(" Character")[0]

        year_num = _FORMAT_YEAR.get(year, 0)
        if year_num == 0:
            raise ValueError(f'سنة غير معروفة: {year!r}')

        department = department.split("  ")[0].split(" شعبة")[0].split("Unreadable")[0].strip()
        dep = DEPT_MAPPING_HTML.get(department)
        if not dep:
            raise ValueError(f'قسم غير معروف: {department!r}')

        df = pd.read_html(StringIO(tables[1].prettify()), header=0)[0]

        header_str = ' '.join(map(str, df.columns))
        three_col_sig = ("الرقم الجامعي اسم الطالب العلامة الرقم الجامعي.1 اسم الطالب.1 العلامة.1 "
                         "الرقم الجامعي.2 اسم الطالب.2 العلامة.2")
        if header_str == three_col_sig:
            rows = _html_rows(df, 'العلامة', ['', '.1', '.2'])
        else:
            rows = _html_rows(df, 'مجموع', ['', '.1'])

        meta['subject'], meta['dept_csv'] = sub, dep
        _html_header_meta(tables[0], meta, sub, year_num)
        return rows, meta, []

    except Exception as e:
        return [], empty_file_meta(), [make_issue(html_path, f'خطأ في المعالجة: {e}')]


# ══════════════════════════════════════════════
# قارئ آداب PDF: صفوف + file_meta + issues (READER_CONTRACT.md)
# ══════════════════════════════════════════════


def _pdf_name_note(raw, clean):
    """الملاحظة المحذوفة من طرف الاسم (بادئة/لاحقة فقط)؛ '' إن لم يتغير الاسم أو لم يسهل التقاطها."""
    norm = ' '.join((raw or '').split())
    if not norm or not clean or norm == clean:
        return ''
    if norm.startswith(clean):
        return norm[len(clean):].strip(' -()')
    if norm.endswith(clean):
        return norm[:-len(clean)].strip(' -()')
    return ''


def _cell_text_kind(page, table_obj, ri, col, bounds):
    """نص خلية علامة (cell_text_ex) ← (النص بعد status_clean بلا توحيد، النوع من classify_status)."""
    bb = _cell_bbox(table_obj, ri, col, bounds)
    if not bb:
        return '', 'empty'
    txt = cell_text_ex(page, bb)[0]
    return status_clean(txt), classify_status(txt)[1]


def _status_text(page, table_obj, ri, cols, bounds):
    """نفس قرار _status_from_cells (أول خلية نوعها known/unknown) لكن بنص الخلية المنظَّف بلا توحيد؛ None إن لم توجد."""
    for col in cols:
        text, kind = _cell_text_kind(page, table_obj, ri, col, bounds)
        if kind in ('known', 'unknown'):
            return text
    return None


def _grade_cell(page, table_obj, ri, col, bounds, parsed):
    """خلية نظري/عملي كما هي مطبوعة: رقم إن حُلِّل، أو نص حالة (known/unknown) منظَّف، أو None (فارغة أو غير مقروءة)."""
    if parsed is not None:
        return parsed
    text, kind = _cell_text_kind(page, table_obj, ri, col, bounds)
    return text if kind in ('known', 'unknown') else None


def extract_students(pdf_path):
    """صفوف القارئ مع theory/practical/total/total_source/page/row_in_file (التصنيف والتخطي في المستخرج المشترك)."""
    records = []
    fmt = None
    n = 0
    with pdfplumber.open(pdf_path) as pdf:
        for page_no, page in enumerate(pdf.pages, 1):
            found = page.find_tables()
            tables = [t.extract() for t in found]
            if not tables:
                continue
            if fmt is None:
                fmt = detect_format(tables)
            for table_obj, table in zip(found, tables):
                bounds = _column_bounds(table_obj)
                for ri, row in enumerate(table):
                    if not row:
                        continue
                    row = _complete_row(page, table_obj, ri, row, bounds)
                    if fmt in ('4col_old', '4col_new') and len(row) >= 4:
                        if fmt == '4col_old':
                            amali_r, nazari_r, name_r, id_r = row[0], row[1], row[2], row[3]
                            name_col, th_col, pr_col = 2, 1, 0
                            grade_cols = (0, 1)
                        else:
                            id_r, name_r, nazari_r, amali_r = row[0], row[1], row[2], row[3]
                            name_col, th_col, pr_col = 1, 2, 3
                            grade_cols = (2, 3)
                        sid, sid_approx = parse_int(id_r)
                        nazari, _ = parse_int(nazari_r)
                        amali, _ = parse_int(amali_r)
                        if nazari is None or amali is None:
                            if sid is None and _is_header_row(row):
                                continue
                            total = _status_text(page, table_obj, ri, grade_cols, bounds)
                            total_source = 'file' if total is not None else None
                            mark_raw = f'{nazari_r or ""} / {amali_r or ""}'
                        else:
                            total, total_source, mark_raw = nazari + amali, 'computed_sum', ''
                        theory = _grade_cell(page, table_obj, ri, th_col, bounds, nazari)
                        practical = _grade_cell(page, table_obj, ri, pr_col, bounds, amali)
                        raw_name = str(name_r).strip().replace('\n', ' ')
                        name, damaged = name_from_cell_ex(page, _cell_bbox(table_obj, ri, name_col, bounds), raw_name)
                    elif fmt == '3col' and len(row) == 3:
                        grade_r, name_r, id_r = row[0], row[1], row[2]
                        sid, sid_approx = parse_int(id_r)
                        grade, _ = parse_int(grade_r)
                        if grade is None:
                            if sid is None and _is_header_row(row):
                                continue
                            total = _status_text(page, table_obj, ri, (0,), bounds)
                        else:
                            total = grade
                        total_source = 'file' if total is not None else None
                        mark_raw = str(grade_r or '') if grade is None and total is None else ''
                        theory, practical = total, None
                        raw_name = str(name_r).strip().replace('\n', ' ')
                        name, damaged = name_from_cell_ex(page, _cell_bbox(table_obj, ri, 1, bounds), raw_name)
                    else:
                        continue
                    n += 1
                    records.append({
                        'num': None if sid_approx else sid, 'id_approx': sid if sid_approx else None,
                        'id_raw': str(id_r or '').strip(), 'name': name,
                        'name_note': _pdf_name_note(raw_name, name),
                        'damaged': bool(damaged) and sid is not None,
                        'theory': theory, 'practical': practical,
                        'total': total, 'total_source': total_source,
                        'mark_raw': mark_raw, 'page': page_no, 'seq': None, 'row_in_file': n,
                    })
    return records


def read_pdf_adab(pdf_path, subs_data):
    """قارئ ملفات آداب PDF: يرجع (rows, file_meta, issues). السياق (المادة والقسم والسنة) كما يحددها
    اسم الملف وsubs.json؛ العام والدورة والتاريخ وterm غير موجودة في الملف ← None."""
    meta = empty_file_meta()
    fname = os.path.basename(pdf_path)
    try:
        info = parse_filename(pdf_path, subs_data)
    except Exception as e:
        return [], meta, [make_issue(pdf_path, f'خطأ في المعالجة: {e}')]
    if not info:
        return [], meta, [make_issue(pdf_path, 'تعذر تحليل اسم الملف')]

    year, code, csv_file, raw_sub = info['year'], info['dept_code'], info['csv'], info['subject']
    if not csv_file:
        return [], meta, [make_issue(pdf_path, f'كود قسم غير معروف: {code!r}', raw_sub, '', code, year)]

    issues = []
    dept_label = DEPT_MAPPING.get(csv_file, csv_file)
    if is_explicitly_unknown(raw_sub, csv_file):
        issues.append(make_issue(pdf_path, 'مادة مجهولة (مُعرَّفة None في القاموس)', raw_sub, '', dept_label, year))
        subject, matched_year, method = raw_sub, year, 'مجهولة'
    else:
        subject, matched_year, method = resolve_subject(raw_sub, year, code, csv_file, subs_data)

    in_json = False
    if subs_data and csv_file in subs_data:
        in_json = any(subject in subs_data[csv_file].get(y, []) for y in ['1', '2', '3', '4'])
    yr_diff = year_warning_needed(raw_sub, year, csv_file, subject, matched_year, subs_data)
    mark_year = matched_year if in_json else year

    if method == 'غير محلول':
        issues.append(make_issue(pdf_path, 'لم تُعرف المادة', raw_sub, subject, dept_label, year))
    elif not in_json:
        issues.append(make_issue(pdf_path, 'المادة غير موجودة في subs.json', raw_sub, subject, dept_label, year))
    elif yr_diff:
        issues.append(make_issue(pdf_path, f'سنة مختلفة (الملف س{year}، JSON س{matched_year})', raw_sub, subject, dept_label, year))

    meta['subject'], meta['dept_csv'] = subject, csv_file
    ys = str(mark_year).strip()
    if ys.isdigit() and 1 <= int(ys) <= 5:
        meta['study_year'] = int(ys)
        meta['evidence']['study_year'] = 'subs.json' if in_json else f'filename: {fname}'
    if raw_sub:
        meta['subject_raw'] = raw_sub
        meta['evidence']['subject_raw'] = f'filename: {fname}'

    try:
        rows = extract_students(pdf_path)
    except Exception as e:
        issues.append(make_issue(pdf_path, f'خطأ في المعالجة: {e}', raw_sub, subject, dept_label, year))
        return [], meta, issues
    if not rows:
        issues.append(make_issue(pdf_path, 'لم تُستخرج بيانات من الملف', raw_sub, subject, dept_label, year))
        return [], meta, issues
    return rows, meta, issues
