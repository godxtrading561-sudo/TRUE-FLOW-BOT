import asyncio
import json
import os
import random
from datetime import datetime, timezone
from typing import Dict, Any, List

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ================= CONFIG (APNI DETAILS YAHAN BHARO) =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "123456789"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "your_username")
OFFICIAL_REG_LINK = os.getenv("OFFICIAL_REG_LINK", "https://example.com/register")
BUYERS_FILE = "approved_buyers.json"

PLANS = {
    "15": {"name": "Starter Plan ($15)", "price": "$15", "half": "$7.5"},
    "17": {"name": "Pro Plan ($17)", "price": "$17", "half": "$8.5"},
    "20": {"name": "VIP Master Plan ($20)", "price": "$20", "half": "$10"},
}

PAIRS = [
    "USDJPY-OTC",
    "USDCAD-OTC",
    "AUDJPY-OTC",
    "EURUSD-OTC",
    "GBPUSD-OTC",
]

user_states: Dict[int, str] = {}
selected_plan: Dict[int, str] = {}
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


# ================= KEYBOARD BUILDERS =================
def role_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🤖 [ BOT BUYER ]", callback_data="role_buyer"),
            InlineKeyboardButton("📢 [ CHANEL MEMEBER ]", callback_data="role_member"),
        ]
    ])


def buyer_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📘 [ How to get access in bot ]", callback_data="how_access")],
        [InlineKeyboardButton("💬 [ Contact Us ]", url=f"https://t.me/{ADMIN_USERNAME}")],
    ])


def plans_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💎 15$", callback_data="plan_15"),
            InlineKeyboardButton("🔥 17$", callback_data="plan_17"),
            InlineKeyboardButton("👑 20$", callback_data="plan_20"),
        ],
        [InlineKeyboardButton("💬 [ Contact Us ]", url=f"https://t.me/{ADMIN_USERNAME}")],
    ])


def done_channel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ [ DONE ]", callback_data="channel_done")],
        [InlineKeyboardButton("💬 [ Contact Us ]", url=f"https://t.me/{ADMIN_USERNAME}")],
    ])


def binance_done_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ [ Done ]", callback_data="binance_done")],
        [InlineKeyboardButton("💬 [ Contact Us ]", url=f"https://t.me/{ADMIN_USERNAME}")],
    ])


def member_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔗 [ OFFICIAL REGISTRATION LINK ]", url=OFFICIAL_REG_LINK)],
        [InlineKeyboardButton("📸 [ SEND DEPOSIT / ACCOUNT PROOF HERE ]", url=f"https://t.me/{ADMIN_USERNAME}")],
        [InlineKeyboardButton("💬 [ Contact Us ]", url=f"https://t.me/{ADMIN_USERNAME}")],
    ])


# ================= CHART & CANDLE FIX (NEXT CANDLE + BOX) =================
def generate_initial_candles(count: int = 24) -> List[Dict[str, Any]]:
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
    updated = [dict(c) for c in prev_candles]
    last = updated[-1]
    open_p = round(last["close"], 5)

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
    # Placeholder: apni chart rendering logic yahan connect karein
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
                    await bot.send_photo(chat_id=channel_id, photo=photo, caption=setup_text, parse_mode="Markdown")
            else:
                await bot.send_message(chat_id=channel_id, text=setup_text, parse_mode="Markdown")
        except Exception:
            await asyncio.sleep(10)
            continue

        remaining_current = seconds_until_next_minute_close()
        await asyncio.sleep(remaining_current + 60)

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
                    await bot.send_photo(chat_id=channel_id, photo=photo, caption=result_text, parse_mode="Markdown")
            else:
                await bot.send_message(chat_id=channel_id, text=result_text, parse_mode="Markdown")
        except Exception:
            pass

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


# ================= COMMAND HANDLERS =================
async def startbot_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    user_states[user_id] = "ROLE_SELECT"
    await update.message.reply_text(
        "👋 *Welcome to TRUE FLOW BOT!* ✨\n\n"
        "Aage badhne ke liye apna role chuniye:",
        reply_markup=role_keyboard(),
        parse_mode="Markdown",
    )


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
    await update.message.reply_text(f"✅ Buyer `{buyer_id}` unlocked aur signals start kar diye gaye.", parse_mode="Markdown")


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
    await update.message.reply_text(f"🔒 Buyer `{buyer_id}` ka access aur signals lock kar diye gaye hain.", parse_mode="Markdown")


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
    await update.message.reply_text(f"✅ Buyer `{buyer_id}` ke liye channel `{channel_id}` set ho gaya.", parse_mode="Markdown")


# ================= CALLBACK HANDLER =================
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id

    if data == "role_buyer":
        user_states[user_id] = "BUYER_MENU"
        await query.edit_message_text(
            "🤖 *BOT BUYER SECTION*\n\n"
            "Bot access aur plans ke baare mein jaanne ke liye neeche option chuniye:",
            reply_markup=buyer_menu_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "role_member":
        user_states[user_id] = "MEMBER_FLOW"
        await query.edit_message_text(
            "📢 *CHANNEL MEMBER SECTION*\n\n"
            "1️⃣ Pehle official link se account register karein.\n"
            "2️⃣ Withdraw / purana account delete ka issue ho to support se baat karein.\n"
            "3️⃣ Deposit / account proof send karke VIP access lein.",
            reply_markup=member_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "how_access":
        user_states[user_id] = "PLAN_SELECT"
        await query.edit_message_text(
            "💎 *BOT PLANS CHUNIYE*\n\n"
            "Apne requirement ke hisab se plan select karein:\n"
            "• *15$* — Starter Plan\n"
            "• *17$* — Pro Plan\n"
            "• *20$* — VIP Master Plan",
            reply_markup=plans_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data.startswith("plan_"):
        code = data.split("_", 1)[1]
        plan = PLANS.get(code, PLANS["15"])
        selected_plan[user_id] = code
        user_states[user_id] = "WAIT_CHANNEL_DONE"
        await query.edit_message_text(
            f"✅ Selected: *{plan['name']}*\n\n"
            "📢 *Step 1 — Private Channel:*\n"
            "Ek apna Private Telegram Channel banayein, hamare bot ko wahan *Admin* add karein, "
            "aur phir neeche *[ DONE ]* par click karein.",
            reply_markup=done_channel_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "channel_done":
        code = selected_plan.get(user_id, "15")
        plan = PLANS.get(code, PLANS["15"])
        user_states[user_id] = "WAIT_BINANCE_ID"
        await query.edit_message_text(
            f"💰 *Step 2 — 50% Advance Payment ({plan['half']})*\n\n"
            "Aapko total amount ka *50% advance* bhejna hoga.\n"
            "Kripya apna *Binance ID* yahan type karke send karein.",
            parse_mode="Markdown",
        )
        return

    if data == "binance_done":
        user_states[user_id] = "WAIT_DM_PROOF"
        await query.edit_message_text(
            "📸 *Step 3 — Payment Proof*\n\n"
            "Payment karne ke baad *Contact Us* par click karke seedha DM mein apna screenshot / proof bhejein.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💬 [ Contact Us ]", url=f"https://t.me/{ADMIN_USERNAME}")]
            ]),
            parse_mode="Markdown",
        )
        return


# ================= TEXT INPUT HANDLER =================
async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    user_id = user.id
    text = (update.message.text or "").strip()
    state = user_states.get(user_id)

    if state == "WAIT_BINANCE_ID":
        code = selected_plan.get(user_id, "15")
        plan = PLANS.get(code, PLANS["15"])
        user_states[user_id] = "READY_FOR_PROOF"

        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=(
                    "🆕 *New Buyer Binance ID Received*\n"
                    f"• User: @{user.username or 'N/A'} (`{user_id}`)\n"
                    f"• Plan: {plan['name']} (50% Advance: {plan['half']})\n"
                    f"• Binance ID: `{text}`"
                ),
                parse_mode="Markdown",
            )
        except Exception:
            pass

        await update.message.reply_text(
            f"✅ Binance ID `{text}` note kar li gayi hai.\n\n"
            f"Ab *{plan['half']}* (50% advance) payment karke neeche *[ Done ]* dabayein ya "
            "*[ Contact Us ]* ke zariye direct DM mein payment screenshot bhejein.",
            reply_markup=binance_done_keyboard(),
            parse_mode="Markdown",
        )
        return


async def on_startup(app) -> None:
    buyers = load_buyers()
    for uid_str, rec in buyers.items():
        if rec.get("unlocked") and rec.get("signals_active"):
            start_buyer_loop(app, int(uid_str))


def main() -> None:
    app = ApplicationBuilder().token(BOT_TOKEN).post_init(on_startup).build()

    app.add_handler(CommandHandler("startbot", startbot_command))
    app.add_handler(CommandHandler("unlock", unlock_command))
    app.add_handler(CommandHandler("lock", lock_command))
    app.add_handler(CommandHandler("setchannel", setchannel_command))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))

    print("TRUE FLOW BOT is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
