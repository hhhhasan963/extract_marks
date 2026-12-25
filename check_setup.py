"""
check_setup.py — فحص جاهزية التشغيل المحلي (لا يشغّل البوت ولا يغيّر شيئاً سوى إنشاء مجلد التخزين).

    python check_setup.py            يفحص بايثون والمكتبات وSQLite و.env ومجلد التخزين
    python check_setup.py --online   ويتصل بتلغرام للتحقق من التوكن (getMe)
"""
import argparse
import importlib
import importlib.metadata as metadata
import os
import re
import sqlite3
import sys
import tempfile

import config

OK, BAD, WARN = '✅', '❌', '⚠️ '
problems = 0


def report(ok, text, warn=False):
    global problems
    mark = OK if ok else (WARN if warn else BAD)
    if not ok and not warn:
        problems += 1
    print(f'{mark} {text}')


def installed_version(pip_name):
    try:
        return metadata.version(pip_name)
    except metadata.PackageNotFoundError:
        return None


def required_minimum(pip_name):
    """الحد الأدنى للمكتبة من requirements.txt (السطر `name>=X`)، أو None."""
    try:
        with open(os.path.join(config.BASE_DIR, 'requirements.txt'), encoding='utf-8') as f:
            for line in f:
                m = re.match(rf'\s*{re.escape(pip_name)}\s*>=\s*([0-9][0-9.]*)', line, re.I)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r'\d+', v)[:4])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--online', action='store_true', help='يتحقق من التوكن عبر الاتصال بتلغرام')
    a = ap.parse_args()

    print(f'مجلد المشروع: {config.BASE_DIR}')
    report(sys.version_info >= (3, 12), f'Python {sys.version.split()[0]} (المطلوب 3.12 فأعلى)')

    for mod, pip in (('telebot', 'pyTelegramBotAPI'), ('pdfplumber', 'pdfplumber'), ('numpy', 'numpy'),
                     ('bs4', 'beautifulsoup4'), ('pandas', 'pandas'), ('lxml', 'lxml')):
        try:
            importlib.import_module(mod)
        except Exception as e:                                          # noqa: BLE001
            report(False, f'مكتبة {pip} غير مثبّتة ({type(e).__name__}) ← pip install -r requirements.txt')
            continue
        have, need = installed_version(pip), required_minimum(pip)
        if have and need and version_tuple(have) < version_tuple(need):
            report(False, f'مكتبة {pip} {have} أقدم من المطلوب {need} ← pip install -U -r requirements.txt', warn=True)
        else:
            report(True, f'مكتبة {pip} {have or ""}'.strip())

    ver = sqlite3.sqlite_version
    report(sqlite3.sqlite_version_info >= (3, 31, 0), f'SQLite {ver} (المطلوب 3.31 فأعلى)')
    try:
        c = sqlite3.connect(':memory:')
        c.execute('CREATE VIRTUAL TABLE t USING fts5(x)')
        c.execute('CREATE TABLE g (a, b TEXT GENERATED ALWAYS AS (a) VIRTUAL)')
        report(True, 'SQLite يدعم FTS5 والأعمدة المحسوبة')
    except sqlite3.Error as e:
        report(False, f'SQLite لا يدعم FTS5 أو الأعمدة المحسوبة: {e}')

    env_found = os.path.exists(config.ENV_FILE)
    report(env_found, f'ملف .env {"موجود" if env_found else "غير موجود ← انسخ .env.example إلى .env"}')
    token = config.env_str('BOT_TOKEN')
    report(bool(re.fullmatch(r'\d{6,}:[\w-]{20,}', token)), 'BOT_TOKEN مضبوط بصيغة صحيحة' if token else
           'BOT_TOKEN غير مضبوط في .env')
    admin = config.env_int('MAIN_ADMIN_ID', None)
    report(admin is not None, f'MAIN_ADMIN_ID = {admin}' if admin else
           'MAIN_ADMIN_ID غير مضبوط (يُستعمل معرّف افتراضي قديم لا يخصك)', warn=True)

    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=config.DATA_DIR):
            pass
        report(True, f'مجلد التخزين قابل للكتابة: {config.DATA_DIR}')
    except OSError as e:
        report(False, f'مجلد التخزين {config.DATA_DIR} غير قابل للكتابة: {e}')

    if a.online and token:
        try:
            import telebot
            me = telebot.TeleBot(token).get_me()
            report(True, f'تلغرام قبل التوكن: @{me.username}')
        except Exception as e:                                          # noqa: BLE001
            report(False, f'تعذّر التحقق من التوكن عبر تلغرام: {e}')

    print('\nكل شيء جاهز: شغّل  python bot.py' if not problems else f'\nيوجد {problems} مشكلة يجب حلها قبل التشغيل.')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
