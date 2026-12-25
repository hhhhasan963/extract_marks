"""
civil_processor.py
------------------
معالجة ملفات PDF لكلية الهندسة المدنية (جامعة حلب) — ملف واحد يضم:
  1) الأدوات المشتركة (الأسماء، الحالات، الحروف المركّبة، رقم الطالب).
  2) معالج التنسيق الأول (ترويسة «القسم:» / «السنة X - الفصل Y»؛ 7 أو 8 أعمدة) — process_pdf_civil.
  3) معالج التنسيق الثاني («العنوان ذو السطر الواحد»؛ 6 أو 8 أعمدة) — process_pdf_format2.
  4) الموجِّه process_pdf_civil_any: يجرّب الأول، ثم الثاني **فقط** إن أعاد الأول الرسالة
     «تعذّر استخراج المادة أو القسم»؛ أي خطأ آخر يُعاد كما هو.

نقطة الدخول:
    recs, err = process_pdf_civil_any(path, suspects, locations, diag, details, rows_out)
    الخرج واحد في التنسيقين: (num, name, mark, subject, year, dept_csv).

يستخدم pdf_names.py (الأسماء بمواقع الحروف الفعلية) و name_fixer.py (تصحيح الأسماء وكشف التالف).
"""

import os
import re
import math
import logging
import unicodedata
from collections import Counter

import pdfplumber

from name_fixer import name_from_cell_ex, fix_logical_name
from pdf_names import page_lines, cell_text_ex, _line_logical, _split_lines, _is_invisible
from result_schema import make_result, make_issue
from extractor import build_result
from status_utils import status_clean as _status_clean, status_key as _status_key, classify_status as _canon_status

_log = logging.getLogger(__name__)


# ══════════════════════════════════════════
# 1) الأدوات المشتركة
# ══════════════════════════════════════════


# ══════════════════════════════════════════════
#  أدوات مساعدة
# ══════════════════════════════════════════════

def _norm(text):
    """Arabic Presentation Forms → Unicode عادي"""
    return unicodedata.normalize('NFKC', str(text)) if text else ''


def _arabic_digits(text):
    """تحويل أرقام هندية/عربية → أرقام غربية + توحيد الفاصلة"""
    for i, c in enumerate('٠١٢٣٤٥٦٧٨٩'):
        text = text.replace(c, str(i))
    return text.replace('٫', '.').replace('،', '')


# ══════════════════════════════════════════════
#  كلمات الحالة التي تتسرب في عمود الاسم
# ══════════════════════════════════════════════

_STATUS_WORDS = {
    'راسب', 'ناجح', 'مستجد', 'منقطع', 'محروم',
    'غائب', 'حجب', 'ترقين', 'مرقن', 'مستنفد',
}



def _clean_name_ex(name_str):
    """
    يُنظّف الاسم ويرجع (الاسم_النظيف, الكلمات_المشبوهة).

    لا حذف لكلمات الحالة على مستوى الكلمة — النص الأبيض يُسقط في
    مرحلة استخراج الحروف (pdf_names) قبل أن يصل الاسم هنا. ما يبقى
    مرئي وهو جزء حقيقي من الاسم (كنية «ناجح» مثلاً).
    يُبلَّغ عن كل كلمة حالة مرئية في «المشبوهات» للمراجعة البصرية
    دون حذفها.
    """
    words = _norm(name_str).split()
    suspects = []

    # كلمات ملتصقة بحرف حالة من النهاية (نص مدموج غير أبيض — حالة نادرة)
    result = []
    for w in words:
        cleaned = w
        changed = True
        while changed:
            changed = False
            for sw in _STATUS_WORDS:
                if cleaned.endswith(sw) and len(cleaned) > len(sw):
                    cleaned = cleaned[:-len(sw)]
                    suspects.append(sw)
                    changed = True
        # كلمة منفصلة تطابق كلمة حالة → أبلغ عنها لكن لا تحذفها
        if w in _STATUS_WORDS and w == cleaned:
            suspects.append(w)
        if cleaned:
            result.append(cleaned)

    return ' '.join(result).strip(), suspects


def _clean_name(name_str):
    """نفس _clean_name_ex لكن يرجع الاسم فقط."""
    return _clean_name_ex(name_str)[0]




def _clean_subject_brackets(raw):
    """
    ينظف اسم المادة من الأقواس مع الإبقاء على رقم المادة إن وُجد.

    أمثلة:
      'هندسة المرور وتصميم الطرق )هندسة الطرق )١((' → 'هندسة المرور وتصميم الطرق (1)'
      'الهيدروليك )٢('                               → 'الهيدروليك (2)'
      'مواد البناء واختباراتها'                      → 'مواد البناء واختباراتها'
      'التحليل الرياضي ١'                            → 'التحليل الرياضي ١'  (رقم بلا أقواس → يبقى)
    """
    raw = _norm(raw).strip()

    # ابحث عن أول قوس من أي نوع
    m = re.match(r'^(.*?)\s*[)(]\s*(.*)', raw)
    if not m:
        # لا أقواس → الرقم الملتصق أو المفصول جزء من الاسم، يبقى كما هو
        return raw

    base = m.group(1).strip()
    rest = m.group(2).strip()

    # ── حالة خاصة: اسم منقسم بقوس RTL ──────────────────────────────────
    # في بعض ملفات PDF يظهر اسم المادة مكرراً/منقسماً بسبب ترتيب RTL:
    #   'لجة مياه الصرف الصحي والصناعي )معالجة مياه الصرف الصح'
    # base = 'لجة مياه...' (النصف الأيمن)، rest = 'معالجة مياه...' (النصف الأيسر)
    # الاثنان معاً يشكّلان الاسم الكامل بتداخل جزئي → ندمجهما.
    if rest and not re.match(r'^[\d٠-٩]+$', rest):
        # أطول suffix من rest يطابق prefix من base
        _max = min(len(base), len(rest))
        _ovlp = 0
        for _i in range(_max, 5, -1):
            if rest.endswith(base[:_i]):
                _ovlp = _i
                break
        # عتبة التداخل: ≥6 حروف و≥50% من الجزء الأقصر (تمنع دمجاً عرضياً خاطئاً)
        _shorter = min(len(base), len(rest))
        if _ovlp >= 6 and (_shorter == 0 or _ovlp / _shorter >= 0.5):
            return (rest + base[_ovlp:]).strip()
    # ─────────────────────────────────────────────────────────────────────

    # هل يوجد رقم داخل الأقواس؟
    nums = re.findall(r'[\d٠-٩]+', rest)
    if nums:
        # حوّل أول رقم عربي/هندي → غربي واكتبه كـ (N)
        num_str = nums[0]
        for i, c in enumerate('٠١٢٣٤٥٦٧٨٩'):
            num_str = num_str.replace(c, str(i))
        return f'{base} ({num_str})'
    else:
        # لا رقم → احذف الأقواس والنص بداخلها
        return base or raw




# مفردات الحالات غير الرقمية (الجدول الموحَّد ودوال التنظيف والتصنيف) في status_utils.py.
#   _status_clean / _status_key / _canon_status مستوردة منه بالأسماء نفسها.




def _parse_student_id(raw):
    text = _norm(_arabic_digits(str(raw or ''))).strip()
    try:
        val = int(text)
        return val if val > 0 else None
    except ValueError:
        return None




# حروف مركّبة يُرجعها pdfplumber نصاً مثل '(cid:895)' لأن الخط لا يحمل جدول Unicode لها.
# أرقام cid خاصة بالخط، لذلك المفتاح = (الخط الأساسي بلا بادئة الـ subset، نص الحرف).
# ما ثبت **بقراءة حروف الملف الحقيقي** وصورته فقط يُضاف هنا؛ أي cid آخر يُعلَّم الاسم تالفاً.
#   ('TimesNewRomanPSMT', '(cid:895)') = «لله» في «بالله»
#
# تحذير: قد يظهر الحرف في مخرجات العرض كـ '(598:dic)' لأن نص السطر يُعرَض بترتيب
# مقلوب؛ والنص الخام الحقيقي هو '(cid:895)'. لا تنسخ الرقم من اسم مخرَج؛ اقرأ c['text'] من
# page.chars.
_CID_GLYPHS = {('TimesNewRomanPSMT', '(cid:895)'): 'لله'}
_FONT_PREFIX_RE = re.compile(r'^[A-Z]{6}\+')
_CID_RE = re.compile(r'^\(cid:\d+\)$')
_DAMAGED_NAME_RE = re.compile(r'[A-Za-z0-9:()]')


def _is_white(c):
    """هل لون تعبئة الحرف أبيض (نص غير مرئي على خلفية بيضاء)؟ يدعم Gray وRGB وCMYK."""
    col = c.get('non_stroking_color')
    if col is None:
        return False
    if isinstance(col, (int, float)):
        col = (col,)
    try:
        col = tuple(col)
    except TypeError:
        return False
    if len(col) == 4:                       # CMYK: الأبيض = كل المكوّنات صفر
        return all(v <= 0.01 for v in col)
    return len(col) in (1, 3) and all(v >= 0.99 for v in col)


def _font_base(c):
    """اسم الخط بلا بادئة الـ subset: 'CCHELM+TimesNewRomanPSMT' ← 'TimesNewRomanPSMT'."""
    return _FONT_PREFIX_RE.sub('', c.get('fontname') or '')


def _map_cid_glyphs(chars):
    """يحوّل الحروف المركّبة المعروفة (خط + cid) إلى نصها. يرجع (الحروف, عدد cid المجهولة)."""
    out, unknown = [], 0
    for c in chars:
        t = c['text']
        if _CID_RE.match(t):
            key = (_font_base(c), t)
            if key in _CID_GLYPHS:
                c = dict(c, text=_CID_GLYPHS[key])
            else:
                unknown += 1
        out.append(c)
    return out, unknown


def _looks_damaged(name):
    """اسم يحوي لاتينياً/أرقاماً/أقواساً (مثل '(598:dic)') = قراءة تالفة."""
    return bool(_DAMAGED_NAME_RE.search(name or ''))


def _chars_in(page, bbox):
    """حروف الصفحة التي مركزها داخل bbox (نفس قاعدة pdf_names.cell_text_ex)."""
    x0, top, x1, bottom = bbox
    return [c for c in page.chars
            if x0 <= (c['x0'] + c['x1']) / 2 <= x1
            and top <= (c['top'] + c['bottom']) / 2 <= bottom]


def _add_left_overflow(page, bbox, visible, max_steps=4):
    """
    الأسماء الأطول من خليتها تتجاوز حدّها الأيسر بنقطة أو أقل، فيقع مركز آخر حرف
    (مثل «ي» في «قلعه جي») خارج الخلية ويُهمَل. نضيف الحرف الخارجي فقط إذا:
    حرف عربي (لا رقم ولا فراغ)، على نفس السطر، بنفس حجم أكبر خط في الاسم،
    وملاصق فعلاً للحرف الأيسر الحالي (فجوة < 0.8). هذا يمنع سحب نص الخلية المجاورة.
    """
    x0, top, x1, bottom = bbox
    name_chars = [c for c in visible if c['text'].strip()]
    if not name_chars:
        return visible
    big = max(round(c.get('size', 0)) for c in name_chars)
    pool = [c for c in page.chars
            if not _is_invisible(c) and not _is_white(c)
            and top <= (c['top'] + c['bottom']) / 2 <= bottom
            and (c['x0'] + c['x1']) / 2 < x0 and c['x0'] >= x0 - 12]
    out = list(visible)
    for _ in range(max_steps):
        left = min(c['x0'] for c in out if c['text'].strip())
        cand = [c for c in pool
                if c not in out
                and round(c.get('size', 0)) == big
                and c['text'].strip() and not _norm(c['text']).isdigit()
                and c['x1'] >= left - 0.8 and c['x0'] < left]
        if not cand:
            break
        out.append(max(cand, key=lambda c: c['x1']))
    return out


_ARABIC_LETTERS_RE = re.compile('^[\u0621-\u064A\u0671-\u06D3]+$')


def _extend_name_overflow(page, bbox, visible, max_steps=12, window=40):
    """
    تمديد **واسع** للاسم الأطول من خليته (يُستعمل في التنسيق الثاني فقط، wide_overflow=True).
    الاسم الطويل يتقلّص خطه (10 بدل 12) ويبقى أعرض من خليته، فيمتد فوق الخلية المجاورة:
      * يساراً فوق خلية العلامة/العملي  (مثال: «الشيخ» ← يضيع آخر حرف «خ»)
      * يميناً فوق خلية الرقم            (مثال: «مصطفى» ← يضيع أول حرف «م»)
    نضيف حرفاً خارج الخلية فقط إذا: حرف عربي (أو فراغ) على نفس السطر، بنفس حجم الاسم، وملاصق للحرف
    الحالي (فجوة < 0.8)، ضمن نافذة `window` نقطة. الأرقام واللاتينية (X، 2E+07) لا تُضاف أبداً.
    يعمل متتابعاً (حرفاً بعد حرف) فيعبر فراغاً واحداً إن تبعه حرف ملاصق.
    """
    x0, top, x1, bottom = bbox
    name_chars = [c for c in visible if c['text'].strip()]
    if not name_chars:
        return visible
    big = max(round(c.get('size', 0)) for c in name_chars)

    def eligible(c):
        t = _norm(c['text'])
        if round(c.get('size', 0)) != big:
            return False
        return (t == ' ' or t == '') or bool(_ARABIC_LETTERS_RE.match(t.strip() or 'x'))

    pool = [c for c in page.chars
            if not _is_invisible(c) and not _is_white(c)
            and top <= (c['top'] + c['bottom']) / 2 <= bottom
            and c['x1'] > x0 - window and c['x0'] < x1 + window]
    out = list(visible)
    for side in ('left', 'right'):
        for _ in range(max_steps):
            if side == 'left':
                edge = min(c['x0'] for c in out)
                cand = [c for c in pool if c not in out and eligible(c)
                        and c['x1'] >= edge - 0.8 and c['x0'] < edge]
                pick = max(cand, key=lambda c: c['x1']) if cand else None
            else:
                edge = max(c['x1'] for c in out)
                cand = [c for c in pool if c not in out and eligible(c)
                        and c['x0'] <= edge + 0.8 and c['x1'] > edge]
                pick = min(cand, key=lambda c: c['x0']) if cand else None
            if pick is None:
                break
            out.append(pick)
    return out


def _name_text(page, bbox, info=None, wide_overflow=False):
    """
    نص خلية الاسم بالترتيب المنطقي مع فصل كلمة الحالة (راسب/مستجد/منقطع/ترقين).

    في PDF المدني كلمة الحالة تُكتب بخط أصغر (10) من الاسم (12 أو 13) وعلى ارتفاع
    مختلف قليلاً، وفي الأسماء الطويلة يتراكب الاثنان أفقياً، فيدمج ترتيب المواقع
    حروفهما معاً (قلعه جي + راسب ← «قلرعاهس بج»). لذلك نفصل الحروف الأصغر حجماً
    أولاً، ولا نحذفها إلا إذا كانت تُقرأ فعلاً كلمات حالة (حذر من حذف جزء من اسم).
    يرجع (النص, عدد الأحرف الخفية). info (dict اختياري) يُملأ بـ 'white' = عدد
    الأحرف البيضاء المُسقَطة و'overflow' = عدد الأحرف التي أُضيفت من خارج الخلية بالتمديد الواسع
    (للتشخيص فقط). wide_overflow=True (التنسيق الثاني فقط) يفعّل _extend_name_overflow؛
    الافتراضي False (التنسيق الأول).
    """
    if not bbox:
        return '', 0
    chars = _chars_in(page, bbox)
    visible = [c for c in chars if not _is_invisible(c)]
    dropped = len(chars) - len(visible)

    # كلمة الحالة نص أبيض غير مرئي (والصورة هي الحقيقة): نُسقط كل حرف أبيض مهما كانت
    # الكلمة (راسب/مستجد/مستنفد/…)، لكن لا نُسقطها إن كانت كل الأحرف بيضاء.
    non_white = [c for c in visible if not _is_white(c)]
    if non_white and len(non_white) < len(visible):
        if info is not None:
            info['white'] = info.get('white', 0) + (len(visible) - len(non_white))
        visible = non_white

    visible = _add_left_overflow(page, bbox, visible)
    if wide_overflow:
        before = len(visible)
        visible = _extend_name_overflow(page, bbox, visible)
        if info is not None and len(visible) > before:
            info['overflow'] = info.get('overflow', 0) + (len(visible) - before)
    visible, unknown_cid = _map_cid_glyphs(visible)
    dropped += unknown_cid

    sizes = {round(c.get('size', 0)) for c in visible}
    if len(sizes) > 1:
        big = max(sizes)
        small = [c for c in visible if round(c.get('size', 0)) < big]
        words = _norm(' '.join(_line_logical(ln) for ln in _split_lines(small))).split()
        if words and all(w in _STATUS_WORDS for w in words):
            visible = [c for c in visible if round(c.get('size', 0)) >= big]

    parts = [_line_logical(ln) for ln in _split_lines(visible)]
    return ' '.join(p for p in parts if p), dropped


def _digits_in(page, bbox):
    """الأرقام داخل bbox بترتيبها البصري يساراً←يميناً (الأرقام LTR في هذا PDF)."""
    chars = [c for c in _chars_in(page, bbox) if not _is_invisible(c)]
    chars.sort(key=lambda c: c['x0'])
    return ''.join(c['text'] for c in chars)




# ══════════════════════════════════════════
# 2) معالج التنسيق الأول
# ══════════════════════════════════════════



# ══════════════════════════════════════════════
#  أدوات مساعدة
# ══════════════════════════════════════════════

_ABSENT_VALUES = {
    'غائب', 'غياب', 'إيقاف', 'حجب', 'محروم', 'ناجح سابقا',
    'إيقاف تسجيل', 'ايقاف', 'مراجعة', 'تنزيل سابق', 'إيقاف عام',
    'نقل', 'نقل متماثل', 'ترقين قيد', 'لم يسجل', 'نقل من تشرين',
    'ناجح سابقاً', 'تحويل', '',
}


# ══════════════════════════════════════════════
#  خريطة الأقسام والسنوات
# ══════════════════════════════════════════════

_DEPT_MAP = {
    'الهندسة المدنية العامة':  'civil_general',
    'الهندسة الطبوغرافية':     'topography',
    'الهندسة المائية':          'water',
    'قسم الهندسة الطبوغرافية': 'topography',
}

DEPT_MAPPING_CIVIL = {v: k for k, v in _DEPT_MAP.items()}


# ══════════════════════════════════════════════
#  استخراج ترويسة الصفحة
# ══════════════════════════════════════════════

def _extract_header_f1(page):
    """
    يستخرج (year, subject, dept_code) من ترويسة الصفحة
    باستخدام page_lines() لقراءة مواقع الحروف.
    """
    lines = page_lines(page)
    if not lines:
        raw = page.extract_text() or ''
        lines = [_norm(l.strip()[::-1]) for l in raw.splitlines() if l.strip()]
    else:
        lines = [_norm(l) for l in lines]

    year = subject = dept_code = None

    for line in lines:
        # ── سنة المادة: 'السنة X - الفصل Y' ────────────────────────
        # هذا السطر ثابت لكل الملف ويمثل السنة الدراسية للمادة نفسها.
        # لا تخلط بينه وبين 'الطلاب: السنة X' الذي يتغير بين الصفحات
        # ويمثل سنة الطالب (قد يؤدي طالب السنة 3 مادة من السنة 2).
        if year is None:
            m = re.search(r'السنة\s+(\S+)\s*-\s*الفصل', line)
            if m:
                year = _YEAR_WORDS.get(_unify(m.group(1)))

        # ── المادة + القسم ──────────────────────────────────────────
        if (subject is None or dept_code is None) and 'القسم:' in line:
            m = re.search(r'^(.+?)\s+القسم:\s+(.+)$', line)
            if m:
                subject_raw = m.group(1).strip()
                dept_raw    = m.group(2).strip()
                subject = _clean_subject_brackets(subject_raw)
                for dept_name, code in _DEPT_MAP.items():
                    if dept_name in dept_raw:
                        dept_code = code
                        break
                if dept_code is None:
                    dept_code = re.sub(r'\s+', '_', dept_raw)

    return year, subject, dept_code


def _is_summary_page(page):
    """يكشف صفحة التقرير الختامي."""
    lines = page_lines(page)
    text = _norm(' '.join(lines))
    return 'التقرير الختامي' in text or 'عدد الطلاب الناجحين' in text


# ══════════════════════════════════════════════
#  استخراج العلامة (من النص الخام)
# ══════════════════════════════════════════════

def _parse_mark_raw(raw_val):
    """
    يستخرج العلامة من raw[2] (رقماً).
    الأرقام في PDF المدني تُخزَّن LTR فنقرأ raw مباشرة.
    """
    text = _norm(_arabic_digits(str(raw_val or ''))).strip()
    if not text or text in _ABSENT_VALUES:
        return 'غائب'
    try:
        value = float(text)
        return int(value) if value.is_integer() else value
    except (ValueError, OverflowError):
        return text if text else 'غائب'


def _component_value(page, bbox, raw_val=None):
    """
    خانة مكوّن العلامة (نظري/عملي) ← رقم، أو نص كما طُبع، أو None إن كانت الخلية فارغة فقط (READER_CONTRACT.md).
    رقم (قد يكون كسرياً) ← الرقم؛ «صفر» بالحروف ← 0 (قرار المالك)؛ أي نص آخر (غائب/محروم/…) ← النص بعد
    التنظيف الحالي فقط (status_clean) بلا توحيد. لا تؤثر في قرار العلامة.
    """
    text = _norm(_arabic_digits(str(raw_val or ''))).strip()
    if re.fullmatch(r'صفر|رفص', text):      # extract() يعطي الكلمة مقلوبة (ﺮﻔﺻ ← «رفص»)
        return 0
    num = _parse_number(_AR_LETTERS_ANY.sub('', text))
    if num is not None:
        return num
    logical = text
    if bbox is not None:
        try:
            logical = _norm(_arabic_digits(cell_text_ex(page, bbox)[0])).strip()
        except Exception:
            logical = text
    if not logical:
        return None
    if re.fullmatch(r'صفر|رفص', logical):
        return 0
    return _status_clean(logical) or logical


def _final_mark_ex(raw_val, result_txt, written_txt=''):
    """
    القيمة المخزَّنة كعلامة، كما هي في الملف. يرجع (القيمة, معلومات_الحالة):
      * رقم سالب (-1 نص مخفي تحت التظليل) ← «حجب»؛
      * رقم موجب من عمود «رقماً» ← الرقم، ويغلب أي نص حتى نتيجة «حجب» (الرقمية تُحفظ والنص يُحذف)؛
      * نتيجة (العمود الأول) «حجب» بلا رقم ← «حجب»؛
      * وإلا إن كانت خانة العلامة فارغة (مظلَّلة) تُقرأ الحالة من «كتابةً» وتُوحَّد (status_utils.STATUS_CANON):
        محروم/حرمان ← محروم، إيقاف/إيقاف تسجيل ← إيقاف تسجيل؛ وإن لم يوجد فيها نص حالة صالح فمن الخانة الرقمية نفسها؛
      * نص حالة غير مقروء (garbage) أو لا شيء (خانة فارغة) ← BLANK_MARK مع النوع 'garbage'/'blank' (يرسله القارئ بلا علامة فيحكم المستخرج).
    معلومات_الحالة = None للأرقام والحجب، وإلا (النص_الخام_النظيف, النوع).
    """
    mark = _parse_mark_raw(raw_val)
    if isinstance(mark, int) and mark < 0:
        return 'حجب', None
    if isinstance(mark, int):
        return mark, None
    if (result_txt or '').strip() == 'حجب':
        return 'حجب', None
    if mark == 'غائب':
        value, kind = _canon_status(written_txt)
        if kind in ('empty', 'garbage'):
            # لا نص حالة صالح في «كتابةً»: قد تحمل الخانة الرقمية نفسها نص الحالة (ناجح سابقا، نقل، مراجعة …)
            raw_text = _norm(_arabic_digits(str(raw_val or '')))
            raw_value, raw_kind = _canon_status(raw_text)
            if raw_kind in ('known', 'unknown'):
                return raw_value, (_status_clean(raw_text), raw_kind)
        if kind == 'garbage':
            return BLANK_MARK, (_status_clean(written_txt), kind)
        if kind == 'empty':                              # لا نص ولا رقم: خانة فارغة ← بلا علامة (لا «غائب»)
            return BLANK_MARK, ('(فارغ)', 'blank')
        return value, (_status_clean(written_txt), kind)
    return mark, None


# ══════════════════════════════════════════════
#  استخراج الرقم الجامعي
# ══════════════════════════════════════════════

# ══════════════════════════════════════════════
#  الدالة الرئيسية
# ══════════════════════════════════════════════

# ══════════════════════════════════════════════
#  قراءة الخلايا (أدوات خاصة بالمدني)
# ══════════════════════════════════════════════



def _col_template(cells, idx=(5, 6, 7)):
    """
    نطاقات x لأعمدة الاسم/الرقم/التسلسل إن كانت كلها موجودة.
    idx=(5,6,7) للتنسيق ذي 8 خلايا (الأساسي: عمودا علامة 30/70)، و(4,5,6) للتنسيق ذي 7 خلايا
    (عمود علامة واحد «100%»).
    """
    need = max(idx) + 1
    if cells and len(cells) >= need and all(cells[i] for i in idx):
        return [(cells[i][0], cells[i][2]) for i in idx]
    return None


def _detect_ncols(pdf, max_pages=6):
    """
    عدد خلايا صف البيانات الكامل في هذا الملف: 8 (الأساسي) أو 7 (عمود علامة واحد «100%»).
    يُعدّ فقط الصفوف الكاملة الخلايا (7 غير فارغة على الأقل)، وتُحسم لصالح 7 فقط إن كانت
    أكثر من صفوف الـ8. الافتراضي 8.
    """
    from collections import Counter
    cnt = Counter()
    for page in pdf.pages[:max_pages]:
        if _is_summary_page(page):
            continue
        for tbl in page.find_tables():
            for tr in tbl.rows:
                n = len(tr.cells)
                if n in (7, 8) and sum(1 for c in tr.cells if c) >= 7:
                    cnt[n] += 1
    return 7 if cnt[7] > cnt[8] else 8


# ══════════════════════════════════════════════
#  الدالة الرئيسية
# ══════════════════════════════════════════════

def process_pdf_civil(pdf_path, suspects=None, locations=None, diagnostics=None, rows_out=None):
    """
    يستخرج بيانات الطلاب من ملف PDF لكلية الهندسة المدنية.

    suspects : قائمة اختيارية تُملأ بـ (رقم، اسم) للأسماء التالفة.
    rows_out : قائمة اختيارية تُملأ بصف موحّد لكل طالب في الملف (بما فيه ما رقمه غير مقروء أو علامته فارغة)
               بالشكل الذي يستقبله extractor.build_result؛ القارئ لا يصنّف: المستخرج يحكم.
    locations: dict اختياري يُملأ بـ {رقم: (رقم_الصفحة_من_1, (x0, top, x1, bottom))}
               لاقتطاع صورة الصف كاملاً (للتحقق البصري). يعمل حتى مع الصفوف
               الناقصة الخلايا.

    diagnostics: dict اختياري (تشخيصي، لا يغيّر النتيجة) يُملأ بـ:
        status_raw        Counter: الصيغ الخام لنص الحالة قبل التوحيد (لصفوف الحالة غير الرقمية)
        status_final      Counter: الحالات النهائية المخزَّنة بعد التوحيد
        status_unknown    list[(رقم, نص, نوع)]: حالات غير معروفة أو نص غير عربي
        hajb              int: عدد صفوف «حجب»
        name_suspects     list[dict]: أسماء فيها كلمة حالة مرئية (num, page, name, suspects) — للمراجعة فقط، لا حذف
                          ← هنا يظهر خطأ «كنية تطابق كلمة حالة» (مثل «ناجح»)
        white_chars       int: إجمالي الأحرف البيضاء المُسقَطة من خلايا الأسماء
        rows_with_white   int: عدد الصفوف التي فيها أحرف بيضاء

    يرجع: (records, error)
      records: list of (num, name, mark, subject, year, dept_csv)
      error:   None إذا نجح، نص الخطأ إذا فشل

    ملاحظات على سلوك pdfplumber مع هذه الملفات:
      * آخر صف في كثير من الصفحات تُفقد فيه خلايا الاسم والرقم والتسلسل (None)؛
        نعيد بناء حدودها من أعمدة صف سليم ونقرأ الحروف مباشرة.
      * العلامة «حجب»: خانات العلامة تكون مظلَّلة (نص مخفي مثل -1)، فتُخزَّن
        «حجب» كما في الملف بدل الرقم السالب.
    """
    results = []
    if diagnostics is not None:
        from collections import Counter
        diagnostics.update(status_raw=Counter(), status_final=Counter(), status_unknown=[],
                           hajb=0, name_suspects=[], white_chars=0, rows_with_white=0)

    try:
        with pdfplumber.open(pdf_path) as pdf:
            # سنة المادة وقسمها واسمها: ثابتة لكل الملف — تُقرأ مرة واحدة
            # سنة المادة = 'السنة X - الفصل Y' (ثابتة)
            # ≠ سنة الطالب = 'الطلاب: السنة X' (تتغير بين الصفحات، غير مطلوبة)
            if not pdf.pages:
                return [], 'الملف لا يحتوي صفحات (تالف أو مبتور)'
            year, subject, dept_code = _extract_header_f1(pdf.pages[0])

            if not subject or not dept_code:
                return [], 'تعذّر استخراج المادة أو القسم'

            if not year:
                return [], 'تعذّر استخراج سنة المادة'

            ncols = _detect_ncols(pdf)                    # 8 (الأساسي) أو 7 (عمود علامة واحد)
            name_i, id_i, seq_i = (5, 6, 7) if ncols == 8 else (4, 5, 6)
            if diagnostics is not None:
                diagnostics['columns'] = ncols

            template = None   # نطاقات أعمدة الاسم/الرقم/التسلسل من آخر صف سليم

            for page_no, page in enumerate(pdf.pages, start=1):
                if _is_summary_page(page):
                    continue

                for tbl in page.find_tables():
                    rows  = tbl.extract()
                    trows = tbl.rows

                    for ri, row in enumerate(rows):
                        if not row or len(row) < 7 or ri >= len(trows):
                            continue

                        cells = list(trows[ri].cells)
                        tpl = _col_template(cells, (name_i, id_i, seq_i))
                        if tpl:
                            template = tpl

                        name_bbox = cells[name_i] if len(cells) > name_i else None
                        id_raw, seq_raw = row[-2], row[-1]

                        # صف ناقص الخلايا: نعيد بناء الحدود من أعمدة صف سليم
                        if name_bbox is None and template and len(cells) >= ncols:
                            top, bottom = trows[ri].bbox[1], trows[ri].bbox[3]
                            name_bbox = (template[0][0], top, template[0][1], bottom)
                            id_raw  = _digits_in(page, (template[1][0], top, template[1][1], bottom))
                            seq_raw = _digits_in(page, (template[2][0], top, template[2][1], bottom))

                        seq = _norm(_arabic_digits(str(seq_raw or ''))).strip()
                        if not seq.isdigit():
                            continue

                        # ── الاسم: بمواقع الحروف + فصل كلمة الحالة ─────
                        row_info = {}
                        raw_from_pos, dropped = _name_text(page, name_bbox, row_info)
                        name, suspect_words = _clean_name_ex(raw_from_pos)
                        if not name:
                            name_raw = str(row[name_i] or '')
                            name, _d = name_from_cell_ex(page, name_bbox, name_raw)
                            name = _clean_name(name)
                            damaged = _d or _looks_damaged(name)
                        else:
                            name = fix_logical_name(name)
                            damaged = dropped > 0 or _looks_damaged(name)

                        if not re.search(r'[\u0621-\u064A]', name):
                            damaged = True      # اسم بلا أي حرف عربي (مثل أرقام فقط) = عطب يجب أن يُبلَّغ

                        num = _parse_student_id(id_raw)

                        # ── العلامة ────────────────────────────────────
                        result_txt = written_txt = ''
                        if len(cells) > 1 and cells[0]:
                            result_txt = _norm(cell_text_ex(page, cells[0])[0]).strip()
                        if len(cells) > 1 and cells[1]:
                            written_txt = _norm(cell_text_ex(page, cells[1])[0]).strip()
                        mark, status_info = _final_mark_ex(row[2], result_txt, written_txt)
                        blank = mark == BLANK_MARK and status_info and status_info[1] in ('garbage', 'blank')
                        if blank:                          # علامة فارغة/غير مقروءة ← بلا علامة (لا «غائب»)
                            mark = None
                        # مكوّنا العلامة: الخلية 3 = عمود ٨٠ % = النظري، الخلية 4 = عمود ٢٠ % = العملي
                        # (قرار المالك). تنسيق السبعة أعمدة لا يحويهما ⇒ None. لا تؤثر في قرار العلامة.
                        theory = practical = None
                        if ncols == 8 and len(row) >= 5:
                            theory = _component_value(page, cells[3] if len(cells) > 3 else None, row[3])
                            practical = _component_value(page, cells[4] if len(cells) > 4 else None, row[4])
                        if not num:                       # صف طالب حقيقي (له تسلسل) رقمه غير مقروء: لا يضيع
                            if rows_out is not None:
                                rows_out.append({'num': None, 'id_raw': str(id_raw or ''), 'name': name, 'damaged': False,
                                                 'mark': mark, 'mark_raw': str(row[2] or ''), 'page': page_no,
                                                 'seq': int(seq), 'subject': subject, 'year': year, 'dept': dept_code,
                                                 'theory': theory, 'practical': practical,
                                                 'single_mark': ncols != 8})
                            continue
                        if blank:
                            if rows_out is not None:
                                rows_out.append({'num': num, 'id_raw': str(num), 'name': name, 'damaged': False,
                                                 'mark': None, 'mark_raw': '' if status_info[1] == 'blank' else status_info[0],
                                                 'page': page_no, 'seq': int(seq),
                                                 'subject': subject, 'year': year, 'dept': dept_code,
                                                 'theory': theory, 'practical': practical,
                                                 'single_mark': ncols != 8})
                            continue

                        if diagnostics is not None:
                            if row_info.get('white'):
                                diagnostics['white_chars'] += row_info['white']
                                diagnostics['rows_with_white'] += 1
                            if suspect_words:
                                diagnostics['name_suspects'].append({
                                    'num': num, 'page': page_no,
                                    'name': name,
                                    'suspects': suspect_words})
                            if mark == 'حجب':
                                diagnostics['hajb'] += 1
                            elif status_info is not None:
                                raw_txt, kind = status_info
                                diagnostics['status_raw'][raw_txt or '(فارغ)'] += 1
                                diagnostics['status_final'][mark] += 1
                                if kind in ('unknown', 'garbage'):
                                    diagnostics['status_unknown'].append((num, raw_txt, kind))

                        results.append((num, name, mark, subject, year, dept_code))
                        if rows_out is not None:
                            rows_out.append({'num': num, 'id_raw': str(num), 'name': name, 'damaged': bool(damaged),
                                             'mark': mark, 'mark_raw': '', 'page': page_no, 'seq': int(seq),
                                             'subject': subject, 'year': year, 'dept': dept_code,
                                             'theory': theory, 'practical': practical,
                                             'single_mark': ncols != 8})
                        if locations is not None:
                            rb = trows[ri].bbox
                            locations[num] = (page_no, (tbl.bbox[0], rb[1], tbl.bbox[2], rb[3]))
                        if damaged and suspects is not None:
                            suspects.append((num, name))

    except Exception as e:
        _log.debug('civil_processor traceback', exc_info=True)
        msg = str(e).splitlines()[0] if str(e) else type(e).__name__
        return [], f'خطأ في قراءة الملف: {msg}'

    return results, None


def report_registered_count(pdf_path):
    """
    إجمالي «المسجل» المكتوب في صفحة التقرير الختامي (آخر صفحة)، أو None.
    فحص آلي لاكتمال الاستخراج: يجب أن يساوي عدد السجلات الناتجة.
    """
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in reversed(pdf.pages):
                if not _is_summary_page(page):
                    continue
                text = _arabic_digits(_norm(' '.join(page_lines(page))))
                m = re.search(r'المسجل\s+(\d+)', text)
                if m:
                    # page_lines تعكس الأرقام العربية-الهندية متعددة الخانات
                    # (٤٠ ← 04)، فنعيد قلبها هنا.
                    return int(m.group(1)[::-1])
    except Exception:
        return None
    return None


# ══════════════════════════════════════════
# 3) معالج التنسيق الثاني
# ══════════════════════════════════════════



# الرسالة التي يعيدها المعالج حين لا يعرف الترويسة (يستعملها الموجِّه process_pdf_civil_any للتحويل بين التنسيقين).
UNSUPPORTED_HEADER = 'تعذّر استخراج المادة أو القسم'

# ── قواعد القرار (قابلة للتغيير من هنا فقط) ───────────────────────────
# قيمة صف لا نتيجة فيه ولا علامة ولا كتابة (خانات فارغة في الملف): لا تُدمج في «غائب».
BLANK_MARK = 'غير محدد'
_PASS_THRESHOLD = 60      # للتشخيص فقط (diag['result_mismatch'])

_DEPT_RULES = [           # (مفتاح بعد توحيد الهمزات، ملف القسم) — الترتيب مهم
    ('الاختصاص العام', 'civil_general'),
    ('المدنية العامة',  'civil_general'),
    ('مدني عام',       'civil_general'),
    ('طبوغراف',        'topography'),
    ('مائي',           'water'),
]
# سنة المادة بالكلمات (مفاتيح موحّدة الهمزات) — تُستعمل مع التنسيقين عبر _unify()
_YEAR_WORDS = {
    'الاولى': '1', 'الثانية': '2', 'الثالثة': '3',
    'الرابعة': '4', 'الاربعة': '4', 'الخامسة': '5',
}

# تخطيط الأعمدة حسب عدد الخلايا في الصف.
_LAYOUTS = {
    8: dict(result=0, written=1, mark=2, theory=3, practical=4, name=5, id=6, seq=7),
    6: dict(result=0, written=1, mark=2, theory=None, practical=None, name=3, id=4, seq=5),
}


def _unify(s):
    """توحيد الهمزات للمقارنة فقط."""
    return re.sub('[\u0623\u0625\u0622]', '\u0627', _norm(s)).strip()


# ══════════════════════════════════════════════
#  الترويسة (سطر العنوان)
# ══════════════════════════════════════════════

_TITLE_RE = re.compile(r'نتائج\s+امتحان\s+(.+)$')                       # لا يطابق «نتائج امتحانات العام»
_SPLIT_RE = re.compile(r'^(.*?)\s*[-\u2013\u2014]\s*([^-\u2013\u2014]+)$')   # آخر شرطة، بفراغات أو بدونها


def parse_title(line):
    """
    'نتائج امتحان معلوماتية 1 السنة الثانية - طبوغرافيا'  → ('معلوماتية 1', '2', 'topography')
    'نتائج امتحان الاقتصاد الهندسي والعقود الخامسة - مائية' → ('الاقتصاد الهندسي والعقود', '5', 'water')
    'نتائج امتحان اللغةالاجنبية4 الثانية-مدني عام'         → ('اللغةالاجنبية4', '2', 'civil_general')
    يرجع None إن لم يكن السطر عنوان نتائج؛ ويرجع (subject, year, dept) وقد يكون بعضها None إن عُرف
    السطر وتعذّر تفسير جزء منه (لا نخمّن).
    """
    t = _norm(line).strip()
    m = _TITLE_RE.search(t)
    if not m:
        return None
    m2 = _SPLIT_RE.match(m.group(1).strip())
    if not m2 or not m2.group(1).strip():
        return (None, None, None)
    left, dept_raw = m2.group(1).strip(), m2.group(2).strip()

    dept = None
    key = _unify(dept_raw)
    for k, code in _DEPT_RULES:
        if _unify(k) in key:
            dept = code
            break

    year = None
    subject_raw = left
    m1 = re.match(r'^(.*?)\s+السنة\s+(\S+)$', left)          # «… السنة الثانية»
    if m1 and _unify(m1.group(2)) in _YEAR_WORDS:
        subject_raw, year = m1.group(1), _YEAR_WORDS[_unify(m1.group(2))]
    else:                                                    # «… والعقود الخامسة» / «… 4 الثانية»
        m3 = re.match(r'^(.*?)\s+(\S+)$', left)
        if m3 and _unify(m3.group(2)) in _YEAR_WORDS:
            subject_raw, year = m3.group(1), _YEAR_WORDS[_unify(m3.group(2))]

    subject = _clean_subject_brackets(_arabic_digits(subject_raw)).strip() or None
    return (subject, year, dept)


def _extract_header_f2(page):
    for line in page_lines(page) or []:
        r = parse_title(line)
        if r is not None:
            return r
    return (None, None, None)


# ══════════════════════════════════════════════
#  العلامة والحالة
# ══════════════════════════════════════════════

def _parse_number(txt):
    """'59' → 59 ، '33.66' → 33.66 ، 'X' / '' → None."""
    t = _norm(_arabic_digits(str(txt or ''))).replace(',', '.').strip()
    if not re.fullmatch(r'\d+(\.\d+)?', t):
        return None
    v = float(t)
    return int(v) if v == int(v) else v


def decide_mark(mark_txt, result_txt, written_txt=''):
    """
    القيمة المخزَّنة كعلامة، كما هي في الملف. يرجع (القيمة, معلومات_الحالة):
      * رقم في «رقماً»                       → الرقم (معلومات_الحالة = None) ويغلب أي نص حتى نتيجة «حجب»
      * النتيجة «حجب» (بلا رقم)               → 'حجب'
      * غير رقمي (مثل X): تُقرأ الحالة من عمود النتيجة وإلا من «كتابةً»، وتُوحَّد بقاعدة الأدوات المشتركة:
            حرمان/محروم ← محروم ، إيقاف/إيقاف تسجيل ← إيقاف تسجيل ، غائب ← غائب
      * كلمة عربية غير معروفة                → تُحفظ كما هي ويُبلَّغ عنها (unknown)
      * لا نتيجة ولا علامة ولا كتابة          → BLANK_MARK ويُبلَّغ عنها (blank)
      * علامة غير رقمية مع نتيجة ناجح/راسب    → BLANK_MARK ويُبلَّغ عنها (inconsistent)
    معلومات_الحالة = (النص_الخام_النظيف, النوع) لغير الأرقام والحجب.
    """
    res = _norm(result_txt or '').strip()
    num = _parse_number(mark_txt)
    if num is not None:    # الرقم يغلب أي نص حتى نتيجة «حجب»
        return num, None
    if _status_key(res) == 'حجب':
        return 'حجب', None

    text = res
    if not _status_key(text):
        text = re.sub(r'[Xx]+', ' ', _norm(written_txt or ''))      # «X» في خانة الكتابة ليست حالة
    raw = _status_clean(text)
    key = _status_key(text)
    if not key:
        return BLANK_MARK, ('(فارغ)', 'blank')
    if key in ('ناجح', 'راسب'):
        return BLANK_MARK, (raw, 'inconsistent')
    value, kind = _canon_status(text)
    if kind == 'garbage':
        return BLANK_MARK, (raw, 'garbage')
    return value, (raw, kind)


_AR_LETTERS_ANY = re.compile('[\u0621-\u064A\u0671-\u06D3]')


def _numeric_text(page, bbox):
    """
    نص خلية رقمية (الرقم الامتحاني، «م»، العلامات) بعد **إسقاط الحروف العربية** فقط.
    حروف الاسم الطويل تتجاوز خليتها فتقع في الخلايا المجاورة («م22280»، «74خي»)؛ الأرقام
    واللاتينية تبقى، فيظل «2E+07» رقماً غير صالح يُبلَّغ عنه ولا يتحول إلى 207.
    """
    return _AR_LETTERS_ANY.sub('', _norm(_digits_in(page, bbox)))


# ══════════════════════════════════════════════
#  قراءة الصفوف
# ══════════════════════════════════════════════

def _full_cells(cells):
    return len(cells) in _LAYOUTS and all(c for c in cells)


def _find_template(pdf):
    """(عدد_الأعمدة, [نطاق x لكل عمود]) من أول صف كامل الخلايا في الملف، أو None."""
    for page in pdf.pages:
        for tbl in page.find_tables():
            for trow in tbl.rows:
                cells = list(trow.cells)
                if _full_cells(cells):
                    return len(cells), [(c[0], c[2]) for c in cells]
    return None


def _iter_rows(pdf, template):
    """يولّد (رقم_الصفحة, صفحة, جدول, صف, [bbox لكل عمود], م) لصفوف البيانات (م رقمي)."""
    ncols, tpl = template
    layout = _LAYOUTS[ncols]
    for page_no, page in enumerate(pdf.pages, start=1):
        for tbl in page.find_tables():
            for trow in tbl.rows:
                cells = list(trow.cells)
                if len(cells) != ncols:
                    continue
                top, bottom = trow.bbox[1], trow.bbox[3]
                if _full_cells(cells):
                    boxes = [tuple(c) for c in cells]
                else:
                    # صف ناقص الخلايا (كآخر صف في بعض الصفحات): نعيد بناء حدوده من القالب
                    boxes = [(x0, top, x1, bottom) for x0, x1 in tpl]
                seq = _norm(_arabic_digits(_numeric_text(page, boxes[layout['seq']]))).strip()
                if not seq.isdigit():
                    continue            # ترويسة الجدول
                yield page_no, page, tbl, trow, boxes, int(seq)


def process_pdf_format2(pdf_path, suspects=None, locations=None, diagnostics=None, details=None,
                        rows_out=None):
    """
    يستخرج بيانات الطلاب من ملف نتائج بتنسيق «السطر الواحد».

    suspects   : قائمة تُملأ بـ (رقم، اسم) للأسماء التالفة.
    locations  : dict يُملأ بـ {رقم: (صفحة, (x0, top, x1, bottom))} لاقتطاع صور الصفوف.
    details    : قائمة اختيارية تُملأ بـ dict(num, seq, theory, practical) لكل صف (theory/practical = None
                 في الملفات بلا هذين العمودين). **لا تدخل في الخرج** ولا تغيّر النتيجة.
    rows_out   : قائمة اختيارية تُملأ بصف موحّد لكل طالب (بما فيه ما رقمه غير مقروء أو علامته فارغة/غير مقروءة)
                 بالشكل الذي يستقبله extractor.build_result؛ القارئ لا يصنّف: المستخرج يحكم.
                 يحمل كل صف أيضاً 'theory' و'practical' كما هما مطبوعان (None إن لم يوجد العمود أو الخانة غير رقمية).
    diagnostics: dict اختياري (تشخيصي، لا يغيّر النتيجة) يُملأ بـ:
        status_raw / status_final   Counter: نص الحالة الخام ← المخزَّن (للصفوف غير الرقمية)
        status_unknown              list[(رقم, نص, نوع)]: blank / unknown / inconsistent / garbage
        hajb                        عدد صفوف «حجب»
        name_suspects               صفوف اسمها يحتوي كلمة حالة مرئية (num, page, name, suspects) — للمراجعة البصرية فقط
        name_overflow               [(رقم, صفحة, عدد الأحرف المضافة)]: أسماء أطول من خليتها أُضيفت حروفها الخارجية
        seq_gaps, dup_ids           فجوات تسلسل «م» وأرقام امتحانية مكررة
        registered                  أكبر «م» في الملف (يقابل «المسجل» في التنسيق الأول)
        columns                     عدد أعمدة الجدول (6 أو 8)
        mark_mismatch               [(رقم, علامة, نظري, عملي)] حيث العلامة ≠ ceil(نظري+عملي)
        result_mismatch             [(رقم, علامة, نتيجة)] حيث (علامة ≥ 60) ≠ (نتيجة «ناجح»)

    يرجع (records, error): records = list of (num, name, mark, subject, year, dept_csv) كالتنسيق الأول.
    """
    results = []
    if diagnostics is not None:
        diagnostics.update(
            status_raw=Counter(), status_final=Counter(), status_unknown=[], hajb=0,
            name_suspects=[], name_overflow=[], seq_gaps=[], dup_ids=[], registered=0, columns=None,
            mark_mismatch=[], result_mismatch=[], rows_skipped=0)
    try:
        with pdfplumber.open(pdf_path) as pdf:
            if not pdf.pages:
                return [], 'الملف لا يحتوي صفحات (تالف أو مبتور)'
            subject, year, dept = _extract_header_f2(pdf.pages[0])
            if not subject or not dept:
                return [], UNSUPPORTED_HEADER
            if not year:
                return [], 'تعذّر استخراج سنة المادة'
            template = _find_template(pdf)
            if template is None:
                return [], 'تنسيق الجدول غير مدعوم: لا صف كامل الخلايا بـ 6 أو 8 أعمدة'
            layout = _LAYOUTS[template[0]]
            if diagnostics is not None:
                diagnostics['columns'] = template[0]

            seqs, ids = [], Counter()
            for page_no, page, tbl, trow, boxes, seq in _iter_rows(pdf, template):
                seqs.append(seq)

                # ── الاسم ──
                name_bbox = boxes[layout['name']]
                row_info = {}
                raw_from_pos, dropped = _name_text(page, name_bbox, row_info, wide_overflow=True)
                name, suspect_words = _clean_name_ex(raw_from_pos)
                if not name:
                    name, d = name_from_cell_ex(page, name_bbox, '')
                    damaged = d or _looks_damaged(name)
                else:
                    name = fix_logical_name(name)
                    damaged = dropped > 0 or _looks_damaged(name)

                id_raw = _numeric_text(page, boxes[layout['id']])
                num = _parse_student_id(id_raw)

                # ── العلامة والحالة ──
                result_txt = _norm(cell_text_ex(page, boxes[layout['result']])[0]).strip()
                written_txt = _norm(cell_text_ex(page, boxes[layout['written']])[0]).strip()
                mark_txt = _numeric_text(page, boxes[layout['mark']])
                theory = practical = None
                if layout['theory'] is not None:
                    theory = _parse_number(_numeric_text(page, boxes[layout['theory']]))
                    if theory is None:
                        theory = _component_value(page, boxes[layout['theory']])
                    practical = _parse_number(_numeric_text(page, boxes[layout['practical']]))
                    if practical is None:
                        practical = _component_value(page, boxes[layout['practical']])
                mark, info = decide_mark(mark_txt, result_txt, written_txt)
                blank = mark == BLANK_MARK and info is not None and info[1] in ('blank', 'garbage', 'inconsistent')

                if not num:                                   # الاسم الفارغ وحده لا يُتخطّى: يُسجَّل باسم فارغ + تحذير
                    if diagnostics is not None:
                        diagnostics['rows_skipped'] += 1
                    if rows_out is not None:
                        rows_out.append({'num': None, 'id_raw': id_raw, 'name': name, 'damaged': False,
                                         'mark': None if blank else mark, 'mark_raw': mark_txt, 'page': page_no,
                                         'seq': seq, 'subject': subject, 'year': year, 'dept': dept,
                                         'theory': theory, 'practical': practical,
                                         'single_mark': layout['theory'] is None})
                    continue
                ids[num] += 1

                # ── صفوف فارغة تماماً/غير مقروءة ← بلا علامة (يحكم المستخرج) لا records ──
                if blank:
                    if rows_out is not None:
                        rows_out.append({'num': num, 'id_raw': str(num), 'name': name, 'damaged': False,
                                         'mark': None, 'mark_raw': '' if info[1] == 'blank' else info[0],
                                         'page': page_no, 'seq': seq, 'subject': subject, 'year': year, 'dept': dept,
                                         'theory': theory, 'practical': practical,
                                         'single_mark': layout['theory'] is None})
                    if locations is not None:
                        locations[num] = (page_no, (tbl.bbox[0], trow.bbox[1],
                                                     tbl.bbox[2], trow.bbox[3]))
                    continue   # لا تدخل results

                if details is not None:
                    details.append({'num': num, 'seq': seq, 'theory': theory, 'practical': practical})

                if diagnostics is not None:
                    if row_info.get('overflow'):
                        diagnostics['name_overflow'].append((num, page_no, row_info['overflow']))
                    if suspect_words:
                        diagnostics['name_suspects'].append({
                            'num': num, 'page': page_no,
                            'name': name, 'suspects': suspect_words})
                    if mark == 'حجب':
                        diagnostics['hajb'] += 1
                    elif info is not None:
                        raw_txt, kind = info
                        diagnostics['status_raw'][raw_txt] += 1
                        diagnostics['status_final'][mark] += 1
                        if kind != 'known':
                            diagnostics['status_unknown'].append((num, raw_txt, kind))
                    elif isinstance(mark, (int, float)):
                        if isinstance(theory, (int, float)) and isinstance(practical, (int, float)) \
                                and math.ceil(round(theory + practical, 2)) != mark:
                            diagnostics['mark_mismatch'].append((num, mark, theory, practical))
                        if (mark >= _PASS_THRESHOLD) != (_unify(result_txt) == 'ناجح'):
                            diagnostics['result_mismatch'].append((num, mark, result_txt))

                results.append((num, name, mark, subject, year, dept))
                if rows_out is not None:
                    rows_out.append({'num': num, 'id_raw': str(num), 'name': name, 'damaged': bool(damaged),
                                     'mark': mark, 'mark_raw': '', 'page': page_no, 'seq': seq,
                                     'subject': subject, 'year': year, 'dept': dept,
                                     'theory': theory, 'practical': practical,
                                     'single_mark': layout['theory'] is None})
                if locations is not None:
                    locations[num] = (page_no, (tbl.bbox[0], trow.bbox[1], tbl.bbox[2], trow.bbox[3]))
                if damaged and suspects is not None:
                    suspects.append((num, name))

            if diagnostics is not None:
                diagnostics['registered'] = max(seqs) if seqs else 0
                diagnostics['seq_gaps'] = [(a, b) for a, b in zip(seqs, seqs[1:]) if b != a + 1]
                diagnostics['dup_ids'] = [k for k, v in ids.items() if v > 1]
    except Exception as e:
        _log.debug('civil format2 traceback', exc_info=True)
        msg = str(e).splitlines()[0] if str(e) else type(e).__name__
        return [], f'خطأ في قراءة الملف: {msg}'
    return results, None


def report_registered_count_format2(pdf_path):
    """
    ما يقابل «المسجل»: أكبر «م» في الملف إن كان التسلسل 1..N متصلاً بلا فجوات، وإلا None
    (فحص آلي لاكتمال الاستخراج؛ يجب أن يساوي عدد السجلات + الصفوف المتخطّاة).
    """
    try:
        with pdfplumber.open(pdf_path) as pdf:
            template = _find_template(pdf)
            if template is None:
                return None
            seqs = [s for *_, s in _iter_rows(pdf, template)]
        if seqs and seqs == list(range(1, len(seqs) + 1)):
            return len(seqs)
    except Exception:
        return None
    return None


# ══════════════════════════════════════════
# 4) الموجِّه (يجرّب التنسيق الأول ثم الثاني)
# ══════════════════════════════════════════

def process_pdf_civil_any(pdf_path, suspects=None, locations=None, diagnostics=None,
                          details=None, rows_out=None):
    """
    details لا يعمل إلا مع التنسيق الثاني؛ rows_out يعمل مع التنسيقين (صف موحّد لكل طالب، انظر process_pdf_civil).
    يرجع (records, error) ويملأ diagnostics['format'] بـ 1 أو 2 عند النجاح، و None عند أي خطأ.
    """
    t_sus, t_loc = [], {}
    t_diag = {} if diagnostics is not None else None
    recs, err = process_pdf_civil(pdf_path, t_sus, t_loc, t_diag, rows_out)

    if err != UNSUPPORTED_HEADER:                        # نجح التنسيق الأول، أو فشل بسبب آخر
        if suspects is not None:
            suspects.extend(t_sus)
        if locations is not None:
            locations.update(t_loc)
        if diagnostics is not None:
            diagnostics.update(t_diag)
            diagnostics['format'] = 1 if err is None else None
        return recs, err

    recs2, err2 = process_pdf_format2(pdf_path, suspects, locations, diagnostics, details, rows_out)
    if diagnostics is not None:
        diagnostics['format'] = 2 if err2 is None else None
    return recs2, err2


def report_registered_count_any(pdf_path):
    """«المسجل»: من التقرير الختامي (التنسيق الأول) وإلا من تسلسل «م» المتصل (التنسيق الثاني)."""
    n = report_registered_count(pdf_path)
    if n is not None:
        return n
    return report_registered_count_format2(pdf_path)


# ══════════════════════════════════════════════
# نقطة الدخول الموحّدة (محوّل فوق process_pdf_civil_any دون تعديله)
# ══════════════════════════════════════════════

def process_civil(pdf_path):
    """يرجع النتيجة الموحّدة (انظر result_schema.py)."""
    if not os.path.basename(pdf_path).lower().endswith('.pdf'):
        return make_result(pdf_path, issues=[make_issue(pdf_path, 'ملفات المدنية PDF فقط')])

    rows, meta, issues = read_civil(pdf_path)
    if not rows and not ((meta or {}).get('subject') and meta.get('dept_csv')):
        return make_result(pdf_path, issues=issues)

    dept_label = DEPT_MAPPING_CIVIL.get(meta['dept_csv'], meta['dept_csv'])
    result = build_result(pdf_path, rows, meta, dept_label=dept_label, issues=issues)
    return result


# ══════════════════════════════════════════════════════════════════════
#  نقطة التسليم الموحَّدة: read_civil(pdf_path) → (rows, file_meta, issues)   (انظر READER_CONTRACT.md)
#  تستدعي process_pdf_civil_any وتحوّل صفوفه إلى صفوف عقد القارئ، ثم تقرأ الترويسة والتذييل لبيانات الملف.
# ══════════════════════════════════════════════════════════════════════

# ── ملخص العقد ──
# نص الحالة يُعاد في total كما هو (بعد status_clean فقط، بلا canon_status_text)،
# والفصل في term_raw والدورة في semester_raw حرفيين.
# academic_year_raw: نص العام كما طُبع («٢٠٢٦»)، ويوحّده المستخرج المشترك. results_date: ISO 'YYYY-MM-DD'.

_INDIC_RUN = re.compile(r'[٠-٩٫]+')          # أرقام عربية-هندية (و«٫» الفاصلة)
_TATWEEL_IN_WORD = re.compile(r'(?<=\S)ـ+(?=\S)')       # تطويل بين حرفين (العــــام)؛ لا يمسّ شرطة «ـ» المنفردة
_DASH = r'[-–—ـ]'
_TERM_WORDS = {'الاول': 1, 'الثاني': 2}                      # فصل المادة (بعد توحيد الهمزات)
_YEAR_TERM_RE = re.compile(rf'السنة\s+(\S+)\s*{_DASH}\s*الفصل\s+(\S+)')
_SUMMARY_SESSION_RE = re.compile(rf'العام\s*:\s*(\d{{4}})\s*{_DASH}\s*(.+)$')
_PAGE1_SESSION_RE = re.compile(rf'العام\s+(\d{{4}})\s*{_DASH}\s*(الدورة\s.+?)(?:\s+الطلاب\s*:|$)')
_SUMMARY_DATE_RE = re.compile(r'التاريخ\s*:\s*(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})')
_SUMMARY_TERM_RE = re.compile(rf'السنة\s*:\s*السنة\s+(\S+)\s*{_DASH}\s*الفصل\s+(\S+)')


def _fix_indic_runs(text):
    """page_lines تقلب الأرقام العربية-الهندية متعددة الخانات (٢٠٢٦ ← ٦٢٠٢، ٧٫٥ ← ٥٫٧)؛ نعيد قلب كل مقطع."""
    return _INDIC_RUN.sub(lambda m: m.group(0)[::-1], text)


def _header_lines(page):
    """أسطر الصفحة بترتيب منطقي، بأرقام مصحَّحة وبلا تطويل بين الحروف (للمطابقة وللدليل الحرفي)."""
    out = []
    for line in page_lines(page) or []:
        out.append(_TATWEEL_IN_WORD.sub('', _fix_indic_runs(_norm(line))))
    return out


def _fix_mirrored_parens(s):
    """')٢(' ← '(٢)' و')خطة جديدة(' ← '(خطة جديدة)': الأقواس تصل معكوسة من ترتيب الحروف البصري.
    يُصلَح فقط الزوج «) … (» الخالي من أقواس داخلية؛ أي شكل آخر يبقى كما هو."""
    return re.sub(r'\)([^()]*)\(', r'(\1)', s)


def _empty_file_meta():
    return {'subject': '', 'subject_raw': '', 'dept_csv': '', 'study_year': None, 'term_raw': None,
            'academic_year_raw': None, 'semester_raw': None, 'results_date': None, 'enrolled_count': None,
            'evidence': {}}


def _to_row(r, row_in_file):
    """صف المحلّل ← صف عقد القارئ: total = العلامة رقماً أو نصاً كما أخرجها المحلّل، None إن لم توجد."""
    mark = r.get('mark')
    total = total_source = None
    if isinstance(mark, (int, float)) and not isinstance(mark, bool):
        total, total_source = mark, 'file'
    elif isinstance(mark, str) and mark.strip():
        total, total_source = mark.strip(), 'file'
    theory, practical = r.get('theory'), r.get('practical')
    if r.get('single_mark'):            # تخطيط العلامة الواحدة: theory = total، practical = None
        theory, practical = total, None
    mark_raw = r.get('mark_raw')
    return {
        'num': r.get('num'),
        'id_raw': r.get('id_raw') if isinstance(r.get('id_raw'), str) else '',
        'id_approx': None,
        'name': r.get('name') or '',
        'name_note': '',          # المدني: لا يلتقط الكود ملاحظات الاسم المحذوفة (انظر VERIFICATION_civil.md)
        'damaged': bool(r.get('damaged')),
        'theory': theory,        # التنسيق 1: عمود ٨٠ %؛ التنسيق 2: «علامة النظري»
        'practical': practical,  # التنسيق 1: عمود ٢٠ %؛ التنسيق 2: «علامة العملي»
        'total': total,
        'total_source': total_source,
        'mark_raw': mark_raw if isinstance(mark_raw, str) else '',
        'page': r.get('page'),
        'seq': r.get('seq'),
        'row_in_file': row_in_file,
        # مفاتيح إضافية تبقى كما هي في المدني
        'subject': r.get('subject'), 'year': r.get('year'), 'dept': r.get('dept'),
    }


def _f1_header_meta(page):
    """التنسيق 1، الصفحة الأولى: (subject_raw, نص «السنة X - الفصل Y», فصل المادة, سطر المادة)."""
    year_text, term, subject_raw, subject_line = '', None, '', ''
    for line in _header_lines(page):
        if not year_text:
            m = _YEAR_TERM_RE.search(line)
            if m:
                year_text = m.group(0)
                term = f'الفصل {m.group(2)}'
        if not subject_raw and 'القسم:' in line:
            m = re.search(r'^(.+?)\s+القسم:\s+(.+)$', line)
            if m:
                subject_raw, subject_line = _fix_mirrored_parens(m.group(1).strip()), line
    return subject_raw, year_text, term, subject_line


def _f2_title_info(page):
    """التنسيق 2: (subject_raw, سطر العنوان). subject_raw = المادة كما في العنوان قبل كلمة السنة والقسم."""
    for line in _header_lines(page):
        if parse_title(line) is None:
            continue
        m = _TITLE_RE.search(_norm(line).strip())
        m2 = _SPLIT_RE.match(m.group(1).strip()) if m else None
        if not m2:
            return '', line
        left = m2.group(1).strip()
        m1 = re.match(r'^(.*?)\s+السنة\s+(\S+)$', left)
        if m1 and _unify(m1.group(2)) in _YEAR_WORDS:
            return m1.group(1).strip(), line
        m3 = re.match(r'^(.*?)\s+(\S+)$', left)
        if m3 and _unify(m3.group(2)) in _YEAR_WORDS:
            return m3.group(1).strip(), line
        return left, line
    return '', ''


def _iso_date(a, b, c):
    """التاريخ المطبوع المنطقي d/m/y (أو y/m/d إن كان الرمز الأول من 4 خانات) ← 'YYYY-MM-DD'؛ غير صالح ← None."""
    import datetime
    try:
        if len(a) == 4:
            y, m, d = int(a), int(b), int(c)
        else:
            d, m, y = int(a), int(b), int(c)
        return datetime.date(y, m, d).isoformat()
    except ValueError:
        return None


def _scan_file_level(pdf, fmt):
    """يقرأ من الصفحة الأولى والتذييل (آخر صفحة تقرير ختامي): term_raw / semester_raw / academic_year_raw / results_date.
    يرجع (قيم, evidence, issues_texts). لا يأخذ شيئاً من اسم الملف أو الميتاداتا."""
    vals = {'term_raw': None, 'semester_raw': None, 'academic_year_raw': None, 'results_date': None}
    ev, notes = {}, []
    n = len(pdf.pages)

    # ── الصفحة الأولى ──
    p1_lines = _header_lines(pdf.pages[0])
    if fmt == 1:
        for line in p1_lines:
            m = _YEAR_TERM_RE.search(line)
            if m:
                vals['term_raw'], ev['term_raw'] = f'الفصل {m.group(2)}', f'ص1: {m.group(0)}'
                break
    p1_session = None
    for line in p1_lines:
        m = _PAGE1_SESSION_RE.search(line)
        if m:
            p1_session = (m.group(0), m.group(2).strip(), _arabic_digits(m.group(1)))
            break

    # ── آخر صفحة تقرير ختامي ──
    sum_idx = next((i for i in range(n - 1, -1, -1) if _is_summary_page(pdf.pages[i])), None)
    session = None                                   # (النص الحرفي، نص الدورة، رقم الصفحة)
    if sum_idx is not None:
        lines = _header_lines(pdf.pages[sum_idx])
        pg = sum_idx + 1
        for line in lines:
            m = _SUMMARY_SESSION_RE.search(line)
            if m and session is None:
                session = (m.group(0), m.group(2).strip(), pg)
                vals['_acad_text'] = (f'ص{pg}: {m.group(0)}', _arabic_digits(m.group(1)))
            m = _SUMMARY_DATE_RE.search(line)
            if m and 'results_date' not in ev:
                a, b, c = (_arabic_digits(m.group(k)) for k in (1, 2, 3))
                iso = _iso_date(a, b, c)
                if iso:
                    vals['results_date'], ev['results_date'] = iso, f'ص{pg}: {m.group(0)}'
                else:
                    notes.append(f'تاريخ النتائج غير صالح: {m.group(0)}')
            m = _SUMMARY_TERM_RE.search(line)
            if m and fmt == 1 and vals['term_raw'] is not None:
                if _unify(f'الفصل {m.group(2)}') != _unify(vals['term_raw']):   # تضارب: لا نختار
                    ev['conflict_term'] = f"ص1: {ev['term_raw']} | ص{pg}: {m.group(0)}"
                    vals['term_raw'] = None
                    ev.pop('term_raw', None)
                    notes.append('فصل المادة في الترويسة يخالف التذييل')
    if session is None and p1_session is not None:   # احتياط: الملف بلا تقرير ختامي
        session = (p1_session[0], p1_session[1], 1)
    elif session is not None and p1_session is not None \
            and _unify(session[1]) != _unify(p1_session[1]):
        ev['conflict_semester'] = f'ص1: {p1_session[0]} | ص{session[2]}: {session[0]}'
        notes.append('نص الدورة في الصفحة الأولى يخالف التذييل')
        session = None

    if session is not None:
        vals['semester_raw'], ev['semester_raw'] = ' '.join(session[1].split()), f'ص{session[2]}: {session[0]}'

    # العام: يُطبع سنة واحدة («٢٠٢٦»)؛ يوحّدها المستخرج المشترك إلى 'YYYY-YYYY'.
    acad = vals.pop('_acad_text', None)
    if acad:
        vals['academic_year_raw'], ev['academic_year_raw'] = str(acad[1]).strip() or None, acad[0]
    elif p1_session:
        vals['academic_year_raw'], ev['academic_year_raw'] = str(p1_session[2]).strip() or None, f'ص1: {p1_session[0]}'
    return vals, ev, notes


def read_civil(pdf_path):
    """
    نقطة تسليم المدني (READER_CONTRACT.md). ترجع (rows, file_meta, issues).
    rows: صفوف القارئ بترتيب القراءة (انظر _to_row)؛ file_meta: كل المفاتيح موجودة دائماً؛
    issues: بصيغة make_issue (فشل الملف ⇒ rows=[] والسبب كما يفعل process_civil).
    """
    meta = _empty_file_meta()
    raw_rows, suspects, diag = [], [], {}
    records, error = process_pdf_civil_any(pdf_path, suspects, diagnostics=diag, rows_out=raw_rows)
    if error:
        return [], meta, [make_issue(pdf_path, error)]
    if not raw_rows:
        return [], meta, [make_issue(pdf_path, 'لم تُستخرج بيانات من الملف')]

    sus = {n for n, _ in suspects}
    for r in raw_rows:
        r['damaged'] = r['num'] in sus
    rows = [_to_row(r, i) for i, r in enumerate(raw_rows, start=1)]
    issues = []
    first = raw_rows[0]
    meta['subject'], meta['dept_csv'] = first['subject'], first['dept']
    try:
        meta['study_year'] = int(first['year'])
    except (TypeError, ValueError):
        meta['study_year'] = None
    try:
        meta['enrolled_count'] = report_registered_count_any(pdf_path)
    except Exception:
        meta['enrolled_count'] = None

    fmt = diag.get('format')
    ev = meta['evidence']
    try:
        with pdfplumber.open(pdf_path) as pdf:
            page0 = pdf.pages[0]
            if fmt == 1:
                subject_raw, year_text, _term, subject_line = _f1_header_meta(page0)
                if subject_raw:
                    meta['subject_raw'], ev['subject_raw'] = subject_raw, f'ص1: {subject_line}'
                if year_text and meta['study_year'] is not None:
                    ev['study_year'] = f'ص1: {year_text}'
            else:
                subject_raw, title_line = _f2_title_info(page0)
                if subject_raw:
                    meta['subject_raw'], ev['subject_raw'] = subject_raw, f'ص1: {title_line}'
                if title_line and meta['study_year'] is not None:
                    ev['study_year'] = f'ص1: {title_line}'
            vals, scan_ev, notes = _scan_file_level(pdf, fmt)
            meta['term_raw'], meta['semester_raw'] = vals['term_raw'], vals['semester_raw']
            meta['academic_year_raw'], meta['results_date'] = vals['academic_year_raw'], vals['results_date']
            ev.update(scan_ev)
            for note in notes:
                issues.append(make_issue(pdf_path, note, subject_raw=meta['subject_raw'],
                                         subject_resolved=meta['subject'], dept=meta['dept_csv'],
                                         year=str(meta['study_year'] or '')))
    except Exception as e:
        _log.debug('civil header traceback', exc_info=True)
        msg = str(e).splitlines()[0] if str(e) else type(e).__name__
        issues.append(make_issue(pdf_path, f'تعذّر قراءة بيانات الملف (الترويسة/التذييل) لبيانات الملف: {msg}'))
    return rows, meta, issues
