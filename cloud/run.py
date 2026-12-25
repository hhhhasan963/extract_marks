"""يجلب الملفات الجديدة من قنوات الكليات، يستخرج العلامات بقارئات المشروع، ويرسل النتائج على تلغرام.

متغيرات البيئة: API_ID API_HASH TG_SESSION CHANNELS
اختيارية: BOT_TOKEN CHAT_ID (ليصلك إشعار)، BACKFILL (معالجة آخر N رسالة)، BOT_DATA_DIR
CHANNELS بالصيغة:  -1001111111111:adab,-1002222222222:elec,-1003333333333:civil
"""
import asyncio
import json
import os
import sys
import tempfile
import zipfile
from datetime import timedelta, timezone
from pathlib import Path

import requests
from telethon import TelegramClient
from telethon.sessions import StringSession

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config                      # noqa: E402
import local_service               # noqa: E402
from marks_output import register_result  # noqa: E402

LOCAL_TZ = timezone(timedelta(hours=3))       # لتحديد تاريخ وصول الملف (منه العام والدورة)
MAX_FILES = 40                                # أقصى عدد ملفات في التشغيل الواحد
OTHER_FILES = {".pdf", ".html", ".htm", ".zip", ".rar", ".7z", ".doc", ".docx",
               ".xls", ".xlsx", ".jpg", ".jpeg", ".png"}


def parse_channels(text):
    out = {}
    for part in text.replace("\n", ",").split(","):
        if not part.strip():
            continue
        cid, _, faculty = part.strip().rpartition(":")
        if faculty not in local_service.FACULTIES:
            raise SystemExit(f"CHANNELS: كلية غير معروفة في «{part.strip()}»")
        out[int(cid)] = faculty
    return out


def load_state(path):
    return json.loads(path.read_text()) if path.exists() else {}


def process_one(path, faculty, day, acc):
    """يرجع سطر الملخص لملف واحد."""
    name = Path(path).name
    problem = lambda reason: acc["failed"].append(
        {"file": name, "reason": reason, "subject_raw": "", "subject_resolved": "",
         "dept": "", "year": "", "details": []})
    try:
        result = local_service.process_file(path, faculty)
        d = local_service.defaults_for(day)
        saved = local_service.save_result(result, path, faculty, arrival_date=day,
                                          default_academic_year=d["academic_year"],
                                          default_semester=d["semester"])
        if saved.get("duplicate"):
            problem(saved["reason"])
            return f"مكرر: {name}"
        register_result(result, acc["marks"], acc["failed"], acc["unknown"], acc["unmarked"])
        for note in saved.get("notes", []) + ([saved["warning"]] if saved.get("warning") else []):
            problem(f"تنبيه: {note}")
        if saved.get("error"):
            problem(saved["reason"])
            return f"❌ {name}: {saved['reason']}"
        loaded = saved.get("rows_loaded", 0)
        return f"{'✅' if loaded else '⚠️'} {name}: {loaded} علامة"
    except Exception as exc:  # ملف تالف لا يوقف البقية
        problem(f"تعذّرت معالجة الملف: {exc}")
        return f"❌ {name}: {exc}"


async def send(client, text=None, file=None):
    token, chat = os.environ.get("BOT_TOKEN"), os.environ.get("CHAT_ID")
    if token and chat:                                   # البوت يعطي إشعاراً على الموبايل
        api = f"https://api.telegram.org/bot{token}/"
        if file:
            with open(file, "rb") as f:
                r = requests.post(api + "sendDocument", data={"chat_id": chat}, files={"document": f}, timeout=120)
        else:
            r = requests.post(api + "sendMessage", data={"chat_id": chat, "text": text}, timeout=60)
        if not r.ok:
            raise RuntimeError(f"فشل الإرسال عبر البوت: {r.status_code} {r.json().get('description')}")
    elif file:                                           # وإلا: «الرسائل المحفوظة»
        await client.send_file("me", file)
    else:
        await client.send_message("me", text)


async def run(client, channels, state_path, backfill=0):
    state = load_state(state_path)
    acc = {"marks": {}, "failed": [], "unknown": [], "unmarked": []}
    lines, new_state = [], dict(state)
    count, more = 0, False
    await client.get_dialogs()                           # لازم لتعرّف Telethon على القنوات من معرّفها

    with tempfile.TemporaryDirectory() as tmp:
        for cid, faculty in channels.items():
            key = str(cid)
            try:                                         # خطأ في قناة لا يوقف البقية
                if key not in state and not backfill:    # أول مرة: نبدأ من الآن ولا نعالج كل تاريخ القناة
                    latest = [m async for m in client.iter_messages(cid, limit=1)]
                    new_state[key] = latest[0].id if latest else 0
                    continue
                start_id = state.get(key)
                if backfill:                             # يوسّع المدى للخلف ولا يتخطى المتراكم
                    recent = [m async for m in client.iter_messages(cid, limit=backfill)]
                    oldest = recent[-1].id - 1 if recent else 0
                    start_id = oldest if start_id is None else min(start_id, oldest)
                messages = [m async for m in client.iter_messages(cid, min_id=start_id, reverse=True)]
            except Exception as exc:
                lines.append(f"🚫 تعذّرت قراءة قناة {faculty} ({cid}): {exc}")
                continue

            for m in messages:
                name = os.path.basename((m.file and m.file.name) or "")
                suffix = Path(name).suffix.lower()
                if suffix in local_service.supported_extensions(faculty):
                    if count >= MAX_FILES:               # الباقي في تشغيل تالٍ كي لا تنتهي المهلة
                        more = True
                        break
                    folder = Path(tmp, key, str(m.id))
                    folder.mkdir(parents=True)
                    path = str(folder / name)            # الاسم الأصلي مهم: القارئ يأخذ منه القسم والسنة
                    fail_key = f"fail:{key}:{m.id}"
                    try:
                        await client.download_media(m, file=path)
                    except Exception as exc:
                        tries = state.get(fail_key, 0) + 1
                        if tries < 3:                    # نعيد المحاولة لاحقاً دون تجاوز الملف
                            new_state[fail_key] = tries
                            lines.append(f"⏳ فشل تنزيل {name} (محاولة {tries} من 3): {exc}")
                            break
                        lines.append(f"❌ تُرك {name} بعد 3 محاولات تنزيل، نزّله يدوياً")
                    else:
                        count += 1
                        lines.append(process_one(path, faculty, m.date.astimezone(LOCAL_TZ).date(), acc))
                    new_state.pop(fail_key, None)
                elif suffix in OTHER_FILES:
                    lines.append(f"⏭️ نوع غير مدعوم لكلية {faculty}: {name}")
                new_state[key] = max(new_state.get(key, 0), m.id)

        if lines:
            text = f"📥 تحديث القنوات ({count} ملف)\n" + "\n".join(lines)
            await send(client, text=text[:4000])
            out = Path(tmp, "out")
            for artifact in local_service.build_artifacts(str(out), acc["marks"], acc["failed"],
                                                          acc["unknown"], acc["unmarked"]):
                await send(client, file=str(out / artifact))
            backup = Path(tmp, "databases.zip")
            with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as z:
                for db in local_service.db_paths():
                    if os.path.exists(db):
                        z.write(db, os.path.basename(db))
            await send(client, file=str(backup))

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(new_state))        # تُحفظ فقط بعد نجاح الإرسال
    if more:
        state_path.with_name("more.flag").touch()         # الـworkflow يشغّل دفعة تالية
    print(f"files processed: {count}")            # لا أسماء في سجل GitHub


async def main():
    client = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                            int(os.environ["API_ID"]), os.environ["API_HASH"])
    async with client:
        await run(client, parse_channels(os.environ["CHANNELS"]),
                  Path(config.DATA_DIR, "cloud_state.json"), int(os.environ.get("BACKFILL") or 0))


if __name__ == "__main__":
    asyncio.run(main())
