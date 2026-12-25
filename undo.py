"""التراجع عن عملية واحدة من سجل العمليات (للعمليات الصغيرة القابلة للعكس فقط)."""
import json
from contextlib import closing

import admin
import local_service
import manage
import marks_db
import subject_admin
import unverified_db

UNDOABLE = {"edit_mark", "clear_notes", "set_name", "rename_subject", "rename_department"}


def undo(audit_id):
    with closing(admin._audit_db()) as conn:
        row = conn.execute("SELECT * FROM audit_log WHERE id = ?", (audit_id,)).fetchone()
    if not row or row["action"] not in UNDOABLE or row["state"] != "done":
        raise marks_db.DBLoadError("هذه العملية لا يمكن التراجع عنها")
    action, target = row["action"], row["target"]
    before, after = json.loads(row["before"]), json.loads(row["after"])
    with admin.audit("undo_" + action, target, after, before):
        with closing(manage._connect()) as conn:
            if action == "edit_mark":
                now = conn.execute("SELECT theory, practical, total FROM marks WHERE mark_id = ?", (int(target),)).fetchone()
                if not now or any(now[k] != after[k] for k in ("theory", "practical", "total")):
                    raise marks_db.DBLoadError("تغيّرت العلامة بعد ذلك التعديل؛ لا يمكن التراجع تلقائياً")
                with manage.tx(conn):
                    conn.execute("UPDATE marks SET theory = ?, practical = ?, total = ? WHERE mark_id = ?",
                                 (before["theory"], before["practical"], before["total"], int(target)))
            elif action == "set_name":
                now = conn.execute("SELECT name FROM students WHERE student_id = ?", (int(target),)).fetchone()
                if not now or now["name"] != after:
                    raise marks_db.DBLoadError("تغيّر الاسم بعد ذلك التعديل")
                with manage.tx(conn):
                    conn.execute("UPDATE students SET name = ? WHERE student_id = ?", (before, int(target)))
            elif action == "clear_notes":
                restored = 0
                with manage.tx(conn):
                    for file_id, note in before.items():
                        restored += conn.execute("UPDATE files SET semester_note = ? WHERE file_id = ? AND semester_note IS NULL",
                                                 (note, int(file_id))).rowcount
                with closing(unverified_db.connect(local_service.db_paths()[1])) as unv:
                    for file_id, note in before.items():
                        unv.execute("UPDATE files SET semester_note = ? WHERE main_file_id = ? AND semester_note IS NULL",
                                    (note, int(file_id)))
                if not restored:
                    raise marks_db.DBLoadError("لا ملاحظات قابلة للاستعادة (تغيّرت الملفات بعد ذلك)")
        if action == "rename_subject":
            subject_admin.rename(int(target), before)
        elif action == "rename_department":
            subject_admin.rename_department(int(target), before)
    admin.set_state(audit_id, "undone")
