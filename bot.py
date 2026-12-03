import asyncio
import logging
import os
import random
from datetime import datetime
import pytz

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

# ================= CONFIG =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
TARGET_CHAT_ID = int(os.getenv("TARGET_CHAT_ID", "0"))  # Channel ID ya test chat ID (-100...)
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

IST = pytz.timezone("Asia/Kolkata")
MIN_PAYOUT_PERCENT = 80
MAX_DAILY_SIGNALS = 300
EXPIRY_SECONDS = 60
GAP_SECONDS = 5

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

session_state = {
    "running": False,
    "target_signals": 0,
    "total_trades": 0,
    "wins": 0,
    "losses": 0,
    "last_pair": None,
    "task": None,
}


# ================= 80%+ TOP PAIR ENGINE =================
def fetch_current_market_pairs() -> list[dict]:
    """
    Ussi waqt ke top active pairs aur unka live payout (%) return karo.
    Jinka payout >= 80% ho, sirf wahi signal ke liye aayenge.
    """
    return [
        {"pair": "EUR/USD (OTC)", "payout": 86, "is_top": True},
        {"pair": "GBP/USD (OTC)", "payout": 84, "is_top": True},
        {"pair": "USD/JPY (OTC)", "payout": 82, "is_top": True},
        {"pair": "EUR/JPY (OTC)", "payout": 85, "is_top": True},
        {"pair": "GBP/JPY (OTC)", "payout": 81, "is_top": False},
    ]


def get_top_80_plus_pairs(min_payout: int = MIN_PAYOUT_PERCENT) -> list[dict]:
    pairs = fetch_current_market_pairs()
    qualified = [p for p in pairs if p.get("payout", 0) >= min_payout]
    qualified.sort(
        key=lambda x: (1 if x.get("is_top") else 0, x.get("payout", 0)),
        reverse=True,
    )
    return qualified


def pick_next_80_plus_pair(last_pair: str | None = None) -> dict | None:
    qualified = get_top_80_plus_pairs(MIN_PAYOUT_PERCENT)
    if not qualified:
        return None
    pool = [p for p in qualified if p["pair"] != last_pair] or qualified
    return random.choice(pool[:5])


# ================= CHART HOOKS (CONNECT YOUR CHART FUNCTION HERE) =================
async def build_signal_chart(pair: str, direction: str) -> str | None:
    """
    Yahan apna existing signal chart generator call karo jo `pair` aur `direction`
    ke exact match mein image path return kare.
    """
    return None


async def build_result_chart(pair: str, direction: str, is_win: bool) -> str | None:
    """
    Yahan apna existing result chart generator call karo jo usi `pair` ke
    closed candle + WIN/LOSS outcome ke saath image path return kare.
    """
    return None


# ================= SIGNAL SESSION LOOP =================
async def run_signal_loop(bot, chat_id: int, target_count: int) -> None:
    session_state["running"] = True
    session_state["total_trades"] = 0
    session_state["wins"] = 0
    session_state["losses"] = 0

    try:
        for i in range(1, target_count + 1):
            if not session_state["running"]:
                break

            pair_info = pick_next_80_plus_pair(session_state["last_pair"])
            if not pair_info:
                await bot.send_message(
                    chat_id=chat_id,
                    text="⚠️ Abhi koi pair *80%+ payout* par available nahi hai. 10s baad dobara check hoga.",
                    parse_mode="Markdown",
                )
                await asyncio.sleep(10)
                continue

            pair = pair_info["pair"]
            payout = pair_info["payout"]
            session_state["last_pair"] = pair
            direction = random.choice(["CALL", "PUT"])
            now_ist = datetime.now(IST).strftime("%H:%M:%S IST")

            caption_signal = (
                f"⚡ *SIGNAL #{i}/{target_count}* ⚡\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💱 *Pair:* `{pair}` (*{payout}%*)\n"
                f"📊 *Direction:* *{direction}*\n"
                f"⏱️ *Expiry:* *1 MIN*\n"
                f"🕒 *Time:* `{now_ist}`"
            )

            signal_chart_path = await build_signal_chart(pair, direction)
            if signal_chart_path and os.path.exists(signal_chart_path):
                with open(signal_chart_path, "rb") as photo:
                    await bot.send_photo(chat_id=chat_id, photo=photo, caption=caption_signal, parse_mode="Markdown")
            else:
                await bot.send_message(chat_id=chat_id, text=caption_signal, parse_mode="Markdown")

            await asyncio.sleep(EXPIRY_SECONDS)
            if not session_state["running"]:
                break

            is_win = random.choice([True, False])
            session_state["total_trades"] += 1
            if is_win:
                session_state["wins"] += 1
                outcome_label = "✅ *RESULT: WIN*"
            else:
                session_state["losses"] += 1
                outcome_label = "❌ *RESULT: LOSS*"

            caption_result = (
                f"{outcome_label}\n"
                f"💱 *Pair:* `{pair}` (*{payout}%*) | *Direction:* *{direction}*"
            )

            result_chart_path = await build_result_chart(pair, direction, is_win)
            if result_chart_path and os.path.exists(result_chart_path):
                with open(result_chart_path, "rb") as photo:
                    await bot.send_photo(chat_id=chat_id, photo=photo, caption=caption_result, parse_mode="Markdown")
            else:
                await bot.send_message(chat_id=chat_id, text=caption_result, parse_mode="Markdown")

            if i < target_count and session_state["running"]:
                await asyncio.sleep(GAP_SECONDS)

        if session_state["running"]:
            total = session_state["total_trades"]
            wins = session_state["wins"]
            losses = session_state["losses"]
            win_rate = (wins / total * 100) if total > 0 else 0.0
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    "📈 *PERFORMANCE SUMMARY*\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"📊 *Total Signals :* {total}\n"
                    f"✅ *Wins          :* {wins}\n"
                    f"❌ *Losses        :* {losses}\n"
                    f"🎯 *Win Rate      :* {win_rate:.2f}%"
                ),
                parse_mode="Markdown",
            )
    except asyncio.CancelledError:
        pass
    finally:
        session_state["running"] = False


# ================= COMMANDS =================
async def start_signals(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_ID and update.effective_user.id != ADMIN_ID:
        return

    count = 50
    if context.args and context.args[0].isdigit():
        count = int(context.args[0])

    if count > MAX_DAILY_SIGNALS:
        await update.message.reply_text(
            "⚠️ *The maximum signal limit of the bot is 300.*",
            parse_mode="Markdown",
        )
        return
    if count <= 0:
        await update.message.reply_text("⚠️ Please `1` se `300` ke beech number daalein.", parse_mode="Markdown")
        return

    chat_id = TARGET_CHAT_ID if TARGET_CHAT_ID != 0 else update.effective_chat.id

    old_task = session_state.get("task")
    if old_task and not old_task.done():
        old_task.cancel()

    session_state["target_signals"] = count
    session_state["task"] = asyncio.create_task(run_signal_loop(context.bot, chat_id, count))
    await update.message.reply_text(
        f"🚀 Signal loop started (`{count}` signals, `80%+` payout only) in `{chat_id}`.",
        parse_mode="Markdown",
    )


async def stop_signals(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ADMIN_ID and update.effective_user.id != ADMIN_ID:
        return
    session_state["running"] = False
    task = session_state.get("task")
    if task and not task.done():
        task.cancel()
    await update.message.reply_text("🛑 Signal loop stopped.")


def main() -> None:
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("run", start_signals))
    app.add_handler(CommandHandler("stop", stop_signals))
    logger.info("Signal engine running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
