"""ترحيل رموز الأقسام القديمة (arabic.csv، et.csv، civil_topo.csv …) إلى الرموز الجديدة (arabic، medical_electronics، topography …).

يعمل تلقائياً مرة واحدة لكل تشغيل عند أول استعمال لإدارة القاعدة أو حفظ ملف (manage._connect)، ولا يفعل شيئاً إن لم يجد رموزاً قديمة.
عند وجود رموز قديمة: نسخة احتياطية للقاعدتين ثم تعديل departments.code (marks.db) وfiles.department_code (unverified.db).
يدوياً:  python migrate_codes.py [مسار_marks.db مسار_unverified.db]
"""
import os
import sqlite3
import sys
from contextlib import closing

LEGACY = {
    'arabic.csv': 'arabic', 'english.csv': 'english', 'french.csv': 'french', 'parisan.csv': 'persian',
    'geography.csv': 'geography', 'history.csv': 'history', 'philosophy.csv': 'philosophy',
    'archeology.csv': 'archaeology', 'sociology.csv': 'sociology', 'turkish.csv': 'turkish',
    'biology.csv': 'biology', 'math.csv': 'math', 'chemistry.csv': 'chemistry', 'physics.csv': 'physics',
    'geology.csv': 'geology', 'statics.csv': 'statistics',
    'm.csv': 'mechatronics', 'et.csv': 'medical_electronics', 'c.csv': 'computers', 'e.csv': 'electronics',
    'ct.csv': 'control_automation', 'd.csv': 'electric_drives', 'co.csv': 'communications',
    'p.csv': 'power_systems', 'en.csv': 'electronic_systems',
    'civil_general.csv': 'civil_general', 'civil_topo.csv': 'topography', 'civil_water.csv': 'water',
}
_done = set()


def _arabic_names():
    """رمز جديد ← اسم عربي، لتصحيح أسماء الأقسام التي خُزّنت برمزها (ملفات HTML القديمة)."""
    import adab_processor, civil_processor
    names = {code: ar for ar, code in adab_processor.DEPT_MAPPING_HTML.items()}
    names.update({LEGACY.get(k, k): v for k, v in civil_processor.DEPT_MAPPING_CIVIL.items()})
    return names


def _pending(paths):
    n = 0
    marks, unv = paths
    if os.path.exists(marks):
        with closing(sqlite3.connect(marks)) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='departments'").fetchone():
                n += c.execute(f"SELECT count(*) FROM departments WHERE code IN ({','.join('?' * len(LEGACY))})",
                               list(LEGACY)).fetchone()[0]
    if os.path.exists(unv):
        with closing(sqlite3.connect(unv)) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='files'").fetchone():
                n += c.execute(f"SELECT count(*) FROM files WHERE department_code IN ({','.join('?' * len(LEGACY))})",
                               list(LEGACY)).fetchone()[0]
    return n


def run(paths):
    """يرحّل الرموز ويرجع {'departments': n, 'unverified_files': n, 'skipped': [...]}."""
    marks, unv = paths
    out = {'departments': 0, 'unverified_files': 0, 'skipped': []}
    if not _pending(paths):
        return out
    import admin
    admin.backup(paths, 'before-rename-department-codes')
    names = _arabic_names()
    with admin.audit('rename_department_codes', 'all', LEGACY):
        if os.path.exists(marks):
            with closing(sqlite3.connect(marks)) as c, c:
                for old, new in LEGACY.items():
                    for dept_id, faculty_id, name in c.execute("SELECT department_id, faculty_id, name FROM departments "
                                                               "WHERE code = ?", (old,)).fetchall():
                        if c.execute("SELECT 1 FROM departments WHERE faculty_id = ? AND code = ?", (faculty_id, new)).fetchone():
                            out['skipped'].append(f'{old} ← {new} موجود مسبقاً (دمجه يدوياً)')
                            continue
                        c.execute("UPDATE departments SET code = ?, name = ? WHERE department_id = ?",
                                  (new, names.get(new, name) if name in (old, new) else name, dept_id))
                        out['departments'] += 1
        if os.path.exists(unv):
            with closing(sqlite3.connect(unv)) as c, c:
                for old, new in LEGACY.items():
                    out['unverified_files'] += c.execute(
                        "UPDATE files SET department_code = ?, department_name = CASE WHEN department_name IN (?, ?) "
                        "THEN ? ELSE department_name END WHERE department_code = ?",
                        (new, old, new, names.get(new, new), old)).rowcount
    return out


def run_once(paths):
    key = tuple(paths)
    if key in _done:
        return None
    _done.add(key)
    return run(paths)


if __name__ == '__main__':
    import local_service
    p = tuple(sys.argv[1:3]) if len(sys.argv) >= 3 else local_service.db_paths()
    print(run(p))
