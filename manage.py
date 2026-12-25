"""تبويب الملفات: بحث وفلاتر وترقيم من الخادم، وتعديل وحذف جماعي (نسخة احتياطية + سجل)."""
import sqlite3
from contextlib import closing, contextmanager

import admin
import local_service
import marks_db
import migrate_codes
import unverified_db

FROM = ("FROM files f JOIN subjects sub USING (subject_id) JOIN departments d USING (department_id) "
        "JOIN faculties fa USING (faculty_id)")
FILTERS = {"faculty": "fa.name = ?", "department": "d.name = ?", "academic_year": "f.academic_year = ?",
           "semester": "f.semester = ?"}
SORTS = {"new": "f.file_id DESC", "old": "f.file_id", "name": "f.original_name", "subject": "sub.name"}


def _drop_legacy(conn):
    """يزيل ما أُضيف في 2.11–2.18 وتقرر عدم الحاجة إليه (بعد نسخة احتياطية)."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(files)")]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    legacy_tables = [t for t in ("student_aliases", "subject_aliases", "failed_files") if t in tables]
    legacy_cols = [c for c in ("uploaded_at", "edited") if c in cols]
    if not (legacy_tables or legacy_cols):
        return
    admin.backup(local_service.db_paths(), "before-cleanup-v219")
    conn.execute("DROP TRIGGER IF EXISTS trg_uploaded")
    for col in legacy_cols:
        try:
            conn.execute(f"ALTER TABLE files DROP COLUMN {col}")
        except sqlite3.OperationalError:   # sqlite أقدم من 3.35: يبقى العمود دون ضرر
            pass
    for table in legacy_tables:
        conn.execute(f"DROP TABLE {table}")


def _connect():
    migrate_codes.run_once(local_service.db_paths())            # رموز الأقسام القديمة (.csv) ← الجديدة، مرة واحدة
    conn = marks_db.connect(local_service.db_paths()[0])
    _drop_legacy(conn)
    conn.commit()
    return conn


def ensure():
    _connect().close()


def where_sql(params):
    where, args = [], []
    for key, clause in FILTERS.items():
        if params.get(key):
            where.append(clause)
            args.append(params[key])
    for key, columns in (("q", ("f.original_name", "sub.name")), ("subject", ("sub.name",))):
        if params.get(key):
            where.append("(" + " OR ".join(f"instr({c}, ?)" for c in columns) + ")")
            args += [params[key]] * len(columns)
    if params.get("note_text"):                      # ملاحظة بنصها بالضبط (تجميع حسب الملاحظة)
        where.append("f.semester_note = ?")
        args.append(params["note_text"])
    if params.get("note"):
        where.append("f.semester_note IS " + ("NOT NULL" if params["note"] == "yes" else "NULL"))
    return FROM + (" WHERE " + " AND ".join(where) if where else ""), args


def search(params, page=1, size=50, sort="new"):
    sql, args = where_sql(params)
    with closing(_connect()) as conn:
        total = conn.execute(f"SELECT count(*) {sql}", args).fetchone()[0]
        rows = conn.execute(
            "SELECT f.file_id, f.original_name, f.academic_year, f.semester, f.semester_note, f.rows_loaded, "
            "f.rows_skipped, f.results_date, sub.name AS subject, sub.study_year, "
            "d.name AS department, fa.name AS faculty, "
            "(SELECT count(*) FROM marks m WHERE m.file_id = f.file_id) AS marks "
            f"{sql} ORDER BY {SORTS.get(sort, SORTS['new'])} LIMIT ? OFFSET ?",
            (*args, size, (max(page, 1) - 1) * size)).fetchall()
        facets = {key: [r[0] for r in conn.execute(f"SELECT DISTINCT {col} {FROM} ORDER BY 1")]
                  for key, col in (("faculty", "fa.name"), ("department", "d.name"),
                                   ("academic_year", "f.academic_year"))}
    names = marks_db.SEMESTER_NAMES
    return {"total": total, "size": size, "facets": facets,
            "files": [{**dict(r), "semester_name": names[r["semester"]]} for r in rows]}


def edit(file_ids, changes):
    changes = {k: str(v).strip() for k, v in changes.items()
               if k in ("subject", "semester", "academic_year", "results_date") and str(v).strip()}
    if not file_ids or not changes:
        return {"results": []}
    paths = local_service.db_paths()
    admin.backup(paths, "before-edit")
    results = []
    with closing(_connect()) as conn, closing(unverified_db.connect(paths[1])) as unv:
        for file_id in file_ids:
            before = marks_db.file_info(conn, file_id)
            try:
                with admin.audit("edit_file", file_id, dict(before) if before else None, changes):
                    done = marks_db.edit_file(conn, file_id, changes)
                    unverified_db.sync_from_main(unv, file_id, marks_db.file_info(conn, file_id))
                results.append({"file_id": file_id, "ok": True, "message": "؛ ".join(done)})
            except marks_db.DBLoadError as exc:
                results.append({"file_id": file_id, "ok": False, "message": str(exc)})
    return {"results": results}


def delete(file_ids):
    if not file_ids:
        return {"deleted": 0}
    admin.backup(local_service.db_paths(), "before-bulk-delete")
    deleted = 0
    with closing(_connect()) as conn:
        infos = {i: marks_db.file_info(conn, i) for i in file_ids}
    for file_id, info in infos.items():
        if info:
            with admin.audit("delete_file", file_id, dict(info)):
                local_service._delete_db_file(file_id)
            deleted += 1
    return {"deleted": deleted}


def note_groups(params):
    """الملفات المطابقة للفلاتر مجمّعة حسب نص الملاحظة (كل المجموعات لا الصفحة الحالية فقط)؛ بلا ملاحظة آخراً."""
    sql, args = where_sql({k: v for k, v in params.items() if k not in ("note", "note_text")})
    with closing(_connect()) as conn:
        rows = conn.execute(f"SELECT f.semester_note AS note, count(*) AS n {sql} GROUP BY f.semester_note "
                            "ORDER BY (f.semester_note IS NULL), n DESC", args).fetchall()
    return {"groups": [{"note": r["note"], "count": r["n"]} for r in rows]}


def delete_by_filter(filters):
    """يحذف كل الملفات المطابقة (بلا حد الصفحة) — يُشترط تحديد ملاحظة حتى لا يُحذف كل شيء بالخطأ."""
    if not (filters.get("note") or filters.get("note_text")):
        raise marks_db.DBLoadError("حدّد ملاحظة للحذف")
    return delete(ids(filters, cap=-1)["ids"])                    # LIMIT -1 في sqlite = بلا حد


def ids(params, cap=5000):
    sql, args = where_sql(params)
    with closing(_connect()) as conn:
        found = [r[0] for r in conn.execute(f"SELECT f.file_id {sql} ORDER BY f.file_id DESC LIMIT ?", (*args, cap))]
        total = conn.execute(f"SELECT count(*) {sql}", args).fetchone()[0]
    return {"ids": found, "total": total}



@contextmanager
def tx(conn):
    """معاملة فعلية (الاتصال بلا معاملات ضمنية): كل شيء أو لا شيء."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
