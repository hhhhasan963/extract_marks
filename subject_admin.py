"""إدارة المواد والأقسام: قائمة، إضافة، إعادة تسمية، دمج (مع أسماء بديلة)، كشف المكرر، استيراد/تصدير CSV."""
import csv
import io
import json
import os
import shutil
from contextlib import closing
from difflib import SequenceMatcher

import adab_processor
import admin
import import_subjects
import local_service
import manage
import marks_db

SELECT = ("SELECT s.subject_id, s.name, s.study_year, s.term, d.department_id, d.code AS department_code, "
          "d.name AS department, fa.code AS faculty, "
          "(SELECT count(*) FROM files f WHERE f.subject_id = s.subject_id) AS files "
          "FROM subjects s JOIN departments d USING (department_id) JOIN faculties fa USING (faculty_id)")


def _conn():
    conn = manage._connect()
    return conn


def replace_in_subs(data, code, year, old, new):
    """يبدّل اسم المادة القديم بالجديد داخل قاموس subs.json ({قسم: {سنة: [مواد]}}). يرجع هل تغيّر شيء."""
    names = (data.get(code) or {}).get(str(year))
    if not isinstance(names, list) or old not in names:
        return False
    names.remove(old)
    if new not in names:
        names.append(new)
    return True


def _sync_subs(conn, department_id, study_year, old, new):
    """أسماء مواد الآداب تُحَلّ من subs.json؛ فنحوّل الاسم القديم فيه إلى الجديد (وفي الذاكرة)."""
    code = conn.execute("SELECT code FROM departments WHERE department_id = ?", (department_id,)).fetchone()[0]
    path = os.path.join(os.path.dirname(os.path.abspath(adab_processor.__file__)), "subs.json")
    if old == new or not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if replace_in_subs(data, code, study_year, old, new):
        shutil.copy(path, path + ".bak")
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)
    if local_service.SUBS_DATA:
        replace_in_subs(local_service.SUBS_DATA, code, study_year, old, new)


def _subject(conn, subject_id):
    row = conn.execute("SELECT * FROM subjects WHERE subject_id = ?", (subject_id,)).fetchone()
    if not row:
        raise marks_db.DBLoadError("المادة غير موجودة")
    return row


def listing(department_id=None, year=None, q=""):
    where, args = [], []
    for clause, value in (("d.department_id = ?", department_id), ("s.study_year = ?", year)):
        if value:
            where.append(clause)
            args.append(value)
    if q:
        where.append("instr(s.name, ?)")
        args.append(q)
    with closing(_conn()) as conn:
        rows = conn.execute(SELECT + (" WHERE " + " AND ".join(where) if where else "") +
                            " ORDER BY fa.code, d.code, s.study_year, s.name LIMIT 500", args).fetchall()
        departments = conn.execute("SELECT d.department_id, d.name, fa.code AS faculty FROM departments d "
                                   "JOIN faculties fa USING (faculty_id) ORDER BY fa.code, d.name").fetchall()
    return {"subjects": [dict(r) for r in rows], "departments": [dict(r) for r in departments]}


def duplicates(threshold=0.85):
    """أزواج مواد متشابهة في القسم نفسه (تشابه الاسم بعد التطبيع)."""
    with closing(_conn()) as conn:
        rows = conn.execute(SELECT + " ORDER BY d.department_id, s.subject_id").fetchall()
    found = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if a["department_id"] != b["department_id"]:
                break
            ratio = SequenceMatcher(None, marks_db.normalize_name(a["name"]), marks_db.normalize_name(b["name"])).ratio()
            if ratio >= threshold:
                found.append({"a": dict(a), "b": dict(b), "ratio": round(ratio, 2)})
    return sorted(found, key=lambda x: -x["ratio"])[:100]


def add(faculty, department_code, study_year, name, term=None, department_name=None):
    admin.backup(local_service.db_paths(), "before-add-subject")
    with closing(_conn()) as conn:
        with admin.audit("add_subject", name, None, [faculty, department_code, study_year, term]):
            return marks_db.add_subject(conn, faculty, department_code, study_year, name, term, department_name)


def rename(subject_id, name):
    name = name.strip()
    if not name:
        raise marks_db.DBLoadError("الاسم فارغ")
    with closing(_conn()) as conn:
        old = _subject(conn, subject_id)
        norm = marks_db.normalize_name(name)
        clash = conn.execute("SELECT subject_id FROM subjects WHERE department_id = ? AND study_year = ? AND "
                             "COALESCE(term, 0) = COALESCE(?, 0) AND name_norm = ? AND subject_id != ?",
                             (old["department_id"], old["study_year"], old["term"], norm, subject_id)).fetchone()
        if clash:
            raise marks_db.DBLoadError(f"يوجد مادة بهذا الاسم (رقم {clash['subject_id']}) — استعمل الدمج")
        with admin.audit("rename_subject", subject_id, old["name"], name), manage.tx(conn):
            conn.execute("UPDATE subjects SET name = ?, name_norm = ? WHERE subject_id = ?", (name, norm, subject_id))
            _sync_subs(conn, old["department_id"], old["study_year"], old["name"], name)


def merge(source_id, target_id):
    if source_id == target_id:
        raise marks_db.DBLoadError("المادتان واحدة")
    with closing(_conn()) as conn:
        source, target = _subject(conn, source_id), _subject(conn, target_id)
        if source["department_id"] != target["department_id"]:
            raise marks_db.DBLoadError("الدمج داخل القسم نفسه فقط")
        admin.backup(local_service.db_paths(), "before-merge-subject")
        files = [r[0] for r in conn.execute("SELECT file_id FROM files WHERE subject_id = ?", (source_id,))]
        with admin.audit("merge_subjects", source_id, {**dict(source), "file_ids": files}, dict(target)), manage.tx(conn):
            conn.execute("UPDATE files SET subject_id = ? WHERE subject_id = ?", (target_id, source_id))
            _sync_subs(conn, source["department_id"], source["study_year"], source["name"], target["name"])
            conn.execute("DELETE FROM subjects WHERE subject_id = ?", (source_id,))


def rename_department(department_id, name):
    with closing(_conn()) as conn:
        row = conn.execute("SELECT name FROM departments WHERE department_id = ?", (department_id,)).fetchone()
        if not row or not name.strip():
            raise marks_db.DBLoadError("القسم غير موجود أو الاسم فارغ")
        with admin.audit("rename_department", department_id, row["name"], name.strip()), manage.tx(conn):
            conn.execute("UPDATE departments SET name = ? WHERE department_id = ?", (name.strip(), department_id))


def export_csv():
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=import_subjects.FIELDS)
    writer.writeheader()
    with closing(_conn()) as conn:
        for r in conn.execute(SELECT + " ORDER BY fa.code, d.code, s.study_year, s.name"):
            writer.writerow({"faculty": r["faculty"], "department_code": r["department_code"],
                             "department_name": r["department"], "study_year": r["study_year"],
                             "term": r["term"] or "", "name": r["name"]})
    return "\ufeff" + out.getvalue()


def import_csv(text):
    rows = [r for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
            if any((r.get(k) or "").strip() for k in ("study_year", "term", "name"))]
    admin.backup(local_service.db_paths(), "before-import-subjects")
    with closing(_conn()) as conn, admin.audit("import_subjects", len(rows)):
        result = marks_db.import_subjects(conn, rows)
    return {**result, "errors": [list(e) for e in result["errors"]][:50]}
