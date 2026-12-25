"""إدارة المستخدمين المصرّح لهم (ملف خارجي users.json + متغير بيئة للبذر).

  BOT_USERS = "123:adab,456:elec,789:civil"   مستخدمون يُضافون عند الإقلاع إن لم يكونوا موجودين.
  CIVIL_USER_IDS = "111,222"   اختصار لمستخدمي كلية الهندسة المدنية.
  الملف: <BOT_DATA_DIR>/users.json  {"users": {"<id>": "adab|elec|civil"}}
  المسؤول الرئيسي (MAIN_ADMIN_ID في .env) وحده يضيف/يحذف المستخدمين عبر /adduser /removeuser.
"""
import json
import logging
import os
import tempfile
import threading

import config

log = logging.getLogger(__name__)

FACULTIES = ('adab', 'elec', 'civil', 'elom')
# معرّف المسؤول الرئيسي (MAIN_ADMIN_ID في .env) وكليته الافتراضية (MAIN_ADMIN_FACULTY)
MAIN_ADMIN_ID = config.env_int('MAIN_ADMIN_ID', 461851914)
DEFAULT_MAIN_ADMIN_FACULTY = config.env_str('MAIN_ADMIN_FACULTY', 'elec')

_lock = threading.Lock()
_users = {}


def _path():
    return os.path.join(config.DATA_DIR, 'users.json')


def _parse_env():
    out = {}
    for part in os.environ.get('BOT_USERS', '').replace(';', ',').split(','):
        part = part.strip()
        if not part:
            continue
        uid, _, fac = part.partition(':')
        try:
            uid = int(uid.strip())
        except ValueError:
            log.warning('BOT_USERS: عنصر غير صالح: %r', part)
            continue
        fac = fac.strip() or 'adab'
        if fac not in FACULTIES:
            log.warning('BOT_USERS: كلية غير معروفة للمستخدم %s: %r', uid, fac)
            continue
        out[uid] = fac
    # CIVIL_USER_IDS=111,222 : اختصار لإضافة مستخدمي كلية الهندسة المدنية (لا يُغيّر من ورد في BOT_USERS)
    for part in os.environ.get('CIVIL_USER_IDS', '').replace(';', ',').split(','):
        part = part.strip()
        if not part:
            continue
        try:
            out.setdefault(int(part), 'civil')
        except ValueError:
            log.warning('CIVIL_USER_IDS: عنصر غير صالح: %r', part)
    return out


def _save_locked():
    p = _path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'users': {str(k): v for k, v in _users.items()}}, f,
                      ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load():
    with _lock:
        _users.clear()
        try:
            with open(_path(), encoding='utf-8') as f:
                data = json.load(f)
            for k, v in (data.get('users') or {}).items():
                if v in FACULTIES:
                    _users[int(k)] = v
        except FileNotFoundError:
            pass
        except Exception as e:
            log.error('تعذر قراءة users.json: %s', e)
        changed = False
        for uid, fac in _parse_env().items():
            if uid not in _users:
                _users[uid] = fac
                changed = True
        if MAIN_ADMIN_ID not in _users:
            _users[MAIN_ADMIN_ID] = DEFAULT_MAIN_ADMIN_FACULTY
            changed = True
        if changed:
            try:
                _save_locked()
            except Exception as e:
                log.error('تعذر حفظ users.json: %s', e)


def is_authorized(user_id):
    with _lock:
        return user_id in _users


def is_main_admin(user_id):
    return user_id == MAIN_ADMIN_ID


def faculty_of(user_id, default=None):
    with _lock:
        return _users.get(user_id, default)


def list_users():
    with _lock:
        return dict(_users)


def add_user(user_id, faculty):
    if faculty not in FACULTIES:
        raise ValueError('faculty')
    with _lock:
        _users[user_id] = faculty
        _save_locked()


def remove_user(user_id):
    if user_id == MAIN_ADMIN_ID:
        return False
    with _lock:
        if user_id not in _users:
            return False
        del _users[user_id]
        _save_locked()
        return True
