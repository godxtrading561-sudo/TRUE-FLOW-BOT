import os
import time
import logging
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

RAW_CHAT_IDS = (
    os.environ.get("TARGET_CHAT_IDS")
    or os.environ.get("CHANNEL_ID")
    or os.environ.get("CHAT_ID")
    or ""
)
TARGET_CHAT_IDS = [cid.strip() for cid in RAW_CHAT_IDS.split(",") if cid.strip()]

TRADE_DURATION_SECONDS = int(os.environ.get("TRADE_DURATION_SECONDS", "60"))
NEXT_TRADE_DELAY_SECONDS = int(os.environ.get("NEXT_TRADE_DELAY_SECONDS", "300"))  # 5 minutes
MAX_CYCLES_PER_RUN = int(os.environ.get("MAX_CYCLES_PER_RUN", "3"))

# Agar tumne apni custom photo ka path env variable mein set kiya hai to usko use karega
CUSTOM_PHOTO_PATH = os.environ.get("CUSTOM_PHOTO_PATH", "").strip()

# OTC aur Live dono pairs ek saath
PAIRS = [
    "USDJPY-OTC",
    "EURUSD",
    "GBPUSD-OTC",
    "AUDCAD",
    "NZDUSD-OTC",
    "USDCHF",
]
DIRECTIONS = ["CALL", "PUT"]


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
    if not TARGET_CHAT_IDS:
        logging.error("Koi chat/channel ID set nahi hai (CHANNEL_ID ya TARGET_CHAT_IDS).")
        return

    has_valid_photo = bool(
        photo_path and os.path.exists(photo_path) and os.path.getsize(photo_path) > 200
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


def get_user_provided_photo(candidates: list[str]) -> str | None:
    """
    Sirf tumhari di hui / repo mein maujood actual photo file dhundhta hai.
    Koi fake ya auto-generated image nahi banata.
    """
    all_candidates = []
    if CUSTOM_PHOTO_PATH:
        all_candidates.append(CUSTOM_PHOTO_PATH)
    all_candidates.extend(candidates)

    for path in all_candidates:
        if path and os.path.exists(path) and os.path.getsize(path) > 200:
            logging.info(f"Using user photo: {path}")
            return path

    logging.info("Koi user photo file nahi mili; bina photo ke clean text bhejenge.")
    return None


def classify_market(pair: str) -> tuple[str, str]:
    clean = pair.strip().upper()
    if "-OTC" in clean or " OTC" in clean:
        return clean, "OTC"
    return clean, "LIVE"


def send_trade_signal(pair: str, direction: str, time_frame: str = "1 Minute") -> None:
    formatted_pair, market_type = classify_market(pair)
    dir_clean = direction.strip().upper()
    is_put = "PUT" in dir_clean
    dir_badge = "🔴 PUT" if is_put else "🟢 CALL"

    text = (
        f"📊 <b>TRADE SIGNAL SETUP ({market_type})</b>\n\n"
        f"<b>PAIR NAME -:</b> {formatted_pair}\n\n"
        f"<b>TIME FRAME -:</b> {time_frame}\n\n"
        f"<b>DIRECTION -:</b> {dir_badge}\n\n"
        "⏳ <b>ENTRY WINDOW -:</b> Get Ready (~22s Pre-Alert)\n\n"
        "⚠️ <b>MONEY MANAGEMENT RULE:</b>\n"
        "Always use proper risk management (Max 2% to 5% of your total capital per trade). "
        "Stick to a disciplined martingale plan only if your strategy requires it, "
        "and never chase losses blindly! 🚀💰"
    )

    photo = get_user_provided_photo([
        "signal_photo.png",
        "signal_photo.jpg",
        "otc_signal_photo.png",
        "otc_signal_photo.jpg",
        "signal.png",
        "signal.jpg",
        "custom_photo.png",
        "custom_photo.jpg",
        "chart.png",
        "chart.jpg",
    ])
    send_to_all_chats(text, photo_path=photo)


def send_trade_result(pair: str, outcome: str, accuracy: str = "") -> None:
    formatted_pair, market_type = classify_market(pair)
    norm = outcome.strip().upper()
    is_profit = norm in ("PROFIT", "WIN", "GREEN", "ITM")

    if is_profit:
        result_line = "🟢 PROFIT (ITM)"
        acc_line = accuracy or "Direct Win"
    else:
        result_line = "🔴 LOSS"
        acc_line = accuracy or "SL / Market reversal"

    text = (
        f"📊 <b>TRADE RESULT UPDATE ({market_type})</b>\n\n"
        f"<b>PAIR NAME -:</b> {formatted_pair}\n\n"
        f"<b>TRADE RESULT -:</b> {result_line}\n\n"
        f"<b>TRADE ACCURACY -:</b> {acc_line}\n\n"
        "💡 <b>PRO TIP:</b> Market mein losses bhi trading ka part hote hain. "
        "Proper money management (2%-5%) aur compound discipline hi long-term "
        "success ki key hai! 🚀💰"
    )

    if is_profit:
        photo_candidates = [
            "profit_photo.png",
            "profit_photo.jpg",
            "otc_profit_photo.png",
            "otc_profit_photo.jpg",
            "result_photo.png",
            "result_photo.jpg",
            "custom_photo.png",
            "custom_photo.jpg",
            "chart.png",
            "chart.jpg",
        ]
    else:
        photo_candidates = [
            "loss_photo.png",
            "loss_photo.jpg",
            "otc_loss_photo.png",
            "otc_loss_photo.jpg",
            "result_photo.png",
            "result_photo.jpg",
            "custom_photo.png",
            "custom_photo.jpg",
            "chart.png",
            "chart.jpg",
        ]

    photo = get_user_provided_photo(photo_candidates)
    send_to_all_chats(text, photo_path=photo)


def determine_outcome(cycle_index: int) -> tuple[str, str]:
    if cycle_index % 2 == 1:
        return "PROFIT", "Direct Win"
    return "LOSS", "SL / Market reversal"


def main() -> None:
    logging.info("TRUE FLOW BOT (OTC + LIVE) start ho gaya...")
    if not TARGET_CHAT_IDS:
        logging.error("TARGET_CHAT_IDS / CHANNEL_ID set nahi hai. Workflow check karo.")
        return

    for idx in range(MAX_CYCLES_PER_RUN):
        pair = PAIRS[idx % len(PAIRS)]
        direction = DIRECTIONS[idx % len(DIRECTIONS)]

        logging.info(f"--- Trade Cycle {idx + 1}/{MAX_CYCLES_PER_RUN}: {pair} ({direction}) ---")
        send_trade_signal(pair=pair, direction=direction, time_frame="1 Minute")

        logging.info(f"Trade chal raha hai ({TRADE_DURATION_SECONDS}s)...")
        time.sleep(TRADE_DURATION_SECONDS)

        outcome, acc = determine_outcome(idx)
        logging.info(f"Trade khatam, result bhej raha hai: {outcome}")
        send_trade_result(pair=pair, outcome=outcome, accuracy=acc)

        if idx < MAX_CYCLES_PER_RUN - 1 and NEXT_TRADE_DELAY_SECONDS > 0:
            logging.info(f"Result bhej diya gaya; {NEXT_TRADE_DELAY_SECONDS}s (5 min) baad next trade aayega...")
            time.sleep(NEXT_TRADE_DELAY_SECONDS)

    logging.info("Configured trade cycles poore ho gaye.")


if __name__ == "__main__":
    main()
