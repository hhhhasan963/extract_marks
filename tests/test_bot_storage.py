"""اختبار دوال البوت التي تتعامل مع القاعدتين بلا تلغرام: تُستخرج من bot.py وتُنفَّذ بكائنات مُحاكاة. تشغيل: python tests/test_bot_storage.py"""
import ast
import datetime
import logging
import os
import sys
import tempfile
from contextlib import closing
from html import escape as _esc

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..')
sys.path[:0] = [ROOT, HERE]

import marks_db
import unverified_db
from result_schema import make_issue
from test_unverified_db import make_file, sample

NAMES = {'_store_in_db', 'handle_delete_file', 'handle_export_unverified', 'handle_delete_unverified'}


def build_env():
    tree = ast.parse(open(os.path.join(ROOT, 'bot.py'), encoding='utf-8').read())
    fns = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in NAMES]
    assert {f.name for f in fns} == NAMES
    for f in fns:
        f.decorator_list = []
    d = tempfile.mkdtemp()
    replies, docs = [], []

    class Bot:
        def reply_to(self, m, t): replies.append(t)
        def send_document(self, chat, buf, caption=None): docs.append((buf.name, buf.getvalue().decode('utf-8-sig'), caption))

    class Access:
        @staticmethod
        def is_main_admin(uid): return uid == 1

    ns = {'closing': closing, 'marks_db': marks_db, 'unverified_db': unverified_db, 'make_issue': make_issue,
          'log': logging.getLogger('t'), 'DB_PATH': os.path.join(d, 'marks.db'),
          'UNVERIFIED_DB_PATH': os.path.join(d, 'unverified.db'), '_esc': _esc, 'bot': Bot(), 'access': Access,
          'is_authorized': lambda uid: uid in (1, 2), 'UNAUTHORIZED_MSG': 'ممنوع'}
    exec(compile(ast.Module(fns, []), 'bot', 'exec'), ns)
    return ns, replies, docs


class Msg:
    def __init__(self, text, uid=1):
        self.text, self.from_user, self.chat = text, type('U', (), {'id': uid}), type('C', (), {'id': 9})


def test_store_and_delete():
    ns, replies, docs = build_env()
    failed = []
    sep = datetime.date(2026, 9, 20)
    label = ns['_store_in_db'](sample(), 'elec', make_file('s1'), 'a.pdf', 7, failed, sep)
    assert label == '[#1 غ#1]' and not failed, (label, failed)
    again = ns['_store_in_db'](sample(), 'elec', make_file('s1'), 'a.pdf', 7, failed, sep)
    assert again == '' and 'مرفوع سابقاً' in failed[-1]['reason'] and '/delete_file 1' in failed[-1]['reason']
    # ملف بلا أي صف موثوق: يُحفظ في قاعدة غير الموثوقين فقط
    only = sample()
    only['records'] = []
    label2 = ns['_store_in_db'](only, 'elec', make_file('s2'), 'b.pdf', 7, [], sep)
    assert label2 == '[غ#2]'
    failed2 = []
    assert ns['_store_in_db'](only, 'elec', make_file('s2'), 'b.pdf', 7, failed2, sep) == ''
    assert '/delete_unverified 2' in failed2[-1]['reason']
    # ملف لا فيه موثوق ولا غير موثوق: لا شيء
    clean = sample()
    for k in ('unnumbered', 'approx', 'duplicates', 'unmarked', 'skipped'):
        clean[k] = []
    clean['records'] = [r for r in clean['records'] if r['num'] >= 500]
    assert ns['_store_in_db'](clean, 'elec', make_file('s3'), 'c.pdf', 7, [], sep) == '[#2]'
    # دورة مكتوبة (ثاني) تخالف وقت الوصول (تشرين الأول ← تكميلي): تنبيه يظهر في المشاكل
    alerts = []
    assert ns['_store_in_db'](clean, 'elec', make_file('s4'), 'd.pdf', 7, alerts, datetime.date(2026, 10, 5)) == '[#3]'
    assert len(alerts) == 1 and alerts[0]['reason'].startswith('تنبيه: الدورة المكتوبة في الملف (ثاني) تخالف')
    # أوامر
    ns['handle_export_unverified'](Msg('/export_unverified'))
    assert 'ملفات: 2' in replies[-1] and 'unknown_ids: 11' in replies[-1]
    ns['handle_export_unverified'](Msg('/export_unverified unmarked 1'))
    assert docs[-1][0] == 'unmarked_غ1.csv' and len(docs[-1][1].strip().splitlines()) == 3
    ns['handle_export_unverified'](Msg('/export_unverified كذا'))
    assert 'الفئة' in replies[-1]
    ns['handle_delete_file'](Msg('/delete_file 1', uid=2))
    assert replies[-1] == 'ممنوع'
    ns['handle_delete_file'](Msg('/delete_file 1'))
    assert 'حُذف الملف 1' in replies[-1] and 'من غير الموثوقين' in replies[-1]
    with closing(unverified_db.connect(ns['UNVERIFIED_DB_PATH'])) as u:
        assert [r['file_id'] for r in u.execute('SELECT file_id FROM files')] == [2]
    ns['handle_delete_unverified'](Msg('/delete_unverified 2'))
    assert 'حُذف الملف غ#2' in replies[-1]
    ns['handle_delete_unverified'](Msg('/delete_unverified 2'))
    assert 'لا يوجد' in replies[-1]


if __name__ == '__main__':
    test_store_and_delete()
    print('ok   test_store_and_delete')
    print('1 tests passed')
