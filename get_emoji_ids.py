import os
import time
import requests

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BASE = f"https://api.telegram.org/bot{TOKEN}"

if not TOKEN:
    print("ERROR: BOT_TOKEN environment variable nahi mila.")
    raise SystemExit(1)

# Webhook hatane ke liye (agar set ho) taaki getUpdates kaam kare
requests.get(f"{BASE}/deleteWebhook", timeout=15)

# Abhi tak ke purane update_id aage badhane ke liye
init = requests.get(f"{BASE}/getUpdates", timeout=15).json()
last_id = max([u.get("update_id", -1) for u in init.get("result", [])], default=-1)
offset = last_id + 1

print("Ab apne bot ko emojis wala message bhejo ya forward karo (40 seconds wait kar raha hai)...")
deadline = time.time() + 40
found_any = False

while time.time() < deadline:
    res = requests.get(
        f"{BASE}/getUpdates",
        params={"offset": offset, "timeout": 10},
        timeout=20,
    ).json()

    for upd in res.get("result", []):
        offset = upd["update_id"] + 1
        msg = (
            upd.get("message")
            or upd.get("channel_post")
            or upd.get("edited_message")
            or {}
        )
        text = msg.get("text") or msg.get("caption") or ""
        entities = msg.get("entities") or msg.get("caption_entities") or []

        if text:
            print("Message Text:", repr(text))

        for ent in entities:
            if ent.get("type") == "custom_emoji":
                eid = ent.get("custom_emoji_id")
                off = ent.get("offset", 0)
                ln = ent.get("length", 1)
                emoji_char = text[off : off + ln] if text else "?"
                print(f"FOUND -> {emoji_char} : {eid}")
                found_any = True

if not found_any:
    print("Koi custom_emoji_id nahi mila. Ya to emojis normal unicode hain ya message time ke andar send nahi hua.")
  
