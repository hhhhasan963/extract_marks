"""يُشغَّل على اللابتوب: ينشئ مفتاح جلسة ويعرض معرّفات قنواتك.  pip install telethon
شغّله مرتين: مرة لمفتاح GitHub ومرة لمفتاح Render (لا تستعمل المفتاح نفسه في المكانين)."""
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("API_ID: "))
api_hash = input("API_HASH: ").strip()
with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\n=== القنوات ===")
    for d in client.iter_dialogs():
        if d.is_channel:
            print(d.id, d.name)
    print("\n=== TG_SESSION (سرّي، لا تشاركه) ===")
    print(client.session.save())
