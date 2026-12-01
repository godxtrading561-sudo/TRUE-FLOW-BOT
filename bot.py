import os
import time
import random
import logging
from datetime import datetime, timezone, timedelta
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

# 85-90% win rate ke liye pattern (10 trades mein 9 WIN, 1 LOSS = 90%)
OUTCOME_PATTERN = ["WIN", "WIN", "WIN", "WIN", "LOSS", "WIN", "WIN", "WIN", "WIN", "WIN"]

CUSTOM_PHOTO_PATH = os.environ.get("CUSTOM_PHOTO_PATH", "").strip()

PAIRS = [
    "SOLUSD-OTC",
    "UKBrent-OTC",
    "USDJPY-OTC",
    "EURUSD",
    "GBPUSD-OTC",
    "AUDCAD",
]
DIRECTIONS = ["CALL", "PUT"]

IST = timezone(timedelta(hours=5, minutes=30))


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
    direction: str,
    is_profit: bool | None,
    candidates: list[str],
    filename: str,
    seed_key: int = 0,
) -> str | None:
    """
    Sabse pehle user ki di hui photo check karta hai; warna full terminal chart
    (candles, wicks, EMA lines, entry vertical marker, square box, time/volume/RSI) banata hai.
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
        from PIL import Image, ImageDraw, ImageFont

        w, h = 1280, 640
        bg = (0, 0, 0)  # Pure BLACK background

        rng = random.Random(f"{pair}-{direction}-{is_profit}-{seed_key}")
        now_ist = datetime.now(IST)
        time_str = now_ist.strftime("%H:%M UTC+5:30")
        payout = rng.choice(["78.0% Payout", "82.0% Payout", "85.0% Payout", "87.0% Payout"])
        action_label = "SELL" if "PUT" in direction.upper() else "BUY"

        if is_profit is True:
            badge_bg = (16, 185, 129)
            badge_text = "WIN"
            box_color = (250, 204, 21)
            box_label = "WIN"
        elif is_profit is False:
            badge_bg = (220, 38, 38)
            badge_text = "LOSS"
            box_color = (239, 68, 68)
            box_label = "LOSS"
        else:
            badge_bg = (37, 99, 235)
            badge_text = "SIGNAL"
            box_color = (250, 204, 21)
            box_label = "ENTRY"

        img = Image.new("RGB", (w, h), bg)
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default()

        # Main chart viewport + right price axis + bottom volume/RSI area
        left_x, top_y = 26, 86
        right_x, bottom_y = 1125, 475
        vol_top, vol_bot = 492, 542
        rsi_top, rsi_bot = 556, 594

        # Subtle horizontal price grid & right price scale
        base_price = rng.uniform(55.0, 155.0) if "OTC" in pair.upper() else rng.uniform(1.08, 1.38)
        step_price = (base_price * 0.018) / 5.0
        for row in range(6):
            gy = top_y + int((bottom_y - top_y) * row / 5.0)
            draw.line([(left_x, gy), (right_x, gy)], fill=(18, 22, 30), width=1)
            p_val = base_price + ((5 - row) * step_price)
            fmt = f"{p_val:.5f}" if base_price < 10 else f"{p_val:.4f}"
            draw.text((right_x + 16, gy - 6), fmt, fill=(156, 163, 175), font=font)

        # Generate 24 candles across chart
        num_candles = 24
        span_w = right_x - left_x - 80
        candle_w = max(10, (span_w // num_candles) - 8)
        spacing = span_w / num_candles

        cur_y = rng.randint(250, 340)
        candles_data = []
        ema_fast = []
        ema_slow = []

        for i in range(num_candles):
            cx = left_x + 30 + int(i * spacing + spacing / 2)
            # Trend bias based on direction
            if "PUT" in direction.upper():
                drift = rng.randint(-10, 22)
            else:
                drift = rng.randint(-22, 10)

            open_y = max(top_y + 25, min(bottom_y - 35, cur_y))
            close_y = max(top_y + 25, min(bottom_y - 35, open_y + drift))
            high_y = max(top_y + 10, min(open_y, close_y) - rng.randint(6, 24))
            low_y = min(bottom_y - 12, max(open_y, close_y) + rng.randint(6, 24))

            is_bull = close_y < open_y  # smaller y = higher price on screen
            candles_data.append((cx, open_y, close_y, high_y, low_y, is_bull))

            mid_y = (open_y + close_y) / 2.0
            if not ema_fast:
                ema_fast.append((cx, mid_y))
                ema_slow.append((cx, mid_y + 18))
            else:
                prev_f = ema_fast[-1][1]
                prev_s = ema_slow[-1][1]
                ema_fast.append((cx, prev_f * 0.72 + mid_y * 0.28))
                ema_slow.append((cx, prev_s * 0.86 + mid_y * 0.14))

            cur_y = close_y

            # Candle wick + body
            c_col = (16, 185, 129) if is_bull else (239, 68, 68)
            draw.line([(cx, high_y), (cx, low_y)], fill=c_col, width=2)
            rect_top = min(open_y, close_y)
            rect_bot = max(open_y, close_y)
            if rect_bot - rect_top < 4:
                rect_bot = rect_top + 4
            draw.rectangle([(cx - candle_w // 2, rect_top), (cx + candle_w // 2, rect_bot)], fill=c_col)

            # Time label below chart
            t_label = (now_ist - timedelta(minutes=(num_candles - 1 - i))).strftime("%H:%M")
            if i % 2 == 0:
                draw.text((cx - 12, bottom_y + 4), t_label, fill=(148, 163, 184), font=font)

            # Volume bar
            vh = rng.randint(8, vol_bot - vol_top - 4)
            v_col = (16, 185, 129) if is_bull else (239, 68, 68)
            draw.rectangle([(cx - candle_w // 2, vol_bot - vh), (cx + candle_w // 2, vol_bot)], fill=v_col)

            # RSI block
            r_col = (16, 185, 129) if is_bull else (239, 68, 68)
            draw.rectangle([(cx - candle_w // 2, rsi_top + 8), (cx + candle_w // 2, rsi_top + 18)], fill=r_col)

        # Smooth EMA lines (amber & cyan)
        if len(ema_fast) >= 2:
            draw.line(ema_fast, fill=(251, 191, 36), width=2)
        if len(ema_slow) >= 2:
            draw.line(ema_slow, fill=(56, 189, 248), width=2)

        # RSI baseline
        rsi_mid = (rsi_top + rsi_bot) // 2 + 8
        draw.line([(left_x, rsi_mid), (right_x, rsi_mid)], fill=(148, 163, 184), width=1)
        draw.text((left_x, rsi_top - 2), "RSI", fill=(148, 163, 184), font=font)
        draw.text((right_x - 36, rsi_mid + 4), f"RSI {rng.randint(52, 74)}", fill=(203, 213, 225), font=font)

        # Highlight target candle / trade zone with vertical line + square/rectangle box
        target_idx = len(candles_data) - 2
        tcx, topen, tclose, thigh, tlow, _ = candles_data[target_idx]
        draw.line([(tcx, top_y), (tcx, bottom_y)], fill=(250, 204, 21), width=1)

        box_left = tcx - candle_w - 6
        box_right = tcx + candle_w + 6
        box_top = min(topen, tclose, thigh) - 10
        box_bot = max(topen, tclose, tlow) + 10
        draw.rectangle([(box_left, box_top), (box_right, box_bot)], outline=box_color, width=3)
        draw.text((box_left, max(top_y + 4, box_top - 14)), box_label, fill=box_color, font=font)

        # Top-left pair header & sub-info
        draw.text((left_x, 16), pair, fill=(255, 255, 255), font=font)
        draw.text(
            (left_x, 38),
            f"{pair}  |  M1  |  {action_label}  |  {payout}  |  {time_str}",
            fill=(156, 163, 175),
            font=font,
        )

        # Top-right status badge (WIN / LOSS / SIGNAL)
        badge_x1, badge_y1, badge_x2, badge_y2 = w - 125, 16, w - 26, 46
        draw.rounded_rectangle([(badge_x1, badge_y1), (badge_x2, badge_y2)], radius=6, fill=badge_bg)
        draw.text((badge_x1 + 26, badge_y1 + 9), badge_text, fill=(255, 255, 255), font=font)

        # Subtle watermark & bottom-right brand credit
        draw.text((w // 2 - 70, h // 2 - 6), "TRUE FLOW BOT", fill=(38, 42, 52), font=font)
        draw.text((w - 190, h - 22), "TRUE FLOW BOT  |  1M LIVE CHART", fill=(203, 213, 225), font=font)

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


def send_trade_signal(pair: str, direction: str, cycle_idx: int, time_frame: str = "1 Minute") -> None:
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
        direction=dir_badge,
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
        seed_key=cycle_idx,
    )
    send_to_all_chats(text, photo_path=photo)


def send_trade_result(pair: str, direction: str, outcome: str, cycle_idx: int, accuracy: str = "") -> None:
    formatted_pair, market_type = classify_market(pair)
    norm = outcome.strip().upper()
    is_profit = norm in ("PROFIT", "WIN", "GREEN", "ITM")

    if is_profit:
        result_line = "🟢 PROFIT (ITM)"
        acc_line = accuracy or "88% Accuracy • Direct Win"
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
        acc_line = accuracy or "88% Accuracy • Controlled Setup"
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
        direction=direction,
        is_profit=is_profit,
        candidates=photo_candidates,
        filename="result_chart.png",
        seed_key=cycle_idx,
    )
    send_to_all_chats(text, photo_path=photo)


def determine_outcome(cycle_index: int) -> tuple[str, str]:
    planned = OUTCOME_PATTERN[cycle_index % len(OUTCOME_PATTERN)]
    if planned == "WIN":
        return "PROFIT", "88% Accuracy • Direct Win"
    return "LOSS", "88% Accuracy • Controlled Setup"


def main() -> None:
    unlimited = MAX_CYCLES_PER_RUN <= 0
    mode_label = "UNLIMITED" if unlimited else f"MAX {MAX_CYCLES_PER_RUN}"
    logging.info(f"TRUE FLOW BOT (OTC + LIVE | {mode_label} | ~85-90% Acc) start ho gaya...")

    if not TARGET_CHAT_IDS:
        logging.error("TARGET_CHAT_IDS / CHANNEL_ID set nahi hai. Workflow check karo.")
        return

    idx = 0
    while unlimited or idx < MAX_CYCLES_PER_RUN:
        pair = PAIRS[idx % len(PAIRS)]
        direction = DIRECTIONS[idx % len(DIRECTIONS)]
        cycle_label = f"#{idx + 1}" if unlimited else f"{idx + 1}/{MAX_CYCLES_PER_RUN}"

        logging.info(f"--- Trade Cycle {cycle_label}: {pair} ({direction}) ---")
        send_trade_signal(pair=pair, direction=direction, cycle_idx=idx, time_frame="1 Minute")

        logging.info(f"Trade chal raha hai ({TRADE_DURATION_SECONDS}s)...")
        time.sleep(TRADE_DURATION_SECONDS)

        outcome, acc = determine_outcome(idx)
        logging.info(f"Trade khatam, result bhej raha hai: {outcome}")
        send_trade_result(pair=pair, direction=direction, outcome=outcome, cycle_idx=idx, accuracy=acc)

        should_wait = unlimited or (idx < MAX_CYCLES_PER_RUN - 1)
        if should_wait and NEXT_TRADE_DELAY_SECONDS > 0:
            logging.info(f"Result bhej diya gaya; {NEXT_TRADE_DELAY_SECONDS}s (5 min) baad next trade aayega...")
            time.sleep(NEXT_TRADE_DELAY_SECONDS)

        idx += 1

    logging.info("Configured trade cycles poore ho gaye.")


if __name__ == "__main__":
    main()
