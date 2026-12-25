"""
name_fixer.py
-------------
تصحيح أسماء الطلاب العربية المستخرجة من PDF.
يعمل مع كليات الآداب والهندسة الكهربائية والهندسة المدنية.

المسار الرئيسي (الموصى به):
    from name_fixer import name_from_cell
    name = name_from_cell(page, cell_bbox, raw_text_fallback)

    يقرأ حروف الخلية بمواقعها الفعلية على الصفحة (pdf_names.cell_text) فيحصل على الترتيب
    الصحيح مباشرة، ثم يطبّق fix_logical_name (قاعدة 'عبدالله' + تصحيحات الملف الخارجي).

المسار الاحتياطي (fix_arabic_name):
    يُستعمل فقط إذا لم تتوفر حروف بمواقعها (نص مقلوب خام). يعتمد على قلب النص وقواعد تقريبية.

تصحيحات يدوية:
    - للمسار الرئيسي: ملف name_corrections.json (انظر _load_logical_corrections) بدون تعديل الكود.
    - للمسار الاحتياطي: القاموس NAME_CORRECTIONS أدناه (المفتاح = الكلمة الخام كما في PDF).

مقارنة الأسماء:
    same_name(a, b): هل الاسمان لنفس الشخص؟ (تستعملها معالجات الكليات لدمج التكرار).
"""
import json
import logging
import os
import re
from difflib import SequenceMatcher

from pdf_names import cell_text_ex
import config

log = logging.getLogger(__name__)

# ══════════════════════════════════════════════
# كلمات تُعالَج كما هي بدون عكس
# ══════════════════════════════════════════════

_EXCEPTIONS = {'الله'}


# ══════════════════════════════════════════════
# قاموس التصحيح اليدوي
#
# المفتاح : الكلمة كما تظهر في raw من PDF (قبل أي معالجة)
# القيمة  : الكلمة الصحيحة النهائية
#
# متى تُضاف كلمة هنا؟
#   1. العكس البسيط يعطي نتيجة خاطئة
#   2. إحدى دوال الإصلاح التلقائي تكسر الكلمة بعد العكس
#
# التمييز بين الكليتين بالتعليق لتسهيل الفصل
# ══════════════════════════════════════════════

NAME_CORRECTIONS = {

    # ══ آداب ══════════════════════════════════════════
    # كلمات تُصحَّح (العكس البسيط يعطي نتيجة خاطئة)
    'امرا'    : 'راما',
    'مرام'    : 'مرام',
    'ءراهز'   : 'زهراء',
    'ءراهزلا' : 'الزهراء',
    'جراس'    : 'سراج',
    'درام'    : 'مراد',
    'ةءراب'   : 'براءة',
    'رااي'    : 'يارا',
    'نلاسر'   : 'رسلان',
    'لزاغ'    : 'غزال',
    'نلاقج'   : 'جقلان',
    # كلمات محمية (دوال الإصلاح التلقائي تكسرها بعد العكس)
    'يلايك'   : 'كيالي',   # _fix_yal_to_yla تكسرها
    'كرابت'   : 'تبارك',
    'انلا'    : 'لانا',
    'للاد'    : 'دلال',

    # ══ كهربا ═════════════════════════════════════════
    # كلمات تُصحَّح (العكس البسيط يعطي نتيجة خاطئة)
    'للاج'    : 'جلال',
    'للاب'    : 'بلال',
    'يوزاغ'   : 'غزاوي',
    'يجار'   : 'راجي',
    'لاين'   : 'نيال',
}


# 'دانيال' اسم صحيح فيه 'ال' عادية (ليست 'لا' مدمجة) — نحميه من قاعدة يال→يلا في المسار الاحتياطي
NAME_CORRECTIONS['دانيال'[::-1]] = 'دانيال'

# ══════════════════════════════════════════════
# إصلاحات على مستوى الكلمة (تُطبَّق بعد العكس)
# ══════════════════════════════════════════════

def _fix_alaf_mamduda(word):
    """يصحح الألف الممدودة في بداية الكلمة المعكوسة. مثال: آآ.. → آ.."""
    if len(word) >= 3 and word[0] == '\u0622' and word[1] == '\u0627':
        core = '\u0622' + word[2:]
        return core[:-1] + '\u0627' + core[-1]
    return word


def _fix_double_alef(word):
    """يصحح اال → الا في الكلمة المعكوسة."""
    return word.replace('\u0627\u0627\u0644', '\u0627\u0644\u0627')


def _fix_alaa_ending(word):
    """يصحح نهاية كلمات مثل 'علاء' و'آلاء' في النص المعكوس."""
    if (len(word) >= 4
            and word[-1] == '\u0621'
            and word[-2] == '\u0644'
            and word[-3] == '\u0627'
            and word[-4] != '\u0627'):
        return word[:-3] + '\u0644\u0627\u0621'
    return word


def _fix_allah_in_word(word):
    """
    يصحح كل أشكال 'الله' المعكوسة:
      هللا → الله  (الشكل الأكثر شيوعاً — آداب وكهربا)
      اهلل → الله  (شكل يظهر في بعض ملفات الكهربا)
    """
    word = word.replace('\u0647\u0644\u0644\u0627', '\u0627\u0644\u0644\u0647')  # هللا → الله
    word = word.replace('\u0627\u0647\u0644\u0644', '\u0627\u0644\u0644\u0647')  # اهلل → الله
    return word


def _fix_yal_to_yla(word):
    """
    يصحح يال → يلا في الكلمة المعكوسة.
    مثال: ايالف → ايلاف
    """
    return word.replace('\u064a\u0627\u0644', '\u064a\u0644\u0627')


# ══════════════════════════════════════════════
# إصلاحات على مستوى الاسم كاملاً
# ══════════════════════════════════════════════

def _fix_ala(name: str) -> str:
    """
    يصحح 'عال' → 'علا' إذا لم تكن متبوعة بـ 'ال' أو 'آل'.

    السبب: PDF يخزن 'علا' (ع+ل+ا) بنفس ترتيب 'عال' (ع+ا+ل) بعد العكس.
    للتمييز: إذا جاءت أول الاسم وتلتها كلمة لا تبدأ بـ 'ال' → هي 'علا'.

    مثال:
        عال زعرور  → علا زعرور  ✓
        عال الهزاع → عال الهزاع ✓
    """
    words = name.split()
    if not words:
        return name
    if words[0] == 'عال':
        next_word = words[1] if len(words) > 1 else ''
        if not (next_word.startswith('ال') or next_word.startswith('آل')):
            words[0] = 'علا'
    return ' '.join(words)


# ══════════════════════════════════════════════
# الدالة الرئيسية
# ══════════════════════════════════════════════

def fix_arabic_name(text: str) -> str:
    """
    يصحح اسماً عربياً مستخرجاً من PDF (آداب وكهربا وغيرها).

    الخطوات:
      1. يتحقق من NAME_CORRECTIONS أولاً (تصحيح يدوي للكلمات الإشكالية)
      2. يعكس حروف كل كلمة على حدة
      3. يطبق إصلاحات الألف والله ويال
      4. يعكس ترتيب الكلمات
      5. يصحح حالة 'علا' و'إبراهيم' على مستوى الاسم كاملاً
    """
    if not text:
        return text

    words = text.split()
    fixed_words = []
    for w in words:
        if w in _EXCEPTIONS:
            fixed_words.append(w)
        elif w in NAME_CORRECTIONS:
            fixed_words.append(NAME_CORRECTIONS[w])
        else:
            rev = w[::-1]
            rev = _fix_alaf_mamduda(rev)
            rev = _fix_double_alef(rev)
            rev = _fix_alaa_ending(rev)
            rev = _fix_allah_in_word(rev)
            rev = _fix_yal_to_yla(rev)
            fixed_words.append(rev)

    name = ' '.join(reversed(fixed_words))
    name = _fix_ala(name)
    return name


# ══════════════════════════════════════════════
# المسار الرئيسي: نص مأخوذ بمواقع الحروف (ترتيب منطقي جاهز)
# ══════════════════════════════════════════════

# 'عبدالله' المدمجة: الحرف المدمج في PDF نصّه 'لله' بدون ألف (عبدالله → عبدلله).
# نضيف الألف كلما جاءت 'لله' بلا ألف قبلها، سواء التصقت بكلمة (عبدلله) أو جاءت منفردة (عبد لله).
# لا تمس: الله، عبدالله، بالله، نصرالله (فيها ألف قبل 'لله').
_DIGITS = re.compile(r'\d+')
_ALLAH_NO_ALEF = re.compile(r'(?<!ا)لله(?=\s|$)')


def _corrections_paths():
    """أماكن ملف التصحيحات بالترتيب: متغير بيئة، ثم Volume الدائم، ثم جانب الكود."""
    paths = []
    if config.env_str('NAME_CORRECTIONS_FILE'):
        paths.append(config.env_path('NAME_CORRECTIONS_FILE', ''))
    paths.append(os.path.join(config.DATA_DIR, 'name_corrections.json'))
    paths.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'name_corrections.json'))
    return paths


def _load_logical_corrections():
    """
    يحمّل تصحيحات الكلمات من name_corrections.json (إن وُجد).
    الصيغة:  {"words": {"الكلمة_الخاطئة": "الكلمة_الصحيحة", ...}}
    المفتاح = الكلمة كما تظهر بعد الاستخراج (ترتيب منطقي)، لا الخام المقلوب.
    ملف تالف أو غير موجود = لا تصحيحات (لا يوقف البوت).
    """
    merged = {}
    for path in reversed(_corrections_paths()):      # الأولوية للأول
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            words = data.get('words', {}) if isinstance(data, dict) else {}
            merged.update({str(k): str(v) for k, v in words.items()})
        except FileNotFoundError:
            continue
        except Exception as e:
            log.warning(f'name_fixer: تعذّر قراءة {path}: {e}')
    return merged


LOGICAL_CORRECTIONS = _load_logical_corrections()


def reload_corrections():
    """يعيد تحميل ملف التصحيحات بدون إعادة تشغيل البوت."""
    global LOGICAL_CORRECTIONS
    LOGICAL_CORRECTIONS = _load_logical_corrections()
    return len(LOGICAL_CORRECTIONS)


# ملاحظات مكتوبة داخل خلية الاسم في ملفات الجامعة (ليست من الاسم): «(له طلب)» «-له» «(منقطع)» «(تنزيل)» «- منقطع».
# تُحذف في القارئ فيصل الاسم نظيفاً إلى المستخرج. الكلمة بلا قوس أو شرطة تُحذف فقط إن جاءت آخر الاسم
# وبقي في الاسم كلمتان أخريان فأكثر؛ في الأسماء الأقصر تبقى (قد تكون جزءاً من الاسم).
_NOTE_WORDS = r'(?:له\s+طلب|منقطع|تنزيل|له)'
_NOTE_PAREN_RE = re.compile(rf'\s*[()\[\]]\s*{_NOTE_WORDS}\s*[()\[\]]')
_NOTE_SUFFIX_RE = re.compile(rf'\s*[-\u2013\u2212]\s*{_NOTE_WORDS}\s*$')
_NOTE_PREFIX_RE = re.compile(rf'^\s*{_NOTE_WORDS}\s*[-\u2013\u2212]\s*')
_NOTE_BARE_END_RE = re.compile(rf'\s+{_NOTE_WORDS}\s*$')
BARE_NOTE_MIN_OTHER_WORDS = 2


def strip_name_notes(text: str) -> str:
    """يحذف الملاحظات المكتوبة داخل الاسم (انظر أعلاه) ويرجع الاسم نظيفاً بفراغات مفردة."""
    if not text:
        return text
    t = _NOTE_PAREN_RE.sub('', text)
    t = _NOTE_SUFFIX_RE.sub('', t)
    t = _NOTE_PREFIX_RE.sub('', t)
    t = ' '.join(t.split())
    m = _NOTE_BARE_END_RE.search(t)
    if m and len(t[:m.start()].split()) >= BARE_NOTE_MIN_OTHER_WORDS:
        t = t[:m.start()]
    return t


def fix_logical_name(text: str) -> str:
    """يصحح اسماً مأخوذاً بترتيب منطقي جاهز (من pdf_names.cell_text)."""
    if not text:
        return text
    text = strip_name_notes(text)
    text = _ALLAH_NO_ALEF.sub('الله', text)
    if LOGICAL_CORRECTIONS:
        text = ' '.join(LOGICAL_CORRECTIONS.get(w, w) for w in text.split())
    return text


def name_from_cell_ex(page, bbox, raw_fallback: str = ''):
    """
    اسم الطالب من خلية جدول + حالة الخلية. يرجع (name, damaged):
      damaged=True يعني أن نص الخلية في الملف تالف (أحرف خفية فاسدة) فقراءة الاسم غير مضمونة
      حتى بعد تجاهلها، ويجب تنبيه المستخدم لمراجعته.
      page / bbox  : صفحة pdfplumber وحدود الخلية (x0, top, x1, bottom) أو None
      raw_fallback : نص الخلية الخام كما تعطيه extract_tables (احتياط فقط إن لم نجد حروفاً)
    """
    txt, dropped = cell_text_ex(page, bbox) if bbox else ('', 0)
    if txt:
        damaged = dropped > 0
        # اسم الطالب لا يحوي أرقاماً أبداً؛ وجودها نص خفي تالف في الملف (غير مرسوم)، نحذفها ونعلّم الخلية.
        if _DIGITS.search(txt):
            txt = re.sub(r'\s+', ' ', _DIGITS.sub(' ', txt)).strip()
            damaged = True
        return fix_logical_name(txt), damaged
    return strip_name_notes(fix_arabic_name(raw_fallback)), False


def name_from_cell(page, bbox, raw_fallback: str = '') -> str:
    """اسم الطالب فقط (انظر name_from_cell_ex لمعرفة إن كانت الخلية تالفة)."""
    return name_from_cell_ex(page, bbox, raw_fallback)[0]


# ══════════════════════════════════════════════
# مقارنة الأسماء (مشتركة بين معالجات الكليات)
# ══════════════════════════════════════════════

_NAME_TRANS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ى': 'ي', 'ة': 'ه', 'ؤ': 'و', 'ئ': 'ي'})
_NAME_SIMILARITY = 0.95     # تشابه الاسمين بعد التطبيع (الاسمان المتطابقان يساويان 1.0)


def _name_tokens(name, strip_al=False):
    """كلمات الاسم مُطبَّعة للمقارنة فقط (لا تُخزَّن): بلا تشكيل/تطويل ومع توحيد الهمزات وة/ه وى/ي،
    وبلا «ال» التعريف من أول كل كلمة (أطول من 3 أحرف) إن طُلب."""
    t = re.sub(r'[\u064B-\u065F\u0640]', '', str(name)).translate(_NAME_TRANS)
    toks = t.split()
    if strip_al:
        toks = [x[2:] if x.startswith('ال') and len(x) > 3 else x for x in toks]
    return toks


def _name_key(name, strip_al=False):
    """اسم مُطبَّع للمقارنة فقط: كلمات _name_tokens بلا فراغات."""
    return ''.join(_name_tokens(name, strip_al))


def _is_partial_name(a, b):
    """اسم مختصر من اسم أطول لنفس الشخص (يُستعمل فقط حيث الرقم نفسه): كلمات الأقصر موجودة بترتيبها في الأطول،
    وهي كلمتان فأكثر، وأولها وآخرها هما أول وآخر الأطول (الاسم الأول والكنية). مثل «انس الاحمد» و«انس محمد ناجي الاحمد».
    تُقارَن الكلمات بعد التطبيع (التشكيل والهمزات وة/ه وى/ي) وبتجاهل «ال» التعريف: «الخطيب» تساوي «خطيب»."""
    ta, tb = _name_tokens(a, True), _name_tokens(b, True)
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) < 2 or short[0] != long_[0] or short[-1] != long_[-1]:
        return False
    it = iter(long_)
    return all(w in it for w in short)          # subsequence بالترتيب


def same_name(a, b):
    """هل الاسمان لنفس الشخص؟ يتجاهل الهمزات وة/ه وى/ي والفراغات و«ال» ويتسامح مع هفوة إملائية في الأسماء الطويلة،
    ويقبل الاسم المختصر (الأول والأخير ضمن الأطول بالترتيب). تُستعمل بعد تطابق الرقم الامتحاني فقط."""
    for strip in (False, True):
        ka, kb = _name_key(a, strip), _name_key(b, strip)
        if ka and ka == kb:
            return True
        if ka and kb and SequenceMatcher(None, ka, kb).ratio() >= _NAME_SIMILARITY:
            return True
    return _is_partial_name(a, b)
