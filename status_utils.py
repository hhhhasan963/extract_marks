"""
status_utils.py
---------------
المفردات الموحَّدة المشتركة بين كل المعالجات: الحالات غير الرقمية (غائب / محروم / حجب / إيقاف تسجيل / ناجح سابقاً …)
والدورة (أول / ثاني / تكميلي) والفصل (1 / 2). تعديل أي صيغة موحَّدة يتم هنا فقط. لا يستورد شيئاً من أي معالج.

  STATUS_CANON        كل صيغة (بعد status_key) ← الاسم الرسمي.
  status_clean/key    تنظيف النص ومفتاح المقارنة (بلا بادئة «١-» وبتوحيد الهمزات).
  canon_status_text   الصيغة الرسمية إن وُجدت، وإلا النص كما هو (للكهرباء وملفات HTML).
  is_status_text      هل النص يبدو حالة (كلمات عربية فقط، حتى MAX_STATUS_WORDS كلمات، وليس علامة مكتوبة بالكلمات)؟
  classify_status     (القيمة، النوع) حيث النوع: known | unknown | empty | garbage؛ وقيمة empty/garbage هي «غائب».
  SEMESTER_FORMS      كل صيغ الدورة (دورة التقديم) كما تظهر في الملفات ← 1 (أول) | 2 (ثاني) | 3 (ثالث/تكميلي). عدّل القوائم هنا.
  SEMESTER_NAMES      أسماء الدورات للعرض فقط (القاعدة تحفظ الرقم).
  TERM_FORMS          كل صيغ فصل المادة ← 1 | 2.
  normalize_semester / normalize_term   النص الخام من الملف ← القيمة الموحَّدة، أو None إن لم يُعرف (لا تخمين).
  normalize_academic_year               نص العام كما طُبع ← 'YYYY-YYYY' (يقبل «2025-2026» و«2026-2025» و«٢٠٢٦» المفردة).
"""

import re
import unicodedata

# كل صيغة (مفتاحها بعد status_key: تشكيل وتنوين محذوفان، همزات موحَّدة) ← الاسم الرسمي.
STATUS_CANON = {
    'محروم':        'محروم',
    'حرمان':        'محروم',
    'غائب':         'غائب',
    'غياب':         'غائب',
    'ايقاف تسجيل':  'إيقاف تسجيل',
    'ايقاف':        'إيقاف تسجيل',
    # فروق إملائية في العبارة نفسها
    'ناجح سابقا':   'ناجح سابقاً',
    'ايقاف عام':    'إيقاف عام',
}

MAX_STATUS_WORDS = 5
_AR = '\u0621-\u064A\u064B-\u0652'                 # حروف عربية + التشكيل (التنوين وغيره)
STATUS_TEXT_RE = re.compile(rf'^[{_AR}]+( [{_AR}]+){{0,{MAX_STATUS_WORDS - 1}}}$')


def status_clean(text):
    """نص الحالة بلا بادئة «١-» (النص المخفي تحت التظليل) وبلا فراغات زائدة."""
    t = unicodedata.normalize('NFKC', str(text)) if text else ''
    t = re.sub(r'[-\u2212\u2013\d\u0660-\u0669]+', ' ', t)
    return ' '.join(t.split())


def status_key(text):
    """مفتاح المقارنة: النص النظيف بلا تشكيل وتنوين (U+064B–U+0652) وبتوحيد الهمزات."""
    t = re.sub('[\u064B-\u0652]', '', status_clean(text))
    return re.sub('[\u0623\u0625\u0622]', '\u0627', t)


def dedupe_repeated_phrase(text):
    """عبارة الحالة المكررة حرفياً (الخلية المدمجة تغطي عمودين وفيها نسخة في كل عمود) تُختزل إلى نسخة واحدة:
    «له علامة سابقة له علامة سابقة» ← «له علامة سابقة»، «غائب غائب» ← «غائب». ما سواها يبقى كما هو."""
    words = str(text).split() if text else []
    n = len(words)
    if n >= 2 and n % 2 == 0 and words[:n // 2] == words[n // 2:]:
        return ' '.join(words[:n // 2])
    return text


def canon_status_text(text):
    """الصيغة الموحَّدة إن وُجدت في STATUS_CANON، وإلا النص (بعد اختزال العبارة المكررة) كما هو
    (لا يحوّل المجهول إلى «غائب»)."""
    text = dedupe_repeated_phrase(text)
    return STATUS_CANON.get(status_key(text), text)


def is_status_text(text):
    """كلمات عربية فقط (حتى MAX_STATUS_WORDS) وليست علامة مكتوبة بالكلمات («… فقط»)."""
    clean = status_clean(text)
    return bool(clean) and 'فقط' not in clean.split() and STATUS_TEXT_RE.match(clean) is not None


def classify_status(text):
    """
    (القيمة، النوع):
      known   : صيغة معروفة ← الاسم الرسمي.
      unknown : نص يبدو حالة وغير موجود في الجدول ← يُحفظ كما هو (نظيفاً).
      empty   : لا نص ← «غائب».
      garbage : ليس نص حالة (غير عربي، أو أطول من MAX_STATUS_WORDS كلمات، أو علامة مكتوبة) ← «غائب».
    """
    clean = status_clean(text)
    key = status_key(text)
    if not key:
        return 'غائب', 'empty'
    if key in STATUS_CANON:
        return STATUS_CANON[key], 'known'
    if is_status_text(clean):
        return clean, 'unknown'
    return 'غائب', 'garbage'


# نصوص ليست علامة ولا حالة تُسجَّل: لا تُكتب «علامة : ناجح» ولا «علامة : غير محدد» في marks.csv؛
# الصف الذي علامته منها وحدها يُعامَل «بلا علامة» (unmarked). تُقارَن بعد status_key (توحيد الهمزات وإزالة الأرقام).
NOT_A_MARK = {'ناجح', 'راسب', 'غير محدد'}


def is_not_a_mark(text):
    return status_key(text) in NOT_A_MARK


# ══════════════════════════════════════════
# الدورة (دورة التقديم) وفصل المادة
# ══════════════════════════════════════════
# القارئ يرجع نص الدورة/الفصل كما هو في الملف (semester_raw / term_raw)؛ التوحيد هنا فقط.
# لإضافة صيغة جديدة: أضفها لقائمة القيمة الموحَّدة (الإملاء الطبيعي؛ تُوحَّد الهمزات والياء تلقائياً).
# كلمات الحشو (الدورة، الفصلية، الفصل، الدراسي…) تُهمَل قبل المطابقة.

# الدورة تُحفظ رقماً: 1 أول، 2 ثاني، 3 ثالث (التكميلية).
SEMESTER_NAMES = {1: 'أول', 2: 'ثاني', 3: 'تكميلي'}

SEMESTER_FORMS = {
    1: ['أول', 'الأول', 'الأولى', 'أولى', '1', 'الاول', 'الاولى'],
    2: ['ثاني', 'الثاني', 'الثانية', 'ثانية', '2'],
    3: ['ثالث', 'الثالث', 'الثالثة', 'ثالثة', '3', 'تكميلي', 'التكميلي', 'التكميلية', 'تكميلية',
        'صيفي', 'الصيفي', 'صيفية', 'الصيفية'],
}

TERM_FORMS = {
    1: ['أول', 'الأول', 'الأولى', 'أولى', '1', 'الاول', 'الاولى'],
    2: ['ثاني', 'الثاني', 'الثانية', 'ثانية', '2'],
}

_NOISE_WORDS = ['الدورة', 'دورة', 'الفصلية', 'فصلية', 'الفصل', 'فصل', 'الدراسي', 'الدراسية', 'دراسي', 'دراسية',
                'الامتحانية', 'امتحانية', 'الامتحان', 'للعام', 'العام']
_DIGITS_AR = str.maketrans('\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669', '0123456789')


def _word_key(w):
    """مفتاح الكلمة: بلا تشكيل، همزات موحَّدة، ى ← ي، ة ← ه، أرقام هندية ← لاتينية."""
    w = unicodedata.normalize('NFKC', str(w)).translate(_DIGITS_AR)
    w = re.sub('[\u064B-\u0652\u0640]', '', w)
    w = re.sub('[\u0623\u0625\u0622]', '\u0627', w)
    return w.replace('\u0649', '\u064A').replace('\u0629', '\u0647')      # ى ← ي ، ة ← ه


_NOISE_KEYS = {_word_key(w) for w in _NOISE_WORDS}
_SEMESTER_MAP = {_word_key(f): v for v, forms in SEMESTER_FORMS.items() for f in forms}
_TERM_MAP = {_word_key(f): v for v, forms in TERM_FORMS.items() for f in forms}


def _lookup(raw, table):
    """القيمة الموحَّدة إن حُدِّدت بلا غموض (كل الكلمات المعروفة تدل على قيمة واحدة)، وإلا None."""
    if raw is None:
        return None
    tokens = [_word_key(t) for t in re.split(r'[^\w]+', unicodedata.normalize('NFKC', str(raw)).translate(_DIGITS_AR))
              if t]
    found = set()
    for t in tokens:
        if t in _NOISE_KEYS:
            continue
        if t not in table and t.startswith('\u0648') and t[1:] in table:       # واو العطف: «والثانية»
            t = t[1:]
        if t in table:
            found.add(table[t])
    return found.pop() if len(found) == 1 else None


# السنة المفردة المطبوعة (مثل «العام: ٢٠٢٦»): True = هي سنة نهاية العام الدراسي (٢٠٢٦ ← 2025-2026)، False = سنة بدايته.
SINGLE_YEAR_IS_END_YEAR = True


def normalize_academic_year(raw):
    """نص العام الدراسي كما طُبع ← 'YYYY-YYYY' موحَّدة لكل الكليات.
    سنتان متتاليتان بأي ترتيب ← تُرتَّبان؛ سنة واحدة ← حسب SINGLE_YEAR_IS_END_YEAR؛ غير ذلك ← None."""
    if raw is None:
        return None
    years = [int(y) for y in re.findall(r'\d{4}', unicodedata.normalize('NFKC', str(raw)).translate(_DIGITS_AR))]
    if len(years) == 2 and abs(years[0] - years[1]) == 1:
        lo = min(years)
        return f'{lo}-{lo + 1}'
    if len(years) == 1:
        y = years[0]
        return f'{y - 1}-{y}' if SINGLE_YEAR_IS_END_YEAR else f'{y}-{y + 1}'
    return None


def normalize_semester(raw):
    """'الدورة الفصلية الثانية' ← 2، 'الدورة التكميلية' ← 3؛ غير معروف أو غامض ← None."""
    return _lookup(raw, _SEMESTER_MAP)


def normalize_term(raw):
    """'السنة الثانية - الفصل الأول' ← 1 (الكلمة المعروفة الوحيدة)؛ غير معروف أو غامض ← None."""
    return _lookup(raw, _TERM_MAP)
