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
    """
    Sabse pehle user ki di hui photo dhundhta hai; na mile to pure BLACK BG par
    full market chart style image banata hai.
    """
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

        w, h = 1080, 560
        # Always pure BLACK background as requested
        bg = (0, 0, 0)

        if is_profit is True:
            accent = (34, 197, 94)
            status = "PROFIT (ITM)"
        elif is_profit is False:
            accent = (239, 68, 68)
            status = "LOSS"
        else:
            accent = (56, 189, 248)
            status = "SIGNAL SETUP"

        img = Image.new("RGB", (w, h), bg)
        draw = ImageDraw.Draw(img)

        chart_left, chart_top = 75, 75
        chart_right, chart_bottom = w - 125, h - 65

        # Outer chart frame & price axis border
        draw.rectangle(
            [(chart_left, chart_top), (chart_right, chart_bottom)],
            outline=(55, 65, 81),
            width=2,
        )
        draw.line([(chart_right, chart_top), (w - 25, chart_top)], fill=(55, 65, 81), width=1)
        draw.line([(chart_right, chart_bottom), (w - 25, chart_bottom)], fill=(55, 65, 81), width=1)

        # Grid lines + right-side price levels
        grid_cols = 9
        for c in range(1, grid_cols):
            gx = chart_left + int((chart_right - chart_left) * c / grid_cols)
            draw.line([(gx, chart_top), (gx, chart_bottom)], fill=(26, 30, 38), width=1)

        grid_rows = 6
        for r in range(1, grid_rows):
            gy = chart_top + int((chart_bottom - chart_top) * r / grid_rows)
            draw.line([(chart_left, gy), (chart_right, gy)], fill=(26, 30, 38), width=1)
            price_val = 1.1050 - (r * 0.0012)
            draw.text((chart_right + 10, gy - 6), f"{price_val:.4f}", fill=(148, 163, 184))

        # Reference / entry dashed-style level line
        entry_y = (chart_top + chart_bottom) // 2
        for x in range(chart_left + 8, chart_right - 8, 18):
            draw.line([(x, entry_y), (x + 9, entry_y)], fill=(148, 163, 184), width=1)

        # Full candle series with high-low wicks + open-close bodies
        candles = [
            (130, 360, 295, 270, 385, True),
            (190, 300, 335, 285, 355, False),
            (250, 335, 265, 245, 350, True),
            (310, 270, 225, 205, 290, True),
            (370, 230, 280, 215, 300, False),
            (430, 275, 205, 185, 295, True),
            (490, 210, 245, 195, 265, False),
            (550, 240, 175, 155, 255, True),
            (610, 180, 215, 165, 235, False),
            (670, 210, 155, 135, 225, True),
            (730, 160, 190, 145, 210, False),
            (790, 185, 140, 120, 200, True),
        ]

        trend_pts = []
        for idx_c, (x, o_y, c_y, hi_y, lo_y, bull) in enumerate(candles):
            c_col = (34, 197, 94) if bull else (239, 68, 68)
            top = min(o_y, c_y)
            bot = max(o_y, c_y)

            # High-Low wick
            draw.line([(x, hi_y), (x, lo_y)], fill=c_col, width=2)
            # Candle body
            draw.rectangle([(x - 15, top), (x + 15, bot)], fill=c_col, outline=c_col)
            # Volume bar at bottom of chart
            vol_h = 14 + ((idx_c * 7) % 28)
            draw.rectangle(
                [(x - 10, chart_bottom - vol_h), (x + 10, chart_bottom - 2)],
                fill=(22, 101, 52) if bull else (127, 29, 29),
            )
            trend_pts.append((x, (o_y + c_y) // 2))

        if len(trend_pts) >= 2:
            draw.line(trend_pts, fill=(250, 204, 21), width=2)

        # Top header bar on pure black canvas
        draw.rectangle([(0, 0), (w, 54)], fill=(15, 15, 15), outline=accent, width=2)
        draw.rectangle([(0, 0), (14, 54)], fill=accent)
        draw.text(
            (28, 18),
            f"TRUE FLOW BOT  |  {pair}  |  {title_tag}  |  {status}  |  1M CHART",
            fill=(255, 255, 255),
        )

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
            "profit.png",
            "profit.jpg",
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
            "loss.png",
            "loss.jpg",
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
