import os
import time
import logging
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
# Comma-separated channel/group IDs in GitHub Secrets, e.g.: "-1001111111111,-1002222222222"
RAW_CHAT_IDS = os.environ.get("TARGET_CHAT_IDS", os.environ.get("CHAT_ID", ""))
TARGET_CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

POST_RESULT_GAP_SECONDS = 300  # 5 minutes gap after every trade/result


def tg_request(method: str, payload: dict, files: dict | None = None) -> bool:
    if not BOT_TOKEN:
        logging.error("BOT_TOKEN missing")
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, data=payload, files=files, timeout=25)
            data = resp.json()
            if data.get("ok"):
                return True
            logging.warning(f"Telegram API failed ({method}) attempt {attempt}: {data}")
        except Exception as e:
            logging.warning(f"Request error ({method}) attempt {attempt}: {e}")
        time.sleep(2 * attempt)
    return False


def broadcast_text(text: str) -> None:
    if not TARGET_CHAT_IDS:
        logging.error("No TARGET_CHAT_IDS configured")
        return
    for chat_id in TARGET_CHAT_IDS:
        ok = tg_request("sendMessage", {"chat_id": chat_id, "text": text})
        if ok:
            logging.info(f"Sent message to {chat_id}")
        else:
            logging.error(f"Failed to send message to {chat_id} — continuing to next chat")


def broadcast_photo(photo_path: str, caption: str) -> None:
    if not TARGET_CHAT_IDS:
        logging.error("No TARGET_CHAT_IDS configured")
        return
    for chat_id in TARGET_CHAT_IDS:
        try:
            with open(photo_path, "rb") as f:
                ok = tg_request(
                    "sendPhoto",
                    {"chat_id": chat_id, "caption": caption},
                    files={"photo": f},
                )
            if ok:
                logging.info(f"Sent photo to {chat_id}")
            else:
                logging.error(f"Failed to send photo to {chat_id} — continuing to next chat")
        except Exception as e:
            logging.error(f"File/send error for {chat_id}: {e}")


def capture_verified_chart(pair: str) -> str | None:
    """
    Yahan apna actual Quotex chart screenshot logic rakho.
    Sirf tab file path return karo jab sahi pair ka chart valid capture ho;
    agar galat/blank/old aaye to None return karo taaki galat screenshot na jaaye.
    """
    # Example placeholder:
    # 1. Open/select `pair` on Quotex
    # 2. Wait for chart candles to load
    # 3. Save screenshot to e.g. "chart.png" and verify file exists & non-empty
    path = "chart.png"
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return path
    return None


def send_signal(pair: str, direction: str, expiry_mins: int = 1) -> None:
    msg = (
        f"⚡ TRUE FLOW BOT | QUOTEX SIGNAL ⚡\n\n"
        f"📊 Pair: {pair}\n"
        f"🎯 Direction: {direction}\n"
        f"⏳ Expiry: {expiry_mins} Min"
    )
    chart_path = capture_verified_chart(pair)
    if chart_path:
        broadcast_photo(chart_path, msg)
    else:
        logging.warning(f"Valid chart for {pair} not available; sending signal text safely without wrong chart.")
        broadcast_text(msg)


def send_result(pair: str, status: str, profit_info: str = "") -> None:
    # status: "PROFIT" or "LOSS"
    icon = "🟢" if status.upper() == "PROFIT" else "🔴"
    msg = (
        f"{icon} TRUE FLOW BOT | RESULT ({status.upper()}) {icon}\n\n"
        f"📊 Pair: {pair}\n"
        f"📌 Status: {status.upper()}"
        + (f"\n💰 Details: {profit_info}" if profit_info else "")
    )
    broadcast_text(msg)
    logging.info(f"Waiting {POST_RESULT_GAP_SECONDS}s (5 mins) after result before next signal...")
    time.sleep(POST_RESULT_GAP_SECONDS)
