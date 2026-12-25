"""Local processing service shared by the FastAPI interface; no Telegram dependency."""
from __future__ import annotations
import os
import sys
from datetime import date
from pathlib import Path
from contextlib import closing
from typing import Any

import adab_processor
import civil_processor
import elec_processor
import admin
import marks_db
import unverified_db
import config
from marks_output import (
    add_conflict_warnings, register_result, generate_csv, generate_report,
    generate_unknown_ids, generate_unmarked,
)

FACULTIES = {"adab", "elec", "civil", "elom"}
SUBS_DATA = adab_processor.load_subs_data()
ARTIFACT_NAMES = ("marks.csv", "report.txt", "unknown_ids.csv", "unmarked.csv")


def supported_extensions(faculty: str) -> set[str]:
    """الصيغ المقبولة لكل كلية (الخادم يتحقق منها ولا يعتمد على فلترة الواجهة)."""
    return {".pdf", ".html", ".htm"} if faculty in ("adab", "elom") else {".pdf"}


def process_file(path: str, faculty: str) -> dict[str, Any]:
    name = Path(path).name
    ext = Path(name).suffix.lower()
    if faculty == "elec":
        if ext != ".pdf":
            raise ValueError("كلية الهندسة الكهربائية تقبل ملفات PDF فقط")
        return elec_processor.process_elec(path)
    if faculty == "civil":
        if ext != ".pdf":
            raise ValueError("كلية الهندسة المدنية تقبل ملفات PDF فقط")
        return civil_processor.process_civil(path)
    if ext in {".html", ".htm"}:
        return adab_processor.process_html_adab(path)
    if ext == ".pdf":
        return adab_processor.process_pdf_adab(path, SUBS_DATA)
    raise ValueError("صيغة غير مدعومة؛ المسموح PDF وHTML وHTM")


def db_paths() -> tuple[str, str]:
    """مسارا القاعدتين (يتبعان config.DATA_DIR أو متغيري البيئة MARKS_DB_PATH / UNVERIFIED_DB_PATH)."""
    return (config.env_path("MARKS_DB_PATH", os.path.join(config.DATA_DIR, "marks.db")),
            config.env_path("UNVERIFIED_DB_PATH", os.path.join(config.DATA_DIR, "unverified.db")))


def defaults_for(day: date) -> dict[str, Any]:
    """العام والدورة الافتراضيان لتاريخ وصول (المصدر الوحيد: marks_db)."""
    return {"academic_year": marks_db.default_academic_year(day), "semester": marks_db.default_semester(day)}


class DryConn:
    """اتصال يحوّل COMMIT إلى ROLLBACK: تشغيل كامل لمنطق الحفظ بلا أي كتابة (للمعاينة)."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, *args):
        return self._conn.execute("ROLLBACK" if sql.strip().upper() == "COMMIT" else sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def save_result(result: dict[str, Any], path: str, faculty: str, *, arrival_date: date,
                default_academic_year: str | None = None, default_semester: int | None = None,
                semester_pref: str | None = None, save_semester_note: bool = True,
                dry: bool = False) -> dict[str, Any]:
    """يحفظ العلامات الموثوقة في marks.db (فقط إن وُجدت علامات) وغير الموثوقين في unverified.db (دائماً).

    المفاتيح: saved, duplicate, dup_main, dup_unv, file_id, unv_id, rows_loaded, rows_skipped,
    unverified, unmarked, notes (تنبيهات الدورة/المادة)، warning، reason، error (True عند فشل حفظ لا تكرار)."""
    if not result.get("ok"):
        return {"saved": False, "reason": "لم تُستخرج نتيجة صالحة للحفظ"}
    db_path, unv_path = db_paths()
    import manage  # يضمن عمود تاريخ الرفع قبل الإدراج
    manage.ensure()
    original = Path(path).name
    out: dict[str, Any] = {"saved": True, "duplicate": False, "file_id": None, "unv_id": None, "dup_main": None,
                           "dup_unv": None, "rows_loaded": 0, "rows_skipped": 0, "unverified": 0, "unmarked": 0,
                           "notes": []}
    common = dict(faculty=faculty, path=path, original_name=original, arrival_date=arrival_date,
                  default_academic_year=default_academic_year, default_semester=default_semester,
                  semester_pref=semester_pref, save_semester_note=save_semester_note)

    try:  # كل ملف مقروء يُسجَّل في القاعدة الرئيسية ولو بلا علامات
        with closing(marks_db.connect(db_path)) as conn:
            info = marks_db.load_result(DryConn(conn) if dry else conn, result, **common)
        out["info"] = info
        out.update(file_id=info["file_id"], rows_loaded=info["rows_loaded"], rows_skipped=info["rows_skipped"])
        out["notes"] += [n for n in (info.get("semester_note"), info.get("subject_note")) if n]
    except marks_db.DuplicateFile as exc:
        return {**out, "saved": False, "duplicate": True, "dup_main": exc.file_id,
                "reason": f"هذا الملف مسجل مسبقاً في قاعدة العلامات (رقم الملف {exc.file_id})"}
    except marks_db.DBLoadError as exc:
        if result.get("records"):
            return {**out, "saved": False, "error": True, "reason": f"لم تُحفظ العلامات في القاعدة: {exc}"}
    except Exception as exc:                    # noqa: BLE001
        return {**out, "saved": False, "error": True, "reason": f"خطأ أثناء الحفظ: {exc}"}

    try:
        with closing(unverified_db.connect(unv_path)) as conn:
            uinfo = unverified_db.load_result(DryConn(conn) if dry else conn, result, main_file_id=out["file_id"], **common)
        if uinfo:
            out.update(unv_id=uinfo["file_id"], unverified=uinfo.get("unknown", 0), unmarked=uinfo.get("unmarked", 0))
            if out["file_id"] is None and uinfo.get("semester_note"):
                out["notes"].append(uinfo["semester_note"])
    except marks_db.DuplicateFile as exc:           # unverified_db.DuplicateFile هو الصنف نفسه
        out["dup_unv"] = exc.file_id
        out["warning"] = f"الطلاب غير الموثوقين لهذا الملف محفوظون سابقاً (رقم الملف غ#{exc.file_id})"
    except Exception as exc:                        # noqa: BLE001
        out["warning"] = f"العلامات حُفظت، لكن تعذر حفظ غير الموثوقين: {exc}"
    return out


# ── قاعدة البيانات: عرض وتصدير وحذف (تبويب القاعدة) ──

def list_db_files() -> list[dict[str, Any]]:
    db_path, _ = db_paths()
    if not os.path.exists(db_path):
        return []
    with closing(marks_db.connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT f.file_id, f.original_name, sub.name AS subject, sub.study_year, f.academic_year, f.semester, "
            "f.rows_loaded, f.rows_skipped, f.semester_note, d.name AS department, fa.name AS faculty, "
            "(SELECT count(*) FROM marks m WHERE m.file_id = f.file_id) AS marks "
            "FROM files f JOIN subjects sub USING (subject_id) "
            "JOIN departments d ON d.department_id = sub.department_id "
            "JOIN faculties fa ON fa.faculty_id = d.faculty_id ORDER BY f.file_id DESC").fetchall()
    out = []
    for r in rows:
        item = {k: r[k] for k in r.keys()}
        item["semester_name"] = marks_db.SEMESTER_NAMES.get(item["semester"], "")
        out.append(item)
    return out


def export_db_file(file_id: int):
    db_path, _ = db_paths()
    with closing(marks_db.connect(db_path)) as conn:
        if marks_db.file_info(conn, file_id) is None:
            return None
        return marks_db.export_marks_csv(conn, [file_id])


def _delete_db_file(file_id: int) -> dict[str, Any] | None:
    """يحذف الملف وعلاماته وصفوفه غير الموثوقة المرتبطة. None إن لم يوجد."""
    db_path, unv_path = db_paths()
    with closing(marks_db.connect(db_path)) as conn:
        n = marks_db.delete_file(conn, file_id)
    if n is None:
        return None
    unv = 0
    if os.path.exists(unv_path):
        with closing(unverified_db.connect(unv_path)) as conn:
            unv = unverified_db.delete_for_main_file(conn, file_id)
    return {"marks": n, "unverified": unv}


def delete_for_reprocess(main_id: int | None, unv_id: int | None) -> None:
    """يحذف النسخة القديمة من القاعدتين قبل إعادة المعالجة (الرئيسية وما يرتبط بها، ثم غير الموثوقين المنفصل)."""
    db_path, unv_path = db_paths()
    if main_id is not None:
        with closing(marks_db.connect(db_path)) as conn:
            marks_db.delete_file(conn, main_id)
    if os.path.exists(unv_path):
        with closing(unverified_db.connect(unv_path)) as conn:
            if main_id is not None:
                unverified_db.delete_for_main_file(conn, main_id)
            if unv_id is not None:
                unverified_db.delete_file(conn, unv_id)


def build_artifacts(out_dir: str, marks_index: dict, failed: list, unknown: list, unmarked: list):
    os.makedirs(out_dir, exist_ok=True)
    for stale in ARTIFACT_NAMES:                    # إعادة التوليد بعد إعادة معالجة: لا يبقى ملف قديم لم يعد له وجود
        try:
            os.remove(os.path.join(out_dir, stale))
        except FileNotFoundError:
            pass
    failed = add_conflict_warnings(list(failed), list(marks_index.values()))     # تضارب العلامات بين ملفين في الجلسة
    artifacts = []
    for maker, filename in (
        (lambda: generate_csv(list(marks_index.values())), "marks.csv"),
        (lambda: generate_report(failed), "report.txt"),
        (lambda: generate_unknown_ids(unknown), "unknown_ids.csv"),
        (lambda: generate_unmarked(unmarked), "unmarked.csv"),
    ):
        buf = maker()
        if buf is not None:
            target = os.path.join(out_dir, filename)
            with open(target, "wb") as f:
                f.write(buf.getvalue())
            artifacts.append(filename)
    return artifacts


# ── ملاحظات الدورة المحفوظة مع الملفات (تبويب القاعدة) ──

def _clear_semester_notes(file_ids: list[int]) -> dict[str, int]:
    """يمسح semester_note لملفات القاعدة الرئيسية المعطاة ولملفات غير الموثوقين المرتبطة بها. لا يحذف شيئاً آخر."""
    ids = sorted({int(i) for i in file_ids})
    if not ids:
        return {"main": 0, "unverified": 0}
    marks_n = unv_n = 0
    db_path, unv_path = db_paths()
    chunks = [ids[i:i + 500] for i in range(0, len(ids), 500)]            # حدّ متغيرات SQLite: دفعات من 500
    if os.path.exists(db_path):
        with closing(marks_db.connect(db_path)) as conn, conn:
            for part in chunks:
                marks_n += conn.execute("UPDATE files SET semester_note = NULL WHERE semester_note IS NOT NULL "
                                        f"AND file_id IN ({','.join('?' * len(part))})", part).rowcount
    if os.path.exists(unv_path):
        with closing(unverified_db.connect(unv_path)) as conn, conn:
            for part in chunks:
                unv_n += conn.execute("UPDATE files SET semester_note = NULL WHERE semester_note IS NOT NULL "
                                      f"AND main_file_id IN ({','.join('?' * len(part))})", part).rowcount
    return {"main": marks_n, "unverified": unv_n}


def files_with_note(note: str) -> list[int]:
    return [f["file_id"] for f in list_db_files() if f.get("semester_note") == note]


def files_with_notes(notes: set[str] | None) -> list[int]:
    """معرّفات كل ملفات القاعدة (بلا حد صفحة) التي ملاحظتها ضمن notes، أو أي ملاحظة إن كانت None."""
    return [f["file_id"] for f in list_db_files()
            if f.get("semester_note") and (notes is None or f["semester_note"] in notes)]


# ── فتح ملف/مجلد على حاسوب المستخدم (الخادم محلي) ──

def open_path(path: str, folder: bool = False) -> None:
    """يفتح الملف (أو مجلده) بالتطبيق الافتراضي للنظام. يرفع OSError عند التعذر. بلا shell."""
    import subprocess
    target = os.path.dirname(path) if folder else path
    if not os.path.exists(target):
        raise OSError("الملف غير موجود على القرص")
    if sys.platform.startswith("win"):
        os.startfile(target)                                      # noqa: S606
        return
    cmd = ["open", target] if sys.platform == "darwin" else ["xdg-open", target]
    try:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except FileNotFoundError as exc:
        raise OSError(f"لا يوجد أمر فتح في هذا النظام ({cmd[0]})") from exc


def delete_db_file(file_id: int):
    before = next((f for f in list_db_files() if f["file_id"] == file_id), None)
    if before is None:
        return None
    admin.backup(db_paths(), "before-delete")
    with admin.audit("delete_file", file_id, before):
        return _delete_db_file(file_id)


def clear_semester_notes(file_ids: list[int]):
    ids = {int(i) for i in file_ids}
    before = {f["file_id"]: f["semester_note"] for f in list_db_files() if f["file_id"] in ids and f["semester_note"]}
    if before:
        admin.backup(db_paths(), "before-clear-notes")
    with admin.audit("clear_notes", sorted(ids), before):
        return _clear_semester_notes(file_ids)
