"""واجهة FastAPI المحلية. المنطق كله في backend/jobs.py و local_service.py؛ هذا الملف توجيه HTTP فقط."""
from __future__ import annotations

import os
from urllib.parse import urlsplit
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import admin
import maintenance
import undo
import manage
import marks_db
import students
import unverified_admin
import subject_admin
import local_service                                    # noqa: E402
from backend.jobs import JobError, JobManager           # noqa: E402

MANAGER = JobManager()                                  # مجلد البيانات = config.DATA_DIR (BOT_DATA_DIR)

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("LOCAL_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]

app = FastAPI(title="Extract Marks Local", docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
                   allow_credentials=False, allow_methods=["GET", "POST", "DELETE"], allow_headers=["*"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)   # ضد DNS rebinding


@app.middleware("http")
async def _check_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlsplit(origin).hostname not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "طلب من مصدر غير مسموح"}, status_code=403)
    return await call_next(request)


@app.get("/api/admin")
def admin_state():
    sizes = admin.backup_sizes()
    return {"backups": list(sizes)[:30], "sizes": sizes, "total_size": sum(sizes.values()), "count": len(sizes),
            "audit": admin.audit_rows()}


@app.post("/api/admin/undo/{audit_id}")
def admin_undo(audit_id: int):
    undo.undo(audit_id)
    return {"ok": True}


class PruneBody(BaseModel):
    keep: int = 20


@app.post("/api/admin/prune")
def admin_prune(body: PruneBody):
    return {"deleted": admin.prune(body.keep)}


@app.get("/api/db/ids")
def db_ids(request: Request):
    return manage.ids(dict(request.query_params))


@app.post("/api/admin/backup")
def admin_backup():
    return {"name": admin.backup(local_service.db_paths())}


@app.post("/api/admin/restore/{name}")
def admin_restore(name: str):
    if MANAGER.busy():
        raise JobError(409, "انتظر انتهاء المعالجة قبل الاستعادة")
    try:
        admin.restore(local_service.db_paths(), name)
    except ValueError as exc:
        raise JobError(404, str(exc))
    return {"restored": name}


@app.exception_handler(JobError)
async def _job_error(_: Request, exc: JobError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


class ReprocessBody(BaseModel):
    replace: bool = False


class BulkBody(BaseModel):
    file_ids: list[int]
    changes: dict[str, str] = {}


@app.get("/api/db/search")
def db_search(request: Request, page: int = 1, sort: str = "new", size: int = 50):
    return manage.search(dict(request.query_params), page, min(max(size, 10), 500), sort)


@app.post("/api/db/bulk/edit")
def bulk_edit(body: BulkBody):
    return manage.edit(body.file_ids, body.changes)


class FilterBody(BaseModel):
    filters: dict[str, str] = {}


@app.get("/api/db/note-groups")
def db_note_groups(request: Request):
    return manage.note_groups(dict(request.query_params))


@app.post("/api/db/bulk/delete-by-filter")
def bulk_delete_by_filter(body: FilterBody):
    return manage.delete_by_filter(body.filters)


@app.post("/api/db/bulk/delete")
def bulk_delete(body: BulkBody):
    return manage.delete(body.file_ids)


class MarkBody(BaseModel):
    theory: str = ""
    practical: str = ""
    total: str = ""
    reason: str


class TextBody(BaseModel):
    value: str


@app.exception_handler(marks_db.DBLoadError)
async def _db_error(_: Request, exc: marks_db.DBLoadError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.get("/api/students")
def student_search(q: str = ""):
    return {"students": students.search(q)}


@app.get("/api/students/{student_id}")
def student_detail(student_id: int):
    return students.detail(student_id)


@app.post("/api/marks/{mark_id}")
def mark_edit(mark_id: int, body: MarkBody):
    students.edit_mark(mark_id, body.theory, body.practical, body.total, body.reason)
    return {"ok": True}


@app.post("/api/students/{student_id}/name")
def student_name(student_id: int, body: TextBody):
    students.set_name(student_id, body.value)
    return {"ok": True}


@app.post("/api/students/{student_id}/merge")
def student_merge(student_id: int, body: TextBody):
    if not body.value.strip().isdigit():
        raise JobError(400, "أدخل الرقم الجامعي المكرر")
    students.merge(student_id, body.value.strip())
    return {"ok": True}


@app.delete("/api/names/{name_id}")
def name_delete(name_id: int):
    students.delete_name(name_id)
    return {"ok": True}


class SubjectBody(BaseModel):
    faculty: str = ""
    department_code: str = ""
    department_name: str = ""
    study_year: int = 1
    term: int | None = None
    name: str = ""
    target_id: int = 0


@app.get("/api/subjects")
def subjects_list(department_id: int = 0, year: int = 0, q: str = ""):
    return subject_admin.listing(department_id, year, q)


@app.get("/api/subjects/duplicates")
def subjects_duplicates():
    return {"pairs": subject_admin.duplicates()}


@app.get("/api/subjects/export")
def subjects_export():
    return Response(subject_admin.export_csv(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=subjects.csv"})


@app.post("/api/subjects/import")
async def subjects_import(file: UploadFile):
    return subject_admin.import_csv((await file.read()).decode("utf-8-sig"))


@app.post("/api/subjects")
def subjects_add(body: SubjectBody):
    subject_id, created = subject_admin.add(body.faculty.strip(), body.department_code.strip(), body.study_year,
                                            body.name.strip(), body.term, body.department_name.strip() or None)
    return {"subject_id": subject_id, "created": created}


@app.post("/api/subjects/{subject_id}/rename")
def subjects_rename(subject_id: int, body: SubjectBody):
    subject_admin.rename(subject_id, body.name)
    return {"ok": True}


@app.post("/api/subjects/{subject_id}/merge")
def subjects_merge(subject_id: int, body: SubjectBody):
    subject_admin.merge(subject_id, body.target_id)
    return {"ok": True}


@app.post("/api/departments/{department_id}/rename")
def departments_rename(department_id: int, body: SubjectBody):
    subject_admin.rename_department(department_id, body.name)
    return {"ok": True}


class PromoteBody(BaseModel):
    university_id: str = ""
    name: str = ""
    theory: str = ""
    practical: str = ""
    total: str = ""
    note: str = ""


@app.get("/api/unverified/{category}")
def unverified_list(category: str, status: str = "pending", file_id: int = 0, q: str = "", page: int = 1):
    return unverified_admin.listing(category, status, file_id, q, page)


@app.post("/api/unverified/{category}/{row_id}/promote")
def unverified_promote(category: str, row_id: int, body: PromoteBody):
    unverified_admin.promote(category, row_id, body.university_id, body.name, body.theory, body.practical, body.total)
    return {"ok": True}


@app.post("/api/unverified/{category}/{row_id}/reject")
def unverified_reject(category: str, row_id: int, body: PromoteBody):
    unverified_admin.reject(category, row_id, body.note)
    return {"ok": True}


@app.get("/api/maintenance/stats")
def maintenance_stats():
    return maintenance.stats()


@app.get("/api/maintenance/integrity")
def maintenance_integrity():
    return maintenance.integrity()


@app.post("/api/maintenance/vacuum")
def maintenance_vacuum():
    if MANAGER.busy():
        raise JobError(409, "انتظر انتهاء المعالجة")
    return maintenance.vacuum()


@app.get("/api/db/export")
def db_export(request: Request):
    return Response(maintenance.export_csv(dict(request.query_params)), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=marks_export.csv"})


class OpenBody(BaseModel):
    what: str = "file"                                   # file | folder | both


class ClearNotesBody(BaseModel):
    file_ids: list[int] = []
    note: str | None = None                               # أو: كل الملفات التي لها هذه الملاحظة بالضبط
    notes: list[str] = []                                 # أو: عدة ملاحظات (كل ملفاتها)
    all: bool = False                                     # أو: كل ملفات القاعدة التي لها أي ملاحظة


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/defaults")
def defaults(date_: Annotated[str, Query(alias="date")] = ""):
    try:
        day = date.fromisoformat(date_)
    except ValueError:
        raise HTTPException(400, "تاريخ غير صالح؛ الصيغة YYYY-MM-DD")
    return local_service.defaults_for(day)


# ───────────── المهام ─────────────
@app.post("/api/jobs")
def create_job(faculty: Annotated[str, Form()], arrival_date: Annotated[str, Form()],
               default_academic_year: Annotated[str, Form()], default_semester: Annotated[int, Form()],
               semester_pref: Annotated[str, Form()] = "auto", save_semester_note: Annotated[bool, Form()] = True, preview: Annotated[bool, Form()] = False):
    try:
        day = date.fromisoformat(arrival_date)
    except (TypeError, ValueError):
        raise HTTPException(400, "تاريخ الوصول غير صالح")
    job = MANAGER.create_job(faculty, day, default_academic_year, default_semester, semester_pref, save_semester_note, preview)
    return {"job_id": job["id"]}


@app.get("/api/jobs/latest")
def latest_job():
    job = MANAGER.latest()
    if job is None:
        raise HTTPException(404, "لا توجد مهام")
    return MANAGER.public(job)


@app.post("/api/jobs/{job_id}/files")
async def upload_file(job_id: str, upload: Annotated[UploadFile, File()], relative_path: Annotated[str, Form()]):
    target, rel = MANAGER.prepare_upload(job_id, relative_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    try:
        with part.open("wb") as out:
            while chunk := await upload.read(1024 * 1024):
                out.write(chunk)
        os.replace(part, target)                        # لا يبقى ملف ناقص إن انقطع الاتصال
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    item = MANAGER.commit_upload(job_id, rel, target)
    return {"id": item["id"], "relative_path": rel}


@app.post("/api/jobs/{job_id}/files/batch")
def upload_batch(job_id: str, uploads: Annotated[list[UploadFile], File()], paths: Annotated[list[str], Form()]):
    """رفع دفعة ملفات في طلب واحد (أسرع بكثير من طلب لكل ملف). فشل ملف لا يُفشل الدفعة: تُرجَع نتيجة كل ملف.
    الدالة عادية (لا async) لتعمل في خيط مستقل فلا تعطّل حلقة الأحداث بكتابة القرص."""
    MANAGER.get(job_id)                                   # 404 مبكراً إن لم توجد المهمة
    if len(uploads) != len(paths):
        raise HTTPException(400, "عدد الملفات لا يطابق عدد المسارات")
    results = []
    for upload, relative_path in zip(uploads, paths):
        try:
            target, rel = MANAGER.prepare_upload(job_id, relative_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(target.name + ".part")
            try:
                with part.open("wb") as out:
                    shutil.copyfileobj(upload.file, out, 1024 * 1024)
                os.replace(part, target)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            item = MANAGER.commit_upload(job_id, rel, target)
            results.append({"path": relative_path, "ok": True, "id": item["id"]})
        except JobError as e:
            results.append({"path": relative_path, "ok": False, "reason": e.message})
        except OSError as e:
            results.append({"path": relative_path, "ok": False, "reason": f"تعذّر حفظ الملف: {e.strerror or e}"})
        finally:
            upload.file.close()
    return {"results": results}


@app.post("/api/jobs/{job_id}/start")
def start_job(job_id: str):
    return {"started": True, "files": len(MANAGER.start(job_id)["items"])}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return MANAGER.public(MANAGER.get(job_id))


@app.get("/api/jobs/{job_id}/items/{item_id}")
def get_item(job_id: str, item_id: int):
    return MANAGER.item_detail(job_id, item_id)


class ConfirmBody(BaseModel):
    exclude: list[int] = []


@app.post("/api/jobs/{job_id}/confirm")
def confirm_job(job_id: str, body: ConfirmBody):
    return {"status": MANAGER.confirm(job_id, body.exclude)["status"]}


@app.post("/api/jobs/{job_id}/retry-failed")
def retry_failed(job_id: str):
    return {"retried": MANAGER.retry_failed(job_id)}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    MANAGER.cancel(job_id)
    return {"requested": True}


@app.post("/api/jobs/{job_id}/files/{item_id}/reprocess")
def reprocess_item(job_id: str, item_id: int, body: ReprocessBody):
    if not body.replace:
        raise HTTPException(400, 'يلزم {"replace": true} لتأكيد حذف النسخة القديمة')
    MANAGER.reprocess(job_id, item_id)
    return {"queued": True}


@app.post("/api/jobs/{job_id}/files/{item_id}/open")
def open_item(job_id: str, item_id: int, body: OpenBody):
    return MANAGER.open_item(job_id, item_id, body.what)


@app.get("/api/jobs/{job_id}/files/{filename}")
def download_artifact(job_id: str, filename: str):
    MANAGER.get(job_id)                                 # يتحقق من الصيغة ووجود المهمة
    if filename not in local_service.ARTIFACT_NAMES:
        raise HTTPException(404, "الملف غير موجود")
    path = MANAGER.outputs / job_id / filename
    if not path.is_file():
        raise HTTPException(404, "الملف غير موجود")
    return FileResponse(path, filename=filename)


# ───────────── تبويب القاعدة ─────────────
@app.post("/api/db/notes/clear")
def clear_notes(body: ClearNotesBody):
    ids = list(body.file_ids)
    if body.note is not None:
        ids += local_service.files_with_note(body.note)
    if body.notes:
        ids += local_service.files_with_notes(set(body.notes))
    if body.all:
        ids += local_service.files_with_notes(None)
    if not ids:
        raise HTTPException(400, "لم تُحدَّد ملفات أو ملاحظة")
    return local_service.clear_semester_notes(ids)


@app.get("/api/db/files")
def db_files():
    return {"files": local_service.list_db_files()}


@app.get("/api/db/files/{file_id}/export")
def db_export(file_id: int):
    buf = local_service.export_db_file(file_id)
    if buf is None:
        raise HTTPException(404, "الملف غير موجود في القاعدة")
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="file_{file_id}.csv"'})


@app.delete("/api/db/files/{file_id}")
def db_delete(file_id: int):
    out = local_service.delete_db_file(file_id)
    if out is None:
        raise HTTPException(404, "الملف غير موجود في القاعدة")
    return {"deleted": True, **out}


DIST = ROOT / "frontend" / "dist"
if DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(DIST), html=True), name="frontend")
