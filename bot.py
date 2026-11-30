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
                return True
            logging.warning(f"Telegram API error ({method}) attempt {attempt}: {data}")
        except Exception as e:
            logging.warning(f"Network/request error ({method}) attempt {attempt}: {e}")
        time.sleep(2 * attempt)
    return False


def send_to_all_chats(text: str, photo_path: str | None = None) -> None:
    """Har configured channel/chat mein bhejta hai; ek mein error aaye to baaki nahi rukte."""
    if not TARGET_CHAT_IDS:
        logging.error("TARGET_CHAT_IDS khali hai! GitHub Secrets mein chat IDs add karo.")
        return

    has_valid_photo = bool(photo_path and os.path.exists(photo_path) and os.path.getsize(photo_path) > 2000)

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
                    logging.warning(f"Photo failed for {chat_id}, sending text fallback...")
                    tg_post("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
            else:
                tg_post("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"})

            logging.info(f"Delivered successfully to chat_id: {chat_id}")
        except Exception as e:
            logging.error(f"Failed sending to {chat_id}: {e}")


def capture_real_market_screenshot(pair: str, filename: str = "market_chart.png") -> str | None:
    """
    Yahan apna real browser/chart screenshot logic lagao.
    Jab tak real screenshot file generate na ho, tab tak None return karo
    taaki koi fake ya purana screenshot na jaye.
    """
    # Purani file ho to pehle hatao taaki galti se purana screenshot na chala jaye
    if os.path.exists(filename):
        try:
            os.remove(filename)
        except Exception:
            pass

    # TODO: Yahan apna actual Quotex pair open + wait + screenshot save code daalo
    # Example: page.screenshot(path=filename, full_page=False)

    if os.path.exists(filename) and os.path.getsize(filename) > 2000:
        return filename

    logging.info(f"No verified live screenshot captured for {pair}; skipping fake/old image.")
    return None


def send_trade_signal(pair: str, direction: str, expiry_text: str = "1 Min") -> None:
    """Naya Quotex signal bhejta hai."""
    text = (
        "<b>⚡ TRUE FLOW BOT | QUOTEX SIGNAL ⚡</b>\n\n"
        f"<b>Pair:</b> {pair}\n"
        f"<b>Direction:</b> {direction}\n"
        f"<b>Expiry:</b> {expiry_text}"
    )
    photo = capture_real_market_screenshot(pair, "signal_chart.png")
    send_to_all_chats(text, photo_path=photo)


def send_trade_result(pair: str, outcome: str, details: str = "") -> None:
    """
    outcome: 'PROFIT' ya 'LOSS'
    Dono (PROFIT aur LOSS) ka result + photo sab chats mein bhejta hai,
    aur uske baad next trade ke liye ready karta hai.
    """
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
        logging.info(f"Waiting {NEXT_TRADE_DELAY_SECONDS}s before next trade...")
        time.sleep(NEXT_TRADE_DELAY_SECONDS)


def run_trade_cycle(pair: str, direction: str, expiry_text: str, duration_sec: int, outcome_fn) -> None:
    """
    1. Signal bhejta hai
    2. Trade duration wait karta hai
    3. Result (PROFIT ya LOSS) + photo bhejta hai
    4. Uske baad next trade ke liye cycle aage badhata hai
    """
    send_trade_signal(pair=pair, direction=direction, expiry_text=expiry_text)
    time.sleep(duration_sec)
    outcome, note = outcome_fn(pair, direction)
    send_trade_result(pair=pair, outcome=outcome, details=note)
