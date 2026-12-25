"""يعمل على Render: يستمع للقنوات، وعند وصول ملف يشغّل GitHub Actions. لا ينزّل ولا يعالج شيئاً."""
import asyncio
import logging
import os
import time

import aiohttp
from aiohttp import web
from telethon import TelegramClient, events
from telethon.sessions import StringSession

import status

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("watch")

CHANNELS = [int(p.strip().rsplit(":", 1)[0])
            for p in os.environ["CHANNELS"].replace("\n", ",").split(",") if p.strip()]
URL = f"https://api.github.com/repos/{os.environ['REPO']}/actions/workflows/extract.yml/dispatches"
HEADERS = {"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"}


async def trigger():
    for attempt in range(1, 4):
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(URL, json={"ref": os.environ.get("BRANCH", "main")}, headers=HEADERS) as r:
                    r.raise_for_status()
            log.info("triggered GitHub")
            status.info.update(trigger=time.time(), trigger_ok=True)
            return
        except Exception as exc:
            log.warning("trigger failed (%s/3): %s", attempt, exc)
            await asyncio.sleep(10 * attempt)
    status.info.update(trigger=time.time(), trigger_ok=False)


async def main():
    app = web.Application()

    client = None
    status.add_routes(app, lambda: client, CHANNELS, URL.replace("/dispatches", "/runs"), HEADERS)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 10000))).start()

    client = TelegramClient(StringSession(os.environ["TG_SESSION"]),
                            int(os.environ["API_ID"]), os.environ["API_HASH"])

    @client.on(events.NewMessage(chats=CHANNELS))
    async def on_message(e):
        name = ((e.file and e.file.name) or "").lower()
        if name.endswith((".pdf", ".html", ".htm")):
            status.info["file"] = time.time()
            await trigger()

    async with client:
        await client.get_dialogs()
        await trigger()          # يلتقط ما نزل أثناء التوقف
        log.info("listening to %s channels", len(CHANNELS))
        await client.run_until_disconnected()
    raise SystemExit(1)          # انقطع الاتصال: ليعيد Render التشغيل


asyncio.run(main())
