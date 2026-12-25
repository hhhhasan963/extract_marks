"""محرك مهام التطبيق المحلي (مستقل عن FastAPI ليُختبر وحده).

  • طابور عام واحد وعامل واحد: لا يعمل أكثر من ملف في اللحظة نفسها عبر كل المهام (HTML قبل PDF كالبوت).
  • سجل كل مهمة JSON في <DATA_DIR>/local_jobs/<id>.json يُحدَّث عند كل تغيير حالة، ويُستأنف عند الإقلاع.
  • حالات العنصر: queued · processing · done · warn · duplicate · issue · failed · cancelled.
  • حالات المهمة: created (قيد الرفع) · queued · processing · finished · cancelled.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import re
import threading
import time
import uuid
from datetime import date
from pathlib import Path, PurePosixPath

import config
import local_service
from marks_output import register_result
from result_schema import make_issue
from unverified_db import collect_rows

JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")
ITEM_PENDING = {"queued", "processing"}
ITEM_STATUSES = ("queued", "processing", "ready", "done", "warn", "duplicate", "issue", "failed", "cancelled")
DETAIL_CAP = 40


class JobError(Exception):
    """خطأ منطقي يُحوَّل في الواجهة إلى استجابة HTTP: (status, message)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def safe_relative(raw: str) -> str:
    p = PurePosixPath(str(raw).replace("\\", "/"))
    if not p.parts or p.is_absolute() or any(part in ("..", "", ".") for part in p.parts) or ":" in p.parts[0]:
        raise JobError(400, "مسار ملف غير صالح")
    return str(p)


def job_priority(name: str) -> int:
    return 0 if (name or "").lower().endswith((".html", ".htm")) else 1


class JobManager:
    def __init__(self, data_dir: str | os.PathLike | None = None):
        self.data = Path(data_dir or config.DATA_DIR)
        self.jobs_dir = self.data / "local_jobs"
        self.uploads = self.data / "local_uploads"
        self.outputs = self.data / "local_outputs"
        for d in (self.jobs_dir, self.uploads, self.outputs):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.queue: queue.PriorityQueue = queue.PriorityQueue()
        self.seq = itertools.count()
        self.worker: threading.Thread | None = None
        self.idle = threading.Event()
        self.idle.set()
        self.busy = 0                                  # عناصر في الطابور أو قيد المعالجة (لانتظار الاختبارات)
        self._preview = {}                             # (job, item) ← نتيجة القارئ بانتظار تأكيد الحفظ
        self._load_jobs()

    # ───────────── إنشاء المهمة ورفع الملفات ─────────────
    def create_job(self, faculty: str, arrival_date: date, academic_year: str, semester: int,
                   semester_pref: str = "auto", save_semester_note: bool = True, preview: bool = False) -> dict:
        if faculty not in local_service.FACULTIES:
            raise JobError(400, "الكلية غير معروفة")
        if not re.fullmatch(r"\d{4}-\d{4}", academic_year or ""):
            raise JobError(400, "العام الدراسي يجب أن يكون بصيغة 2025-2026")
        if semester not in {1, 2, 3}:
            raise JobError(400, "الدورة الافتراضية غير صالحة")
        if semester_pref not in ("auto", "arrival", "file"):
            raise JobError(400, "تفضيل الفصل غير صالح")
        job = {"id": uuid.uuid4().hex[:12], "faculty": faculty, "status": "created", "created": time.time(),
               "arrival_date": arrival_date.isoformat(), "default_academic_year": academic_year,
               "default_semester": semester, "semester_pref": semester_pref,
               "save_semester_note": bool(save_semester_note), "preview": bool(preview), "items": [], "artifacts": [], "summary": None,
               "cancel_requested": False, "resumed": False, "current": ""}
        with self.lock:
            self.jobs[job["id"]] = job
            (self.uploads / job["id"]).mkdir(parents=True, exist_ok=True)
            self._persist(job)
        return job

    def get(self, job_id: str) -> dict:
        job = self.jobs.get(job_id) if JOB_ID_RE.match(job_id or "") else None
        if job is None:
            raise JobError(404, "المهمة غير موجودة")
        return job

    def prepare_upload(self, job_id: str, relative_path: str) -> tuple[Path, str]:
        """يتحقق من المسار والصيغة وحالة المهمة؛ يرجع (مسار الملف النهائي، المسار النسبي المعتمد)."""
        with self.lock:
            job = self.get(job_id)
            if job["status"] != "created":
                raise JobError(409, "بدأت المهمة؛ لا يمكن إضافة ملفات إليها")
            rel = safe_relative(relative_path)
            if Path(rel).suffix.lower() not in local_service.supported_extensions(job["faculty"]):
                raise JobError(400, "صيغة غير مدعومة لهذه الكلية")
            base = (self.uploads / job_id).resolve()
            target = (base / rel).resolve()
            if not target.is_relative_to(base):
                raise JobError(400, "مسار ملف غير صالح")
            return target, rel

    def commit_upload(self, job_id: str, rel: str, target: Path) -> dict:
        """يسجّل العنصر بعد اكتمال كتابة الملف (إعادة رفع المسار نفسه تستبدل العنصر)."""
        with self.lock:
            job = self.get(job_id)
            idx = job.get("_idx")
            if idx is None or len(idx) != len(job["items"]):
                idx = job["_idx"] = {i["relative_path"]: i for i in job["items"]}
            it = idx.get(rel)
            if it is not None:
                it.update(stored_path=str(target), status="queued", message="")
            else:
                it = self._new_item(len(job["items"]) + 1, rel, str(target))
                job["items"].append(it)
                idx[rel] = it
            self._persist(job, force=False)
            return it

    @staticmethod
    def _new_item(item_id: int, rel: str, stored: str) -> dict:
        return {"id": item_id, "relative_path": rel, "stored_path": stored, "name": Path(rel).name,
                "status": "queued", "message": "", "loaded": 0, "skipped": 0, "unknown_count": 0,
                "unmarked_count": 0, "issues": [], "notes": [], "main_id": None, "unv_id": None}

    # ───────────── البدء والإيقاف وإعادة المعالجة ─────────────
    def start(self, job_id: str) -> dict:
        with self.lock:
            job = self.get(job_id)
            if job["status"] != "created":
                raise JobError(409, "المهمة بدأت مسبقاً")
            if not job["items"]:
                raise JobError(400, "لا توجد ملفات مرفوعة")
            job["status"] = "queued"
            for it in job["items"]:
                self._enqueue(job, it)
            self._persist(job)
        return job

    def cancel(self, job_id: str) -> dict:
        with self.lock:
            job = self.get(job_id)
            if job["status"] in ("finished", "cancelled"):
                return job
            job["cancel_requested"] = True
            if job["status"] == "created":              # لم تبدأ بعد: تُنهى فوراً بما رُفع
                job["status"] = "queued"
            for it in job["items"]:
                if it["status"] in ("queued", "ready"):
                    it["status"], it["message"] = "cancelled", "أُوقف قبل المعالجة"
            self._persist(job)
            self._finalize_if_done(job)
        return job

    def confirm(self, job_id: str, exclude: list[int]) -> dict:
        """يؤكد حفظ ما عُرض في المعاينة (عدا المستبعد)؛ يعاد استعمال نتيجة القارئ المحفوظة دون إعادة القراءة."""
        with self.lock:
            job = self.get(job_id)
            if job["status"] != "awaiting":
                raise JobError(409, "لا توجد معاينة بانتظار التأكيد")
            skip, job["status"] = set(exclude), "queued"
            for it in job["items"]:
                if it["status"] != "ready":
                    continue
                if it["id"] in skip:
                    it["status"], it["message"] = "cancelled", "استُبعد عند المعاينة"
                elif not os.path.exists(it["stored_path"]):
                    it["status"], it["message"] = "failed", "الملف المرفوع لم يعد موجوداً على القرص"
                else:
                    it["status"], it["commit"] = "queued", True
                    self._enqueue(job, it)
            self._persist(job)
            self._finalize_if_done(job)
        return job

    def retry_failed(self, job_id: str) -> int:
        """يعيد إلى الطابور الملفات الفاشلة (أعطال قراءة/حفظ)؛ المكرر له زر إعادة معالجة خاص."""
        with self.lock:
            job = self.get(job_id)
            if job["cancel_requested"]:
                raise JobError(409, "المهمة أُوقفت؛ ابدأ جلسة جديدة")
            if job["status"] not in ("finished", "awaiting"):
                raise JobError(409, "انتظر انتهاء المعالجة")
            count = 0
            for it in job["items"]:
                if it["status"] == "failed" and os.path.exists(it["stored_path"]):
                    it.update(status="queued", message="", loaded=0, skipped=0, unknown_count=0, unmarked_count=0,
                              issues=[], main_id=None, unv_id=None, preview=None)
                    self._enqueue(job, it)
                    count += 1
            if not count:
                raise JobError(409, "لا ملفات فاشلة قابلة للإعادة")
            job["status"] = "queued"
            self._persist(job)
        return count

    def reprocess(self, job_id: str, item_id: int) -> dict:
        """يحذف النسخة القديمة لملف مكرر من القاعدتين ثم يعيده إلى الطابور."""
        with self.lock:
            job = self.get(job_id)
            it = self._item(job, item_id)
            if job["cancel_requested"]:
                raise JobError(409, "المهمة أُوقفت؛ ابدأ جلسة جديدة")
            if it["status"] != "duplicate":
                raise JobError(409, "إعادة المعالجة متاحة للملفات المكررة فقط")
            if not os.path.exists(it["stored_path"]):
                raise JobError(409, "الملف المرفوع لم يعد موجوداً على القرص")
            main_id, unv_id = it.get("main_id"), it.get("unv_id")
        local_service.delete_for_reprocess(main_id, unv_id)         # خارج القفل: عمليات قاعدة بيانات
        with self.lock:
            it.update(status="queued", message="", loaded=0, skipped=0, unknown_count=0, unmarked_count=0,
                      issues=[], main_id=None, unv_id=None)
            job["status"] = "queued" if job["status"] in ("finished", "cancelled") else job["status"]
            self._enqueue(job, it)
            self._persist(job)
        return job

    # ───────────── الطابور والعامل ─────────────
    def _enqueue(self, job: dict, item: dict):
        self.busy += 1
        self.idle.clear()
        self.queue.put((job_priority(item["name"]), next(self.seq), job["id"], item["id"]))
        self._ensure_worker()

    def _ensure_worker(self):
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self._loop, name="marks-worker", daemon=True)
            self.worker.start()

    def _loop(self):
        while True:
            _, _, job_id, item_id = self.queue.get()
            try:
                self._run_item(job_id, item_id)
            except Exception:                           # noqa: BLE001 — العامل لا يموت أبداً
                pass
            finally:
                with self.lock:
                    self.busy -= 1
                    if self.busy <= 0:
                        self.idle.set()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        return self.idle.wait(timeout)

    def _run_item(self, job_id: str, item_id: int):
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return
            it = self._item(job, item_id)
            if it["status"] != "queued":                # أُوقف أو أُعيد ترتيبه
                self._finalize_if_done(job)
                return
            it["status"] = "processing"
            job["status"] = "processing"
            job["current"] = it["relative_path"]
            self._persist(job, force=False)
            faculty, arrival = job["faculty"], date.fromisoformat(job["arrival_date"])
            year, sem, stored = job["default_academic_year"], job["default_semester"], it["stored_path"]
            opts = {"semester_pref": job.get("semester_pref", "auto"),
                    "save_semester_note": job.get("save_semester_note", True)}
            acc = job.setdefault("_acc", {"marks": {}, "failed": [], "unknown": [], "unmarked": []})
            dry = bool(job.get("preview")) and not it.get("commit")
            cached = None if dry else self._preview.pop((job_id, item_id), None)

        outcome = self._process(stored, faculty, arrival, year, sem, acc, opts, dry=dry, cached=cached, key=(job_id, item_id))

        with self.lock:
            it.update(outcome)
            job["current"] = ""
            self._persist(job, force=False)
            self._finalize_if_done(job)

    def _process(self, stored: str, faculty: str, arrival: date, year: str, sem: int, acc: dict, opts: dict | None = None,
                 dry: bool = False, cached: dict | None = None, key: tuple | None = None) -> dict:
        """يعالج ملفاً واحداً ويرجع تحديثات العنصر. استثناء القارئ ← failed؛ مشكلة بيانات ← issue."""
        def issue(result, reason, details=None):
            return make_issue(stored, reason, (result or {}).get("subject", ""), dept=(result or {}).get("dept_csv", ""),
                              year=(result or {}).get("year", ""), details=details)

        try:
            result = cached if cached is not None else local_service.process_file(stored, faculty)
        except Exception as exc:                        # noqa: BLE001
            acc["failed"].append(issue(None, f"تعذّرت معالجة الملف: {exc}"))
            return {"status": "failed", "message": str(exc), "issues": [{"reason": str(exc), "details": []}]}

        unknown_rows, unmarked_rows = collect_rows(result)
        saved = local_service.save_result(result, stored, faculty, arrival_date=arrival,
                                          default_academic_year=year, default_semester=sem, dry=dry, **(opts or {}))
        issues = [{"reason": x.get("reason", ""), "details": list(x.get("details") or [])[:DETAIL_CAP]}
                  for x in result.get("issues", [])]
        base = {"main_id": saved.get("file_id") or saved.get("dup_main"), "unv_id": saved.get("unv_id") or saved.get("dup_unv"),
                "loaded": saved.get("rows_loaded", 0), "skipped": saved.get("rows_skipped", 0)}

        if saved.get("duplicate"):                      # لا تدخل علاماته أي تقرير؛ يُذكر في التقرير فقط
            reason = saved["reason"]
            acc["failed"].append(issue(result, f"{reason}؛ لإعادة تحميله احذفه من تبويب القاعدة أو استعمل «حذف القديم وإعادة المعالجة»"))
            return {**base, "status": "duplicate", "message": reason, "unknown_count": 0, "unmarked_count": 0,
                    "issues": issues}

        if dry and result.get("ok") and not saved.get("error"):   # معاينة: لا شيء كُتب، والنتيجة تُحفظ بانتظار التأكيد
            self._preview[key] = result
            info, meta = saved.get("info") or {}, result.get("file_meta") or {}
            notes = list(saved.get("notes") or []) + ([saved["warning"]] if saved.get("warning") else [])
            pv = {"subject": meta.get("subject"), "department": result.get("dept_label") or meta.get("dept_csv"),
                  "academic_year": info.get("academic_year"), "semester": info.get("semester"),
                  "rows": saved.get("rows_loaded", 0)}
            sem_name = local_service.marks_db.SEMESTER_NAMES.get(pv["semester"], "—")
            return {**base, "unknown_count": len(unknown_rows), "unmarked_count": len(unmarked_rows), "status": "ready",
                    "message": f"جاهز للحفظ: {pv['subject']} · {pv['academic_year'] or '—'} · {sem_name} · {pv['rows']} علامة",
                    "issues": issues + [{"reason": f"تنبيه: {n}", "details": []} for n in notes], "notes": notes, "preview": pv}

        register_result(result, acc["marks"], acc["failed"], acc["unknown"], acc["unmarked"])
        counts = {"unknown_count": len(unknown_rows), "unmarked_count": len(unmarked_rows)}

        if saved.get("error"):
            acc["failed"].append(issue(result, saved["reason"]))
            return {**base, **counts, "status": "failed", "message": saved["reason"],
                    "issues": issues + [{"reason": saved["reason"], "details": []}]}

        notes = list(saved.get("notes") or [])
        if saved.get("warning"):
            notes.append(saved["warning"])
        for n in notes:
            acc["failed"].append(issue(result, f"تنبيه: {n}"))
        issues += [{"reason": f"تنبيه: {n}", "details": []} for n in notes]
        base["notes"] = notes

        if not result.get("ok"):                        # قارئ لم يستخرج نتيجة صالحة: السبب الحقيقي أولاً
            first = next((i["reason"] for i in issues if i["reason"]), "لم يتمكن المحرك من استخراج نتيجة صالحة")
            return {**base, **counts, "status": "issue", "message": first, "issues": issues}

        if not result.get("records"):
            if counts["unknown_count"] or counts["unmarked_count"]:
                msg = (f"لا علامات موثوقة؛ بلا رقم موثوق {counts['unknown_count']}، بلا علامة {counts['unmarked_count']}")
                return {**base, **counts, "status": "warn", "message": msg, "issues": issues}
            first = next((i["reason"] for i in issues if i["reason"]), "لا علامات في الملف")
            return {**base, **counts, "status": "issue", "message": first, "issues": issues}

        msg = f"حُفظت {base['loaded']} علامة"
        if saved.get("warning"):
            msg += f" — {saved['warning']}"
        clean = not (notes or issues or counts["unknown_count"] or counts["unmarked_count"])
        return {**base, **counts, "status": "done" if clean else "warn", "message": msg, "issues": issues}

    # ───────────── الإنهاء والملخص والتقارير ─────────────
    def _finalize_if_done(self, job: dict):
        if job["status"] in ("created", "finished", "cancelled") or any(i["status"] in ITEM_PENDING for i in job["items"]):
            return
        if any(i["status"] == "ready" for i in job["items"]):     # كل شيء عُولج وينتظر تأكيد الحفظ
            job["status"], job["current"] = "awaiting", ""
            self._persist(job)
            return
        acc = job.setdefault("_acc", {"marks": {}, "failed": [], "unknown": [], "unmarked": []})
        failed = list(acc["failed"])
        if job.get("resumed"):
            failed.insert(0, make_issue(job["id"], "استُؤنفت المهمة بعد إعادة تشغيل الخادم؛ تشمل هذه التقارير ملفات ما بعد "
                                                    "الاستئناف فقط (القاعدة تحوي كل ما حُفظ سابقاً)"))
        job["artifacts"] = local_service.build_artifacts(str(self.outputs / job["id"]), acc["marks"], failed,
                                                         acc["unknown"], acc["unmarked"])
        job["summary"] = self._summary(job)
        job["status"] = "cancelled" if job["cancel_requested"] else "finished"
        job["current"] = ""
        self._persist(job)

    @staticmethod
    def _summary(job: dict) -> dict:
        items = job["items"]
        by = {s: sum(1 for i in items if i["status"] == s) for s in ITEM_STATUSES}
        return {"files": len(items), "completed": sum(by[s] for s in ITEM_STATUSES if s not in ITEM_PENDING), "by_status": by,
                "loaded": sum(i["loaded"] for i in items), "skipped": sum(i["skipped"] for i in items),
                "unknown_ids": sum(i["unknown_count"] for i in items), "unmarked": sum(i["unmarked_count"] for i in items),
                "arrival_date": job["arrival_date"], "academic_year_default": job["default_academic_year"],
                "semester_default": job["default_semester"]}

    # ───────────── العرض والحفظ والاستئناف ─────────────
    @staticmethod
    def _item(job: dict, item_id: int) -> dict:
        items = job["items"]
        if 0 < item_id <= len(items) and items[item_id - 1]["id"] == item_id:     # المعرّفات تسلسلية
            return items[item_id - 1]
        for it in items:
            if it["id"] == item_id:
                return it
        raise JobError(404, "الملف غير موجود في المهمة")

    @staticmethod
    def _reasons(item: dict) -> list[str]:
        """كل أسباب الملف للتجميع: أخطاء وتكرار وتنبيهات وصفوف ناقصة."""
        if item["status"] == "duplicate":  # نص التكرار يختلف من ملف لآخر
            reasons = ["ملف مكرر"]
        else:
            reasons = [x["reason"].removeprefix("تنبيه: ") for x in item["issues"]]
            if item["status"] in ("failed", "issue", "cancelled") and not reasons and item["message"]:
                reasons = [item["message"]]
        if item["unknown_count"]:
            reasons.append("طلاب بلا رقم موثوق")
        if item["unmarked_count"]:
            reasons.append("طلاب بلا علامة")
        return list(dict.fromkeys(reasons))

    def public(self, job: dict) -> dict:
        """عرض خفيف للاستعلام الدوري: بلا مسارات القرص ولا تفاصيل الأسباب (تُجلب عند التوسيع)."""
        with self.lock:
            items = [{"id": i["id"], "relative_path": i["relative_path"], "name": i["name"], "status": i["status"],
                      "message": i["message"], "loaded": i["loaded"], "skipped": i["skipped"],
                      "unknown_count": i["unknown_count"], "unmarked_count": i["unmarked_count"],
                      "notes": i.get("notes", []), "reasons": self._reasons(i), "issues_count": len(i["issues"]), "preview": i.get("preview"), "unv_id": i.get("unv_id"), "can_reprocess": i["status"] == "duplicate"}
                     for i in job["items"]]
            out = {k: v for k, v in job.items() if k not in ("items", "cancel_requested") and not k.startswith("_")}
            out["files"] = items
            out["completed"] = sum(1 for i in job["items"] if i["status"] not in ITEM_PENDING)
            out["cancel_requested"] = job["cancel_requested"]
            return out

    def open_item(self, job_id: str, item_id: int, what: str) -> dict:
        """يفتح نسخة الملف المحفوظة على الخادم (what: file|folder|both). المسار من سجل المهمة لا من العميل."""
        if what not in ("file", "folder", "both"):
            raise JobError(400, "نوع الفتح غير صالح")
        with self.lock:
            stored = self._item(self.get(job_id), item_id)["stored_path"]
        base = (self.uploads / job_id).resolve()
        real = Path(stored).resolve()
        if base not in real.parents:
            raise JobError(400, "مسار الملف خارج مجلد المهمة")
        try:
            if what in ("file", "both"):
                local_service.open_path(str(real))
            if what in ("folder", "both"):
                local_service.open_path(str(real), folder=True)
        except OSError as exc:
            raise JobError(500, f"تعذّر الفتح: {exc}") from exc
        return {"opened": what, "path": str(real)}

    def item_detail(self, job_id: str, item_id: int) -> dict:
        with self.lock:
            it = self._item(self.get(job_id), item_id)
            return {k: v for k, v in it.items() if k != "stored_path"}

    def busy(self) -> bool:
        with self.lock:
            return any(j.get("status") == "processing" for j in self.jobs.values())

    def latest(self) -> dict | None:
        with self.lock:
            return max(self.jobs.values(), key=lambda j: j["created"], default=None)

    PERSIST_INTERVAL = 1.0                             # ثوانٍ: أقصى تكرار لكتابة سجل المهمة أثناء الرفع/المعالجة

    def _persist(self, job: dict, force: bool = True):
        """يكتب سجل المهمة. force=False (تقدّم عنصر بعد عنصر) يُدمج: كتابة واحدة كل PERSIST_INTERVAL على الأكثر،
        وتُفرض الكتابة عند البدء والإيقاف والانتهاء. كلفة الكتابة الكاملة تنمو مع عدد العناصر فلا تُكرَّر لكل ملف."""
        now = time.monotonic()
        if not force and now - job.get("_last_persist", 0.0) < self.PERSIST_INTERVAL:
            job["_dirty"] = True
            return
        job["_last_persist"], job["_dirty"] = now, False
        data = {k: v for k, v in job.items() if not k.startswith("_")}
        path = self.jobs_dir / f"{job['id']}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _load_jobs(self):
        """يقرأ سجلات المهام عند الإقلاع: processing ← queued إن بقي ملفها، وتُستأنف المهام غير المنتهية."""
        for f in sorted(self.jobs_dir.glob("*.json")):
            try:
                job = json.loads(f.read_text(encoding="utf-8"))
                if not JOB_ID_RE.match(job.get("id", "")):
                    continue
            except (OSError, ValueError):
                continue
            self.jobs[job["id"]] = job
            if job["status"] not in ("queued", "processing"):
                continue
            job["resumed"] = True
            job["current"] = ""
            for it in job["items"]:
                if it["status"] == "processing":
                    it["status"] = "queued"
                if it["status"] == "queued" and not os.path.exists(it["stored_path"]):
                    it["status"], it["message"] = "failed", "الملف المرفوع لم يعد موجوداً على القرص"
            job["status"] = "queued"
            for it in job["items"]:
                if it["status"] == "queued":
                    self._enqueue(job, it)
            self._finalize_if_done(job)
