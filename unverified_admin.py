"""غير الموثوقين: عرض الصفوف بلا رقم موثوق أو بلا علامة، وترقية صف إلى القاعدة الرئيسية بعد تصحيحه يدوياً."""
from contextlib import closing

import admin
import local_service
import manage
import marks_db
import students
import unverified_db
from extractor import MIN_VALID_ID

CATEGORIES = unverified_db.CATEGORIES


def _unv():
    return unverified_db.connect(local_service.db_paths()[1])


def _check(category):
    if category not in CATEGORIES:
        raise marks_db.DBLoadError("فئة غير معروفة")


def listing(category, status="pending", file_id=0, q="", page=1, size=50):
    _check(category)
    where, args = [], []
    if status != "all":
        where.append("u.review_status = ?")
        args.append(status)
    if file_id:
        where.append("u.file_id = ?")
        args.append(file_id)
    if q:
        where.append("(instr(u.name, ?) OR instr(f.original_name, ?) OR instr(CAST(COALESCE(u.university_id, '') AS TEXT), ?))")
        args += [q, q, q]
    sql = f"FROM {category} u JOIN files f USING (file_id)" + (" WHERE " + " AND ".join(where) if where else "")
    extra = "u.reason, u.id_raw, u.id_approx, " if category == "unknown_ids" else ""
    with closing(_unv()) as conn:
        total = conn.execute(f"SELECT count(*) {sql}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT u.id, u.file_id, f.original_name, f.subject, f.academic_year, {extra}u.university_id, u.name, "
            f"u.theory, u.practical, u.total, u.row_in_file, u.review_status, u.review_note {sql} "
            "ORDER BY u.file_id DESC, u.row_in_file LIMIT ? OFFSET ?", (*args, size, (max(page, 1) - 1) * size)).fetchall()
        return {"total": total, "size": size, "counts": unverified_db.counts(conn), "rows": [dict(r) for r in rows]}


def reject(category, row_id, note):
    _check(category)
    with closing(_unv()) as conn, admin.audit("reject_unverified", f"{category}:{row_id}", None, note):
        conn.execute(f"UPDATE {category} SET review_status = 'rejected', review_note = ? WHERE id = ?", (note, row_id))


def _same(a, b):
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a) == str(b)


def _finish(unv, category, row_id, number):
    assigned = ", assigned_university_id = ?" if category == "unknown_ids" else ""
    unv.execute(f"UPDATE {category} SET review_status = 'resolved', review_note = ?{assigned} WHERE id = ?",
                ("رُقّي إلى القاعدة الرئيسية", *([number] if assigned else []), row_id))


def promote(category, row_id, university_id, name, theory, practical, total):
    _check(category)
    try:
        number = int(str(university_id).strip())
    except ValueError:
        raise marks_db.DBLoadError("الرقم الجامعي غير صالح")
    if number < MIN_VALID_ID:
        raise marks_db.DBLoadError(f"الرقم الجامعي أقل من الحد المقبول ({MIN_VALID_ID})")
    mark = {"theory": students._value(theory), "practical": students._value(practical), "total": students._value(total)}
    if mark["total"] is None:
        raise marks_db.DBLoadError("أدخل العلامة النهائية (أو حالة مثل غائب)")
    with closing(_unv()) as unv, closing(manage._connect()) as main:
        row = unv.execute(f"SELECT u.*, f.sha256, f.main_file_id FROM {category} u JOIN files f USING (file_id) "
                          "WHERE u.id = ?", (row_id,)).fetchone()
        if not row or row["review_status"] != "pending":
            raise marks_db.DBLoadError("الصف غير موجود أو سبقت معالجته")
        found = (main.execute("SELECT f.file_id, s.department_id FROM files f JOIN subjects s USING (subject_id) "
                              "WHERE f.file_id = ?", (row["main_file_id"],)).fetchone() if row["main_file_id"] else None) \
            or main.execute("SELECT f.file_id, s.department_id FROM files f JOIN subjects s USING (subject_id) "
                            "WHERE f.sha256 = ?", (row["sha256"],)).fetchone()
        if not found:
            raise marks_db.DBLoadError("الملف غير مسجل في القاعدة الرئيسية؛ احذفه وأعد رفعه أولاً")
        if row["row_in_file"] is None:
            raise marks_db.DBLoadError("رقم سطر الصف غير معروف")
        existing = main.execute("SELECT s.university_id, m.total FROM marks m JOIN students s ON s.student_id = m.student_id "
                                "WHERE m.file_id = ? AND m.row_in_file = ?", (found["file_id"], row["row_in_file"])).fetchone()
        if existing:
            if existing["university_id"] == number and _same(existing["total"], mark["total"]):
                _finish(unv, category, row_id, number)       # أُدرج سابقاً وتعذّر تحديث الصف المعلّق: نُكمل فقط
                return
            raise marks_db.DBLoadError("هذا الصف موجود في القاعدة الرئيسية بعلامة أو رقم مختلف")
        name = name.strip() or row["name"] or str(number)
        with admin.audit("promote_unverified", f"{category}:{row_id}", dict(row),
                         {"university_id": number, "file_id": found["file_id"], **mark}), manage.tx(main):
            sid = main.execute("SELECT student_id FROM students WHERE university_id = ? AND department_id = ?",
                               (number, found["department_id"])).fetchone()
            sid = sid["student_id"] if sid else main.execute(
                "INSERT INTO students (university_id, department_id, name) VALUES (?,?,?)",
                (number, found["department_id"], name)).lastrowid
            main.execute("INSERT INTO student_names (student_id, name, name_norm, cnt) VALUES (?,?,?,1) "
                         "ON CONFLICT (student_id, name) DO UPDATE SET cnt = cnt + 1",
                         (sid, name, marks_db.normalize_name(name)))
            main.execute("INSERT INTO marks (file_id, student_id, theory, practical, total, page, row_in_file) "
                         "VALUES (?,?,?,?,?,?,?)", (found["file_id"], sid, *mark.values(), row["page"], row["row_in_file"]))
            main.execute("UPDATE files SET rows_loaded = rows_loaded + 1 WHERE file_id = ?", (found["file_id"],))
            marks_db._refresh_primary_names(main, [sid])
        _finish(unv, category, row_id, number)
