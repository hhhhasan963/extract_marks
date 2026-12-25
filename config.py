"""
config.py
---------
إعدادات التشغيل: يحمّل ملف `.env` (في مجلد المشروع) إلى متغيرات البيئة عند أول استيراد، ثم يوفّر قراءة منسَّقة للمتغيرات.

  • المتغير المضبوط فعلاً في البيئة (سطر الأوامر أو النظام) لا يُستبدل بقيمة .env.
  • المسارات النسبية تُحسب من مجلد المشروع (لا من المجلد الحالي)، فيعمل `python bot.py` من أي مكان.
  • القيمة الفارغة (`NAME=`) تُعامَل كغير مضبوطة فتؤخذ القيمة الافتراضية.

صيغة .env: `KEY=VALUE` في كل سطر، `#` للتعليق (سطراً كاملاً أو بعد مسافة)، والقيمة تقبل علامات اقتباس ' أو "،
وتقبل بادئة `export `. لا تحتاج مكتبة خارجية.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(BASE_DIR, '.env')


def parse_env_text(text):
    """نص .env ← قاموس {المفتاح: القيمة}. الأسطر غير الصالحة تُتجاهل."""
    out = {}
    for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        line = line.strip().lstrip('\ufeff')
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[len('export '):].lstrip()
        key, sep, value = line.partition('=')
        key = key.strip()
        if not sep or not key or not (key[0].isalpha() or key[0] == '_') or not key.replace('_', 'a').isalnum():
            continue
        value = value.strip()
        if value[:1] in ('"', "'"):
            end = value.find(value[0], 1)
            value = value[1:end] if end != -1 else value[1:]
        else:
            for i, ch in enumerate(value):                      # تعليق بعد مسافة: «قيمة  # شرح»
                if ch == '#' and i > 0 and value[i - 1] in ' \t':
                    value = value[:i]
                    break
            value = value.strip()
        out[key] = value
    return out


def load_env(path=ENV_FILE, override=False):
    """يحمّل ملف .env إن وُجد. يرجع عدد المتغيرات التي ضُبطت. لا يستبدل متغيراً مضبوطاً في البيئة إلا إن override=True."""
    try:
        with open(path, encoding='utf-8-sig') as f:
            values = parse_env_text(f.read())
    except FileNotFoundError:
        return 0
    n = 0
    for key, value in values.items():
        if override or key not in os.environ:
            os.environ[key] = value
            n += 1
    return n


def env_str(name, default=''):
    value = os.environ.get(name, '').strip()
    return value if value else default


def env_int(name, default=None):
    value = env_str(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise SystemExit(f'قيمة {name} في .env يجب أن تكون رقماً صحيحاً (الموجود: {value!r})') from None


def env_bool(name, default=False):
    value = env_str(name).lower()
    if not value:
        return default
    if value in ('1', 'true', 'yes', 'on', 'نعم'):
        return True
    if value in ('0', 'false', 'no', 'off', 'لا'):
        return False
    raise SystemExit(f'قيمة {name} في .env يجب أن تكون 1 أو 0 (الموجود: {value!r})')


def env_path(name, default):
    """مسار من البيئة؛ النسبي يُحسب من مجلد المشروع."""
    value = env_str(name) or default
    value = os.path.expanduser(value)
    return value if os.path.isabs(value) else os.path.normpath(os.path.join(BASE_DIR, value))


load_env()

# مجلد التخزين الدائم (قواعد البيانات، المستخدمون، الرفعات، السجل). الافتراضي: ./data بجانب المشروع.
DATA_DIR = env_path('BOT_DATA_DIR', 'data')
