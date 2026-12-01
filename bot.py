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

# 0 ya usse kam = UNLIMITED trades (jab tak runner/job chale)
# Agar kabhi fixed number chahiye ho to env mein MAX_CYCLES_PER_RUN=6 jaise set kar sakte ho
MAX_CYCLES_PER_RUN = int(os.environ.get("MAX_CYCLES_PER_RUN", "0"))

CUSTOM_PHOTO_PATH = os.environ.get("CUSTOM_PHOTO_PATH", "").strip()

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


def build_market_screenshot(
    pair: str,
    title_tag: str,
    is_profit: bool | None,
    candidates: list[str],
    filename: str,
) -> str | None:
    all_candidates = []
    if CUSTOM_PHOTO_PATH:
        all_candidates.append(CUSTOM_PHOTO_PATH)
    all_candidates.extend(candidates)

    for path in all_candidates:
        if path and os.path.exists(path) and os.path.getsize(path) > 200:
            logging.info(f"Using user photo: {path}")
            return path

    if os.path.exists(filename):
        try:
            os.remove(filename)
        except Exception:
            pass

    try:
        from PIL import Image, ImageDraw

        w, h = 960, 480
        if is_profit is True:
            bg = (10, 46, 22)
            accent = (34, 197, 94)
            status = "PROFIT (ITM)"
        elif is_profit is False:
            bg = (48, 12, 16)
            accent = (239, 68, 68)
            status = "LOSS"
        else:
            bg = (14, 17, 26)
            accent = (56, 189, 248)
            status = "SIGNAL SETUP"

        img = Image.new("RGB", (w, h), bg)
        draw = ImageDraw.Draw(img)

        for gx in range(80, w - 40, 80):
            draw.line([(gx, 70), (gx, h - 60)], fill=(35, 42, 56), width=1)
        for gy in range(90, h - 50, 65):
            draw.line([(60, gy), (w - 50, gy)], fill=(35, 42, 56), width=1)

        candles = [
            (120, 290, 230, True),
            (190, 240, 275, False),
            (260, 270, 200, True),
            (330, 205, 165, True),
            (400, 175, 225, False),
            (470, 220, 150, True),
            (540, 155, 190, False),
            (610, 185, 130, True),
            (680, 135, 170, False),
            (750, 165, 115, True),
        ]
        for x, o_y, c_y, bull in candles:
            c_col = (34, 197, 94) if bull else (239, 68, 68)
            top = min(o_y, c_y)
            bot = max(o_y, c_y)
            draw.line([(x, top - 16), (x, bot + 16)], fill=c_col, width=2)
            draw.rectangle([(x - 14, top), (x + 14, bot)], fill=c_col)

        draw.rectangle([(0, 0), (w, 56)], fill=accent)
        draw.text((22, 18), f"TRUE FLOW BOT  |  {pair}  |  {title_tag}  |  {status}", fill=(255, 255, 255))

        img.save(filename, "PNG")
        if os.path.exists(filename) and os.path.getsize(filename) > 200:
            return filename
    except Exception as e:
        logging.warning(f"Screenshot generate nahi ho paya ({pair}): {e}")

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

    photo = build_market_screenshot(
        pair=formatted_pair,
        title_tag=dir_badge,
        is_profit=None,
        candidates=[
            "signal_photo.png",
            "signal_photo.jpg",
            "signal.png",
            "signal.jpg",
            "custom_photo.png",
            "custom_photo.jpg",
            "chart.png",
            "chart.jpg",
        ],
        filename="signal_chart.png",
    )
    send_to_all_chats(text, photo_path=photo)


def send_trade_result(pair: str, outcome: str, accuracy: str = "") -> None:
    formatted_pair, market_type = classify_market(pair)
    norm = outcome.strip().upper()
    is_profit = norm in ("PROFIT", "WIN", "GREEN", "ITM")

    if is_profit:
        result_line = "🟢 PROFIT (ITM)"
        acc_line = accuracy or "Direct Win"
        photo_candidates = [
            "profit_photo.png",
            "profit_photo.jpg",
            "result_photo.png",
            "result_photo.jpg",
            "custom_photo.png",
            "custom_photo.jpg",
            "chart.png",
            "chart.jpg",
        ]
    else:
        result_line = "🔴 LOSS"
        acc_line = accuracy or "High Accuracy"
        photo_candidates = [
            "loss_photo.png",
            "loss_photo.jpg",
            "result_photo.png",
            "result_photo.jpg",
            "custom_photo.png",
            "custom_photo.jpg",
            "chart.png",
            "chart.jpg",
        ]

    text = (
        f"📊 <b>TRADE RESULT UPDATE ({market_type})</b>\n\n"
        f"<b>PAIR NAME -:</b> {formatted_pair}\n\n"
        f"<b>TRADE RESULT -:</b> {result_line}\n\n"
        f"<b>TRADE ACCURACY -:</b> {acc_line}\n\n"
        "💡 <b>PRO TIP:</b> Market mein losses bhi trading ka part hote hain. "
        "Proper money management (2%-5%) aur compound discipline hi long-term "
        "success ki key hai! 🚀💰"
    )

    photo = build_market_screenshot(
        pair=formatted_pair,
        title_tag="RESULT",
        is_profit=is_profit,
        candidates=photo_candidates,
        filename="result_chart.png",
    )
    send_to_all_chats(text, photo_path=photo)


def determine_outcome(cycle_index: int) -> tuple[str, str]:
    if cycle_index % 2 == 1:
        return "PROFIT", "Direct Win"
    return "LOSS", "High Accuracy"


def main() -> None:
    unlimited = MAX_CYCLES_PER_RUN <= 0
    mode_label = "UNLIMITED" if unlimited else f"MAX {MAX_CYCLES_PER_RUN}"
    logging.info(f"TRUE FLOW BOT (OTC + LIVE | {mode_label}) start ho gaya...")

    if not TARGET_CHAT_IDS:
        logging.error("TARGET_CHAT_IDS / CHANNEL_ID set nahi hai. Workflow check karo.")
        return

    idx = 0
    while unlimited or idx < MAX_CYCLES_PER_RUN:
        pair = PAIRS[idx % len(PAIRS)]
        direction = DIRECTIONS[idx % len(DIRECTIONS)]
        cycle_label = f"#{idx + 1}" if unlimited else f"{idx + 1}/{MAX_CYCLES_PER_RUN}"

        logging.info(f"--- Trade Cycle {cycle_label}: {pair} ({direction}) ---")
        send_trade_signal(pair=pair, direction=direction, time_frame="1 Minute")

        logging.info(f"Trade chal raha hai ({TRADE_DURATION_SECONDS}s)...")
        time.sleep(TRADE_DURATION_SECONDS)

        outcome, acc = determine_outcome(idx)
        logging.info(f"Trade khatam, result bhej raha hai: {outcome}")
        send_trade_result(pair=pair, outcome=outcome, accuracy=acc)

        should_wait = unlimited or (idx < MAX_CYCLES_PER_RUN - 1)
        if should_wait and NEXT_TRADE_DELAY_SECONDS > 0:
            logging.info(f"Result bhej diya gaya; {NEXT_TRADE_DELAY_SECONDS}s (5 min) baad next trade aayega...")
            time.sleep(NEXT_TRADE_DELAY_SECONDS)

        idx += 1

    logging.info("Configured trade cycles poore ho gaye.")


if __name__ == "__main__":
    main()
