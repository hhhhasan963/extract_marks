"""إدارة الطلاب والعلامات: بحث، صفحة طالب، تعديل علامة بسبب، الاسم الأساسي، ودمج طالبين."""
import re
from contextlib import closing

import admin
import local_service
import manage
import marks_db


def _one(conn, sql, *args):
    row = conn.execute(sql, args).fetchone()
    if not row:
        raise marks_db.DBLoadError("السجل غير موجود")
    return row


def search(query):
    query = query.strip()
    if query.isdigit():
        where, arg = "s.university_id = ?", int(query)
    else:
        words = re.findall(r"\w+", marks_db.normalize_name(query))
        if not words:
            return []
        where = ("s.student_id IN (SELECT n.student_id FROM student_names_fts t "
                 "JOIN student_names n ON n.name_id = t.rowid WHERE student_names_fts MATCH ?)")
        arg = " ".join(f'"{w}"*' for w in words)
    with closing(manage._connect()) as conn:
        return [dict(r) for r in conn.execute(
            "SELECT s.student_id, s.university_id, s.name, d.name AS department FROM students s "
            f"JOIN departments d USING (department_id) WHERE {where} ORDER BY s.name LIMIT 50", (arg,))]


def detail(student_id):
    with closing(manage._connect()) as conn:
        student = dict(_one(conn, "SELECT s.*, d.name AS department FROM students s JOIN departments d "
                                  "USING (department_id) WHERE student_id = ?", student_id))
        student["names"] = [dict(r) for r in conn.execute(
            "SELECT name_id, name, cnt FROM student_names WHERE student_id = ? ORDER BY cnt DESC", (student_id,))]
        student["marks"] = [dict(r) for r in conn.execute(
            "SELECT m.mark_id, m.theory, m.practical, m.total, f.file_id, f.academic_year, f.semester, "
            "sub.name AS subject, sub.study_year FROM marks m JOIN files f USING (file_id) "
            "JOIN subjects sub USING (subject_id) WHERE m.student_id = ? "
            "ORDER BY f.academic_year, f.semester, sub.name", (student_id,))]
    return student


def _value(text):
    text = str(text if text is not None else "").strip()
    if not text:
        return None
    try:
        number = float(text)
        return int(number) if number.is_integer() else number
    except ValueError:
        return text


def edit_mark(mark_id, theory, practical, total, reason):
    if not reason.strip():
        raise marks_db.DBLoadError("سبب التعديل إجباري")
    new = {"theory": _value(theory), "practical": _value(practical), "total": _value(total)}
    with closing(manage._connect()) as conn:
        before = dict(_one(conn, "SELECT file_id, student_id, theory, practical, total FROM marks "
                                 "WHERE mark_id = ?", mark_id))
        with admin.audit("edit_mark", mark_id, before, {**new, "reason": reason.strip()}), manage.tx(conn):
            conn.execute("UPDATE marks SET theory = ?, practical = ?, total = ? WHERE mark_id = ?",
                         (*new.values(), mark_id))


def set_name(student_id, name):
    if not name.strip():
        raise marks_db.DBLoadError("الاسم فارغ")
    with closing(manage._connect()) as conn:
        before = _one(conn, "SELECT name FROM students WHERE student_id = ?", student_id)["name"]
        with admin.audit("set_name", student_id, before, name.strip()), manage.tx(conn):
            conn.execute("UPDATE students SET name = ?, name_locked = 1 WHERE student_id = ?",
                         (name.strip(), student_id))


def delete_name(name_id):
    with closing(manage._connect()) as conn:
        row = dict(_one(conn, "SELECT * FROM student_names WHERE name_id = ?", name_id))
        with admin.audit("delete_name", name_id, row), manage.tx(conn):
            conn.execute("DELETE FROM student_names WHERE name_id = ?", (name_id,))
            marks_db._refresh_primary_names(conn, [row["student_id"]])


def merge(target_id, duplicate_number):
    """ينقل علامات وأسماء الطالب ذي الرقم المكرر (من القسم نفسه) إلى target ثم يحذف الرقم المكرر."""
    with closing(manage._connect()) as conn:
        target = _one(conn, "SELECT * FROM students WHERE student_id = ?", target_id)
        source = _one(conn, "SELECT * FROM students WHERE university_id = ? AND department_id = ?",
                      int(duplicate_number), target["department_id"])
        sid = source["student_id"]
        if sid == target_id:
            raise marks_db.DBLoadError("الرقمان للطالب نفسه")
        admin.backup(local_service.db_paths(), "before-merge")
        moved = [r[0] for r in conn.execute("SELECT mark_id FROM marks WHERE student_id = ?", (sid,))]
        with admin.audit("merge_students", target_id, {**dict(source), "mark_ids": moved}, dict(target)), manage.tx(conn):
            conn.execute("UPDATE marks SET student_id = ? WHERE student_id = ?", (target_id, sid))
            conn.execute("INSERT INTO student_names (student_id, name, name_norm, cnt) "
                         "SELECT ?, name, name_norm, cnt FROM student_names WHERE student_id = ? "
                         "ON CONFLICT (student_id, name) DO UPDATE SET cnt = cnt + excluded.cnt", (target_id, sid))
            conn.execute("DELETE FROM students WHERE student_id = ?", (sid,))
            marks_db._refresh_primary_names(conn, [target_id])
