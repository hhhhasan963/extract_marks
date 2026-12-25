"""
pdf_names.py
------------
استخراج النص العربي من PDF بالترتيب الصحيح اعتماداً على مواقع الحروف الفعلية على الصفحة،
وليس بقلب النص المخزّن.

الأسباب:
  1) حرف 'لا' المدمج يُخزَّن كحرف واحد نصّه 'لا'؛ قلب النص حرفاً حرفاً يحوّله إلى 'ال'
     (الهلال → الهالل ، منلا → منال ...). لذلك نرتّب الحروف الكاملة فقط ونُبقي نص كل حرف كما هو.
  2) في بعض ملفات الكهربا يُخزَّن 'را' و'زا' بترتيب معكوس في النص رغم أن رسمهما صحيح.
     ترتيب الحروف حسب موقعها (الحد الأيمن) يعطي الترتيب الصحيح مباشرة.
  3) بعض الملفات (مثل 'تاريخ الأدب') فيها أحرف خفية بعرض صفر تُفسد النص. نتجاهلها ونُعلِم
     المستدعي أن الخلية «تالفة» كي يُنبَّه المستخدم أن قراءة الاسم غير مضمونة.

الواجهة:
    cell_text_ex(page, bbox) -> (نص الخلية بترتيب منطقي, عدد الأحرف الخفية المتجاهلة)
    cell_text(page, bbox)    -> نص الخلية فقط
    page_lines(page)         -> أسطر الصفحة بترتيب منطقي (للترويسة: المادة/القسم/السنة)
"""
import re

_LTR_RUN = re.compile(r'[A-Za-z0-9.+\-/:%]+')

# أقصى عرض لحرف نعدّه «خفياً» (وحدات PDF). الحروف الحقيقية أعرض من ذلك بكثير.
_ZERO_WIDTH = 0.3
# فجوة (وحدات PDF) بين حرفين تعني فراغاً بين كلمتين حين لا يوجد حرف فراغ أصلاً.
# نفس قيمة x_tolerance الافتراضية في pdfplumber كي نتطابق مع سلوكه المعتاد.
_GAP_AS_SPACE = 3.0


def _restore_ltr_runs(text):
    """الأرقام والحروف اللاتينية تُقرأ يساراً→يميناً؛ بعد قلب السطر كاملاً نعيد قلب كل مقطع منها."""
    return _LTR_RUN.sub(lambda m: m.group(0)[::-1], text)


def _is_invisible(c):
    """حرف بعرض صفر (حتى لو كان فراغاً): المسافات الحقيقية عرضها ~2.5، فالخفية من تلف الملف."""
    return abs(c['x1'] - c['x0']) < _ZERO_WIDTH


def _line_logical(chars):
    """حروف سطر واحد → نصه المنطقي (الأول = أقصى اليمين)."""
    if not chars:
        return ''
    # ترتيب بصري يسار→يمين حسب الحد الأيمن لكل حرف
    ordered = sorted(chars, key=lambda c: (round(c['x1'], 1), c['x0']))
    glyphs = []
    prev = None
    for c in ordered:
        if prev is not None and c['text'] != ' ' and prev['text'] != ' ':
            if c['x0'] - prev['x1'] > _GAP_AS_SPACE:
                glyphs.append(' ')
        glyphs.append(c['text'])   # نص الحرف كما هو (قد يكون 'لا' بمحرفين)
        prev = c
    # القلب على مستوى الحرف الكامل وليس المحارف، فلا ينقلب 'لا' إلى 'ال'
    text = _restore_ltr_runs(''.join(reversed(glyphs)))
    return re.sub(r'\s+', ' ', text).strip()


def _split_lines(chars):
    """يقسّم حروف خلية إلى أسطر (من الأعلى للأسفل) حسب الموضع العمودي."""
    lines = []
    for c in sorted(chars, key=lambda c: c['top']):
        h = max(c['bottom'] - c['top'], 1.0)
        if lines and c['top'] - lines[-1][0] <= 0.6 * h:
            lines[-1][1].append(c)
        else:
            lines.append([c['top'], [c]])
    return [ln[1] for ln in lines]


def cell_text_ex(page, bbox):
    """
    نص خلية جدول (bbox = x0, top, x1, bottom) بالترتيب المنطقي.
    يرجع (text, dropped) حيث dropped = عدد الأحرف الخفية التي تجاهلناها (>0 يعني خلية تالفة).
    """
    if not bbox:
        return '', 0
    # نفلتر أحرف الصفحة الأصلية (غير المقصوصة) بمركز الحرف داخل الخلية، وهي قاعدة pdfplumber نفسها في
    # استخراج الجداول. لا نستعمل page.crop هنا: فهو يقصّ مستطيل الحرف المتجاوز لحدّ الخلية إلى الحدّ نفسه،
    # فيصير مركزه داخل الخلية ويتسرّب (مثلاً «ت» من نص خلية مجاورة أطول من خليتها).
    x0, top, x1, bottom = bbox
    try:
        all_chars = page.chars
    except Exception:
        return '', 0
    chars = [c for c in all_chars
             if x0 <= (c['x0'] + c['x1']) / 2 <= x1 and top <= (c['top'] + c['bottom']) / 2 <= bottom]
    visible = [c for c in chars if not _is_invisible(c)]
    dropped = len(chars) - len(visible)
    parts = [_line_logical(ln) for ln in _split_lines(visible)]
    return ' '.join(p for p in parts if p), dropped


def cell_text(page, bbox):
    """نص خلية الجدول فقط (انظر cell_text_ex)."""
    return cell_text_ex(page, bbox)[0]


def page_lines(page, y_tol=3.0):
    """أسطر الصفحة بالترتيب المنطقي، مرتبة من الأعلى للأسفل."""
    chars = [c for c in page.chars if not _is_invisible(c)]
    if not chars:
        return []
    rows = []
    for c in sorted(chars, key=lambda c: c['top']):
        if rows and abs(rows[-1][0] - c['top']) <= y_tol:
            rows[-1][1].append(c)
        else:
            rows.append([c['top'], [c]])
    return [t for t in (_line_logical(r[1]) for r in rows) if t]
