"""الصيانة: إحصاءات، فحص سلامة، ضغط القاعدة، وتصدير العلامات حسب الفلتر (CSV يفتحه Excel)."""
import csv
import io
import os
import sqlite3
from contextlib import closing

import admin
import local_service
import manage
import marks_db
import unverified_db

MAX_EXPORT_ROWS = 300_000


def stats():
    with closing(manage._connect()) as conn:
        totals = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("faculties", "departments", "subjects", "files", "students", "marks")}
        per_subject = [dict(r) for r in conn.execute(
            "SELECT fa.name AS faculty, d.name AS department, sub.study_year, sub.name AS subject, "
            "count(f.file_id) AS files, COALESCE(sum(f.rows_loaded), 0) AS rows_loaded, "
            "COALESCE(sum(f.rows_skipped), 0) AS rows_skipped FROM subjects sub JOIN departments d USING (department_id) "
            "JOIN faculties fa USING (faculty_id) LEFT JOIN files f USING (subject_id) "
            "GROUP BY sub.subject_id ORDER BY fa.name, d.name, sub.study_year, sub.name")]
    with closing(unverified_db.connect(local_service.db_paths()[1])) as unv:
        pending = unverified_db.counts(unv)
    size = {os.path.basename(p): os.path.getsize(p) for p in local_service.db_paths() if os.path.exists(p)}
    return {"totals": totals, "per_subject": per_subject, "unverified": pending, "sizes": size}


def integrity():
    problems, info = [], []
    for path in local_service.db_paths():
        if not os.path.exists(path):
            continue
        name = os.path.basename(path)
        with closing(sqlite3.connect(path)) as conn:
            result = [r[0] for r in conn.execute("PRAGMA integrity_check")]
            if result != ["ok"]:
                problems.append(f"{name}: " + "؛ ".join(result[:5]))
            bad = conn.execute("PRAGMA foreign_key_check").fetchall()
            if bad:
                problems.append(f"{name}: {len(bad)} ربط أجنبي مكسور")
    with closing(manage._connect()) as conn:
        checks = (
            ("طلاب بلا أي علامة", "SELECT count(*) FROM students s WHERE NOT EXISTS (SELECT 1 FROM marks m WHERE m.student_id = s.student_id)", info),
            ("صيغ أسماء بلا طالب", "SELECT count(*) FROM student_names n WHERE NOT EXISTS (SELECT 1 FROM students s WHERE s.student_id = n.student_id)", problems),
            ("علامات بلا ملف", "SELECT count(*) FROM marks m WHERE NOT EXISTS (SELECT 1 FROM files f WHERE f.file_id = m.file_id)", problems),
            ("ملفات بلا مادة", "SELECT count(*) FROM files f WHERE NOT EXISTS (SELECT 1 FROM subjects s WHERE s.subject_id = f.subject_id)", problems),
            ("ملفات عدد علاماتها يخالف المسجّل", "SELECT count(*) FROM files f WHERE f.rows_loaded != (SELECT count(*) FROM marks m WHERE m.file_id = f.file_id)", problems),
            ("أرقام جامعية في أكثر من قسم", "SELECT count(*) FROM (SELECT university_id FROM students GROUP BY university_id HAVING count(DISTINCT department_id) > 1)", info),
            ("ملفات بلا أي علامة", "SELECT count(*) FROM files f WHERE NOT EXISTS (SELECT 1 FROM marks m WHERE m.file_id = f.file_id)", info),
        )
        for label, sql, bucket in checks:
            count = conn.execute(sql).fetchone()[0]
            if count:
                bucket.append(f"{label}: {count}")
        main_ids = {r[0] for r in conn.execute("SELECT file_id FROM files")}
    with closing(unverified_db.connect(local_service.db_paths()[1])) as unv:
        dangling = [r[0] for r in unv.execute("SELECT main_file_id FROM files WHERE main_file_id IS NOT NULL")
                    if r[0] not in main_ids]
    if dangling:
        problems.append(f"ملفات غير موثوقة مرتبطة بملف رئيسي محذوف: {len(dangling)}")
    return {"ok": not problems, "problems": problems, "info": info}


def vacuum():
    paths = [p for p in local_service.db_paths() if os.path.exists(p)]
    before = sum(os.path.getsize(p) for p in paths)
    admin.backup(local_service.db_paths(), "before-vacuum")
    with admin.audit("vacuum", "all"):
        for path in paths:
            with closing(sqlite3.connect(path, isolation_level=None)) as conn:  # بلا مخطط: كل قاعدة بمخططها
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("VACUUM")
    return {"before": before, "after": sum(os.path.getsize(p) for p in paths)}


def export_csv(params):
    sql, args = manage.where_sql(params)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["الكلية", "القسم", "السنة الدراسية", "المادة", "العام", "الدورة", "تاريخ النتائج", "الرقم الجامعي",
                     "الاسم", "عملي", "نظري", "النهائية", "الملف"])
    with closing(manage._connect()) as conn:
        rows = conn.execute(
            "SELECT fa.name, d.name, sub.study_year, sub.name, f.academic_year, f.semester, f.results_date, "
            "s.university_id, s.name, m.practical, m.theory, m.total, f.original_name "
            "FROM marks m JOIN files f ON f.file_id = m.file_id JOIN students s ON s.student_id = m.student_id "
            "JOIN subjects sub ON sub.subject_id = f.subject_id JOIN departments d ON d.department_id = sub.department_id "
            f"JOIN faculties fa ON fa.faculty_id = d.faculty_id WHERE m.file_id IN (SELECT f.file_id {sql}) "
            "ORDER BY fa.name, d.name, sub.study_year, sub.name, s.university_id LIMIT ?", (*args, MAX_EXPORT_ROWS))
        for r in rows:
            writer.writerow([*r[:5], marks_db.SEMESTER_NAMES[r[5]], *r[6:]])
    return "\ufeff" + out.getvalue()
