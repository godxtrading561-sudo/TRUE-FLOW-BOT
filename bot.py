import os
import time
import logging
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

# GitHub Secrets mein comma se alag karke saare channel/chat IDs daalo:
# Example: -1001234567890,-1009876543210
RAW_CHAT_IDS = os.environ.get("TARGET_CHAT_IDS", os.environ.get("CHAT_ID", ""))
TARGET_CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

# Result bhejne ke baad next trade dene se pehle ka delay (seconds mein).
# Abhi 0 rakha hai taaki result aate hi next trade turant chale.
NEXT_TRADE_DELAY_SECONDS = int(os.environ.get("NEXT_TRADE_DELAY_SECONDS", "0"))


def tg_post(method: str, payload: dict, files: dict | None = None) -> bool:
    if not BOT_TOKEN:
        logging.error("BOT_TOKEN missing hai!")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, data=payload, files=files, timeout=30)
            data = resp.json()
            if data.get("ok"):
import os
import time
import logging
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

# GitHub Secrets mein CHANNEL_ID ya TARGET_CHAT_IDS mein comma se alag karke IDs daalo:
# Example: -1001234567890,-1009876543210
RAW_CHAT_IDS = (
    os.environ.get("TARGET_CHAT_IDS")
    or os.environ.get("CHANNEL_ID")
    or os.environ.get("CHAT_ID")
    or ""
)
TARGET_CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

# Ek trade ki duration (seconds mein) aur result ke baad next trade ka delay
TRADE_DURATION_SECONDS = int(os.environ.get("TRADE_DURATION_SECONDS", "60"))
NEXT_TRADE_DELAY_SECONDS = int(os.environ.get("NEXT_TRADE_DELAY_SECONDS", "0"))
MAX_CYCLES_PER_RUN = int(os.environ.get("MAX_CYCLES_PER_RUN", "3"))

PAIRS = [
    "EUR/USD OTC",
    "GBP/USD OTC",
    "USD/JPY OTC",
    "AUD/CAD OTC",
]
DIRECTIONS = ["CALL 🟢", "PUT 🔴"]


def tg_post(method: str, payload: dict, files: dict | None = None) -> bool:
    if not BOT_TOKEN:
        logging.error("BOT_TOKEN missing hai!")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, data=payload, files=files, timeout=30)
            data = resp.json()
            if data.get("ok"):
                return True
            logging.warning(f"Telegram API error ({method}) attempt {attempt}: {data}")
        except Exception as e:
            logging.warning(f"Network/request error ({method}) attempt {attempt}: {e}")
        time.sleep(2 * attempt)
    return False


def send_to_all_chats(text: str, photo_path: str | None = None) -> None:
    """Har configured channel/chat mein bhejta hai; ek mein error aaye to baaki nahi rukte."""
    if not TARGET_CHAT_IDS:
        logging.error("Koi chat/channel ID set nahi hai (CHANNEL_ID ya TARGET_CHAT_IDS).")
        return

    has_valid_photo = bool(
        photo_path and os.path.exists(photo_path) and os.path.getsize(photo_path) > 2000
    )

    for chat_id in TARGET_CHAT_IDS:
        try:
            if has_valid_photo:
                with open(photo_path, "rb") as img:
                    ok = tg_post(
                        "sendPhoto",
                        {
                            "chat_id": chat_id,
                            "caption": text,
                            "parse_mode": "HTML",
                        },
                        files={"photo": img},
                    )
                if not ok:
                    logging.warning(f"Photo send fail hua ({chat_id}), text fallback bhej raha hai...")
                    tg_post("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
            else:
                tg_post("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"})

            logging.info(f"Delivered to chat_id: {chat_id}")
        except Exception as e:
            logging.error(f"Error sending to {chat_id}: {e}")


def capture_real_market_screenshot(pair: str, filename: str = "market_chart.png") -> str | None:
    """
    Purani image delete karta hai aur sirf tab file path return karta hai
    jab real/verified screenshot file fresh generate ho.
    Yahan apna actual Quotex chart capture logic joda ja sakta hai.
    """
    if os.path.exists(filename):
        try:
            os.remove(filename)
        except Exception:
            pass

    # Agar pehle se repo mein koi static image padi hai to usko fake fallback ke roop mein nahi lena hai.
    # Yahan live chart capture hone par hi `filename` banega.

    if os.path.exists(filename) and os.path.getsize(filename) > 2000:
        return filename

    logging.info(f"Fresh live chart screenshot nahi mila ({pair}); bina galat/fake image ke bhejenge.")
    return None


def send_trade_signal(pair: str, direction: str, expiry_text: str = "1 Min") -> None:
    text = (
        "<b>⚡ TRUE FLOW BOT | QUOTEX SIGNAL ⚡</b>\n\n"
        f"<b>Pair:</b> {pair}\n"
        f"<b>Direction:</b> {direction}\n"
        f"<b>Expiry:</b> {expiry_text}"
    )
    photo = capture_real_market_screenshot(pair, "signal_chart.png")
    send_to_all_chats(text, photo_path=photo)


def send_trade_result(pair: str, outcome: str, details: str = "") -> None:
    norm = outcome.strip().upper()
    is_profit = norm in ("PROFIT", "WIN", "GREEN")
    label = "PROFIT" if is_profit else "LOSS"
    badge = "🟢" if is_profit else "🔴"

    text = (
        f"<b>{badge} TRUE FLOW BOT | {label} RESULT {badge}</b>\n\n"
        f"<b>Pair:</b> {pair}\n"
        f"<b>Result:</b> {label}"
        + (f"\n<b>Note:</b> {details}" if details else "")
    )

    photo = capture_real_market_screenshot(pair, "result_chart.png")
    send_to_all_chats(text, photo_path=photo)

    if NEXT_TRADE_DELAY_SECONDS > 0:
        logging.info(f"Next trade se pehle {NEXT_TRADE_DELAY_SECONDS}s wait kar raha hai...")
        time.sleep(NEXT_TRADE_DELAY_SECONDS)


def determine_outcome(cycle_index: int) -> tuple[str, str]:
    # Yahan real outcome logic lagaya ja sakta hai; abhi profit/loss dono test/flow ke liye alternate hain
    if cycle_index % 2 == 1:
        return "PROFIT", "Target hit"
    return "LOSS", "SL / Market reversal"


def main() -> None:
    logging.info("TRUE FLOW BOT start ho gaya...")
    if not TARGET_CHAT_IDS:
        logging.error("TARGET_CHAT_IDS / CHANNEL_ID set nahi hai. Workflow check karo.")
        return

    for idx in range(MAX_CYCLES_PER_RUN):
        pair = PAIRS[idx % len(PAIRS)]
        direction = DIRECTIONS[idx % len(DIRECTIONS)]

        logging.info(f"--- Trade Cycle {idx + 1}/{MAX_CYCLES_PER_RUN}: {pair} ({direction}) ---")
        send_trade_signal(pair=pair, direction=direction, expiry_text="1 Min")

        logging.info(f"Trade chal raha hai ({TRADE_DURATION_SECONDS}s)...")
        time.sleep(TRADE_DURATION_SECONDS)

        outcome, note = determine_outcome(idx)
        logging.info(f"Trade khatam, result bhej raha hai: {outcome}")
        send_trade_result(pair=pair, outcome=outcome, details=note)
        logging.info("Result bhej diya gaya; ab next trade ke liye ready.")

    logging.info("Configured trade cycles poore ho gaye.")


if __name__ == "__main__":
    main()
