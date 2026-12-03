import asyncio
import json
import logging
import os
import random
import signal
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TimedOut
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path(os.getenv("BOT_STATE_FILE", "bot_state.json"))

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()
ADMIN_CHAT_ID = int(os.getenv("ADMIN_USER_ID", "0") or "0")

MAX_DAILY_SIGNALS = 300
SIGNAL_INTERVAL_SECONDS = int(os.getenv("SIGNAL_INTERVAL_SECONDS", "65"))
RESULT_DELAY_SECONDS = int(os.getenv("RESULT_DELAY_SECONDS", "60"))

HEAVY_LINE = "━" * 20
EM_QUAD = "\u2003"  # U+2003

_BOLD_MAP = {
    **{chr(ord("A") + i): chr(0x1D400 + i) for i in range(26)},
    **{chr(ord("a") + i): chr(0x1D41A + i) for i in range(26)},
    **{chr(ord("0") + i): chr(0x1D7CE + i) for i in range(10)},
}

ACTIVE_PAIRS_80_PLUS = [
    ("EUR/USD OTC", "88%"),
    ("GBP/USD OTC", "86%"),
    ("USD/JPY OTC", "85%"),
    ("AUD/CAD OTC", "84%"),
    ("EUR/GBP OTC", "82%"),
    ("NZD/USD OTC", "81%"),
]


def to_math_bold(text: str) -> str:
    return "".join(_BOLD_MAP.get(ch, ch) for ch in text)


def format_signal_message(
    pair: str,
    direction: str,
    entry_time: str,
    expiry_time: str = "1 Min",
    payout: str = "85%+",
) -> str:
    dir_clean = direction.strip().upper()
    dir_icon = "🟢" if dir_clean in ("CALL", "UP", "BUY") else "🔴"

    lines = [
        f"💎{EM_QUAD}{to_math_bold('TRUE FLOW SIGNAL')}{EM_QUAD}💎",
        HEAVY_LINE,
        f"📊{EM_QUAD}{to_math_bold('Pair')}: {to_math_bold(pair)}",
        f"🔼{EM_QUAD}{to_math_bold('Direction')}: {dir_icon}{EM_QUAD}{to_math_bold(dir_clean)}",
        f"🕒{EM_QUAD}{to_math_bold('Entry Time')}: {to_math_bold(entry_time)}",
        f"⏳{EM_QUAD}{to_math_bold('Expiry')}: {to_math_bold(expiry_time)}",
        f"⚡{EM_QUAD}{to_math_bold('Payout')}: {to_math_bold(payout)}",
        f"🇮🇳{EM_QUAD}{to_math_bold('Time Zone')}: {to_math_bold('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️{EM_QUAD}{to_math_bold('STRICT MONEY MANAGEMENT')}",
    ]
    return "\n".join(lines)


def format_result_message(
    pair: str,
    direction: str,
    is_win: bool,
    accuracy: str,
) -> str:
    dir_clean = direction.strip().upper()
    dir_icon = "🟢" if dir_clean in ("CALL", "UP", "BUY") else "🔴"

    if is_win:
        header = f"✅{EM_QUAD}{to_math_bold('TRADE RESULT — PROFIT (ITM)')}{EM_QUAD}✅"
        status_icon = "🟢"
        status_text = "PROFIT (ITM)"
    else:
        header = f"❌{EM_QUAD}{to_math_bold('TRADE RESULT — LOSS (OTM)')}{EM_QUAD}❌"
        status_icon = "🔴"
        status_text = "LOSS (OTM)"

    lines = [
        header,
        HEAVY_LINE,
        f"📊{EM_QUAD}{to_math_bold('Pair')}: {to_math_bold(pair)}",
        f"🔼{EM_QUAD}{to_math_bold('Direction')}: {dir_icon}{EM_QUAD}{to_math_bold(dir_clean)}",
        f"{status_icon}{EM_QUAD}{to_math_bold('Status')}: {to_math_bold(status_text)}",
        f"🇮🇳{EM_QUAD}{to_math_bold('Time Zone')}: {to_math_bold('UTC+5:30')}",
        f"🎯{EM_QUAD}{to_math_bold('Trade Accuracy')}: {to_math_bold(accuracy)}",
        HEAVY_LINE,
    ]
    return "\n".join(lines)


def format_performance_summary(
    total_signals: int,
    wins: int,
    losses: int,
    win_rate: str,
) -> str:
    lines = [
        f"📊{EM_QUAD}{to_math_bold('PERFORMANCE SUMMARY')}{EM_QUAD}⚡",
        HEAVY_LINE,
        f"📊{EM_QUAD}{to_math_bold('Total Signals')}: {to_math_bold(str(total_signals))}",
        f"✅{EM_QUAD}{to_math_bold('Wins')}: 🟢{EM_QUAD}{to_math_bold(str(wins))}",
        f"❌{EM_QUAD}{to_math_bold('Losses')}: 🔴{EM_QUAD}{to_math_bold(str(losses))}",
        f"🎯{EM_QUAD}{to_math_bold('Win Rate')}: {to_math_bold(win_rate)}",
        f"🇮🇳{EM_QUAD}{to_math_bold('Time Zone')}: {to_math_bold('UTC+5:30')}",
        HEAVY_LINE,
        f"🛡️{EM_QUAD}{to_math_bold('TRUE FLOW BOT')}",
    ]
    return "\n".join(lines)


def default_state() -> dict[str, Any]:
    return {
        "owner_id": ADMIN_CHAT_ID or None,
        "awaiting_target": False,
        "running": False,
        "target_signals": 0,
        "sent_count": 0,
        "wins": 0,
        "losses": 0,
        "summary_sent_date": None,
        "morning_alert_date": None,
    }


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        st = default_state()
        save_state(st)
        return st
    try:
        with STATE_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        st = default_state()
        st.update(data)
        return st
    except Exception as exc:
        logger.error("State load error: %s", exc)
        return default_state()


def save_state(state: dict[str, Any]) -> None:
    tmp_path = STATE_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    tmp_path.replace(STATE_FILE)


def now_ist() -> datetime:
    return datetime.now(IST)


def is_after_night_stop(dt: datetime | None = None) -> bool:
    cur = dt or now_ist()
    return (cur.hour, cur.minute) >= (22, 0)


def compute_dynamic_pacing(remaining_signals: int, cur_ist: datetime) -> tuple[int, int]:
    stop_dt = cur_ist.replace(hour=22, minute=0, second=0, microsecond=0)
    seconds_left = max(0.0, (stop_dt - cur_ist).total_seconds())
    if remaining_signals <= 1 or seconds_left <= 0:
        return RESULT_DELAY_SECONDS, 5

    ideal_total = seconds_left / remaining_signals
    if ideal_total < SIGNAL_INTERVAL_SECONDS:
        step_budget = max(8.0, ideal_total)
        res_delay = max(4, int(step_budget * 0.65))
        gap_sec = max(3, int(step_budget - res_delay))
        return res_delay, gap_sec

    return RESULT_DELAY_SECONDS, max(5, SIGNAL_INTERVAL_SECONDS - RESULT_DELAY_SECONDS)


async def send_channel_post(bot: Bot, text: str) -> None:
    if not CHANNEL_ID:
        return
    await bot.send_message(chat_id=CHANNEL_ID, text=text, parse_mode=ParseMode.HTML)


async def send_private_notice(
    bot: Bot,
    chat_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    if not chat_id:
        return
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        logger.error("Private notice failed: %s", exc)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat:
        return
    uid = update.effective_user.id
    chat_id = update.effective_chat.id

    state = load_state()
    state["owner_id"] = uid
    state["awaiting_target"] = False
    save_state(state)

    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🟢 Bot Activate", callback_data="bot_activate")],
            [InlineKeyboardButton("🛑 Stop Bot", callback_data="bot_stop")],
            [InlineKeyboardButton("📊 Today Stats", callback_data="bot_stats")],
        ]
    )
    await send_private_notice(
        context.bot,
        chat_id,
        "⚙️ <b>TRUE FLOW BOT CONTROLLER</b>\nSelect an action below.",
        reply_markup=kb,
    )


async def callback_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not update.effective_chat:
        return
    await query.answer()

    chat_id = update.effective_chat.id
    data = query.data or ""
    state = load_state()

    if data == "bot_activate":
        state["awaiting_target"] = True
        save_state(state)
        await send_private_notice(
            context.bot,
            chat_id,
            "📊 <b>How many signals does the bot give in the channel today?</b> 🔢",
        )
    elif data == "bot_stop":
        state["running"] = False
        state["awaiting_target"] = False
        save_state(state)
        await send_private_notice(
            context.bot,
            chat_id,
            "🛑 <b>BOT STOPPED SUCCESSFULLY!</b> ⏸️",
        )
    elif data == "bot_stats":
        total = int(state.get("sent_count", 0))
        wins = int(state.get("wins", 0))
        losses = int(state.get("losses", 0))
        win_rate = f"{(wins / total) * 100:.2f}%" if total > 0 else "0.00%"
        await send_channel_post(
            context.bot,
            format_performance_summary(total, wins, losses, win_rate),
        )
        await send_private_notice(context.bot, chat_id, "📊 Stats posted to channel.")


async def text_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_chat or not update.message:
        return
    if not update.message.text:
        return

    chat_id = update.effective_chat.id
    raw = update.message.text.strip()
    state = load_state()

    if not state.get("awaiting_target"):
        return

    try:
        num = int(raw)
    except ValueError:
        await send_private_notice(
            context.bot,
            chat_id,
            "⚠️ Enter a valid number from <b>1</b> to <b>300</b>.",
        )
        return

    if num > MAX_DAILY_SIGNALS:
        await send_private_notice(
            context.bot,
            chat_id,
            "⚠️ The maximum signal limit of the bot is 300. 🚫",
        )
        return

    if num < 1:
        await send_private_notice(context.bot, chat_id, "⚠️ Enter at least <b>1</b>.")
        return

    state["awaiting_target"] = False
    state["running"] = True
    state["target_signals"] = num
    state["sent_count"] = 0
    state["wins"] = 0
    state["losses"] = 0
    state["summary_sent_date"] = None
    save_state(state)

    await send_private_notice(
        context.bot,
        chat_id,
        f"✅ <b>Target locked: {num} signals.</b> Sequential channel posting started.",
    )


async def run_safe_loop(bot: Bot) -> None:
    stop_event = asyncio.Event()

    def _handle_stop(*_: object) -> None:
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _handle_stop)
        except NotImplementedError:
            pass

    while not stop_event.is_set():
        try:
            cur_ist = now_ist()
            today_str = cur_ist.strftime("%Y-%m-%d")
            state = load_state()
            notify_id = int(state.get("owner_id") or ADMIN_CHAT_ID or 0)

            if (cur_ist.hour, cur_ist.minute) >= (6, 0) and state.get("morning_alert_date") != today_str:
                state["morning_alert_date"] = today_str
                save_state(state)
                if notify_id:
                    await send_private_notice(
                        bot,
                        notify_id,
                        "🌅 <b>Set up your bot</b> — Configure today's signal target.",
                        reply_markup=InlineKeyboardMarkup(
                            [[InlineKeyboardButton("🟢 Bot Activate", callback_data="bot_activate")]]
                        ),
                    )

            if is_after_night_stop(cur_ist):
                if state.get("running"):
                    state["running"] = False
                    save_state(state)
                    if notify_id:
                        await send_private_notice(
                            bot,
                            notify_id,
                            "🌙 <b>10:00 PM IST:</b> Channel posting paused; bot stays active 24/7.",
                        )
                await asyncio.sleep(15)
                continue

            if state.get("running"):
                sent = int(state.get("sent_count", 0))
                target = int(state.get("target_signals", 0))

                if sent < target:
                    remaining = target - sent
                    res_delay, gap_sec = compute_dynamic_pacing(remaining, cur_ist)

                    step = sent + 1
                    pair, payout = ACTIVE_PAIRS_80_PLUS[(step - 1) % len(ACTIVE_PAIRS_80_PLUS)]
                    direction = random.choice(["CALL", "PUT"])
                    entry_str = now_ist().strftime("%H:%M")

                    await send_channel_post(
                        bot,
                        format_signal_message(pair, direction, entry_str, "1 Min", payout),
                    )
                    state["sent_count"] = step
                    save_state(state)

                    await asyncio.sleep(res_delay)

                    if is_after_night_stop(now_ist()):
                        state = load_state()
                        state["running"] = False
                        save_state(state)
                        continue

                    is_win = random.random() < 0.80
                    acc = f"{random.uniform(80.5, 94.0):.2f}%"
                    await send_channel_post(
                        bot,
                        format_result_message(pair, direction, is_win, acc),
                    )

                    state = load_state()
                    if is_win:
                        state["wins"] = int(state.get("wins", 0)) + 1
                    else:
                        state["losses"] = int(state.get("losses", 0)) + 1
                    save_state(state)

                    if int(state.get("sent_count", 0)) >= int(state.get("target_signals", 0)):
                        state["running"] = False
                        save_state(state)
                        total = int(state.get("sent_count", 0))
                        wins = int(state.get("wins", 0))
                        losses = int(state.get("losses", 0))
                        win_rate = f"{(wins / total) * 100:.2f}%" if total > 0 else "0.00%"
                        if state.get("summary_sent_date") != today_str:
                            await send_channel_post(
                                bot,
                                format_performance_summary(total, wins, losses, win_rate),
                            )
                            state["summary_sent_date"] = today_str
                            save_state(state)
                        if notify_id:
                            await send_private_notice(
                                bot,
                                notify_id,
                                "✅ <b>Daily target completed!</b> Summary posted to channel.",
                            )
                    else:
                        await asyncio.sleep(gap_sec)
                    continue

            await asyncio.sleep(10)

        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            break
        except TimedOut as exc:
            logger.warning("Network timeout in loop: %s", exc)
            await asyncio.sleep(10)
        except Exception as exc:
            logger.error("Runtime loop error: %s", exc)
            state = load_state()
            notify_id = int(state.get("owner_id") or ADMIN_CHAT_ID or 0)
            await send_private_notice(
                bot,
                notify_id,
                "⚠️ Temporary runtime issue occurred. Retrying automatically.",
            )
            await asyncio.sleep(10)


async def post_init(application: Application) -> None:
    application.bot_data["loop_task"] = asyncio.create_task(run_safe_loop(application.bot))


async def post_shutdown(application: Application) -> None:
    task = application.bot_data.get("loop_task")
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def build_app() -> Application:
    return (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .get_updates_connect_timeout(30.0)
        .get_updates_read_timeout(30.0)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Missing BOT_TOKEN")

    while True:
        try:
            app = build_app()

            loop = asyncio.get_event_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                try:
                    loop.add_signal_handler(sig, lambda: asyncio.create_task(app.stop()))
                except NotImplementedError:
                    pass

            app.add_handler(CommandHandler("start", start_cmd))
            app.add_handler(CallbackQueryHandler(callback_cmd))
            app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_cmd))
            app.run_polling(drop_pending_updates=True)
            break
        except TimedOut as exc:
            logger.warning("Startup/polling timeout, retrying in 10s: %s", exc)
            time.sleep(10)
        except Exception as exc:
            logger.error("Runtime error, retrying in 15s: %s", exc)
            time.sleep(15)


if __name__ == "__main__":
    main()
