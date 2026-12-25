"""إدارة القاعدة: نسخ احتياطي/استعادة للقاعدتين معاً، سجل العمليات (audit.db)، والملفات التي تعذّر تسجيلها."""
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime

import config


def _backups():
    return os.path.join(config.DATA_DIR, "backups")


def _copy(src, dst):
    with closing(sqlite3.connect(src)) as a, closing(sqlite3.connect(dst)) as b:
        a.backup(b)


def backup(paths, reason="manual"):
    name = f"{datetime.now():%Y%m%d-%H%M%S-%f}-{reason}"
    folder = os.path.join(_backups(), name)
    os.makedirs(folder)
    for key, path in zip(("marks.db", "unverified.db"), paths):
        if os.path.exists(path):
            _copy(path, os.path.join(folder, key))
    return name


def list_backups():
    return sorted(os.listdir(_backups()), reverse=True) if os.path.isdir(_backups()) else []


def restore(paths, name):
    if not re.fullmatch(r"[\w-]+", name) or name not in list_backups():
        raise ValueError("النسخة غير موجودة")
    with audit("restore", name):
        backup(paths, "before-restore")
        for key, path in zip(("marks.db", "unverified.db"), paths):
            saved = os.path.join(_backups(), name, key)
            if os.path.exists(saved):
                _copy(saved, path)
            else:  # لم تكن القاعدة موجودة وقت النسخ
                for extra in ("", "-wal", "-shm"):
                    if os.path.exists(path + extra):
                        os.remove(path + extra)


def _audit_db():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(os.path.join(config.DATA_DIR, "audit.db"))
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY, time TEXT, action TEXT, "
                 "target TEXT, before TEXT, after TEXT, state TEXT)")
    return conn


@contextmanager
def audit(action, target, before=None, after=None):
    dump = lambda v: json.dumps(v, ensure_ascii=False, default=str)
    with closing(_audit_db()) as conn:
        with conn:
            row = conn.execute("INSERT INTO audit_log (time, action, target, before, after, state) VALUES (?,?,?,?,?,?)",
                               (datetime.now().isoformat(" ", "seconds"), action, str(target), dump(before),
                                dump(after), "pending")).lastrowid
        state = "failed"
        try:
            yield
            state = "done"
        finally:
            with conn:
                conn.execute("UPDATE audit_log SET state = ? WHERE id = ?", (state, row))


def audit_rows(limit=50):
    with closing(_audit_db()) as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))]
    undoable = {"edit_mark", "clear_notes", "set_name", "rename_subject", "rename_department"}
    return [{**r, "undoable": r["action"] in undoable and r["state"] == "done"} for r in rows]



def set_state(audit_id, state):
    with closing(_audit_db()) as conn, conn:
        conn.execute("UPDATE audit_log SET state = ? WHERE id = ?", (state, audit_id))


def backup_sizes():
    """{اسم النسخة: الحجم بالبايت}."""
    out = {}
    for name in list_backups():
        folder = os.path.join(_backups(), name)
        out[name] = sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder))
    return out


def prune(keep):
    """يحذف أقدم النسخ ويُبقي أحدث keep نسخة. يرجع عدد المحذوف."""
    import shutil
    old = list_backups()[max(int(keep), 1):]
    with audit("prune_backups", len(old), old[:50]):
        for name in old:
            shutil.rmtree(os.path.join(_backups(), name), ignore_errors=True)
    return len(old)
