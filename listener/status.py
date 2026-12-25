"""صفحة الحالة: /status?key=STATUS_KEY  — لا تعرض أي بيانات طلاب ولا أسماء ملفات."""
import asyncio
import hmac
import html
import os
import time
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web

STARTED = time.time()
info = {"ping": None, "file": None, "trigger": None, "trigger_ok": None}   # يحدّثها watch.py
_cache = {"at": 0, "rows": None}


def when(t):
    if not t:
        return "لم يحدث منذ آخر تشغيل"
    local = datetime.fromtimestamp(t, timezone(timedelta(hours=3))).strftime("%m-%d %H:%M")
    mins = int((time.time() - t) / 60)
    ago = f"{mins} دقيقة" if mins < 120 else f"{mins // 60} ساعة"
    return f"{local} (قبل {ago})"


async def telegram_rows(client, channels):
    if client is None or not client.is_connected():
        return [(False, "اتصال تلغرام", "غير متصل")]
    try:
        if not await asyncio.wait_for(client.is_user_authorized(), 15):
            return [(False, "اتصال تلغرام", "الجلسة ملغاة: أنشئ TG_SESSION جديداً")]
    except Exception as exc:
        return [(False, "اتصال تلغرام", type(exc).__name__)]
    rows = [(True, "اتصال تلغرام", "متصل")]
    for cid in channels:
        try:
            entity = await asyncio.wait_for(client.get_entity(cid), 15)
            last = await asyncio.wait_for(client.get_messages(cid, limit=1), 15)
            text = "آخر منشور: " + (when(last[0].date.timestamp()) if last else "لا يوجد")
            rows.append((True, f"قناة {entity.title}", text))
        except Exception as exc:
            rows.append((False, f"قناة {cid}", f"تعذّرت قراءتها: {type(exc).__name__}"))
    return rows


async def github_rows(url, headers):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            async with s.get(url, params={"per_page": "20"}, headers=headers) as r:
                if r.status != 200:
                    return [(False, "GitHub", f"خطأ {r.status}: افحص GH_TOKEN و REPO")]
                runs = (await r.json())["workflow_runs"]
    except Exception as exc:
        return [(False, "GitHub", f"تعذّر الاتصال: {type(exc).__name__}")]
    rows = [(True, "GitHub", "التوكن يقرأ المستودع")]
    done = [x for x in runs if x["status"] == "completed" and x["conclusion"] != "cancelled"]
    if not done:
        return rows + [(False, "آخر استخراج", "لا يوجد تشغيل مكتمل بعد")]
    stamp = lambda x: datetime.fromisoformat(x["updated_at"].replace("Z", "+00:00")).timestamp()
    last = done[0]
    rows.append((last["conclusion"] == "success", "آخر تشغيل",
                 f"{last['conclusion']} — {when(stamp(last))}"))
    good = next((x for x in done if x["conclusion"] == "success"), None)
    rows.append((bool(good) and time.time() - stamp(good) < 13 * 3600, "آخر تشغيل ناجح",
                 when(stamp(good)) if good else "لا يوجد ضمن آخر 20 تشغيلاً"))
    return rows


async def collect(client, channels, runs_url, headers):
    if time.time() - _cache["at"] > 60 or _cache["rows"] is None:   # لا نُكثر طلبات تلغرام و GitHub
        _cache["rows"] = await telegram_rows(client, channels) + await github_rows(runs_url, headers)
        _cache["at"] = time.time()
    young = time.time() - STARTED < 900
    ping_ok = young or (info["ping"] is not None and time.time() - info["ping"] < 900)
    rows = list(_cache["rows"])
    rows.append((ping_ok, "زيارات منع النوم", when(info["ping"])))
    if info["trigger"]:
        rows.append((info["trigger_ok"], "آخر إشارة إلى GitHub", when(info["trigger"])))
    rows.append((True, "آخر ملف التقطه المستمع", when(info["file"])))
    rows.append((True, "المستمع يعمل منذ", when(STARTED)))
    return rows


def render(rows):
    ok = all(r[0] for r in rows)
    body = "".join(f"<tr><td>{'✅' if good else '❌'}</td><th>{html.escape(str(name))}</th>"
                   f"<td>{html.escape(str(text))}</td></tr>" for good, name, text in rows)
    return f"""<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60">
<title>حالة المراقبة</title><style>
:root{{color-scheme:light dark}}body{{font-family:system-ui,sans-serif;max-width:40rem;margin:auto;padding:1rem}}
h1{{font-size:1.2rem;padding:1rem;border-radius:.6rem;color:#fff;background:{'#18794e' if ok else '#c62a2f'}}}
table{{width:100%;border-collapse:collapse}}td,th{{padding:.5rem;border-bottom:1px solid #8884;text-align:start}}
</style><h1>{'كل شيء يعمل' if ok else 'يوجد مشكلة'}</h1><table>{body}</table></html>"""


def add_routes(app, get_client, channels, runs_url, headers):
    async def health(request):
        if not request.headers.get("User-Agent", "").startswith("Render"):
            info["ping"] = time.time()
        return web.Response(text="ok")

    async def page(request):
        key = os.environ.get("STATUS_KEY", "")
        if not key or not hmac.compare_digest(request.query.get("key", "").encode(), key.encode()):
            raise web.HTTPNotFound()
        rows = await collect(get_client(), channels, runs_url, headers)
        return web.Response(text=render(rows), content_type="text/html",
                            headers={"Cache-Control": "no-store"})

    app.router.add_get("/", health)
    app.router.add_get("/status", page)
