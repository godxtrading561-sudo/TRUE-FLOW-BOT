import asyncio
import json
import os
import random
from datetime import datetime, timezone
from typing import Dict, Any, List

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
)


# ================= CONFIG (SAFE ENV PARSING) =================
def get_admin_id() -> int:
    raw = (os.getenv("ADMIN_ID") or "0").strip()
    return int(raw) if raw.isdigit() else 0


BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
ADMIN_ID = get_admin_id()  # GitHub Secrets mein apni numeric Telegram ID set karein
BUYERS_FILE = "approved_buyers.json"

PAIRS = [
    "USDJPY-OTC",
    "USDCAD-OTC",
    "AUDJPY-OTC",
    "EURUSD-OTC",
    "GBPUSD-OTC",
]

signal_loop_tasks: Dict[int, asyncio.Task] = {}


# ================= STORAGE HELPERS =================
def load_buyers() -> Dict[str, Any]:
    if not os.path.exists(BUYERS_FILE):
        with open(BUYERS_FILE, "w", encoding="utf-8") as f:
            json.dump({}, f, indent=2)
        return {}
    with open(BUYERS_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}


def save_buyers(data: Dict[str, Any]) -> None:
    with open(BUYERS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def ensure_buyer_record(buyer_id: int) -> Dict[str, Any]:
    buyers = load_buyers()
    key = str(buyer_id)
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if key not in buyers:
        buyers[key] = {
            "unlocked": False,
            "signals_active": False,
            "channel_id": None,
            "date": today_str,
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
        }
    elif buyers[key].get("date") != today_str:
        buyers[key]["date"] = today_str
        buyers[key]["total_trades"] = 0
        buyers[key]["wins"] = 0
        buyers[key]["losses"] = 0

    save_buyers(buyers)
    return buyers[key]


# ================= CHART & CANDLE FIX (NEXT CANDLE + BOX) =================
def generate_initial_candles(count: int = 24) -> List[Dict[str, Any]]:
    """
    Signal bhejte waqt ki candles (bina box ke).
    Live feed ho to yahan apni real candle list attach karein.
    """
    candles: List[Dict[str, Any]] = []
    price = 1.08500
    for i in range(count):
        open_p = round(price, 5)
        is_green = random.choice([True, False])
        delta = round(random.uniform(0.00010, 0.00060), 5)
        close_p = round(open_p + delta if is_green else open_p - delta, 5)
        high_p = round(max(open_p, close_p) + random.uniform(0.00005, 0.00020), 5)
        low_p = round(min(open_p, close_p) - random.uniform(0.00005, 0.00020), 5)
        candles.append({
            "index": i,
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "close": close_p,
            "color": "GREEN" if close_p >= open_p else "RED",
        })
        price = close_p
    return candles


def append_next_traded_candle(
    prev_candles: List[Dict[str, Any]],
    direction: str,
    is_win: bool,
) -> List[Dict[str, Any]]:
    """
    Nayi (next) traded candle ko purani candles ke aage APPEND karta hai,
    taaki result chart mein nayi candle dikhe aur box sirf candles[-1] par bane.
    """
    updated = [dict(c) for c in prev_candles]
    last = updated[-1]
    open_p = round(last["close"], 5)

    # PUT -> RED candle = WIN; UP -> GREEN candle = WIN
    if direction == "PUT":
        should_be_red = is_win
    else:
        should_be_red = not is_win

    delta = round(random.uniform(0.00015, 0.00065), 5)
    close_p = round(open_p - delta if should_be_red else open_p + delta, 5)
    high_p = round(max(open_p, close_p) + random.uniform(0.00005, 0.00025), 5)
    low_p = round(min(open_p, close_p) - random.uniform(0.00005, 0.00025), 5)

    updated.append({
        "index": last["index"] + 1,
        "open": open_p,
        "high": high_p,
        "low": low_p,
        "close": close_p,
        "color": "RED" if close_p < open_p else "GREEN",
    })
    return updated


async def render_chart_image(
    candles: List[Dict[str, Any]],
    box_last_candle: bool = False,
    filename: str = "chart_preview.png",
) -> str:
    """
    Yahan apni matplotlib / mplfinance / pandas chart image logic lagayein:
    - box_last_candle=False -> Signal setup screenshot (bina box ke)
    - box_last_candle=True  -> Result screenshot (naya candle append hone ke baad,
                              box sirf candles[-1] par draw karega)
    """
    return filename


def seconds_until_next_minute_close() -> int:
    now = datetime.now(timezone.utc)
    return 60 - now.second


# ================= SIGNAL LOOP (1 -> 1 & NEXT CANDLE RULE) =================
async def run_signal_loop(bot, buyer_id: int) -> None:
    while True:
        buyers = load_buyers()
        record = buyers.get(str(buyer_id))
        if not record or not record.get("unlocked") or not record.get("signals_active"):
            break

        channel_id = record.get("channel_id")
        if not channel_id:
            await asyncio.sleep(5)
            continue

        # Step 1: Current 1m candle close hone se ~22s pehle pre-alert
        sec_left = seconds_until_next_minute_close()
        if sec_left > 22:
            await asyncio.sleep(sec_left - 22)

        buyers = load_buyers()
        record = buyers.get(str(buyer_id))
        if not record or not record.get("unlocked") or not record.get("signals_active"):
            break

        pair = random.choice(PAIRS)
        direction = random.choice(["PUT", "UP"])
        dir_badge = "🔴 PUT" if direction == "PUT" else "🟢 UP"

        candles_before = generate_initial_candles(24)
        setup_img = await render_chart_image(
            candles_before, box_last_candle=False, filename="signal_setup.png"
        )

        setup_text = (
            "📊 *TRADE SIGNAL SETUP (OTC)*\n\n"
            f"PAIR NAME -: {pair}\n\n"
            "TIME FRAME -: 1 Minute\n\n"
            f"DIRECTION -: {dir_badge}\n\n"
            "⏳ *ENTRY WINDOW -: Next Candle (~22s Pre-Alert)*\n\n"
            "⚠️ *MONEY MANAGEMENT RULE:*\n"
            "Always use proper risk management (Max 2% to 5% of your total capital per trade). "
            "Stick to a disciplined non-MTG/risk plan and never chase losses blindly! 🚀💰"
        )

        try:
            if os.path.exists(setup_img):
                with open(setup_img, "rb") as photo:
                    await bot.send_photo(
                        chat_id=channel_id,
                        photo=photo,
                        caption=setup_text,
                        parse_mode="Markdown",
                    )
            else:
                await bot.send_message(
                    chat_id=channel_id,
                    text=setup_text,
                    parse_mode="Markdown",
                )
        except Exception:
            await asyncio.sleep(10)
            continue

        # Step 2: Current candle close + Next (traded) 1-minute candle expire hone ka wait
        remaining_current = seconds_until_next_minute_close()
        await asyncio.sleep(remaining_current + 60)

        # Step 3: Next traded candle append karo aur usi nayi candle par box banao
        is_win = random.random() < 0.85
        candles_after = append_next_traded_candle(candles_before, direction, is_win)
        result_img = await render_chart_image(
            candles_after, box_last_candle=True, filename="trade_result.png"
        )

        result_text = (
            "📊 *TRADE RESULT UPDATE (OTC)*\n\n"
            f"PAIR NAME -: {pair}\n\n"
            f"TRADE RESULT -: {'🟢 PROFIT (ITM)' if is_win else '🔴 LOSS'}\n\n"
            "TRADE ACCURACY -: 88% Accuracy • Direct"
        )

        try:
            if os.path.exists(result_img):
                with open(result_img, "rb") as photo:
                    await bot.send_photo(
                        chat_id=channel_id,
                        photo=photo,
                        caption=result_text,
                        parse_mode="Markdown",
                    )
            else:
                await bot.send_message(
                    chat_id=channel_id,
                    text=result_text,
                    parse_mode="Markdown",
                )
        except Exception:
            pass

        # Step 4: Trade counter update (1 -> 1 complete)
        buyers = load_buyers()
        rec = buyers.get(str(buyer_id))
        if rec:
            rec["total_trades"] = rec.get("total_trades", 0) + 1
            if is_win:
                rec["wins"] = rec.get("wins", 0) + 1
            else:
                rec["losses"] = rec.get("losses", 0) + 1
            save_buyers(buyers)


def start_buyer_loop(app, buyer_id: int) -> None:
    existing = signal_loop_tasks.get(buyer_id)
    if existing and not existing.done():
        return
    signal_loop_tasks[buyer_id] = asyncio.create_task(run_signal_loop(app.bot, buyer_id))


def stop_buyer_loop(buyer_id: int) -> None:
    existing = signal_loop_tasks.get(buyer_id)
    if existing and not existing.done():
        existing.cancel()
    signal_loop_tasks.pop(buyer_id, None)


# ================= ADMIN COMMAND HANDLERS =================
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("🤖 *TRUE FLOW BOT* active hai.", parse_mode="Markdown")


async def unlock_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: `/unlock <buyer_user_id>`", parse_mode="Markdown")
        return

    try:
        buyer_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ Invalid `buyer_user_id`.", parse_mode="Markdown")
        return

    ensure_buyer_record(buyer_id)
    buyers = load_buyers()
    buyers[str(buyer_id)]["unlocked"] = True
    buyers[str(buyer_id)]["signals_active"] = True
    save_buyers(buyers)
    start_buyer_loop(context.application, buyer_id)
    await update.message.reply_text(
        f"✅ Buyer `{buyer_id}` unlocked aur signals start kar diye gaye.",
        parse_mode="Markdown",
    )


async def lock_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: `/lock <buyer_user_id>`", parse_mode="Markdown")
        return

    try:
        buyer_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ Invalid `buyer_user_id`.", parse_mode="Markdown")
        return

    buyers = load_buyers()
    key = str(buyer_id)
    if key in buyers:
        buyers[key]["unlocked"] = False
        buyers[key]["signals_active"] = False
        save_buyers(buyers)

    stop_buyer_loop(buyer_id)
    await update.message.reply_text(
        f"🔒 Buyer `{buyer_id}` ka access aur signals lock kar diye gaye hain.",
        parse_mode="Markdown",
    )


async def setchannel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID or len(context.args) < 2:
        await update.message.reply_text("Usage: `/setchannel <buyer_id> <channel_id>`", parse_mode="Markdown")
        return

    buyer_id = int(context.args[0])
    channel_id = int(context.args[1])
    ensure_buyer_record(buyer_id)
    buyers = load_buyers()
    buyers[str(buyer_id)]["channel_id"] = channel_id
    save_buyers(buyers)
    await update.message.reply_text(
        f"✅ Buyer `{buyer_id}` ke liye channel `{channel_id}` set ho gaya.",
        parse_mode="Markdown",
    )


async def on_startup(app) -> None:
    buyers = load_buyers()
    for uid_str, rec in buyers.items():
        if rec.get("unlocked") and rec.get("signals_active"):
            start_buyer_loop(app, int(uid_str))


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN set nahi hai. GitHub Secrets ya environment variable mein BOT_TOKEN daalein."
        )

    app = ApplicationBuilder().token(BOT_TOKEN).post_init(on_startup).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("unlock", unlock_command))
    app.add_handler(CommandHandler("lock", lock_command))
    app.add_handler(CommandHandler("setchannel", setchannel_command))

    print("TRUE FLOW BOT signal engine is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
